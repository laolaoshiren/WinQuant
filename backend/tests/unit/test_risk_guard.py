"""Unit tests for PortfolioRiskGuard, TelemetryBridge, AlertManager, and StudioController."""

from __future__ import annotations

import asyncio
import gc
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest

from nt_studio.compat.nautilus import (
    Environment,
    ImportableControllerConfig,
    LiveExecutionEngineConfig,
    LiveNode,
    LiveNodeConfig,
    QueueMonitorConfig,
    SerializationEncoding,
    SubmissionRecoveryPolicy,
    TraderId,
)
from nt_studio.runtime import (
    AlertConfig,
    AlertManager,
    AlertMessage,
    CommandResult,
    ControlCommand,
    ControllerRuntimeContext,
    PortfolioRiskGuard,
    PortfolioRiskInput,
    RiskGuardConfig,
    StudioController,
    StudioControllerConfig,
    TelemetryBridge,
    build_local_exec_engine_config,
    build_production_exec_engine_config,
    build_production_msgbus_config,
    build_queue_monitor_config,
    compute_dingtalk_signature,
    compute_feishu_signature,
    highest_risk_action,
    make_external_stream_processor,
    register_runtime_context,
    unregister_runtime_context,
)


def _ts_ns(year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0) -> int:
    dt = datetime(year, month, day, hour, minute, second, tzinfo=UTC)
    return int(dt.timestamp() * 1_000_000_000)


# ======================================================================
# 1. PortfolioRiskGuard Tests (Pure Deterministic Decimal State Machine)
# ======================================================================


def test_risk_guard_config_defaults() -> None:
    cfg = RiskGuardConfig()
    assert cfg.enabled is True
    assert cfg.max_drawdown_pct == Decimal("8.0")
    assert cfg.daily_loss_limit_usdt == Decimal("500")
    assert cfg.daily_loss_limit_pct == Decimal("4.0")
    assert cfg.max_total_notional_usdt == Decimal("50000")
    assert cfg.max_leverage == Decimal("3.0")
    assert cfg.min_margin_ratio_pct == Decimal("15.0")
    assert cfg.stale_quote_secs == 30
    assert cfg.auto_exit_on_disconnect is False
    assert cfg.max_queue_warnings_before_halt == 5


def test_hwm_and_drawdown_warn_then_kill_all() -> None:
    t0 = _ts_ns(2026, 6, 1, 10, 0, 0)
    guard = PortfolioRiskGuard(
        RiskGuardConfig(
            max_drawdown_pct=Decimal("8.0"),
            daily_loss_limit_usdt=Decimal("5000"),
            daily_loss_limit_pct=Decimal("50.0"),
        ),
        initial_equity_usdt=Decimal("10000"),
        initial_ts_ns=t0,
    )

    # Equity grows -> HWM advances to 12000, zero breaches
    breaches = guard.evaluate(
        PortfolioRiskInput(total_equity_usdt=Decimal("12000"), ts_ns=t0 + 1_000_000_000)
    )
    assert breaches == []
    assert guard.hwm_equity_usdt == Decimal("12000")
    assert guard.current_drawdown_pct == Decimal("0")

    # 6.5% drawdown (>= 80% of 8.0% = 6.4%) -> WARN
    breaches = guard.evaluate(
        PortfolioRiskInput(total_equity_usdt=Decimal("11220"), ts_ns=t0 + 2_000_000_000)
    )
    assert len(breaches) == 1
    assert breaches[0].rule == "MAX_DRAWDOWN"
    assert breaches[0].severity == "WARNING"
    assert breaches[0].action == "WARN"
    assert guard.kill_switch_triggered is False

    # Exactly 8.0% drawdown (12000 * 0.92 = 11040) -> CRITICAL + KILL_ALL
    breaches = guard.evaluate(
        PortfolioRiskInput(total_equity_usdt=Decimal("11040"), ts_ns=t0 + 3_000_000_000)
    )
    assert highest_risk_action(breaches) == "KILL_ALL"
    dd_breach = next(b for b in breaches if b.rule == "MAX_DRAWDOWN")
    assert dd_breach.severity == "CRITICAL"
    assert dd_breach.action == "KILL_ALL"
    assert guard.current_drawdown_pct == Decimal("8.0")
    assert guard.kill_switch_triggered is True
    assert guard.entries_paused is True


