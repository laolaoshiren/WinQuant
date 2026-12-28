"""Strategy lifecycle management & schema-validated parameter editing routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

from nt_studio.api.db import now_timestamps
from nt_studio.api.schemas import (
    StrategyActionResponse,
    StrategyInfo,
    StrategyMarketExitRequest,
    StrategyParamsUpdateRequest,
    StrategyPauseRequest,
)
from nt_studio.api.state import StudioAppState

router = APIRouter(prefix="/strategies", tags=["strategies"])


def _state(request: Request) -> StudioAppState:
    return request.app.state.studio


def _require_strategy(
    st: StudioAppState,
    strategy_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    spec = st.strategy_specs.get(strategy_id)
    rt = st.strategy_runtime.get(strategy_id)
    if spec is None or rt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown strategy_id: {strategy_id}",
        )
    return spec, rt


def _validate_and_coerce_params(
    strategy_id: str,
    spec: dict[str, Any],
    existing: dict[str, Any],
    incoming: dict[str, Any],
) -> dict[str, Any]:
    merged = {**existing, **incoming}
    try:
        from nt_studio.strategies.registry import validate_strategy_params

        return validate_strategy_params(strategy_id, merged)
    except KeyError:
        pass
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    schema_by_name = {p["name"]: p for p in spec.get("param_schema", [])}
    out = dict(existing)

    for key, raw_val in incoming.items():
        if key not in schema_by_name:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown strategy parameter: {key}",
            )
        p = schema_by_name[key]
        ptype = p.get("type", "number")
        try:
            if ptype == "boolean":
                if isinstance(raw_val, bool):
                    val: Any = raw_val
                elif isinstance(raw_val, str) and raw_val.lower() in {"true", "false"}:
                    val = raw_val.lower() == "true"
                else:
                    raise ValueError("expected boolean")
            elif ptype == "integer":
                if isinstance(raw_val, bool):
                    raise ValueError("expected integer")
                val = int(raw_val)
            elif ptype == "number":
                if isinstance(raw_val, bool):
                    raise ValueError("expected number")
                val = float(raw_val)
            elif ptype == "select":
                val = str(raw_val)
                opts = p.get("options") or []
                if opts and val not in opts:
                    raise ValueError(f"must be one of {opts}")
            else:
                val = str(raw_val)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid value for parameter '{key}': {exc}",
            ) from exc

        if ptype in {"integer", "number"}:
            pmin = p.get("min")
            pmax = p.get("max")
            if pmin is not None and val < pmin:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Parameter '{key}' must be >= {pmin} (got {val})",
                )
            if pmax is not None and val > pmax:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Parameter '{key}' must be <= {pmax} (got {val})",
                )
        out[key] = val

    return out


@router.get("", response_model=list[StrategyInfo])
async def list_strategies(request: Request) -> list[StrategyInfo]:
    return _state(request).list_strategies()


@router.post("/{strategy_id}/start", response_model=StrategyActionResponse)
async def start_strategy(request: Request, strategy_id: str) -> StrategyActionResponse:
    st = _state(request)
    spec, rt = _require_strategy(st, strategy_id)

    if st.risk_halted:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot start strategy while Risk Guard is HALTED. Resume risk guard first.",
        )

    persisted = await st.db.upsert_strategy_config(
        strategy_id=strategy_id,
        class_name=spec["class_name"],
        display_name=spec["name_zh"],
        params=rt["params"],
        status="RUNNING",
        enabled=True,
        entries_paused=False,
    )
    rt["status"] = "RUNNING"
    rt["entries_paused"] = False
    rt["updated_ts_ns"] = persisted["updated_ts_ns"]
    rt["updated_ts_iso"] = persisted["updated_ts_iso"]

    st.dispatch_controller_command(
        "START_STRATEGY",
        {"strategy_id": strategy_id, "params": rt["params"]},
    )
    await st.db.record_audit_log(
        action="STRATEGY_START",
        target=strategy_id,
        details={"params": rt["params"]},
    )
    st.append_log(
        level="INFO",
        component=f"nt_studio.strategy.{strategy_id}",
        message=f"Strategy '{strategy_id}' started",
    )

    info = st.get_strategy(strategy_id)
    assert info is not None
    st.ws_hub.publish_delta(
        {
            "system": st.get_system_status().model_dump(mode="json"),
            "strategies": [s.model_dump(mode="json") for s in st.list_strategies()],
        }
    )
    ts_ns, ts_iso = now_timestamps()
    return StrategyActionResponse(
        ok=True,
        message=f"Strategy {strategy_id} started",
        strategy=info,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


@router.post("/{strategy_id}/stop", response_model=StrategyActionResponse)
async def stop_strategy(request: Request, strategy_id: str) -> StrategyActionResponse:
    st = _state(request)
    spec, rt = _require_strategy(st, strategy_id)

    persisted = await st.db.upsert_strategy_config(
        strategy_id=strategy_id,
        class_name=spec["class_name"],
        display_name=spec["name_zh"],
        params=rt["params"],
        status="STOPPED",
        enabled=False,
    )
    rt["status"] = "STOPPED"
    rt["updated_ts_ns"] = persisted["updated_ts_ns"]
    rt["updated_ts_iso"] = persisted["updated_ts_iso"]

    st.dispatch_controller_command("STOP_STRATEGY", {"strategy_id": strategy_id})
    await st.db.record_audit_log(action="STRATEGY_STOP", target=strategy_id)
    st.append_log(
        level="INFO",
        component=f"nt_studio.strategy.{strategy_id}",
        message=f"Strategy '{strategy_id}' stopped",
    )

    info = st.get_strategy(strategy_id)
    assert info is not None
    st.ws_hub.publish_delta(
        {
            "system": st.get_system_status().model_dump(mode="json"),
            "strategies": [s.model_dump(mode="json") for s in st.list_strategies()],
        }
    )
    ts_ns, ts_iso = now_timestamps()
    return StrategyActionResponse(
        ok=True,
        message=f"Strategy {strategy_id} stopped",
        strategy=info,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


@router.post("/{strategy_id}/pause-entries", response_model=StrategyActionResponse)
async def pause_strategy_entries(
    request: Request,
    strategy_id: str,
    payload: StrategyPauseRequest | None = None,
) -> StrategyActionResponse:
    st = _state(request)
    spec, rt = _require_strategy(st, strategy_id)
    paused = payload.paused if payload is not None else True

    new_status = "PAUSED" if (paused and rt.get("status") == "RUNNING") else (
        "RUNNING" if (not paused and rt.get("status") == "PAUSED") else rt.get("status", "STOPPED")
    )
    persisted = await st.db.upsert_strategy_config(
        strategy_id=strategy_id,
        class_name=spec["class_name"],
        display_name=spec["name_zh"],
        params=rt["params"],
        status=new_status,
        entries_paused=paused,
    )
    rt["status"] = new_status
    rt["entries_paused"] = paused
    rt["updated_ts_ns"] = persisted["updated_ts_ns"]
    rt["updated_ts_iso"] = persisted["updated_ts_iso"]

    st.dispatch_controller_command(
        "PAUSE_ENTRIES",
        {"strategy_id": strategy_id, "paused": paused},
    )
    await st.db.record_audit_log(
        action="STRATEGY_PAUSE_ENTRIES",
        target=strategy_id,
        details={"paused": paused},
    )

    info = st.get_strategy(strategy_id)
    assert info is not None
    st.ws_hub.publish_slice("strategies", [s.model_dump(mode="json") for s in st.list_strategies()])
    ts_ns, ts_iso = now_timestamps()
    return StrategyActionResponse(
        ok=True,
        message=f"Strategy {strategy_id} entries {'paused' if paused else 'resumed'}",
        strategy=info,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


@router.post("/{strategy_id}/market-exit", response_model=StrategyActionResponse)
async def market_exit_strategy(
    request: Request,
    strategy_id: str,
    payload: StrategyMarketExitRequest | None = None,
) -> StrategyActionResponse:
    st = _state(request)
    spec, rt = _require_strategy(st, strategy_id)
    reason = payload.reason if payload is not None else "Operator market exit"

    persisted = await st.db.upsert_strategy_config(
        strategy_id=strategy_id,
        class_name=spec["class_name"],
        display_name=spec["name_zh"],
        params=rt["params"],
        status="STOPPED",
        enabled=False,
        entries_paused=True,
    )
    rt["status"] = "STOPPED"
    rt["entries_paused"] = True
    rt["updated_ts_ns"] = persisted["updated_ts_ns"]
    rt["updated_ts_iso"] = persisted["updated_ts_iso"]

    st.dispatch_controller_command(
        "MARKET_EXIT",
        {"strategy_id": strategy_id, "reason": reason},
    )
    await st.db.record_audit_log(
        action="STRATEGY_MARKET_EXIT",
        target=strategy_id,
        level="WARNING",
        details={"reason": reason},
    )
    st.append_log(
        level="WARN",
        component=f"nt_studio.strategy.{strategy_id}",
        message=f"Market exit dispatched for '{strategy_id}': {reason}",
    )

    info = st.get_strategy(strategy_id)
    assert info is not None
    st.ws_hub.publish_delta(
        {
            "system": st.get_system_status().model_dump(mode="json"),
            "strategies": [s.model_dump(mode="json") for s in st.list_strategies()],
        }
    )
    ts_ns, ts_iso = now_timestamps()
    return StrategyActionResponse(
        ok=True,
        message=f"Market exit executed for {strategy_id}",
        strategy=info,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


@router.put("/{strategy_id}/params", response_model=StrategyActionResponse)
async def update_strategy_params(
    request: Request,
    strategy_id: str,
    payload: StrategyParamsUpdateRequest,
) -> StrategyActionResponse:
    st = _state(request)
    spec, rt = _require_strategy(st, strategy_id)
    validated = _validate_and_coerce_params(strategy_id, spec, rt["params"], payload.params)

    persisted = await st.db.upsert_strategy_config(
        strategy_id=strategy_id,
        class_name=spec["class_name"],
        display_name=spec["name_zh"],
        params=validated,
    )
    rt["params"] = persisted["params"]
    rt["updated_ts_ns"] = persisted["updated_ts_ns"]
    rt["updated_ts_iso"] = persisted["updated_ts_iso"]

    # Hot-apply updated params if strategy is currently running
    if rt.get("status") == "RUNNING":
        st.dispatch_controller_command(
            "UPDATE_STRATEGY_PARAMS",
            {"strategy_id": strategy_id, "params": validated},
        )

    await st.db.record_audit_log(
        action="STRATEGY_UPDATE_PARAMS",
        target=strategy_id,
        details={"params": validated},
    )

    info = st.get_strategy(strategy_id)
    assert info is not None
    st.ws_hub.publish_slice("strategies", [s.model_dump(mode="json") for s in st.list_strategies()])
    ts_ns, ts_iso = now_timestamps()
    return StrategyActionResponse(
        ok=True,
        message=f"Parameters updated for {strategy_id}",
        strategy=info,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )
