"""Operations routes: encrypted credentials, alert channels, logs, and upstream contract checks."""

from __future__ import annotations

import asyncio
import re
import sys
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Query, Request

from nt_studio.api.db import now_timestamps
from nt_studio.api.schemas import (
    AlertConfigResponse,
    AlertConfigUpdateRequest,
    AlertTestResponse,
    ConnectionTestResponse,
    CredentialsTestRequest,
    CredentialsUpdateRequest,
    LogEntryResponse,
    MaskedCredentialsResponse,
    UpstreamContractTestItem,
    UpstreamStatusResponse,
)
from nt_studio.api.state import StudioAppState
from nt_studio.binance.clients import test_binance_connection
from nt_studio.compat.capabilities import probe_upstream_capabilities
from nt_studio.config.vault import AlertConfig as VaultAlertConfig

router = APIRouter(prefix="/ops", tags=["ops"])

_PYTEST_LINE_RE = re.compile(
    r"^(?P<node>tests/[^\s]+::[^\s]+)\s+(?P<status>PASSED|FAILED|SKIPPED|ERROR)\b"
)


def _state(request: Request) -> StudioAppState:
    return request.app.state.studio


def _backend_root() -> Path:
    # studio/backend/src/nt_studio/api/routes/ops.py -> studio/backend
    resolved = Path(__file__).resolve()
    for parent in resolved.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "tests").is_dir():
            return parent
    return Path.cwd()


