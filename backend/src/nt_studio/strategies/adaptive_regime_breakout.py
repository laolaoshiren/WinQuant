"""Strategy 2: Multi-Regime Volatility-Targeted Breakout + ATR Trailing Stop."""

from __future__ import annotations

from collections import deque
from decimal import Decimal
from typing import Any

from nt_studio.compat.nautilus import (
    AverageTrueRange,
    Bar,
    BarType,
    ClientOrderId,
    EfficiencyRatio,
    ExponentialMovingAverage,
    FundingRateUpdate,
    InstrumentId,
    OrderCanceled,
    OrderFilled,
    OrderRejected,
    OrderSide,
    PositionClosed,
    PositionOpened,
    TimeInForce,
)
from nt_studio.strategies.base import StudioStrategyBase, StudioStrategyConfig, to_decimal

TAG_ENTRY_LONG = "ARB_ENTRY_LONG"
TAG_ENTRY_SHORT = "ARB_ENTRY_SHORT"
TAG_STOP_LOSS = "ARB_STOP_LOSS"
TAG_PARTIAL_TP = "ARB_PARTIAL_TP"
TAG_TRAILING_EXIT = "ARB_TRAILING_EXIT"


class AdaptiveRegimeBreakoutConfig(StudioStrategyConfig):
    """Configuration for ``AdaptiveRegimeBreakoutStrategy``."""

    def __init__(
        self,
        *,
        instrument_id: InstrumentId | str,
        bar_type: BarType | str,
        efficiency_period: int = 14,
        min_efficiency_ratio: Decimal | float | str = Decimal("0.28"),
        fast_ema_period: int = 20,
        slow_ema_period: int = 60,
        atr_period: int = 14,
        entry_lookback: int = 20,
        volume_lookback: int = 20,
        min_volume_mult: Decimal | float | str = Decimal("1.10"),
        max_long_funding_annual_pct: Decimal | float | str = Decimal("60.0"),
        min_short_funding_annual_pct: Decimal | float | str = Decimal("-40.0"),
        funding_intervals_per_year: int = 1095,
        risk_per_trade_pct: Decimal | float | str = Decimal("1.0"),
        stop_atr_mult: Decimal | float | str = Decimal("2.2"),
        breakeven_r_mult: Decimal | float | str = Decimal("1.5"),
        partial_tp_ratio: Decimal | float | str = Decimal("0.40"),
        trail_atr_mult: Decimal | float | str = Decimal("2.8"),
        max_leverage: Decimal | float | str = Decimal("3.0"),
        max_notional_usdt: Decimal | float | str = Decimal("25000"),
        fallback_equity_usdt: Decimal | float | str = Decimal("10000"),
        algo_threshold_usdt: Decimal | float | str = Decimal("15000"),
        exec_algorithm_type: str = "SPLIT",
        exec_algo_slice_count: int = 4,
        twap_horizon_secs: int = 60,
        twap_interval_secs: int = 15,
        allow_short: bool = True,
        use_native_stop_orders: bool = True,
        **_kwargs: Any,
    ) -> None:
        super().__init__(**_kwargs)
        self.instrument_id = (
            InstrumentId.from_str(instrument_id)
            if isinstance(instrument_id, str)
            else instrument_id
        )
        self.bar_type = (
            BarType.from_str(bar_type) if isinstance(bar_type, str) else bar_type
        )
        self.efficiency_period = max(2, int(efficiency_period))
        self.min_efficiency_ratio = to_decimal(min_efficiency_ratio)
        self.fast_ema_period = max(2, int(fast_ema_period))
        self.slow_ema_period = max(self.fast_ema_period + 1, int(slow_ema_period))
        self.atr_period = max(2, int(atr_period))
        self.entry_lookback = max(3, int(entry_lookback))
        self.volume_lookback = max(3, int(volume_lookback))
        self.min_volume_mult = to_decimal(min_volume_mult)
        self.max_long_funding_annual_pct = to_decimal(max_long_funding_annual_pct)
        self.min_short_funding_annual_pct = to_decimal(min_short_funding_annual_pct)
        self.funding_intervals_per_year = max(1, int(funding_intervals_per_year))
        self.risk_per_trade_pct = to_decimal(risk_per_trade_pct)
        self.stop_atr_mult = to_decimal(stop_atr_mult)
        self.breakeven_r_mult = to_decimal(breakeven_r_mult)
        self.partial_tp_ratio = to_decimal(partial_tp_ratio)
        self.trail_atr_mult = to_decimal(trail_atr_mult)
        self.max_leverage = to_decimal(max_leverage)
        self.max_notional_usdt = to_decimal(max_notional_usdt)
        self.fallback_equity_usdt = to_decimal(fallback_equity_usdt)
        self.algo_threshold_usdt = to_decimal(algo_threshold_usdt)
        self.exec_algorithm_type = str(exec_algorithm_type).upper()
        self.exec_algo_slice_count = max(2, int(exec_algo_slice_count))
        self.twap_horizon_secs = max(10, int(twap_horizon_secs))
        self.twap_interval_secs = max(5, int(twap_interval_secs))
        self.allow_short = bool(allow_short)
        self.use_native_stop_orders = bool(use_native_stop_orders)


