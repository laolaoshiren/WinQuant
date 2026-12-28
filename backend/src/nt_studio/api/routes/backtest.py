"""Backtest catalog, async Binance historical ETL sync, and subprocess BacktestEngine routes."""

from __future__ import annotations

import asyncio
import math
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

from nt_studio.api.db import now_timestamps
from nt_studio.api.schemas import (
    BacktestMetrics,
    BacktestRunRequest,
    BacktestRunResultResponse,
    BacktestTradeItem,
    CatalogDatasetItem,
    EquityPoint,
    EtlJobStatusResponse,
    EtlSyncRequest,
    MonthlyReturnCell,
    TradeMarker,
)
from nt_studio.api.state import StudioAppState
from nt_studio.backtest.models import BacktestRequest as EngineBacktestRequest
from nt_studio.backtest.runner import BacktestRunner
from nt_studio.binance.etl import (
    BinanceHistoricalETL,
    generate_demo_binance_dataset,
    list_catalog_datasets,
)
from nt_studio.binance.instruments import (
    build_bar_type,
    interval_to_ns,
    to_futures_instrument_id,
)
from nt_studio.compat.nautilus import (
    BinanceProductType,
    NautilusDataType,
    ParquetDataCatalog,
)

router = APIRouter(prefix="/backtest", tags=["backtest"])

AUTO_SYNC_LIVE_TIMEOUT_SECS: float = 6.0
_NANOS_PER_SEC: int = 1_000_000_000
_FUNDING_TOLERANCE_NS: int = 16 * 3600 * _NANOS_PER_SEC


def _state(request: Request) -> StudioAppState:
    return request.app.state.studio


def _format_catalog_datasets(raw_items: list[dict[str, Any]]) -> list[CatalogDatasetItem]:
    funding_symbols = {
        str(item.get("symbol", "")).upper()
        for item in raw_items
        if item.get("kind") == "funding_rates"
    }
    out: list[CatalogDatasetItem] = []
    for item in raw_items:
        if item.get("kind") != "bars":
            continue
        sym = str(item.get("symbol", "")).upper()
        prod = "SPOT" if str(item.get("product", "USD_M")).upper() == "SPOT" else "USD_M"
        interval = str(item.get("interval", "15m"))
        out.append(
            CatalogDatasetItem(
                dataset_id=str(item.get("bar_type") or f"{sym}:{prod}:{interval}"),
                symbol=sym,
                product=prod,
                interval=interval,
                bar_count=int(item.get("bar_count", 0)),
                start_iso=str(item.get("start_ts_iso") or ""),
                end_iso=str(item.get("end_ts_iso") or ""),
                size_kb=round(int(item.get("file_size_bytes", 0)) / 1024.0, 2),
                has_funding=(prod == "USD_M" and sym in funding_symbols),
            )
        )
    return out


@router.get("/catalog", response_model=list[CatalogDatasetItem])
async def get_catalog(request: Request) -> list[CatalogDatasetItem]:
    st = _state(request)
    catalog_dir = st.settings.catalog_dir
    assert catalog_dir is not None
    raw = await asyncio.to_thread(list_catalog_datasets, catalog_dir)
    return _format_catalog_datasets(raw)


