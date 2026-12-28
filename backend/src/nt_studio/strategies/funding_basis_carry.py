"""Strategy 1: Spot + USD-M Perpetual Cash-and-Carry Funding & Basis Arbitrage."""

from __future__ import annotations

import contextlib
from datetime import timedelta
from decimal import Decimal
from typing import Any

from nt_studio.compat.nautilus import (
    Bar,
    BarType,
    FundingRateUpdate,
    InstrumentId,
    OrderCanceled,
    OrderFilled,
    OrderRejected,
    OrderSide,
    QuoteTick,
    TimeEvent,
    TimeInForce,
)
from nt_studio.strategies.base import StudioStrategyBase, StudioStrategyConfig, to_decimal

TAG_ENTRY_SPOT = "FBC_ENTRY_SPOT"
TAG_HEDGE_PERP = "FBC_HEDGE_PERP"
TAG_EXIT_SPOT = "FBC_EXIT_SPOT"
TAG_EXIT_PERP = "FBC_EXIT_PERP"
TAG_REBALANCE_PERP = "FBC_REBALANCE_PERP"

DELTA_TIMER_NAME = "fbc_delta_monitor"


class FundingBasisCarryConfig(StudioStrategyConfig):
    """Configuration for ``FundingBasisCarryStrategy``."""

    def __init__(
        self,
        *,
        spot_instrument_id: InstrumentId | str,
        perp_instrument_id: InstrumentId | str,
        spot_bar_type: BarType | str | None = None,
        perp_bar_type: BarType | str | None = None,
        subscribe_quotes: bool = True,
        target_notional_usdt: Decimal | float | str = Decimal("10000"),
        slice_notional_usdt: Decimal | float | str = Decimal("2500"),
        min_annual_funding_pct: Decimal | float | str = Decimal("12.0"),
        exit_annual_funding_pct: Decimal | float | str = Decimal("3.0"),
        exit_confirm_periods: int = 3,
        funding_ema_alpha: Decimal | float | str = Decimal("0.40"),
        funding_intervals_per_year: int = 1095,
        min_entry_basis_bps: Decimal | float | str = Decimal("8.0"),
        take_profit_basis_bps: Decimal | float | str = Decimal("-5.0"),
        estimated_roundtrip_cost_bps: Decimal | float | str = Decimal("14.0"),
        max_delta_drift_pct: Decimal | float | str = Decimal("1.5"),
        min_margin_ratio_pct: Decimal | float | str = Decimal("20.0"),
        use_post_only_primary: bool = True,
        bar_only_fallback_ioc: bool = True,
        delta_check_interval_secs: int = 30,
        max_leg_quote_skew_secs: int = 5,
        **_kwargs: Any,
    ) -> None:
        super().__init__(**_kwargs)
        self.spot_instrument_id = (
            InstrumentId.from_str(spot_instrument_id)
            if isinstance(spot_instrument_id, str)
            else spot_instrument_id
        )
        self.perp_instrument_id = (
            InstrumentId.from_str(perp_instrument_id)
            if isinstance(perp_instrument_id, str)
            else perp_instrument_id
        )
        self.spot_bar_type = (
            BarType.from_str(spot_bar_type)
            if isinstance(spot_bar_type, str)
            else spot_bar_type
        )
        self.perp_bar_type = (
            BarType.from_str(perp_bar_type)
            if isinstance(perp_bar_type, str)
            else perp_bar_type
        )
        self.subscribe_quotes = bool(subscribe_quotes)
        self.target_notional_usdt = to_decimal(target_notional_usdt)
        self.slice_notional_usdt = to_decimal(slice_notional_usdt)
        self.min_annual_funding_pct = to_decimal(min_annual_funding_pct)
        self.exit_annual_funding_pct = to_decimal(exit_annual_funding_pct)
        self.exit_confirm_periods = max(1, int(exit_confirm_periods))
        self.funding_ema_alpha = to_decimal(funding_ema_alpha)
        self.funding_intervals_per_year = max(1, int(funding_intervals_per_year))
        self.min_entry_basis_bps = to_decimal(min_entry_basis_bps)
        self.take_profit_basis_bps = to_decimal(take_profit_basis_bps)
        self.estimated_roundtrip_cost_bps = to_decimal(estimated_roundtrip_cost_bps)
        self.max_delta_drift_pct = to_decimal(max_delta_drift_pct)
        self.min_margin_ratio_pct = to_decimal(min_margin_ratio_pct)
        self.use_post_only_primary = bool(use_post_only_primary)
        self.bar_only_fallback_ioc = bool(bar_only_fallback_ioc)
        self.delta_check_interval_secs = max(1, int(delta_check_interval_secs))
        self.max_leg_quote_skew_secs = max(1, int(max_leg_quote_skew_secs))