def test_daily_loss_limits_and_utc_midnight_rollover() -> None:
    day1 = _ts_ns(2026, 6, 1, 23, 55, 0)
    day2 = _ts_ns(2026, 6, 2, 0, 0, 5)

    guard = PortfolioRiskGuard(
        RiskGuardConfig(
            max_drawdown_pct=Decimal("20.0"),
            daily_loss_limit_usdt=Decimal("500"),
            daily_loss_limit_pct=Decimal("4.0"),
        ),
        initial_equity_usdt=Decimal("10000"),
        initial_ts_ns=day1,
    )

    # Drop $500 (-5.0%) -> breaches both DAILY_LOSS_USDT and DAILY_LOSS_PCT -> PAUSE_ENTRIES
    breaches = guard.evaluate(
        PortfolioRiskInput(total_equity_usdt=Decimal("9500"), ts_ns=day1 + 10_000_000_000)
    )
    rules = {b.rule for b in breaches}
    assert "DAILY_LOSS_USDT" in rules
    assert "DAILY_LOSS_PCT" in rules
    assert highest_risk_action(breaches) == "PAUSE_ENTRIES"
    assert guard.daily_pnl_usdt == Decimal("-500")
    assert guard.daily_pnl_pct == Decimal("-5.0")

    # Cross UTC midnight -> daily start equity resets cleanly to 9500, daily PnL = 0
    guard.resume_trading("Next UTC day")
    breaches_day2 = guard.evaluate(
        PortfolioRiskInput(total_equity_usdt=Decimal("9500"), ts_ns=day2)
    )
    assert breaches_day2 == []
    assert guard.daily_utc_date == "2026-06-02"
    assert guard.daily_start_equity_usdt == Decimal("9500")
    assert guard.daily_pnl_usdt == Decimal("0")
    # HWM is preserved across days!
    assert guard.hwm_equity_usdt == Decimal("10000")


def test_notional_leverage_and_margin_ratio_guardrails() -> None:
    t0 = _ts_ns(2026, 6, 1, 12, 0, 0)
    guard = PortfolioRiskGuard(
        RiskGuardConfig(
            max_total_notional_usdt=Decimal("50000"),
            max_leverage=Decimal("3.0"),
            min_margin_ratio_pct=Decimal("15.0"),
        ),
        initial_equity_usdt=Decimal("20000"),
        initial_ts_ns=t0,
    )

    # 65,000 notional on 20,000 equity => 3.25x leverage & exceeds 50k notional -> PAUSE_ENTRIES
    breaches = guard.evaluate(
        PortfolioRiskInput(
            total_equity_usdt=Decimal("20000"),
            total_notional_usdt=Decimal("65000"),
            futures_margin_ratio_pct=Decimal("35.0"),
            ts_ns=t0 + 1_000_000_000,
        )
    )
    rules = {b.rule for b in breaches}
    assert "MAX_TOTAL_NOTIONAL" in rules
    assert "MAX_LEVERAGE" in rules
    assert highest_risk_action(breaches) == "PAUSE_ENTRIES"
    assert guard.effective_leverage == Decimal("3.25")

    # Margin ratio drops to 14.5% (<= 15.0%) -> CRITICAL + KILL_ALL
    breaches = guard.evaluate(
        PortfolioRiskInput(
            total_equity_usdt=Decimal("20000"),
            total_notional_usdt=Decimal("40000"),
            futures_margin_ratio_pct=Decimal("14.5"),
            ts_ns=t0 + 2_000_000_000,
        )
    )
    mr_breach = next(b for b in breaches if b.rule == "MIN_MARGIN_RATIO")
    assert mr_breach.severity == "CRITICAL"
    assert mr_breach.action == "KILL_ALL"


