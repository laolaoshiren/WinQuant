"""Shared runtime data models, enums, and nanosecond timestamp helpers."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

RiskSeverity = Literal["INFO", "WARNING", "CRITICAL"]
RiskAction = Literal["WARN", "PAUSE_ENTRIES", "KILL_ALL"]
RiskRule = Literal[
    "MAX_DRAWDOWN",
    "DAILY_LOSS_USDT",
    "DAILY_LOSS_PCT",
    "MAX_TOTAL_NOTIONAL",
    "MAX_LEVERAGE",
    "MIN_MARGIN_RATIO",
    "STALE_QUOTE",
    "SOCKET_DISCONNECT",
    "QUEUE_PRESSURE",
    "MANUAL_KILL_SWITCH",
]
ControlCommandType = Literal[
    "START_STRATEGY",
    "STOP_STRATEGY",
    "PAUSE_STRATEGY_ENTRIES",
    "RESUME_STRATEGY_ENTRIES",
    "MARKET_EXIT",
    "CREATE_STRATEGY",
    "REMOVE_STRATEGY",
    "UPDATE_STRATEGY_PARAMS",
    "UPDATE_RISK_CONFIG",
    "KILL_SWITCH",
    "RESUME_TRADING",
    "RECONNECT_SOCKET",
]
EngineMode = Literal["local", "production"]
EngineState = Literal[
    "STOPPED",
    "STARTING",
    "RUNNING",
    "DEGRADED",
    "STOPPING",
    "ERROR",
]


def utc_now_ns() -> int:
    """Return current UTC epoch timestamp in exact nanoseconds."""
    return time.time_ns()


def ns_to_iso(ts_ns: int) -> str:
    """Format an epoch nanosecond integer as ISO-8601 UTC with 9 fractional digits."""
    secs, nanos = divmod(int(ts_ns), 1_000_000_000)
    dt = datetime.fromtimestamp(secs, tz=UTC)
    return f"{dt.strftime('%Y-%m-%dT%H:%M:%S')}.{nanos:09d}Z"


def utc_day_key(ts_ns: int) -> str:
    """Return the UTC calendar date string (YYYY-MM-DD) for an epoch nanosecond timestamp."""
    secs = int(ts_ns) // 1_000_000_000
    return datetime.fromtimestamp(secs, tz=UTC).strftime("%Y-%m-%d")


def to_decimal(value: Decimal | int | float | str) -> Decimal:
    """Convert numeric or string input to exact Decimal without binary float drift."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    return Decimal(value)


class RiskGuardConfig(BaseModel):
    """Portfolio-level automated risk guardrails configuration."""

    enabled: bool = True
    max_drawdown_pct: Decimal = Field(default=Decimal("8.0"), gt=Decimal("0"), le=Decimal("100"))
    daily_loss_limit_usdt: Decimal = Field(default=Decimal("500"), gt=Decimal("0"))
    daily_loss_limit_pct: Decimal = Field(
        default=Decimal("4.0"),
        gt=Decimal("0"),
        le=Decimal("100"),
    )
    max_total_notional_usdt: Decimal = Field(default=Decimal("50000"), gt=Decimal("0"))
    max_leverage: Decimal = Field(default=Decimal("3.0"), gt=Decimal("0"), le=Decimal("125"))
    min_margin_ratio_pct: Decimal = Field(
        default=Decimal("15.0"),
        ge=Decimal("0"),
        le=Decimal("100"),
    )
    stale_quote_secs: int = Field(default=30, ge=1)
    auto_exit_on_disconnect: bool = False
    max_queue_warnings_before_halt: int = Field(default=5, ge=1)

    @field_validator(
        "max_drawdown_pct",
        "daily_loss_limit_usdt",
        "daily_loss_limit_pct",
        "max_total_notional_usdt",
        "max_leverage",
        "min_margin_ratio_pct",
        mode="before",
    )
    @classmethod
    def _coerce_decimal(cls, value: Any) -> Decimal:
        return to_decimal(value)