async def _run_etl_job(st: StudioAppState, job_id: str, req: EtlSyncRequest) -> None:
    job = st.etl_jobs[job_id]
    catalog_dir = st.settings.catalog_dir
    assert catalog_dir is not None

    symbols = [s.strip().upper() for s in req.symbols if s.strip()] or ["BTCUSDT"]
    job["status"] = "RUNNING"
    job["progress_pct"] = 5.0
    job["message"] = f"Initializing ETL sync for {', '.join(symbols)} ({req.interval}, {req.days}d)"

    total_bars = 0
    total_funding = 0
    source = "synthetic_demo" if req.force_demo else "binance_live"

    try:
        if req.force_demo:
            job["progress_pct"] = 25.0
            job["message"] = "Generating deterministic multi-regime Binance demo dataset..."
            demo_res = await asyncio.to_thread(
                generate_demo_binance_dataset,
                catalog_dir,
                symbols,
                interval=req.interval,
                days=req.days,
                include_spot=req.include_spot,
                include_futures=req.include_futures,
                include_funding=req.include_funding,
            )
            total_bars = int(demo_res.get("bars_written", 0))
            total_funding = int(demo_res.get("funding_rows_written", 0))
        else:
            etl = BinanceHistoricalETL(
                catalog_dir=catalog_dir,
                environment="LIVE",
                proxy_url=st.settings.proxy_url,
                timeout_secs=8.0,
                max_retries=2,
            )
            end_dt = datetime.now(UTC)
            start_dt = end_dt - timedelta(days=req.days)

            try:
                for idx, sym in enumerate(symbols):
                    base_pct = 10.0 + (idx / max(1, len(symbols))) * 80.0
                    job["progress_pct"] = round(base_pct, 1)
                    job["message"] = f"Syncing Binance {sym} ({req.interval})..."

                    def _on_progress(info: dict[str, Any], _base: float = base_pct) -> None:
                        sub_pct = float(info.get("progress_pct", 0.0))
                        step_span = 80.0 / max(1, len(symbols))
                        job["progress_pct"] = round(
                            min(95.0, _base + (sub_pct / 100.0) * step_span),
                            1,
                        )
                        job["message"] = (
                            f"{info.get('symbol')} {info.get('product')} "
                            f"{info.get('stage')}: {info.get('rows_fetched', 0)} rows"
                        )

                    bundle = await etl.sync_symbol_bundle(
                        sym,
                        req.interval,
                        start_dt,
                        end_dt,
                        include_spot=req.include_spot,
                        include_futures=req.include_futures,
                        include_funding=req.include_funding,
                        progress_callback=_on_progress,
                    )
                    for key, res in bundle.items():
                        if key == "funding_rates":
                            total_funding += res.written_count
                        else:
                            total_bars += res.written_count
            except Exception as live_exc:
                if not req.demo_fallback:
                    raise
                source = "synthetic_demo"
                job["message"] = (
                    f"Binance REST unreachable ({type(live_exc).__name__}); "
                    "falling back to deterministic demo dataset..."
                )
                job["progress_pct"] = 50.0
                demo_res = await asyncio.to_thread(
                    generate_demo_binance_dataset,
                    catalog_dir,
                    symbols,
                    interval=req.interval,
                    days=req.days,
                    include_spot=req.include_spot,
                    include_futures=req.include_futures,
                    include_funding=req.include_funding,
                )
                total_bars += int(demo_res.get("bars_written", 0))
                total_funding += int(demo_res.get("funding_rows_written", 0))

        ts_ns, ts_iso = now_timestamps()
        job["status"] = "COMPLETED"
        job["progress_pct"] = 100.0
        job["bars_written"] = total_bars
        job["funding_rows_written"] = total_funding
        job["source"] = source
        job["finished_at"] = ts_iso
        job["ts_ns"] = str(ts_ns)
        job["ts_iso"] = ts_iso
        job["message"] = (
            f"ETL completed ({source}): {total_bars} bars, {total_funding} funding rows written"
        )
        st.append_log(
            level="INFO",
            component="nt_studio.etl",
            message=job["message"],
        )
    except Exception as exc:
        ts_ns, ts_iso = now_timestamps()
        job["status"] = "FAILED"
        job["error"] = str(exc)
        job["finished_at"] = ts_iso
        job["ts_ns"] = str(ts_ns)
        job["ts_iso"] = ts_iso
        job["message"] = f"ETL failed: {exc}"
        st.append_log(
            level="ERROR",
            component="nt_studio.etl",
            message=job["message"],
        )


