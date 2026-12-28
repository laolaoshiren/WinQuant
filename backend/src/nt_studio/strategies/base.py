"""Shared production base class and helpers for Nautilus Quant Studio strategies."""

from __future__ import annotations

import contextlib
import json
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal
from typing import Any

from nt_studio.compat.nautilus import (
    Currency,
    InstrumentId,
    Price,
    Quantity,
    Strategy,
    StrategyConfig,
    StrategyId,
    Venue,
)

TOPIC_RISK_HALT = "studio.risk.halt"
TOPIC_STRATEGY_PAUSE = "studio.strategy.pause"
TOPIC_STRATEGY_PARAMS = "studio.strategy.params"

_BASE_STRATEGY_CONFIG_KEYS: frozenset[str] = frozenset(
    {
        "strategy_id",
        "order_id_tag",
        "oms_type",
        "external_order_instrument_ids",
        "manage_contingent_orders",
        "manage_gtd_expiry",
        "manage_stop",
        "market_exit_interval_ms",
        "market_exit_max_attempts",
        "market_exit_time_in_force",
        "market_exit_reduce_only",
        "cancel_algo_orders_on_start",
        "use_uuid_client_order_ids",
        "use_hyphens_in_client_order_ids",
        "log_events",
        "log_commands",
        "log_rejected_due_post_only_as_warning",
    }
)


def to_decimal(value: Decimal | int | float | str) -> Decimal:
    """Convert numeric input to an exact ``Decimal`` without float binary noise."""
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def money_to_decimal(money: Any) -> Decimal:
    """Extract an exact ``Decimal`` amount from a Nautilus ``Money`` object."""
    if money is None:
        return Decimal("0")
    as_dec = getattr(money, "as_decimal", None)
    if callable(as_dec):
        return Decimal(str(as_dec()))
    text = str(money).strip()
    if not text:
        return Decimal("0")
    return Decimal(text.split()[0])


class StudioStrategyConfig(StrategyConfig):
    """Base v2 ``StrategyConfig`` supporting string coercion and config export."""

    def __new__(cls, *args: Any, **kwargs: Any) -> Any:
        base_kwargs: dict[str, Any] = {}
        for key in _BASE_STRATEGY_CONFIG_KEYS:
            if key in kwargs:
                value = kwargs[key]
                if key == "strategy_id" and isinstance(value, str):
                    value = StrategyId(value)
                base_kwargs[key] = value
        return super().__new__(cls, **base_kwargs)

    def __init__(self, **_kwargs: Any) -> None:
        super().__init__()