def test_stale_quote_detection_and_recovery() -> None:
    t0 = _ts_ns(2026, 6, 1, 12, 0, 0)
    guard = PortfolioRiskGuard(
        RiskGuardConfig(stale_quote_secs=30),
        initial_equity_usdt=Decimal("10000"),
        initial_ts_ns=t0,
    )
    guard.record_quote("BTCUSDT-PERP.BINANCE", t0)

    # 20s later: still fresh
    breaches_fresh = guard.evaluate(
        PortfolioRiskInput(total_equity_usdt=Decimal("10000"), ts_ns=t0 + 20 * 1_000_000_000)
    )
    assert breaches_fresh == []

    # 31s later: stale -> PAUSE_ENTRIES
    breaches_stale = guard.evaluate(
        PortfolioRiskInput(total_equity_usdt=Decimal("10000"), ts_ns=t0 + 31 * 1_000_000_000)
    )
    assert len(breaches_stale) == 1
    assert breaches_stale[0].rule == "STALE_QUOTE"
    assert breaches_stale[0].action == "PAUSE_ENTRIES"
    assert "BTCUSDT-PERP.BINANCE" in guard.stale_instruments()

    # Fresh quote arrives -> stale breach disappears
    t_recover = t0 + 35 * 1_000_000_000
    guard.record_quote("BTCUSDT-PERP.BINANCE", t_recover)
    breaches_recovered = guard.evaluate(
        PortfolioRiskInput(total_equity_usdt=Decimal("10000"), ts_ns=t_recover + 1_000_000_000)
    )
    assert breaches_recovered == []


def test_socket_disconnect_and_queue_pressure_escalation() -> None:
    t0 = _ts_ns(2026, 6, 1, 12, 0, 0)

    # Default auto_exit_on_disconnect=False -> PAUSE_ENTRIES
    guard = PortfolioRiskGuard(
        RiskGuardConfig(auto_exit_on_disconnect=False, max_queue_warnings_before_halt=5),
        initial_equity_usdt=Decimal("10000"),
        initial_ts_ns=t0,
    )
    b = guard.record_socket_state("BINANCE_FUTURES", "fapi-ws", "DISCONNECTED", ts_ns=t0)
    assert b is not None
    assert b.rule == "SOCKET_DISCONNECT"
    assert b.action == "PAUSE_ENTRIES"
    assert guard.disconnected_endpoints() == ["BINANCE_FUTURES:fapi-ws"]

    # Reconnect clears endpoint
    reconnect_res = guard.record_socket_state(
        "BINANCE_FUTURES", "fapi-ws", "CONNECTED", ts_ns=t0 + 1
    )
    assert reconnect_res is None
    assert guard.disconnected_endpoints() == []

    # auto_exit_on_disconnect=True -> KILL_ALL
    guard.update_config(guard.config.model_copy(update={"auto_exit_on_disconnect": True}))
    b_kill = guard.record_socket_state("BINANCE_SPOT", "spot-ws", "DISCONNECTED", ts_ns=t0 + 2)
    assert b_kill is not None
    assert b_kill.action == "KILL_ALL"
    assert b_kill.severity == "CRITICAL"

    # Queue pressure escalation: 1..4 WARN, 5 -> PAUSE_ENTRIES
    guard.resume_trading("Reset for queue test")
    for i in range(1, 5):
        qb = guard.record_queue_state(
            "DATA_EVENTS", "BACKLOGGED", "TRIGGERED", queue_depth=1200, ts_ns=t0 + i
        )
        assert qb is not None
        assert qb.rule == "QUEUE_PRESSURE"
        assert qb.action == "WARN"
    qb5 = guard.record_queue_state(
        "DATA_EVENTS", "BACKLOGGED", "TRIGGERED", queue_depth=1800, ts_ns=t0 + 5
    )
    assert qb5 is not None
    assert qb5.action == "PAUSE_ENTRIES"
    assert qb5.severity == "CRITICAL"