class RiskBreach(BaseModel):
    """Structured risk guardrail breach evaluation result."""

    rule: str
    severity: RiskSeverity
    message: str
    action: RiskAction
    metric_value: Decimal | None = None
    threshold_value: Decimal | None = None
    ts_ns: int = Field(default_factory=utc_now_ns)
    ts_iso: str = ""
    details: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _populate_iso(self) -> RiskBreach:
        if not self.ts_iso:
            self.ts_iso = ns_to_iso(self.ts_ns)
        return self

    def to_event_record(self, event_id: str | None = None) -> RiskEventRecord:
        """Convert this breach into a serializable audit event record."""
        return RiskEventRecord(
            event_id=event_id or uuid.uuid4().hex,
            rule=self.rule,
            severity=self.severity,
            action=self.action,
            message=self.message,
            metric_value=str(self.metric_value) if self.metric_value is not None else None,
            threshold_value=(
                str(self.threshold_value) if self.threshold_value is not None else None
            ),
            ts_ns=self.ts_ns,
            ts_iso=self.ts_iso,
            details=dict(self.details),
        )


class RiskEventRecord(BaseModel):
    """Chronological risk event audit entry for telemetry, UI, and persistence."""

    event_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    rule: str
    severity: RiskSeverity
    action: RiskAction
    message: str
    metric_value: str | None = None
    threshold_value: str | None = None
    ts_ns: int = Field(default_factory=utc_now_ns)
    ts_iso: str = ""
    details: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _populate_iso(self) -> RiskEventRecord:
        if not self.ts_iso:
            self.ts_iso = ns_to_iso(self.ts_ns)
        return self


