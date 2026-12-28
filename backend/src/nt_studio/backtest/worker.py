"""Isolated single-process BacktestEngine worker entrypoint.

Executed in a dedicated OS subprocess via:
    python -m nt_studio.backtest.worker --request-file <in.json> --output-file <out.json>

Strictly guarantees 1 ``BacktestEngine`` per OS process with full disposal before exit.
All NautilusTrader symbols are imported exclusively through ``nt_studio.compat.nautilus``.
"""

from __future__ import annotations

import argparse
import contextlib
import math
import random
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from nt_studio.backtest.models import (
    BacktestMetrics,
    BacktestReport,
    BacktestRequest,
    BacktestTradeRecord,
    EquityPoint,
    MonthlyReturn,
    TradeMarker,
)
from nt_studio.compat.nautilus import (
    AccountType,
    BacktestEngine,
    BacktestEngineConfig,
    Bar,
    BarType,
    CryptoPerpetual,
    Currency,
    CurrencyPair,
    DefaultFillModel,
    ExecutionAlgorithmConfig,
    FundingRateUpdate,
    InstrumentId,
    LeveragedMarginModel,
    MakerTakerFeeModel,
    Money,
    OmsType,
    ParquetDataCatalog,
    PortfolioConfig,
    Price,
    Quantity,
    SplitAlgorithm,
    StaticLatencyModel,
    Strategy,
    StrategyConfig,
    StrategyId,
    Symbol,
    TraderId,
    TwapAlgorithm,
    Venue,
    unix_nanos_to_iso8601,
)
from nt_studio.strategies.base import money_to_decimal, to_decimal
from nt_studio.strategies.registry import (
    build_strategy_instance,
    resolve_bar_type,
    validate_strategy_params,
)

INTERVAL_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
}

SECONDS_PER_YEAR: float = 365.0 * 86400.0
NANOS_PER_SEC: int = 1_000_000_000


def _now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def _parse_iso_to_ns(value: str | None) -> int | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp() * NANOS_PER_SEC)


def _create_reference_instruments(
    symbol: str,
) -> tuple[CurrencyPair, CryptoPerpetual, Decimal]:
    """Create Binance Spot & USD-M Perpetual instruments using shared binance helpers if present."""
    clean = symbol.strip().upper().replace("/", "").replace("-", "")
    try:
        from nt_studio.binance.instruments import (
            get_reference_spec,
            make_futures_instrument,
            make_spot_instrument,
        )

        spec = get_reference_spec(clean)
        return (
            make_spot_instrument(clean),
            make_futures_instrument(clean),
            spec.reference_price,
        )
    except Exception:
        pass

    base_code = clean[:-4] if clean.endswith("USDT") and len(clean) > 4 else "BTC"
    quote_code = "USDT"
    base_ccy = Currency.from_str(base_code, strict=False)
    quote_ccy = Currency.from_str(quote_code, strict=False)
    ref_px = Decimal("65000.00") if base_code == "BTC" else (
        Decimal("3200.00") if base_code == "ETH" else Decimal("180.00")
    )
    spot = CurrencyPair(
        instrument_id=InstrumentId.from_str(f"{clean}.BINANCE"),
        raw_symbol=Symbol(clean),
        base_currency=base_ccy,
        quote_currency=quote_ccy,
        price_precision=2,
        size_precision=5,
        price_increment=Price.from_str("0.01"),
        size_increment=Quantity.from_str("0.00001"),
        ts_event=0,
        ts_init=0,
        min_quantity=Quantity.from_str("0.00010"),
        min_notional=Money.from_str("5.00 USDT"),
    )
    perp = CryptoPerpetual(
        instrument_id=InstrumentId.from_str(f"{clean}-PERP.BINANCE"),
        raw_symbol=Symbol(clean),
        base_currency=base_ccy,
        quote_currency=quote_ccy,
        settlement_currency=quote_ccy,
        is_inverse=False,
        price_precision=2,
        size_precision=3,
        price_increment=Price.from_str("0.01"),
        size_increment=Quantity.from_str("0.001"),
        ts_event=0,
        ts_init=0,
        min_quantity=Quantity.from_str("0.001"),
        min_notional=Money.from_str("5.00 USDT"),
        margin_init=Decimal("0.05"),
        margin_maint=Decimal("0.005"),
    )
    return spot, perp, ref_px


