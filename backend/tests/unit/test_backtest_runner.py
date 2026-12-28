"""End-to-end tests for the isolated subprocess BacktestEngine runner & analytics."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from nt_studio.backtest import (
    BacktestReport,
    BacktestRequest,
    BacktestRunner,
)
from nt_studio.backtest.worker import (
    _create_reference_instruments,
    _generate_synthetic_market_data,
)
from nt_studio.compat.nautilus import ParquetDataCatalog
from nt_studio.strategies.registry import resolve_bar_type


def test_subprocess_backtest_funding_basis_carry() -> None:
    runner = BacktestRunner()
    req = BacktestRequest(
        strategy_id="funding_basis_carry",
        symbol="BTCUSDT",
        interval="1h",
        initial_capital_usdt=Decimal("100000"),
        leverage=Decimal("3.0"),
        synthetic_bars=360,
        synthetic_seed=42,
        params={
            "target_notional_usdt": 20000.0,
            "slice_notional_usdt": 5000.0,
            "min_annual_funding_pct": 10.0,
            "exit_annual_funding_pct": 3.0,
            "exit_confirm_periods": 2,
            "min_entry_basis_bps": 6.0,
        },
    )
    report: BacktestReport = runner.run(req)

    assert report.status == "COMPLETED", report.error
    assert report.data_source == "synthetic"
    assert report.bars_processed == 360
    assert report.funding_updates_processed > 0
    assert report.metrics.total_trades >= 4
    assert report.metrics.total_fees_usdt > 0.0
    assert report.metrics.estimated_funding_pnl_usdt > 0.0
    assert len(report.equity_curve) == 360
    assert len(report.monthly_returns) >= 1
    assert len(report.trade_markers) == report.metrics.total_trades
    assert all(m.position in ("belowBar", "aboveBar") for m in report.trade_markers)


def test_subprocess_backtest_adaptive_regime_breakout_with_stress_test() -> None:
    runner = BacktestRunner()
    req = BacktestRequest(
        strategy_id="adaptive_regime_breakout",
        symbol="BTCUSDT",
        interval="1h",
        initial_capital_usdt=Decimal("100000"),
        leverage=Decimal("3.0"),
        futures_maker_fee_bps=Decimal("2.0"),
        futures_taker_fee_bps=Decimal("5.0"),
        slippage_bps=Decimal("2.0"),
        synthetic_bars=720,
        synthetic_seed=42,
        run_stress_test=True,
        params={
            "min_efficiency_ratio": 0.25,
            "risk_per_trade_pct": 1.0,
            "stop_atr_mult": 2.2,
            "breakeven_r_mult": 1.5,
            "partial_tp_ratio": 0.4,
            "trail_atr_mult": 2.8,
            "allow_short": True,
        },
    )
    report = runner.run(req)

    assert report.status == "COMPLETED", report.error
    assert report.bars_processed == 720
    assert report.metrics.total_trades >= 4
    assert report.metrics.closed_positions >= 2
    assert report.metrics.final_equity_usdt > 0.0
    assert report.metrics.max_drawdown_pct >= 0.0
    assert len(report.equity_curve) == 720
    assert len(report.monthly_returns) >= 1
    assert len(report.trade_markers) >= 4

    # Stress test comparison (2x fees & slippage)
    assert report.stress_test is not None
    assert report.stress_test.fee_multiplier == 2.0
    assert report.stress_test.slippage_multiplier == 2.0
    assert report.stress_test.stress_fees_usdt > report.stress_test.baseline_fees_usdt
    assert report.stress_test.stress_return_pct <= report.stress_test.baseline_return_pct


@pytest.mark.asyncio
async def test_async_subprocess_backtest_with_stress() -> None:
    runner = BacktestRunner()
    req = BacktestRequest(
        strategy_id="adaptive_regime_breakout",
        symbol="ETHUSDT",
        interval="1h",
        initial_capital_usdt=Decimal("50000"),
        synthetic_bars=480,
        synthetic_seed=7,
        run_stress_test=True,
        params={"min_efficiency_ratio": 0.25},
    )
    report = await runner.run_async(req)

    assert report.status == "COMPLETED", report.error
    assert report.symbol == "ETHUSDT"
    assert report.metrics.total_trades >= 2
    assert report.stress_test is not None
    assert len(report.equity_curve) == 480


def test_subprocess_backtest_reads_real_parquet_data_catalog(tmp_path: Path) -> None:
    catalog_dir = tmp_path / "catalog"
    catalog_dir.mkdir(parents=True, exist_ok=True)
    catalog = ParquetDataCatalog(str(catalog_dir))

    spot_inst, perp_inst, ref_px = _create_reference_instruments("SOLUSDT")
    spot_bt = resolve_bar_type(spot_inst.id, "1h")
    perp_bt = resolve_bar_type(perp_inst.id, "1h")

    spot_bars, perp_bars, funding_rates = _generate_synthetic_market_data(
        strategy_id="funding_basis_carry",
        spot_instrument=spot_inst,
        perp_instrument=perp_inst,
        spot_bar_type=spot_bt,
        perp_bar_type=perp_bt,
        ref_price=ref_px,
        interval="1h",
        num_bars=240,
        seed=99,
    )
    catalog.write_instruments([spot_inst, perp_inst])
    catalog.write_bars(spot_bars)
    catalog.write_bars(perp_bars)
    catalog.write_funding_rate_updates(funding_rates)

    runner = BacktestRunner()
    req = BacktestRequest(
        strategy_id="funding_basis_carry",
        symbol="SOLUSDT",
        interval="1h",
        initial_capital_usdt=Decimal("50000"),
        catalog_dir=str(catalog_dir),
        use_synthetic_if_missing=False,
        params={
            "target_notional_usdt": 10000.0,
            "slice_notional_usdt": 2500.0,
            "min_annual_funding_pct": 10.0,
            "min_entry_basis_bps": 6.0,
        },
    )
    report = runner.run(req)

    assert report.status == "COMPLETED", report.error
    assert report.data_source == "catalog"
    assert report.bars_processed == 240
    assert report.metrics.total_trades >= 2
    assert len(report.equity_curve) == 240