class PortfolioRiskInput(BaseModel):
    """Deterministic portfolio state sample fed into PortfolioRiskGuard.evaluate()."""

    total_equity_usdt: Decimal
    available_balance_usdt: Decimal = Decimal("0")
    used_margin_usdt: Decimal = Decimal("0")
    total_notional_usdt: Decimal = Decimal("0")
    futures_margin_ratio_pct: Decimal | None = None
    unrealized_pnl_usdt: Decimal = Decimal("0")
    realized_pnl_usdt: Decimal = Decimal("0")
    open_positions_count: int = 0
    open_orders_count: int = 0
    ts_ns: int = Field(default_factory=utc_now_ns)
    quote_timestamps_ns: dict[str, int] | None = None

    @field_validator(
        "total_equity_usdt",
        "available_balance_usdt",
        "used_margin_usdt",
        "total_notional_usdt",
        "unrealized_pnl_usdt",
        "realized_pnl_usdt",
        mode="before",
    )
    @classmethod
    def _coerce_decimal(cls, value: Any) -> Decimal:
        return to_decimal(value)

    @field_validator("futures_margin_ratio_pct", mode="before")
    @classmethod
    def _coerce_optional_decimal(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return to_decimal(value)


class RiskSnapshot(BaseModel):
    """Live telemetry snapshot of PortfolioRiskGuard state and guardrail utilizations."""

    enabled: bool
    entries_paused: bool
    kill_switch_triggered: bool
    halt_reason: str | None = None
    hwm_equity_usdt: Decimal
    daily_start_equity_usdt: Decimal
    daily_utc_date: str
    current_equity_usdt: Decimal
    current_drawdown_pct: Decimal
    max_observed_drawdown_pct: Decimal
    daily_pnl_usdt: Decimal
    daily_pnl_pct: Decimal
    total_notional_usdt: Decimal
    effective_leverage: Decimal
    futures_margin_ratio_pct: Decimal | None = None
    queue_warning_count: int = 0
    disconnected_endpoints: list[str] = Field(default_factory=list)
    stale_instruments: list[str] = Field(default_factory=list)
    active_breaches: list[RiskBreach] = Field(default_factory=list)
    utilization: dict[str, float] = Field(default_factory=dict)
    ts_ns: int = Field(default_factory=utc_now_ns)
    ts_iso: str = ""

    @model_validator(mode="after")
    def _populate_iso(self) -> RiskSnapshot:
        if not self.ts_iso:
            self.ts_iso = ns_to_iso(self.ts_ns)
        return self


class ControlCommand(BaseModel):
    """Control-plane command dispatched safely into StudioController."""

    command_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    command_type: ControlCommandType
    payload: dict[str, Any] = Field(default_factory=dict)
    source: str = "api"
    ts_ns: int = Field(default_factory=utc_now_ns)
    ts_iso: str = ""

    @model_validator(mode="after")
    def _populate_iso(self) -> ControlCommand:
        if not self.ts_iso:
            self.ts_iso = ns_to_iso(self.ts_ns)
        return self


class CommandResult(BaseModel):
    """Result produced by StudioController after executing a ControlCommand."""

    command_id: str
    command_type: str
    success: bool
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    ts_ns: int = Field(default_factory=utc_now_ns)
    ts_iso: str = ""

    @model_validator(mode="after")
    def _populate_iso(self) -> CommandResult:
        if not self.ts_iso:
            self.ts_iso = ns_to_iso(self.ts_ns)
        return self


class AlertConfig(BaseModel):
    """Multi-channel notification settings with per-rule deduplication cooldown."""

    enabled: bool = True
    cooldown_secs: int = Field(default=60, ge=0)
    min_severity: RiskSeverity = "WARNING"

    telegram_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    feishu_enabled: bool = False
    feishu_webhook_url: str = ""
    feishu_secret: str = ""

    webhook_enabled: bool = False
    webhook_url: str = ""
    webhook_secret: str = ""
    webhook_type: Literal["generic", "dingtalk"] = "generic"

    @property
    def has_any_channel_enabled(self) -> bool:
        return bool(
            (self.telegram_enabled and self.telegram_bot_token and self.telegram_chat_id)
            or (self.feishu_enabled and self.feishu_webhook_url)
            or (self.webhook_enabled and self.webhook_url)
        )


class AlertMessage(BaseModel):
    """Outbound notification message queued by runtime components."""

    rule: str
    severity: RiskSeverity
    title: str
    body: str
    details: dict[str, Any] = Field(default_factory=dict)
    ts_ns: int = Field(default_factory=utc_now_ns)
    ts_iso: str = ""

    @model_validator(mode="after")
    def _populate_iso(self) -> AlertMessage:
        if not self.ts_iso:
            self.ts_iso = ns_to_iso(self.ts_ns)
        return self


class ChannelDeliveryResult(BaseModel):
    """Delivery outcome for a single notification channel."""

    channel: str
    ok: bool
    status_code: int | None = None
    error: str | None = None


class AlertDispatchResult(BaseModel):
    """Aggregate dispatch report for an AlertMessage across configured channels."""

    rule: str
    severity: RiskSeverity
    suppressed: bool = False
    suppression_reason: str | None = None
    deliveries: list[ChannelDeliveryResult] = Field(default_factory=list)
    ts_ns: int = Field(default_factory=utc_now_ns)
    ts_iso: str = ""

    @model_validator(mode="after")
    def _populate_iso(self) -> AlertDispatchResult:
        if not self.ts_iso:
            self.ts_iso = ns_to_iso(self.ts_ns)
        return self

    @property
    def any_succeeded(self) -> bool:
        return any(d.ok for d in self.deliveries)


class HeartbeatPayload(BaseModel):
    """Engine liveness heartbeat written to file and/or Redis for external watchdog."""

    pid: int
    trader_id: str
    environment: str
    mode: EngineMode
    engine_state: EngineState
    uptime_secs: float = 0.0
    active_strategies: int = 0
    risk_halted: bool = False
    ts_ns: int = Field(default_factory=utc_now_ns)
    ts_iso: str = ""

    @model_validator(mode="after")
    def _populate_iso(self) -> HeartbeatPayload:
        if not self.ts_iso:
            self.ts_iso = ns_to_iso(self.ts_ns)
        return self