@router.post("/etl/sync", response_model=EtlJobStatusResponse)
async def start_etl_sync(
    request: Request,
    payload: EtlSyncRequest,
) -> EtlJobStatusResponse:
    st = _state(request)
    ts_ns, ts_iso = now_timestamps()
    job_id = f"etl_{uuid.uuid4().hex[:12]}"
    symbols = [s.strip().upper() for s in payload.symbols if s.strip()] or ["BTCUSDT"]

    job_dict: dict[str, Any] = {
        "job_id": job_id,
        "status": "QUEUED",
        "progress_pct": 0.0,
        "message": f"Queued ETL sync for {', '.join(symbols)}",
        "symbols": symbols,
        "interval": payload.interval,
        "days": payload.days,
        "bars_written": 0,
        "funding_rows_written": 0,
        "source": "synthetic_demo" if payload.force_demo else "binance_live",
        "started_at": ts_iso,
        "finished_at": None,
        "error": None,
        "ts_ns": str(ts_ns),
        "ts_iso": ts_iso,
    }
    st.etl_jobs[job_id] = job_dict

    task = asyncio.create_task(_run_etl_job(st, job_id, payload), name=f"etl-{job_id}")
    st.etl_tasks[job_id] = task
    task.add_done_callback(lambda _t: st.etl_tasks.pop(job_id, None))

    await st.db.record_audit_log(
        action="ETL_SYNC_START",
        target=job_id,
        details={"symbols": symbols, "interval": payload.interval, "days": payload.days},
    )
    return EtlJobStatusResponse.model_validate(job_dict)


@router.get("/etl/{job_id}", response_model=EtlJobStatusResponse)
async def get_etl_job(request: Request, job_id: str) -> EtlJobStatusResponse:
    st = _state(request)
    job = st.etl_jobs.get(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown ETL job_id: {job_id}",
        )
    return EtlJobStatusResponse.model_validate(job)


def _normalize_metrics(raw: Any) -> BacktestMetrics:
    if not raw:
        return BacktestMetrics()
    d = raw.model_dump() if hasattr(raw, "model_dump") else dict(raw)
    return BacktestMetrics(
        total_return_pct=float(d.get("total_return_pct", 0.0)),
        cagr_pct=float(d.get("cagr_pct", 0.0)),
        sharpe_ratio=float(d.get("sharpe_ratio", 0.0)),
        sortino_ratio=float(d.get("sortino_ratio", 0.0)),
        calmar_ratio=float(d.get("calmar_ratio", 0.0)),
        max_drawdown_pct=float(d.get("max_drawdown_pct", 0.0)),
        win_rate_pct=float(d.get("win_rate_pct", 0.0)),
        profit_factor=float(d.get("profit_factor", 0.0)),
        total_trades=int(d.get("total_trades", 0)),
        total_fees_usdt=float(d.get("total_fees_usdt", 0.0)),
        funding_pnl_usdt=float(
            d.get("funding_pnl_usdt", d.get("estimated_funding_pnl_usdt", 0.0))
        ),
        final_equity_usdt=float(d.get("final_equity_usdt", 0.0)),
    )


def _format_stress_metrics(
    stress_raw: Any,
    base_metrics: BacktestMetrics,
    initial_capital: float,
) -> BacktestMetrics | None:
    if not isinstance(stress_raw, dict):
        return None
    if "stress_return_pct" in stress_raw:
        s_ret = float(stress_raw.get("stress_return_pct", 0.0))
        return BacktestMetrics(
            total_return_pct=s_ret,
            cagr_pct=base_metrics.cagr_pct,
            sharpe_ratio=float(stress_raw.get("stress_sharpe", 0.0)),
            sortino_ratio=base_metrics.sortino_ratio,
            calmar_ratio=base_metrics.calmar_ratio,
            max_drawdown_pct=float(stress_raw.get("stress_max_drawdown_pct", 0.0)),
            win_rate_pct=base_metrics.win_rate_pct,
            profit_factor=base_metrics.profit_factor,
            total_trades=base_metrics.total_trades,
            total_fees_usdt=float(stress_raw.get("stress_fees_usdt", 0.0)),
            funding_pnl_usdt=base_metrics.funding_pnl_usdt,
            final_equity_usdt=round(initial_capital * (1.0 + s_ret / 100.0), 2),
        )
    if "total_return_pct" in stress_raw:
        return _normalize_metrics(stress_raw)
    return None