def test_disabled_guard_and_state_serialization_roundtrip() -> None:
    t0 = _ts_ns(2026, 6, 1, 12, 0, 0)
    guard = PortfolioRiskGuard(
        RiskGuardConfig(enabled=False),
        initial_equity_usdt=Decimal("10000"),
        initial_ts_ns=t0,
    )
    # Massive 50% drawdown yields NO breaches when disabled, but still tracks metrics accurately
    breaches = guard.evaluate(
        PortfolioRiskInput(total_equity_usdt=Decimal("5000"), ts_ns=t0 + 1_000_000_000)
    )
    assert breaches == []
    assert guard.current_drawdown_pct == Decimal("50.0")
    assert guard.hwm_equity_usdt == Decimal("10000")

    saved = guard.serialize_state()
    restored = PortfolioRiskGuard(RiskGuardConfig(enabled=True))
    restored.restore_state(saved)
    assert restored.hwm_equity_usdt == Decimal("10000")
    assert restored.max_observed_drawdown_pct == Decimal("50.0")

    snap = restored.snapshot(t0 + 2_000_000_000)
    assert snap.hwm_equity_usdt == Decimal("10000")
    assert "drawdown_pct" in snap.utilization


# ======================================================================
# 2. TelemetryBridge Tests (Bounded Buffers, Fan-out, Commands)
# ======================================================================


async def test_telemetry_bridge_ring_buffers_and_ws_fanout() -> None:
    bridge = TelemetryBridge(max_logs=5, max_risk_events=3)
    queue = bridge.subscribe(maxsize=4)

    for i in range(10):
        bridge.append_log("INFO", "test", f"msg-{i}")

    logs = bridge.get_logs(limit=20)
    assert len(logs) == 5
    assert [row["message"] for row in logs] == [f"msg-{i}" for i in range(5, 10)]

    # Bounded subscriber queue never blocks and retains latest frames
    await asyncio.sleep(0.01)
    assert queue.qsize() <= 4
    delta = queue.get_nowait()
    assert delta["type"] == "delta"
    assert delta["slice"] == "log"

    bridge.unsubscribe(queue)
    assert bridge.subscriber_count() == 0

    # Command enqueue (both ControlCommand and 2-arg API form) + async await result
    cmd = ControlCommand(command_type="RESUME_TRADING", payload={"reason": "ok"})
    wait_task = asyncio.create_task(bridge.send_command(cmd, timeout_secs=2.0))
    await asyncio.sleep(0.01)
    drained = bridge.drain_commands()
    assert len(drained) == 1
    assert drained[0].command_id == cmd.command_id

    bridge.record_command_result(
        CommandResult(
            command_id=cmd.command_id,
            command_type=cmd.command_type,
            success=True,
            message="resumed",
        )
    )
    res = await wait_task
    assert res is not None
    assert res.success is True

    # 2-arg form used by api/state.py
    cid2 = bridge.enqueue_command("KILL_SWITCH", {"reason": "test"})
    drained2 = bridge.drain_commands()
    assert len(drained2) == 1
    assert drained2[0].command_id == cid2
    assert drained2[0].command_type == "KILL_SWITCH"


# ======================================================================
# 3. AlertManager Tests (Telegram, Feishu HMAC, DingTalk, Cooldown)
# ======================================================================


