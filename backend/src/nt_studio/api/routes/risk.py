"""Portfolio risk guardrail configuration and chronological risk event routes."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from nt_studio.api.db import now_timestamps
from nt_studio.api.schemas import (
    RiskConfigPayload,
    RiskConfigResponse,
    RiskEventItem,
)
from nt_studio.api.state import StudioAppState

router = APIRouter(prefix="/risk", tags=["risk"])


def _state(request: Request) -> StudioAppState:
    return request.app.state.studio


@router.get("/config", response_model=RiskConfigResponse)
async def get_risk_config(request: Request) -> RiskConfigResponse:
    st = _state(request)
    util = await st.compute_risk_utilization()
    ts_ns, ts_iso = now_timestamps()
    return RiskConfigResponse(
        config=st.risk_config,
        utilization=util,
        risk_halted=st.risk_halted,
        kill_switch_reason=st.kill_switch_reason,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


@router.put("/config", response_model=RiskConfigResponse)
async def update_risk_config(
    request: Request,
    payload: RiskConfigPayload,
) -> RiskConfigResponse:
    st = _state(request)
    st.risk_config = payload
    dumped = payload.model_dump(mode="json")

    await st.db.save_risk_config(config=dumped)
    await st.db.record_audit_log(
        action="RISK_CONFIG_UPDATE",
        target="risk_guard",
        details=dumped,
    )
    event = await st.db.record_risk_event(
        rule="CONFIG_UPDATED",
        severity="INFO",
        action="LOG",
        message=(
            f"Risk guardrails updated (max_dd={payload.max_drawdown_pct}%, "
            f"daily_loss=${payload.daily_loss_limit_usdt}, max_lev={payload.max_leverage}x)"
        ),
        details=dumped,
    )

    st.dispatch_controller_command("UPDATE_RISK_CONFIG", dumped)
    st.append_log(
        level="INFO",
        component="nt_studio.risk",
        message=event["message"],
    )

    util = await st.compute_risk_utilization()
    ts_ns, ts_iso = now_timestamps()
    resp = RiskConfigResponse(
        config=st.risk_config,
        utilization=util,
        risk_halted=st.risk_halted,
        kill_switch_reason=st.kill_switch_reason,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )
    st.ws_hub.publish_delta(
        {
            "risk_events": [
                RiskEventItem(
                    event_id=event["event_id"],
                    ts_ns=str(event["ts_ns"]),
                    ts_iso=event["ts_iso"],
                    rule=event["rule"],
                    severity="INFO",
                    action="LOG",
                    message=event["message"],
                    details=event["details"],
                ).model_dump(mode="json")
            ]
        }
    )
    return resp


@router.get("/events", response_model=list[RiskEventItem])
async def list_risk_events(
    request: Request,
    limit: int = Query(default=100, ge=1, le=1000),
    severity: str | None = Query(default=None),
) -> list[RiskEventItem]:
    st = _state(request)
    rows = await st.db.list_risk_events(limit=limit, severity=severity)
    out: list[RiskEventItem] = []
    for r in rows:
        sev = str(r.get("severity", "INFO")).upper()
        if sev == "WARNING":
            sev = "WARN"
        if sev not in {"INFO", "WARN", "CRITICAL"}:
            sev = "INFO"

        act = str(r.get("action", "LOG")).upper()
        if act not in {"LOG", "WARN", "PAUSE_ENTRIES", "KILL_ALL", "RESUME"}:
            act = "LOG"

        out.append(
            RiskEventItem(
                event_id=str(r["event_id"]),
                ts_ns=str(r["ts_ns"]),
                ts_iso=str(r["ts_iso"]),
                rule=str(r["rule"]),
                severity=sev,  # type: ignore[arg-type]
                action=act,  # type: ignore[arg-type]
                message=str(r["message"]),
                details=r.get("details") if isinstance(r.get("details"), dict) else {},
            )
        )
    return out