def _format_masked_credentials(raw: dict[str, Any]) -> MaskedCredentialsResponse:
    ts_ns, ts_iso = now_timestamps()
    env = str(raw.get("environment") or "SANDBOX").upper()
    if env not in {"SANDBOX", "TESTNET", "DEMO", "LIVE"}:
        env = "SANDBOX"
    return MaskedCredentialsResponse(
        configured=bool(raw.get("configured", False)),
        environment=env,  # type: ignore[arg-type]
        api_key_masked=str(raw.get("api_key_masked") or ""),
        has_api_secret=bool(raw.get("has_api_secret", False)),
        proxy_url=str(raw.get("proxy_url") or ""),
        sbe_enabled=bool(raw.get("use_sbe", False)),
        updated_at=raw.get("updated_at"),
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


def _format_masked_alerts(raw: dict[str, Any]) -> AlertConfigResponse:
    ts_ns, ts_iso = now_timestamps()
    any_channel = bool(
        raw.get("telegram_enabled") or raw.get("feishu_enabled") or raw.get("webhook_enabled")
    )
    return AlertConfigResponse(
        enabled=any_channel,
        cooldown_secs=int(raw.get("cooldown_secs", 60)),
        telegram_enabled=bool(raw.get("telegram_enabled", False)),
        telegram_bot_token_masked=str(raw.get("telegram_bot_token_masked") or ""),
        telegram_chat_id=str(raw.get("telegram_chat_id") or ""),
        feishu_enabled=bool(raw.get("feishu_enabled", False)),
        feishu_webhook_url=str(raw.get("feishu_webhook_url") or ""),
        feishu_has_secret=bool(raw.get("has_feishu_secret", False)),
        webhook_enabled=bool(raw.get("webhook_enabled", False)),
        webhook_url=str(raw.get("webhook_url") or ""),
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


# ----------------------------------------------------------------------
# Credentials (encrypted via Fernet SecretsVault; masked responses only)
# ----------------------------------------------------------------------
@router.get("/credentials", response_model=MaskedCredentialsResponse)
async def get_credentials(request: Request) -> MaskedCredentialsResponse:
    st = _state(request)
    raw = st.vault.get_masked_credentials()
    return _format_masked_credentials(raw)


@router.put("/credentials", response_model=MaskedCredentialsResponse)
async def update_credentials(
    request: Request,
    payload: CredentialsUpdateRequest,
) -> MaskedCredentialsResponse:
    st = _state(request)
    existing = st.vault.load_binance_credentials(environment=payload.environment)

    api_key = (
        payload.api_key.strip()
        if payload.api_key is not None and payload.api_key.strip()
        else (existing.api_key if existing is not None else "")
    )
    api_secret = (
        payload.api_secret.strip()
        if payload.api_secret is not None and payload.api_secret.strip()
        else (existing.api_secret if existing is not None else "")
    )
    proxy_url = (
        payload.proxy_url.strip() or None
        if payload.proxy_url is not None
        else (existing.proxy_url if existing is not None else st.settings.proxy_url)
    )
    use_sbe = (
        bool(payload.sbe_enabled)
        if payload.sbe_enabled is not None
        else (existing.use_sbe if existing is not None else False)
    )

    masked = st.vault.save_binance_credentials(
        api_key=api_key,
        api_secret=api_secret,
        environment=payload.environment,
        use_sbe=use_sbe,
        proxy_url=proxy_url,
    )
    await st.db.record_audit_log(
        action="CREDENTIALS_UPDATE",
        target="binance_vault",
        details={
            "environment": payload.environment,
            "configured": masked.get("configured", False),
            "use_sbe": use_sbe,
            "has_proxy": bool(proxy_url),
        },
    )
    st.append_log(
        level="INFO",
        component="nt_studio.ops",
        message=f"Updated encrypted Binance credentials for {payload.environment}",
    )
    return _format_masked_credentials(masked)


@router.post("/credentials/test", response_model=ConnectionTestResponse)
async def test_credentials(
    request: Request,
    payload: CredentialsTestRequest | None = None,
) -> ConnectionTestResponse:
    st = _state(request)
    req = payload or CredentialsTestRequest()
    stored = st.vault.load_binance_credentials(environment=req.environment)

    env = req.environment or (stored.environment if stored is not None else st.environment)
    api_key = (
        req.api_key.strip()
        if req.api_key is not None and req.api_key.strip()
        else (stored.api_key if stored is not None else None)
    )
    api_secret = (
        req.api_secret.strip()
        if req.api_secret is not None and req.api_secret.strip()
        else (stored.api_secret if stored is not None else None)
    )
    proxy_url = (
        req.proxy_url.strip() or None
        if req.proxy_url is not None
        else (stored.proxy_url if stored is not None else st.settings.proxy_url)
    )

    result = await test_binance_connection(
        api_key=api_key,
        api_secret=api_secret,
        environment=env,
        proxy_url=proxy_url,
        timeout_secs=5.0,
    )

    if result.get("rtt_ms") is not None:
        st.binance_rtt_ms = float(result["rtt_ms"])

    await st.db.record_audit_log(
        action="CREDENTIALS_TEST",
        target="binance_vault",
        level="WARNING" if result.get("withdraw_permission_warning") else "INFO",
        details={
            "environment": env,
            "reachable": result.get("reachable", False),
            "rtt_ms": result.get("rtt_ms"),
            "withdraw_permission_warning": result.get("withdraw_permission_warning", False),
        },
    )

    ts_ns, ts_iso = now_timestamps()
    return ConnectionTestResponse(
        reachable=bool(result.get("reachable", False)),
        rtt_ms=result.get("rtt_ms"),
        spot_ok=bool(result.get("spot_ok", False)),
        futures_ok=bool(result.get("futures_ok", False)),
        withdraw_permission_warning=bool(result.get("withdraw_permission_warning", False)),
        permissions=list(result.get("permissions") or []),
        error=result.get("error"),
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


# ----------------------------------------------------------------------
# Multi-channel Alert Configuration & Test
# ----------------------------------------------------------------------
@router.get("/alerts", response_model=AlertConfigResponse)
async def get_alerts(request: Request) -> AlertConfigResponse:
    st = _state(request)
    return _format_masked_alerts(st.vault.get_masked_alert_config())


@router.put("/alerts", response_model=AlertConfigResponse)
async def update_alerts(
    request: Request,
    payload: AlertConfigUpdateRequest,
) -> AlertConfigResponse:
    st = _state(request)
    existing = st.vault.load_alert_config()

    tg_token = (
        payload.telegram_bot_token.strip()
        if payload.telegram_bot_token is not None and payload.telegram_bot_token.strip()
        else existing.telegram_bot_token
    )
    feishu_sec = (
        payload.feishu_secret.strip()
        if payload.feishu_secret is not None and payload.feishu_secret.strip()
        else existing.feishu_secret
    )
    wh_sec = (
        payload.webhook_secret.strip()
        if payload.webhook_secret is not None and payload.webhook_secret.strip()
        else existing.webhook_secret
    )

    saved_cfg = VaultAlertConfig(
        telegram_enabled=payload.telegram_enabled if payload.enabled else False,
        telegram_bot_token=tg_token,
        telegram_chat_id=payload.telegram_chat_id.strip(),
        feishu_enabled=payload.feishu_enabled if payload.enabled else False,
        feishu_webhook_url=payload.feishu_webhook_url.strip(),
        feishu_secret=feishu_sec,
        webhook_enabled=payload.webhook_enabled if payload.enabled else False,
        webhook_url=payload.webhook_url.strip(),
        webhook_secret=wh_sec,
        cooldown_secs=payload.cooldown_secs,
    )
    st.vault.save_alert_config(saved_cfg)

    # Hot-update AlertManager if initialized
    st.refresh_alert_manager(saved_cfg, enabled=payload.enabled)

    await st.db.record_audit_log(
        action="ALERTS_UPDATE",
        target="alerter",
        details={
            "enabled": payload.enabled,
            "telegram_enabled": saved_cfg.telegram_enabled,
            "feishu_enabled": saved_cfg.feishu_enabled,
            "webhook_enabled": saved_cfg.webhook_enabled,
            "cooldown_secs": saved_cfg.cooldown_secs,
        },
    )
    return _format_masked_alerts(st.vault.get_masked_alert_config())


@router.post("/alerts/test", response_model=AlertTestResponse)
async def test_alerts(request: Request) -> AlertTestResponse:
    st = _state(request)
    ts_ns, ts_iso = now_timestamps()

    if st.alert_manager is None:
        return AlertTestResponse(
            ok=False,
            results={},
            message="AlertManager unavailable",
            ts_ns=str(ts_ns),
            ts_iso=ts_iso,
        )

    dispatch = await st.alert_manager.send_test_alert()
    deliveries_map = {
        d.channel: {"ok": d.ok, "status_code": d.status_code, "error": d.error}
        for d in dispatch.deliveries
    }
    if not dispatch.deliveries:
        return AlertTestResponse(
            ok=True,
            results={},
            message=dispatch.suppression_reason or "No alert channels currently enabled",
            ts_ns=str(ts_ns),
            ts_iso=ts_iso,
        )

    ok = dispatch.any_succeeded
    return AlertTestResponse(
        ok=ok,
        results=deliveries_map,
        message=(
            "Test alert delivered successfully"
            if ok
            else "Alert delivery failed on all configured channels"
        ),
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


# ----------------------------------------------------------------------
# Live Logs
# ----------------------------------------------------------------------
@router.get("/logs", response_model=list[LogEntryResponse])
async def list_logs(
    request: Request,
    level: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=2000),
) -> list[LogEntryResponse]:
    st = _state(request)
    return await st.get_logs(level=level, limit=limit)


# ----------------------------------------------------------------------
# Upstream Compatibility & Live Subprocess Contract Test Runner
# ----------------------------------------------------------------------
@router.get("/upstream", response_model=UpstreamStatusResponse)
async def get_upstream_status(request: Request) -> UpstreamStatusResponse:
    return _state(request).build_upstream_status()


def _parse_pytest_verbose_output(
    stdout: str,
    total_duration_ms: float,
) -> list[UpstreamContractTestItem]:
    items: list[UpstreamContractTestItem] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        match = _PYTEST_LINE_RE.match(line)
        if not match:
            continue
        node = match.group("node")
        raw_status = match.group("status")
        test_name = node.split("::")[-1]
        norm_status: Literal["PASSED", "FAILED", "SKIPPED"] = (
            "PASSED"
            if raw_status == "PASSED"
            else ("SKIPPED" if raw_status == "SKIPPED" else "FAILED")
        )
        items.append(
            UpstreamContractTestItem(
                name=test_name,
                status=norm_status,
                duration_ms=0.0,
            )
        )
    if items and total_duration_ms > 0:
        per_item = round(total_duration_ms / len(items), 1)
        items = [it.model_copy(update={"duration_ms": per_item}) for it in items]
    return items


@router.post("/upstream/check", response_model=UpstreamStatusResponse)
async def run_upstream_check(request: Request) -> UpstreamStatusResponse:
    st = _state(request)
    backend_dir = _backend_root()
    test_file = backend_dir / "tests" / "contract" / "test_upstream_compat.py"

    caps = probe_upstream_capabilities()
    cap_map: dict[str, bool | str] = {
        "binance_sbe": bool(caps.get("binance_sbe_available", False)),
        "binance_ws_trading": bool(caps.get("binance_ws_trading_available", False)),
        "binance_sandbox": bool(caps.get("binance_sandbox_available", False)),
        "controller": bool(caps.get("controller_available", False)),
        "redis": bool(caps.get("redis_available", False)),
        "postgres": bool(caps.get("postgres_available", False)),
        "twap_algorithm": bool(caps.get("twap_algorithm_available", False)),
        "split_algorithm": bool(caps.get("split_algorithm_available", False)),
        "compatible": bool(caps.get("compatible", False)),
        "platform": str(caps.get("platform", "")),
    }

    t0 = time.perf_counter()
    tests_out: list[UpstreamContractTestItem] = []
    passed_ok = False

    if test_file.is_file():
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "pytest",
            str(test_file),
            "-v",
            "--no-header",
            "--tb=short",
            cwd=str(backend_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=60.0)
        except TimeoutError:
            proc.kill()
            stdout_b, stderr_b = b"", b"Contract test timed out after 60s"
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        stdout_text = stdout_b.decode("utf-8", errors="replace")
        stderr_text = stderr_b.decode("utf-8", errors="replace")
        tests_out = _parse_pytest_verbose_output(stdout_text, elapsed_ms)
        passed_ok = proc.returncode == 0
        if not tests_out and not passed_ok:
            tests_out.append(
                UpstreamContractTestItem(
                    name="test_upstream_compat.py",
                    status="FAILED",
                    duration_ms=elapsed_ms,
                    message=(stderr_text or stdout_text)[-400:].strip() or "pytest failed",
                )
            )
    else:
        tests_out.append(
            UpstreamContractTestItem(
                name="test_upstream_compat.py",
                status="FAILED",
                duration_ms=0.0,
                message=f"Contract test file not found at {test_file}",
            )
        )

    ts_ns, ts_iso = now_timestamps()
    result = UpstreamStatusResponse(
        nautilus_version=str(caps.get("nautilus_version", "unknown")),
        upstream_git_head=str(caps.get("upstream_git_head") or ""),
        upstream_git_branch=str(caps.get("upstream_git_branch") or ""),
        upstream_clean=not bool(caps.get("upstream_git_dirty")),
        python_version=str(caps.get("python_version") or ""),
        capabilities=cap_map,
        last_check_at=ts_iso,
        last_check_passed=passed_ok,
        tests=tests_out,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )
    st.last_upstream_status = result

    await st.db.record_audit_log(
        action="UPSTREAM_CONTRACT_CHECK",
        target="nautilus_compat",
        level="INFO" if passed_ok else "ERROR",
        details={
            "nautilus_version": result.nautilus_version,
            "upstream_git_head": result.upstream_git_head,
            "passed": passed_ok,
            "test_count": len(tests_out),
        },
    )
    st.append_log(
        level="INFO" if passed_ok else "ERROR",
        component="nt_studio.compat",
        message=(
            f"Upstream contract check {'PASSED' if passed_ok else 'FAILED'} "
            f"({len(tests_out)} checks, nautilus={result.nautilus_version})"
        ),
    )
    return result