class FundingBasisCarryStrategy(StudioStrategyBase):
    """Market-neutral Spot Long + USD-M Perpetual Short funding & basis carry engine.

    Features:
    - Seamless dual-mode market data support: live quote ticks OR bar-only backtests.
    - Smoothed EMA annualized funding rate filter + entry basis net-of-cost gate.
    - Sliced tranche execution with primary-leg Post-Only limit (or IOC/Market fallback
      in bar-only backtests) and immediate opposite-leg fill hedging.
    - Periodic + event-driven Delta drift monitor auto-rebalancing any unhedged residual.
    - Clean dual-leg unwind on sustained funding decay, basis convergence take-profit,
      or futures margin safety-cushion breach.
    """

    strategy_kind: str = "funding_basis_carry"

    def __init__(self, config: FundingBasisCarryConfig) -> None:
        super().__init__(config)
        self._spot_bid: Decimal | None = None
        self._spot_ask: Decimal | None = None
        self._perp_bid: Decimal | None = None
        self._perp_ask: Decimal | None = None
        self._spot_ts_ns: int = 0
        self._perp_ts_ns: int = 0
        self._has_live_quotes: bool = False

        # Funding & basis tracking
        self._latest_funding_rate: Decimal | None = None
        self._annual_funding_pct: Decimal | None = None
        self._smoothed_annual_funding_pct: Decimal | None = None
        self._low_funding_streak: int = 0
        self._last_funding_ts_ns: int = 0
        self._cumulative_funding_usdt: Decimal = Decimal("0")

        # Weighted entry prices for basis PnL tracking
        self._avg_entry_spot_px: Decimal = Decimal("0")
        self._avg_entry_perp_px: Decimal = Decimal("0")
        self._tracked_spot_qty: Decimal = Decimal("0")
        self._tracked_perp_qty: Decimal = Decimal("0")
        self._realized_basis_pnl_usdt: Decimal = Decimal("0")

        # Execution & legging state
        self._pending_entry_spot_ids: set[str] = set()
        self._pending_hedge_perp_ids: set[str] = set()
        self._pending_exit_ids: set[str] = set()
        self._pending_rebalance_ids: set[str] = set()
        self._rebalance_count: int = 0
        self._last_exit_reason: str | None = None
        self._unwinding: bool = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def on_start(self) -> None:
        super().on_start()
        cfg = self.config
        if cfg.subscribe_quotes:
            self.subscribe_quotes(cfg.spot_instrument_id)
            self.subscribe_quotes(cfg.perp_instrument_id)
        if cfg.spot_bar_type is not None:
            self.subscribe_bars(cfg.spot_bar_type)
        if cfg.perp_bar_type is not None:
            self.subscribe_bars(cfg.perp_bar_type)
        self.subscribe_funding_rates(cfg.perp_instrument_id)

        with contextlib.suppress(Exception):
            self.clock.set_timer(
                name=DELTA_TIMER_NAME,
                interval=timedelta(seconds=cfg.delta_check_interval_secs),
            )

        self._publish_telemetry()

    def on_stop(self) -> None:
        try:
            if DELTA_TIMER_NAME in self.clock.timer_names():
                self.clock.cancel_timer(DELTA_TIMER_NAME)
        except Exception:
            pass
        self._cancel_open_entry_orders()
        super().on_stop()

    def on_time_event(self, event: TimeEvent) -> None:
        if event.name == DELTA_TIMER_NAME:
            self._check_delta_drift()
            self._publish_telemetry(ts_ns=event.ts_event)

    # ------------------------------------------------------------------
    # Market data handlers
    # ------------------------------------------------------------------
    def on_quote(self, quote: QuoteTick) -> None:
        self._has_live_quotes = True
        bid = to_decimal(str(quote.bid_price))
        ask = to_decimal(str(quote.ask_price))
        if quote.instrument_id == self.config.spot_instrument_id:
            self._spot_bid = bid
            self._spot_ask = ask
            self._spot_ts_ns = quote.ts_event
        elif quote.instrument_id == self.config.perp_instrument_id:
            self._perp_bid = bid
            self._perp_ask = ask
            self._perp_ts_ns = quote.ts_event
        else:
            return
        self._evaluate_strategy(ts_ns=quote.ts_event)

    def on_bar(self, bar: Bar) -> None:
        close_px = to_decimal(str(bar.close))
        if self.config.spot_bar_type is not None and bar.bar_type == self.config.spot_bar_type:
            if not self._has_live_quotes:
                self._spot_bid = close_px
                self._spot_ask = close_px
                self._spot_ts_ns = bar.ts_event
        elif self.config.perp_bar_type is not None and bar.bar_type == self.config.perp_bar_type:
            if not self._has_live_quotes:
                self._perp_bid = close_px
                self._perp_ask = close_px
                self._perp_ts_ns = bar.ts_event
        else:
            return
        self._check_delta_drift()
        self._evaluate_strategy(ts_ns=bar.ts_event)

    def on_funding_rate(self, funding_rate: FundingRateUpdate) -> None:
        if funding_rate.instrument_id != self.config.perp_instrument_id:
            return

        rate = to_decimal(funding_rate.rate)
        annual_pct = rate * Decimal(self.config.funding_intervals_per_year) * Decimal("100")

        if self._smoothed_annual_funding_pct is None:
            smoothed = annual_pct
        else:
            alpha = self.config.funding_ema_alpha
            prev = self._smoothed_annual_funding_pct
            smoothed = alpha * annual_pct + (Decimal("1") - alpha) * prev

        self._latest_funding_rate = rate
        self._annual_funding_pct = annual_pct
        self._smoothed_annual_funding_pct = smoothed

        if smoothed < self.config.exit_annual_funding_pct:
            self._low_funding_streak += 1
        else:
            self._low_funding_streak = 0

        # Track cumulative funding earned on open short perp exposure
        if funding_rate.ts_event > self._last_funding_ts_ns:
            self._last_funding_ts_ns = funding_rate.ts_event
            perp_qty = self.get_net_position_decimal(self.config.perp_instrument_id)
            ref_px = self._perp_bid or self._spot_bid
            if perp_qty < Decimal("0") and ref_px is not None and ref_px > Decimal("0"):
                # Positive funding pays shorts: (-perp_qty) * ref_px * rate
                self._cumulative_funding_usdt += (-perp_qty) * ref_px * rate

        self._evaluate_strategy(ts_ns=funding_rate.ts_event)

    # ------------------------------------------------------------------
    # Order fill / rejection lifecycle (Legging Risk Guard)
    # ------------------------------------------------------------------
    def on_order_filled(self, event: OrderFilled) -> None:
        cid = str(event.client_order_id)
        filled_qty = to_decimal(str(event.last_qty))
        filled_px = to_decimal(str(event.last_px))

        order = self.cache.order(event.client_order_id)
        is_closed = bool(order is not None and getattr(order, "is_closed", False))

        if cid in self._pending_entry_spot_ids:
            if is_closed:
                self._pending_entry_spot_ids.discard(cid)
            # Update weighted average spot entry price
            new_total = self._tracked_spot_qty + filled_qty
            if new_total > Decimal("0"):
                self._avg_entry_spot_px = (
                    self._avg_entry_spot_px * self._tracked_spot_qty + filled_px * filled_qty
                ) / new_total
                self._tracked_spot_qty = new_total
            # IMMEDIATELY hedge filled spot quantity on perpetual leg!
            self._submit_perp_hedge(filled_qty, OrderSide.SELL, TAG_HEDGE_PERP, reduce_only=False)

        elif cid in self._pending_hedge_perp_ids:
            if is_closed:
                self._pending_hedge_perp_ids.discard(cid)
            new_total = self._tracked_perp_qty + filled_qty
            if new_total > Decimal("0"):
                self._avg_entry_perp_px = (
                    self._avg_entry_perp_px * self._tracked_perp_qty + filled_px * filled_qty
                ) / new_total
                self._tracked_perp_qty = new_total

        elif cid in self._pending_exit_ids:
            if is_closed:
                self._pending_exit_ids.discard(cid)
            if event.instrument_id == self.config.spot_instrument_id:
                self._tracked_spot_qty = max(Decimal("0"), self._tracked_spot_qty - filled_qty)
                if self._tracked_spot_qty == Decimal("0"):
                    self._avg_entry_spot_px = Decimal("0")
            elif event.instrument_id == self.config.perp_instrument_id:
                has_entry_prices = (
                    self._avg_entry_perp_px > Decimal("0")
                    and self._avg_entry_spot_px > Decimal("0")
                )
                if has_entry_prices:
                    # Capture realized basis compression on closed hedged slice
                    entry_spread = self._avg_entry_perp_px - self._avg_entry_spot_px
                    exit_spot = self._spot_bid or self._avg_entry_spot_px
                    exit_spread = filled_px - exit_spot
                    self._realized_basis_pnl_usdt += (entry_spread - exit_spread) * filled_qty
                self._tracked_perp_qty = max(Decimal("0"), self._tracked_perp_qty - filled_qty)
                if self._tracked_perp_qty == Decimal("0"):
                    self._avg_entry_perp_px = Decimal("0")

            spot_pos = self.get_net_position_decimal(self.config.spot_instrument_id)
            perp_pos = self.get_net_position_decimal(self.config.perp_instrument_id)
            if spot_pos == Decimal("0") and perp_pos == Decimal("0"):
                self._unwinding = False

        elif cid in self._pending_rebalance_ids and is_closed:
            self._pending_rebalance_ids.discard(cid)

        self._publish_telemetry(ts_ns=event.ts_event)

    def on_order_canceled(self, event: OrderCanceled) -> None:
        cid = str(event.client_order_id)
        self._pending_entry_spot_ids.discard(cid)
        self._pending_hedge_perp_ids.discard(cid)
        self._pending_exit_ids.discard(cid)
        self._pending_rebalance_ids.discard(cid)

    def on_order_rejected(self, event: OrderRejected) -> None:
        cid = str(event.client_order_id)
        was_entry_spot = cid in self._pending_entry_spot_ids
        self._pending_entry_spot_ids.discard(cid)
        self._pending_hedge_perp_ids.discard(cid)
        self._pending_exit_ids.discard(cid)
        self._pending_rebalance_ids.discard(cid)
        if was_entry_spot:
            self.log.warning(
                f"FundingBasisCarry primary entry order {cid} rejected: {event.reason}"
            )

    # ------------------------------------------------------------------
    # Core carry evaluation
    # ------------------------------------------------------------------
    def _compute_basis_bps(self) -> tuple[Decimal | None, Decimal | None]:
        if (
            self._spot_bid is None
            or self._spot_ask is None
            or self._perp_bid is None
            or self._perp_ask is None
            or self._spot_ask <= Decimal("0")
            or self._spot_bid <= Decimal("0")
        ):
            return None, None
        # Guard against stale cross-leg timestamp skew (bar arrival ordering or WS lag)
        max_skew_ns = self.config.max_leg_quote_skew_secs * 1_000_000_000
        if (
            self._spot_ts_ns > 0
            and self._perp_ts_ns > 0
            and abs(self._spot_ts_ns - self._perp_ts_ns) > max_skew_ns
        ):
            return None, None
        entry_bps = ((self._perp_bid - self._spot_ask) / self._spot_ask) * Decimal("10000")
        exit_bps = ((self._perp_ask - self._spot_bid) / self._spot_bid) * Decimal("10000")
        return entry_bps, exit_bps

    def _compute_delta_drift_pct(self) -> Decimal:
        spot_qty = self.get_net_position_decimal(self.config.spot_instrument_id)
        perp_qty = self.get_net_position_decimal(self.config.perp_instrument_id)
        gross_leg = max(abs(spot_qty), abs(perp_qty))
        if gross_leg <= Decimal("0"):
            return Decimal("0")
        net_delta = spot_qty + perp_qty
        return (abs(net_delta) / gross_leg) * Decimal("100")

    def _evaluate_strategy(self, ts_ns: int | None = None) -> None:
        entry_bps, exit_bps = self._compute_basis_bps()
        if entry_bps is None or exit_bps is None:
            self._publish_telemetry(ts_ns=ts_ns)
            return

        spot_qty = self.get_net_position_decimal(self.config.spot_instrument_id)
        perp_qty = self.get_net_position_decimal(self.config.perp_instrument_id)
        has_position = abs(spot_qty) > Decimal("0") or abs(perp_qty) > Decimal("0")

        margin_ratio = self.get_margin_ratio_pct(self.config.perp_instrument_id.venue)

        # 1. Exit checks take absolute priority over new entries
        if has_position:
            exit_reason = self._check_exit_conditions(exit_bps, margin_ratio)
            if exit_reason is not None:
                self._initiate_exit(exit_reason)
                self._publish_telemetry(ts_ns=ts_ns)
                return

        # 2. Entry / scale-in checks (gated by risk-halt & pause controls)
        if (
            not self._unwinding
            and self.can_open_new_entries()
            and self._smoothed_annual_funding_pct is not None
            and not self._pending_entry_spot_ids
            and not self._pending_hedge_perp_ids
            and not self._pending_exit_ids
        ):
            if margin_ratio is not None and margin_ratio < self.config.min_margin_ratio_pct:
                self._publish_telemetry(ts_ns=ts_ns)
                return

            # Expected 7-day funding carry in bps + entry basis must clear roundtrip fees/slippage
            expected_7d_funding_bps = (
                self._smoothed_annual_funding_pct * Decimal("100") * Decimal("7") / Decimal("365")
            )
            net_carry_edge_bps = entry_bps + expected_7d_funding_bps
            funding_ok = self._smoothed_annual_funding_pct >= self.config.min_annual_funding_pct
            basis_ok = entry_bps >= self.config.min_entry_basis_bps
            cost_ok = net_carry_edge_bps >= self.config.estimated_roundtrip_cost_bps

            if funding_ok and basis_ok and cost_ok:
                self._try_scale_in_tranche()

        self._publish_telemetry(ts_ns=ts_ns)

    def _check_exit_conditions(
        self,
        exit_bps: Decimal,
        margin_ratio: Decimal | None,
    ) -> str | None:
        if margin_ratio is not None and margin_ratio < self.config.min_margin_ratio_pct:
            return "margin_safety_cushion"
        if (
            self._smoothed_annual_funding_pct is not None
            and self._low_funding_streak >= self.config.exit_confirm_periods
        ):
            return "funding_decay"
        if exit_bps <= self.config.take_profit_basis_bps:
            return "basis_take_profit"
        return None

    def _shared_size_increment(self, spot_inst: Any, perp_inst: Any) -> Decimal:
        return max(
            to_decimal(str(spot_inst.size_increment)),
            to_decimal(str(perp_inst.size_increment)),
        )

    def _try_scale_in_tranche(self) -> None:
        spot_inst = self.cache.instrument(self.config.spot_instrument_id)
        perp_inst = self.cache.instrument(self.config.perp_instrument_id)
        if spot_inst is None or perp_inst is None or self._spot_ask is None:
            return

        spot_qty = self.get_net_position_decimal(self.config.spot_instrument_id)
        current_notional = spot_qty * self._spot_ask
        remaining_notional = self.config.target_notional_usdt - current_notional
        if remaining_notional <= Decimal("0"):
            return

        slice_notional = min(self.config.slice_notional_usdt, remaining_notional)
        raw_qty = slice_notional / self._spot_ask
        shared_step = self._shared_size_increment(spot_inst, perp_inst)

        spot_order_qty = self.make_safe_qty(
            spot_inst, raw_qty, price=self._spot_ask, step_override=shared_step
        )
        perp_check_qty = self.make_safe_qty(
            perp_inst, raw_qty, price=self._perp_bid, step_override=shared_step
        )
        if spot_order_qty is None or perp_check_qty is None:
            return

        # Re-align exact qty to the smaller quantized quantity of both legs
        aligned_dec = min(to_decimal(str(spot_order_qty)), to_decimal(str(perp_check_qty)))
        aligned_spot_qty = self.make_safe_qty(
            spot_inst, aligned_dec, price=self._spot_ask, step_override=shared_step
        )
        if aligned_spot_qty is None:
            return

        use_post_only = self.config.use_post_only_primary and (
            self._has_live_quotes or not self.config.bar_only_fallback_ioc
        )
        if use_post_only and self._spot_bid is not None:
            limit_px = self.make_safe_price(spot_inst, self._spot_bid, round_down=True)
            order = self.order_factory.limit(
                instrument_id=self.config.spot_instrument_id,
                order_side=OrderSide.BUY,
                quantity=aligned_spot_qty,
                price=limit_px,
                time_in_force=TimeInForce.GTC,
                post_only=True,
                tags=[TAG_ENTRY_SPOT],
            )
        else:
            order = self.order_factory.market(
                instrument_id=self.config.spot_instrument_id,
                order_side=OrderSide.BUY,
                quantity=aligned_spot_qty,
                time_in_force=TimeInForce.IOC,
                tags=[TAG_ENTRY_SPOT],
            )

        self._pending_entry_spot_ids.add(str(order.client_order_id))
        self.submit_order(order)

    def _submit_perp_hedge(
        self,
        qty_dec: Decimal,
        side: OrderSide,
        tag: str,
        *,
        reduce_only: bool,
    ) -> None:
        perp_inst = self.cache.instrument(self.config.perp_instrument_id)
        if perp_inst is None:
            return
        ref_px = self._perp_bid if side == OrderSide.SELL else self._perp_ask
        hedge_qty = self.make_safe_qty(perp_inst, qty_dec, price=ref_px)
        if hedge_qty is None:
            return
        order = self.order_factory.market(
            instrument_id=self.config.perp_instrument_id,
            order_side=side,
            quantity=hedge_qty,
            time_in_force=TimeInForce.IOC,
            reduce_only=reduce_only,
            tags=[tag],
        )
        cid = str(order.client_order_id)
        if tag == TAG_HEDGE_PERP:
            self._pending_hedge_perp_ids.add(cid)
        elif tag == TAG_EXIT_PERP:
            self._pending_exit_ids.add(cid)
        elif tag == TAG_REBALANCE_PERP:
            self._pending_rebalance_ids.add(cid)
        self.submit_order(order)

    def _initiate_exit(self, reason: str) -> None:
        if self._pending_exit_ids:
            return
        self._unwinding = True
        self._last_exit_reason = reason
        self._cancel_open_entry_orders()

        spot_inst = self.cache.instrument(self.config.spot_instrument_id)
        perp_inst = self.cache.instrument(self.config.perp_instrument_id)
        spot_pos = self.get_net_position_decimal(self.config.spot_instrument_id)
        perp_pos = self.get_net_position_decimal(self.config.perp_instrument_id)

        if spot_inst is not None and spot_pos > Decimal("0"):
            exit_spot_qty = self.make_safe_qty(spot_inst, spot_pos, price=self._spot_bid)
            if exit_spot_qty is not None:
                order = self.order_factory.market(
                    instrument_id=self.config.spot_instrument_id,
                    order_side=OrderSide.SELL,
                    quantity=exit_spot_qty,
                    time_in_force=TimeInForce.IOC,
                    tags=[TAG_EXIT_SPOT],
                )
                self._pending_exit_ids.add(str(order.client_order_id))
                self.submit_order(order)

        if perp_inst is not None and perp_pos < Decimal("0"):
            self._submit_perp_hedge(-perp_pos, OrderSide.BUY, TAG_EXIT_PERP, reduce_only=True)
        elif perp_inst is not None and perp_pos > Decimal("0"):
            self._submit_perp_hedge(perp_pos, OrderSide.SELL, TAG_EXIT_PERP, reduce_only=True)

    def _check_delta_drift(self) -> None:
        """Auto-rebalance any residual unhedged delta exceeding ``max_delta_drift_pct``."""
        if (
            self._pending_hedge_perp_ids
            or self._pending_exit_ids
            or self._pending_rebalance_ids
            or self._unwinding
        ):
            return

        drift_pct = self._compute_delta_drift_pct()
        if drift_pct <= self.config.max_delta_drift_pct:
            return

        spot_qty = self.get_net_position_decimal(self.config.spot_instrument_id)
        perp_qty = self.get_net_position_decimal(self.config.perp_instrument_id)
        net_delta = spot_qty + perp_qty
        if net_delta == Decimal("0"):
            return

        # Rebalance on the more liquid USD-M perpetual leg
        if net_delta > Decimal("0"):
            # Excess long spot -> sell additional perp
            self._submit_perp_hedge(
                net_delta, OrderSide.SELL, TAG_REBALANCE_PERP, reduce_only=False
            )
            self._rebalance_count += 1
        else:
            # Excess short perp -> buy back excess perp
            reduce_only = perp_qty < Decimal("0")
            self._submit_perp_hedge(
                -net_delta, OrderSide.BUY, TAG_REBALANCE_PERP, reduce_only=reduce_only
            )
            self._rebalance_count += 1

    def _cancel_open_entry_orders(self) -> None:
        for cid_str in list(self._pending_entry_spot_ids):
            try:
                for order in self.cache.orders_open(
                    instrument_id=self.config.spot_instrument_id,
                    strategy_id=self.strategy_id,
                ):
                    if str(order.client_order_id) == cid_str:
                        self.cancel_order(order.client_order_id)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Telemetry & persistence
    # ------------------------------------------------------------------
    def _estimate_unrealized_basis_pnl(self) -> Decimal:
        spot_qty = self.get_net_position_decimal(self.config.spot_instrument_id)
        perp_qty = self.get_net_position_decimal(self.config.perp_instrument_id)
        hedged_qty = min(max(spot_qty, Decimal("0")), max(-perp_qty, Decimal("0")))
        if (
            hedged_qty <= Decimal("0")
            or self._avg_entry_spot_px <= Decimal("0")
            or self._avg_entry_perp_px <= Decimal("0")
            or self._spot_bid is None
            or self._perp_ask is None
        ):
            return Decimal("0")
        entry_spread = self._avg_entry_perp_px - self._avg_entry_spot_px
        curr_spread = self._perp_ask - self._spot_bid
        return (entry_spread - curr_spread) * hedged_qty

    def _publish_telemetry(self, ts_ns: int | None = None) -> None:
        entry_bps, exit_bps = self._compute_basis_bps()
        spot_qty = self.get_net_position_decimal(self.config.spot_instrument_id)
        perp_qty = self.get_net_position_decimal(self.config.perp_instrument_id)
        drift_pct = self._compute_delta_drift_pct()
        margin_ratio = self.get_margin_ratio_pct(self.config.perp_instrument_id.venue)
        total_basis_pnl = self._realized_basis_pnl_usdt + self._estimate_unrealized_basis_pnl()

        if self._unwinding:
            state = "UNWINDING"
        elif spot_qty > Decimal("0") and perp_qty < Decimal("0"):
            spot_notional = spot_qty * (self._spot_ask or Decimal("0"))
            state = (
                "HEDGED"
                if spot_notional >= self.config.target_notional_usdt * Decimal("0.95")
                else "SCALING_IN"
            )
        elif abs(spot_qty) > Decimal("0") or abs(perp_qty) > Decimal("0"):
            state = "REBALANCING"
        else:
            state = "FLAT"

        self.update_signal(
            ts_ns=ts_ns,
            state=state,
            spot_price=self._spot_ask,
            perp_price=self._perp_bid,
            entry_basis_bps=entry_bps,
            exit_basis_bps=exit_bps,
            latest_funding_rate=self._latest_funding_rate,
            annual_funding_pct=self._annual_funding_pct,
            smoothed_annual_funding_pct=self._smoothed_annual_funding_pct,
            low_funding_streak=self._low_funding_streak,
            spot_qty=spot_qty,
            perp_qty=perp_qty,
            delta_drift_pct=drift_pct,
            margin_ratio_pct=margin_ratio,
            cumulative_funding_usdt=self._cumulative_funding_usdt,
            estimated_basis_pnl_usdt=total_basis_pnl,
            rebalance_count=self._rebalance_count,
            last_exit_reason=self._last_exit_reason,
        )

    def get_persistent_state(self) -> dict[str, Any]:
        return {
            "smoothed_annual_funding_pct": (
                str(self._smoothed_annual_funding_pct)
                if self._smoothed_annual_funding_pct is not None
                else None
            ),
            "low_funding_streak": self._low_funding_streak,
            "last_funding_ts_ns": self._last_funding_ts_ns,
            "cumulative_funding_usdt": str(self._cumulative_funding_usdt),
            "avg_entry_spot_px": str(self._avg_entry_spot_px),
            "avg_entry_perp_px": str(self._avg_entry_perp_px),
            "tracked_spot_qty": str(self._tracked_spot_qty),
            "tracked_perp_qty": str(self._tracked_perp_qty),
            "realized_basis_pnl_usdt": str(self._realized_basis_pnl_usdt),
            "rebalance_count": self._rebalance_count,
            "last_exit_reason": self._last_exit_reason,
        }

    def load_persistent_state(self, data: dict[str, Any]) -> None:
        smoothed = data.get("smoothed_annual_funding_pct")
        self._smoothed_annual_funding_pct = to_decimal(smoothed) if smoothed is not None else None
        self._low_funding_streak = int(data.get("low_funding_streak", 0))
        self._last_funding_ts_ns = int(data.get("last_funding_ts_ns", 0))
        self._cumulative_funding_usdt = to_decimal(data.get("cumulative_funding_usdt", "0"))
        self._avg_entry_spot_px = to_decimal(data.get("avg_entry_spot_px", "0"))
        self._avg_entry_perp_px = to_decimal(data.get("avg_entry_perp_px", "0"))
        self._tracked_spot_qty = to_decimal(data.get("tracked_spot_qty", "0"))
        self._tracked_perp_qty = to_decimal(data.get("tracked_perp_qty", "0"))
        self._realized_basis_pnl_usdt = to_decimal(data.get("realized_basis_pnl_usdt", "0"))
        self._rebalance_count = int(data.get("rebalance_count", 0))
        reason = data.get("last_exit_reason")
        self._last_exit_reason = str(reason) if reason else None
