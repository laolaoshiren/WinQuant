"""Thread-safe, non-blocking TelemetryBridge with bounded ring buffers and asyncio fan-out.

Designed so NautilusTrader's single-threaded core loop pushes snapshots without ever blocking,
while FastAPI REST endpoints and the 100ms coalesced WebSocket hub consume state safely from
the asyncio event loop or other threads.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import threading
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any

from nt_studio.runtime.models import (
    AlertMessage,
    CommandResult,
    ControlCommand,
    RiskEventRecord,
    ns_to_iso,
    utc_now_ns,
)

_LOG_LEVEL_ORDER: dict[str, int] = {
    "TRACE": 5,
    "DEBUG": 10,
    "INFO": 20,
    "WARNING": 30,
    "WARN": 30,
    "ERROR": 40,
    "CRITICAL": 50,
}


@dataclass(slots=True)
class _Subscriber:
    subscriber_id: str
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[dict[str, Any]]


def _enqueue_drop_oldest(queue: asyncio.Queue[dict[str, Any]], item: dict[str, Any]) -> None:
    """Insert an item into a bounded asyncio.Queue, dropping oldest on overflow."""
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    with contextlib.suppress(asyncio.QueueFull):
        queue.put_nowait(item)


class TelemetryBridge:
    """In-process telemetry store, ring buffer, command channel, and WS fan-out hub."""

    def __init__(
        self,
        *,
        max_fills: int = 2_000,
        max_funding: int = 1_000,
        max_risk_events: int = 1_000,
        max_logs: int = 2_000,
        max_equity_points: int = 5_000,
        max_command_results: int = 500,
        max_pending_commands: int = 256,
        max_pending_alerts: int = 256,
    ) -> None:
        self._lock = threading.RLock()
        self._seq: int = 0
        self._revisions: dict[str, int] = {}

        # Snapshot slices
        self._system: dict[str, Any] = {
            "mode": "local",
            "environment": "SANDBOX",
            "engine_state": "STOPPED",
            "uptime_secs": 0.0,
            "binance_spot_connected": False,
            "binance_futures_connected": False,
            "binance_rtt_ms": None,
            "active_strategies": 0,
            "risk_halted": False,
            "kill_switch_reason": None,
            "queue_warnings": 0,
        }
        self._summary: dict[str, Any] = {
            "total_equity_usdt": 0.0,
            "available_balance_usdt": 0.0,
            "used_margin_usdt": 0.0,
            "margin_ratio_pct": None,
            "daily_pnl_usdt": 0.0,
            "daily_pnl_pct": 0.0,
            "total_pnl_usdt": 0.0,
            "max_drawdown_pct": 0.0,
            "current_drawdown_pct": 0.0,
            "sharpe_ratio": 0.0,
            "win_rate_pct": 0.0,
            "active_positions_count": 0,
            "open_orders_count": 0,
        }
        self._positions: list[dict[str, Any]] = []
        self._orders: list[dict[str, Any]] = []
        self._strategies: dict[str, dict[str, Any]] = {}
        self._risk: dict[str, Any] = {}

        # Bounded ring buffers (zero memory leak over 24/7 operation)
        self._fills: deque[dict[str, Any]] = deque(maxlen=max_fills)
        self._funding: deque[dict[str, Any]] = deque(maxlen=max_funding)
        self._risk_events: deque[dict[str, Any]] = deque(maxlen=max_risk_events)
        self._logs: deque[dict[str, Any]] = deque(maxlen=max_logs)
        self._equity_curve: deque[dict[str, Any]] = deque(maxlen=max_equity_points)

        # Control-plane thread-safe command deque + results map
        self._commands: deque[ControlCommand] = deque(maxlen=max_pending_commands)
        self._command_results: dict[str, CommandResult] = {}
        self._command_result_order: deque[str] = deque(maxlen=max_command_results)
        self._command_waiters: dict[
            str,
            tuple[asyncio.AbstractEventLoop, asyncio.Future[CommandResult]],
        ] = {}

        # Non-blocking alert outbox
        self._alerts: deque[AlertMessage] = deque(maxlen=max_pending_alerts)
        self._alert_subscribers: dict[
            str,
            tuple[asyncio.AbstractEventLoop, asyncio.Queue[AlertMessage]],
        ] = {}

        # Asyncio WS subscribers
        self._subscribers: dict[str, _Subscriber] = {}

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq

    # ------------------------------------------------------------------
    # Snapshot updates (called from StudioController / EngineRunner / API)
    # ------------------------------------------------------------------

    def update_system(self, payload: dict[str, Any], *, merge: bool = True) -> None:
        with self._lock:
            if merge:
                self._system.update(payload)
            else:
                self._system = dict(payload)
            data = copy.deepcopy(self._system)
            event = self._make_delta_locked("system", data)
        self._fanout(event)

    def update_summary(self, payload: dict[str, Any], *, merge: bool = True) -> None:
        with self._lock:
            if merge:
                self._summary.update(payload)
            else:
                self._summary = dict(payload)
            data = copy.deepcopy(self._summary)
            event = self._make_delta_locked("summary", data)
        self._fanout(event)

    def update_positions(self, positions: list[dict[str, Any]]) -> None:
        with self._lock:
            self._positions = copy.deepcopy(positions)
            event = self._make_delta_locked("positions", copy.deepcopy(self._positions))
        self._fanout(event)

    def update_orders(self, orders: list[dict[str, Any]]) -> None:
        with self._lock:
            self._orders = copy.deepcopy(orders)
            event = self._make_delta_locked("orders", copy.deepcopy(self._orders))
        self._fanout(event)

    def update_strategies(self, strategies: dict[str, dict[str, Any]]) -> None:
        with self._lock:
            self._strategies = copy.deepcopy(strategies)
            event = self._make_delta_locked("strategies", copy.deepcopy(self._strategies))
        self._fanout(event)

    def upsert_strategy(self, strategy_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            existing = self._strategies.get(strategy_id, {})
            merged = {**existing, **payload}
            self._strategies[strategy_id] = merged
            event = self._make_delta_locked("strategies", copy.deepcopy(self._strategies))
        self._fanout(event)

    def update_risk(self, risk_snapshot: dict[str, Any]) -> None:
        with self._lock:
            self._risk = copy.deepcopy(risk_snapshot)
            event = self._make_delta_locked("risk", copy.deepcopy(self._risk))
        self._fanout(event)

    def append_fill(self, fill: dict[str, Any]) -> None:
        record = dict(fill)
        ts_ns = int(record.get("ts_ns") or utc_now_ns())
        record["ts_ns"] = ts_ns
        record.setdefault("ts_iso", ns_to_iso(ts_ns))
        with self._lock:
            self._fills.append(record)
            event = self._make_delta_locked("fill", copy.deepcopy(record))
        self._fanout(event)

    def append_funding(self, entry: dict[str, Any]) -> None:
        record = dict(entry)
        ts_ns = int(record.get("ts_ns") or utc_now_ns())
        record["ts_ns"] = ts_ns
        record.setdefault("ts_iso", ns_to_iso(ts_ns))
        with self._lock:
            self._funding.append(record)
            event = self._make_delta_locked("funding", copy.deepcopy(record))
        self._fanout(event)

    def append_risk_event(self, event_record: RiskEventRecord | dict[str, Any]) -> None:
        record = (
            event_record.model_dump(mode="json")
            if isinstance(event_record, RiskEventRecord)
            else dict(event_record)
        )
        ts_ns = int(record.get("ts_ns") or utc_now_ns())
        record["ts_ns"] = ts_ns
        record.setdefault("ts_iso", ns_to_iso(ts_ns))
        with self._lock:
            self._risk_events.append(record)
            event = self._make_delta_locked("risk_event", copy.deepcopy(record))
        self._fanout(event)

    def append_log(
        self,
        level: str,
        source: str,
        message: str,
        *,
        ts_ns: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        now_ns = ts_ns if ts_ns is not None else utc_now_ns()
        record: dict[str, Any] = {
            "id": uuid.uuid4().hex,
            "level": level.upper(),
            "source": source,
            "message": message,
            "ts_ns": now_ns,
            "ts_iso": ns_to_iso(now_ns),
        }
        if extra:
            record["extra"] = dict(extra)
        with self._lock:
            self._logs.append(record)
            event = self._make_delta_locked("log", copy.deepcopy(record))
        self._fanout(event)

    def append_equity_point(
        self,
        *,
        equity_usdt: float,
        drawdown_pct: float = 0.0,
        daily_pnl_usdt: float = 0.0,
        ts_ns: int | None = None,
    ) -> None:
        now_ns = ts_ns if ts_ns is not None else utc_now_ns()
        point = {
            "ts_ns": now_ns,
            "ts_iso": ns_to_iso(now_ns),
            "time": now_ns // 1_000_000_000,
            "equity": equity_usdt,
            "equity_usdt": equity_usdt,
            "drawdown_pct": drawdown_pct,
            "daily_pnl_usdt": daily_pnl_usdt,
        }
        with self._lock:
            self._equity_curve.append(point)
            event = self._make_delta_locked("equity_point", dict(point))
        self._fanout(event)

    # ------------------------------------------------------------------
    # Snapshot Readers (safe from any thread / FastAPI route)
    # ------------------------------------------------------------------

    def get_full_snapshot(self) -> dict[str, Any]:
        """Return a consistent deep copy of all telemetry slices."""
        now_ns = utc_now_ns()
        with self._lock:
            summary = copy.deepcopy(self._summary)
            summary["equity_curve"] = list(self._equity_curve)
            return {
                "type": "snapshot",
                "seq": self._seq,
                "ts_ns": now_ns,
                "ts_iso": ns_to_iso(now_ns),
                "system": copy.deepcopy(self._system),
                "summary": summary,
                "positions": copy.deepcopy(self._positions),
                "orders": copy.deepcopy(self._orders),
                "fills": list(self._fills)[-200:],
                "funding": list(self._funding)[-200:],
                "strategies": copy.deepcopy(self._strategies),
                "risk": copy.deepcopy(self._risk),
                "risk_events": list(self._risk_events)[-100:],
                "logs": list(self._logs)[-200:],
            }

    def get_snapshot(self) -> dict[str, Any]:
        """Alias returning the full telemetry snapshot dict (compatible with WS hub)."""
        return self.get_full_snapshot()

    def snapshot(self) -> dict[str, Any]:
        """Alias returning the full telemetry snapshot dict."""
        return self.get_full_snapshot()

    def get_system(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._system)

    def get_summary(self) -> dict[str, Any]:
        with self._lock:
            summary = copy.deepcopy(self._summary)
            summary["equity_curve"] = list(self._equity_curve)
            return summary

    def get_positions(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._positions)

    def get_orders(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._orders)

    def get_strategies(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._strategies)

    def get_risk(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._risk)

    def get_fills(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._fills)
        if limit > 0:
            items = items[-limit:]
        return list(reversed(items))

    def get_funding(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._funding)
        if limit > 0:
            items = items[-limit:]
        return list(reversed(items))

    def get_risk_events(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._risk_events)
        if limit > 0:
            items = items[-limit:]
        return list(reversed(items))

    def get_logs(self, level: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._logs)
        if level:
            min_rank = _LOG_LEVEL_ORDER.get(level.upper(), 0)
            items = [
                row
                for row in items
                if _LOG_LEVEL_ORDER.get(str(row.get("level", "INFO")).upper(), 20) >= min_rank
            ]
        if limit > 0:
            items = items[-limit:]
        return items

    def get_equity_curve(self, limit: int = 1_000) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._equity_curve)
        return items[-limit:] if limit > 0 else items

    # ------------------------------------------------------------------
    # Asyncio Subscriber Fan-out (for FastAPI WebSocket Hub)
    # ------------------------------------------------------------------

    def subscribe(
        self,
        *,
        maxsize: int = 256,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> asyncio.Queue[dict[str, Any]]:
        """Register an asyncio subscriber queue receiving non-blocking delta dicts."""
        resolved_loop = loop or asyncio.get_running_loop()
        sub_id = uuid.uuid4().hex
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=maxsize)
        with self._lock:
            self._subscribers[sub_id] = _Subscriber(
                subscriber_id=sub_id,
                loop=resolved_loop,
                queue=queue,
            )
        return queue

    def unsubscribe(
        self,
        subscriber: asyncio.Queue[dict[str, Any]] | str,
    ) -> None:
        """Unregister a subscriber by its asyncio.Queue handle or string ID."""
        with self._lock:
            if isinstance(subscriber, str):
                self._subscribers.pop(subscriber, None)
                return
            to_remove = [
                sub_id
                for sub_id, sub in self._subscribers.items()
                if sub.queue is subscriber
            ]
            for sub_id in to_remove:
                self._subscribers.pop(sub_id, None)

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    # ------------------------------------------------------------------
    # Control Command Queue (API -> StudioController core event loop)
    # ------------------------------------------------------------------

    def enqueue_command(
        self,
        command: ControlCommand | str | dict[str, Any],
        payload: dict[str, Any] | None = None,
    ) -> str:
        """Thread-safely queue a ControlCommand (accepts object, (type, payload), or dict)."""
        if isinstance(command, ControlCommand):
            resolved = command
        elif isinstance(command, str):
            resolved = ControlCommand(
                command_type=command,  # type: ignore[arg-type]
                payload=dict(payload or {}),
            )
        elif isinstance(command, dict):
            ctype = command.get("command_type") or command.get("command")
            cbody = command.get("payload") if isinstance(command.get("payload"), dict) else {}
            resolved = ControlCommand(
                command_type=str(ctype),  # type: ignore[arg-type]
                payload=dict(cbody),
            )
        else:
            raise TypeError(f"Unsupported command argument: {type(command)!r}")

        with self._lock:
            self._commands.append(resolved)
            return resolved.command_id

    def drain_commands(self, max_items: int = 64) -> list[ControlCommand]:
        """Drain queued commands inside StudioController's 50ms timer callback."""
        drained: list[ControlCommand] = []
        with self._lock:
            while self._commands and len(drained) < max_items:
                drained.append(self._commands.popleft())
        return drained

    def record_command_result(self, result: CommandResult) -> None:
        """Record a command execution result and resolve any waiting async caller."""
        waiter: tuple[asyncio.AbstractEventLoop, asyncio.Future[CommandResult]] | None = None
        with self._lock:
            if result.command_id not in self._command_results:
                if (
                    self._command_result_order.maxlen is not None
                    and len(self._command_result_order) >= self._command_result_order.maxlen
                ):
                    evicted = self._command_result_order.popleft()
                    self._command_results.pop(evicted, None)
                self._command_result_order.append(result.command_id)
            self._command_results[result.command_id] = result
            waiter = self._command_waiters.pop(result.command_id, None)

        if waiter is not None:
            loop, future = waiter
            if not loop.is_closed():
                loop.call_soon_threadsafe(self._resolve_future, future, result)

    def get_command_result(self, command_id: str) -> CommandResult | None:
        with self._lock:
            return self._command_results.get(command_id)

    async def send_command(
        self,
        command: ControlCommand,
        *,
        timeout_secs: float = 5.0,
    ) -> CommandResult | None:
        """Enqueue a command and await its execution result up to timeout_secs."""
        loop = asyncio.get_running_loop()
        future: asyncio.Future[CommandResult] = loop.create_future()
        with self._lock:
            self._command_waiters[command.command_id] = (loop, future)
            self._commands.append(command)

        try:
            return await asyncio.wait_for(future, timeout=timeout_secs)
        except TimeoutError:
            with self._lock:
                self._command_waiters.pop(command.command_id, None)
            return self.get_command_result(command.command_id)

    # ------------------------------------------------------------------
    # Non-blocking Alert Outbox (StudioController -> AlertManager async task)
    # ------------------------------------------------------------------

    def enqueue_alert(self, alert: AlertMessage) -> None:
        """Non-blockingly queue an alert for asynchronous multi-channel delivery."""
        with self._lock:
            self._alerts.append(alert)
            alert_subs = list(self._alert_subscribers.values())

        for loop, queue in alert_subs:
            if not loop.is_closed():
                loop.call_soon_threadsafe(_enqueue_drop_oldest, queue, alert)

    def drain_alerts(self, max_items: int = 32) -> list[AlertMessage]:
        """Drain queued alerts (useful for polling workers or tests)."""
        drained: list[AlertMessage] = []
        with self._lock:
            while self._alerts and len(drained) < max_items:
                drained.append(self._alerts.popleft())
        return drained

    def subscribe_alerts(
        self,
        *,
        maxsize: int = 128,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> tuple[str, asyncio.Queue[AlertMessage]]:
        """Subscribe to real-time AlertMessage pushes on an asyncio event loop."""
        resolved_loop = loop or asyncio.get_running_loop()
        sub_id = uuid.uuid4().hex
        queue: asyncio.Queue[AlertMessage] = asyncio.Queue(maxsize=maxsize)
        with self._lock:
            self._alert_subscribers[sub_id] = (resolved_loop, queue)
        return sub_id, queue

    def unsubscribe_alerts(self, subscriber_id: str) -> None:
        with self._lock:
            self._alert_subscribers.pop(subscriber_id, None)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _make_delta_locked(self, slice_name: str, data: Any) -> dict[str, Any]:
        self._seq += 1
        self._revisions[slice_name] = self._seq
        now_ns = utc_now_ns()
        return {
            "type": "delta",
            "seq": self._seq,
            "slice": slice_name,
            "data": data,
            "ts_ns": now_ns,
            "ts_iso": ns_to_iso(now_ns),
        }

    def _fanout(self, event: dict[str, Any]) -> None:
        with self._lock:
            subscribers = list(self._subscribers.values())

        dead: list[str] = []
        for sub in subscribers:
            if sub.loop.is_closed():
                dead.append(sub.subscriber_id)
                continue
            try:
                sub.loop.call_soon_threadsafe(_enqueue_drop_oldest, sub.queue, event)
            except RuntimeError:
                dead.append(sub.subscriber_id)

        if dead:
            with self._lock:
                for sub_id in dead:
                    self._subscribers.pop(sub_id, None)

    @staticmethod
    def _resolve_future(future: asyncio.Future[CommandResult], result: CommandResult) -> None:
        if not future.done():
            future.set_result(result)
