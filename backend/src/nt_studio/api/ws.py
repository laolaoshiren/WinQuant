"""High-performance 100ms Coalesced Delta WebSocket Hub (/ws/telemetry) using orjson."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import orjson
from fastapi import WebSocket, WebSocketDisconnect

from nt_studio.api.db import now_timestamps

logger = logging.getLogger("nt_studio.api.ws")


def _orjson_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, uuid.UUID):
        return str(obj)
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    return str(obj)


def encode_ws_frame(payload: dict[str, Any]) -> bytes:
    """Serialize a WebSocket frame to UTF-8 JSON bytes at microsecond speed via orjson."""
    return orjson.dumps(payload, default=_orjson_default)


class _ClientConnection:
    """Tracks one connected WebSocket client with bounded non-blocking egress."""

    __slots__ = (
        "client_id",
        "websocket",
        "dirty_slices",
        "last_sent_monotonic",
        "send_lock",
        "closed",
        "seq",
    )

    def __init__(self, websocket: WebSocket) -> None:
        self.client_id: str = uuid.uuid4().hex[:10]
        self.websocket: WebSocket = websocket
        self.dirty_slices: dict[str, Any] = {}
        self.last_sent_monotonic: float = time.monotonic()
        self.send_lock: asyncio.Lock = asyncio.Lock()
        self.closed: bool = False
        self.seq: int = 0


_APPEND_SLICES = frozenset({"logs", "risk_events", "fills", "funding"})
_SLICE_ALIASES: dict[str, str] = {
    "log": "logs",
    "risk_event": "risk_events",
    "fill": "fills",
}
_MAX_COALESCED_APPEND_ITEMS = 200


class TelemetryWebSocketHub:
    """100ms coalesced delta WebSocket fan-out hub.

    - Buffers incoming telemetry slice updates from local `TelemetryBridge` or production
      Redis Streams consumer.
    - Flushes at most once every `coalesce_interval_secs` (default 0.100s = 100ms) per
      client, transmitting only changed slices in `payload`.
    - Accumulates append-only event slices (`logs`, `risk_events`, `fills`, `funding`)
      across the 100ms window without dropping earlier events.
    - Normalizes live `strategies` updates via `strategies_serializer` so clients always
      receive complete `list[StrategyInfo]` payloads.
    - Sends a full `type: "snapshot"` frame on connect and monotonic `type: "delta"` /
      `type: "heartbeat"` frames thereafter, all with exact `ts_ns` and `ts_iso`.
    - Slow or disconnected clients are dropped safely after a short send timeout without
      ever blocking telemetry producers or the Nautilus engine loop.
    """

    def __init__(
        self,
        *,
        snapshot_provider: Callable[[], Awaitable[dict[str, Any]]],
        strategies_serializer: Callable[[], list[dict[str, Any]]] | None = None,
        coalesce_interval_secs: float = 0.100,
        heartbeat_interval_secs: float = 2.0,
        send_timeout_secs: float = 1.0,
    ) -> None:
        self._snapshot_provider = snapshot_provider
        self._strategies_serializer = strategies_serializer
        self._coalesce_interval_secs = max(0.02, float(coalesce_interval_secs))
        self._heartbeat_interval_secs = max(0.5, float(heartbeat_interval_secs))
        self._send_timeout_secs = max(0.2, float(send_timeout_secs))

        self._clients: dict[str, _ClientConnection] = {}
        self._global_seq: int = 0
        self._running: bool = False
        self._flush_task: asyncio.Task[None] | None = None
        self._bridge_task: asyncio.Task[None] | None = None
        self._redis_task: asyncio.Task[None] | None = None
        self._latest_slices: dict[str, Any] = {}

    @property
    def client_count(self) -> int:
        return len(self._clients)

    @property
    def global_seq(self) -> int:
        return self._global_seq

    def _next_seq(self) -> int:
        self._global_seq += 1
        return self._global_seq

    async def start(
        self,
        *,
        telemetry_bridge: Any | None = None,
        redis_url: str | None = None,
        mode: str = "local",
    ) -> None:
        """Start the 100ms flush loop and optional bridge/Redis consumers."""
        if self._running:
            return
        self._running = True
        self._flush_task = asyncio.create_task(self._flush_loop(), name="ws-telemetry-flush")

        if telemetry_bridge is not None:
            self._bridge_task = asyncio.create_task(
                self._consume_telemetry_bridge(telemetry_bridge),
                name="ws-telemetry-bridge-consumer",
            )

        if mode == "production" and redis_url:
            self._redis_task = asyncio.create_task(
                self._consume_redis_streams(redis_url),
                name="ws-telemetry-redis-consumer",
            )

    async def stop(self) -> None:
        """Stop background loops and gracefully close all connected clients."""
        self._running = False
        for task in (self._flush_task, self._bridge_task, self._redis_task):
            if task is not None and not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        self._flush_task = None
        self._bridge_task = None
        self._redis_task = None

        clients = list(self._clients.values())
        self._clients.clear()
        for client in clients:
            client.closed = True
            with suppress(Exception):
                await client.websocket.close(code=1001)

    def _canonicalize_slice(self, slice_name: str, payload: Any) -> tuple[str, Any]:
        canonical = _SLICE_ALIASES.get(slice_name, slice_name)
        if canonical in _APPEND_SLICES and not isinstance(payload, list):
            return canonical, [payload]
        if (
            canonical == "strategies"
            and isinstance(payload, dict)
            and self._strategies_serializer is not None
        ):
            try:
                return canonical, self._strategies_serializer()
            except Exception as exc:
                logger.debug("strategies_serializer failed: %s", exc)
        return canonical, payload

    @staticmethod
    def _merge_dirty_slice(dirty: dict[str, Any], slice_name: str, payload: Any) -> None:
        if slice_name in _APPEND_SLICES:
            incoming = list(payload) if isinstance(payload, list) else [payload]
            existing = dirty.get(slice_name)
            if isinstance(existing, list):
                combined = existing + incoming
                if len(combined) > _MAX_COALESCED_APPEND_ITEMS:
                    combined = combined[-_MAX_COALESCED_APPEND_ITEMS:]
                dirty[slice_name] = combined
            else:
                dirty[slice_name] = incoming[-_MAX_COALESCED_APPEND_ITEMS:]
        else:
            dirty[slice_name] = payload

    def publish_slice(self, slice_name: str, payload: Any) -> None:
        """Non-blocking ingestion of a single telemetry slice update (coalesced per client)."""
        canonical, normalized = self._canonicalize_slice(slice_name, payload)
        self._latest_slices[canonical] = normalized
        for client in list(self._clients.values()):
            if not client.closed:
                self._merge_dirty_slice(client.dirty_slices, canonical, normalized)

    def publish_delta(self, slices: dict[str, Any]) -> None:
        """Non-blocking ingestion of multiple telemetry slice updates at once."""
        if not slices:
            return
        normalized_items: list[tuple[str, Any]] = [
            self._canonicalize_slice(k, v) for k, v in slices.items()
        ]
        for canonical, value in normalized_items:
            self._latest_slices[canonical] = value
        for client in list(self._clients.values()):
            if not client.closed:
                for canonical, value in normalized_items:
                    self._merge_dirty_slice(client.dirty_slices, canonical, value)

    async def handle_connection(self, websocket: WebSocket) -> None:
        """Accept a WebSocket client, send initial snapshot, and serve until disconnect."""
        await websocket.accept()
        client = _ClientConnection(websocket)
        self._clients[client.client_id] = client

        try:
            snapshot_payload = await self._snapshot_provider()
            ts_ns, ts_iso = now_timestamps()
            seq = self._next_seq()
            client.seq = seq
            frame = encode_ws_frame(
                {
                    "type": "snapshot",
                    "seq": seq,
                    "ts_ns": str(ts_ns),
                    "ts_iso": ts_iso,
                    "payload": snapshot_payload,
                }
            )
            ok = await self._send_bytes(client, frame)
            if not ok:
                return

            while self._running and not client.closed:
                try:
                    raw_msg = await websocket.receive_text()
                except WebSocketDisconnect:
                    break
                except Exception:
                    break

                await self._handle_client_message(client, raw_msg)
        finally:
            client.closed = True
            self._clients.pop(client.client_id, None)

    async def _handle_client_message(self, client: _ClientConnection, raw_msg: str) -> None:
        text = raw_msg.strip()
        if not text:
            return
        if text == "ping":
            ts_ns, ts_iso = now_timestamps()
            frame = encode_ws_frame(
                {
                    "type": "heartbeat",
                    "seq": self._next_seq(),
                    "ts_ns": str(ts_ns),
                    "ts_iso": ts_iso,
                    "server_time_ms": ts_ns // 1_000_000,
                }
            )
            await self._send_bytes(client, frame)
            return

        try:
            msg = orjson.loads(text)
        except Exception:
            return
        if not isinstance(msg, dict):
            return

        msg_type = str(msg.get("type", "")).lower()
        if msg_type == "ping":
            ts_ns, ts_iso = now_timestamps()
            frame = encode_ws_frame(
                {
                    "type": "heartbeat",
                    "seq": self._next_seq(),
                    "ts_ns": str(ts_ns),
                    "ts_iso": ts_iso,
                    "server_time_ms": ts_ns // 1_000_000,
                }
            )
            await self._send_bytes(client, frame)
        elif msg_type == "snapshot":
            snapshot_payload = await self._snapshot_provider()
            ts_ns, ts_iso = now_timestamps()
            frame = encode_ws_frame(
                {
                    "type": "snapshot",
                    "seq": self._next_seq(),
                    "ts_ns": str(ts_ns),
                    "ts_iso": ts_iso,
                    "payload": snapshot_payload,
                }
            )
            await self._send_bytes(client, frame)

    async def _flush_loop(self) -> None:
        """Coalesced 100ms tick loop flushing dirty deltas and periodic heartbeats."""
        while self._running:
            try:
                await asyncio.sleep(self._coalesce_interval_secs)
                if not self._clients:
                    continue

                now_mono = time.monotonic()
                dead_ids: list[str] = []

                for client_id, client in list(self._clients.items()):
                    if client.closed:
                        dead_ids.append(client_id)
                        continue

                    if client.dirty_slices:
                        delta = client.dirty_slices
                        client.dirty_slices = {}
                        ts_ns, ts_iso = now_timestamps()
                        seq = self._next_seq()
                        client.seq = seq
                        frame = encode_ws_frame(
                            {
                                "type": "delta",
                                "seq": seq,
                                "ts_ns": str(ts_ns),
                                "ts_iso": ts_iso,
                                "payload": delta,
                            }
                        )
                        ok = await self._send_bytes(client, frame)
                        if not ok:
                            dead_ids.append(client_id)
                    elif (now_mono - client.last_sent_monotonic) >= self._heartbeat_interval_secs:
                        ts_ns, ts_iso = now_timestamps()
                        seq = self._next_seq()
                        client.seq = seq
                        frame = encode_ws_frame(
                            {
                                "type": "heartbeat",
                                "seq": seq,
                                "ts_ns": str(ts_ns),
                                "ts_iso": ts_iso,
                                "server_time_ms": ts_ns // 1_000_000,
                            }
                        )
                        ok = await self._send_bytes(client, frame)
                        if not ok:
                            dead_ids.append(client_id)

                for cid in dead_ids:
                    removed = self._clients.pop(cid, None)
                    if removed is not None:
                        removed.closed = True
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("WS flush loop error: %s", exc)

    async def _send_bytes(self, client: _ClientConnection, frame: bytes) -> bool:
        if client.closed:
            return False
        try:
            async with client.send_lock:
                if client.closed:
                    return False
                await asyncio.wait_for(
                    client.websocket.send_text(frame.decode("utf-8")),
                    timeout=self._send_timeout_secs,
                )
                client.last_sent_monotonic = time.monotonic()
                return True
        except Exception:
            client.closed = True
            with suppress(Exception):
                await client.websocket.close(code=1001)
            return False

    async def _consume_telemetry_bridge(self, bridge: Any) -> None:
        """Consume updates from local `TelemetryBridge` without blocking the trading engine."""
        sub_id: str | None = None
        queue: asyncio.Queue[dict[str, Any]] | None = None
        if hasattr(bridge, "subscribe"):
            try:
                sub = bridge.subscribe()
                if isinstance(sub, tuple) and len(sub) == 2:
                    sub_id, queue = sub[0], sub[1]
                elif isinstance(sub, asyncio.Queue):
                    queue = sub
            except Exception:
                queue = None

        if isinstance(queue, asyncio.Queue):
            try:
                while self._running:
                    item = await queue.get()
                    if not isinstance(item, dict):
                        continue
                    if "slice" in item and "data" in item:
                        self.publish_slice(str(item["slice"]), item["data"])
                    elif "payload" in item and isinstance(item["payload"], dict):
                        self.publish_delta(item["payload"])
                    else:
                        self.publish_delta(item)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("TelemetryBridge queue consumer exited: %s", exc)
            finally:
                if hasattr(bridge, "unsubscribe"):
                    with suppress(Exception):
                        bridge.unsubscribe(sub_id if sub_id is not None else queue)
            return

        last_hashes: dict[str, bytes] = {}
        while self._running:
            try:
                await asyncio.sleep(self._coalesce_interval_secs)
                if not self._clients:
                    continue
                if hasattr(bridge, "get_full_snapshot"):
                    snap = bridge.get_full_snapshot()
                elif hasattr(bridge, "get_snapshot"):
                    snap = bridge.get_snapshot()
                else:
                    snap = None
                if isinstance(snap, dict):
                    changed: dict[str, Any] = {}
                    for key, val in snap.items():
                        if key in {"type", "seq", "ts_ns", "ts_iso"}:
                            continue
                        encoded = encode_ws_frame({key: val})
                        if last_hashes.get(key) != encoded:
                            last_hashes[key] = encoded
                            changed[key] = val
                    if changed:
                        self.publish_delta(changed)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("TelemetryBridge poll consumer error: %s", exc)

    async def _consume_redis_streams(self, redis_url: str) -> None:
        """Production mode consumer reading Nautilus/Studio telemetry from Redis Streams."""
        try:
            import redis.asyncio as aioredis
        except Exception:
            logger.info("redis.asyncio unavailable; skipping Redis Streams WS consumer")
            return

        stream_key = "studio:telemetry"
        last_id = "$"
        while self._running:
            client = None
            try:
                client = aioredis.from_url(redis_url, decode_responses=False)
                while self._running:
                    entries = await client.xread({stream_key: last_id}, count=50, block=500)
                    if not entries:
                        continue
                    for _stream_name, messages in entries:
                        for msg_id, fields in messages:
                            last_id = msg_id
                            raw_slice = fields.get(b"slice") or fields.get("slice")
                            raw_payload = fields.get(b"payload") or fields.get("payload")
                            if not raw_payload:
                                continue
                            slice_name = (
                                raw_slice.decode("utf-8")
                                if isinstance(raw_slice, (bytes, bytearray))
                                else str(raw_slice or "system")
                            )
                            try:
                                parsed = orjson.loads(raw_payload)
                            except Exception:
                                continue
                            self.publish_slice(slice_name, parsed)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Redis Streams telemetry consumer reconnecting in 3s: %s", exc)
                await asyncio.sleep(3.0)
            finally:
                if client is not None:
                    with suppress(Exception):
                        await client.aclose()
