"""Isolated subprocess BacktestEngine runner and performance analytics package."""

from __future__ import annotations

from nt_studio.backtest.models import (
    BacktestMetrics,
    BacktestReport,
    BacktestRequest,
    BacktestTradeRecord,
    EquityPoint,
    MonthlyReturn,
    StressComparison,
    TradeMarker,
)
from nt_studio.backtest.runner import BacktestRunner
from nt_studio.backtest.worker import run_backtest_in_process

__all__ = [
    "BacktestMetrics",
    "BacktestReport",
    "BacktestRequest",
    "BacktestRunner",
    "BacktestTradeRecord",
    "EquityPoint",
    "MonthlyReturn",
    "StressComparison",
    "TradeMarker",
    "run_backtest_in_process",
]
