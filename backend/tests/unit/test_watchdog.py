"""Unit tests for cross-platform EngineWatchdog, CrashLoopBreaker, and heartbeat monitoring."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from nt_studio.runtime.alerter import AlertManager
from nt_studio.runtime.models import AlertConfig, HeartbeatPayload, utc_now_ns
from nt_studio.runtime.watchdog import (
    CrashLoopBreaker,
    EngineWatchdog,
    WatchdogConfig,
    check_heartbeat_file,
)

# ======================================================================
# 1. CrashLoopBreaker Tests (Exponential Backoff + Circuit Breaker)
# ======================================================================


def test_crash_loop_breaker_backoff_schedule_and_circuit_trip() -> None:
    breaker = CrashLoopBreaker(
        backoff_schedule_secs=[3.0, 10.0, 30.0, 60.0],
        max_crashes_in_window=5,
        crash_window_secs=600.0,
        stable_reset_secs=300.0,
    )

    d1 = breaker.record_crash(100.0)
    assert d1.should_restart is True
    assert d1.circuit_open is False
    assert d1.backoff_secs == pytest.approx(3.0)
    assert d1.crashes_in_window == 1

    d2 = breaker.record_crash(110.0)
    assert d2.should_restart is True
    assert d2.backoff_secs == pytest.approx(10.0)

    d3 = breaker.record_crash(130.0)
    assert d3.should_restart is True
    assert d3.backoff_secs == pytest.approx(30.0)

    d4 = breaker.record_crash(170.0)
    assert d4.should_restart is True
    assert d4.backoff_secs == pytest.approx(60.0)

    # 5th crash inside 10-minute window trips circuit breaker
    d5 = breaker.record_crash(240.0)
    assert d5.should_restart is False
    assert d5.circuit_open is True
    assert d5.crashes_in_window == 5
    assert breaker.circuit_open is True


def test_crash_loop_breaker_window_expiry_and_stability_reset() -> None:
    breaker = CrashLoopBreaker(
        backoff_schedule_secs=[3.0, 10.0, 30.0, 60.0],
        max_crashes_in_window=5,
        crash_window_secs=600.0,
        stable_reset_secs=300.0,
    )

    for t in (10.0, 20.0, 30.0, 40.0):
        dec = breaker.record_crash(t)
        assert dec.should_restart is True

    # After 600s window expires AND child ran stably >= 300s, counter & backoff reset
    dec_after = breaker.record_crash(700.0, run_duration_secs=350.0)
    assert dec_after.should_restart is True
    assert dec_after.circuit_open is False
    assert dec_after.crashes_in_window == 1
    assert dec_after.backoff_secs == pytest.approx(3.0)


# ======================================================================
# 2. Heartbeat File Freshness Tests
# ======================================================================


def test_heartbeat_file_freshness_checks(tmp_path: Path) -> None:
    hb_file = tmp_path / "engine.heartbeat"
    now_ns = 1_750_000_000_000_000_000

    # Missing file
    missing = check_heartbeat_file(hb_file, timeout_secs=15.0, now_ns=now_ns)
    assert missing.fresh is False

    # Corrupt JSON
    hb_file.write_text("{bad-json", encoding="utf-8")
    corrupt = check_heartbeat_file(hb_file, timeout_secs=15.0, now_ns=now_ns)
    assert corrupt.fresh is False

    # Valid fresh heartbeat (5s old)
    hb = HeartbeatPayload(
        pid=12345,
        trader_id="STUDIO-001",
        environment="SANDBOX",
        mode="production",
        engine_state="RUNNING",
        ts_ns=now_ns - 5 * 1_000_000_000,
    )
    hb_file.write_text(hb.model_dump_json(), encoding="utf-8")
    fresh = check_heartbeat_file(
        hb_file,
        timeout_secs=15.0,
        now_ns=now_ns,
        min_ts_ns=now_ns - 60 * 1_000_000_000,
    )
    assert fresh.fresh is True
    assert fresh.age_secs == pytest.approx(5.0)
    assert fresh.payload is not None
    assert fresh.payload["pid"] == 12345

    # Stale heartbeat (20s old > 15s timeout)
    stale = check_heartbeat_file(
        hb_file,
        timeout_secs=15.0,
        now_ns=now_ns + 15 * 1_000_000_000,
    )
    assert stale.fresh is False
    assert "stale" in stale.reason.lower()

    # Heartbeat older than current child start time -> rejected as stale
    predated = check_heartbeat_file(
        hb_file,
        timeout_secs=15.0,
        now_ns=now_ns,
        min_ts_ns=now_ns - 1 * 1_000_000_000,
    )
    assert predated.fresh is False


# ======================================================================
# 3. EngineWatchdog Supervisor Loop & Signal Forwarding Tests
# ======================================================================


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, secs: float) -> None:
        self.sleeps.append(secs)
        self.now += secs


class _FakeProcess:
    def __init__(self, polls: list[int | None], pid: int = 9999) -> None:
        self.pid = pid
        self._polls = list(polls)
        self.returncode: int | None = None
        self.signals_received: list[Any] = []
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        if self.returncode is not None:
            return self.returncode
        if self._polls:
            val = self._polls.pop(0)
            if val is not None:
                self.returncode = val
            return val
        return self.returncode

    def send_signal(self, sig: Any) -> None:
        self.signals_received.append(sig)
        self.returncode = 0

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        _ = timeout
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


def test_watchdog_crash_loop_triggers_circuit_breaker_and_critical_alert(tmp_path: Path) -> None:
    clock = _FakeClock()
    spawned: list[_FakeProcess] = []
    sent_alerts: list[dict[str, Any]] = []

    def popen_factory(_cmd: list[str], **_kwargs: Any) -> _FakeProcess:
        proc = _FakeProcess([1], pid=1000 + len(spawned))
        spawned.append(proc)
        return proc

    def mock_http(request: httpx.Request) -> httpx.Response:
        sent_alerts.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"ok": True})

    alert_cfg = AlertConfig(
        enabled=True,
        cooldown_secs=0,
        webhook_enabled=True,
        webhook_url="https://hooks.example.test/alerts",
        webhook_type="generic",
    )
    # Use a mocked HTTP transport for zero-network alert delivery verification
    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(mock_http))
    alerter = AlertManager(alert_cfg, http_client=mock_client)

    wd = EngineWatchdog(
        WatchdogConfig(
            command=["fake-engine"],
            heartbeat_file=str(tmp_path / "engine.heartbeat"),
            poll_interval_secs=0.5,
            backoff_schedule_secs=[3.0, 10.0, 30.0, 60.0],
            max_crashes_in_window=5,
            crash_window_secs=600.0,
        ),
        alert_manager=alerter,
        popen_factory=popen_factory,
        monotonic_fn=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    exit_code = wd.run(install_signals=False)
    assert exit_code == 2
    assert len(spawned) == 5
    assert wd.breaker.circuit_open is True
    assert wd.restart_count == 4
    # Total backoff elapsed across 4 restarts: 3 + 10 + 30 + 60 = 103s
    assert clock.now - 1000.0 == pytest.approx(103.0)
    # Critical circuit breaker alert was sent
    assert any(a.get("rule") == "WATCHDOG_CIRCUIT_BREAKER" for a in sent_alerts)


def test_watchdog_detects_stale_heartbeat_and_restarts_hung_child(tmp_path: Path) -> None:
    clock = _FakeClock(start=500.0)
    hb_file = tmp_path / "engine.heartbeat"
    spawned: list[_FakeProcess] = []

    def popen_factory(_cmd: list[str], **_kwargs: Any) -> _FakeProcess:
        if len(spawned) == 0:
            # First process stays alive (poll returns None) without updating heartbeat
            proc = _FakeProcess([None] * 20, pid=2001)
        else:
            # Second process exits cleanly (0)
            proc = _FakeProcess([0], pid=2002)
        spawned.append(proc)
        return proc

    wd = EngineWatchdog(
        WatchdogConfig(
            command=["fake-engine"],
            heartbeat_file=str(hb_file),
            startup_grace_secs=2.0,
            heartbeat_timeout_secs=1.0,
            poll_interval_secs=1.0,
            backoff_schedule_secs=[3.0, 10.0, 30.0, 60.0],
        ),
        popen_factory=popen_factory,
        monotonic_fn=clock.monotonic,
        sleep_fn=clock.sleep,
    )

    exit_code = wd.run(install_signals=False)
    assert exit_code == 0
    assert len(spawned) == 2
    assert wd.restart_count == 1
    assert spawned[0].signals_received or spawned[0].terminated


def test_watchdog_forwards_graceful_stop_to_child(tmp_path: Path) -> None:
    clock = _FakeClock()
    proc = _FakeProcess([None, None, None], pid=3001)

    wd = EngineWatchdog(
        WatchdogConfig(
            command=["fake-engine"],
            heartbeat_file=str(tmp_path / "engine.heartbeat"),
            poll_interval_secs=0.5,
        ),
        popen_factory=lambda _cmd, **_kw: proc,
        monotonic_fn=clock.monotonic,
        sleep_fn=lambda s: (clock.sleep(s), wd.request_stop()),
    )

    exit_code = wd.run(install_signals=False)
    assert exit_code == 0
    assert proc.signals_received or proc.terminated


def test_watchdog_real_cross_platform_subprocess_clean_exit(tmp_path: Path) -> None:
    hb_file = tmp_path / "engine.heartbeat"
    script = (
        "import json, os, pathlib, time; "
        f"pathlib.Path(r'{hb_file}').write_text("
        "json.dumps({'pid': os.getpid(), 'ts_ns': time.time_ns()}), encoding='utf-8')"
    )
    wd = EngineWatchdog(
        WatchdogConfig(
            command=[sys.executable, "-c", script],
            heartbeat_file=str(hb_file),
            poll_interval_secs=0.05,
            startup_grace_secs=5.0,
        )
    )
    exit_code = wd.run(install_signals=False)
    assert exit_code == 0
    assert wd.restart_count == 0
    status = check_heartbeat_file(hb_file, timeout_secs=15.0, now_ns=utc_now_ns())
    assert status.fresh is True
