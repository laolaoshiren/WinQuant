"""Async SQLAlchemy 2.0 persistence layer (SQLite WAL default + PostgreSQL asyncpg)."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import orjson
from sqlalchemy import (
    BigInteger,
    Boolean,
    Float,
    Integer,
    String,
    Text,
    desc,
    event,
    select,
)
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import StaticPool

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def now_ts_ns() -> int:
    """Return current UTC Unix timestamp in exact integer nanoseconds."""
    return time.time_ns()


def ns_to_iso(ts_ns: int) -> str:
    """Convert Unix nanosecond timestamp to strict RFC 9557 / ISO-8601 nanosecond UTC string."""
    val = int(ts_ns)
    if val < 0:
        val = 0
    secs, nanos = divmod(val, 1_000_000_000)
    dt = _EPOCH + timedelta(seconds=secs)
    return f"{dt.strftime('%Y-%m-%dT%H:%M:%S')}.{nanos:09d}Z"


def now_timestamps() -> tuple[int, str]:
    """Return `(ts_ns, ts_iso)` captured from a single nanosecond clock read."""
    ts_ns = now_ts_ns()
    return ts_ns, ns_to_iso(ts_ns)


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, uuid.UUID):
        return str(obj)
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def dumps_json(data: Any) -> str:
    """Fast deterministic JSON serialization preserving Decimal precision as strings."""
    return orjson.dumps(data, default=_json_default).decode("utf-8")


def loads_json(raw: str | None, fallback: Any = None) -> Any:
    """Safely parse JSON text with fallback."""
    if not raw:
        return {} if fallback is None else fallback
    try:
        return orjson.loads(raw)
    except Exception:
        try:
            return json.loads(raw)
        except Exception:
            return {} if fallback is None else fallback


class Base(DeclarativeBase):
    """Declarative base for Studio control-plane database tables."""


class StrategyConfigRow(Base):
    __tablename__ = "strategy_configs"

    strategy_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    class_name: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="STOPPED", nullable=False)
    entries_paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    params_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    ts_ns: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    ts_iso: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_ts_ns: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_ts_iso: Mapped[str] = mapped_column(String(64), nullable=False)


class RiskConfigRow(Base):
    __tablename__ = "risk_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    risk_halted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    kill_switch_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    ts_ns: Mapped[int] = mapped_column(BigInteger, nullable=False)
    ts_iso: Mapped[str] = mapped_column(String(64), nullable=False)


class RiskEventRow(Base):
    __tablename__ = "risk_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    rule: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ts_ns: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    ts_iso: Mapped[str] = mapped_column(String(64), nullable=False)


class BacktestRunRow(Base):
    __tablename__ = "backtest_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    strategy_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    interval: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="COMPLETED", nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    result_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_secs: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    ts_ns: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    ts_iso: Mapped[str] = mapped_column(String(64), nullable=False)
    completed_ts_ns: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    completed_ts_iso: Mapped[str | None] = mapped_column(String(64), nullable=True)


class EquitySnapshotRow(Base):
    __tablename__ = "equity_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    total_equity_usdt: Mapped[str] = mapped_column(String(64), nullable=False)
    available_balance_usdt: Mapped[str] = mapped_column(String(64), nullable=False)
    used_margin_usdt: Mapped[str] = mapped_column(String(64), nullable=False)
    unrealized_pnl_usdt: Mapped[str] = mapped_column(String(64), default="0", nullable=False)
    realized_pnl_usdt: Mapped[str] = mapped_column(String(64), default="0", nullable=False)
    drawdown_pct: Mapped[str] = mapped_column(String(32), default="0", nullable=False)
    margin_ratio_pct: Mapped[str] = mapped_column(String(32), default="100", nullable=False)
    ts_ns: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    ts_iso: Mapped[str] = mapped_column(String(64), nullable=False)


class AuditLogRow(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor: Mapped[str] = mapped_column(String(128), default="operator", nullable=False)
    action: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    target: Mapped[str] = mapped_column(String(128), default="system", nullable=False)
    level: Mapped[str] = mapped_column(String(16), default="INFO", nullable=False, index=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    ts_ns: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    ts_iso: Mapped[str] = mapped_column(String(64), nullable=False)


class OrderLedgerRow(Base):
    __tablename__ = "order_ledger"

    client_order_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    venue_order_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    strategy_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    instrument_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    venue: Mapped[str] = mapped_column(String(32), default="BINANCE", nullable=False)
    product_type: Mapped[str] = mapped_column(String(32), default="USD_M", nullable=False)
    side: Mapped[str] = mapped_column(String(16), nullable=False)
    order_type: Mapped[str] = mapped_column(String(32), nullable=False)
    time_in_force: Mapped[str] = mapped_column(String(16), default="GTC", nullable=False)
    quantity: Mapped[str] = mapped_column(String(64), nullable=False)
    filled_qty: Mapped[str] = mapped_column(String(64), default="0", nullable=False)
    price: Mapped[str | None] = mapped_column(String(64), nullable=True)
    avg_px: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reduce_only: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    post_only: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    reconciled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ts_ns: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    ts_iso: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_ts_ns: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_ts_iso: Mapped[str] = mapped_column(String(64), nullable=False)


class FillLedgerRow(Base):
    __tablename__ = "fill_ledger"

    trade_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    client_order_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    venue_order_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    strategy_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    instrument_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    product_type: Mapped[str] = mapped_column(String(32), default="USD_M", nullable=False)
    side: Mapped[str] = mapped_column(String(16), nullable=False)
    last_qty: Mapped[str] = mapped_column(String(64), nullable=False)
    last_px: Mapped[str] = mapped_column(String(64), nullable=False)
    commission: Mapped[str] = mapped_column(String(64), default="0", nullable=False)
    commission_currency: Mapped[str] = mapped_column(String(16), default="USDT", nullable=False)
    liquidity_side: Mapped[str] = mapped_column(String(16), default="TAKER", nullable=False)
    realized_pnl: Mapped[str] = mapped_column(String(64), default="0", nullable=False)
    ts_ns: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    ts_iso: Mapped[str] = mapped_column(String(64), nullable=False)


class FundingLedgerRow(Base):
    __tablename__ = "funding_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    funding_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    instrument_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    funding_rate: Mapped[str] = mapped_column(String(64), nullable=False)
    position_notional_usdt: Mapped[str] = mapped_column(String(64), nullable=False)
    payment_usdt: Mapped[str] = mapped_column(String(64), nullable=False)
    ts_ns: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    ts_iso: Mapped[str] = mapped_column(String(64), nullable=False)


def normalize_database_url(database_url: str | Path) -> str:
    """Normalize SQLite paths or PostgreSQL DSNs to async SQLAlchemy 2.0 URLs."""
    if isinstance(database_url, Path):
        resolved = database_url.resolve()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite+aiosqlite:///{resolved.as_posix()}"

    url = str(database_url).strip()
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://") :]
    if url.startswith("postgresql://") and "+asyncpg" not in url:
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    if url.startswith("sqlite:///") and "+aiosqlite" not in url:
        return "sqlite+aiosqlite:///" + url[len("sqlite:///") :]
    if url.startswith("sqlite+aiosqlite://") or url.startswith("postgresql+asyncpg://"):
        if url.startswith("sqlite+aiosqlite:///") and ":memory:" not in url:
            raw_path = url[len("sqlite+aiosqlite:///") :]
            if raw_path:
                Path(raw_path).parent.mkdir(parents=True, exist_ok=True)
        return url

    # Treat bare file path string as SQLite database path
    resolved = Path(url).resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite+aiosqlite:///{resolved.as_posix()}"


class StudioDatabase:
    """Async repository & engine wrapper supporting SQLite (WAL) and PostgreSQL (asyncpg)."""

    def __init__(self, database_url: str | Path) -> None:
        self.url: str = normalize_database_url(database_url)
        self.is_sqlite: bool = self.url.startswith("sqlite")
        self.is_memory: bool = ":memory:" in self.url

        engine_kwargs: dict[str, Any] = {"echo": False, "future": True}
        if self.is_sqlite:
            engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
            if self.is_memory:
                engine_kwargs["poolclass"] = StaticPool
        else:
            engine_kwargs["pool_pre_ping"] = True
            engine_kwargs["pool_size"] = 10
            engine_kwargs["max_overflow"] = 20

        self.engine: AsyncEngine = create_async_engine(self.url, **engine_kwargs)

        if self.is_sqlite:

            @event.listens_for(self.engine.sync_engine, "connect")
            def _configure_sqlite_pragmas(dbapi_conn: Any, _connection_record: Any) -> None:
                cursor = dbapi_conn.cursor()
                try:
                    if not self.is_memory:
                        cursor.execute("PRAGMA journal_mode=WAL")
                    cursor.execute("PRAGMA synchronous=NORMAL")
                    cursor.execute("PRAGMA foreign_keys=ON")
                    cursor.execute("PRAGMA busy_timeout=5000")
                finally:
                    cursor.close()

        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self.engine,
            expire_on_commit=False,
            autoflush=False,
        )

    async def init_db(self) -> None:
        """Create all tables idempotently."""
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def close(self) -> None:
        """Dispose database connections cleanly."""
        await self.engine.dispose()

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.session_factory() as sess:
            try:
                yield sess
                await sess.commit()
            except Exception:
                await sess.rollback()
                raise

    # ------------------------------------------------------------------
    # Strategy configs
    # ------------------------------------------------------------------
    async def get_strategy_configs(self) -> dict[str, dict[str, Any]]:
        async with self.session() as sess:
            rows = (await sess.execute(select(StrategyConfigRow))).scalars().all()
            out: dict[str, dict[str, Any]] = {}
            for row in rows:
                out[row.strategy_id] = {
                    "strategy_id": row.strategy_id,
                    "class_name": row.class_name,
                    "display_name": row.display_name,
                    "enabled": row.enabled,
                    "status": row.status,
                    "entries_paused": row.entries_paused,
                    "params": loads_json(row.params_json, {}),
                    "ts_ns": row.ts_ns,
                    "ts_iso": row.ts_iso,
                    "updated_ts_ns": row.updated_ts_ns,
                    "updated_ts_iso": row.updated_ts_iso,
                }
            return out

    async def upsert_strategy_config(
        self,
        *,
        strategy_id: str,
        class_name: str,
        display_name: str,
        params: dict[str, Any],
        status: str | None = None,
        enabled: bool | None = None,
        entries_paused: bool | None = None,
    ) -> dict[str, Any]:
        ts_ns, ts_iso = now_timestamps()
        async with self.session() as sess:
            row = await sess.get(StrategyConfigRow, strategy_id)
            if row is None:
                row = StrategyConfigRow(
                    strategy_id=strategy_id,
                    class_name=class_name,
                    display_name=display_name,
                    enabled=bool(enabled) if enabled is not None else False,
                    status=status or "STOPPED",
                    entries_paused=bool(entries_paused) if entries_paused is not None else False,
                    params_json=dumps_json(params),
                    ts_ns=ts_ns,
                    ts_iso=ts_iso,
                    updated_ts_ns=ts_ns,
                    updated_ts_iso=ts_iso,
                )
                sess.add(row)
            else:
                row.class_name = class_name
                row.display_name = display_name
                row.params_json = dumps_json(params)
                if status is not None:
                    row.status = status
                if enabled is not None:
                    row.enabled = enabled
                if entries_paused is not None:
                    row.entries_paused = entries_paused
                row.updated_ts_ns = ts_ns
                row.updated_ts_iso = ts_iso

            return {
                "strategy_id": row.strategy_id,
                "class_name": row.class_name,
                "display_name": row.display_name,
                "enabled": row.enabled,
                "status": row.status,
                "entries_paused": row.entries_paused,
                "params": loads_json(row.params_json, {}),
                "ts_ns": row.ts_ns,
                "ts_iso": row.ts_iso,
                "updated_ts_ns": row.updated_ts_ns,
                "updated_ts_iso": row.updated_ts_iso,
            }

    # ------------------------------------------------------------------
    # Risk config & events
    # ------------------------------------------------------------------
    async def get_risk_config(self) -> dict[str, Any] | None:
        async with self.session() as sess:
            row = await sess.get(RiskConfigRow, 1)
            if row is None:
                return None
            return {
                "config": loads_json(row.config_json, {}),
                "risk_halted": row.risk_halted,
                "kill_switch_reason": row.kill_switch_reason,
                "ts_ns": row.ts_ns,
                "ts_iso": row.ts_iso,
            }

    async def save_risk_config(
        self,
        *,
        config: dict[str, Any],
        risk_halted: bool | None = None,
        kill_switch_reason: str | None = None,
        clear_kill_reason: bool = False,
    ) -> dict[str, Any]:
        ts_ns, ts_iso = now_timestamps()
        async with self.session() as sess:
            row = await sess.get(RiskConfigRow, 1)
            if row is None:
                row = RiskConfigRow(
                    id=1,
                    config_json=dumps_json(config),
                    risk_halted=bool(risk_halted) if risk_halted is not None else False,
                    kill_switch_reason=None if clear_kill_reason else kill_switch_reason,
                    ts_ns=ts_ns,
                    ts_iso=ts_iso,
                )
                sess.add(row)
            else:
                row.config_json = dumps_json(config)
                if risk_halted is not None:
                    row.risk_halted = risk_halted
                if clear_kill_reason:
                    row.kill_switch_reason = None
                elif kill_switch_reason is not None:
                    row.kill_switch_reason = kill_switch_reason
                row.ts_ns = ts_ns
                row.ts_iso = ts_iso

            return {
                "config": loads_json(row.config_json, {}),
                "risk_halted": row.risk_halted,
                "kill_switch_reason": row.kill_switch_reason,
                "ts_ns": row.ts_ns,
                "ts_iso": row.ts_iso,
            }

    async def record_risk_event(
        self,
        *,
        rule: str,
        severity: str,
        action: str,
        message: str,
        details: dict[str, Any] | None = None,
        event_id: str | None = None,
        ts_ns: int | None = None,
    ) -> dict[str, Any]:
        actual_ts_ns = ts_ns if ts_ns is not None else now_ts_ns()
        actual_ts_iso = ns_to_iso(actual_ts_ns)
        eid = event_id or f"re_{uuid.uuid4().hex[:12]}"
        async with self.session() as sess:
            row = RiskEventRow(
                event_id=eid,
                rule=rule,
                severity=severity.upper(),
                action=action.upper(),
                message=message,
                details_json=dumps_json(details or {}),
                acknowledged=False,
                ts_ns=actual_ts_ns,
                ts_iso=actual_ts_iso,
            )
            sess.add(row)
            return {
                "event_id": eid,
                "rule": row.rule,
                "severity": row.severity,
                "action": row.action,
                "message": row.message,
                "details": details or {},
                "acknowledged": row.acknowledged,
                "ts_ns": actual_ts_ns,
                "ts_iso": actual_ts_iso,
            }

    async def list_risk_events(
        self,
        *,
        limit: int = 100,
        severity: str | None = None,
    ) -> list[dict[str, Any]]:
        async with self.session() as sess:
            stmt = (
                select(RiskEventRow)
                .order_by(desc(RiskEventRow.ts_ns))
                .limit(max(1, min(limit, 1000)))
            )
            if severity:
                stmt = stmt.where(RiskEventRow.severity == severity.upper())
            rows = (await sess.execute(stmt)).scalars().all()
            return [
                {
                    "event_id": r.event_id,
                    "rule": r.rule,
                    "severity": r.severity,
                    "action": r.action,
                    "message": r.message,
                    "details": loads_json(r.details_json, {}),
                    "acknowledged": r.acknowledged,
                    "ts_ns": r.ts_ns,
                    "ts_iso": r.ts_iso,
                }
                for r in rows
            ]

    # ------------------------------------------------------------------
    # Audit logs
    # ------------------------------------------------------------------
    async def record_audit_log(
        self,
        *,
        action: str,
        target: str = "system",
        actor: str = "operator",
        level: str = "INFO",
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ts_ns, ts_iso = now_timestamps()
        async with self.session() as sess:
            row = AuditLogRow(
                actor=actor,
                action=action,
                target=target,
                level=level.upper(),
                details_json=dumps_json(details or {}),
                ts_ns=ts_ns,
                ts_iso=ts_iso,
            )
            sess.add(row)
            return {
                "actor": actor,
                "action": action,
                "target": target,
                "level": level.upper(),
                "details": details or {},
                "ts_ns": ts_ns,
                "ts_iso": ts_iso,
            }

    async def list_audit_logs(
        self,
        *,
        limit: int = 200,
        level: str | None = None,
    ) -> list[dict[str, Any]]:
        async with self.session() as sess:
            stmt = (
                select(AuditLogRow)
                .order_by(desc(AuditLogRow.ts_ns))
                .limit(max(1, min(limit, 2000)))
            )
            if level and level.upper() not in {"ALL", "DEBUG"}:
                lvl = level.upper()
                if lvl == "WARNING":
                    stmt = stmt.where(
                        AuditLogRow.level.in_(["WARN", "WARNING", "ERROR", "CRITICAL"])
                    )
                elif lvl == "ERROR":
                    stmt = stmt.where(AuditLogRow.level.in_(["ERROR", "CRITICAL"]))
                elif lvl == "CRITICAL":
                    stmt = stmt.where(AuditLogRow.level == "CRITICAL")
            rows = (await sess.execute(stmt)).scalars().all()
            return [
                {
                    "id": r.id,
                    "actor": r.actor,
                    "action": r.action,
                    "target": r.target,
                    "level": r.level,
                    "details": loads_json(r.details_json, {}),
                    "ts_ns": r.ts_ns,
                    "ts_iso": r.ts_iso,
                }
                for r in rows
            ]

    # ------------------------------------------------------------------
    # Backtest runs
    # ------------------------------------------------------------------
    async def save_backtest_run(
        self,
        *,
        run_id: str,
        strategy_id: str,
        symbol: str,
        interval: str,
        status: str,
        config: dict[str, Any],
        metrics: dict[str, Any],
        result: dict[str, Any],
        error: str | None = None,
        duration_secs: float = 0.0,
        ts_ns: int | None = None,
        completed_ts_ns: int | None = None,
    ) -> dict[str, Any]:
        start_ns = ts_ns if ts_ns is not None else now_ts_ns()
        start_iso = ns_to_iso(start_ns)
        comp_ns = completed_ts_ns if completed_ts_ns is not None else now_ts_ns()
        comp_iso = ns_to_iso(comp_ns) if status in {"COMPLETED", "FAILED"} else None
        async with self.session() as sess:
            row = await sess.get(BacktestRunRow, run_id)
            if row is None:
                row = BacktestRunRow(
                    run_id=run_id,
                    strategy_id=strategy_id,
                    symbol=symbol,
                    interval=interval,
                    status=status,
                    config_json=dumps_json(config),
                    metrics_json=dumps_json(metrics),
                    result_json=dumps_json(result),
                    error=error,
                    duration_secs=float(duration_secs),
                    ts_ns=start_ns,
                    ts_iso=start_iso,
                    completed_ts_ns=comp_ns if comp_iso else None,
                    completed_ts_iso=comp_iso,
                )
                sess.add(row)
            else:
                row.status = status
                row.config_json = dumps_json(config)
                row.metrics_json = dumps_json(metrics)
                row.result_json = dumps_json(result)
                row.error = error
                row.duration_secs = float(duration_secs)
                row.completed_ts_ns = comp_ns if comp_iso else None
                row.completed_ts_iso = comp_iso

            return self._serialize_backtest_row(row, include_full=True)

    async def list_backtest_runs(self, *, limit: int = 50) -> list[dict[str, Any]]:
        async with self.session() as sess:
            stmt = (
                select(BacktestRunRow)
                .order_by(desc(BacktestRunRow.ts_ns))
                .limit(max(1, min(limit, 500)))
            )
            rows = (await sess.execute(stmt)).scalars().all()
            return [self._serialize_backtest_row(r, include_full=False) for r in rows]

    async def get_backtest_run(self, run_id: str) -> dict[str, Any] | None:
        async with self.session() as sess:
            row = await sess.get(BacktestRunRow, run_id)
            if row is None:
                return None
            return self._serialize_backtest_row(row, include_full=True)

    @staticmethod
    def _serialize_backtest_row(row: BacktestRunRow, *, include_full: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "run_id": row.run_id,
            "strategy_id": row.strategy_id,
            "symbol": row.symbol,
            "interval": row.interval,
            "status": row.status,
            "config": loads_json(row.config_json, {}),
            "metrics": loads_json(row.metrics_json, {}),
            "error": row.error,
            "duration_secs": row.duration_secs,
            "ts_ns": row.ts_ns,
            "ts_iso": row.ts_iso,
            "completed_ts_ns": row.completed_ts_ns,
            "completed_ts_iso": row.completed_ts_iso,
        }
        if include_full:
            result = loads_json(row.result_json, {})
            payload["equity_curve"] = result.get("equity_curve", [])
            payload["monthly_returns"] = result.get("monthly_returns", [])
            payload["trades"] = result.get("trades", [])
            payload["markers"] = result.get("markers", [])
            payload["stress_test"] = result.get("stress_test")
            payload["data_source"] = result.get("data_source", "catalog")
        return payload

    # ------------------------------------------------------------------
    # Equity snapshots
    # ------------------------------------------------------------------
    async def record_equity_snapshot(
        self,
        *,
        total_equity_usdt: Decimal | float | str,
        available_balance_usdt: Decimal | float | str,
        used_margin_usdt: Decimal | float | str,
        unrealized_pnl_usdt: Decimal | float | str = "0",
        realized_pnl_usdt: Decimal | float | str = "0",
        drawdown_pct: Decimal | float | str = "0",
        margin_ratio_pct: Decimal | float | str = "100",
        ts_ns: int | None = None,
    ) -> dict[str, Any]:
        actual_ts_ns = ts_ns if ts_ns is not None else now_ts_ns()
        actual_ts_iso = ns_to_iso(actual_ts_ns)
        async with self.session() as sess:
            row = EquitySnapshotRow(
                total_equity_usdt=str(total_equity_usdt),
                available_balance_usdt=str(available_balance_usdt),
                used_margin_usdt=str(used_margin_usdt),
                unrealized_pnl_usdt=str(unrealized_pnl_usdt),
                realized_pnl_usdt=str(realized_pnl_usdt),
                drawdown_pct=str(drawdown_pct),
                margin_ratio_pct=str(margin_ratio_pct),
                ts_ns=actual_ts_ns,
                ts_iso=actual_ts_iso,
            )
            sess.add(row)
            return {
                "total_equity_usdt": row.total_equity_usdt,
                "available_balance_usdt": row.available_balance_usdt,
                "used_margin_usdt": row.used_margin_usdt,
                "unrealized_pnl_usdt": row.unrealized_pnl_usdt,
                "realized_pnl_usdt": row.realized_pnl_usdt,
                "drawdown_pct": row.drawdown_pct,
                "margin_ratio_pct": row.margin_ratio_pct,
                "ts_ns": actual_ts_ns,
                "ts_iso": actual_ts_iso,
            }

    async def list_equity_snapshots(self, *, limit: int = 500) -> list[dict[str, Any]]:
        async with self.session() as sess:
            stmt = (
                select(EquitySnapshotRow)
                .order_by(desc(EquitySnapshotRow.ts_ns))
                .limit(max(1, min(limit, 5000)))
            )
            rows = list(reversed((await sess.execute(stmt)).scalars().all()))
            return [
                {
                    "time": int(r.ts_ns // 1_000_000_000),
                    "equity": float(Decimal(r.total_equity_usdt)),
                    "total_equity_usdt": float(Decimal(r.total_equity_usdt)),
                    "available_balance_usdt": float(Decimal(r.available_balance_usdt)),
                    "used_margin_usdt": float(Decimal(r.used_margin_usdt)),
                    "drawdown_pct": float(Decimal(r.drawdown_pct)),
                    "margin_ratio_pct": float(Decimal(r.margin_ratio_pct)),
                    "ts_ns": r.ts_ns,
                    "ts_iso": r.ts_iso,
                }
                for r in rows
            ]

    # ------------------------------------------------------------------
    # Order, Fill, Funding ledgers
    # ------------------------------------------------------------------
    async def upsert_order(self, order: dict[str, Any]) -> dict[str, Any]:
        ts_ns = int(order.get("ts_ns") or now_ts_ns())
        ts_iso = str(order.get("ts_iso") or ns_to_iso(ts_ns))
        upd_ns = int(order.get("updated_ts_ns") or ts_ns)
        upd_iso = str(order.get("updated_ts_iso") or ns_to_iso(upd_ns))
        cid = str(order["client_order_id"])

        async with self.session() as sess:
            row = await sess.get(OrderLedgerRow, cid)
            if row is None:
                row = OrderLedgerRow(
                    client_order_id=cid,
                    venue_order_id=order.get("venue_order_id"),
                    strategy_id=str(order.get("strategy_id", "unknown")),
                    instrument_id=str(order.get("instrument_id", "")),
                    symbol=str(order.get("symbol", "")),
                    venue=str(order.get("venue", "BINANCE")),
                    product_type=str(order.get("product_type", "USD_M")),
                    side=str(order.get("side", "BUY")),
                    order_type=str(order.get("order_type", "LIMIT")),
                    time_in_force=str(order.get("time_in_force", "GTC")),
                    quantity=str(order.get("quantity", "0")),
                    filled_qty=str(order.get("filled_qty", "0")),
                    price=str(order["price"]) if order.get("price") is not None else None,
                    avg_px=str(order["avg_px"]) if order.get("avg_px") is not None else None,
                    reduce_only=bool(order.get("reduce_only", False)),
                    post_only=bool(order.get("post_only", False)),
                    status=str(order.get("status", "SUBMITTED")),
                    reconciled=bool(order.get("reconciled", True)),
                    ts_ns=ts_ns,
                    ts_iso=ts_iso,
                    updated_ts_ns=upd_ns,
                    updated_ts_iso=upd_iso,
                )
                sess.add(row)
            else:
                if order.get("venue_order_id") is not None:
                    row.venue_order_id = str(order["venue_order_id"])
                if order.get("filled_qty") is not None:
                    row.filled_qty = str(order["filled_qty"])
                if order.get("avg_px") is not None:
                    row.avg_px = str(order["avg_px"])
                if order.get("status") is not None:
                    row.status = str(order["status"])
                if order.get("reconciled") is not None:
                    row.reconciled = bool(order["reconciled"])
                row.updated_ts_ns = upd_ns
                row.updated_ts_iso = upd_iso

            return self._serialize_order(row)

    async def list_orders(
        self,
        *,
        symbol: str | None = None,
        strategy_id: str | None = None,
        status: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        async with self.session() as sess:
            stmt = (
                select(OrderLedgerRow)
                .order_by(desc(OrderLedgerRow.ts_ns))
                .limit(max(1, min(limit, 5000)))
            )
            if symbol:
                stmt = stmt.where(OrderLedgerRow.symbol == symbol.upper())
            if strategy_id:
                stmt = stmt.where(OrderLedgerRow.strategy_id == strategy_id)
            if status:
                stmt = stmt.where(OrderLedgerRow.status == status.upper())
            rows = (await sess.execute(stmt)).scalars().all()
            return [self._serialize_order(r) for r in rows]

    @staticmethod
    def _serialize_order(r: OrderLedgerRow) -> dict[str, Any]:
        return {
            "client_order_id": r.client_order_id,
            "venue_order_id": r.venue_order_id,
            "strategy_id": r.strategy_id,
            "instrument_id": r.instrument_id,
            "symbol": r.symbol,
            "venue": r.venue,
            "product_type": r.product_type,
            "side": r.side,
            "order_type": r.order_type,
            "time_in_force": r.time_in_force,
            "quantity": r.quantity,
            "filled_qty": r.filled_qty,
            "price": r.price,
            "avg_px": r.avg_px,
            "reduce_only": r.reduce_only,
            "post_only": r.post_only,
            "status": r.status,
            "reconciled": r.reconciled,
            "ts_ns": r.ts_ns,
            "ts_iso": r.ts_iso,
            "updated_ts_ns": r.updated_ts_ns,
            "updated_ts_iso": r.updated_ts_iso,
        }

    async def upsert_fill(self, fill: dict[str, Any]) -> dict[str, Any]:
        ts_ns = int(fill.get("ts_ns") or now_ts_ns())
        ts_iso = str(fill.get("ts_iso") or ns_to_iso(ts_ns))
        tid = str(fill["trade_id"])

        async with self.session() as sess:
            row = await sess.get(FillLedgerRow, tid)
            if row is None:
                row = FillLedgerRow(
                    trade_id=tid,
                    client_order_id=str(fill.get("client_order_id", "")),
                    venue_order_id=fill.get("venue_order_id"),
                    strategy_id=str(fill.get("strategy_id", "unknown")),
                    instrument_id=str(fill.get("instrument_id", "")),
                    symbol=str(fill.get("symbol", "")),
                    product_type=str(fill.get("product_type", "USD_M")),
                    side=str(fill.get("side", "BUY")),
                    last_qty=str(fill.get("last_qty", "0")),
                    last_px=str(fill.get("last_px", "0")),
                    commission=str(fill.get("commission", "0")),
                    commission_currency=str(fill.get("commission_currency", "USDT")),
                    liquidity_side=str(fill.get("liquidity_side", "TAKER")),
                    realized_pnl=str(fill.get("realized_pnl", "0")),
                    ts_ns=ts_ns,
                    ts_iso=ts_iso,
                )
                sess.add(row)
            return self._serialize_fill(row)

    async def list_fills(
        self,
        *,
        symbol: str | None = None,
        strategy_id: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        async with self.session() as sess:
            stmt = (
                select(FillLedgerRow)
                .order_by(desc(FillLedgerRow.ts_ns))
                .limit(max(1, min(limit, 5000)))
            )
            if symbol:
                stmt = stmt.where(FillLedgerRow.symbol == symbol.upper())
            if strategy_id:
                stmt = stmt.where(FillLedgerRow.strategy_id == strategy_id)
            rows = (await sess.execute(stmt)).scalars().all()
            return [self._serialize_fill(r) for r in rows]

    @staticmethod
    def _serialize_fill(r: FillLedgerRow) -> dict[str, Any]:
        return {
            "trade_id": r.trade_id,
            "client_order_id": r.client_order_id,
            "venue_order_id": r.venue_order_id,
            "strategy_id": r.strategy_id,
            "instrument_id": r.instrument_id,
            "symbol": r.symbol,
            "product_type": r.product_type,
            "side": r.side,
            "last_qty": r.last_qty,
            "last_px": r.last_px,
            "commission": r.commission,
            "commission_currency": r.commission_currency,
            "liquidity_side": r.liquidity_side,
            "realized_pnl": r.realized_pnl,
            "ts_ns": r.ts_ns,
            "ts_iso": r.ts_iso,
        }

    async def insert_funding(self, item: dict[str, Any]) -> dict[str, Any]:
        ts_ns = int(item.get("ts_ns") or now_ts_ns())
        ts_iso = str(item.get("ts_iso") or ns_to_iso(ts_ns))
        fid = str(item.get("funding_id") or f"fnd_{uuid.uuid4().hex[:12]}")

        async with self.session() as sess:
            existing = (
                await sess.execute(
                    select(FundingLedgerRow).where(FundingLedgerRow.funding_id == fid)
                )
            ).scalar_one_or_none()
            if existing is None:
                existing = FundingLedgerRow(
                    funding_id=fid,
                    strategy_id=str(item.get("strategy_id", "funding_basis_carry")),
                    instrument_id=str(item.get("instrument_id", "")),
                    symbol=str(item.get("symbol", "")),
                    funding_rate=str(item.get("funding_rate", "0")),
                    position_notional_usdt=str(item.get("position_notional_usdt", "0")),
                    payment_usdt=str(item.get("payment_usdt", "0")),
                    ts_ns=ts_ns,
                    ts_iso=ts_iso,
                )
                sess.add(existing)
            return self._serialize_funding(existing)

    async def list_funding(
        self,
        *,
        symbol: str | None = None,
        strategy_id: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        async with self.session() as sess:
            stmt = (
                select(FundingLedgerRow)
                .order_by(desc(FundingLedgerRow.ts_ns))
                .limit(max(1, min(limit, 5000)))
            )
            if symbol:
                stmt = stmt.where(FundingLedgerRow.symbol == symbol.upper())
            if strategy_id:
                stmt = stmt.where(FundingLedgerRow.strategy_id == strategy_id)
            rows = (await sess.execute(stmt)).scalars().all()
            return [self._serialize_funding(r) for r in rows]

    @staticmethod
    def _serialize_funding(r: FundingLedgerRow) -> dict[str, Any]:
        return {
            "funding_id": r.funding_id,
            "strategy_id": r.strategy_id,
            "instrument_id": r.instrument_id,
            "symbol": r.symbol,
            "funding_rate": r.funding_rate,
            "position_notional_usdt": r.position_notional_usdt,
            "payment_usdt": r.payment_usdt,
            "ts_ns": r.ts_ns,
            "ts_iso": r.ts_iso,
        }
