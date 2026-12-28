"""Nautilus Quant Studio 24/7 Automated Trading Runtime package."""

from __future__ import annotations

from nt_studio.runtime.alerter import (
    AlertManager,
    compute_dingtalk_signature,
    compute_feishu_signature,
)
from nt_studio.runtime.controller import (
    TOPIC_CONTROL_COMMAND,
    TOPIC_RISK_HALT,
    TOPIC_STRATEGY_PARAMS,
    TOPIC_STRATEGY_PAUSE,
    TOPIC_STRATEGY_SIGNALS,
    ControllerRuntimeContext,
    StudioController,
    StudioControllerConfig,
    get_runtime_context,
    make_external_stream_processor,
    register_runtime_context,
    unregister_runtime_context,
)
from nt_studio.runtime.engine_runner import (
    EngineLaunchOptions,
    StudioEngineRunner,
    build_local_exec_engine_config,
    build_production_exec_engine_config,
    build_production_msgbus_config,
    build_queue_monitor_config,
)
from nt_studio.runtime.models import (
    AlertConfig,
    AlertDispatchResult,
    AlertMessage,
    ChannelDeliveryResult,
    CommandResult,
    ControlCommand,
    ControlCommandType,
    EngineMode,
    EngineState,
    HeartbeatPayload,
    PortfolioRiskInput,
    RiskAction,
    RiskBreach,
    RiskEventRecord,
    RiskGuardConfig,
    RiskRule,
    RiskSeverity,
    RiskSnapshot,
    ns_to_iso,
    to_decimal,
    utc_day_key,
    utc_now_ns,
)
from nt_studio.runtime.risk_guard import PortfolioRiskGuard, highest_risk_action
from nt_studio.runtime.telemetry import TelemetryBridge
from nt_studio.runtime.watchdog import (
    CrashDecision,
    CrashLoopBreaker,
    EngineWatchdog,
    HeartbeatStatus,
    WatchdogConfig,
    check_heartbeat_file,
    check_heartbeat_redis,
)

__all__ = [
    # Models & helpers
    "AlertConfig",
    "AlertDispatchResult",
    "AlertMessage",
    "ChannelDeliveryResult",
    "CommandResult",
    "ControlCommand",
    "ControlCommandType",
    "EngineMode",
    "EngineState",
    "HeartbeatPayload",
    "PortfolioRiskInput",
    "RiskAction",
    "RiskBreach",
    "RiskEventRecord",
    "RiskGuardConfig",
    "RiskRule",
    "RiskSeverity",
    "RiskSnapshot",
    "ns_to_iso",
    "to_decimal",
    "utc_day_key",
    "utc_now_ns",
    # Risk Guard
    "PortfolioRiskGuard",
    "highest_risk_action",
    # Telemetry
    "TelemetryBridge",
    # Controller
    "ControllerRuntimeContext",
    "StudioController",
    "StudioControllerConfig",
    "TOPIC_CONTROL_COMMAND",
    "TOPIC_RISK_HALT",
    "TOPIC_STRATEGY_PARAMS",
    "TOPIC_STRATEGY_PAUSE",
    "TOPIC_STRATEGY_SIGNALS",
    "get_runtime_context",
    "make_external_stream_processor",
    "register_runtime_context",
    "unregister_runtime_context",
    # Alerter
    "AlertManager",
    "compute_dingtalk_signature",
    "compute_feishu_signature",
    # Engine Runner
    "EngineLaunchOptions",
    "StudioEngineRunner",
    "build_local_exec_engine_config",
    "build_production_exec_engine_config",
    "build_production_msgbus_config",
    "build_queue_monitor_config",
    # Watchdog
    "CrashDecision",
    "CrashLoopBreaker",
    "EngineWatchdog",
    "HeartbeatStatus",
    "WatchdogConfig",
    "check_heartbeat_file",
    "check_heartbeat_redis",
]
