"""End-to-end integration tests for Nautilus Quant Studio FastAPI + WebSocket Control Plane."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nt_studio.api.app import create_app
from nt_studio.api.db import now_timestamps
from nt_studio.config.settings import StudioSettings
from nt_studio.runtime.engine_runner import StudioEngineRunner


def _make_test_settings(tmp_path: Path, **overrides: Any) -> StudioSettings:
    data_dir = tmp_path / "studio_data"
    return StudioSettings(
        mode=overrides.get("mode", "local"),
        binance_env="SANDBOX",
        data_dir=data_dir,
        catalog_dir=data_dir / "catalog",
        sqlite_path=data_dir / "studio.db",
        api_token=overrides.get("api_token"),
        default_symbols=["BTCUSDT", "ETHUSDT"],
    )


@pytest.fixture
def studio_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """TestClient backed by isolated temporary SQLite WAL database & Fernet vault."""

    async def _fast_mock_start_async(self, options=None, *, credentials=None):
        self._state = "RUNNING"

    async def _fast_mock_stop_async(self, *, market_exit_all: bool = False):
        self._state = "STOPPED"

    monkeypatch.setattr(StudioEngineRunner, "start_async", _fast_mock_start_async)
    monkeypatch.setattr(StudioEngineRunner, "stop_async", _fast_mock_stop_async)

    settings = _make_test_settings(tmp_path)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        yield client, app


def test_health_system_status_and_engine_lifecycle(studio_client: tuple[TestClient, Any]) -> None:
    client, _app = studio_client

    # Health check
    health = client.get("/health")
    assert health.status_code == 200
    h_data = health.json()
    assert h_data["status"] == "ok"
    assert h_data["nautilus_version"]
    assert h_data["ts_iso"].endswith("Z")

    # Initial system status
    resp = client.get("/api/v1/system/status")
    assert resp.status_code == 200
    st = resp.json()
    assert st["mode"] == "local"
    assert st["environment"] == "SANDBOX"
    assert st["engine_state"] == "STOPPED"
    assert st["risk_halted"] is False
    assert isinstance(st["cpu_pct"], float)
    assert isinstance(st["memory_mb"], float)
    assert st["nautilus_version"] != "unknown"

    # Start engine in SANDBOX
    start_resp = client.post(
        "/api/v1/system/engine/start",
        json={"environment": "SANDBOX", "symbols": ["BTCUSDT", "ETHUSDT"]},
    )
    assert start_resp.status_code == 200
    assert start_resp.json()["engine_state"] == "RUNNING"

    # Dashboard summary
    dash = client.get("/api/v1/dashboard/summary")
    assert dash.status_code == 200
    d_body = dash.json()
    assert d_body["total_equity_usdt"] >= 0
    assert isinstance(d_body["equity_curve"], list)
    assert len(d_body["equity_curve"]) >= 1

    # Stop engine (with empty body, matching frontend stopEngine())
    stop_resp = client.post("/api/v1/system/engine/stop")
    assert stop_resp.status_code == 200
    assert stop_resp.json()["engine_state"] == "STOPPED"


def test_kill_switch_confirmation_guard_and_resume(studio_client: tuple[TestClient, Any]) -> None:
    client, _app = studio_client

    # Must reject wrong confirm phrase
    bad = client.post(
        "/api/v1/system/kill-switch",
        json={"confirm_phrase": "kill", "reason": "test", "market_exit_all": True},
    )
    assert bad.status_code == 400

    # Must accept exact "KILL"
    good = client.post(
        "/api/v1/system/kill-switch",
        json={
            "confirm_phrase": "KILL",
            "reason": "Integration test emergency halt",
            "market_exit_all": True,
        },
    )
    assert good.status_code == 200
    body = good.json()
    assert body["risk_halted"] is True
    assert body["kill_switch_reason"] == "Integration test emergency halt"
    assert body["event_id"]

    # System status reflects halt
    st = client.get("/api/v1/system/status").json()
    assert st["risk_halted"] is True
    assert st["engine_state"] == "HALTED"

    # Risk events recorded with exact ts_ns & ts_iso
    events = client.get("/api/v1/risk/events").json()
    assert len(events) >= 1
    assert events[0]["rule"] == "MANUAL_KILL_SWITCH"
    assert events[0]["action"] == "KILL_ALL"
    assert len(events[0]["ts_ns"]) >= 18
    assert events[0]["ts_iso"].endswith("Z")

    # Engine start blocked while halted
    blocked = client.post(
        "/api/v1/system/engine/start",
        json={"environment": "SANDBOX", "symbols": ["BTCUSDT"]},
    )
    assert blocked.status_code == 409

    # Resume rejects invalid phrase
    bad_resume = client.post(
        "/api/v1/system/risk/resume",
        json={"confirm_phrase": "resume"},
    )
    assert bad_resume.status_code == 400

    # Resume succeeds with "RESUME"
    ok_resume = client.post(
        "/api/v1/system/risk/resume",
        json={"confirm_phrase": "RESUME", "reason": "Incident resolved"},
    )
    assert ok_resume.status_code == 200
    assert ok_resume.json()["risk_halted"] is False


def test_strategies_lifecycle_and_schema_validation(studio_client: tuple[TestClient, Any]) -> None:
    client, _app = studio_client

    resp = client.get("/api/v1/strategies")
    assert resp.status_code == 200
    strategies = resp.json()
    ids = {s["strategy_id"] for s in strategies}
    assert {"funding_basis_carry", "adaptive_regime_breakout"}.issubset(ids)
    for strat in strategies:
        assert len(strat["param_schema"]) >= 5
        assert strat["name_zh"]
        assert strat["name_en"]

    # Update valid params (persisted to SQLite)
    upd = client.put(
        "/api/v1/strategies/adaptive_regime_breakout/params",
        json={"params": {"entry_lookback": 24, "risk_per_trade_pct": 1.2}},
    )
    assert upd.status_code == 200
    assert upd.json()["strategy"]["params"]["entry_lookback"] == 24
    assert upd.json()["strategy"]["params"]["risk_per_trade_pct"] == pytest.approx(1.2)

    # Reject out-of-range param
    bad_range = client.put(
        "/api/v1/strategies/adaptive_regime_breakout/params",
        json={"params": {"risk_per_trade_pct": 99.0}},
    )
    assert bad_range.status_code == 422

    # Reject cross-field invariant (fast_ema >= slow_ema)
    bad_cross = client.put(
        "/api/v1/strategies/adaptive_regime_breakout/params",
        json={"params": {"fast_ema_period": 80, "slow_ema_period": 60}},
    )
    assert bad_cross.status_code == 422

    # Lifecycle: start -> pause-entries -> market-exit -> stop
    started = client.post("/api/v1/strategies/funding_basis_carry/start").json()
    assert started["strategy"]["status"] == "RUNNING"
    paused = client.post(
        "/api/v1/strategies/funding_basis_carry/pause-entries",
        json={"paused": True},
    ).json()
    assert paused["strategy"]["entries_paused"] is True
    assert client.post("/api/v1/strategies/funding_basis_carry/market-exit").status_code == 200
    stopped = client.post("/api/v1/strategies/funding_basis_carry/stop").json()
    assert stopped["strategy"]["status"] == "STOPPED"


def test_market_klines_and_snapshot_fallback(
    studio_client: tuple[TestClient, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _app = studio_client

    # Force deterministic offline fallback so test never depends on external network latency
    from nt_studio.api.routes import market as market_route

    async def _offline_klines(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(market_route, "_fetch_binance_live_klines", _offline_klines)

    klines = client.get("/api/v1/market/klines?symbol=BTCUSDT&product=USD_M&interval=15m&limit=80")
    assert klines.status_code == 200
    k_body = klines.json()
    assert k_body["symbol"] == "BTCUSDT"
    assert k_body["product"] == "USD_M"
    assert k_body["source"] in {"binance_live", "catalog", "demo"}
    assert len(k_body["bars"]) == 80
    assert k_body["bars"][-1]["ema_fast"] is not None
    assert k_body["bars"][-1]["ema_slow"] is not None
    assert k_body["bars"][-1]["atr_stop"] is not None

    snap = client.get("/api/v1/market/snapshot?symbol=BTCUSDT")
    assert snap.status_code == 200
    s_body = snap.json()
    assert s_body["symbol"] == "BTCUSDT"
    assert s_body["perp_bid"] > 0
    assert s_body["spot_ask"] > 0
    assert len(s_body["bids"]) >= 10
    assert len(s_body["asks"]) >= 10


def test_risk_config_ledger_and_csv_json_exports(studio_client: tuple[TestClient, Any]) -> None:
    client, app = studio_client

    # Risk config GET & PUT
    rc_get = client.get("/api/v1/risk/config")
    assert rc_get.status_code == 200
    assert rc_get.json()["config"]["max_drawdown_pct"] == 8.0

    rc_put = client.put(
        "/api/v1/risk/config",
        json={
            "enabled": True,
            "max_drawdown_pct": 6.5,
            "daily_loss_limit_usdt": 350.0,
            "daily_loss_limit_pct": 3.0,
            "max_total_notional_usdt": 25000.0,
            "max_leverage": 2.5,
            "min_margin_ratio_pct": 20.0,
            "stale_quote_secs": 20,
            "auto_exit_on_disconnect": True,
            "max_queue_warnings_before_halt": 4,
        },
    )
    assert rc_put.status_code == 200
    assert rc_put.json()["config"]["max_drawdown_pct"] == 6.5

    # Seed realistic order, fill, and funding rows into DB and verify ledger + exports
    ts_ns, ts_iso = now_timestamps()
    st = app.state.studio

    async def _seed() -> None:
        await st.db.upsert_order(
            {
                "client_order_id": "O-TEST-001",
                "venue_order_id": "V-9991",
                "strategy_id": "adaptive_regime_breakout",
                "instrument_id": "BTCUSDT-PERP.BINANCE",
                "symbol": "BTCUSDT",
                "side": "BUY",
                "order_type": "MARKET",
                "quantity": "0.1",
                "filled_qty": "0.1",
                "avg_px": "95000.0",
                "status": "FILLED",
                "ts_ns": ts_ns,
                "ts_iso": ts_iso,
            }
        )
        await st.db.upsert_fill(
            {
                "trade_id": "T-TEST-001",
                "client_order_id": "O-TEST-001",
                "strategy_id": "adaptive_regime_breakout",
                "instrument_id": "BTCUSDT-PERP.BINANCE",
                "symbol": "BTCUSDT",
                "side": "BUY",
                "last_qty": "0.1",
                "last_px": "95000.0",
                "commission": "4.75",
                "realized_pnl": "120.50",
                "ts_ns": ts_ns,
                "ts_iso": ts_iso,
            }
        )
        await st.db.insert_funding(
            {
                "funding_id": "F-TEST-001",
                "strategy_id": "funding_basis_carry",
                "instrument_id": "BTCUSDT-PERP.BINANCE",
                "symbol": "BTCUSDT",
                "funding_rate": "0.00015",
                "position_notional_usdt": "10000",
                "payment_usdt": "1.50",
                "ts_ns": ts_ns,
                "ts_iso": ts_iso,
            }
        )

    asyncio.run(_seed())

    orders = client.get("/api/v1/ledger/orders?symbol=BTCUSDT").json()
    assert len(orders) == 1
    assert orders[0]["ts_ns"] == str(ts_ns)
    assert orders[0]["ts_iso"] == ts_iso

    fills = client.get("/api/v1/ledger/fills?strategy_id=adaptive_regime_breakout").json()
    assert len(fills) == 1
    assert fills[0]["fill_id"] == "T-TEST-001"

    funding = client.get("/api/v1/ledger/funding").json()
    assert len(funding) == 1
    assert funding[0]["payment_usdt"] == pytest.approx(1.50)

    # CSV and JSON exports
    csv_resp = client.get("/api/v1/ledger/fills?export=csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "T-TEST-001" in csv_resp.text
    assert str(ts_ns) in csv_resp.text

    json_exp = client.get("/api/v1/ledger/orders?export=json")
    assert json_exp.status_code == 200
    assert "attachment;" in json_exp.headers["content-disposition"]
    assert json_exp.json()[0]["client_order_id"] == "O-TEST-001"


def test_etl_sync_catalog_and_real_subprocess_backtest(
    studio_client: tuple[TestClient, Any],
) -> None:
    client, _app = studio_client

    # Trigger deterministic demo ETL sync
    sync_resp = client.post(
        "/api/v1/backtest/etl/sync",
        json={
            "symbols": ["BTCUSDT"],
            "interval": "1h",
            "days": 14,
            "include_spot": True,
            "include_futures": True,
            "force_demo": True,
        },
    )
    assert sync_resp.status_code == 200
    job_id = sync_resp.json()["job_id"]

    # Poll ETL completion
    deadline = time.monotonic() + 20.0
    job_status: dict[str, Any] = {}
    while time.monotonic() < deadline:
        job_status = client.get(f"/api/v1/backtest/etl/{job_id}").json()
        if job_status["status"] in {"COMPLETED", "FAILED"}:
            break
        time.sleep(0.1)

    assert job_status["status"] == "COMPLETED", f"ETL failed: {job_status}"
    assert job_status["bars_written"] > 0

    # Catalog lists newly synced datasets
    catalog = client.get("/api/v1/backtest/catalog").json()
    assert len(catalog) >= 2
    assert any(d["symbol"] == "BTCUSDT" and d["product"] == "USD_M" for d in catalog)

    # Run real isolated subprocess BacktestEngine
    bt_resp = client.post(
        "/api/v1/backtest/run",
        json={
            "strategy_id": "adaptive_regime_breakout",
            "symbol": "BTCUSDT",
            "interval": "1h",
            "initial_capital_usdt": 100000.0,
            "maker_fee_bps": 2.0,
            "taker_fee_bps": 5.0,
            "slippage_bps": 2.0,
            "leverage": 3.0,
            "run_stress_test": False,
        },
    )
    assert bt_resp.status_code == 200
    bt_data = bt_resp.json()
    assert bt_data["status"] == "COMPLETED", f"Backtest error: {bt_data.get('error')}"
    assert bt_data["run_id"]
    assert len(bt_data["equity_curve"]) > 0

    # Runs list & detail retrieval from SQLite
    runs = client.get("/api/v1/backtest/runs").json()
    assert any(r["run_id"] == bt_data["run_id"] for r in runs)
    detail = client.get(f"/api/v1/backtest/runs/{bt_data['run_id']}").json()
    assert detail["run_id"] == bt_data["run_id"]


def test_ops_credentials_alerts_logs_and_upstream_contract_check(
    studio_client: tuple[TestClient, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _app = studio_client

    # Save encrypted Binance credentials and verify masked response NEVER leaks plaintext
    put_creds = client.put(
        "/api/v1/ops/credentials",
        json={
            "environment": "TESTNET",
            "api_key": "test_public_key_1234567890",
            "api_secret": "super_secret_hmac_value_99999",
            "sbe_enabled": False,
        },
    )
    assert put_creds.status_code == 200
    c_body = put_creds.json()
    assert c_body["configured"] is True
    assert "super_secret_hmac_value_99999" not in str(c_body)
    assert "1234567890" not in c_body["api_key_masked"]
    assert c_body["has_api_secret"] is True

    get_creds = client.get("/api/v1/ops/credentials").json()
    assert get_creds["configured"] is True
    assert get_creds["environment"] == "TESTNET"

    # Mock Binance connectivity test to verify withdrawal permission warning plumbing
    from nt_studio.api.routes import ops as ops_route

    async def _mock_binance_test(**_kwargs: Any) -> dict[str, Any]:
        return {
            "reachable": True,
            "rtt_ms": 14.2,
            "spot_ok": True,
            "futures_ok": True,
            "authenticated": True,
            "withdraw_permission_warning": True,
            "permissions": ["SPOT_AND_MARGIN", "FUTURES", "WITHDRAWALS"],
            "error": None,
        }

    monkeypatch.setattr(ops_route, "test_binance_connection", _mock_binance_test)
    conn_res = client.post("/api/v1/ops/credentials/test", json={}).json()
    assert conn_res["reachable"] is True
    assert conn_res["withdraw_permission_warning"] is True
    assert conn_res["rtt_ms"] == pytest.approx(14.2)

    # Alerts CRUD + test
    put_alerts = client.put(
        "/api/v1/ops/alerts",
        json={
            "enabled": False,
            "cooldown_secs": 90,
            "telegram_enabled": False,
            "telegram_chat_id": "123456",
            "feishu_enabled": False,
            "feishu_webhook_url": "",
            "webhook_enabled": False,
            "webhook_url": "",
        },
    )
    assert put_alerts.status_code == 200
    assert put_alerts.json()["cooldown_secs"] == 90

    test_alert = client.post("/api/v1/ops/alerts/test")
    assert test_alert.status_code == 200
    assert test_alert.json()["ok"] is True

    # Logs endpoint
    logs = client.get("/api/v1/ops/logs?level=INFO&limit=50").json()
    assert len(logs) >= 1
    assert logs[0]["ts_iso"].endswith("Z")

    # Upstream status & real subprocess pytest contract check
    up_status = client.get("/api/v1/ops/upstream").json()
    assert up_status["nautilus_version"]
    assert up_status["capabilities"]["compatible"] is True

    check_res = client.post("/api/v1/ops/upstream/check")
    assert check_res.status_code == 200
    chk = check_res.json()
    assert chk["last_check_passed"] is True
    assert len(chk["tests"]) >= 5
    assert all(t["status"] == "PASSED" for t in chk["tests"])


def test_websocket_100ms_coalesced_snapshot_and_delta(
    studio_client: tuple[TestClient, Any],
) -> None:
    client, app = studio_client

    with client.websocket_connect("/ws/telemetry") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        assert snap["seq"] >= 1
        assert snap["ts_iso"].endswith("Z")
        assert "system" in snap["payload"]
        assert "strategies" in snap["payload"]
        assert len(snap["payload"]["strategies"]) >= 2

        # Push rapid burst of updates -> hub coalesces into a single delta frame
        hub = app.state.studio.ws_hub
        for idx in range(5):
            hub.publish_slice("system", {"queue_warnings": idx + 1})

        delta = ws.receive_json()
        assert delta["type"] == "delta"
        assert delta["seq"] > snap["seq"]
        assert delta["payload"]["system"]["queue_warnings"] == 5

        # Client ping -> immediate heartbeat response
        ws.send_text('{"type":"ping"}')
        hb = ws.receive_json()
        assert hb["type"] == "heartbeat"
        assert hb["seq"] > delta["seq"]


def test_bearer_auth_middleware_enforced_when_token_configured(tmp_path: Path) -> None:
    settings = _make_test_settings(tmp_path, mode="local", api_token="secret-studio-token")
    app = create_app(settings=settings)

    with TestClient(app) as client:
        # /health stays accessible
        assert client.get("/health").status_code == 200
        # Missing token rejected
        assert client.get("/api/v1/system/status").status_code == 401
        # Wrong token rejected
        assert (
            client.get(
                "/api/v1/system/status",
                headers={"Authorization": "Bearer wrong-token"},
            ).status_code
            == 401
        )
        # Valid Bearer token accepted
        ok = client.get(
            "/api/v1/system/status",
            headers={"Authorization": "Bearer secret-studio-token"},
        )
        assert ok.status_code == 200

        # Valid WS query token accepted
        with client.websocket_connect("/ws/telemetry?token=secret-studio-token") as ws:
            frame = ws.receive_json()
            assert frame["type"] == "snapshot"


def test_sqlite_wal_mode_and_postgres_url_normalization(tmp_path: Path) -> None:
    import sqlite3

    from nt_studio.api.db import normalize_database_url

    assert normalize_database_url("postgres://u:p@localhost/db") == (
        "postgresql+asyncpg://u:p@localhost/db"
    )
    assert normalize_database_url("postgresql://u:p@localhost/db") == (
        "postgresql+asyncpg://u:p@localhost/db"
    )

    settings = _make_test_settings(tmp_path)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert settings.sqlite_path is not None and settings.sqlite_path.exists()
        conn = sqlite3.connect(str(settings.sqlite_path))
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert str(mode).lower() == "wal"
        finally:
            conn.close()


def test_production_mode_fails_closed_without_api_token(tmp_path: Path) -> None:
    settings = _make_test_settings(tmp_path, mode="production", api_token=None)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        resp = client.get("/api/v1/system/status")
        assert resp.status_code == 503


def test_static_frontend_spa_serving(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>Studio UI</body></html>")
    (assets_dir / "app.js").write_text("console.log('studio');")

    settings = _make_test_settings(tmp_path)
    app = create_app(settings=settings, frontend_dist=dist_dir)
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "Studio UI" in root.text
        asset = client.get("/assets/app.js")
        assert asset.status_code == 200
        assert "studio" in asset.text
        spa_route = client.get("/strategies")
        assert spa_route.status_code == 200
        assert "Studio UI" in spa_route.text
        # Unknown /api/* still returns JSON 404, not index.html
        missing_api = client.get("/api/v1/nonexistent")
        assert missing_api.status_code == 404


def test_live_engine_start_requires_confirm_live_flag(
    studio_client: tuple[TestClient, Any],
) -> None:
    client, _app = studio_client

    # Even with LIVE credentials stored, confirm_live=False MUST be rejected with HTTP 400
    creds_put = client.put(
        "/api/v1/ops/credentials",
        json={
            "environment": "LIVE",
            "api_key": "live_pub_key_1234567890",
            "api_secret": "live_secret_value_99999",
        },
    )
    assert creds_put.status_code == 200

    rejected = client.post(
        "/api/v1/system/engine/start",
        json={"environment": "LIVE", "symbols": ["BTCUSDT"], "confirm_live": False},
    )
    assert rejected.status_code == 400
    assert "confirm_live" in rejected.json()["detail"]

    # Default omitted confirm_live also rejected
    rejected_default = client.post(
        "/api/v1/system/engine/start",
        json={"environment": "LIVE", "symbols": ["BTCUSDT"]},
    )
    assert rejected_default.status_code == 400

    # Explicit confirm_live=True with configured LIVE creds succeeds
    accepted = client.post(
        "/api/v1/system/engine/start",
        json={"environment": "LIVE", "symbols": ["BTCUSDT"], "confirm_live": True},
    )
    assert accepted.status_code == 200
    assert accepted.json()["environment"] == "LIVE"
    assert accepted.json()["engine_state"] == "RUNNING"


def test_ws_100ms_coalescing_preserves_all_append_events_and_serializes_strategies(
    studio_client: tuple[TestClient, Any],
) -> None:
    client, app = studio_client
    hub = app.state.studio.ws_hub
    ts_ns, ts_iso = now_timestamps()

    with client.websocket_connect("/ws/telemetry") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"

        # Rapid burst within a single 100ms window across append-only slices
        for i in range(3):
            hub.publish_slice(
                "logs",
                [
                    {
                        "log_id": f"log-burst-{i}",
                        "ts_ns": str(ts_ns + i),
                        "ts_iso": ts_iso,
                        "level": "INFO",
                        "component": "test",
                        "message": f"msg-{i}",
                    }
                ],
            )
            hub.publish_slice(
                "risk_events",
                [
                    {
                        "event_id": f"re-burst-{i}",
                        "ts_ns": str(ts_ns + i),
                        "ts_iso": ts_iso,
                        "rule": "BURST",
                        "severity": "WARN",
                        "action": "WARN",
                        "message": f"risk-{i}",
                    }
                ],
            )
            hub.publish_slice(
                "fills",
                [
                    {
                        "fill_id": f"fill-burst-{i}",
                        "client_order_id": f"cid-{i}",
                        "strategy_id": "adaptive_regime_breakout",
                        "instrument_id": "BTCUSDT-PERP.BINANCE",
                        "side": "BUY",
                        "price": 95000.0 + i,
                        "qty": 0.1,
                        "quote_qty": 9500.0,
                        "commission_usdt": 1.0,
                        "liquidity": "TAKER",
                        "realized_pnl_usdt": 0.0,
                        "ts_ns": str(ts_ns + i),
                        "ts_iso": ts_iso,
                    }
                ],
            )
        # Raw dict from TelemetryBridge / StudioController -> must serialize to list[StrategyInfo]
        hub.publish_slice("strategies", {"funding_basis_carry": {"status": "RUNNING"}})
        # Singular Redis / TelemetryBridge slice aliases -> canonical plural slices
        hub.publish_slice(
            "risk_event",
            {
                "event_id": "re-redis-singular",
                "ts_ns": str(ts_ns + 10),
                "ts_iso": ts_iso,
                "rule": "REDIS_PARITY",
                "severity": "WARN",
                "action": "WARN",
                "message": "singular alias",
            },
        )
        hub.publish_slice(
            "fill",
            {
                "fill_id": "fill-redis-singular",
                "client_order_id": "cid-redis",
                "strategy_id": "adaptive_regime_breakout",
                "instrument_id": "BTCUSDT-PERP.BINANCE",
                "side": "SELL",
                "price": 95100.0,
                "qty": 0.1,
                "quote_qty": 9510.0,
                "commission_usdt": 1.0,
                "liquidity": "TAKER",
                "realized_pnl_usdt": 10.0,
                "ts_ns": str(ts_ns + 10),
                "ts_iso": ts_iso,
            },
        )
        hub.publish_slice(
            "log",
            {
                "log_id": "log-redis-singular",
                "ts_ns": str(ts_ns + 10),
                "ts_iso": ts_iso,
                "level": "INFO",
                "component": "redis",
                "message": "singular log",
            },
        )

        delta = ws.receive_json()
        assert delta["type"] == "delta"
        payload = delta["payload"]
        assert [row["log_id"] for row in payload["logs"]] == [
            "log-burst-0",
            "log-burst-1",
            "log-burst-2",
            "log-redis-singular",
        ]
        assert [row["event_id"] for row in payload["risk_events"]] == [
            "re-burst-0",
            "re-burst-1",
            "re-burst-2",
            "re-redis-singular",
        ]
        assert [row["fill_id"] for row in payload["fills"]] == [
            "fill-burst-0",
            "fill-burst-1",
            "fill-burst-2",
            "fill-redis-singular",
        ]
        assert isinstance(payload["strategies"], list)
        assert len(payload["strategies"]) >= 2
        assert all("name_zh" in s and "param_schema" in s for s in payload["strategies"])


def test_ops_logs_default_includes_debug_and_filters_when_requested(
    studio_client: tuple[TestClient, Any],
) -> None:
    client, app = studio_client
    st = app.state.studio
    st.append_log(
        level="DEBUG",
        component="nt_studio.debug",
        message="debug-probe-msg",
        broadcast=False,
    )
    st.append_log(
        level="WARN",
        component="nt_studio.warn",
        message="warn-probe-msg",
        broadcast=False,
    )

    # Omitting level returns ALL levels including DEBUG
    all_logs = client.get("/api/v1/ops/logs?limit=50").json()
    assert any(
        entry["message"] == "debug-probe-msg" and entry["level"] == "DEBUG"
        for entry in all_logs
    )

    # Explicit level=WARN filters out DEBUG and INFO
    warn_logs = client.get("/api/v1/ops/logs?level=WARN&limit=50").json()
    assert any(entry["message"] == "warn-probe-msg" for entry in warn_logs)
    assert not any(entry["level"] in {"DEBUG", "INFO"} for entry in warn_logs)


def test_environment_switch_without_auto_starting_engine(
    studio_client: tuple[TestClient, Any],
) -> None:
    client, app = studio_client
    st = app.state.studio

    # Initial state: SANDBOX + STOPPED
    initial = client.get("/api/v1/system/status").json()
    assert initial["environment"] == "SANDBOX"
    assert initial["engine_state"] == "STOPPED"

    # Switch SANDBOX -> TESTNET while STOPPED (MUST NOT auto-start engine)
    switched = client.post(
        "/api/v1/system/environment",
        json={"environment": "TESTNET"},
    )
    assert switched.status_code == 200
    body = switched.json()
    assert body["environment"] == "TESTNET"
    assert body["engine_state"] == "STOPPED"

    # GET /api/v1/system/status & TelemetryBridge both reflect TESTNET while STOPPED
    status_after = client.get("/api/v1/system/status").json()
    assert status_after["environment"] == "TESTNET"
    assert status_after["engine_state"] == "STOPPED"
    if st.telemetry_bridge is not None:
        bridge_sys = st.telemetry_bridge.get_system()
        assert bridge_sys["environment"] == "TESTNET"
        assert bridge_sys["engine_state"] == "STOPPED"

    # Audit log records ENVIRONMENT_SELECT
    logs = client.get("/api/v1/ops/logs?level=INFO&limit=50").json()
    assert any("ENVIRONMENT_SELECT" in entry["message"] for entry in logs)

    # Start engine without payload -> uses selected TESTNET environment
    started = client.post("/api/v1/system/engine/start")
    assert started.status_code == 200
    assert started.json()["environment"] == "TESTNET"
    assert started.json()["engine_state"] == "RUNNING"

    # Switching environment while RUNNING MUST fail with HTTP 409
    conflict_running = client.post(
        "/api/v1/system/environment",
        json={"environment": "DEMO"},
    )
    assert conflict_running.status_code == 409
    assert (
        conflict_running.json()["detail"]
        == "Stop the running engine before switching trading environment."
    )

    # Switching environment while STARTING MUST also fail with HTTP 409
    st.engine_state = "STARTING"
    conflict_starting = client.post(
        "/api/v1/system/environment",
        json={"environment": "SANDBOX"},
    )
    assert conflict_starting.status_code == 409

    # Stop engine -> switching back to SANDBOX succeeds and stays STOPPED
    st.engine_state = "RUNNING"
    assert client.post("/api/v1/system/engine/stop").status_code == 200
    back_to_sandbox = client.post(
        "/api/v1/system/environment",
        json={"environment": "SANDBOX"},
    )
    assert back_to_sandbox.status_code == 200
    assert back_to_sandbox.json()["environment"] == "SANDBOX"
    assert back_to_sandbox.json()["engine_state"] == "STOPPED"


def test_one_click_backtest_auto_sync_without_manual_etl(
    studio_client: tuple[TestClient, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _app = studio_client

    from nt_studio.api.routes import backtest as backtest_route

    # Confirm bounded live auto-sync timeout <= 8s and simulate offline Binance API
    assert backtest_route.AUTO_SYNC_LIVE_TIMEOUT_SECS <= 8.0

    async def _offline_sync_bundle(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise ConnectionError("Simulated offline Binance REST")

    monkeypatch.setattr(
        backtest_route.BinanceHistoricalETL,
        "sync_symbol_bundle",
        _offline_sync_bundle,
    )

    # Catalog starts completely empty — no manual /etl/sync call!
    assert client.get("/api/v1/backtest/catalog").json() == []

    # 1-click backtest with only {strategy_id, symbol, lookback_days: 30, auto_sync: True}
    bt_resp = client.post(
        "/api/v1/backtest/run",
        json={
            "strategy_id": "adaptive_regime_breakout",
            "symbol": "BTCUSDT",
            "lookback_days": 30,
            "auto_sync": True,
        },
    )
    assert bt_resp.status_code == 200
    bt_data = bt_resp.json()
    assert bt_data["status"] == "COMPLETED", f"Backtest error: {bt_data.get('error')}"
    assert bt_data["auto_synced"] is True
    assert bt_data["data_source"] == "synthetic_demo"
    assert len(bt_data["equity_curve"]) > 0

    # Catalog now contains USD_M bars + funding for BTCUSDT 15m
    catalog = client.get("/api/v1/backtest/catalog").json()
    assert any(
        d["symbol"] == "BTCUSDT"
        and d["product"] == "USD_M"
        and d["interval"] == "15m"
        and d["has_funding"] is True
        for d in catalog
    )

    # Stored detail & list preserve data_source and auto_synced metadata
    detail = client.get(f"/api/v1/backtest/runs/{bt_data['run_id']}").json()
    assert detail["auto_synced"] is True
    assert detail["data_source"] == "synthetic_demo"
    runs = client.get("/api/v1/backtest/runs").json()
    matched = next(r for r in runs if r["run_id"] == bt_data["run_id"])
    assert matched["auto_synced"] is True
    assert matched["data_source"] == "synthetic_demo"

    # Second identical 1-click run reuses warm catalog data without re-syncing
    bt_resp_2 = client.post(
        "/api/v1/backtest/run",
        json={
            "strategy_id": "adaptive_regime_breakout",
            "symbol": "BTCUSDT",
            "lookback_days": 30,
            "auto_sync": True,
            "run_stress_test": False,
        },
    )
    assert bt_resp_2.status_code == 200
    bt_data_2 = bt_resp_2.json()
    assert bt_data_2["status"] == "COMPLETED", f"Backtest error: {bt_data_2.get('error')}"
    assert bt_data_2["auto_synced"] is False
    assert bt_data_2["data_source"] == "catalog"

    # funding_basis_carry auto-syncs BOTH Spot + USD_M + funding automatically
    fbc_resp = client.post(
        "/api/v1/backtest/run",
        json={
            "strategy_id": "funding_basis_carry",
            "symbol": "ETHUSDT",
            "interval": "1h",
            "lookback_days": 14,
            "auto_sync": True,
            "run_stress_test": False,
        },
    )
    assert fbc_resp.status_code == 200
    fbc_data = fbc_resp.json()
    assert fbc_data["status"] == "COMPLETED", f"Backtest error: {fbc_data.get('error')}"
    assert fbc_data["auto_synced"] is True
    assert fbc_data["data_source"] == "synthetic_demo"
    catalog_after = client.get("/api/v1/backtest/catalog").json()
    assert any(
        d["symbol"] == "ETHUSDT" and d["product"] == "SPOT" and d["interval"] == "1h"
        for d in catalog_after
    )
    assert any(
        d["symbol"] == "ETHUSDT"
        and d["product"] == "USD_M"
        and d["interval"] == "1h"
        and d["has_funding"] is True
        for d in catalog_after
    )


def test_one_click_backtest_auto_sync_timeout_falls_back_gracefully(
    studio_client: tuple[TestClient, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _app = studio_client

    from nt_studio.api.routes import backtest as backtest_route

    async def _slow_sync_bundle(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        await asyncio.sleep(5.0)
        return {}

    monkeypatch.setattr(backtest_route, "AUTO_SYNC_LIVE_TIMEOUT_SECS", 0.15)
    monkeypatch.setattr(
        backtest_route.BinanceHistoricalETL,
        "sync_symbol_bundle",
        _slow_sync_bundle,
    )

    t0 = time.monotonic()
    resp = client.post(
        "/api/v1/backtest/run",
        json={
            "strategy_id": "adaptive_regime_breakout",
            "symbol": "SOLUSDT",
            "interval": "1h",
            "lookback_days": 14,
            "auto_sync": True,
            "run_stress_test": False,
        },
    )
    elapsed = time.monotonic() - t0
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "COMPLETED", f"Backtest error: {body.get('error')}"
    assert body["auto_synced"] is True
    assert body["data_source"] == "synthetic_demo"
    # Timed out quickly (0.15s) rather than waiting for the 5s slow network call
    assert elapsed < 15.0
