"""StudioController: NautilusTrader v2 Controller subclass for 24/7 automated risk & ops.

Runs strictly inside NautilusTrader's single-threaded core event loop:
- 1-second portfolio risk evaluation timer against live Portfolio & Cache
- 500ms telemetry aggregation timer pushing snapshots to TelemetryBridge / Redis Streams
- 50ms control-command poll timer draining UI/API commands without cross-thread RefCell violations
- Native subscriptions to runner QueueStateChanged and SocketStateChanged system events
- Automatic PAUSE_ENTRIES ("studio.risk.halt") and KILL_ALL (halt + market_exit_strategy)
- Non-blocking alert push and external watchdog heartbeat updates
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from nt_studio.compat.nautilus import (
    BINANCE_VENUE,
    ActorId,
    ClientId,
    Controller,
    DataActorConfig,
    ImportableStrategyConfig,
    PriceType,
    QueueState,
    QueueStateChanged,
    SocketState,
    SocketStateChanged,
    StrategyId,
    TimeEvent,
    Venue,
)
from nt_studio.runtime.models import (
    AlertMessage,
    CommandResult,
    ControlCommand,
    EngineMode,
    HeartbeatPayload,
    PortfolioRiskInput,
    RiskBreach,
    RiskGuardConfig,
    ns_to_iso,
    to_decimal,
    utc_now_ns,
)
from nt_studio.runtime.risk_guard import PortfolioRiskGuard, highest_risk_action
from nt_studio.runtime.telemetry import TelemetryBridge

TOPIC_RISK_HALT = "studio.risk.halt"
TOPIC_STRATEGY_PAUSE = "studio.strategy.pause"
TOPIC_STRATEGY_PARAMS = "studio.strategy.params"
TOPIC_STRATEGY_SIGNALS = "studio.strategy.signals"
TOPIC_CONTROL_COMMAND = "studio.control.command"

_TIMER_RISK = "studio.controller.risk"
_TIMER_TELEMETRY = "studio.controller.telemetry"
_TIMER_COMMANDS = "studio.controller.commands"

_ZERO = Decimal("0")


@dataclass
class ControllerRuntimeContext:
    """Process-local binding shared between StudioEngineRunner and StudioController."""

    context_id: str
    bridge: TelemetryBridge
    risk_guard: PortfolioRiskGuard
    mode: EngineMode = "local"
    environment: str = "SANDBOX"
    trader_id: str = "STUDIO-001"
    portfolio: Any | None = None
    cache: Any | None = None
    node_handle: Any | None = None
    strategy_ids: set[str] = field(default_factory=set)
    strategy_refs: dict[str, Any] = field(default_factory=dict)
    monitored_venues: list[str] = field(default_factory=lambda: ["BINANCE"])
    heartbeat_path: Path | None = None
    redis_url: str | None = None
    redis_telemetry_stream: str = "studio:telemetry"
    redis_heartbeat_key: str = "nt_studio:engine:heartbeat"
    started_monotonic: float = field(default_factory=time.monotonic)
    controller_instance: StudioController | None = None


_CONTEXT_LOCK = threading.RLock()
_CONTEXT_REGISTRY: dict[str, ControllerRuntimeContext] = {}


def register_runtime_context(ctx: ControllerRuntimeContext) -> None:
    """Register a runtime context before LiveNodeBuilder instantiates StudioController."""
    with _CONTEXT_LOCK:
        _CONTEXT_REGISTRY[ctx.context_id] = ctx


def get_runtime_context(context_id: str) -> ControllerRuntimeContext | None:
    """Look up a registered runtime context by context_id."""
    with _CONTEXT_LOCK:
        return _CONTEXT_REGISTRY.get(context_id)


def unregister_runtime_context(context_id: str) -> None:
    """Remove a runtime context after LiveNode disposal to avoid reference retention."""
    with _CONTEXT_LOCK:
        ctx = _CONTEXT_REGISTRY.pop(context_id, None)
        if ctx is not None:
            ctx.portfolio = None
            ctx.cache = None
            ctx.node_handle = None
            ctx.controller_instance = None
            ctx.strategy_refs.clear()


class StudioControllerConfig(DataActorConfig):
    """Configuration for StudioController (compatible with direct & ImportableControllerConfig)."""

    def __new__(
        cls,
        *,
        actor_id: ActorId | str | None = None,
        log_events: bool = True,
        log_commands: bool = True,
        **_kwargs: Any,
    ) -> StudioControllerConfig:
        resolved_id = ActorId(actor_id) if isinstance(actor_id, str) else actor_id
        return super().__new__(
            cls,
            actor_id=resolved_id,
            log_events=log_events,
            log_commands=log_commands,
        )

    def __init__(
        self,
        *,
        actor_id: ActorId | str | None = None,
        log_events: bool = True,
        log_commands: bool = True,
        context_id: str = "default",
        mode: str = "local",
        risk_interval_secs: float = 1.0,
        telemetry_interval_ms: int = 500,
        command_poll_interval_ms: int = 50,
        heartbeat_interval_secs: float = 2.0,
        equity_sample_interval_secs: float = 5.0,
        heartbeat_path: str | None = None,
        redis_url: str | None = None,
        monitored_venues: list[str] | None = None,
        **_kwargs: Any,
    ) -> None:
        super().__init__()
        self.context_id = str(context_id)
        self.mode = str(mode)
        self.risk_interval_secs = max(0.2, float(risk_interval_secs))
        self.telemetry_interval_ms = max(100, int(telemetry_interval_ms))
        self.command_poll_interval_ms = max(10, int(command_poll_interval_ms))
        self.heartbeat_interval_secs = max(0.5, float(heartbeat_interval_secs))
        self.equity_sample_interval_secs = max(1.0, float(equity_sample_interval_secs))
        self.heartbeat_path = heartbeat_path
        self.redis_url = redis_url
        self.monitored_venues = list(monitored_venues) if monitored_venues else ["BINANCE"]


class StudioController(Controller):
    """NautilusTrader v2 Controller supervising portfolio risk, strategies, and telemetry."""

    def __init__(self, config: StudioControllerConfig | None = None) -> None:
        resolved_cfg = config or StudioControllerConfig(actor_id="STUDIO-CTRL-001")
        super().__init__(resolved_cfg)

        self._studio_cfg: StudioControllerConfig = resolved_cfg
        ctx = get_runtime_context(resolved_cfg.context_id)
        if ctx is None:
            ctx = ControllerRuntimeContext(
                context_id=resolved_cfg.context_id,
                bridge=TelemetryBridge(),
                risk_guard=PortfolioRiskGuard(),
                mode="production" if resolved_cfg.mode == "production" else "local",
                monitored_venues=list(resolved_cfg.monitored_venues),
                heartbeat_path=(
                    Path(resolved_cfg.heartbeat_path) if resolved_cfg.heartbeat_path else None
                ),
                redis_url=resolved_cfg.redis_url,
            )
            register_runtime_context(ctx)

        self._ctx: ControllerRuntimeContext = ctx
        self._ctx.controller_instance = self

        self._strategy_status: dict[str, str] = {}
        self._strategy_paused: dict[str, bool] = {}
        self._strategy_signals: dict[str, dict[str, Any]] = {}
        self._seen_fill_ids: set[str] = set()
        self._last_equity_sample_mono: float = 0.0
        self._last_heartbeat_mono: float = 0.0
        self._last_breach_keys: set[tuple[str, str]] = set()
        self._redis_client: Any | None = None
        self._running: bool = False

    @property
    def portfolio(self) -> Any | None:
        """Return live Portfolio reference bound on the engine event loop thread."""
        return self._ctx.portfolio

    @property
    def bridge(self) -> TelemetryBridge:
        return self._ctx.bridge

    @property
    def risk_guard(self) -> PortfolioRiskGuard:
        return self._ctx.risk_guard

    # ------------------------------------------------------------------
    # Component Lifecycle Hooks
    # ------------------------------------------------------------------

    def on_start(self) -> None:
        """Register timers, system health subscriptions, and topic handlers."""
        self._running = True
        self._ctx.started_monotonic = time.monotonic()

        self.clock.set_timer(
            _TIMER_RISK,
            timedelta(seconds=self._studio_cfg.risk_interval_secs),
            callback=self._on_risk_timer,
        )
        self.clock.set_timer(
            _TIMER_TELEMETRY,
            timedelta(milliseconds=self._studio_cfg.telemetry_interval_ms),
            callback=self._on_telemetry_timer,
        )
        self.clock.set_timer(
            _TIMER_COMMANDS,
            timedelta(milliseconds=self._studio_cfg.command_poll_interval_ms),
            callback=self._on_command_timer,
        )

        # Subscribe to Nautilus v2 live runner queue pressure and adapter socket state
        self.subscribe_queue_state(priority=50)
        self.subscribe_socket_state(priority=50)

        # Subscribe to internal strategy signal telemetry & external command topic
        self.subscribe_topic(TOPIC_STRATEGY_SIGNALS, self._on_strategy_signals_message)
        self.subscribe_topic(TOPIC_CONTROL_COMMAND, self._on_topic_command_message)

        # Initialize tracked strategy registry from cache + context
        self._refresh_known_strategies()

        self._ctx.bridge.update_system(
            {
                "mode": self._ctx.mode,
                "environment": self._ctx.environment,
                "engine_state": "RUNNING",
                "uptime_secs": 0.0,
                "active_strategies": len(self._active_strategy_ids()),
                "risk_halted": (
                    self._ctx.risk_guard.entries_paused
                    or self._ctx.risk_guard.kill_switch_triggered
                ),
                "kill_switch_reason": self._ctx.risk_guard.halt_reason,
                "queue_warnings": self._ctx.risk_guard.queue_warning_count,
            }
        )
        self._ctx.bridge.append_log(
            "INFO",
            "StudioController",
            f"StudioController started in {self._ctx.mode} mode ({self._ctx.environment})",
        )
        self._write_heartbeat(force=True)
        self.log.info(
            f"StudioController started (context={self._ctx.context_id}, mode={self._ctx.mode})"
        )

    def on_stop(self) -> None:
        """Cancel timers, release subscriptions, and flush final heartbeat."""
        self._running = False
        for timer_name in (_TIMER_RISK, _TIMER_TELEMETRY, _TIMER_COMMANDS):
            with contextlib.suppress(Exception):
                self.clock.cancel_timer(timer_name)

        for unsub in (self.unsubscribe_queue_state, self.unsubscribe_socket_state):
            with contextlib.suppress(Exception):
                unsub()

        for topic, handler in (
            (TOPIC_STRATEGY_SIGNALS, self._on_strategy_signals_message),
            (TOPIC_CONTROL_COMMAND, self._on_topic_command_message),
        ):
            with contextlib.suppress(Exception):
                self.unsubscribe_topic(topic, handler)

        self._ctx.bridge.update_system({"engine_state": "STOPPING"})
        self._ctx.bridge.append_log("INFO", "StudioController", "StudioController stopping")
        self._write_heartbeat(force=True, engine_state="STOPPING")
        self._close_redis_client()
        self.log.info("StudioController stopped")

    def on_degrade(self) -> None:
        self._ctx.bridge.update_system({"engine_state": "DEGRADED"})
        self._ctx.bridge.append_log("WARNING", "StudioController", "StudioController degraded")
        self._ctx.bridge.enqueue_alert(
            AlertMessage(
                rule="CONTROLLER_DEGRADED",
                severity="WARNING",
                title="StudioController Degraded",
                body="Nautilus StudioController entered DEGRADED state.",
            )
        )

    def on_fault(self) -> None:
        self._ctx.bridge.update_system({"engine_state": "ERROR"})
        self._ctx.bridge.append_log("ERROR", "StudioController", "StudioController faulted")
        self._ctx.bridge.enqueue_alert(
            AlertMessage(
                rule="CONTROLLER_FAULTED",
                severity="CRITICAL",
                title="StudioController Faulted",
                body="Nautilus StudioController entered FAULTED state.",
            )
        )

    # ------------------------------------------------------------------
    # Nautilus v2 System Event Handlers
    # ------------------------------------------------------------------

    def on_queue_state(self, event: QueueStateChanged) -> None:
        """Handle runner queue pressure transitions from QueueMonitorConfig."""
        state_str = "TRIGGERED" if event.state == QueueState.TRIGGERED else "CLEARED"
        channel_str = str(getattr(event.channel, "name", event.channel))
        condition_str = str(getattr(event.condition, "name", event.condition))

        breach = self._ctx.risk_guard.record_queue_state(
            channel_str,
            condition_str,
            state_str,
            queue_depth=int(event.queue_depth),
            mean_dispatch_ns=int(event.mean_dispatch_ns),
            ts_ns=int(event.ts_event) or utc_now_ns(),
        )
        self._ctx.bridge.update_system(
            {"queue_warnings": self._ctx.risk_guard.queue_warning_count}
        )
        self._ctx.bridge.append_log(
            "WARNING" if state_str == "TRIGGERED" else "INFO",
            "QueueMonitor",
            (
                f"Queue {channel_str} {condition_str} -> {state_str} "
                f"(depth={event.queue_depth}, mean_dispatch_ns={event.mean_dispatch_ns})"
            ),
        )
        if breach is not None:
            self._handle_breaches([breach])

    def on_socket_state(self, event: SocketStateChanged) -> None:
        """Handle adapter WebSocket/TCP connectivity state changes."""
        client_str = str(event.client_id)
        endpoint_str = str(event.endpoint)
        connected = event.state == SocketState.CONNECTED
        state_str = "CONNECTED" if connected else "DISCONNECTED"

        client_upper = f"{client_str}:{endpoint_str}".upper()
        sys_patch: dict[str, Any] = {}
        if "SPOT" in client_upper:
            sys_patch["binance_spot_connected"] = connected
        if "FUTURES" in client_upper or "FAPI" in client_upper or "USDM" in client_upper:
            sys_patch["binance_futures_connected"] = connected
        if not sys_patch and "BINANCE" in client_upper:
            sys_patch["binance_spot_connected"] = connected
        if sys_patch:
            self._ctx.bridge.update_system(sys_patch)

        self._ctx.bridge.append_log(
            "INFO" if connected else "WARNING",
            "SocketMonitor",
            f"Socket {client_str}/{endpoint_str} -> {state_str}",
        )

        breach = self._ctx.risk_guard.record_socket_state(
            client_str,
            endpoint_str,
            state_str,
            ts_ns=int(event.ts_event) or utc_now_ns(),
        )
        if breach is not None:
            self._handle_breaches([breach])

    # ------------------------------------------------------------------
    # Periodic Core-Loop Timers (1s Risk / 500ms Telemetry / 50ms Commands)
    # ------------------------------------------------------------------

    def _on_risk_timer(self, event: TimeEvent) -> None:
        ts_ns = int(event.ts_event) or utc_now_ns()
        try:
            sample = self._collect_risk_input(ts_ns)
            breaches = self._ctx.risk_guard.evaluate(sample)
            snap = self._ctx.risk_guard.snapshot(ts_ns)
            snap_dict = snap.model_dump(mode="json")
            self._ctx.bridge.update_risk(snap_dict)
            self._publish_redis_telemetry("risk", snap_dict)

            if breaches:
                self._handle_breaches(breaches)
            else:
                self._last_breach_keys.clear()
        except Exception as exc:
            # Use warning rather than log.error so transient issues do not trip shutdown_on_error
            self.log.warning(f"StudioController risk evaluation warning: {exc}")
            self._ctx.bridge.append_log(
                "WARNING",
                "RiskGuard",
                f"Risk evaluation tick warning: {exc}",
            )

        self._write_heartbeat(force=False)

    def _on_telemetry_timer(self, event: TimeEvent) -> None:
        ts_ns = int(event.ts_event) or utc_now_ns()
        try:
            self._aggregate_and_publish_telemetry(ts_ns)
        except Exception as exc:
            self.log.warning(f"StudioController telemetry aggregation warning: {exc}")

    def _on_command_timer(self, _event: TimeEvent) -> None:
        commands = self._ctx.bridge.drain_commands()
        for cmd in commands:
            try:
                self.execute_command(cmd)
            except Exception as exc:
                self.log.warning(f"Unhandled error executing command {cmd.command_type}: {exc}")
                self._ctx.bridge.record_command_result(
                    CommandResult(
                        command_id=cmd.command_id,
                        command_type=cmd.command_type,
                        success=False,
                        message=str(exc),
                    )
                )

    # ------------------------------------------------------------------
    # Risk Enforcement Actions
    # ------------------------------------------------------------------

    def _handle_breaches(self, breaches: list[RiskBreach]) -> None:
        if not breaches:
            return

        action = highest_risk_action(breaches)
        new_breaches: list[RiskBreach] = []
        for breach in breaches:
            key = (breach.rule, breach.action)
            if key not in self._last_breach_keys or breach.action == "KILL_ALL":
                new_breaches.append(breach)
                self._last_breach_keys.add(key)

        for breach in new_breaches:
            event_rec = breach.to_event_record()
            self._ctx.bridge.append_risk_event(event_rec)
            self._publish_redis_telemetry("risk_event", event_rec.model_dump(mode="json"))
            self._ctx.bridge.append_log(
                "ERROR" if breach.severity == "CRITICAL" else "WARNING",
                "RiskGuard",
                f"[{breach.rule} -> {breach.action}] {breach.message}",
            )
            self.log.warning(
                f"RiskGuard breach [{breach.rule} -> {breach.action}]: {breach.message}"
            )

        primary = max(
            breaches,
            key=lambda b: {"WARN": 1, "PAUSE_ENTRIES": 2, "KILL_ALL": 3}[b.action],
        )

        if action == "PAUSE_ENTRIES":
            halt_payload = {
                "paused": True,
                "action": "PAUSE_ENTRIES",
                "rule": primary.rule,
                "reason": primary.message,
                "ts_ns": primary.ts_ns,
            }
            self.publish_message(TOPIC_RISK_HALT, halt_payload)
            self._ctx.bridge.update_system(
                {
                    "risk_halted": True,
                    "kill_switch_reason": primary.message,
                }
            )
            if new_breaches:
                self._ctx.bridge.enqueue_alert(
                    AlertMessage(
                        rule=primary.rule,
                        severity=primary.severity,
                        title=f"Risk Guard Paused Entries ({primary.rule})",
                        body=primary.message,
                        details=primary.details,
                        ts_ns=primary.ts_ns,
                    )
                )

        elif action == "KILL_ALL":
            halt_payload = {
                "paused": True,
                "action": "KILL_ALL",
                "rule": primary.rule,
                "reason": primary.message,
                "ts_ns": primary.ts_ns,
            }
            self.publish_message(TOPIC_RISK_HALT, halt_payload)
            exited = self._market_exit_all_strategies(primary.message)
            self._ctx.bridge.update_system(
                {
                    "risk_halted": True,
                    "kill_switch_reason": primary.message,
                }
            )
            self._ctx.bridge.enqueue_alert(
                AlertMessage(
                    rule=primary.rule,
                    severity="CRITICAL",
                    title=f"KILL SWITCH TRIGGERED ({primary.rule})",
                    body=(
                        f"{primary.message}\n"
                        f"Initiated market exit on {len(exited)} strategies: "
                        f"{', '.join(exited) if exited else 'none'}"
                    ),
                    details={**primary.details, "exited_strategies": exited},
                    ts_ns=primary.ts_ns,
                )
            )

        elif action == "WARN" and new_breaches:
            self._ctx.bridge.enqueue_alert(
                AlertMessage(
                    rule=primary.rule,
                    severity="WARNING",
                    title=f"Risk Guard Warning ({primary.rule})",
                    body=primary.message,
                    details=primary.details,
                    ts_ns=primary.ts_ns,
                )
            )

    # ------------------------------------------------------------------
    # Control Command Dispatch (Single-Threaded Core Loop Safe)
    # ------------------------------------------------------------------

    def execute_command(self, cmd: ControlCommand) -> CommandResult:
        """Execute a ControlCommand safely inside the Nautilus core event loop thread."""
        ctype = cmd.command_type
        payload = cmd.payload
        now_ns = utc_now_ns()

        try:
            if ctype == "START_STRATEGY":
                sid = str(payload["strategy_id"])
                self.start_strategy(StrategyId(sid))
                self._ctx.strategy_ids.add(sid)
                self._strategy_status[sid] = "RUNNING"
                self._ctx.bridge.upsert_strategy(sid, {"status": "RUNNING", "ts_ns": now_ns})
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=True,
                    message=f"Strategy {sid} started",
                    data={"strategy_id": sid, "status": "RUNNING"},
                )

            elif ctype == "STOP_STRATEGY":
                sid = str(payload["strategy_id"])
                self.stop_strategy(StrategyId(sid))
                self._strategy_status[sid] = "STOPPED"
                self._ctx.bridge.upsert_strategy(sid, {"status": "STOPPED", "ts_ns": now_ns})
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=True,
                    message=f"Strategy {sid} stopped",
                    data={"strategy_id": sid, "status": "STOPPED"},
                )

            elif ctype in ("PAUSE_STRATEGY_ENTRIES", "RESUME_STRATEGY_ENTRIES"):
                sid = str(payload["strategy_id"])
                paused = ctype == "PAUSE_STRATEGY_ENTRIES"
                reason = str(payload.get("reason", "Operator toggle"))
                self._strategy_paused[sid] = paused
                self.publish_message(
                    TOPIC_STRATEGY_PAUSE,
                    {"strategy_id": sid, "paused": paused, "reason": reason, "ts_ns": now_ns},
                )
                self._ctx.bridge.upsert_strategy(
                    sid,
                    {"entries_paused": paused, "ts_ns": now_ns},
                )
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=True,
                    message=f"Strategy {sid} entries_paused={paused}",
                    data={"strategy_id": sid, "entries_paused": paused},
                )

            elif ctype == "MARKET_EXIT":
                sid = payload.get("strategy_id")
                reason = str(payload.get("reason", "Operator market exit"))
                if sid and str(sid) != "*":
                    sid_str = str(sid)
                    self.market_exit_strategy(StrategyId(sid_str))
                    self._strategy_status[sid_str] = "STOPPED"
                    self._ctx.bridge.upsert_strategy(
                        sid_str,
                        {"status": "STOPPED", "ts_ns": now_ns},
                    )
                    exited = [sid_str]
                else:
                    exited = self._market_exit_all_strategies(reason)
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=True,
                    message=f"Market exit triggered for {len(exited)} strategy(ies)",
                    data={"exited_strategies": exited},
                )

            elif ctype == "CREATE_STRATEGY":
                strategy_path = str(payload["strategy_path"])
                config_path = str(payload["config_path"])
                config_dict = dict(payload.get("config") or {})
                start_now = bool(payload.get("start", True))
                importable = ImportableStrategyConfig(
                    strategy_path=strategy_path,
                    config_path=config_path,
                    config=config_dict,
                )
                created_id = self.create_strategy_from_config(importable, start=start_now)
                sid_str = str(created_id)
                self._ctx.strategy_ids.add(sid_str)
                status = "RUNNING" if start_now else "STOPPED"
                self._strategy_status[sid_str] = status
                self._ctx.bridge.upsert_strategy(
                    sid_str,
                    {"strategy_id": sid_str, "status": status, "ts_ns": now_ns},
                )
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=True,
                    message=f"Created strategy {sid_str} (start={start_now})",
                    data={"strategy_id": sid_str, "status": status},
                )

            elif ctype == "REMOVE_STRATEGY":
                sid = str(payload["strategy_id"])
                self.remove_strategy(StrategyId(sid))
                self._ctx.strategy_ids.discard(sid)
                self._strategy_status.pop(sid, None)
                self._strategy_paused.pop(sid, None)
                self._strategy_signals.pop(sid, None)
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=True,
                    message=f"Removed strategy {sid}",
                    data={"strategy_id": sid},
                )

            elif ctype == "UPDATE_STRATEGY_PARAMS":
                sid = str(payload["strategy_id"])
                params = dict(payload.get("params") or {})
                self.publish_message(
                    TOPIC_STRATEGY_PARAMS,
                    {"strategy_id": sid, "params": params, "ts_ns": now_ns},
                )
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=True,
                    message=f"Dispatched parameter update to {sid}",
                    data={"strategy_id": sid, "params": params},
                )

            elif ctype == "UPDATE_RISK_CONFIG":
                new_cfg = RiskGuardConfig.model_validate(payload)
                self._ctx.risk_guard.update_config(new_cfg)
                snap = self._ctx.risk_guard.snapshot(now_ns).model_dump(mode="json")
                self._ctx.bridge.update_risk(snap)
                self._ctx.bridge.append_log(
                    "INFO",
                    "RiskGuard",
                    "Portfolio risk guardrail configuration updated",
                )
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=True,
                    message="Risk guard configuration updated",
                    data={"config": new_cfg.model_dump(mode="json")},
                )

            elif ctype == "KILL_SWITCH":
                reason = str(payload.get("reason", "Operator emergency kill switch"))
                market_exit_all = bool(payload.get("market_exit_all", True))
                breach = self._ctx.risk_guard.trigger_kill_switch(reason, ts_ns=now_ns)
                self.publish_message(
                    TOPIC_RISK_HALT,
                    {
                        "paused": True,
                        "action": "KILL_ALL",
                        "rule": "MANUAL_KILL_SWITCH",
                        "reason": reason,
                        "ts_ns": now_ns,
                    },
                )
                exited = self._market_exit_all_strategies(reason) if market_exit_all else []
                event_rec = breach.to_event_record()
                self._ctx.bridge.append_risk_event(event_rec)
                self._ctx.bridge.update_risk(
                    self._ctx.risk_guard.snapshot(now_ns).model_dump(mode="json")
                )
                self._ctx.bridge.update_system(
                    {"risk_halted": True, "kill_switch_reason": reason}
                )
                self._ctx.bridge.enqueue_alert(
                    AlertMessage(
                        rule="MANUAL_KILL_SWITCH",
                        severity="CRITICAL",
                        title="Manual Emergency Kill Switch Activated",
                        body=(
                            f"Reason: {reason}\n"
                            f"market_exit_all={market_exit_all}, exited={exited}"
                        ),
                        details={"exited_strategies": exited, "reason": reason},
                        ts_ns=now_ns,
                    )
                )
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=True,
                    message=f"Kill switch activated ({len(exited)} strategies market-exited)",
                    data={"exited_strategies": exited, "event_id": event_rec.event_id},
                )

            elif ctype == "RESUME_TRADING":
                reason = str(payload.get("reason", "Operator resumed trading"))
                self._ctx.risk_guard.resume_trading(reason)
                self._last_breach_keys.clear()
                self.publish_message(
                    TOPIC_RISK_HALT,
                    {
                        "paused": False,
                        "action": "RESUME",
                        "reason": reason,
                        "ts_ns": now_ns,
                    },
                )
                self._ctx.bridge.update_risk(
                    self._ctx.risk_guard.snapshot(now_ns).model_dump(mode="json")
                )
                self._ctx.bridge.update_system(
                    {
                        "risk_halted": False,
                        "kill_switch_reason": None,
                        "queue_warnings": 0,
                    }
                )
                self._ctx.bridge.append_risk_event(
                    {
                        "rule": "RESUME_TRADING",
                        "severity": "INFO",
                        "action": "WARN",
                        "message": f"Trading resumed: {reason}",
                        "ts_ns": now_ns,
                        "ts_iso": ns_to_iso(now_ns),
                    }
                )
                self._ctx.bridge.append_log("INFO", "RiskGuard", f"Trading resumed: {reason}")
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=True,
                    message=f"Trading resumed: {reason}",
                    data={"risk_halted": False},
                )

            elif ctype == "RECONNECT_SOCKET":
                client_id = str(payload["client_id"])
                endpoint = str(payload["endpoint"])
                self.reconnect_socket(ClientId(client_id), endpoint)
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=True,
                    message=f"Requested socket reconnect for {client_id}/{endpoint}",
                    data={"client_id": client_id, "endpoint": endpoint},
                )

            else:
                result = CommandResult(
                    command_id=cmd.command_id,
                    command_type=ctype,
                    success=False,
                    message=f"Unsupported command_type: {ctype}",
                )

        except Exception as exc:
            self.log.warning(f"Command {ctype} failed: {exc}")
            self._ctx.bridge.append_log(
                "WARNING", "StudioController", f"Command {ctype} failed: {exc}"
            )
            result = CommandResult(
                command_id=cmd.command_id,
                command_type=ctype,
                success=False,
                message=str(exc),
            )

        self._ctx.bridge.record_command_result(result)
        return result

    # ------------------------------------------------------------------
    # Internal Helpers: Data Extraction, Telemetry, Heartbeat
    # ------------------------------------------------------------------

    def _on_strategy_signals_message(self, message: object) -> None:
        if not isinstance(message, dict):
            return
        sid = message.get("strategy_id")
        signals = message.get("signals")
        if sid and isinstance(signals, dict):
            self._strategy_signals[str(sid)] = dict(signals)

    def _on_topic_command_message(self, message: object) -> None:
        if isinstance(message, ControlCommand):
            self.execute_command(message)
        elif isinstance(message, dict) and "command_type" in message:
            try:
                self.execute_command(ControlCommand.model_validate(message))
            except Exception as exc:
                self.log.warning(f"Invalid topic control command: {exc}")

    def _refresh_known_strategies(self) -> None:
        try:
            for sid in self.cache.strategy_ids():
                sid_str = str(sid)
                self._ctx.strategy_ids.add(sid_str)
                self._strategy_status.setdefault(sid_str, "RUNNING")
        except Exception:
            pass

    def _active_strategy_ids(self) -> list[str]:
        self._refresh_known_strategies()
        return sorted(
            sid
            for sid in self._ctx.strategy_ids
            if self._strategy_status.get(sid, "RUNNING") != "STOPPED"
        )

    def _market_exit_all_strategies(self, reason: str) -> list[str]:
        exited: list[str] = []
        for sid in self._active_strategy_ids():
            try:
                self.market_exit_strategy(StrategyId(sid))
                self._strategy_status[sid] = "STOPPED"
                exited.append(sid)
            except Exception as exc:
                self.log.warning(f"market_exit_strategy({sid}) failed during '{reason}': {exc}")
        return exited

    def _resolve_venues(self) -> list[Venue]:
        venues: list[Venue] = []
        for name in self._ctx.monitored_venues:
            with contextlib.suppress(Exception):
                venues.append(Venue(name))
        if not venues:
            venues.append(BINANCE_VENUE)
        return venues

    def _collect_risk_input(self, ts_ns: int) -> PortfolioRiskInput:
        total_equity = _ZERO
        available = _ZERO
        used_margin = _ZERO
        total_notional = _ZERO
        unrealized_pnl = _ZERO
        realized_pnl = _ZERO
        margin_ratio_pct: Decimal | None = None

        cache = self.cache
        portfolio = self.portfolio

        # Extract account equity, free balance, and margin usage across monitored venues
        for venue in self._resolve_venues():
            account = None
            if portfolio is not None:
                try:
                    account = portfolio.account(venue=venue)
                except Exception:
                    account = None
            if account is None:
                try:
                    account = cache.account_for_venue(venue)
                except Exception:
                    account = None

            if account is not None:
                eq_val, free_val, margin_val = _extract_account_usdt_metrics(account)
                total_equity += eq_val
                available += free_val
                used_margin += margin_val

            if portfolio is not None:
                try:
                    upnls = portfolio.unrealized_pnls(venue=venue) or {}
                    unrealized_pnl += _sum_money_dict(upnls)
                except Exception:
                    pass
                try:
                    rpnls = portfolio.realized_pnls(venue=venue) or {}
                    realized_pnl += _sum_money_dict(rpnls)
                except Exception:
                    pass

        # Compute total notional exposure from open positions
        open_positions = _safe_call(cache.positions_open, default=[])
        open_orders = _safe_call(cache.orders_open, default=[])
        quote_timestamps: dict[str, int] = {}

        for pos in open_positions:
            inst_id = pos.instrument_id
            last_px = _latest_instrument_price(cache, inst_id)
            if last_px is not None:
                try:
                    notional = pos.notional_value(last_px)
                    total_notional += abs(to_decimal(notional.as_decimal()))
                except Exception:
                    qty_dec = abs(to_decimal(str(pos.quantity)))
                    total_notional += qty_dec * to_decimal(str(last_px))
            else:
                qty_dec = abs(to_decimal(str(pos.quantity)))
                avg_px = to_decimal(pos.avg_px_open)
                total_notional += qty_dec * avg_px

        # Track latest quote timestamps for cached instruments
        for inst_id in _safe_call(cache.instrument_ids, default=[]):
            quote = _safe_call(cache.quote, inst_id, default=None)
            if quote is not None:
                q_ts = int(getattr(quote, "ts_event", 0) or getattr(quote, "ts_init", 0))
                if q_ts > 0:
                    quote_timestamps[str(inst_id)] = q_ts

        # Include unrealized PnL into equity if balance is not yet marked-to-market
        effective_equity = total_equity + unrealized_pnl if total_equity > _ZERO else total_equity
        if used_margin > _ZERO and effective_equity >= _ZERO:
            margin_ratio_pct = (effective_equity / used_margin) * Decimal("100")

        return PortfolioRiskInput(
            total_equity_usdt=effective_equity,
            available_balance_usdt=available,
            used_margin_usdt=used_margin,
            total_notional_usdt=total_notional,
            futures_margin_ratio_pct=margin_ratio_pct,
            unrealized_pnl_usdt=unrealized_pnl,
            realized_pnl_usdt=realized_pnl,
            open_positions_count=len(open_positions),
            open_orders_count=len(open_orders),
            ts_ns=ts_ns,
            quote_timestamps_ns=quote_timestamps or None,
        )

    def _aggregate_and_publish_telemetry(self, ts_ns: int) -> None:
        cache = self.cache
        risk = self._ctx.risk_guard
        now_mono = time.monotonic()
        uptime = max(0.0, now_mono - self._ctx.started_monotonic)

        open_positions = _safe_call(cache.positions_open, default=[])
        open_orders = _safe_call(cache.orders_open, default=[])
        closed_orders = _safe_call(cache.orders_closed, default=[])

        pos_rows = [_serialize_position(cache, p, ts_ns) for p in open_positions]
        order_rows = [_serialize_order(o, ts_ns) for o in open_orders]
        # Append recent closed orders (bounded to 100) for ledger visibility
        for closed in closed_orders[-100:]:
            order_rows.append(_serialize_order(closed, ts_ns))

        # Capture newly observed fills from positions
        all_positions = _safe_call(cache.positions, default=[])
        for pos in all_positions[-100:]:
            for fill in _safe_call(pos.events, default=[]):
                fill_key = str(getattr(fill, "trade_id", "") or getattr(fill, "event_id", ""))
                if fill_key and fill_key not in self._seen_fill_ids:
                    self._seen_fill_ids.add(fill_key)
                    if len(self._seen_fill_ids) > 10_000:
                        self._seen_fill_ids.clear()
                    fill_row = _serialize_fill(fill)
                    self._ctx.bridge.append_fill(fill_row)
                    self._publish_redis_telemetry("fill", fill_row)

        # Aggregate strategy telemetry
        self._refresh_known_strategies()
        strategies_map: dict[str, dict[str, Any]] = {}
        for sid in sorted(self._ctx.strategy_ids):
            ref = self._ctx.strategy_refs.get(sid)
            signals = dict(self._strategy_signals.get(sid, {}))
            entries_paused = self._strategy_paused.get(sid, False) or risk.entries_paused
            if ref is not None:
                ref_signals = getattr(ref, "live_signals", None)
                if isinstance(ref_signals, dict):
                    signals.update(ref_signals)
                if hasattr(ref, "entries_paused"):
                    entries_paused = bool(ref.entries_paused)
            strategies_map[sid] = {
                "strategy_id": sid,
                "status": self._strategy_status.get(sid, "RUNNING"),
                "entries_paused": entries_paused,
                "risk_halted": risk.entries_paused or risk.kill_switch_triggered,
                "live_signals": signals,
                "ts_ns": str(ts_ns),
                "ts_iso": ns_to_iso(ts_ns),
            }

        risk_snap = risk.snapshot(ts_ns)
        avail_est = max(
            _ZERO,
            risk_snap.current_equity_usdt - risk_snap.total_notional_usdt / Decimal("3"),
        )
        total_pos_pnl = sum(
            (
                Decimal(str(r.get("unrealized_pnl_usdt", 0)))
                + Decimal(str(r.get("realized_pnl_usdt", 0)))
                for r in pos_rows
            ),
            _ZERO,
        )
        summary_payload = {
            "total_equity_usdt": float(risk_snap.current_equity_usdt),
            "available_balance_usdt": float(avail_est),
            "used_margin_usdt": float(
                risk_snap.current_equity_usdt * Decimal("100") / risk_snap.futures_margin_ratio_pct
                if risk_snap.futures_margin_ratio_pct
                and risk_snap.futures_margin_ratio_pct > _ZERO
                else _ZERO
            ),
            "margin_ratio_pct": (
                float(risk_snap.futures_margin_ratio_pct)
                if risk_snap.futures_margin_ratio_pct is not None
                else 100.0
            ),
            "daily_pnl_usdt": float(risk_snap.daily_pnl_usdt),
            "daily_pnl_pct": float(risk_snap.daily_pnl_pct),
            "total_pnl_usdt": float(total_pos_pnl),
            "max_drawdown_pct": float(risk_snap.max_observed_drawdown_pct),
            "current_drawdown_pct": float(risk_snap.current_drawdown_pct),
            "active_positions_count": len(pos_rows),
            "open_orders_count": len(open_orders),
            "ts_ns": str(ts_ns),
            "ts_iso": ns_to_iso(ts_ns),
        }

        system_patch = {
            "mode": self._ctx.mode,
            "environment": self._ctx.environment,
            "engine_state": "RUNNING" if self._running else "STOPPED",
            "uptime_secs": round(uptime, 2),
            "active_strategies": len(self._active_strategy_ids()),
            "risk_halted": risk.entries_paused or risk.kill_switch_triggered,
            "kill_switch_reason": risk.halt_reason,
            "queue_warnings": risk.queue_warning_count,
            "ts_ns": str(ts_ns),
            "ts_iso": ns_to_iso(ts_ns),
        }

        self._ctx.bridge.update_system(system_patch)
        self._ctx.bridge.update_summary(summary_payload)
        self._ctx.bridge.update_positions(pos_rows)
        self._ctx.bridge.update_orders(order_rows)
        self._ctx.bridge.update_strategies(strategies_map)

        eq_interval = self._studio_cfg.equity_sample_interval_secs
        if (now_mono - self._last_equity_sample_mono) >= eq_interval:
            self._last_equity_sample_mono = now_mono
            if risk_snap.current_equity_usdt > _ZERO:
                self._ctx.bridge.append_equity_point(
                    equity_usdt=float(risk_snap.current_equity_usdt),
                    drawdown_pct=float(risk_snap.current_drawdown_pct),
                    daily_pnl_usdt=float(risk_snap.daily_pnl_usdt),
                    ts_ns=ts_ns,
                )

        if self._ctx.mode == "production":
            self._publish_redis_telemetry("system", system_patch)
            self._publish_redis_telemetry("summary", summary_payload)
            self._publish_redis_telemetry("positions", pos_rows)
            self._publish_redis_telemetry("orders", order_rows)
            self._publish_redis_telemetry("strategies", strategies_map)

    def _write_heartbeat(
        self,
        *,
        force: bool = False,
        engine_state: str | None = None,
    ) -> None:
        now_mono = time.monotonic()
        hb_interval = self._studio_cfg.heartbeat_interval_secs
        if not force and (now_mono - self._last_heartbeat_mono) < hb_interval:
            return
        self._last_heartbeat_mono = now_mono

        hb = HeartbeatPayload(
            pid=os.getpid(),
            trader_id=self._ctx.trader_id,
            environment=self._ctx.environment,
            mode=self._ctx.mode,
            engine_state=engine_state or ("RUNNING" if self._running else "STOPPED"),  # type: ignore[arg-type]
            uptime_secs=round(max(0.0, now_mono - self._ctx.started_monotonic), 2),
            active_strategies=len(self._active_strategy_ids()),
            risk_halted=(
                self._ctx.risk_guard.entries_paused
                or self._ctx.risk_guard.kill_switch_triggered
            ),
        )
        raw = hb.model_dump_json()

        if self._ctx.heartbeat_path is not None:
            try:
                _atomic_write_text(self._ctx.heartbeat_path, raw)
            except Exception as exc:
                self.log.warning(f"Failed writing heartbeat file: {exc}")

        if self._ctx.redis_url:
            client = self._get_redis_client()
            if client is not None:
                with contextlib.suppress(Exception):
                    client.set(self._ctx.redis_heartbeat_key, raw, ex=60)

    def _get_redis_client(self) -> Any | None:
        if not self._ctx.redis_url:
            return None
        if self._redis_client is not None:
            return self._redis_client
        try:
            import redis  # type: ignore[import-untyped]

            self._redis_client = redis.Redis.from_url(
                self._ctx.redis_url,
                socket_connect_timeout=1,
                socket_timeout=1,
            )
            return self._redis_client
        except Exception:
            return None

    def _close_redis_client(self) -> None:
        if self._redis_client is not None:
            with contextlib.suppress(Exception):
                self._redis_client.close()
            self._redis_client = None

    def _publish_redis_telemetry(self, slice_name: str, payload: Any) -> None:
        if self._ctx.mode != "production" or not self._ctx.redis_url:
            return
        client = self._get_redis_client()
        if client is None:
            return
        with contextlib.suppress(Exception):
            client.xadd(
                self._ctx.redis_telemetry_stream,
                {
                    "slice": slice_name,
                    "payload": json.dumps(payload, default=str),
                },
                maxlen=2_000,
                approximate=True,
            )


def make_external_stream_processor(
    ctx: ControllerRuntimeContext,
) -> Any:
    """Create a callback for LiveNode.add_stream_processor() to ingest Redis control commands."""

    def _on_external_payload(payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            return
        # Accept either flat ControlCommand dicts or wrapped external message envelopes
        inner = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        if "command_type" not in inner:
            return
        try:
            cmd = ControlCommand.model_validate(inner)
            ctx.bridge.enqueue_command(cmd)
        except Exception:
            pass

    return _on_external_payload


# ----------------------------------------------------------------------
# Safe Serialization & Extraction Utilities
# ----------------------------------------------------------------------


def _safe_call(fn: Any, *args: Any, default: Any = None) -> Any:
    try:
        return fn(*args)
    except Exception:
        return default


def _sum_money_dict(mapping: dict[Any, Any]) -> Decimal:
    total = _ZERO
    for money in mapping.values():
        try:
            total += to_decimal(money.as_decimal())
        except Exception:
            with contextlib.suppress(Exception):
                total += to_decimal(str(money).split()[0])
    return total


def _extract_account_usdt_metrics(account: Any) -> tuple[Decimal, Decimal, Decimal]:
    """Return (total_equity, free_balance, used_margin) in USDT/base currency."""
    total_val = _ZERO
    free_val = _ZERO
    used_margin = _ZERO

    balances_total = _safe_call(account.balances_total, default={}) or {}
    balances_free = _safe_call(account.balances_free, default={}) or {}
    balances_locked = _safe_call(account.balances_locked, default={}) or {}

    preferred = ("USDT", "USDC", "BUSD", "FDUSD", "USD")
    for cur, money in balances_total.items():
        code = getattr(cur, "code", str(cur)).upper()
        if code in preferred:
            total_val += _money_to_decimal(money)
    for cur, money in balances_free.items():
        code = getattr(cur, "code", str(cur)).upper()
        if code in preferred:
            free_val += _money_to_decimal(money)

    # Margin account initial + maintenance margin
    is_margin = hasattr(account, "is_margin_account") and _safe_call(
        account.is_margin_account, default=False
    )
    if is_margin:
        init_margins = _safe_call(account.initial_margins, default={}) or {}
        used_margin = _sum_money_dict(init_margins)
        if used_margin <= _ZERO:
            acct_init = _safe_call(account.account_initial_margins, default={}) or {}
            used_margin = _sum_money_dict(acct_init)
    if used_margin <= _ZERO:
        for cur, money in balances_locked.items():
            code = getattr(cur, "code", str(cur)).upper()
            if code in preferred:
                used_margin += _money_to_decimal(money)

    return total_val, free_val, used_margin


def _money_to_decimal(money: Any) -> Decimal:
    try:
        return to_decimal(money.as_decimal())
    except Exception:
        return to_decimal(str(money).split()[0])


def _latest_instrument_price(cache: Any, instrument_id: Any) -> Any | None:
    mark = _safe_call(cache.mark_price, instrument_id, default=None)
    if mark is not None and hasattr(mark, "value"):
        return mark.value
    for pt in (PriceType.MID, PriceType.LAST, PriceType.BID):
        px = _safe_call(cache.price, instrument_id, pt, default=None)
        if px is not None:
            return px
    return None


def _serialize_position(cache: Any, pos: Any, fallback_ts_ns: int) -> dict[str, Any]:
    inst_id = pos.instrument_id
    inst_str = str(inst_id)
    symbol_str = str(getattr(pos, "symbol", inst_str.split(".")[0]))
    product = "USD_M" if "-PERP" in symbol_str.upper() else "SPOT"
    last_px = _latest_instrument_price(cache, inst_id)
    mark_price = float(to_decimal(str(last_px))) if last_px is not None else float(pos.avg_px_open)
    qty = float(to_decimal(str(pos.quantity)))
    avg_open = float(pos.avg_px_open)
    notional = abs(qty * mark_price)

    upnl = 0.0
    if last_px is not None:
        upnl_money = _safe_call(pos.unrealized_pnl, last_px, default=None)
        if upnl_money is not None:
            upnl = float(_money_to_decimal(upnl_money))

    rpnl = 0.0
    rpnl_money = getattr(pos, "realized_pnl", None)
    if rpnl_money is not None:
        rpnl = float(_money_to_decimal(rpnl_money))

    ts_ns = int(getattr(pos, "ts_last", 0) or getattr(pos, "ts_opened", 0) or fallback_ts_ns)
    side_name = str(getattr(pos.side, "name", pos.side)).upper()
    if side_name not in ("LONG", "SHORT", "FLAT"):
        side_name = "LONG" if getattr(pos, "is_long", False) else "SHORT"

    return {
        "position_id": str(pos.id),
        "strategy_id": str(pos.strategy_id),
        "instrument_id": inst_str,
        "symbol": symbol_str.replace("-PERP", ""),
        "product": product,
        "side": side_name,
        "qty": qty,
        "avg_entry_price": avg_open,
        "mark_price": mark_price,
        "notional_usdt": round(notional, 4),
        "leverage": 1.0,
        "unrealized_pnl_usdt": round(upnl, 4),
        "realized_pnl_usdt": round(rpnl, 4),
        "liquidation_price": None,
        "reconciled": True,
        "ts_ns": str(ts_ns),
        "ts_iso": ns_to_iso(ts_ns),
    }


def _serialize_order(order: Any, fallback_ts_ns: int) -> dict[str, Any]:
    ts_ns = int(getattr(order, "ts_last", 0) or getattr(order, "ts_init", 0) or fallback_ts_ns)
    px = getattr(order, "price", None)
    side_name = str(getattr(order.side, "name", order.side)).upper()
    order_type = str(getattr(order.order_type, "name", order.order_type)).upper()
    tif = str(getattr(order.time_in_force, "name", order.time_in_force)).upper()
    status = str(getattr(order.status, "name", order.status)).upper()
    venue_oid = getattr(order, "venue_order_id", None)
    return {
        "client_order_id": str(order.client_order_id),
        "venue_order_id": str(venue_oid) if venue_oid is not None else None,
        "strategy_id": str(order.strategy_id),
        "instrument_id": str(order.instrument_id),
        "side": "BUY" if "BUY" in side_name else "SELL",
        "order_type": order_type,
        "time_in_force": tif,
        "price": float(to_decimal(str(px))) if px is not None else None,
        "qty": float(to_decimal(str(order.quantity))),
        "filled_qty": float(to_decimal(str(order.filled_qty))),
        "status": status,
        "reduce_only": bool(getattr(order, "is_reduce_only", False)),
        "reconciled": True,
        "ts_ns": str(ts_ns),
        "ts_iso": ns_to_iso(ts_ns),
    }


def _serialize_fill(fill: Any) -> dict[str, Any]:
    ts_ns = int(getattr(fill, "ts_event", 0) or getattr(fill, "ts_init", 0) or utc_now_ns())
    price = float(to_decimal(str(fill.last_px)))
    qty = float(to_decimal(str(fill.last_qty)))
    side_name = str(getattr(fill.order_side, "name", fill.order_side)).upper()
    liq = str(getattr(fill.liquidity_side, "name", fill.liquidity_side)).upper()
    comm = getattr(fill, "commission", None)
    comm_val = float(_money_to_decimal(comm)) if comm is not None else 0.0
    return {
        "fill_id": str(getattr(fill, "trade_id", "") or getattr(fill, "event_id", "")),
        "client_order_id": str(fill.client_order_id),
        "strategy_id": str(fill.strategy_id),
        "instrument_id": str(fill.instrument_id),
        "side": "BUY" if "BUY" in side_name else "SELL",
        "price": price,
        "qty": qty,
        "quote_qty": round(price * qty, 4),
        "commission_usdt": round(comm_val, 6),
        "liquidity": "MAKER" if "MAKER" in liq else "TAKER",
        "realized_pnl_usdt": 0.0,
        "ts_ns": str(ts_ns),
        "ts_iso": ns_to_iso(ts_ns),
    }


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
