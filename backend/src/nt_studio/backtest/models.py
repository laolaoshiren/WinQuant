"""Pydantic v2 request, analytics, and report models for the isolated Backtest Engine."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class BacktestRequest(BaseModel):
    """Serializable configuration payload sent to the isolated backtest worker process."""

    model_config = ConfigDict(extra="ignore")

    run_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:16])
    strategy_id: Literal["funding_basis_carry", "adaptive_regime_breakout"]
    symbol: str = "BTCUSDT"
    interval: str = "1h"
    start_time: str | None = None
    end_time: str | None = None
    initial_capital_usdt: Decimal = Field(default=Decimal("100000"), gt=Decimal("0"))
    leverage: Decimal = Field(default=Decimal("3.0"), ge=Decimal("1.0"), le=Decimal("20.0"))
    spot_maker_fee_bps: Decimal = Field(default=Decimal("10.0"), ge=Decimal("0"), le=Decimal("200"))
    spot_taker_fee_bps: Decimal = Field(default=Decimal("10.0"), ge=Decimal("0"), le=Decimal("200"))
    futures_maker_fee_bps: Decimal = Field(
        default=Decimal("2.0"), ge=Decimal("0"), le=Decimal("200")
    )
    futures_taker_fee_bps: Decimal = Field(
        default=Decimal("5.0"), ge=Decimal("0"), le=Decimal("200")
    )
    slippage_bps: Decimal = Field(default=Decimal("2.0"), ge=Decimal("0"), le=Decimal("200"))
    prob_slippage: float = Field(default=0.0, ge=0.0, le=1.0)
    latency_ms: int = Field(default=5, ge=0, le=5000)
    params: dict[str, Any] = Field(default_factory=dict)
    catalog_dir: str | None = None
    use_synthetic_if_missing: bool = True
    synthetic_bars: int = Field(default=720, ge=120, le=50000)
    synthetic_seed: int = 42
    run_stress_test: bool = False
    timeout_secs: int = Field(default=120, ge=5, le=1800)


class EquityPoint(BaseModel):
    """Single mark-to-market equity observation aligned with Lightweight Charts timestamps."""

    ts_ns: int
    ts_iso: str
    time: int
    equity_usdt: float
    equity: float
    drawdown_pct: float
    cum_return_pct: float


class MonthlyReturn(BaseModel):
    """Calendar-month compounded return entry for heatmap visualization."""

    year: int
    month: int
    label: str
    return_pct: float


class TradeMarker(BaseModel):
    """Execution marker formatted directly for TradingView Lightweight Charts v5."""

    ts_ns: int
    ts_iso: str
    time: int
    instrument_id: str
    side: str
    price: float
    qty: float
    quantity: float
    commission_usdt: float
    order_type: str
    position: Literal["belowBar", "aboveBar"]
    shape: Literal["arrowUp", "arrowDown"]
    color: str
    text: str
    strategy_id: str | None = None


class BacktestTradeRecord(BaseModel):
    """Detailed execution fill record for audit table and CSV/JSON export."""

    client_order_id: str
    instrument_id: str
    side: str
    order_type: str
    quantity: float
    price: float
    notional_usdt: float
    commission_usdt: float
    realized_pnl_usdt: float
    ts_ns: int
    ts_iso: str


class BacktestMetrics(BaseModel):
    """Institutional performance & risk analytics summary."""

    initial_capital_usdt: float = 0.0
    final_equity_usdt: float = 0.0
    total_return_pct: float = 0.0
    cagr_pct: float = 0.0
    sharpe_ratio: float = 0.0
    sortino_ratio: float = 0.0
    calmar_ratio: float = 0.0
    max_drawdown_pct: float = 0.0
    win_rate_pct: float = 0.0
    profit_factor: float = 0.0
    total_trades: int = 0
    closed_positions: int = 0
    winning_positions: int = 0
    losing_positions: int = 0
    total_fees_usdt: float = 0.0
    estimated_slippage_usdt: float = 0.0
    estimated_funding_pnl_usdt: float = 0.0
    avg_trade_pnl_usdt: float = 0.0
    exposure_time_pct: float = 0.0


class StressComparison(BaseModel):
    """Baseline vs stressed (e.g. 2x fee + 2x slippage) backtest comparison."""

    baseline_return_pct: float
    stress_return_pct: float
    return_delta_pct: float
    baseline_sharpe: float
    stress_sharpe: float
    baseline_max_drawdown_pct: float
    stress_max_drawdown_pct: float
    baseline_fees_usdt: float
    stress_fees_usdt: float
    fee_multiplier: float = 2.0
    slippage_multiplier: float = 2.0
    passed_stress: bool = True


class BacktestReport(BaseModel):
    """Complete result returned by an isolated backtest worker process."""

    run_id: str
    strategy_id: str
    symbol: str
    interval: str
    status: Literal["COMPLETED", "FAILED"]
    data_source: Literal["catalog", "synthetic"] = "synthetic"
    bars_processed: int = 0
    funding_updates_processed: int = 0
    elapsed_secs: float = 0.0
    started_at: str = ""
    finished_at: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    metrics: BacktestMetrics = Field(default_factory=BacktestMetrics)
    equity_curve: list[EquityPoint] = Field(default_factory=list)
    monthly_returns: list[MonthlyReturn] = Field(default_factory=list)
    trade_markers: list[TradeMarker] = Field(default_factory=list)
    trades: list[BacktestTradeRecord] = Field(default_factory=list)
    strategy_signals: dict[str, Any] = Field(default_factory=dict)
    stress_test: StressComparison | None = None
    error: str | None = None