def _format_backtest_result(
    row: dict[str, Any],
    strategy_name: str = "",
) -> BacktestRunResultResponse:
    cfg = row.get("config") or {}
    init_cap = float(cfg.get("initial_capital_usdt", 10_000.0))
    metrics = _normalize_metrics(row.get("metrics"))
    stress_metrics = _format_stress_metrics(row.get("stress_test"), metrics, init_cap)

    equity_curve: list[EquityPoint] = []
    for pt in row.get("equity_curve") or []:
        if not isinstance(pt, dict):
            continue
        t_sec = int(pt.get("time", 0))
        pt_ts_ns = str(pt.get("ts_ns", t_sec * 1_000_000_000))
        pt_ts_iso = str(pt.get("ts_iso", ""))
        equity_curve.append(
            EquityPoint(
                time=t_sec,
                equity=float(pt.get("equity", pt.get("equity_usdt", 0.0))),
                drawdown_pct=float(pt.get("drawdown_pct", 0.0)),
                ts_ns=pt_ts_ns,
                ts_iso=pt_ts_iso,
            )
        )

    monthly: list[MonthlyReturnCell] = []
    for cell in row.get("monthly_returns") or []:
        if isinstance(cell, dict) and "year" in cell and "month" in cell:
            monthly.append(
                MonthlyReturnCell(
                    year=int(cell["year"]),
                    month=int(cell["month"]),
                    return_pct=float(cell.get("return_pct", 0.0)),
                )
            )

    trades: list[BacktestTradeItem] = []
    for idx, tr in enumerate(row.get("trades") or []):
        if not isinstance(tr, dict):
            continue
        side_raw = str(tr.get("side", "BUY")).upper()
        ts_ns_val = int(tr.get("ts_ns", 0))
        entry_sec = int(tr.get("entry_time", ts_ns_val // 1_000_000_000 if ts_ns_val else 0))
        trades.append(
            BacktestTradeItem(
                trade_id=str(
                    tr.get("trade_id")
                    or tr.get("client_order_id")
                    or f"tr_{idx}_{uuid.uuid4().hex[:6]}"
                ),
                symbol=str(tr.get("symbol") or row.get("symbol", "")),
                side="SELL" if side_raw in {"SELL", "SHORT"} else "BUY",
                entry_time=entry_sec,
                exit_time=int(tr["exit_time"]) if tr.get("exit_time") is not None else None,
                entry_ts_iso=str(tr.get("entry_ts_iso") or tr.get("ts_iso") or ""),
                exit_ts_iso=tr.get("exit_ts_iso"),
                entry_price=float(tr.get("entry_price", tr.get("price", 0.0))),
                exit_price=float(tr["exit_price"]) if tr.get("exit_price") is not None else None,
                qty=float(tr.get("qty", tr.get("quantity", 0.0))),
                pnl_usdt=float(tr.get("pnl_usdt", tr.get("realized_pnl_usdt", 0.0))),
                fee_usdt=float(tr.get("fee_usdt", tr.get("commission_usdt", 0.0))),
                reason=tr.get("reason") or tr.get("order_type"),
            )
        )

    markers: list[TradeMarker] = []
    for mk in row.get("markers") or row.get("trade_markers") or []:
        if not isinstance(mk, dict):
            continue
        side_raw = str(mk.get("side", "BUY")).upper()
        markers.append(
            TradeMarker(
                time=int(mk.get("time", 0)),
                side="SELL" if side_raw in {"SELL", "SHORT"} else "BUY",
                price=float(mk.get("price", 0.0)),
                qty=float(mk.get("qty", mk.get("quantity", 0.0))),
                text=str(mk.get("text", side_raw)),
                strategy_id=mk.get("strategy_id") or row.get("strategy_id"),
                ts_ns=str(mk["ts_ns"]) if mk.get("ts_ns") is not None else None,
                ts_iso=mk.get("ts_iso"),
            )
        )

    st_val = str(row.get("status", "COMPLETED")).upper()
    if st_val not in {"COMPLETED", "RUNNING", "FAILED"}:
        st_val = "COMPLETED"

    data_source = str(row.get("data_source") or cfg.get("data_source") or "catalog")
    raw_auto_synced = row.get("auto_synced")
    auto_synced = bool(
        raw_auto_synced if raw_auto_synced is not None else cfg.get("auto_synced", False)
    )

    return BacktestRunResultResponse(
        run_id=str(row["run_id"]),
        strategy_id=str(row["strategy_id"]),
        strategy_name=strategy_name or str(cfg.get("strategy_name") or row["strategy_id"]),
        symbol=str(row["symbol"]),
        interval=str(row["interval"]),
        status=st_val,  # type: ignore[arg-type]
        created_at=str(row["ts_iso"]),
        initial_capital_usdt=init_cap,
        metrics=metrics,
        stress_metrics=stress_metrics,
        equity_curve=equity_curve,
        monthly_returns=monthly,
        trades=trades,
        trade_markers=markers,
        data_source=data_source,
        auto_synced=auto_synced,
        error=row.get("error"),
        duration_secs=float(row.get("duration_secs", 0.0)),
        ts_ns=str(row["ts_ns"]),
        ts_iso=str(row["ts_iso"]),
    )


def _parse_iso_utc(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _dt_to_iso_z(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _dt_to_ns(dt: datetime) -> int:
    return int(dt.astimezone(UTC).timestamp() * _NANOS_PER_SEC)


def _resolve_backtest_window(
    payload: BacktestRunRequest,
) -> tuple[str | None, str | None, datetime, datetime, int, int | None, int | None]:
    """Resolve optional date filters and target auto-sync window for a backtest run."""
    now_utc = datetime.now(UTC)

    try:
        parsed_start = _parse_iso_utc(payload.start_date) if payload.start_date else None
        parsed_end = _parse_iso_utc(payload.end_date) if payload.end_date else None
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid ISO-8601 date parameter: {exc}",
        ) from exc

    if parsed_start is not None and parsed_end is not None:
        if parsed_start >= parsed_end:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="start_date must be earlier than end_date.",
            )
        sync_days = max(1, math.ceil((parsed_end - parsed_start).total_seconds() / 86400.0))
        return (
            payload.start_date,
            payload.end_date,
            parsed_start,
            parsed_end,
            sync_days,
            _dt_to_ns(parsed_start),
            _dt_to_ns(parsed_end),
        )

    if payload.lookback_days is not None:
        if parsed_end is not None:
            end_dt = parsed_end
            start_dt = end_dt - timedelta(days=payload.lookback_days)
            resolved_start = _dt_to_iso_z(start_dt)
            resolved_end = payload.end_date
        elif parsed_start is not None:
            start_dt = parsed_start
            end_dt = start_dt + timedelta(days=payload.lookback_days)
            resolved_start = payload.start_date
            resolved_end = _dt_to_iso_z(end_dt)
        else:
            end_dt = now_utc
            start_dt = end_dt - timedelta(days=payload.lookback_days)
            resolved_start = _dt_to_iso_z(start_dt)
            resolved_end = _dt_to_iso_z(end_dt)
        return (
            resolved_start,
            resolved_end,
            start_dt,
            end_dt,
            payload.lookback_days,
            _dt_to_ns(start_dt),
            _dt_to_ns(end_dt),
        )

    if parsed_start is not None:
        if parsed_start >= now_utc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="start_date must be in the past.",
            )
        sync_days = max(1, math.ceil((now_utc - parsed_start).total_seconds() / 86400.0))
        return (
            payload.start_date,
            None,
            parsed_start,
            now_utc,
            sync_days,
            _dt_to_ns(parsed_start),
            None,
        )

    if parsed_end is not None:
        start_dt = parsed_end - timedelta(days=payload.days)
        return (
            None,
            payload.end_date,
            start_dt,
            parsed_end,
            payload.days,
            None,
            _dt_to_ns(parsed_end),
        )

    # No explicit date window: keep full-catalog query semantics while preparing fallback days
    start_dt = now_utc - timedelta(days=payload.days)
    return None, None, start_dt, now_utc, payload.days, None, None


def _intervals_cover_window(
    intervals: list[tuple[int, int]],
    *,
    start_ns: int | None,
    end_ns: int | None,
    start_tolerance_ns: int,
    end_tolerance_ns: int,
) -> bool:
    if not intervals:
        return False
    if start_ns is None and end_ns is None:
        return True
    cat_start = int(intervals[0][0])
    cat_end = int(intervals[-1][1])
    if start_ns is not None and cat_start > start_ns + start_tolerance_ns:
        return False
    if end_ns is not None and cat_end < end_ns - end_tolerance_ns:
        return False
    if start_ns is not None and end_ns is not None:
        return any(int(s) <= end_ns and int(e) >= start_ns for s, e in intervals)
    return True


def _catalog_has_required_data(
    catalog_dir: Path,
    *,
    strategy_id: str,
    symbol: str,
    interval: str,
    start_ns: int | None,
    end_ns: int | None,
) -> bool:
    """Return True if ParquetDataCatalog already satisfies required streams & window."""
    if not catalog_dir.exists():
        return False
    try:
        catalog = ParquetDataCatalog(str(catalog_dir))
        step_ns = interval_to_ns(interval)
        bar_tol_ns = max(step_ns * 2, 2 * 3600 * _NANOS_PER_SEC)

        perp_bt = build_bar_type(symbol, interval, product=BinanceProductType.USD_M)
        perp_intervals = catalog.get_intervals(NautilusDataType.Bar, str(perp_bt))
        if not _intervals_cover_window(
            perp_intervals,
            start_ns=start_ns,
            end_ns=end_ns,
            start_tolerance_ns=bar_tol_ns,
            end_tolerance_ns=bar_tol_ns,
        ):
            return False

        if strategy_id == "funding_basis_carry":
            spot_bt = build_bar_type(symbol, interval, product=BinanceProductType.SPOT)
            spot_intervals = catalog.get_intervals(NautilusDataType.Bar, str(spot_bt))
            if not _intervals_cover_window(
                spot_intervals,
                start_ns=start_ns,
                end_ns=end_ns,
                start_tolerance_ns=bar_tol_ns,
                end_tolerance_ns=bar_tol_ns,
            ):
                return False

        perp_id = to_futures_instrument_id(symbol)
        funding_intervals = catalog.get_intervals(
            NautilusDataType.FundingRateUpdate,
            str(perp_id),
        )
        return _intervals_cover_window(
            funding_intervals,
            start_ns=start_ns,
            end_ns=end_ns,
            start_tolerance_ns=_FUNDING_TOLERANCE_NS,
            end_tolerance_ns=_FUNDING_TOLERANCE_NS,
        )
    except Exception:
        return False


def _catalog_has_bars_in_window(
    catalog_dir: Path,
    *,
    strategy_id: str,
    symbol: str,
    interval: str,
    start_ns: int | None,
    end_ns: int | None,
) -> bool:
    """Verify required bar datasets exist and overlap the requested window."""
    if not catalog_dir.exists():
        return False
    try:
        catalog = ParquetDataCatalog(str(catalog_dir))
        perp_bt = build_bar_type(symbol, interval, product=BinanceProductType.USD_M)
        if not catalog.query_bars(identifiers=[str(perp_bt)], start=start_ns, end=end_ns):
            return False
        if strategy_id == "funding_basis_carry":
            spot_bt = build_bar_type(symbol, interval, product=BinanceProductType.SPOT)
            if not catalog.query_bars(identifiers=[str(spot_bt)], start=start_ns, end=end_ns):
                return False
        return True
    except Exception:
        return False


async def _auto_sync_catalog_for_backtest(
    st: StudioAppState,
    *,
    catalog_dir: Path,
    strategy_id: str,
    symbol: str,
    interval: str,
    sync_start_dt: datetime,
    sync_end_dt: datetime,
    sync_days: int,
    query_start_ns: int | None,
    query_end_ns: int | None,
    use_demo_if_missing: bool,
) -> tuple[bool, str | None]:
    """Ensure required catalog bars & funding exist, syncing incrementally when missing/stale."""
    already_present = await asyncio.to_thread(
        _catalog_has_required_data,
        catalog_dir,
        strategy_id=strategy_id,
        symbol=symbol,
        interval=interval,
        start_ns=query_start_ns,
        end_ns=query_end_ns,
    )
    if already_present:
        return False, None

    need_spot = strategy_id == "funding_basis_carry"
    per_req_timeout = min(3.0, AUTO_SYNC_LIVE_TIMEOUT_SECS)
    etl = BinanceHistoricalETL(
        catalog_dir=catalog_dir,
        environment="LIVE",
        proxy_url=st.settings.proxy_url,
        timeout_secs=per_req_timeout,
        max_retries=0,
    )

    try:
        await asyncio.wait_for(
            etl.sync_symbol_bundle(
                symbol,
                interval,
                sync_start_dt,
                sync_end_dt,
                include_spot=need_spot,
                include_futures=True,
                include_funding=True,
            ),
            timeout=AUTO_SYNC_LIVE_TIMEOUT_SECS,
        )
        has_live_bars = await asyncio.to_thread(
            _catalog_has_bars_in_window,
            catalog_dir,
            strategy_id=strategy_id,
            symbol=symbol,
            interval=interval,
            start_ns=query_start_ns,
            end_ns=query_end_ns,
        )
        if has_live_bars:
            st.append_log(
                level="INFO",
                component="nt_studio.backtest",
                message=(
                    f"Auto-synced Binance catalog data for {symbol} "
                    f"({interval}, {sync_days}d, spot={need_spot})"
                ),
            )
            return True, "binance_live"
    except Exception as exc:
        st.append_log(
            level="WARN",
            component="nt_studio.backtest",
            message=(
                f"Auto-ETL live Binance sync failed ({type(exc).__name__}); "
                f"falling back to deterministic demo dataset for {symbol} ({interval})"
            ),
        )

    if not use_demo_if_missing:
        return False, None

    await asyncio.to_thread(
        generate_demo_binance_dataset,
        catalog_dir,
        [symbol],
        interval=interval,
        days=sync_days,
        start_time=sync_start_dt,
        include_spot=need_spot,
        include_futures=True,
        include_funding=True,
        overwrite=True,
    )
    st.append_log(
        level="INFO",
        component="nt_studio.backtest",
        message=(
            f"Auto-generated deterministic demo catalog dataset for {symbol} "
            f"({interval}, {sync_days}d, spot={need_spot})"
        ),
    )
    return True, "synthetic_demo"


@router.post("/run", response_model=BacktestRunResultResponse)
async def run_backtest(
    request: Request,
    payload: BacktestRunRequest,
) -> BacktestRunResultResponse:
    st = _state(request)
    spec = st.strategy_specs.get(payload.strategy_id)
    if spec is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown strategy_id: {payload.strategy_id}",
        )

    catalog_dir = st.settings.catalog_dir
    assert catalog_dir is not None
    sym = payload.symbol.strip().upper()
    run_id = f"bt_{uuid.uuid4().hex[:12]}"
    t0 = time.perf_counter()
    start_ns, _ = now_timestamps()

    (
        resolved_start_date,
        resolved_end_date,
        sync_start_dt,
        sync_end_dt,
        sync_days,
        query_start_ns,
        query_end_ns,
    ) = _resolve_backtest_window(payload)

    auto_synced = False
    sync_source: str | None = None
    if payload.auto_sync:
        auto_synced, sync_source = await _auto_sync_catalog_for_backtest(
            st,
            catalog_dir=catalog_dir,
            strategy_id=payload.strategy_id,
            symbol=sym,
            interval=payload.interval,
            sync_start_dt=sync_start_dt,
            sync_end_dt=sync_end_dt,
            sync_days=sync_days,
            query_start_ns=query_start_ns,
            query_end_ns=query_end_ns,
            use_demo_if_missing=payload.use_demo_if_missing,
        )

    merged_params = {
        **(st.strategy_runtime.get(payload.strategy_id, {}).get("params") or {}),
        **(payload.params or {}),
    }

    engine_req = EngineBacktestRequest(
        run_id=run_id,
        strategy_id=payload.strategy_id,  # type: ignore[arg-type]
        symbol=sym,
        interval=payload.interval,
        start_time=resolved_start_date,
        end_time=resolved_end_date,
        initial_capital_usdt=Decimal(str(payload.initial_capital_usdt)),
        leverage=Decimal(str(payload.leverage)),
        futures_maker_fee_bps=Decimal(str(payload.maker_fee_bps)),
        futures_taker_fee_bps=Decimal(str(payload.taker_fee_bps)),
        slippage_bps=Decimal(str(payload.slippage_bps)),
        params=merged_params,
        catalog_dir=str(catalog_dir),
        use_synthetic_if_missing=payload.use_demo_if_missing,
        run_stress_test=payload.run_stress_test,
    )

    runner = BacktestRunner()
    report = await runner.run_async(engine_req)
    elapsed = round(time.perf_counter() - t0, 3)

    resolved_data_source = (
        sync_source
        if auto_synced and sync_source is not None and report.data_source == "catalog"
        else report.data_source
    )

    saved = await st.db.save_backtest_run(
        run_id=run_id,
        strategy_id=payload.strategy_id,
        symbol=sym,
        interval=payload.interval,
        status=report.status,
        config={
            **payload.model_dump(mode="json"),
            "start_date": resolved_start_date,
            "end_date": resolved_end_date,
            "strategy_name": spec["name_zh"],
            "data_source": resolved_data_source,
            "auto_synced": auto_synced,
        },
        metrics=report.metrics.model_dump(mode="json"),
        result={
            "equity_curve": [pt.model_dump(mode="json") for pt in report.equity_curve],
            "monthly_returns": [m.model_dump(mode="json") for m in report.monthly_returns],
            "trades": [tr.model_dump(mode="json") for tr in report.trades],
            "markers": [mk.model_dump(mode="json") for mk in report.trade_markers],
            "stress_test": (
                report.stress_test.model_dump(mode="json")
                if report.stress_test is not None
                else None
            ),
            "data_source": resolved_data_source,
            "auto_synced": auto_synced,
        },
        error=report.error,
        duration_secs=elapsed,
        ts_ns=start_ns,
    )

    await st.db.record_audit_log(
        action="BACKTEST_RUN",
        target=run_id,
        level="INFO" if report.status == "COMPLETED" else "ERROR",
        details={
            "strategy_id": payload.strategy_id,
            "symbol": sym,
            "interval": payload.interval,
            "lookback_days": payload.lookback_days,
            "auto_synced": auto_synced,
            "data_source": resolved_data_source,
            "status": report.status,
            "duration_secs": elapsed,
            "total_trades": report.metrics.total_trades,
        },
    )
    st.append_log(
        level="INFO" if report.status == "COMPLETED" else "ERROR",
        component="nt_studio.backtest",
        message=(
            f"Backtest {run_id} ({payload.strategy_id}/{sym}) {report.status} "
            f"in {elapsed:.2f}s (source={resolved_data_source}, "
            f"auto_synced={auto_synced}, trades={report.metrics.total_trades})"
        ),
    )
    return _format_backtest_result(saved, strategy_name=spec["name_zh"])


@router.get("/runs", response_model=list[BacktestRunResultResponse])
async def list_backtest_runs(request: Request) -> list[BacktestRunResultResponse]:
    st = _state(request)
    rows = await st.db.list_backtest_runs(limit=50)
    out: list[BacktestRunResultResponse] = []
    for r in rows:
        spec = st.strategy_specs.get(r["strategy_id"], {})
        out.append(_format_backtest_result(r, strategy_name=str(spec.get("name_zh", ""))))
    return out


@router.get("/runs/{run_id}", response_model=BacktestRunResultResponse)
async def get_backtest_run(request: Request, run_id: str) -> BacktestRunResultResponse:
    st = _state(request)
    row = await st.db.get_backtest_run(run_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown backtest run_id: {run_id}",
        )
    spec = st.strategy_specs.get(row["strategy_id"], {})
    return _format_backtest_result(row, strategy_name=str(spec.get("name_zh", "")))
