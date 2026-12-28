"""Cross-platform (Windows + Linux) external Watchdog supervisor for nt-engine.

Launches the trading engine subprocess, monitors OS liveness + heartbeat file/Redis freshness,
performs exponential-backoff restarts (3s -> 10s -> 30s -> 60s), enforces a crash-loop circuit
breaker (5 crashes in 10 minutes -> halt & critical alert), and cleanly forwards SIGINT/SIGTERM
so the engine completes market_exit and node.dispose().

CLI entry point:
    python -m nt_studio.runtime.watchdog
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import platform
import signal
import subprocess
import sys
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from nt_studio.runtime.alerter import AlertManager
from nt_studio.runtime.models import AlertConfig, AlertMessage, utc_now_ns

logger = logging.getLogger(__name__)

_DEFAULT_BACKOFF: tuple[float, ...] = (3.0, 10.0, 30.0, 60.0)


class WatchdogConfig(BaseModel):
    """Configuration for the external EngineWatchdog process supervisor."""

    command: list[str] = Field(
        default_factory=lambda: [sys.executable, "-m", "nt_studio.runtime.engine_runner"]
    )
    cwd: str | None = None
    env_overrides: dict[str, str] = Field(default_factory=dict)

    heartbeat_file: str = "studio/data/engine.heartbeat"
    redis_url: str | None = None
    redis_heartbeat_key: str = "nt_studio:engine:heartbeat"

    startup_grace_secs: float = Field(default=45.0, ge=0.0)
    heartbeat_timeout_secs: float = Field(default=15.0, gt=0.0)
    poll_interval_secs: float = Field(default=1.0, gt=0.0)
    graceful_stop_timeout_secs: float = Field(default=30.0, gt=0.0)

    backoff_schedule_secs: list[float] = Field(default_factory=lambda: list(_DEFAULT_BACKOFF))
    stable_reset_secs: float = Field(default=300.0, gt=0.0)
    max_crashes_in_window: int = Field(default=5, ge=1)
    crash_window_secs: float = Field(default=600.0, gt=0.0)

    alert_config: AlertConfig = Field(default_factory=AlertConfig)


@dataclass(frozen=True, slots=True)
class CrashDecision:
    """Outcome emitted by CrashLoopBreaker when the child engine terminates unexpectedly."""

    should_restart: bool
    backoff_secs: float
    circuit_open: bool
    crashes_in_window: int
    consecutive_crashes: int
    reason: str


@dataclass(frozen=True, slots=True)
class HeartbeatStatus:
    """Heartbeat freshness evaluation result."""

    fresh: bool
    age_secs: float | None
    payload: dict[str, Any] | None
    source: str
    reason: str


class CrashLoopBreaker:
    """Deterministic exponential-backoff & crash-loop circuit breaker state machine."""

    def __init__(
        self,
        *,
        backoff_schedule_secs: list[float] | tuple[float, ...] = _DEFAULT_BACKOFF,
        max_crashes_in_window: int = 5,
        crash_window_secs: float = 600.0,
        stable_reset_secs: float = 300.0,
    ) -> None:
        if not backoff_schedule_secs:
            raise ValueError("backoff_schedule_secs must be non-empty")
        self._schedule: tuple[float, ...] = tuple(float(x) for x in backoff_schedule_secs)
        self._max_crashes = int(max_crashes_in_window)
        self._window_secs = float(crash_window_secs)
        self._stable_reset_secs = float(stable_reset_secs)

        self._crash_timestamps: deque[float] = deque()
        self._consecutive_crashes: int = 0
        self._circuit_open: bool = False

    @property
    def circuit_open(self) -> bool:
        return self._circuit_open

    @property
    def consecutive_crashes(self) -> int:
        return self._consecutive_crashes

    def crashes_in_window(self, now: float) -> int:
        self._prune(now)
        return len(self._crash_timestamps)

    def mark_healthy(self, uptime_secs: float) -> None:
        """Reset exponential backoff step once the process has stayed healthy long enough."""
        if uptime_secs >= self._stable_reset_secs:
            self._consecutive_crashes = 0

    def record_crash(self, now: float, *, run_duration_secs: float = 0.0) -> CrashDecision:
        """Record an unexpected exit/hang and compute restart vs circuit-open decision."""
        self._prune(now)
        if run_duration_secs >= self._stable_reset_secs:
            self._consecutive_crashes = 0

        self._crash_timestamps.append(now)
        self._consecutive_crashes += 1
        count = len(self._crash_timestamps)

        if count >= self._max_crashes:
            self._circuit_open = True
            return CrashDecision(
                should_restart=False,
                backoff_secs=0.0,
                circuit_open=True,
                crashes_in_window=count,
                consecutive_crashes=self._consecutive_crashes,
                reason=(
                    f"Crash-loop circuit breaker tripped: {count} crashes within "
                    f"{self._window_secs:.0f}s (limit={self._max_crashes})"
                ),
            )

        idx = min(self._consecutive_crashes - 1, len(self._schedule) - 1)
        backoff = self._schedule[idx]
        return CrashDecision(
            should_restart=True,
            backoff_secs=backoff,
            circuit_open=False,
            crashes_in_window=count,
            consecutive_crashes=self._consecutive_crashes,
            reason=(
                f"Engine crashed ({count}/{self._max_crashes} in window); "
                f"restarting after {backoff:.1f}s backoff"
            ),
        )

    def reset(self) -> None:
        self._crash_timestamps.clear()
        self._consecutive_crashes = 0
        self._circuit_open = False

    def _prune(self, now: float) -> None:
        cutoff = now - self._window_secs
        while self._crash_timestamps and self._crash_timestamps[0] < cutoff:
            self._crash_timestamps.popleft()


def check_heartbeat_file(
    heartbeat_path: Path,
    *,
    timeout_secs: float,
    now_ns: int | None = None,
    min_ts_ns: int | None = None,
) -> HeartbeatStatus:
    """Evaluate freshness of a JSON heartbeat file written by StudioController."""
    current_ns = now_ns if now_ns is not None else utc_now_ns()
    if not heartbeat_path.exists():
        return HeartbeatStatus(
            fresh=False,
            age_secs=None,
            payload=None,
            source="file",
            reason=f"Heartbeat file not found: {heartbeat_path}",
        )

    try:
        raw = heartbeat_path.read_text(encoding="utf-8")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return HeartbeatStatus(
                fresh=False,
                age_secs=None,
                payload=None,
                source="file",
                reason="Heartbeat payload is not a JSON object",
            )
    except Exception as exc:
        return HeartbeatStatus(
            fresh=False,
            age_secs=None,
            payload=None,
            source="file",
            reason=f"Failed reading heartbeat file: {exc}",
        )

    hb_ts_ns = payload.get("ts_ns")
    if isinstance(hb_ts_ns, int) and hb_ts_ns > 0:
        if min_ts_ns is not None and hb_ts_ns < min_ts_ns:
            age = max(0.0, (current_ns - hb_ts_ns) / 1_000_000_000)
            return HeartbeatStatus(
                fresh=False,
                age_secs=age,
                payload=payload,
                source="file",
                reason="Heartbeat predates current child process start",
            )
        age_secs = max(0.0, (current_ns - hb_ts_ns) / 1_000_000_000)
    else:
        mtime_ns = int(heartbeat_path.stat().st_mtime * 1_000_000_000)
        age_secs = max(0.0, (current_ns - mtime_ns) / 1_000_000_000)

    if age_secs > timeout_secs:
        return HeartbeatStatus(
            fresh=False,
            age_secs=age_secs,
            payload=payload,
            source="file",
            reason=f"Heartbeat stale ({age_secs:.1f}s > {timeout_secs:.1f}s)",
        )

    return HeartbeatStatus(
        fresh=True,
        age_secs=age_secs,
        payload=payload,
        source="file",
        reason="Heartbeat fresh",
    )


def check_heartbeat_redis(
    redis_url: str,
    redis_key: str,
    *,
    timeout_secs: float,
    now_ns: int | None = None,
    min_ts_ns: int | None = None,
) -> HeartbeatStatus:
    """Evaluate freshness of a Redis heartbeat key (optional production backend)."""
    current_ns = now_ns if now_ns is not None else utc_now_ns()
    try:
        import redis  # type: ignore[import-untyped]

        client = redis.Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            raw = client.get(redis_key)
        finally:
            client.close()
    except Exception as exc:
        return HeartbeatStatus(
            fresh=False,
            age_secs=None,
            payload=None,
            source="redis",
            reason=f"Redis heartbeat read failed: {exc}",
        )

    if not raw:
        return HeartbeatStatus(
            fresh=False,
            age_secs=None,
            payload=None,
            source="redis",
            reason=f"Redis heartbeat key missing: {redis_key}",
        )

    try:
        payload = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else str(raw))
        hb_ts_ns = int(payload.get("ts_ns", 0))
    except Exception as exc:
        return HeartbeatStatus(
            fresh=False,
            age_secs=None,
            payload=None,
            source="redis",
            reason=f"Invalid Redis heartbeat JSON: {exc}",
        )

    if min_ts_ns is not None and hb_ts_ns < min_ts_ns:
        return HeartbeatStatus(
            fresh=False,
            age_secs=max(0.0, (current_ns - hb_ts_ns) / 1_000_000_000),
            payload=payload,
            source="redis",
            reason="Redis heartbeat predates current child process start",
        )

    age_secs = max(0.0, (current_ns - hb_ts_ns) / 1_000_000_000)
    if age_secs > timeout_secs:
        return HeartbeatStatus(
            fresh=False,
            age_secs=age_secs,
            payload=payload,
            source="redis",
            reason=f"Redis heartbeat stale ({age_secs:.1f}s > {timeout_secs:.1f}s)",
        )

    return HeartbeatStatus(
        fresh=True,
        age_secs=age_secs,
        payload=payload,
        source="redis",
        reason="Redis heartbeat fresh",
    )


class EngineWatchdog:
    """Cross-platform external process supervisor for Nautilus Quant Studio engine."""

    def __init__(
        self,
        config: WatchdogConfig | None = None,
        *,
        alert_manager: AlertManager | None = None,
        popen_factory: Callable[..., Any] | None = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        wall_ns_fn: Callable[[], int] = utc_now_ns,
    ) -> None:
        self.config = config or WatchdogConfig()
        self.alert_manager = alert_manager or AlertManager(self.config.alert_config)
        self._popen = popen_factory or subprocess.Popen
        self._monotonic = monotonic_fn
        self._sleep = sleep_fn
        self._wall_ns = wall_ns_fn

        self.breaker = CrashLoopBreaker(
            backoff_schedule_secs=self.config.backoff_schedule_secs,
            max_crashes_in_window=self.config.max_crashes_in_window,
            crash_window_secs=self.config.crash_window_secs,
            stable_reset_secs=self.config.stable_reset_secs,
        )

        self._stop_requested: bool = False
        self._proc: Any | None = None
        self._child_started_monotonic: float = 0.0
        self._child_started_wall_ns: int = 0
        self.restart_count: int = 0
        self.last_exit_code: int | None = None

    @property
    def stop_requested(self) -> bool:
        return self._stop_requested

    def request_stop(self) -> None:
        """Signal the supervisor loop to stop gracefully and forward shutdown to child."""
        self._stop_requested = True

    def spawn_child(self) -> Any:
        """Launch the supervised engine subprocess in its own signal/process group."""
        env = os.environ.copy()
        env.update(self.config.env_overrides)
        env.setdefault("STUDIO_HEARTBEAT_FILE", self.config.heartbeat_file)

        kwargs: dict[str, Any] = {
            "cwd": self.config.cwd,
            "env": env,
        }
        if platform.system() == "Windows":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True

        self._child_started_monotonic = self._monotonic()
        self._child_started_wall_ns = self._wall_ns()
        logger.info("Watchdog spawning engine subprocess: %s", " ".join(self.config.command))
        self._proc = self._popen(self.config.command, **kwargs)
        return self._proc

    def terminate_child_gracefully(self, proc: Any) -> int | None:
        """Forward SIGINT/SIGTERM (or CTRL_BREAK_EVENT on Windows) and await graceful exit."""
        if proc.poll() is not None:
            return proc.returncode

        is_windows = platform.system() == "Windows"
        try:
            if is_windows:
                ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None)
                if ctrl_break is not None and hasattr(proc, "send_signal"):
                    try:
                        proc.send_signal(ctrl_break)
                    except (OSError, ValueError):
                        proc.terminate()
                else:
                    proc.terminate()
            else:
                proc.send_signal(signal.SIGTERM)
        except OSError:
            pass

        try:
            return proc.wait(timeout=self.config.graceful_stop_timeout_secs)
        except subprocess.TimeoutExpired:
            logger.error(
                "Engine subprocess pid=%s did not exit within %.1fs; force killing",
                getattr(proc, "pid", "?"),
                self.config.graceful_stop_timeout_secs,
            )
            with contextlib.suppress(OSError):
                proc.kill()
            try:
                return proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                return None

    def check_heartbeat(self) -> HeartbeatStatus:
        """Check file heartbeat first, falling back to Redis if configured."""
        hb_path = Path(self.config.heartbeat_file)
        file_status = check_heartbeat_file(
            hb_path,
            timeout_secs=self.config.heartbeat_timeout_secs,
            now_ns=self._wall_ns(),
            min_ts_ns=self._child_started_wall_ns,
        )
        if file_status.fresh or not self.config.redis_url:
            return file_status

        return check_heartbeat_redis(
            self.config.redis_url,
            self.config.redis_heartbeat_key,
            timeout_secs=self.config.heartbeat_timeout_secs,
            now_ns=self._wall_ns(),
            min_ts_ns=self._child_started_wall_ns,
        )

    def run(self, *, install_signals: bool = True, max_restarts: int | None = None) -> int:
        """Run the blocking supervisor loop until stopped cleanly or circuit breaker opens."""
        if install_signals:
            self._install_signal_handlers()

        try:
            while not self._stop_requested:
                proc = self.spawn_child()
                failure_reason: str | None = None

                while True:
                    if self._stop_requested:
                        logger.info("Watchdog stopping engine subprocess gracefully...")
                        self.last_exit_code = self.terminate_child_gracefully(proc)
                        return 0

                    code = proc.poll()
                    now = self._monotonic()
                    uptime = max(0.0, now - self._child_started_monotonic)

                    if code is not None:
                        self.last_exit_code = code
                        if code == 0:
                            logger.info("Engine exited cleanly with status 0; watchdog exiting.")
                            return 0
                        failure_reason = f"Engine subprocess exited with code {code}"
                        break

                    # Mark healthy once uptime passes stability threshold
                    self.breaker.mark_healthy(uptime)

                    # Enforce heartbeat freshness after startup grace period
                    if uptime >= self.config.startup_grace_secs:
                        hb = self.check_heartbeat()
                        if not hb.fresh:
                            failure_reason = f"Heartbeat check failed: {hb.reason}"
                            logger.error("%s — restarting engine", failure_reason)
                            self.terminate_child_gracefully(proc)
                            break

                    self._sleep(self.config.poll_interval_secs)

                if self._stop_requested:
                    return 0

                now = self._monotonic()
                run_duration = max(0.0, now - self._child_started_monotonic)
                decision = self.breaker.record_crash(now, run_duration_secs=run_duration)

                if decision.circuit_open:
                    logger.critical(
                        "Watchdog HALTED: %s (last failure: %s)",
                        decision.reason,
                        failure_reason,
                    )
                    self._emit_alert_sync(
                        AlertMessage(
                            rule="WATCHDOG_CIRCUIT_BREAKER",
                            severity="CRITICAL",
                            title="Trading Engine Crash-Loop Circuit Breaker Tripped",
                            body=(
                                f"{decision.reason}\nLast failure: {failure_reason}\n"
                                "Automatic restart has been halted. Manual intervention required."
                            ),
                            details={
                                "crashes_in_window": decision.crashes_in_window,
                                "last_exit_code": self.last_exit_code,
                            },
                        ),
                        force=True,
                    )
                    return 2

                self.restart_count += 1
                logger.warning(
                    "Watchdog restart #%d scheduled in %.1fs (%s; %s)",
                    self.restart_count,
                    decision.backoff_secs,
                    failure_reason,
                    decision.reason,
                )
                self._emit_alert_sync(
                    AlertMessage(
                        rule="WATCHDOG_RESTART",
                        severity="WARNING",
                        title=f"Trading Engine Restarting (#{self.restart_count})",
                        body=f"{failure_reason}\n{decision.reason}",
                        details={
                            "restart_count": self.restart_count,
                            "backoff_secs": decision.backoff_secs,
                            "crashes_in_window": decision.crashes_in_window,
                        },
                    )
                )

                if max_restarts is not None and self.restart_count >= max_restarts:
                    logger.info("Watchdog reached max_restarts=%d; exiting.", max_restarts)
                    return 1

                # Interruptible backoff sleep
                deadline = self._monotonic() + decision.backoff_secs
                while not self._stop_requested and self._monotonic() < deadline:
                    remaining = deadline - self._monotonic()
                    self._sleep(min(self.config.poll_interval_secs, max(0.01, remaining)))

            return 0
        finally:
            if self._proc is not None and self._proc.poll() is None:
                self.terminate_child_gracefully(self._proc)

    def _install_signal_handlers(self) -> None:
        def _handler(signum: int, _frame: Any) -> None:
            logger.info("Watchdog received signal %s; initiating graceful stop", signum)
            self.request_stop()

        for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                with contextlib.suppress(OSError, ValueError):
                    signal.signal(sig, _handler)

    def _emit_alert_sync(self, alert: AlertMessage, *, force: bool = False) -> None:
        if not self.alert_manager.config.enabled and not force:
            return
        try:
            asyncio.run(self.alert_manager.send(alert, force=force))
        except Exception:
            logger.exception("Watchdog failed to dispatch alert %s", alert.rule)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="nt-watchdog",
        description="External crash-recovery supervisor for Nautilus Quant Studio engine",
    )
    parser.add_argument(
        "--heartbeat-file",
        default=os.environ.get("STUDIO_HEARTBEAT_FILE", "studio/data/engine.heartbeat"),
        help="Path to JSON heartbeat file updated by StudioController",
    )
    parser.add_argument(
        "--redis-url",
        default=os.environ.get("STUDIO_REDIS_URL"),
        help="Optional Redis URL for heartbeat verification in production mode",
    )
    parser.add_argument(
        "--startup-grace-secs",
        type=float,
        default=45.0,
        help="Seconds to wait after child launch before enforcing heartbeat freshness",
    )
    parser.add_argument(
        "--heartbeat-timeout-secs",
        type=float,
        default=15.0,
        help="Maximum allowed age of heartbeat before treating engine as hung",
    )
    parser.add_argument(
        "--graceful-stop-timeout-secs",
        type=float,
        default=30.0,
        help="Seconds to wait for graceful engine exit before force kill",
    )
    parser.add_argument(
        "--engine-args",
        nargs=argparse.REMAINDER,
        default=[],
        help="Extra arguments forwarded to `python -m nt_studio.runtime.engine_runner`",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _parse_args(argv)
    cmd = [sys.executable, "-m", "nt_studio.runtime.engine_runner", *args.engine_args]
    config = WatchdogConfig(
        command=cmd,
        heartbeat_file=args.heartbeat_file,
        redis_url=args.redis_url,
        startup_grace_secs=args.startup_grace_secs,
        heartbeat_timeout_secs=args.heartbeat_timeout_secs,
        graceful_stop_timeout_secs=args.graceful_stop_timeout_secs,
    )
    watchdog = EngineWatchdog(config=config)
    return watchdog.run()


if __name__ == "__main__":
    raise SystemExit(main())