class StudioStrategyBase(Strategy):
    """Production base class for all Nautilus Quant Studio strategies.

    Provides:
    - Risk-halt & entry-pause message-bus gates (``studio.risk.halt`` and
      ``studio.strategy.pause``) that halt new entries without stripping
      protective stops on existing open positions.
    - Zero-overhead in-memory ``live_signals`` dictionary for telemetry polling.
    - Exact ``Decimal`` sizing & price snapping helpers honoring exchange filters
      (``min_quantity``, ``max_quantity``, ``size_increment``, ``min_notional``).
    - Graceful JSON-over-bytes ``on_save`` / ``on_load`` state persistence.
    """

    strategy_kind: str = "studio_base"

    def __init__(self, config: StudioStrategyConfig) -> None:
        super().__init__(config)
        self.entries_paused: bool = False
        self.risk_halted: bool = False
        self.halt_reason: str | None = None
        self.live_signals: dict[str, Any] = {
            "strategy_kind": self.strategy_kind,
            "entries_paused": False,
            "risk_halted": False,
            "halt_reason": None,
            "ts_ns": 0,
        }
        self._topics_subscribed: bool = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def on_start(self) -> None:
        """Subscribe to studio risk-halt, entry-pause, and hot-param control topics."""
        if not self._topics_subscribed:
            self.subscribe_topic(TOPIC_RISK_HALT, self._on_risk_halt_message)
            self.subscribe_topic(TOPIC_STRATEGY_PAUSE, self._on_strategy_pause_message)
            self.subscribe_topic(TOPIC_STRATEGY_PARAMS, self._on_strategy_params_message)
            self._topics_subscribed = True
        self._sync_gate_signals()

    def on_stop(self) -> None:
        """Unsubscribe cleanly from control topics."""
        if self._topics_subscribed:
            with contextlib.suppress(Exception):
                self.unsubscribe_topic(TOPIC_RISK_HALT, self._on_risk_halt_message)
                self.unsubscribe_topic(TOPIC_STRATEGY_PAUSE, self._on_strategy_pause_message)
                self.unsubscribe_topic(TOPIC_STRATEGY_PARAMS, self._on_strategy_params_message)
            self._topics_subscribed = False

    # ------------------------------------------------------------------
    # Risk-halt & entry-pause gates
    # ------------------------------------------------------------------
    def can_open_new_entries(self) -> bool:
        """Return True only when neither global risk-halt nor entry-pause is active."""
        return not self.risk_halted and not self.entries_paused

    def _message_targets_self(self, message: dict[str, Any]) -> bool:
        target = message.get("strategy_id")
        if target is None or target == "*":
            return True
        return str(target) == str(self.strategy_id)

    def _on_risk_halt_message(self, message: Any) -> None:
        """Handle ``studio.risk.halt`` broadcasts from ``StudioController``.

        Halting blocks new entries immediately without cancelling protective stops.
        """
        if isinstance(message, bool):
            self.risk_halted = message
            self.halt_reason = "risk_halt" if message else None
        elif isinstance(message, dict):
            if not self._message_targets_self(message):
                return
            if "halted" in message:
                self.risk_halted = bool(message["halted"])
            elif "paused" in message:
                self.risk_halted = bool(message["paused"])
            else:
                self.risk_halted = True
            reason = message.get("reason")
            self.halt_reason = str(reason) if (self.risk_halted and reason) else None
        else:
            return
        self._sync_gate_signals()

    def _on_strategy_pause_message(self, message: Any) -> None:
        """Handle ``studio.strategy.pause`` commands to pause/resume new entries."""
        if isinstance(message, bool):
            self.entries_paused = message
        elif isinstance(message, dict):
            if not self._message_targets_self(message):
                return
            self.entries_paused = bool(message.get("paused", True))
        else:
            return
        self._sync_gate_signals()

    def _on_strategy_params_message(self, message: Any) -> None:
        """Handle ``studio.strategy.params`` hot parameter updates from ``StudioController``."""
        if not isinstance(message, dict) or not self._message_targets_self(message):
            return
        params = message.get("params")
        if isinstance(params, dict):
            self.update_params(params)

    def _sync_gate_signals(self) -> None:
        self.live_signals["entries_paused"] = self.entries_paused
        self.live_signals["risk_halted"] = self.risk_halted
        self.live_signals["halt_reason"] = self.halt_reason

    # ------------------------------------------------------------------
    # Telemetry & hot parameter update helpers
    # ------------------------------------------------------------------
    def update_signal(self, ts_ns: int | None = None, **kwargs: Any) -> None:
        """Mutate ``live_signals`` in place for zero-allocation telemetry reads."""
        if ts_ns is not None:
            self.live_signals["ts_ns"] = ts_ns
        else:
            with contextlib.suppress(Exception):
                self.live_signals["ts_ns"] = self.clock.timestamp_ns()
        for key, value in kwargs.items():
            if isinstance(value, Decimal):
                self.live_signals[key] = float(value)
            else:
                self.live_signals[key] = value

    def get_telemetry_snapshot(self) -> dict[str, Any]:
        """Return a JSON-safe snapshot of current strategy telemetry."""
        self._sync_gate_signals()
        return dict(self.live_signals)

    def update_params(self, params: dict[str, Any]) -> None:
        """Apply validated runtime parameter overrides onto ``self.config``."""
        for key, value in params.items():
            if hasattr(self.config, key):
                current = getattr(self.config, key)
                if isinstance(current, Decimal):
                    setattr(self.config, key, to_decimal(value))
                elif isinstance(current, bool):
                    setattr(self.config, key, bool(value))
                elif isinstance(current, int):
                    setattr(self.config, key, int(value))
                else:
                    setattr(self.config, key, value)

    # ------------------------------------------------------------------
    # Exact Decimal order sizing & price quantization
    # ------------------------------------------------------------------
    def make_safe_qty(
        self,
        instrument: Any,
        raw_qty: Decimal | float | str,
        price: Decimal | float | str | None = None,
        *,
        round_down: bool = True,
        step_override: Decimal | None = None,
    ) -> Quantity | None:
        """Quantize ``raw_qty`` with exact ``Decimal`` arithmetic.

        Respects ``size_increment``, ``min_quantity``, ``max_quantity``,
        ``min_notional``, and ``max_notional``. Returns ``None`` if the
        resulting quantity violates minimum quantity or minimum notional rules.
        """
        qty = to_decimal(raw_qty)
        if qty <= Decimal("0"):
            return None

        inc = to_decimal(str(instrument.size_increment))
        if step_override is not None and step_override > inc:
            inc = step_override
        if inc <= Decimal("0"):
            return None

        rounding = ROUND_DOWN if round_down else ROUND_HALF_UP
        steps = (qty / inc).to_integral_value(rounding=rounding)
        snapped = steps * inc

        max_qty_obj = getattr(instrument, "max_quantity", None)
        if max_qty_obj is not None:
            max_qty = to_decimal(str(max_qty_obj))
            if snapped > max_qty:
                snapped = (max_qty / inc).to_integral_value(rounding=ROUND_DOWN) * inc

        px_dec: Decimal | None = to_decimal(price) if price is not None else None
        if px_dec is not None and px_dec > Decimal("0"):
            max_notional_obj = getattr(instrument, "max_notional", None)
            if max_notional_obj is not None:
                max_notional = money_to_decimal(max_notional_obj)
                if max_notional > Decimal("0") and snapped * px_dec > max_notional:
                    capped = max_notional / px_dec
                    snapped = (capped / inc).to_integral_value(rounding=ROUND_DOWN) * inc

        min_qty_obj = getattr(instrument, "min_quantity", None)
        min_qty = to_decimal(str(min_qty_obj)) if min_qty_obj is not None else inc
        if snapped < min_qty or snapped <= Decimal("0"):
            return None

        if px_dec is not None and px_dec > Decimal("0"):
            min_notional_obj = getattr(instrument, "min_notional", None)
            if min_notional_obj is not None:
                min_notional = money_to_decimal(min_notional_obj)
                if min_notional > Decimal("0") and snapped * px_dec < min_notional:
                    return None

        precision = int(instrument.size_precision)
        quant_exp = Decimal(10) ** (-precision)
        snapped = snapped.quantize(quant_exp, rounding=ROUND_DOWN)
        if snapped < min_qty or snapped <= Decimal("0"):
            return None
        return Quantity.from_str(f"{snapped:.{precision}f}")

    def make_safe_price(
        self,
        instrument: Any,
        raw_price: Decimal | float | str,
        *,
        round_down: bool = False,
        round_up: bool = False,
    ) -> Price:
        """Snap ``raw_price`` to ``price_increment`` and clamp to exchange bounds."""
        px = to_decimal(raw_price)
        inc = to_decimal(str(instrument.price_increment))
        if round_down:
            rounding = ROUND_DOWN
        elif round_up:
            rounding = ROUND_UP
        else:
            rounding = ROUND_HALF_UP

        if inc > Decimal("0"):
            steps = (px / inc).to_integral_value(rounding=rounding)
            snapped = steps * inc
        else:
            snapped = px

        min_px_obj = getattr(instrument, "min_price", None)
        if min_px_obj is not None:
            min_px = to_decimal(str(min_px_obj))
            if snapped < min_px:
                snapped = min_px

        max_px_obj = getattr(instrument, "max_price", None)
        if max_px_obj is not None:
            max_px = to_decimal(str(max_px_obj))
            if snapped > max_px:
                snapped = max_px

        if snapped <= Decimal("0") and inc > Decimal("0"):
            snapped = inc

        precision = int(instrument.price_precision)
        quant_exp = Decimal(10) ** (-precision)
        snapped = snapped.quantize(quant_exp, rounding=rounding)
        return Price.from_str(f"{snapped:.{precision}f}")

    # ------------------------------------------------------------------
    # Account equity & margin helpers
    # ------------------------------------------------------------------
    def get_account_equity_usdt(
        self,
        venue: Venue,
        quote_code: str = "USDT",
        fallback_equity: Decimal = Decimal("10000"),
    ) -> Decimal:
        """Read mark-to-market account equity in ``quote_code`` for ``venue``."""
        try:
            currency = Currency.from_str(quote_code)
            account = self.cache.account_for_venue(venue)
            if account is None:
                account = self.portfolio.account(venue=venue)
            if account is None:
                return fallback_equity
            total_money = account.balance_total(currency)
            total = money_to_decimal(total_money) if total_money is not None else Decimal("0")
            unrealized_map = self.portfolio.unrealized_pnls(venue=venue)
            unrealized = Decimal("0")
            if isinstance(unrealized_map, dict):
                for cur, val in unrealized_map.items():
                    if str(cur) == quote_code:
                        unrealized += money_to_decimal(val)
            equity = total + unrealized
            return equity if equity > Decimal("0") else fallback_equity
        except Exception:
            return fallback_equity

    def get_margin_ratio_pct(
        self,
        venue: Venue,
        quote_code: str = "USDT",
    ) -> Decimal | None:
        """Return free-margin cushion percentage ``(free / equity) * 100`` for margin accounts.

        Returns ``100.0`` when no maintenance margin is locked, and ``None`` for
        cash accounts or if account information is unavailable.
        """
        try:
            currency = Currency.from_str(quote_code)
            account = self.cache.account_for_venue(venue)
            if account is None or not account.is_margin_account():
                return None
            total_money = account.balance_total(currency)
            free_money = account.balance_free(currency)
            if total_money is None or free_money is None:
                return None
            total = money_to_decimal(total_money)
            free = money_to_decimal(free_money)
            if total <= Decimal("0"):
                return Decimal("0")
            unrealized_map = self.portfolio.unrealized_pnls(venue=venue)
            unrealized = Decimal("0")
            if isinstance(unrealized_map, dict):
                for cur, val in unrealized_map.items():
                    if str(cur) == quote_code:
                        unrealized += money_to_decimal(val)
            equity = total + unrealized
            if equity <= Decimal("0"):
                return Decimal("0")
            maint_money = account.total_maintenance_margin(currency)
            maint = money_to_decimal(maint_money) if maint_money is not None else Decimal("0")
            if maint <= Decimal("0"):
                return Decimal("100")
            cushion = max(Decimal("0"), min(free + unrealized, equity - maint))
            return (cushion / equity) * Decimal("100")
        except Exception:
            return None

    def find_registered_exec_algorithm_id(self, name: str) -> Any | None:
        """Return a registered ``ExecAlgorithmId`` matching ``name`` if available in cache."""
        if not name or name.upper() == "NONE":
            return None
        try:
            for algo_id in self.cache.exec_algorithm_ids():
                if str(algo_id).upper() == name.upper():
                    return algo_id
        except Exception:
            return None
        return None

    def get_net_position_decimal(self, instrument_id: InstrumentId) -> Decimal:
        """Return exact ``Decimal`` net position quantity (positive=long, negative=short)."""
        try:
            return to_decimal(self.portfolio.net_position(instrument_id))
        except Exception:
            return Decimal("0")

    # ------------------------------------------------------------------
    # State persistence (PyO3 v2 requires dict[str, bytes])
    # ------------------------------------------------------------------
    def get_persistent_state(self) -> dict[str, Any]:
        """Override in subclasses to persist strategy-specific state as JSON."""
        return {}

    def load_persistent_state(self, data: dict[str, Any]) -> None:
        """Override in subclasses to restore strategy-specific state from JSON."""

    def on_save(self) -> dict[str, bytes]:
        """Serialize base gate state and subclass state to UTF-8 JSON bytes."""
        payload = {
            "strategy_kind": self.strategy_kind,
            "entries_paused": self.entries_paused,
            "risk_halted": self.risk_halted,
            "halt_reason": self.halt_reason,
            "state": self.get_persistent_state(),
        }
        return {"studio_state": json.dumps(payload, sort_keys=True).encode("utf-8")}

    def on_load(self, state: dict[str, bytes]) -> None:
        """Restore base gate state and subclass state from serialized bytes."""
        raw = state.get("studio_state")
        if not raw:
            return
        decoded = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
        try:
            payload = json.loads(decoded)
        except json.JSONDecodeError:
            return
        if not isinstance(payload, dict):
            return
        self.entries_paused = bool(payload.get("entries_paused", False))
        self.risk_halted = bool(payload.get("risk_halted", False))
        reason = payload.get("halt_reason")
        self.halt_reason = str(reason) if reason else None
        sub_state = payload.get("state")
        if isinstance(sub_state, dict):
            self.load_persistent_state(sub_state)
        self._sync_gate_signals()