class AdaptiveRegimeBreakoutStrategy(StudioStrategyBase):
    """Bidirectional multi-regime volatility-targeted breakout strategy for USD-M Perpetuals.

    Features:
    - 100% Rust-native indicators (``EfficiencyRatio``, ``AverageTrueRange``, fast/slow
      ``ExponentialMovingAverage``) with zero pandas or blocking I/O in ``on_bar``.
    - Triple regime filter: directional efficiency (flat in chop), EMA trend & slope
      alignment, plus volume expansion & funding-rate crowding filter.
    - Donchian channel breakout with exact ``Decimal`` volatility-targeted sizing
      (``risk_amount / (atr * stop_atr_mult)``) capped by leverage & max notional.
    - Hard protective ``STOP_MARKET`` (``reduce_only=True``), 1.5R breakeven ratchet +
      optional partial take-profit, and Chandelier ATR trailing stop.
    - Optional ``SplitAlgorithm`` / ``TwapAlgorithm`` delegation above ``algo_threshold_usdt``.
    """

    strategy_kind: str = "adaptive_regime_breakout"

    def __init__(self, config: AdaptiveRegimeBreakoutConfig) -> None:
        super().__init__(config)
        # Rust-native indicators
        self.efficiency_ratio = EfficiencyRatio(config.efficiency_period)
        self.atr = AverageTrueRange(config.atr_period)
        self.fast_ema = ExponentialMovingAverage(config.fast_ema_period)
        self.slow_ema = ExponentialMovingAverage(config.slow_ema_period)

        # O(1) rolling windows (no pandas)
        self._high_window: deque[Decimal] = deque(maxlen=config.entry_lookback)
        self._low_window: deque[Decimal] = deque(maxlen=config.entry_lookback)
        self._vol_window: deque[Decimal] = deque(maxlen=config.volume_lookback)
        self._vol_sum: Decimal = Decimal("0")
        self._prev_fast_ema: Decimal | None = None

        # Funding crowding state
        self._latest_annual_funding_pct: Decimal | None = None

        # Active position risk & trailing state
        self._entry_price: Decimal | None = None
        self._entry_side: str | None = None  # "LONG" or "SHORT"
        self._initial_risk_r: Decimal | None = None
        self._stop_price: Decimal | None = None
        self._highest_since_entry: Decimal | None = None
        self._lowest_since_entry: Decimal | None = None
        self._breakeven_active: bool = False
        self._partial_tp_taken: bool = False
        self._active_stop_order_id: ClientOrderId | None = None
        self._active_stop_qty: Decimal | None = None
        self._pending_entry_order_id: str | None = None
        self._pending_atr_at_signal: Decimal | None = None
        self._last_algo_used: str = "DIRECT"

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def on_start(self) -> None:
        super().on_start()
        cfg = self.config
        self.register_indicator_for_bars(cfg.bar_type, self.efficiency_ratio)
        self.register_indicator_for_bars(cfg.bar_type, self.atr)
        self.register_indicator_for_bars(cfg.bar_type, self.fast_ema)
        self.register_indicator_for_bars(cfg.bar_type, self.slow_ema)
        self.subscribe_bars(cfg.bar_type)
        self.subscribe_funding_rates(cfg.instrument_id)
        self._publish_telemetry()

    def on_stop(self) -> None:
        # Cancel only non-protective pending entries on stop; caller handles market_exit if needed
        super().on_stop()

    # ------------------------------------------------------------------
    # Market data handlers
    # ------------------------------------------------------------------
    def on_funding_rate(self, funding_rate: FundingRateUpdate) -> None:
        if funding_rate.instrument_id != self.config.instrument_id:
            return
        rate = to_decimal(funding_rate.rate)
        self._latest_annual_funding_pct = (
            rate * Decimal(self.config.funding_intervals_per_year) * Decimal("100")
        )
        self.update_signal(
            ts_ns=funding_rate.ts_event,
            annual_funding_pct=self._latest_annual_funding_pct,
        )

    def on_bar(self, bar: Bar) -> None:
        if bar.bar_type != self.config.bar_type:
            return

        close_dec = to_decimal(str(bar.close))
        high_dec = to_decimal(str(bar.high))
        low_dec = to_decimal(str(bar.low))
        vol_dec = to_decimal(str(bar.volume))

        # Capture prior Donchian & volume baselines BEFORE appending the current bar
        prior_donchian_high = (
            max(self._high_window)
            if len(self._high_window) >= self.config.entry_lookback
            else None
        )
        prior_donchian_low = (
            min(self._low_window)
            if len(self._low_window) >= self.config.entry_lookback
            else None
        )
        avg_volume = (
            self._vol_sum / Decimal(len(self._vol_window))
            if len(self._vol_window) >= self.config.volume_lookback
            else None
        )

        # Update O(1) rolling buffers
        self._high_window.append(high_dec)
        self._low_window.append(low_dec)
        if len(self._vol_window) == self._vol_window.maxlen:
            self._vol_sum -= self._vol_window[0]
        self._vol_window.append(vol_dec)
        self._vol_sum += vol_dec

        if not self.indicators_initialized():
            self._publish_telemetry(
                ts_ns=bar.ts_event,
                close=close_dec,
                regime="WARMUP",
            )
            return

        er_dec = to_decimal(f"{self.efficiency_ratio.value:.6f}")
        atr_dec = to_decimal(f"{self.atr.value:.8f}")
        fast_ema_dec = to_decimal(f"{self.fast_ema.value:.8f}")
        slow_ema_dec = to_decimal(f"{self.slow_ema.value:.8f}")
        fast_slope = (
            fast_ema_dec - self._prev_fast_ema
            if self._prev_fast_ema is not None
            else Decimal("0")
        )
        self._prev_fast_ema = fast_ema_dec

        vol_ratio = (
            vol_dec / avg_volume
            if (avg_volume is not None and avg_volume > Decimal("0"))
            else Decimal("1")
        )

        # Determine regime classification
        if er_dec < self.config.min_efficiency_ratio:
            regime = "CHOPPY"
        elif close_dec > slow_ema_dec and fast_ema_dec > slow_ema_dec and fast_slope > Decimal("0"):
            regime = "TRENDING_UP"
        elif close_dec < slow_ema_dec and fast_ema_dec < slow_ema_dec and fast_slope < Decimal("0"):
            regime = "TRENDING_DOWN"
        else:
            regime = "TRANSITION"

        net_pos = self.get_net_position_decimal(self.config.instrument_id)

        # 1. Manage existing open position (ALWAYS runs even when risk_halted / entries_paused!)
        if net_pos != Decimal("0"):
            self._manage_open_position(
                net_pos=net_pos,
                close_dec=close_dec,
                high_dec=high_dec,
                low_dec=low_dec,
                atr_dec=atr_dec,
            )
        # 2. Evaluate new breakout entry if flat and entries are allowed
        elif (
            self.can_open_new_entries()
            and self._pending_entry_order_id is None
            and prior_donchian_high is not None
            and prior_donchian_low is not None
            and atr_dec > Decimal("0")
        ):
            self._evaluate_entry(
                regime=regime,
                close_dec=close_dec,
                atr_dec=atr_dec,
                donchian_high=prior_donchian_high,
                donchian_low=prior_donchian_low,
                vol_ratio=vol_ratio,
            )

        self._publish_telemetry(
            ts_ns=bar.ts_event,
            close=close_dec,
            efficiency_ratio=er_dec,
            atr=atr_dec,
            fast_ema=fast_ema_dec,
            slow_ema=slow_ema_dec,
            fast_ema_slope=fast_slope,
            donchian_high=prior_donchian_high,
            donchian_low=prior_donchian_low,
            volume_ratio=vol_ratio,
            regime=regime,
        )

    # ------------------------------------------------------------------
    # Entry logic & volatility-targeted sizing
    # ------------------------------------------------------------------
    def _evaluate_entry(
        self,
        *,
        regime: str,
        close_dec: Decimal,
        atr_dec: Decimal,
        donchian_high: Decimal,
        donchian_low: Decimal,
        vol_ratio: Decimal,
    ) -> None:
        if vol_ratio < self.config.min_volume_mult:
            return

        funding = self._latest_annual_funding_pct
        side: OrderSide | None = None
        tag: str = ""

        if (
            regime == "TRENDING_UP"
            and close_dec > donchian_high
            and (funding is None or funding <= self.config.max_long_funding_annual_pct)
        ):
            side = OrderSide.BUY
            tag = TAG_ENTRY_LONG
        elif (
            self.config.allow_short
            and regime == "TRENDING_DOWN"
            and close_dec < donchian_low
            and (funding is None or funding >= self.config.min_short_funding_annual_pct)
        ):
            side = OrderSide.SELL
            tag = TAG_ENTRY_SHORT

        if side is None:
            return

        instrument = self.cache.instrument(self.config.instrument_id)
        if instrument is None:
            return

        qty = self._compute_vol_target_qty(instrument, close_dec, atr_dec)
        if qty is None:
            return

        qty_dec = to_decimal(str(qty))
        notional = qty_dec * close_dec

        exec_algorithm_id = None
        exec_algorithm_params: dict[str, str] | None = None
        algo_used = "DIRECT"

        if (
            notional > self.config.algo_threshold_usdt
            and self.config.exec_algorithm_type in ("SPLIT", "TWAP")
        ):
            found_algo_id = self.find_registered_exec_algorithm_id(
                self.config.exec_algorithm_type
            )
            if found_algo_id is not None:
                exec_algorithm_id = found_algo_id
                if self.config.exec_algorithm_type == "SPLIT":
                    child_raw = qty_dec / Decimal(self.config.exec_algo_slice_count)
                    child_qty = self.make_safe_qty(instrument, child_raw, price=close_dec)
                    if child_qty is not None:
                        exec_algorithm_params = {"max_child_qty": str(child_qty)}
                    algo_used = "SPLIT"
                else:
                    exec_algorithm_params = {
                        "horizon_secs": str(self.config.twap_horizon_secs),
                        "interval_secs": str(self.config.twap_interval_secs),
                    }
                    algo_used = "TWAP"

        self._last_algo_used = algo_used
        self._pending_atr_at_signal = atr_dec

        order = self.order_factory.market(
            instrument_id=self.config.instrument_id,
            order_side=side,
            quantity=qty,
            time_in_force=TimeInForce.IOC if exec_algorithm_id is None else TimeInForce.GTC,
            exec_algorithm_id=exec_algorithm_id,
            exec_algorithm_params=exec_algorithm_params,
            tags=[tag],
        )
        self._pending_entry_order_id = str(order.client_order_id)
        self.submit_order(order)
        self.update_signal(target_qty=qty_dec, algo_used=algo_used)

    def _compute_vol_target_qty(
        self,
        instrument: Any,
        price_dec: Decimal,
        atr_dec: Decimal,
    ) -> Any | None:
        stop_dist = atr_dec * self.config.stop_atr_mult
        if stop_dist <= Decimal("0") or price_dec <= Decimal("0"):
            return None

        equity = self.get_account_equity_usdt(
            instrument.venue,
            fallback_equity=self.config.fallback_equity_usdt,
        )
        risk_amount = equity * (self.config.risk_per_trade_pct / Decimal("100"))
        raw_qty = risk_amount / stop_dist

        max_notional = min(
            equity * self.config.max_leverage,
            self.config.max_notional_usdt,
        )
        max_qty_by_notional = max_notional / price_dec
        capped_qty = min(raw_qty, max_qty_by_notional)
        return self.make_safe_qty(instrument, capped_qty, price=price_dec)

    # ------------------------------------------------------------------
    # Position risk, 1.5R breakeven + partial TP, Chandelier ATR trail
    # ------------------------------------------------------------------
    def _manage_open_position(
        self,
        *,
        net_pos: Decimal,
        close_dec: Decimal,
        high_dec: Decimal,
        low_dec: Decimal,
        atr_dec: Decimal,
    ) -> None:
        instrument = self.cache.instrument(self.config.instrument_id)
        if instrument is None:
            return

        is_long = net_pos > Decimal("0")
        abs_qty = abs(net_pos)

        # Initialize tracking if restored without fill hook
        if self._entry_price is None:
            self._entry_price = close_dec
            self._entry_side = "LONG" if is_long else "SHORT"
            self._initial_risk_r = max(
                atr_dec * self.config.stop_atr_mult,
                to_decimal(str(instrument.price_increment)),
            )
            self._highest_since_entry = high_dec
            self._lowest_since_entry = low_dec
            self._stop_price = (
                self._entry_price - self._initial_risk_r
                if is_long
                else self._entry_price + self._initial_risk_r
            )

        self._highest_since_entry = (
            max(self._highest_since_entry, high_dec)
            if self._highest_since_entry is not None
            else high_dec
        )
        self._lowest_since_entry = (
            min(self._lowest_since_entry, low_dec)
            if self._lowest_since_entry is not None
            else low_dec
        )

        initial_r = self._initial_risk_r or (atr_dec * self.config.stop_atr_mult)
        if initial_r <= Decimal("0"):
            return

        # Compute favorable R-multiple
        if is_long:
            favorable_r = (self._highest_since_entry - self._entry_price) / initial_r
        else:
            favorable_r = (self._entry_price - self._lowest_since_entry) / initial_r

        # Check 1.5R breakeven ratchet + optional partial take-profit
        if not self._breakeven_active and favorable_r >= self.config.breakeven_r_mult:
            self._breakeven_active = True
            if is_long:
                self._stop_price = max(self._stop_price or self._entry_price, self._entry_price)
            else:
                self._stop_price = min(self._stop_price or self._entry_price, self._entry_price)

            if self.config.partial_tp_ratio > Decimal("0") and not self._partial_tp_taken:
                self._try_partial_take_profit(instrument, is_long, abs_qty, close_dec)

        # Chandelier ATR trailing stop (monotonic tightening only)
        if atr_dec > Decimal("0"):
            if is_long:
                chandelier = self._highest_since_entry - (self.config.trail_atr_mult * atr_dec)
                if self._stop_price is None or chandelier > self._stop_price:
                    self._stop_price = chandelier
            else:
                chandelier = self._lowest_since_entry + (self.config.trail_atr_mult * atr_dec)
                if self._stop_price is None or chandelier < self._stop_price:
                    self._stop_price = chandelier

        # Re-read remaining qty after potential partial TP
        rem_pos = self.get_net_position_decimal(self.config.instrument_id)
        if rem_pos == Decimal("0"):
            return
        rem_qty = abs(rem_pos)

        # If current bar close already breached tightened stop, exit immediately at market
        if self._stop_price is not None:
            breached = (is_long and close_dec <= self._stop_price) or (
                not is_long and close_dec >= self._stop_price
            )
            if breached:
                self._cancel_active_stop()
                exit_side = OrderSide.SELL if is_long else OrderSide.BUY
                exit_qty = self.make_safe_qty(instrument, rem_qty, price=close_dec)
                if exit_qty is not None:
                    order = self.order_factory.market(
                        instrument_id=self.config.instrument_id,
                        order_side=exit_side,
                        quantity=exit_qty,
                        time_in_force=TimeInForce.IOC,
                        reduce_only=True,
                        tags=[TAG_TRAILING_EXIT],
                    )
                    self.submit_order(order)
                return

            # Synchronize native protective STOP_MARKET order
            if self.config.use_native_stop_orders:
                self._sync_protective_stop(
                    instrument, is_long, rem_qty, self._stop_price, close_dec
                )

    def _try_partial_take_profit(
        self,
        instrument: Any,
        is_long: bool,
        abs_qty: Decimal,
        close_dec: Decimal,
    ) -> None:
        tp_raw = abs_qty * self.config.partial_tp_ratio
        tp_qty = self.make_safe_qty(instrument, tp_raw, price=close_dec)
        if tp_qty is None:
            return
        tp_dec = to_decimal(str(tp_qty))
        remaining = abs_qty - tp_dec
        min_qty = to_decimal(str(instrument.min_quantity or instrument.size_increment))
        if remaining < min_qty:
            return

        self._partial_tp_taken = True
        tp_side = OrderSide.SELL if is_long else OrderSide.BUY
        order = self.order_factory.market(
            instrument_id=self.config.instrument_id,
            order_side=tp_side,
            quantity=tp_qty,
            time_in_force=TimeInForce.IOC,
            reduce_only=True,
            tags=[TAG_PARTIAL_TP],
        )
        self.submit_order(order)

    def _sync_protective_stop(
        self,
        instrument: Any,
        is_long: bool,
        qty_dec: Decimal,
        stop_px_dec: Decimal,
        market_px_dec: Decimal,
    ) -> None:
        inc = to_decimal(str(instrument.price_increment))
        # Ensure stop trigger is strictly on the valid side of current market price
        if is_long and stop_px_dec >= market_px_dec:
            stop_px_dec = market_px_dec - inc
        elif not is_long and stop_px_dec <= market_px_dec:
            stop_px_dec = market_px_dec + inc
        if stop_px_dec <= Decimal("0"):
            return

        target_trigger = self.make_safe_price(
            instrument,
            stop_px_dec,
            round_down=is_long,
            round_up=not is_long,
        )
        target_qty = self.make_safe_qty(instrument, qty_dec, price=market_px_dec)
        if target_qty is None:
            return

        # Check whether existing open stop order already matches price & quantity
        if self._active_stop_order_id is not None:
            existing = self.cache.order(self._active_stop_order_id)
            if existing is not None and not getattr(existing, "is_closed", True):
                existing_trigger = getattr(existing, "trigger_price", None)
                existing_qty = getattr(existing, "quantity", None)
                if existing_trigger == target_trigger and existing_qty == target_qty:
                    return
                self._cancel_active_stop()
            else:
                self._active_stop_order_id = None

        stop_side = OrderSide.SELL if is_long else OrderSide.BUY
        stop_order = self.order_factory.stop_market(
            instrument_id=self.config.instrument_id,
            order_side=stop_side,
            quantity=target_qty,
            trigger_price=target_trigger,
            time_in_force=TimeInForce.GTC,
            reduce_only=True,
            tags=[TAG_STOP_LOSS],
        )
        self._active_stop_order_id = stop_order.client_order_id
        self._active_stop_qty = to_decimal(str(target_qty))
        self.submit_order(stop_order)

    def _cancel_active_stop(self) -> None:
        if self._active_stop_order_id is None:
            return
        try:
            order = self.cache.order(self._active_stop_order_id)
            if order is not None and not getattr(order, "is_closed", True):
                self.cancel_order(self._active_stop_order_id)
        except Exception:
            pass
        self._active_stop_order_id = None
        self._active_stop_qty = None

    # ------------------------------------------------------------------
    # Order & position event hooks
    # ------------------------------------------------------------------
    def on_order_filled(self, event: OrderFilled) -> None:
        cid = str(event.client_order_id)
        if cid == self._pending_entry_order_id:
            self._pending_entry_order_id = None
        if (
            self._active_stop_order_id is not None
            and event.client_order_id == self._active_stop_order_id
        ):
            self._active_stop_order_id = None
            self._active_stop_qty = None

    def on_order_canceled(self, event: OrderCanceled) -> None:
        cid = str(event.client_order_id)
        if cid == self._pending_entry_order_id:
            self._pending_entry_order_id = None
        if (
            self._active_stop_order_id is not None
            and event.client_order_id == self._active_stop_order_id
        ):
            self._active_stop_order_id = None
            self._active_stop_qty = None

    def on_order_rejected(self, event: OrderRejected) -> None:
        cid = str(event.client_order_id)
        if cid == self._pending_entry_order_id:
            self._pending_entry_order_id = None
        if (
            self._active_stop_order_id is not None
            and event.client_order_id == self._active_stop_order_id
        ):
            self._active_stop_order_id = None
            self._active_stop_qty = None

    def on_position_opened(self, event: PositionOpened) -> None:
        if event.instrument_id != self.config.instrument_id:
            return
        entry_px = to_decimal(event.avg_px_open)
        is_long = event.entry == OrderSide.BUY
        atr_val = self._pending_atr_at_signal
        if atr_val is None or atr_val <= Decimal("0"):
            atr_val = (
                to_decimal(f"{self.atr.value:.8f}")
                if self.atr.initialized
                else entry_px * Decimal("0.01")
            )

        initial_r = max(atr_val * self.config.stop_atr_mult, entry_px * Decimal("0.002"))
        stop_px = entry_px - initial_r if is_long else entry_px + initial_r

        self._entry_price = entry_px
        self._entry_side = "LONG" if is_long else "SHORT"
        self._initial_risk_r = initial_r
        self._stop_price = stop_px
        self._highest_since_entry = entry_px
        self._lowest_since_entry = entry_px
        self._breakeven_active = False
        self._partial_tp_taken = False

        instrument = self.cache.instrument(self.config.instrument_id)
        if instrument is not None and self.config.use_native_stop_orders:
            pos_qty = to_decimal(str(event.quantity))
            self._sync_protective_stop(instrument, is_long, pos_qty, stop_px, entry_px)

        self._publish_telemetry(ts_ns=event.ts_event)

    def on_position_closed(self, event: PositionClosed) -> None:
        if event.instrument_id != self.config.instrument_id:
            return
        self._cancel_active_stop()
        self._entry_price = None
        self._entry_side = None
        self._initial_risk_r = None
        self._stop_price = None
        self._highest_since_entry = None
        self._lowest_since_entry = None
        self._breakeven_active = False
        self._partial_tp_taken = False
        self._pending_atr_at_signal = None
        self._publish_telemetry(ts_ns=event.ts_event)

    # ------------------------------------------------------------------
    # Telemetry & persistence
    # ------------------------------------------------------------------
    def _publish_telemetry(
        self,
        ts_ns: int | None = None,
        close: Decimal | None = None,
        efficiency_ratio: Decimal | None = None,
        atr: Decimal | None = None,
        fast_ema: Decimal | None = None,
        slow_ema: Decimal | None = None,
        fast_ema_slope: Decimal | None = None,
        donchian_high: Decimal | None = None,
        donchian_low: Decimal | None = None,
        volume_ratio: Decimal | None = None,
        regime: str | None = None,
    ) -> None:
        net_pos = self.get_net_position_decimal(self.config.instrument_id)
        if net_pos > Decimal("0"):
            pos_side = "LONG"
        elif net_pos < Decimal("0"):
            pos_side = "SHORT"
        else:
            pos_side = "FLAT"

        r_mult: Decimal | None = None
        if (
            close is not None
            and self._entry_price is not None
            and self._initial_risk_r is not None
            and self._initial_risk_r > Decimal("0")
        ):
            if pos_side == "LONG":
                r_mult = (close - self._entry_price) / self._initial_risk_r
            elif pos_side == "SHORT":
                r_mult = (self._entry_price - close) / self._initial_risk_r

        payload: dict[str, Any] = {
            "position_side": pos_side,
            "position_qty": net_pos,
            "entry_price": self._entry_price,
            "stop_price": self._stop_price,
            "r_multiple": r_mult,
            "breakeven_active": self._breakeven_active,
            "partial_tp_taken": self._partial_tp_taken,
            "annual_funding_pct": self._latest_annual_funding_pct,
            "algo_used": self._last_algo_used,
        }
        if close is not None:
            payload["close"] = close
        if efficiency_ratio is not None:
            payload["efficiency_ratio"] = efficiency_ratio
        if atr is not None:
            payload["atr"] = atr
        if fast_ema is not None:
            payload["fast_ema"] = fast_ema
        if slow_ema is not None:
            payload["slow_ema"] = slow_ema
        if fast_ema_slope is not None:
            payload["fast_ema_slope"] = fast_ema_slope
        if donchian_high is not None:
            payload["donchian_high"] = donchian_high
        if donchian_low is not None:
            payload["donchian_low"] = donchian_low
        if volume_ratio is not None:
            payload["volume_ratio"] = volume_ratio
        if regime is not None:
            payload["regime"] = regime

        self.update_signal(ts_ns=ts_ns, **payload)

    def get_persistent_state(self) -> dict[str, Any]:
        return {
            "entry_price": str(self._entry_price) if self._entry_price is not None else None,
            "entry_side": self._entry_side,
            "initial_risk_r": (
                str(self._initial_risk_r) if self._initial_risk_r is not None else None
            ),
            "stop_price": str(self._stop_price) if self._stop_price is not None else None,
            "highest_since_entry": (
                str(self._highest_since_entry) if self._highest_since_entry is not None else None
            ),
            "lowest_since_entry": (
                str(self._lowest_since_entry) if self._lowest_since_entry is not None else None
            ),
            "breakeven_active": self._breakeven_active,
            "partial_tp_taken": self._partial_tp_taken,
            "latest_annual_funding_pct": (
                str(self._latest_annual_funding_pct)
                if self._latest_annual_funding_pct is not None
                else None
            ),
        }

    def load_persistent_state(self, data: dict[str, Any]) -> None:
        self._entry_price = (
            to_decimal(data["entry_price"]) if data.get("entry_price") is not None else None
        )
        side = data.get("entry_side")
        self._entry_side = str(side) if side else None
        self._initial_risk_r = (
            to_decimal(data["initial_risk_r"]) if data.get("initial_risk_r") is not None else None
        )
        self._stop_price = (
            to_decimal(data["stop_price"]) if data.get("stop_price") is not None else None
        )
        self._highest_since_entry = (
            to_decimal(data["highest_since_entry"])
            if data.get("highest_since_entry") is not None
            else None
        )
        self._lowest_since_entry = (
            to_decimal(data["lowest_since_entry"])
            if data.get("lowest_since_entry") is not None
            else None
        )
        self._breakeven_active = bool(data.get("breakeven_active", False))
        self._partial_tp_taken = bool(data.get("partial_tp_taken", False))
        funding = data.get("latest_annual_funding_pct")
        self._latest_annual_funding_pct = to_decimal(funding) if funding is not None else None
