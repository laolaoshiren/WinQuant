"""Deterministic portfolio-level Risk Guard state machine.

Evaluates portfolio drawdown, UTC-daily loss limits, notional exposure, effective leverage,
futures margin ratio, stale market quotes, socket disconnects, and runner queue pressure
using exact Decimal arithmetic without requiring a live exchange connection.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from nt_studio.runtime.models import (
    PortfolioRiskInput,
    RiskAction,
    RiskBreach,
    RiskGuardConfig,
    RiskSnapshot,
    ns_to_iso,
    to_decimal,
    utc_day_key,
    utc_now_ns,
)

_ZERO = Decimal("0")
_HUNDRED = Decimal("100")
_WARN_RATIO = Decimal("0.80")
_NS_PER_SEC = 1_000_000_000

_ACTION_RANK: dict[RiskAction, int] = {
    "WARN": 1,
    "PAUSE_ENTRIES": 2,
    "KILL_ALL": 3,
}


def highest_risk_action(breaches: Sequence[RiskBreach]) -> RiskAction | None:
    """Return the most severe RiskAction present in a sequence of breaches."""
    if not breaches:
        return None
    best = max(breaches, key=lambda b: _ACTION_RANK[b.action])
    return best.action


class PortfolioRiskGuard:
    """Pure deterministic state machine enforcing cross-strategy portfolio risk guardrails."""

    def __init__(
        self,
        config: RiskGuardConfig | None = None,
        *,
        initial_equity_usdt: Decimal | None = None,
        initial_ts_ns: int | None = None,
    ) -> None:
        self._config: RiskGuardConfig = config or RiskGuardConfig()

        ts_ns = initial_ts_ns if initial_ts_ns is not None else utc_now_ns()
        init_eq = to_decimal(initial_equity_usdt) if initial_equity_usdt is not None else _ZERO

        self.hwm_equity_usdt: Decimal = init_eq if init_eq > _ZERO else _ZERO
        self.daily_start_equity_usdt: Decimal = init_eq if init_eq > _ZERO else _ZERO
        self.daily_utc_date: str = utc_day_key(ts_ns)
        self.current_equity_usdt: Decimal = init_eq
        self.current_drawdown_pct: Decimal = _ZERO
        self.max_observed_drawdown_pct: Decimal = _ZERO
        self.daily_pnl_usdt: Decimal = _ZERO
        self.daily_pnl_pct: Decimal = _ZERO
        self.total_notional_usdt: Decimal = _ZERO
        self.effective_leverage: Decimal = _ZERO
        self.futures_margin_ratio_pct: Decimal | None = None

        self._last_quote_ts_ns: dict[str, int] = {}
        self._socket_states: dict[str, str] = {}
        self._active_queue_conditions: set[tuple[str, str]] = set()
        self.queue_warning_count: int = 0

        self.entries_paused: bool = False
        self.kill_switch_triggered: bool = False
        self.halt_reason: str | None = None

        self._last_breaches: list[RiskBreach] = []
        self._last_eval_ts_ns: int = ts_ns

    @property
    def config(self) -> RiskGuardConfig:
        """Return the active RiskGuardConfig."""
        return self._config

    def update_config(self, config: RiskGuardConfig) -> None:
        """Hot-update risk thresholds without losing HWM or daily PnL baselines."""
        self._config = config

    def register_instrument(self, instrument_id: str, initial_ts_ns: int | None = None) -> None:
        """Register an instrument for stale-quote tracking."""
        ts = initial_ts_ns if initial_ts_ns is not None else utc_now_ns()
        self._last_quote_ts_ns.setdefault(instrument_id, ts)

    def unregister_instrument(self, instrument_id: str) -> None:
        """Remove an instrument from stale-quote tracking."""
        self._last_quote_ts_ns.pop(instrument_id, None)

    def record_quote(self, instrument_id: str, ts_ns: int) -> None:
        """Record the latest quote/market-data timestamp for an instrument."""
        prev = self._last_quote_ts_ns.get(instrument_id, 0)
        if ts_ns >= prev:
            self._last_quote_ts_ns[instrument_id] = ts_ns

    def last_quote_timestamps(self) -> dict[str, int]:
        """Return a shallow copy of tracked instrument quote timestamps (ns)."""
        return dict(self._last_quote_ts_ns)

    def record_socket_state(
        self,
        client_id: str,
        endpoint: str,
        state: str,
        ts_ns: int | None = None,
    ) -> RiskBreach | None:
        """Record an adapter transport socket transition and evaluate disconnect risk."""
        now_ns = ts_ns if ts_ns is not None else utc_now_ns()
        key = f"{client_id}:{endpoint}"
        normalized = state.upper()
        self._socket_states[key] = normalized

        if not self._config.enabled:
            return None

        if normalized == "DISCONNECTED":
            if self._config.auto_exit_on_disconnect:
                breach = RiskBreach(
                    rule="SOCKET_DISCONNECT",
                    severity="CRITICAL",
                    action="KILL_ALL",
                    message=(
                        f"Transport socket disconnected ({key}) with auto_exit_on_disconnect=True"
                    ),
                    ts_ns=now_ns,
                    details={"client_id": client_id, "endpoint": endpoint, "state": normalized},
                )
                self._apply_breach_state(breach)
                return breach

            breach = RiskBreach(
                rule="SOCKET_DISCONNECT",
                severity="WARNING",
                action="PAUSE_ENTRIES",
                message=f"Transport socket disconnected ({key}); pausing new entries",
                ts_ns=now_ns,
                details={"client_id": client_id, "endpoint": endpoint, "state": normalized},
            )
            self._apply_breach_state(breach)
            return breach

        return None

    def record_queue_state(
        self,
        channel: str,
        condition: str,
        state: str,
        *,
        queue_depth: int = 0,
        mean_dispatch_ns: int = 0,
        ts_ns: int | None = None,
    ) -> RiskBreach | None:
        """Record a Nautilus QueueStateChanged transition and evaluate pressure escalation."""
        now_ns = ts_ns if ts_ns is not None else utc_now_ns()
        key = (channel.upper(), condition.upper())
        normalized = state.upper()

        if normalized == "TRIGGERED":
            self._active_queue_conditions.add(key)
            self.queue_warning_count += 1
        elif normalized == "CLEARED":
            self._active_queue_conditions.discard(key)
            return None
        else:
            return None

        if not self._config.enabled:
            return None

        threshold = self._config.max_queue_warnings_before_halt
        details = {
            "channel": key[0],
            "condition": key[1],
            "state": normalized,
            "queue_depth": queue_depth,
            "mean_dispatch_ns": mean_dispatch_ns,
            "queue_warning_count": self.queue_warning_count,
        }

        if self.queue_warning_count >= threshold:
            breach = RiskBreach(
                rule="QUEUE_PRESSURE",
                severity="CRITICAL",
                action="PAUSE_ENTRIES",
                message=(
                    f"Runner queue pressure warnings ({self.queue_warning_count}) reached limit "
                    f"({threshold}) on {key[0]}/{key[1]} (depth={queue_depth})"
                ),
                metric_value=Decimal(self.queue_warning_count),
                threshold_value=Decimal(threshold),
                ts_ns=now_ns,
                details=details,
            )
            self._apply_breach_state(breach)
            return breach

        return RiskBreach(
            rule="QUEUE_PRESSURE",
            severity="WARNING",
            action="WARN",
            message=(
                f"Runner queue pressure warning {self.queue_warning_count}/{threshold} "
                f"on {key[0]}/{key[1]} (depth={queue_depth})"
            ),
            metric_value=Decimal(self.queue_warning_count),
            threshold_value=Decimal(threshold),
            ts_ns=now_ns,
            details=details,
        )

    def reset_queue_warnings(self) -> None:
        """Reset accumulated queue pressure warnings."""
        self.queue_warning_count = 0
        self._active_queue_conditions.clear()

    def trigger_kill_switch(self, reason: str, ts_ns: int | None = None) -> RiskBreach:
        """Manually engage the global kill switch."""
        now_ns = ts_ns if ts_ns is not None else utc_now_ns()
        breach = RiskBreach(
            rule="MANUAL_KILL_SWITCH",
            severity="CRITICAL",
            action="KILL_ALL",
            message=f"Manual kill switch activated: {reason}",
            ts_ns=now_ns,
            details={"reason": reason},
        )
        self._apply_breach_state(breach)
        self._last_breaches = [breach]
        self._last_eval_ts_ns = now_ns
        return breach

    def resume_trading(self, reason: str = "Manual operator resume") -> None:
        """Clear halt/kill-switch flags after an operator resolves an incident."""
        self.entries_paused = False
        self.kill_switch_triggered = False
        self.halt_reason = None
        self.queue_warning_count = 0
        self._active_queue_conditions.clear()
        self._last_breaches = []
        # Note: HWM and daily starting equity are intentionally preserved to avoid hiding losses,
        # unless the operator explicitly resets baselines via reset_baselines().
        _ = reason

    def reset_baselines(
        self,
        equity_usdt: Decimal | None = None,
        ts_ns: int | None = None,
    ) -> None:
        """Explicitly reset HWM and daily starting equity baselines (e.g. after capital deposit)."""
        now_ns = ts_ns if ts_ns is not None else utc_now_ns()
        base = to_decimal(equity_usdt) if equity_usdt is not None else self.current_equity_usdt
        self.hwm_equity_usdt = base if base > _ZERO else _ZERO
        self.daily_start_equity_usdt = base if base > _ZERO else _ZERO
        self.daily_utc_date = utc_day_key(now_ns)
        self.current_drawdown_pct = _ZERO
        self.daily_pnl_usdt = _ZERO
        self.daily_pnl_pct = _ZERO

    def evaluate(self, sample: PortfolioRiskInput) -> list[RiskBreach]:
        """Update portfolio state from sample and evaluate all enabled risk guardrails."""
        ts_ns = sample.ts_ns
        self._last_eval_ts_ns = ts_ns

        if sample.quote_timestamps_ns:
            for inst_id, q_ts in sample.quote_timestamps_ns.items():
                self.record_quote(inst_id, q_ts)

        equity = sample.total_equity_usdt
        self.current_equity_usdt = equity
        self.total_notional_usdt = max(_ZERO, sample.total_notional_usdt)

        # Roll over UTC day baseline cleanly on midnight UTC boundary
        day_key = utc_day_key(ts_ns)
        if day_key != self.daily_utc_date:
            self.daily_utc_date = day_key
            self.daily_start_equity_usdt = equity if equity > _ZERO else _ZERO
        elif self.daily_start_equity_usdt <= _ZERO and equity > _ZERO:
            self.daily_start_equity_usdt = equity

        # Update High-Water Mark
        if equity > self.hwm_equity_usdt:
            self.hwm_equity_usdt = equity

        # Exact drawdown calculation
        if self.hwm_equity_usdt > _ZERO and equity < self.hwm_equity_usdt:
            self.current_drawdown_pct = (
                (self.hwm_equity_usdt - equity) / self.hwm_equity_usdt
            ) * _HUNDRED
        else:
            self.current_drawdown_pct = _ZERO

        if self.current_drawdown_pct > self.max_observed_drawdown_pct:
            self.max_observed_drawdown_pct = self.current_drawdown_pct

        # Exact daily PnL calculation
        if self.daily_start_equity_usdt > _ZERO:
            self.daily_pnl_usdt = equity - self.daily_start_equity_usdt
            self.daily_pnl_pct = (self.daily_pnl_usdt / self.daily_start_equity_usdt) * _HUNDRED
        else:
            self.daily_pnl_usdt = _ZERO
            self.daily_pnl_pct = _ZERO

        # Exact effective leverage calculation
        if equity > _ZERO:
            self.effective_leverage = self.total_notional_usdt / equity
        elif self.total_notional_usdt > _ZERO:
            self.effective_leverage = Decimal("999")
        else:
            self.effective_leverage = _ZERO

        # Futures margin ratio (direct input preferred; fallback if used_margin > 0)
        if sample.futures_margin_ratio_pct is not None:
            self.futures_margin_ratio_pct = sample.futures_margin_ratio_pct
        elif sample.used_margin_usdt > _ZERO and equity >= _ZERO:
            self.futures_margin_ratio_pct = (equity / sample.used_margin_usdt) * _HUNDRED
        else:
            self.futures_margin_ratio_pct = None

        if not self._config.enabled:
            self._last_breaches = []
            return []

        breaches: list[RiskBreach] = []

        # 1. Max Drawdown (HWM -> Equity)
        if self.hwm_equity_usdt > _ZERO:
            dd = self.current_drawdown_pct
            dd_limit = self._config.max_drawdown_pct
            if dd >= dd_limit:
                breaches.append(
                    RiskBreach(
                        rule="MAX_DRAWDOWN",
                        severity="CRITICAL",
                        action="KILL_ALL",
                        message=(
                            f"Portfolio drawdown {dd:.2f}% breached limit {dd_limit:.2f}% "
                            f"(HWM={self.hwm_equity_usdt:.2f}, equity={equity:.2f})"
                        ),
                        metric_value=dd,
                        threshold_value=dd_limit,
                        ts_ns=ts_ns,
                        details={
                            "hwm_equity_usdt": str(self.hwm_equity_usdt),
                            "current_equity_usdt": str(equity),
                        },
                    )
                )
            elif dd >= dd_limit * _WARN_RATIO:
                breaches.append(
                    RiskBreach(
                        rule="MAX_DRAWDOWN",
                        severity="WARNING",
                        action="WARN",
                        message=(
                            f"Portfolio drawdown {dd:.2f}% approaching limit {dd_limit:.2f}%"
                        ),
                        metric_value=dd,
                        threshold_value=dd_limit,
                        ts_ns=ts_ns,
                    )
                )

        # 2. UTC Daily Loss Limits (absolute USDT & relative %)
        daily_loss_usdt = max(_ZERO, -self.daily_pnl_usdt)
        daily_loss_pct = max(_ZERO, -self.daily_pnl_pct)

        if daily_loss_usdt >= self._config.daily_loss_limit_usdt:
            breaches.append(
                RiskBreach(
                    rule="DAILY_LOSS_USDT",
                    severity="CRITICAL",
                    action="PAUSE_ENTRIES",
                    message=(
                        f"Daily loss {daily_loss_usdt:.2f} USDT breached limit "
                        f"{self._config.daily_loss_limit_usdt:.2f} USDT"
                    ),
                    metric_value=daily_loss_usdt,
                    threshold_value=self._config.daily_loss_limit_usdt,
                    ts_ns=ts_ns,
                    details={"daily_utc_date": self.daily_utc_date},
                )
            )
        elif daily_loss_usdt >= self._config.daily_loss_limit_usdt * _WARN_RATIO:
            breaches.append(
                RiskBreach(
                    rule="DAILY_LOSS_USDT",
                    severity="WARNING",
                    action="WARN",
                    message=(
                        f"Daily loss {daily_loss_usdt:.2f} USDT approaching limit "
                        f"{self._config.daily_loss_limit_usdt:.2f} USDT"
                    ),
                    metric_value=daily_loss_usdt,
                    threshold_value=self._config.daily_loss_limit_usdt,
                    ts_ns=ts_ns,
                )
            )

        if self.daily_start_equity_usdt > _ZERO:
            if daily_loss_pct >= self._config.daily_loss_limit_pct:
                breaches.append(
                    RiskBreach(
                        rule="DAILY_LOSS_PCT",
                        severity="CRITICAL",
                        action="PAUSE_ENTRIES",
                        message=(
                            f"Daily loss {daily_loss_pct:.2f}% breached limit "
                            f"{self._config.daily_loss_limit_pct:.2f}%"
                        ),
                        metric_value=daily_loss_pct,
                        threshold_value=self._config.daily_loss_limit_pct,
                        ts_ns=ts_ns,
                        details={"daily_utc_date": self.daily_utc_date},
                    )
                )
            elif daily_loss_pct >= self._config.daily_loss_limit_pct * _WARN_RATIO:
                breaches.append(
                    RiskBreach(
                        rule="DAILY_LOSS_PCT",
                        severity="WARNING",
                        action="WARN",
                        message=(
                            f"Daily loss {daily_loss_pct:.2f}% approaching limit "
                            f"{self._config.daily_loss_limit_pct:.2f}%"
                        ),
                        metric_value=daily_loss_pct,
                        threshold_value=self._config.daily_loss_limit_pct,
                        ts_ns=ts_ns,
                    )
                )

        # 3. Max Total Notional Exposure
        if self.total_notional_usdt > self._config.max_total_notional_usdt:
            breaches.append(
                RiskBreach(
                    rule="MAX_TOTAL_NOTIONAL",
                    severity="WARNING",
                    action="PAUSE_ENTRIES",
                    message=(
                        f"Total notional exposure {self.total_notional_usdt:.2f} USDT exceeds "
                        f"limit {self._config.max_total_notional_usdt:.2f} USDT"
                    ),
                    metric_value=self.total_notional_usdt,
                    threshold_value=self._config.max_total_notional_usdt,
                    ts_ns=ts_ns,
                )
            )

        # 4. Max Effective Leverage
        if self.effective_leverage > self._config.max_leverage:
            breaches.append(
                RiskBreach(
                    rule="MAX_LEVERAGE",
                    severity="WARNING",
                    action="PAUSE_ENTRIES",
                    message=(
                        f"Effective leverage {self.effective_leverage:.2f}x exceeds "
                        f"limit {self._config.max_leverage:.2f}x"
                    ),
                    metric_value=self.effective_leverage,
                    threshold_value=self._config.max_leverage,
                    ts_ns=ts_ns,
                )
            )

        # 5. Futures Minimum Margin Ratio (liquidation protection)
        if (
            self.futures_margin_ratio_pct is not None
            and self.futures_margin_ratio_pct <= self._config.min_margin_ratio_pct
        ):
            breaches.append(
                RiskBreach(
                    rule="MIN_MARGIN_RATIO",
                    severity="CRITICAL",
                    action="KILL_ALL",
                    message=(
                        f"Futures margin ratio {self.futures_margin_ratio_pct:.2f}% fell to/below "
                        f"minimum {self._config.min_margin_ratio_pct:.2f}%"
                    ),
                    metric_value=self.futures_margin_ratio_pct,
                    threshold_value=self._config.min_margin_ratio_pct,
                    ts_ns=ts_ns,
                )
            )

        # 6. Stale Quote Detection per tracked instrument
        stale_limit_ns = self._config.stale_quote_secs * _NS_PER_SEC
        stale_items: list[tuple[str, Decimal]] = []
        for inst_id, last_q_ns in sorted(self._last_quote_ts_ns.items()):
            age_ns = max(0, ts_ns - last_q_ns)
            if age_ns >= stale_limit_ns:
                age_secs = Decimal(age_ns) / Decimal(_NS_PER_SEC)
                stale_items.append((inst_id, age_secs))

        if stale_items:
            worst_inst, worst_age = max(stale_items, key=lambda x: x[1])
            breaches.append(
                RiskBreach(
                    rule="STALE_QUOTE",
                    severity="WARNING",
                    action="PAUSE_ENTRIES",
                    message=(
                        f"Stale market quotes detected for "
                        f"{', '.join(i for i, _ in stale_items)} "
                        f"(max age {worst_age:.1f}s >= {self._config.stale_quote_secs}s)"
                    ),
                    metric_value=worst_age,
                    threshold_value=Decimal(self._config.stale_quote_secs),
                    ts_ns=ts_ns,
                    details={
                        "stale_instruments": {
                            inst: f"{age:.2f}" for inst, age in stale_items
                        },
                        "worst_instrument": worst_inst,
                    },
                )
            )

        # 7. Persistent Socket Disconnections
        disconnected = self.disconnected_endpoints()
        if disconnected:
            action: RiskAction = (
                "KILL_ALL" if self._config.auto_exit_on_disconnect else "PAUSE_ENTRIES"
            )
            severity = "CRITICAL" if action == "KILL_ALL" else "WARNING"
            breaches.append(
                RiskBreach(
                    rule="SOCKET_DISCONNECT",
                    severity=severity,
                    action=action,
                    message=f"Disconnected transport endpoints: {', '.join(disconnected)}",
                    metric_value=Decimal(len(disconnected)),
                    threshold_value=Decimal("0"),
                    ts_ns=ts_ns,
                    details={"disconnected_endpoints": disconnected},
                )
            )

        # 8. Runner Queue Pressure Warnings
        if self.queue_warning_count >= self._config.max_queue_warnings_before_halt:
            breaches.append(
                RiskBreach(
                    rule="QUEUE_PRESSURE",
                    severity="CRITICAL",
                    action="PAUSE_ENTRIES",
                    message=(
                        f"Queue warning count {self.queue_warning_count} reached halt threshold "
                        f"{self._config.max_queue_warnings_before_halt}"
                    ),
                    metric_value=Decimal(self.queue_warning_count),
                    threshold_value=Decimal(self._config.max_queue_warnings_before_halt),
                    ts_ns=ts_ns,
                )
            )

        for breach in breaches:
            self._apply_breach_state(breach)

        self._last_breaches = breaches
        return breaches

    def disconnected_endpoints(self) -> list[str]:
        """Return sorted list of currently disconnected transport endpoints."""
        return sorted(k for k, v in self._socket_states.items() if v == "DISCONNECTED")

    def stale_instruments(self, ts_ns: int | None = None) -> list[str]:
        """Return sorted list of instruments whose last quote exceeds stale_quote_secs."""
        now_ns = ts_ns if ts_ns is not None else self._last_eval_ts_ns
        limit_ns = self._config.stale_quote_secs * _NS_PER_SEC
        return sorted(
            inst_id
            for inst_id, last_q_ns in self._last_quote_ts_ns.items()
            if max(0, now_ns - last_q_ns) >= limit_ns
        )

    def utilization_ratios(self) -> dict[str, float]:
        """Return 0-100+ utilization percentages for each guardrail gauge bar."""

        def _pct(val: Decimal, limit: Decimal) -> float:
            if limit <= _ZERO:
                return 0.0
            ratio = (max(_ZERO, val) / limit) * _HUNDRED
            return round(float(ratio), 2)

        daily_loss_usdt = max(_ZERO, -self.daily_pnl_usdt)
        daily_loss_pct = max(_ZERO, -self.daily_pnl_pct)

        margin_util = 0.0
        if self.futures_margin_ratio_pct is not None and self.futures_margin_ratio_pct > _ZERO:
            if self._config.min_margin_ratio_pct > _ZERO:
                ratio = (
                    self._config.min_margin_ratio_pct / self.futures_margin_ratio_pct
                ) * _HUNDRED
                margin_util = round(float(ratio), 2)
        elif self.futures_margin_ratio_pct is not None:
            margin_util = 100.0

        return {
            "drawdown_pct": _pct(self.current_drawdown_pct, self._config.max_drawdown_pct),
            "daily_loss_usdt_pct": _pct(daily_loss_usdt, self._config.daily_loss_limit_usdt),
            "daily_loss_pct": _pct(daily_loss_pct, self._config.daily_loss_limit_pct),
            "notional_pct": _pct(self.total_notional_usdt, self._config.max_total_notional_usdt),
            "leverage_pct": _pct(self.effective_leverage, self._config.max_leverage),
            "margin_risk_pct": margin_util,
            "queue_pressure_pct": _pct(
                Decimal(self.queue_warning_count),
                Decimal(self._config.max_queue_warnings_before_halt),
            ),
        }

    def snapshot(self, ts_ns: int | None = None) -> RiskSnapshot:
        """Build an immutable RiskSnapshot for telemetry and REST APIs."""
        now_ns = ts_ns if ts_ns is not None else self._last_eval_ts_ns
        return RiskSnapshot(
            enabled=self._config.enabled,
            entries_paused=self.entries_paused,
            kill_switch_triggered=self.kill_switch_triggered,
            halt_reason=self.halt_reason,
            hwm_equity_usdt=self.hwm_equity_usdt,
            daily_start_equity_usdt=self.daily_start_equity_usdt,
            daily_utc_date=self.daily_utc_date,
            current_equity_usdt=self.current_equity_usdt,
            current_drawdown_pct=self.current_drawdown_pct,
            max_observed_drawdown_pct=self.max_observed_drawdown_pct,
            daily_pnl_usdt=self.daily_pnl_usdt,
            daily_pnl_pct=self.daily_pnl_pct,
            total_notional_usdt=self.total_notional_usdt,
            effective_leverage=self.effective_leverage,
            futures_margin_ratio_pct=self.futures_margin_ratio_pct,
            queue_warning_count=self.queue_warning_count,
            disconnected_endpoints=self.disconnected_endpoints(),
            stale_instruments=self.stale_instruments(now_ns),
            active_breaches=list(self._last_breaches),
            utilization=self.utilization_ratios(),
            ts_ns=now_ns,
            ts_iso=ns_to_iso(now_ns),
        )

    def serialize_state(self) -> dict[str, Any]:
        """Serialize persistent guard baselines for crash/restart recovery."""
        return {
            "hwm_equity_usdt": str(self.hwm_equity_usdt),
            "daily_start_equity_usdt": str(self.daily_start_equity_usdt),
            "daily_utc_date": self.daily_utc_date,
            "max_observed_drawdown_pct": str(self.max_observed_drawdown_pct),
            "entries_paused": self.entries_paused,
            "kill_switch_triggered": self.kill_switch_triggered,
            "halt_reason": self.halt_reason,
        }

    def restore_state(self, state: dict[str, Any]) -> None:
        """Restore persisted guard baselines safely."""
        if "hwm_equity_usdt" in state:
            self.hwm_equity_usdt = to_decimal(state["hwm_equity_usdt"])
        if "daily_start_equity_usdt" in state:
            self.daily_start_equity_usdt = to_decimal(state["daily_start_equity_usdt"])
        if "daily_utc_date" in state and isinstance(state["daily_utc_date"], str):
            self.daily_utc_date = state["daily_utc_date"]
        if "max_observed_drawdown_pct" in state:
            self.max_observed_drawdown_pct = to_decimal(state["max_observed_drawdown_pct"])
        if "entries_paused" in state:
            self.entries_paused = bool(state["entries_paused"])
        if "kill_switch_triggered" in state:
            self.kill_switch_triggered = bool(state["kill_switch_triggered"])
        if "halt_reason" in state:
            self.halt_reason = state["halt_reason"]

    def _apply_breach_state(self, breach: RiskBreach) -> None:
        if breach.action == "KILL_ALL":
            self.kill_switch_triggered = True
            self.entries_paused = True
            self.halt_reason = breach.message
        elif breach.action == "PAUSE_ENTRIES":
            self.entries_paused = True
            if not self.kill_switch_triggered:
                self.halt_reason = breach.message
