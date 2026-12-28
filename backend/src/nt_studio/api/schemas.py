"""Pydantic v2 request and response schemas aligned with the Nautilus Quant Studio Web UI."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

TradingEnvironment = Literal["SANDBOX", "TESTNET", "DEMO", "LIVE"]
EngineState = Literal["STOPPED", "STARTING", "RUNNING", "STOPPING", "HALTED", "ERROR"]
ProductType = Literal["SPOT", "USD_M"]
KlineInterval = Literal["1m", "5m", "15m", "1h", "4h", "1d"]


class StudioModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ----------------------------------------------------------------------
# System & Dashboard
# ----------------------------------------------------------------------
class SystemStatusResponse(StudioModel):
    mode: Literal["local", "production"] = "local"
    environment: TradingEnvironment = "SANDBOX"
    engine_state: EngineState = "STOPPED"
    uptime_secs: float = 0.0
    nautilus_version: str = "unknown"
    binance_spot_connected: bool = False
    binance_futures_connected: bool = False
    binance_rtt_ms: float | None = None
    active_strategies: int = 0
    risk_halted: bool = False
    kill_switch_reason: str | None = None
    cpu_pct: float = 0.0
    memory_mb: float = 0.0
    queue_warnings: int = 0
    symbols: list[str] = Field(default_factory=lambda: ["BTCUSDT", "ETHUSDT", "SOLUSDT"])
    ts_ns: str = "0"
    ts_iso: str = ""


class EnvironmentSelectRequest(StudioModel):
    environment: TradingEnvironment


class EngineStartRequest(StudioModel):
    environment: TradingEnvironment = "SANDBOX"
    symbols: list[str] = Field(default_factory=lambda: ["BTCUSDT", "ETHUSDT", "SOLUSDT"])
    confirm_live: bool = False


class EngineStopRequest(StudioModel):
    market_exit_all: bool = False


class EngineActionResponse(StudioModel):
    ok: bool = True
    message: str
    status: SystemStatusResponse
    engine_state: EngineState
    environment: TradingEnvironment
    symbols: list[str] = Field(default_factory=list)
    ts_ns: str
    ts_iso: str


class KillSwitchRequest(StudioModel):
    confirm_phrase: str = Field(..., description='Must equal exact string "KILL"')
    reason: str = Field(default="Operator emergency kill switch", max_length=512)
    market_exit_all: bool = True


class KillSwitchResponse(StudioModel):
    ok: bool = True
    message: str
    status: SystemStatusResponse
    risk_halted: bool = True
    kill_switch_reason: str
    market_exit_all: bool = True
    event_id: str
    ts_ns: str
    ts_iso: str


class RiskResumeRequest(StudioModel):
    confirm_phrase: str = Field(..., description='Must equal exact string "RESUME"')
    reason: str = Field(default="Operator resumed trading", max_length=512)


class RiskResumeResponse(StudioModel):
    ok: bool = True
    message: str
    status: SystemStatusResponse
    risk_halted: bool = False
    ts_ns: str
    ts_iso: str


class EquityPoint(StudioModel):
    time: int
    equity: float
    drawdown_pct: float = 0.0
    ts_ns: str
    ts_iso: str


class DashboardSummaryResponse(StudioModel):
    total_equity_usdt: float = 0.0
    available_balance_usdt: float = 0.0
    used_margin_usdt: float = 0.0
    margin_ratio_pct: float = 100.0
    daily_pnl_usdt: float = 0.0
    daily_pnl_pct: float = 0.0
    total_pnl_usdt: float = 0.0
    max_drawdown_pct: float = 0.0
    current_drawdown_pct: float = 0.0
    sharpe_ratio: float = 0.0
    win_rate_pct: float = 0.0
    active_positions_count: int = 0
    open_orders_count: int = 0
    equity_curve: list[EquityPoint] = Field(default_factory=list)
    ts_ns: str = "0"
    ts_iso: str = ""


# ----------------------------------------------------------------------
# Market
# ----------------------------------------------------------------------
class KlineBar(StudioModel):
    time: int
    ts_ns: str
    ts_iso: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    ema_fast: float | None = None
    ema_slow: float | None = None
    atr_stop: float | None = None


class TradeMarker(StudioModel):
    time: int
    side: Literal["BUY", "SELL"]
    price: float
    qty: float
    text: str
    strategy_id: str | None = None
    ts_ns: str | None = None
    ts_iso: str | None = None


class MarketKlinesResponse(StudioModel):
    symbol: str
    product: ProductType
    interval: KlineInterval
    source: Literal["binance_live", "catalog", "demo"]
    bars: list[KlineBar] = Field(default_factory=list)
    markers: list[TradeMarker] = Field(default_factory=list)
    ts_ns: str
    ts_iso: str


class OrderBookLevel(StudioModel):
    price: float
    qty: float
    total: float = 0.0


class MarketSnapshotResponse(StudioModel):
    symbol: str
    source: Literal["binance_live", "demo"] = "demo"
    spot_bid: float
    spot_ask: float
    spot_last: float
    perp_bid: float
    perp_ask: float
    perp_last: float
    mark_price: float
    index_price: float
    basis_usdt: float = 0.0
    basis_bps: float = 0.0
    funding_rate: float = 0.0
    annual_funding_pct: float = 0.0
    next_funding_time_ms: int = 0
    next_funding_ms: int = 0
    bids: list[OrderBookLevel] = Field(default_factory=list)
    asks: list[OrderBookLevel] = Field(default_factory=list)
    ts_ns: str
    ts_iso: str


# ----------------------------------------------------------------------
# Strategies
# ----------------------------------------------------------------------
class StrategyParamSpec(StudioModel):
    name: str
    label_zh: str
    label_en: str
    type: Literal["number", "integer", "boolean", "string", "select"] = "number"
    default: float | int | bool | str
    min: float | None = None
    max: float | None = None
    step: float | None = None
    options: list[str] | None = None
    description_zh: str = ""
    unit: str | None = None


class StrategyMetrics(StudioModel):
    realized_pnl_usdt: float = 0.0
    unrealized_pnl_usdt: float = 0.0
    sharpe_ratio: float = 0.0
    win_rate_pct: float = 0.0
    total_trades: int = 0
    max_drawdown_pct: float = 0.0


class StrategyInfo(StudioModel):
    strategy_id: str
    class_name: str
    name_zh: str
    name_en: str
    description_zh: str
    category: str
    symbols: list[str] = Field(default_factory=lambda: ["BTCUSDT"])
    status: Literal["RUNNING", "STOPPED", "PAUSED", "HALTED", "ERROR"] = "STOPPED"
    entries_paused: bool = False
    risk_halted: bool = False
    params: dict[str, Any] = Field(default_factory=dict)
    param_schema: list[StrategyParamSpec] = Field(default_factory=list)
    metrics: StrategyMetrics = Field(default_factory=StrategyMetrics)
    live_signals: dict[str, Any] = Field(default_factory=dict)
    updated_at: str = ""
    ts_ns: str = "0"
    ts_iso: str = ""


class StrategyPauseRequest(StudioModel):
    paused: bool = True


class StrategyMarketExitRequest(StudioModel):
    reason: str = "Operator market exit"


class StrategyParamsUpdateRequest(StudioModel):
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _accept_wrapped_or_flat(cls, data: Any) -> Any:
        if isinstance(data, dict) and "params" not in data:
            return {"params": data}
        return data


class StrategyActionResponse(StudioModel):
    ok: bool = True
    message: str
    strategy: StrategyInfo
    ts_ns: str
    ts_iso: str


# ----------------------------------------------------------------------
# Backtest & ETL
# ----------------------------------------------------------------------
class CatalogDatasetItem(StudioModel):
    dataset_id: str
    symbol: str
    product: ProductType
    interval: str
    bar_count: int
    start_iso: str
    end_iso: str
    size_kb: float
    has_funding: bool = False


class EtlSyncRequest(StudioModel):
    symbols: list[str] = Field(default_factory=lambda: ["BTCUSDT"])
    interval: KlineInterval = "15m"
    days: int = Field(default=30, ge=1, le=365)
    include_spot: bool = True
    include_futures: bool = True
    include_funding: bool = True
    demo_fallback: bool = True
    force_demo: bool = False


class EtlJobStatusResponse(StudioModel):
    job_id: str
    status: Literal["QUEUED", "RUNNING", "COMPLETED", "FAILED"]
    progress_pct: float = 0.0
    message: str = ""
    symbols: list[str] = Field(default_factory=list)
    interval: str = "15m"
    days: int = 30
    bars_written: int = 0
    funding_rows_written: int = 0
    source: str = "binance_live"
    started_at: str = ""
    finished_at: str | None = None
    error: str | None = None
    ts_ns: str = "0"
    ts_iso: str = ""


class BacktestRunRequest(StudioModel):
    strategy_id: str
    symbol: str = "BTCUSDT"
    interval: KlineInterval = "15m"
    start_date: str | None = None
    end_date: str | None = None
    days: int = Field(default=30, ge=1, le=365)
    lookback_days: int | None = Field(default=None, ge=7, le=365)
    auto_sync: bool = Field(default=True)
    initial_capital_usdt: float = Field(default=10_000.0, gt=0)
    maker_fee_bps: float = Field(default=2.0, ge=0, le=100)
    taker_fee_bps: float = Field(default=5.0, ge=0, le=100)
    slippage_bps: float = Field(default=2.0, ge=0, le=100)
    leverage: float = Field(default=3.0, ge=1.0, le=20.0)
    run_stress_test: bool = True
    use_demo_if_missing: bool = True
    params: dict[str, Any] = Field(default_factory=dict)


class BacktestMetrics(StudioModel):
    total_return_pct: float = 0.0
    cagr_pct: float = 0.0
    sharpe_ratio: float = 0.0
    sortino_ratio: float = 0.0
    calmar_ratio: float = 0.0
    max_drawdown_pct: float = 0.0
    win_rate_pct: float = 0.0
    profit_factor: float = 0.0
    total_trades: int = 0
    total_fees_usdt: float = 0.0
    funding_pnl_usdt: float = 0.0
    final_equity_usdt: float = 0.0


class MonthlyReturnCell(StudioModel):
    year: int
    month: int
    return_pct: float


class BacktestTradeItem(StudioModel):
    trade_id: str
    symbol: str
    side: Literal["BUY", "SELL"]
    entry_time: int
    exit_time: int | None = None
    entry_ts_iso: str
    exit_ts_iso: str | None = None
    entry_price: float
    exit_price: float | None = None
    qty: float
    pnl_usdt: float = 0.0
    fee_usdt: float = 0.0
    reason: str | None = None


class BacktestRunResultResponse(StudioModel):
    run_id: str
    strategy_id: str
    strategy_name: str = ""
    symbol: str
    interval: str
    status: Literal["COMPLETED", "RUNNING", "FAILED"]
    created_at: str
    initial_capital_usdt: float = 10_000.0
    metrics: BacktestMetrics = Field(default_factory=BacktestMetrics)
    stress_metrics: BacktestMetrics | None = None
    equity_curve: list[EquityPoint] = Field(default_factory=list)
    monthly_returns: list[MonthlyReturnCell] = Field(default_factory=list)
    trades: list[BacktestTradeItem] = Field(default_factory=list)
    trade_markers: list[TradeMarker] = Field(default_factory=list)
    data_source: str = "catalog"
    auto_synced: bool = False
    error: str | None = None
    duration_secs: float = 0.0
    ts_ns: str = "0"
    ts_iso: str = ""


BacktestRunDetail = BacktestRunResultResponse


# ----------------------------------------------------------------------
# Risk
# ----------------------------------------------------------------------
class RiskConfigPayload(StudioModel):
    enabled: bool = True
    max_drawdown_pct: float = Field(default=8.0, gt=0, le=100)
    daily_loss_limit_usdt: float = Field(default=500.0, gt=0)
    daily_loss_limit_pct: float = Field(default=4.0, gt=0, le=100)
    max_total_notional_usdt: float = Field(default=50_000.0, gt=0)
    max_leverage: float = Field(default=3.0, ge=1.0, le=50.0)
    min_margin_ratio_pct: float = Field(default=15.0, ge=1.0, le=100.0)
    stale_quote_secs: int = Field(default=30, ge=3, le=600)
    auto_exit_on_disconnect: bool = False
    max_queue_warnings_before_halt: int = Field(default=5, ge=1, le=100)

    @model_validator(mode="before")
    @classmethod
    def _unwrap_if_nested(cls, data: Any) -> Any:
        if isinstance(data, dict) and "config" in data and isinstance(data["config"], dict):
            return data["config"]
        return data

    def to_decimal_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "max_drawdown_pct": Decimal(str(self.max_drawdown_pct)),
            "daily_loss_limit_usdt": Decimal(str(self.daily_loss_limit_usdt)),
            "daily_loss_limit_pct": Decimal(str(self.daily_loss_limit_pct)),
            "max_total_notional_usdt": Decimal(str(self.max_total_notional_usdt)),
            "max_leverage": Decimal(str(self.max_leverage)),
            "min_margin_ratio_pct": Decimal(str(self.min_margin_ratio_pct)),
            "stale_quote_secs": self.stale_quote_secs,
            "auto_exit_on_disconnect": self.auto_exit_on_disconnect,
            "max_queue_warnings_before_halt": self.max_queue_warnings_before_halt,
        }


class RiskUtilization(StudioModel):
    current_drawdown_pct: float = 0.0
    daily_loss_usdt: float = 0.0
    daily_loss_pct: float = 0.0
    total_notional_usdt: float = 0.0
    effective_leverage: float = 0.0
    margin_ratio_pct: float = 100.0
    max_quote_age_secs: float = 0.0
    queue_warnings: int = 0


class RiskConfigResponse(StudioModel):
    config: RiskConfigPayload
    utilization: RiskUtilization = Field(default_factory=RiskUtilization)
    risk_halted: bool = False
    kill_switch_reason: str | None = None
    ts_ns: str = "0"
    ts_iso: str = ""


class RiskEventItem(StudioModel):
    event_id: str
    ts_ns: str
    ts_iso: str
    rule: str
    severity: Literal["INFO", "WARN", "CRITICAL"]
    action: Literal["LOG", "WARN", "PAUSE_ENTRIES", "KILL_ALL", "RESUME"]
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


# ----------------------------------------------------------------------
# Ledger
# ----------------------------------------------------------------------
class PositionRow(StudioModel):
    position_id: str
    strategy_id: str
    instrument_id: str
    symbol: str
    product: ProductType = "USD_M"
    side: Literal["LONG", "SHORT", "FLAT"]
    qty: float
    avg_entry_price: float
    mark_price: float
    notional_usdt: float
    leverage: float = 1.0
    unrealized_pnl_usdt: float = 0.0
    realized_pnl_usdt: float = 0.0
    liquidation_price: float | None = None
    reconciled: bool = True
    ts_ns: str
    ts_iso: str


class OrderRow(StudioModel):
    client_order_id: str
    venue_order_id: str | None = None
    strategy_id: str
    instrument_id: str
    side: Literal["BUY", "SELL"]
    order_type: str
    time_in_force: str = "GTC"
    price: float | None = None
    qty: float
    filled_qty: float = 0.0
    status: str
    reduce_only: bool = False
    reconciled: bool = True
    ts_ns: str
    ts_iso: str


class FillRow(StudioModel):
    fill_id: str
    client_order_id: str
    strategy_id: str
    instrument_id: str
    side: Literal["BUY", "SELL"]
    price: float
    qty: float
    quote_qty: float
    commission_usdt: float = 0.0
    liquidity: Literal["MAKER", "TAKER"] = "TAKER"
    realized_pnl_usdt: float = 0.0
    ts_ns: str
    ts_iso: str


class FundingRow(StudioModel):
    funding_id: str
    strategy_id: str
    instrument_id: str
    funding_rate: float
    position_notional_usdt: float
    payment_usdt: float
    ts_ns: str
    ts_iso: str


# ----------------------------------------------------------------------
# Ops: Credentials, Alerts, Logs, Upstream Sync
# ----------------------------------------------------------------------
class MaskedCredentialsResponse(StudioModel):
    configured: bool = False
    environment: TradingEnvironment = "SANDBOX"
    api_key_masked: str = ""
    has_api_secret: bool = False
    proxy_url: str = ""
    sbe_enabled: bool = False
    updated_at: str | None = None
    ts_ns: str = "0"
    ts_iso: str = ""


class CredentialsUpdateRequest(StudioModel):
    environment: TradingEnvironment = "TESTNET"
    api_key: str | None = None
    api_secret: str | None = None
    proxy_url: str | None = None
    sbe_enabled: bool | None = None


class CredentialsTestRequest(StudioModel):
    environment: TradingEnvironment | None = None
    api_key: str | None = None
    api_secret: str | None = None
    proxy_url: str | None = None


class ConnectionTestResponse(StudioModel):
    reachable: bool = False
    rtt_ms: float | None = None
    spot_ok: bool = False
    futures_ok: bool = False
    withdraw_permission_warning: bool = False
    permissions: list[str] = Field(default_factory=list)
    error: str | None = None
    ts_ns: str = "0"
    ts_iso: str = ""


class AlertConfigResponse(StudioModel):
    enabled: bool = False
    cooldown_secs: int = 60
    telegram_enabled: bool = False
    telegram_bot_token_masked: str = ""
    telegram_chat_id: str = ""
    feishu_enabled: bool = False
    feishu_webhook_url: str = ""
    feishu_has_secret: bool = False
    webhook_enabled: bool = False
    webhook_url: str = ""
    ts_ns: str = "0"
    ts_iso: str = ""


class AlertConfigUpdateRequest(StudioModel):
    enabled: bool = True
    cooldown_secs: int = Field(default=60, ge=0, le=86400)
    telegram_enabled: bool = False
    telegram_bot_token: str | None = None
    telegram_chat_id: str = ""
    feishu_enabled: bool = False
    feishu_webhook_url: str = ""
    feishu_secret: str | None = None
    webhook_enabled: bool = False
    webhook_url: str = ""
    webhook_secret: str | None = None


class AlertTestResponse(StudioModel):
    ok: bool
    results: dict[str, Any] = Field(default_factory=dict)
    message: str
    ts_ns: str = "0"
    ts_iso: str = ""


class LogEntryResponse(StudioModel):
    log_id: str
    ts_ns: str
    ts_iso: str
    level: Literal["DEBUG", "INFO", "WARN", "ERROR"]
    component: str
    message: str


class UpstreamContractTestItem(StudioModel):
    name: str
    status: Literal["PASSED", "FAILED", "SKIPPED"]
    duration_ms: float = 0.0
    message: str | None = None


class UpstreamStatusResponse(StudioModel):
    nautilus_version: str = "unknown"
    upstream_git_head: str = ""
    upstream_git_branch: str = ""
    upstream_clean: bool = True
    python_version: str = ""
    capabilities: dict[str, bool | str] = Field(default_factory=dict)
    last_check_at: str | None = None
    last_check_passed: bool | None = None
    tests: list[UpstreamContractTestItem] = Field(default_factory=list)
    ts_ns: str = "0"
    ts_iso: str = ""
