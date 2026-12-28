"""System status, engine lifecycle, emergency kill-switch, and dashboard summary routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from nt_studio.api.db import now_timestamps
from nt_studio.api.schemas import (
    DashboardSummaryResponse,
    EngineActionResponse,
    EngineStartRequest,
    EngineStopRequest,
    EnvironmentSelectRequest,
    KillSwitchRequest,
    KillSwitchResponse,
    RiskResumeRequest,
    RiskResumeResponse,
    SystemStatusResponse,
)
from nt_studio.api.state import StudioAppState

router = APIRouter(tags=["system"])


def _state(request: Request) -> StudioAppState:
    return request.app.state.studio


@router.get("/system/status", response_model=SystemStatusResponse)
async def get_system_status(request: Request) -> SystemStatusResponse:
    return _state(request).get_system_status()


@router.post("/system/environment", response_model=SystemStatusResponse)
async def select_environment(
    request: Request,
    payload: EnvironmentSelectRequest,
) -> SystemStatusResponse:
    st = _state(request)
    current_state = st.get_system_status().engine_state
    if st.engine_state in {"RUNNING", "STARTING"} or current_state in {"RUNNING", "STARTING"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Stop the running engine before switching trading environment.",
        )

    previous_env = st.environment
    st.environment = payload.environment
    if st.telemetry_bridge is not None:
        st.telemetry_bridge.update_system({"environment": payload.environment})

    await st.db.record_audit_log(
        action="ENVIRONMENT_SELECT",
        target="system",
        details={
            "previous_environment": previous_env,
            "environment": payload.environment,
            "engine_state": st.engine_state,
        },
    )
    sys_status = st.get_system_status()
    st.append_log(
        level="INFO",
        component="nt_studio.system",
        message=(
            f"Trading environment switched from {previous_env} to "
            f"{payload.environment} (engine_state={sys_status.engine_state})"
        ),
    )
    st.ws_hub.publish_slice("system", sys_status.model_dump(mode="json"))
    return sys_status


@router.post("/system/engine/start", response_model=EngineActionResponse)
async def start_engine(
    request: Request,
    payload: EngineStartRequest | None = None,
) -> EngineActionResponse:
    st = _state(request)
    req = payload or EngineStartRequest(environment=st.environment, symbols=st.symbols)

    if req.environment == "LIVE":
        if not req.confirm_live:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Starting LIVE engine requires confirm_live=true.",
            )
        creds = st.vault.load_binance_credentials(environment="LIVE")
        if creds is None or not creds.is_configured:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "LIVE Binance API credentials must be configured "
                    "before starting LIVE engine."
                ),
            )

    ok, message = await st.start_engine(environment=req.environment, symbols=req.symbols)
    if not ok:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=message)

    sys_status = st.get_system_status()
    ts_ns, ts_iso = now_timestamps()
    return EngineActionResponse(
        ok=True,
        message=message,
        status=sys_status,
        engine_state=sys_status.engine_state,
        environment=sys_status.environment,
        symbols=sys_status.symbols,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


@router.post("/system/engine/stop", response_model=EngineActionResponse)
async def stop_engine(
    request: Request,
    payload: EngineStopRequest | None = None,
) -> EngineActionResponse:
    st = _state(request)
    req = payload or EngineStopRequest()
    ok, message = await st.stop_engine(market_exit_all=req.market_exit_all)
    sys_status = st.get_system_status()
    ts_ns, ts_iso = now_timestamps()
    return EngineActionResponse(
        ok=ok,
        message=message,
        status=sys_status,
        engine_state=sys_status.engine_state,
        environment=sys_status.environment,
        symbols=sys_status.symbols,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


@router.post("/system/kill-switch", response_model=KillSwitchResponse)
async def trigger_kill_switch(
    request: Request,
    payload: KillSwitchRequest,
) -> KillSwitchResponse:
    if payload.confirm_phrase != "KILL":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='Invalid confirm_phrase: must be exact uppercase "KILL".',
        )

    st = _state(request)
    event = await st.trigger_kill_switch(
        reason=payload.reason,
        market_exit_all=payload.market_exit_all,
    )
    sys_status = st.get_system_status()
    ts_ns, ts_iso = now_timestamps()
    return KillSwitchResponse(
        ok=True,
        message=f"Kill switch engaged: {payload.reason}",
        status=sys_status,
        risk_halted=True,
        kill_switch_reason=payload.reason,
        market_exit_all=payload.market_exit_all,
        event_id=event["event_id"],
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


@router.post("/system/risk/resume", response_model=RiskResumeResponse)
async def resume_risk(
    request: Request,
    payload: RiskResumeRequest,
) -> RiskResumeResponse:
    if payload.confirm_phrase != "RESUME":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='Invalid confirm_phrase: must be exact uppercase "RESUME".',
        )

    st = _state(request)
    await st.resume_risk(reason=payload.reason)
    sys_status = st.get_system_status()
    ts_ns, ts_iso = now_timestamps()
    return RiskResumeResponse(
        ok=True,
        message="Risk guard resumed cleanly",
        status=sys_status,
        risk_halted=False,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


@router.get("/dashboard/summary", response_model=DashboardSummaryResponse)
async def get_dashboard_summary(request: Request) -> DashboardSummaryResponse:
    return await _state(request).get_dashboard_summary()
