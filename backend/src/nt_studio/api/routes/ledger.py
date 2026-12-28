"""Ledger routes for positions, orders, fills, and funding with CSV/JSON export support."""

from __future__ import annotations

import csv
import io
from typing import Any, Literal

import orjson
from fastapi import APIRouter, Query, Request, Response

from nt_studio.api.schemas import FillRow, FundingRow, OrderRow, PositionRow
from nt_studio.api.state import StudioAppState

router = APIRouter(prefix="/ledger", tags=["ledger"])

ExportFormat = Literal["csv", "json"]


def _state(request: Request) -> StudioAppState:
    return request.app.state.studio


def _build_export_response(
    rows: list[dict[str, Any]],
    *,
    export: ExportFormat,
    filename_stem: str,
    fieldnames: list[str],
) -> Response:
    if export == "json":
        body = orjson.dumps(rows, option=orjson.OPT_INDENT_2)
        return Response(
            content=body,
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{filename_stem}.json"',
            },
        )

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return Response(
        content=buf.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename_stem}.csv"',
        },
    )


@router.get("/positions", response_model=list[PositionRow])
async def list_positions(
    request: Request,
    symbol: str | None = Query(default=None),
    strategy_id: str | None = Query(default=None),
    export: ExportFormat | None = Query(default=None),
) -> list[PositionRow] | Response:
    st = _state(request)
    rows = st.get_positions(symbol=symbol, strategy_id=strategy_id)
    if export is not None:
        dicts = [r.model_dump(mode="json") for r in rows]
        return _build_export_response(
            dicts,
            export=export,
            filename_stem="studio_positions",
            fieldnames=list(PositionRow.model_fields.keys()),
        )
    return rows


@router.get("/orders", response_model=list[OrderRow])
async def list_orders(
    request: Request,
    symbol: str | None = Query(default=None),
    strategy_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=5000),
    export: ExportFormat | None = Query(default=None),
) -> list[OrderRow] | Response:
    st = _state(request)
    rows = await st.get_orders(
        symbol=symbol,
        strategy_id=strategy_id,
        status=status,
        limit=limit,
    )
    if export is not None:
        dicts = [r.model_dump(mode="json") for r in rows]
        return _build_export_response(
            dicts,
            export=export,
            filename_stem="studio_orders",
            fieldnames=list(OrderRow.model_fields.keys()),
        )
    return rows


@router.get("/fills", response_model=list[FillRow])
async def list_fills(
    request: Request,
    symbol: str | None = Query(default=None),
    strategy_id: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=5000),
    export: ExportFormat | None = Query(default=None),
) -> list[FillRow] | Response:
    st = _state(request)
    rows = await st.get_fills(symbol=symbol, strategy_id=strategy_id, limit=limit)
    if export is not None:
        dicts = [r.model_dump(mode="json") for r in rows]
        return _build_export_response(
            dicts,
            export=export,
            filename_stem="studio_fills",
            fieldnames=list(FillRow.model_fields.keys()),
        )
    return rows


@router.get("/funding", response_model=list[FundingRow])
async def list_funding(
    request: Request,
    symbol: str | None = Query(default=None),
    strategy_id: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=5000),
    export: ExportFormat | None = Query(default=None),
) -> list[FundingRow] | Response:
    st = _state(request)
    rows = await st.get_funding(symbol=symbol, strategy_id=strategy_id, limit=limit)
    if export is not None:
        dicts = [r.model_dump(mode="json") for r in rows]
        return _build_export_response(
            dicts,
            export=export,
            filename_stem="studio_funding",
            fieldnames=list(FundingRow.model_fields.keys()),
        )
    return rows