async def test_alert_manager_channels_signing_and_cooldown() -> None:
    captured: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append((str(request.url), body, dict(request.headers)))
        return httpx.Response(200, json={"code": 0, "ok": True})

    now_mono = [100.0]
    fixed_wall = 1_700_000_000.0

    cfg = AlertConfig(
        enabled=True,
        cooldown_secs=60,
        min_severity="WARNING",
        telegram_enabled=True,
        telegram_bot_token="12345:TEST_TOKEN",
        telegram_chat_id="-100123456",
        feishu_enabled=True,
        feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test-hook",
        feishu_secret="feishu-secret-key",
        webhook_enabled=True,
        webhook_url="https://oapi.dingtalk.com/robot/send?access_token=abc",
        webhook_secret="SEC_dingtalk_secret",
        webhook_type="dingtalk",
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        mgr = AlertManager(
            cfg,
            http_client=client,
            monotonic_fn=lambda: now_mono[0],
            time_fn=lambda: fixed_wall,
        )

        msg = AlertMessage(
            rule="MAX_DRAWDOWN",
            severity="CRITICAL",
            title="Drawdown Limit Hit",
            body="Drawdown reached 8.5%",
        )
        res1 = await mgr.send(msg)
        assert res1.suppressed is False
        assert res1.any_succeeded is True
        assert {d.channel for d in res1.deliveries} == {"telegram", "feishu", "dingtalk"}
        assert len(captured) == 3

        # Verify Feishu HMAC-SHA256 signature matches spec
        feishu_req = next(item for item in captured if "feishu.cn" in item[0])
        assert feishu_req[1]["timestamp"] == str(int(fixed_wall))
        assert feishu_req[1]["sign"] == compute_feishu_signature(
            int(fixed_wall), "feishu-secret-key"
        )

        # Verify DingTalk signed URL params
        dt_req = next(item for item in captured if "dingtalk.com" in item[0])
        expected_dt_sig = compute_dingtalk_signature(int(fixed_wall * 1000), "SEC_dingtalk_secret")
        assert f"sign={expected_dt_sig}" in dt_req[0]

        # Immediate duplicate within 60s cooldown is suppressed
        now_mono[0] = 120.0
        res2 = await mgr.send(msg)
        assert res2.suppressed is True
        assert len(captured) == 3

        # After cooldown elapses, alert sends again with suppressed count note
        now_mono[0] = 165.0
        res3 = await mgr.send(msg)
        assert res3.suppressed is False
        assert len(captured) == 6

        # send_test_alert bypasses min_severity and cooldown
        res_test = await mgr.send_test_alert()
        assert res_test.suppressed is False
        assert res_test.any_succeeded is True
        assert len(captured) == 9


# ======================================================================
# 4. Nautilus v2 StudioController & Production Config Contract Verification
# ======================================================================


def test_production_v2_configs_and_controller_registration() -> None:
    qm = build_queue_monitor_config()
    assert isinstance(qm, QueueMonitorConfig)
    assert qm.queue_depth_clear < qm.queue_depth_trigger
    assert qm.mean_dispatch_ns_clear < qm.mean_dispatch_ns_trigger

    prod_exec = build_production_exec_engine_config(reconciliation=True)
    assert isinstance(prod_exec, LiveExecutionEngineConfig)
    assert prod_exec.reconciliation is True
    assert prod_exec.open_check_interval_secs == pytest.approx(10.0)
    assert prod_exec.position_check_interval_secs == pytest.approx(30.0)
    assert prod_exec.submission_recovery_policy == SubmissionRecoveryPolicy.RETAIN_UNRESOLVED
    assert prod_exec.purge_closed_orders_interval_mins == 15
    assert prod_exec.purge_closed_positions_interval_mins == 15
    assert prod_exec.purge_account_events_interval_mins == 15

    local_exec = build_local_exec_engine_config(is_sandbox=True)
    assert local_exec.reconciliation is False

    msgbus = build_production_msgbus_config("studio-control")
    assert msgbus.encoding == SerializationEncoding.MSG_PACK
    assert msgbus.autotrim_mins == 30
    assert msgbus.types_filter == ["QuoteTick", "TradeTick"]

    # Register a real StudioController inside a Nautilus v2 LiveNode and dispose cleanly
    ctx_id = "test-ctrl-ctx"
    bridge = TelemetryBridge()
    guard = PortfolioRiskGuard()
    ctx = ControllerRuntimeContext(context_id=ctx_id, bridge=bridge, risk_guard=guard)
    register_runtime_context(ctx)

    node: LiveNode | None = None
    try:
        cfg_direct = StudioControllerConfig(actor_id="STUDIO-CTRL-TEST", context_id=ctx_id)
        assert str(cfg_direct.actor_id) == "STUDIO-CTRL-TEST"

        node = LiveNode.build(
            "TEST-STUDIO",
            LiveNodeConfig(
                trader_id=TraderId("STUDIO-099"),
                environment=Environment.SANDBOX,
                shutdown_on_error=True,
                queue_monitor=qm,
                exec_engine=local_exec,
                controller=ImportableControllerConfig(
                    controller_path="nt_studio.runtime.controller:StudioController",
                    config_path="nt_studio.runtime.controller:StudioControllerConfig",
                    config={
                        "actor_id": "STUDIO-CTRL-001",
                        "context_id": ctx_id,
                        "mode": "local",
                    },
                ),
            ),
        )
        assert isinstance(ctx.controller_instance, StudioController)
        # External stream processor parses Redis control command payloads into bridge queue
        proc = make_external_stream_processor(ctx)
        proc(
            {
                "payload_type": "StudioControlCommand",
                "command_type": "RESUME_TRADING",
                "payload": {"reason": "stream"},
            }
        )
        cmds = bridge.drain_commands()
        assert len(cmds) == 1
        assert cmds[0].command_type == "RESUME_TRADING"
    finally:
        if node is not None:
            node.dispose()
        unregister_runtime_context(ctx_id)
        node = None
        gc.collect()


async def test_hosted_live_node_studio_controller_commands_and_clean_restart(
    tmp_path: Any,
) -> None:
    """Verify real LiveNode.run_async() + StudioController 50ms command loop + dispose/rebuild."""
    hb_file = tmp_path / "engine.heartbeat"

    async def _run_cycle(trader_tag: str) -> None:
        ctx_id = f"hosted-{trader_tag}"
        bridge = TelemetryBridge()
        guard = PortfolioRiskGuard(initial_equity_usdt=Decimal("10000"))
        ctx = ControllerRuntimeContext(
            context_id=ctx_id,
            bridge=bridge,
            risk_guard=guard,
            heartbeat_path=hb_file,
        )
        register_runtime_context(ctx)

        node = LiveNode.build(
            f"HOSTED-{trader_tag}",
            LiveNodeConfig(
                trader_id=TraderId(f"STUDIO-{trader_tag}"),
                environment=Environment.SANDBOX,
                timeout_connection_secs=0.0,
                delay_post_stop_secs=0.0,
                queue_monitor=build_queue_monitor_config(),
                exec_engine=LiveExecutionEngineConfig(reconciliation=False),
                controller=ImportableControllerConfig(
                    controller_path="nt_studio.runtime.controller:StudioController",
                    config_path="nt_studio.runtime.controller:StudioControllerConfig",
                    config={
                        "actor_id": "STUDIO-CTRL-001",
                        "context_id": ctx_id,
                        "mode": "local",
                        "command_poll_interval_ms": 20,
                        "telemetry_interval_ms": 100,
                        "risk_interval_secs": 0.2,
                        "heartbeat_path": str(hb_file),
                    },
                ),
            ),
        )
        cache, portfolio, handle = node.cache, node.portfolio, node.handle()
        ctx.cache = cache
        ctx.portfolio = portfolio
        ctx.node_handle = handle

        run_task = asyncio.create_task(node.run_async())
        try:
            for _ in range(200):
                if handle.is_running:
                    break
                if run_task.done():
                    await run_task
                    pytest.fail("LiveNode exited before reaching RUNNING")
                await asyncio.sleep(0.01)
            assert handle.is_running

            # Dispatch UPDATE_RISK_CONFIG, KILL_SWITCH, and RESUME_TRADING inside the live loop
            res_cfg = await bridge.send_command(
                ControlCommand(
                    command_type="UPDATE_RISK_CONFIG",
                    payload={"max_drawdown_pct": "6.5"},
                ),
                timeout_secs=3.0,
            )
            assert res_cfg is not None
            assert res_cfg.success is True
            assert guard.config.max_drawdown_pct == Decimal("6.5")

            res_kill = await bridge.send_command(
                ControlCommand(
                    command_type="KILL_SWITCH",
                    payload={"reason": "unit-test-drill", "market_exit_all": True},
                ),
                timeout_secs=3.0,
            )
            assert res_kill is not None
            assert res_kill.success is True
            assert guard.kill_switch_triggered is True
            assert bridge.get_system()["risk_halted"] is True

            res_resume = await bridge.send_command(
                ControlCommand(
                    command_type="RESUME_TRADING",
                    payload={"reason": "drill-complete"},
                ),
                timeout_secs=3.0,
            )
            assert res_resume is not None
            assert res_resume.success is True
            assert guard.kill_switch_triggered is False
            assert hb_file.exists()
        finally:
            handle.stop()
            await run_task
            node.dispose()
            unregister_runtime_context(ctx_id)
            del cache, portfolio, handle, run_task, node
            gc.collect()

    # Proves clean dispose() + ref cleanup + gc.collect() permits building a second LiveNode
    await _run_cycle("001")
    await _run_cycle("002")