def _generate_synthetic_market_data(
    *,
    strategy_id: str,
    spot_instrument: CurrencyPair,
    perp_instrument: CryptoPerpetual,
    spot_bar_type: BarType,
    perp_bar_type: BarType,
    ref_price: Decimal,
    interval: str,
    num_bars: int,
    seed: int,
    start_ns: int | None = None,
) -> tuple[list[Bar], list[Bar], list[FundingRateUpdate]]:
    """Generate deterministic multi-regime Spot + USD-M Perp bars and 8h funding rates.

    Engineered to exercise all institutional code paths cleanly:
    - For ``funding_basis_carry``: bull contango + positive funding periods followed by
      funding decay & basis convergence so entry, carry accrual, and clean unwind occur.
    - For ``adaptive_regime_breakout``: choppy sideways regime (filtered out by ER) ->
      high-volume bull trend breakout (Long + 1.5R BE/TP + ATR trail) -> sideways chop ->
      high-volume crash trend (Short crisis alpha + ATR trail).
    """
    rng = random.Random(seed)
    step_secs = INTERVAL_SECONDS.get(interval, 3600)
    step_ns = step_secs * NANOS_PER_SEC
    funding_interval_ns = 8 * 3600 * NANOS_PER_SEC

    if start_ns is None:
        base_dt = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)
        start_ns = int(base_dt.timestamp() * NANOS_PER_SEC)

    spot_bars: list[Bar] = []
    perp_bars: list[Bar] = []
    funding_updates: list[FundingRateUpdate] = []

    price = float(ref_price)
    spot_px_prec = spot_instrument.price_precision
    spot_sz_prec = spot_instrument.size_precision
    perp_px_prec = perp_instrument.price_precision
    perp_sz_prec = perp_instrument.size_precision

    def _fmt_price(val: float, prec: int) -> Price:
        safe = max(val, 10.0 ** (-prec))
        return Price.from_str(f"{safe:.{prec}f}")

    def _fmt_qty(val: float, prec: int) -> Quantity:
        safe = max(val, 10.0 ** (-prec))
        return Quantity.from_str(f"{safe:.{prec}f}")

    next_funding_ts = ((start_ns // funding_interval_ns) + 1) * funding_interval_ns

    for i in range(num_bars):
        ts = start_ns + i * step_ns
        frac = i / max(1, num_bars - 1)

        if strategy_id == "funding_basis_carry":
            # Mild underlying oscillation while funding & basis cycle through carry -> unwind
            drift = 0.0002 * math.sin(i * 0.08) + rng.gauss(0.0, 0.0022)
            open_px = price
            close_px = max(open_px * (1.0 + drift), float(ref_price) * 0.3)
            wick = abs(rng.gauss(0.0, 0.0018))
            high_px = max(open_px, close_px) * (1.0 + wick)
            low_px = min(open_px, close_px) * (1.0 - wick)
            vol = 120.0 + abs(rng.gauss(0.0, 35.0))

            # Basis & funding cycle: carry in first 55%, decay/compress in 55%..85%, renew after
            cycle_pos = frac % 0.85
            if cycle_pos < 0.55:
                basis_bps = 18.0 + 10.0 * math.sin(i * 0.05) + rng.uniform(-1.5, 1.5)
                funding_8h = 0.00024 + 0.00008 * math.sin(i * 0.04)  # ~26% annualized
            elif cycle_pos < 0.72:
                basis_bps = 2.0 - 10.0 * ((cycle_pos - 0.55) / 0.17)  # compresses toward -8 bps
                funding_8h = 0.00001  # ~1% annualized (below exit threshold)
            else:
                basis_bps = -6.5 + rng.uniform(-1.0, 1.0)
                funding_8h = -0.00002
        else:
            # 4 distinct regimes for adaptive_regime_breakout:
            # [0.00..0.22) Sideways chop (ER low, low volume)
            # [0.22..0.52) Strong bull breakout rally (high ER, elevated volume)
            # [0.52..0.68) Post-rally consolidation/chop
            # [0.68..0.95) Sharp crash downtrend (Short crisis-alpha!)
            # [0.95..1.00] Bounce/stabilize (triggers short trailing stop)
            if frac < 0.22:
                # Oscillating mean-reverting chop
                step_ret = 0.0030 * math.sin(i * 0.9) + rng.gauss(0.0, 0.0012)
                vol = 90.0 + rng.uniform(-10.0, 15.0)
                funding_8h = 0.00008
            elif frac < 0.52:
                # Persistent directional bull uptrend with occasional pullbacks
                pullback = -0.004 if (i % 17 == 0) else 0.0
                step_ret = 0.0048 + pullback + rng.gauss(0.0, 0.0012)
                vol = 210.0 + rng.uniform(0.0, 60.0)
                funding_8h = 0.00018  # ~19.7% annualized (healthy, below 60% crowding cap)
            elif frac < 0.68:
                # Mean-reverting pullback + choppy plateau (triggers long trailing stop)
                if frac < 0.57:
                    step_ret = -0.0070 + rng.gauss(0.0, 0.0015)
                else:
                    step_ret = 0.0028 * math.sin(i * 1.1) + rng.gauss(0.0, 0.0012)
                vol = 95.0 + rng.uniform(-10.0, 15.0)
                funding_8h = 0.00005
            elif frac < 0.94:
                # High-volume directional bear crash (crisis alpha short!)
                bounce = 0.0035 if (i % 19 == 0) else 0.0
                step_ret = -0.0052 + bounce + rng.gauss(0.0, 0.0013)
                vol = 235.0 + rng.uniform(0.0, 75.0)
                funding_8h = -0.00010  # ~-11% annualized (above -40% short crowding floor)
            else:
                # Sharp V-rebound (triggers short trailing stop cleanly before end)
                step_ret = 0.0095 + rng.gauss(0.0, 0.0015)
                vol = 180.0 + rng.uniform(0.0, 40.0)
                funding_8h = 0.00004

            open_px = price
            close_px = max(open_px * (1.0 + step_ret), float(ref_price) * 0.20)
            wick = abs(rng.gauss(0.0, 0.0018)) + 0.0008
            high_px = max(open_px, close_px) * (1.0 + wick)
            low_px = min(open_px, close_px) * (1.0 - wick)
            basis_bps = 5.0 + rng.uniform(-1.5, 1.5)

        price = close_px
        perp_mult = 1.0 + basis_bps / 10000.0

        spot_bar = Bar(
            bar_type=spot_bar_type,
            open=_fmt_price(open_px, spot_px_prec),
            high=_fmt_price(high_px, spot_px_prec),
            low=_fmt_price(low_px, spot_px_prec),
            close=_fmt_price(close_px, spot_px_prec),
            volume=_fmt_qty(vol, spot_sz_prec),
            ts_event=ts,
            ts_init=ts,
        )
        perp_bar = Bar(
            bar_type=perp_bar_type,
            open=_fmt_price(open_px * perp_mult, perp_px_prec),
            high=_fmt_price(high_px * perp_mult, perp_px_prec),
            low=_fmt_price(low_px * perp_mult, perp_px_prec),
            close=_fmt_price(close_px * perp_mult, perp_px_prec),
            volume=_fmt_qty(vol * 1.4, perp_sz_prec),
            ts_event=ts,
            ts_init=ts,
        )
        spot_bars.append(spot_bar)
        perp_bars.append(perp_bar)

        # Emit 8-hour FundingRateUpdate aligned with Binance settlement boundaries
        if ts >= next_funding_ts or i == 0:
            boundary_ns = next_funding_ts if ts < next_funding_ts else ts + funding_interval_ns
            if ts >= next_funding_ts:
                next_funding_ts += funding_interval_ns
            funding_updates.append(
                FundingRateUpdate(
                    instrument_id=perp_instrument.id,
                    rate=Decimal(f"{funding_8h:.6f}"),
                    ts_event=ts,
                    ts_init=ts,
                    interval=480,
                    next_funding_ns=boundary_ns,
                )
            )

    return spot_bars, perp_bars, funding_updates


def _load_catalog_data(
    *,
    catalog_dir: str,
    spot_bar_type: BarType,
    perp_bar_type: BarType,
    perp_id: InstrumentId,
    need_spot: bool,
    start_ns: int | None,
    end_ns: int | None,
) -> tuple[list[Bar], list[Bar], list[FundingRateUpdate]] | None:
    """Attempt to load bars and funding rates from a Nautilus ``ParquetDataCatalog``."""
    path = Path(catalog_dir)
    if not path.exists():
        return None
    try:
        catalog = ParquetDataCatalog(str(path))
        perp_bars = list(
            catalog.query_bars(
                identifiers=[str(perp_bar_type)],
                start=start_ns,
                end=end_ns,
            )
        )
        if not perp_bars:
            return None

        spot_bars: list[Bar] = []
        if need_spot:
            spot_bars = list(
                catalog.query_bars(
                    identifiers=[str(spot_bar_type)],
                    start=start_ns,
                    end=end_ns,
                )
            )
            if not spot_bars:
                return None

        try:
            funding_rates = list(
                catalog.query_funding_rate_updates(
                    identifiers=[str(perp_id)],
                    start=start_ns,
                    end=end_ns,
                )
            )
        except Exception:
            funding_rates = []

        return spot_bars, perp_bars, funding_rates
    except Exception:
        return None


class _EquityRecorderConfig(StrategyConfig):
    def __init__(
        self,
        *,
        bar_type: BarType,
        venue: Venue,
        quote_code: str = "USDT",
        **_kwargs: Any,
    ) -> None:
        super().__init__()
        self.bar_type = bar_type
        self.venue = venue
        self.quote_code = quote_code


class _EquityRecorderStrategy(Strategy):
    """Read-only observer recording exact mark-to-market account equity on every bar."""

    def __init__(self, config: _EquityRecorderConfig) -> None:
        super().__init__(config)
        self.samples: list[tuple[int, float, bool]] = []
        self._quote_currency = Currency.from_str(config.quote_code)

    def on_start(self) -> None:
        self.subscribe_bars(self.config.bar_type)

    def on_bar(self, bar: Bar) -> None:
        account = self.cache.account_for_venue(self.config.venue)
        if account is None:
            return
        total_money = account.balance_total(self._quote_currency)
        total = money_to_decimal(total_money) if total_money is not None else Decimal("0")
        unrealized = Decimal("0")
        unrealized_map = self.portfolio.unrealized_pnls(venue=self.config.venue)
        if isinstance(unrealized_map, dict):
            for cur, val in unrealized_map.items():
                if str(cur) == self.config.quote_code:
                    unrealized += money_to_decimal(val)
        equity = float(total + unrealized)
        has_open_pos = self.cache.positions_open_count() > 0
        self.samples.append((bar.ts_event, equity, has_open_pos))


def _compute_analytics(
    *,
    initial_capital: float,
    samples: list[tuple[int, float, bool]],
    interval: str,
    engine: BacktestEngine,
    strategy: Any,
    slippage_share_ratio: float,
) -> tuple[
    BacktestMetrics,
    list[EquityPoint],
    list[MonthlyReturn],
    list[TradeMarker],
    list[BacktestTradeRecord],
]:
    equity_curve: list[EquityPoint] = []
    hwm = initial_capital
    max_dd_pct = 0.0
    exposed_bars = 0

    for ts_ns, eq, is_exposed in samples:
        if eq > hwm:
            hwm = eq
        dd_pct = ((hwm - eq) / hwm * 100.0) if hwm > 0.0 else 0.0
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct
        cum_ret_pct = (
            ((eq - initial_capital) / initial_capital * 100.0) if initial_capital > 0 else 0.0
        )
        if is_exposed:
            exposed_bars += 1
        equity_curve.append(
            EquityPoint(
                ts_ns=ts_ns,
                ts_iso=unix_nanos_to_iso8601(ts_ns),
                time=ts_ns // NANOS_PER_SEC,
                equity_usdt=round(eq, 4),
                equity=round(eq, 4),
                drawdown_pct=round(dd_pct, 4),
                cum_return_pct=round(cum_ret_pct, 4),
            )
        )

    final_equity = equity_curve[-1].equity_usdt if equity_curve else initial_capital
    total_return_pct = (
        ((final_equity - initial_capital) / initial_capital) * 100.0
        if initial_capital > 0
        else 0.0
    )

    # Bar-to-bar returns for Sharpe & Sortino
    step_secs = INTERVAL_SECONDS.get(interval, 3600)
    periods_per_year = SECONDS_PER_YEAR / float(step_secs)
    returns: list[float] = []
    for idx in range(1, len(equity_curve)):
        prev_eq = equity_curve[idx - 1].equity_usdt
        curr_eq = equity_curve[idx].equity_usdt
        if prev_eq > 0:
            returns.append((curr_eq - prev_eq) / prev_eq)

    sharpe_ratio = 0.0
    sortino_ratio = 0.0
    if len(returns) >= 2:
        mean_r = sum(returns) / len(returns)
        var_r = sum((r - mean_r) ** 2 for r in returns) / (len(returns) - 1)
        std_r = math.sqrt(var_r)
        if std_r > 1e-12:
            sharpe_ratio = (mean_r / std_r) * math.sqrt(periods_per_year)

        downside_sq = [min(0.0, r) ** 2 for r in returns]
        downside_dev = math.sqrt(sum(downside_sq) / len(returns))
        if downside_dev > 1e-12:
            sortino_ratio = (mean_r / downside_dev) * math.sqrt(periods_per_year)

    # CAGR & Calmar
    cagr_pct = 0.0
    if len(equity_curve) >= 2 and initial_capital > 0 and final_equity > 0:
        elapsed_secs = max(
            float(step_secs),
            (equity_curve[-1].ts_ns - equity_curve[0].ts_ns) / float(NANOS_PER_SEC),
        )
        years = elapsed_secs / SECONDS_PER_YEAR
        if years > 0:
            ratio = final_equity / initial_capital
            # Clamp extreme exponentiation on very short windows
            eff_years = max(years, 7.0 / 365.0)
            cagr_pct = (math.pow(ratio, 1.0 / eff_years) - 1.0) * 100.0
    calmar_ratio = (cagr_pct / max_dd_pct) if max_dd_pct > 1e-6 else 0.0

    # Monthly returns grouped by UTC YYYY-MM
    monthly_buckets: dict[tuple[int, int], list[float]] = defaultdict(list)
    for pt in equity_curve:
        dt = datetime.fromtimestamp(pt.time, tz=UTC)
        monthly_buckets[(dt.year, dt.month)].append(pt.equity_usdt)

    monthly_returns: list[MonthlyReturn] = []
    prev_month_end = initial_capital
    for (year, month) in sorted(monthly_buckets):
        vals = monthly_buckets[(year, month)]
        end_val = vals[-1]
        m_ret = ((end_val - prev_month_end) / prev_month_end * 100.0) if prev_month_end > 0 else 0.0
        monthly_returns.append(
            MonthlyReturn(
                year=year,
                month=month,
                label=f"{year:04d}-{month:02d}",
                return_pct=round(m_ret, 4),
            )
        )
        prev_month_end = end_val

    # Extract fills, positions, commissions & trade markers
    trade_markers: list[TradeMarker] = []
    trades: list[BacktestTradeRecord] = []
    total_commission_charged = 0.0

    # Combine closed netting position snapshots + active/latest positions (deduplicated)
    seen_pos_keys: set[tuple[str, int]] = set()
    positions: list[Any] = []
    for pos in [*engine.cache.position_snapshots(), *engine.cache.positions()]:
        key = (str(pos.id), int(pos.ts_opened))
        if key not in seen_pos_keys:
            seen_pos_keys.add(key)
            positions.append(pos)

    closed_positions = [p for p in positions if p.is_closed]
    pos_realized_pnls: list[float] = []
    funding_adjustments_usdt = 0.0
    seen_trade_keys: set[tuple[str, str]] = set()

    for pos in positions:
        for adj in pos.adjustments():
            if adj.pnl_change is not None:
                funding_adjustments_usdt += float(money_to_decimal(adj.pnl_change))
        if pos.is_closed and pos.realized_pnl is not None:
            pos_realized_pnls.append(float(money_to_decimal(pos.realized_pnl)))

        for fill in pos.events():
            tkey = (str(fill.client_order_id), str(fill.trade_id))
            if tkey in seen_trade_keys:
                continue
            seen_trade_keys.add(tkey)
            qty_val = float(to_decimal(str(fill.last_qty)))
            px_val = float(to_decimal(str(fill.last_px)))
            comm_val = (
                float(money_to_decimal(fill.commission)) if fill.commission is not None else 0.0
            )
            total_commission_charged += comm_val
            side_str = "BUY" if fill.is_buy else "SELL"
            order_type_str = str(fill.order_type).split(".")[-1]
            ts_ns = int(fill.ts_event)
            ts_iso = unix_nanos_to_iso8601(ts_ns)

            trades.append(
                BacktestTradeRecord(
                    client_order_id=str(fill.client_order_id),
                    instrument_id=str(fill.instrument_id),
                    side=side_str,
                    order_type=order_type_str,
                    quantity=round(qty_val, 8),
                    price=round(px_val, 6),
                    notional_usdt=round(qty_val * px_val, 4),
                    commission_usdt=round(comm_val, 6),
                    realized_pnl_usdt=0.0,
                    ts_ns=ts_ns,
                    ts_iso=ts_iso,
                )
            )
            trade_markers.append(
                TradeMarker(
                    ts_ns=ts_ns,
                    ts_iso=ts_iso,
                    time=ts_ns // NANOS_PER_SEC,
                    instrument_id=str(fill.instrument_id),
                    side=side_str,
                    price=round(px_val, 6),
                    qty=round(qty_val, 8),
                    quantity=round(qty_val, 8),
                    commission_usdt=round(comm_val, 6),
                    order_type=order_type_str,
                    position="belowBar" if fill.is_buy else "aboveBar",
                    shape="arrowUp" if fill.is_buy else "arrowDown",
                    color="#10b981" if fill.is_buy else "#ef4444",
                    text=f"{side_str} {qty_val:.4g} @ {px_val:.2f}",
                    strategy_id=str(fill.strategy_id),
                )
            )

    trades.sort(key=lambda t: t.ts_ns)
    trade_markers.sort(key=lambda m: m.ts_ns)

    # Split total exchange friction into explicit fees vs slippage model component
    slippage_cost = total_commission_charged * max(0.0, min(1.0, slippage_share_ratio))
    pure_fees = total_commission_charged - slippage_cost

    # Estimated funding PnL: prefer actual Rust funding settlement adjustments, else estimate
    signals = (
        strategy.get_telemetry_snapshot() if hasattr(strategy, "get_telemetry_snapshot") else {}
    )
    est_funding = (
        funding_adjustments_usdt
        if abs(funding_adjustments_usdt) > 1e-9
        else float(signals.get("cumulative_funding_usdt") or 0.0)
    )

    wins = [p for p in pos_realized_pnls if p > 0]
    losses = [p for p in pos_realized_pnls if p < 0]
    win_rate_pct = (len(wins) / len(pos_realized_pnls) * 100.0) if pos_realized_pnls else 0.0
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    if gross_loss > 1e-9:
        profit_factor = gross_profit / gross_loss
    elif gross_profit > 0:
        profit_factor = 99.99
    else:
        profit_factor = 0.0

    avg_trade_pnl = (sum(pos_realized_pnls) / len(pos_realized_pnls)) if pos_realized_pnls else 0.0
    exposure_pct = (exposed_bars / len(samples) * 100.0) if samples else 0.0

    metrics = BacktestMetrics(
        initial_capital_usdt=round(initial_capital, 4),
        final_equity_usdt=round(final_equity, 4),
        total_return_pct=round(total_return_pct, 4),
        cagr_pct=round(cagr_pct, 4),
        sharpe_ratio=round(sharpe_ratio, 4),
        sortino_ratio=round(sortino_ratio, 4),
        calmar_ratio=round(calmar_ratio, 4),
        max_drawdown_pct=round(max_dd_pct, 4),
        win_rate_pct=round(win_rate_pct, 4),
        profit_factor=round(profit_factor, 4),
        total_trades=len(trades),
        closed_positions=len(closed_positions),
        winning_positions=len(wins),
        losing_positions=len(losses),
        total_fees_usdt=round(pure_fees, 4),
        estimated_slippage_usdt=round(slippage_cost, 4),
        estimated_funding_pnl_usdt=round(est_funding, 4),
        avg_trade_pnl_usdt=round(avg_trade_pnl, 4),
        exposure_time_pct=round(exposure_pct, 2),
    )
    return metrics, equity_curve, monthly_returns, trade_markers, trades


def run_backtest_in_process(request: BacktestRequest) -> BacktestReport:
    """Execute a single ``BacktestEngine`` run cleanly inside the current process."""
    started_at = _now_iso()
    t0 = time.perf_counter()

    clean_symbol = request.symbol.strip().upper().replace("/", "").replace("-", "")
    validated_params = validate_strategy_params(request.strategy_id, request.params)

    engine: BacktestEngine | None = None
    try:
        spot_inst, perp_inst, ref_px = _create_reference_instruments(clean_symbol)
        spot_bar_type = resolve_bar_type(spot_inst.id, request.interval)
        perp_bar_type = resolve_bar_type(perp_inst.id, request.interval)
        need_spot = request.strategy_id == "funding_basis_carry"

        start_ns = _parse_iso_to_ns(request.start_time)
        end_ns = _parse_iso_to_ns(request.end_time)

        data_source: str = "synthetic"
        loaded = (
            _load_catalog_data(
                catalog_dir=request.catalog_dir,
                spot_bar_type=spot_bar_type,
                perp_bar_type=perp_bar_type,
                perp_id=perp_inst.id,
                need_spot=need_spot,
                start_ns=start_ns,
                end_ns=end_ns,
            )
            if request.catalog_dir
            else None
        )

        if loaded is not None:
            spot_bars, perp_bars, funding_updates = loaded
            data_source = "catalog"
        elif request.use_synthetic_if_missing:
            spot_bars, perp_bars, funding_updates = _generate_synthetic_market_data(
                strategy_id=request.strategy_id,
                spot_instrument=spot_inst,
                perp_instrument=perp_inst,
                spot_bar_type=spot_bar_type,
                perp_bar_type=perp_bar_type,
                ref_price=ref_px,
                interval=request.interval,
                num_bars=request.synthetic_bars,
                seed=request.synthetic_seed,
                start_ns=start_ns,
            )
            data_source = "synthetic"
        else:
            raise FileNotFoundError(
                f"No catalog data found in '{request.catalog_dir}' for "
                f"{clean_symbol} ({request.interval})"
            )

        usdt = Currency.from_str("USDT")
        binance_venue = Venue("BINANCE")

        # Include slippage bps in effective taker friction for realistic SimulatedExchange PnL
        slip_rate = request.slippage_bps / Decimal("10000")
        spot_maker = request.spot_maker_fee_bps / Decimal("10000")
        spot_taker_eff = (request.spot_taker_fee_bps / Decimal("10000")) + slip_rate
        fut_maker = request.futures_maker_fee_bps / Decimal("10000")
        fut_taker_eff = (request.futures_taker_fee_bps / Decimal("10000")) + slip_rate

        avg_taker_eff = float(
            fut_taker_eff if not need_spot else (spot_taker_eff + fut_taker_eff) / Decimal("2")
        )
        slippage_share_ratio = (float(slip_rate) / avg_taker_eff) if avg_taker_eff > 0 else 0.0

        engine = BacktestEngine(
            config=BacktestEngineConfig(
                trader_id=TraderId(f"BT-{request.run_id[:8].upper()}"),
                bypass_logging=True,
                run_analysis=True,
                portfolio=PortfolioConfig(bar_updates=True, equity_curve=True),
            )
        )

        leverages: dict[InstrumentId, Decimal] = {perp_inst.id: request.leverage}
        fee_overrides: dict[InstrumentId, tuple[Decimal, Decimal]] = {
            perp_inst.id: (fut_maker, fut_taker_eff),
        }
        if need_spot:
            leverages[spot_inst.id] = Decimal("1")
            fee_overrides[spot_inst.id] = (spot_maker, spot_taker_eff)

        engine.add_venue(
            venue=binance_venue,
            oms_type=OmsType.NETTING,
            account_type=AccountType.MARGIN,
            starting_balances=[Money.from_str(f"{request.initial_capital_usdt:.2f} USDT")],
            base_currency=usdt,
            default_leverage=request.leverage,
            leverages=leverages,
            fee_model=MakerTakerFeeModel(
                maker_rate=fut_maker,
                taker_rate=fut_taker_eff,
                overrides=fee_overrides,
            ),
            fill_model=DefaultFillModel(
                prob_fill_on_limit=1.0,
                prob_slippage=request.prob_slippage,
                random_seed=request.synthetic_seed,
            ),
            margin_model=LeveragedMarginModel(),
            latency_model=StaticLatencyModel(
                base_latency_nanos=request.latency_ms * 1_000_000,
            ),
            bar_execution=True,
            reject_stop_orders=False,
        )

        if need_spot:
            engine.add_instrument(spot_inst)
        engine.add_instrument(perp_inst)

        # Register optional native execution algorithms if supported by the installed wheel
        algo_type = str(validated_params.get("exec_algorithm_type", "NONE")).upper()
        if algo_type == "SPLIT" and SplitAlgorithm is not None:
            engine.add_exec_algorithm(SplitAlgorithm(ExecutionAlgorithmConfig()))
        elif algo_type == "TWAP" and TwapAlgorithm is not None:
            engine.add_exec_algorithm(TwapAlgorithm(ExecutionAlgorithmConfig()))

        strategy, _ = build_strategy_instance(
            request.strategy_id,
            symbol=clean_symbol,
            interval=request.interval,
            params=validated_params,
            subscribe_quotes=False,
        )
        recorder = _EquityRecorderStrategy(
            _EquityRecorderConfig(
                strategy_id=StrategyId("STUDIO-EQREC-001"),
                bar_type=perp_bar_type,
                venue=binance_venue,
            )
        )

        engine.add_strategy(strategy)
        engine.add_strategy(recorder)

        if need_spot and spot_bars:
            engine.add_data(spot_bars, sort=False)
        engine.add_data(perp_bars, sort=False)
        if funding_updates:
            engine.add_data(funding_updates, sort=False)
        engine.sort_data()

        engine.run()

        metrics, equity_curve, monthly_returns, markers, trades = _compute_analytics(
            initial_capital=float(request.initial_capital_usdt),
            samples=recorder.samples,
            interval=request.interval,
            engine=engine,
            strategy=strategy,
            slippage_share_ratio=slippage_share_ratio,
        )

        elapsed = round(time.perf_counter() - t0, 4)
        return BacktestReport(
            run_id=request.run_id,
            strategy_id=request.strategy_id,
            symbol=clean_symbol,
            interval=request.interval,
            status="COMPLETED",
            data_source="catalog" if data_source == "catalog" else "synthetic",
            bars_processed=len(perp_bars),
            funding_updates_processed=len(funding_updates),
            elapsed_secs=elapsed,
            started_at=started_at,
            finished_at=_now_iso(),
            params=validated_params,
            metrics=metrics,
            equity_curve=equity_curve,
            monthly_returns=monthly_returns,
            trade_markers=markers,
            trades=trades,
            strategy_signals=strategy.get_telemetry_snapshot(),
        )
    except Exception as exc:
        elapsed = round(time.perf_counter() - t0, 4)
        return BacktestReport(
            run_id=request.run_id,
            strategy_id=request.strategy_id,
            symbol=clean_symbol,
            interval=request.interval,
            status="FAILED",
            elapsed_secs=elapsed,
            started_at=started_at,
            finished_at=_now_iso(),
            params=validated_params,
            error=f"{type(exc).__name__}: {exc}",
        )
    finally:
        if engine is not None:
            with contextlib.suppress(Exception):
                engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Nautilus Quant Studio isolated backtest worker")
    parser.add_argument("--request-file", type=str, required=True, help="Input JSON request file")
    parser.add_argument("--output-file", type=str, required=True, help="Output JSON report file")
    args = parser.parse_args(argv)

    req_path = Path(args.request_file)
    out_path = Path(args.output_file)
    request = BacktestRequest.model_validate_json(req_path.read_text(encoding="utf-8"))
    report = run_backtest_in_process(request)
    out_path.write_text(report.model_dump_json(), encoding="utf-8")
    return 0 if report.status == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
