"""Unit tests for nt_studio.binance (instruments, dual clients, diagnostics, ETL, demo data)."""

from __future__ import annotations

import gc
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from nt_studio.binance import (
    BINANCE_VENUE_STR,
    FUTURES_CLIENT_ID,
    FUTURES_CLIENT_ID_STR,
    MANIFEST_FILENAME,
    SPOT_CLIENT_ID,
    SPOT_CLIENT_ID_STR,
    BinanceHistoricalETL,
    bar_type_to_interval,
    build_bar_type,
    build_binance_dual_clients,
    build_pair_ids,
    client_id_for_product,
    fetch_live_market_snapshot,
    funding_records_to_updates,
    generate_demo_binance_dataset,
    infer_product_from_instrument_id,
    instrument_id_to_binance_symbol,
    klines_to_bars,
    list_catalog_datasets,
    load_bars_for_chart,
    load_funding_rates,
    make_futures_instrument,
    make_reference_instruments,
    make_spot_instrument,
    normalize_raw_symbol,
    partition_non_overlapping,
    split_base_quote,
    test_binance_connection,
    to_futures_instrument_id,
    to_spot_instrument_id,
)
from nt_studio.compat.nautilus import (
    BinanceEnvironment,
    BinanceMarginType,
    BinanceProductType,
    BinanceSpotMarketDataMode,
    CryptoPerpetual,
    CurrencyPair,
    Environment,
    LiveNode,
    NautilusDataType,
    ParquetDataCatalog,
    TraderId,
)
from nt_studio.config import BinanceCredentials, StudioSettings

# ---------------------------------------------------------------------------
# 1. instruments.py
# ---------------------------------------------------------------------------


def test_symbol_mapping_and_client_ids() -> None:
    assert normalize_raw_symbol("btcusdt") == "BTCUSDT"
    assert normalize_raw_symbol("BTC/USDT") == "BTCUSDT"
    assert normalize_raw_symbol("BTCUSDT.BINANCE") == "BTCUSDT"
    assert normalize_raw_symbol("BTCUSDT-PERP.BINANCE") == "BTCUSDT"

    assert split_base_quote("BTCUSDT") == ("BTC", "USDT")
    assert split_base_quote("ETHUSDC") == ("ETH", "USDC")
    assert split_base_quote("SOLUSDT") == ("SOL", "USDT")

    spot_id = to_spot_instrument_id("BTCUSDT")
    perp_id = to_futures_instrument_id("BTCUSDT")
    assert str(spot_id) == "BTCUSDT.BINANCE"
    assert str(perp_id) == "BTCUSDT-PERP.BINANCE"
    assert instrument_id_to_binance_symbol(spot_id) == "BTCUSDT"
    assert instrument_id_to_binance_symbol(perp_id) == "BTCUSDT"
    assert infer_product_from_instrument_id(spot_id) == BinanceProductType.SPOT
    assert infer_product_from_instrument_id(perp_id) == BinanceProductType.USD_M

    assert client_id_for_product("SPOT") == SPOT_CLIENT_ID
    assert client_id_for_product("USD_M") == FUTURES_CLIENT_ID
    assert client_id_for_product("FUTURES") == FUTURES_CLIENT_ID
    assert str(SPOT_CLIENT_ID) == "BINANCE_SPOT"
    assert str(FUTURES_CLIENT_ID) == "BINANCE_FUTURES"

    spot_ids, fut_ids = build_pair_ids(["BTCUSDT", "ethusdt", "BTCUSDT", "SOL/USDT"])
    assert spot_ids == ["BTCUSDT.BINANCE", "ETHUSDT.BINANCE", "SOLUSDT.BINANCE"]
    assert fut_ids == ["BTCUSDT-PERP.BINANCE", "ETHUSDT-PERP.BINANCE", "SOLUSDT-PERP.BINANCE"]


def test_bar_type_builder_and_interval_roundtrip() -> None:
    bt_spot = build_bar_type("BTCUSDT", "15m", product="SPOT")
    assert str(bt_spot) == "BTCUSDT.BINANCE-15-MINUTE-LAST-EXTERNAL"
    assert bar_type_to_interval(bt_spot) == "15m"

    bt_perp = build_bar_type("BTCUSDT-PERP.BINANCE", "1h")
    assert str(bt_perp) == "BTCUSDT-PERP.BINANCE-1-HOUR-LAST-EXTERNAL"
    assert bar_type_to_interval(bt_perp) == "1h"

    bt_1s = build_bar_type("BTCUSDT", "1s", product="SPOT")
    assert str(bt_1s) == "BTCUSDT.BINANCE-1-SECOND-LAST-EXTERNAL"

    # Binance Futures rejects 1-second klines
    with pytest.raises(ValueError, match="second-level"):
        build_bar_type("BTCUSDT", "1s", product="USD_M")


def test_offline_reference_instrument_factories() -> None:
    spot = make_spot_instrument("BTCUSDT")
    perp = make_futures_instrument("BTCUSDT")
    assert isinstance(spot, CurrencyPair)
    assert isinstance(perp, CryptoPerpetual)
    assert str(spot.id) == "BTCUSDT.BINANCE"
    assert str(perp.id) == "BTCUSDT-PERP.BINANCE"
    assert spot.price_precision == 2
    assert spot.size_precision == 5
    assert perp.price_precision == 1
    assert perp.size_precision == 3
    assert perp.is_inverse is False
    assert perp.settlement_currency.code == "USDT"
    assert spot.make_price(Decimal("85123.45")) is not None
    assert perp.make_qty(Decimal("0.125")) is not None

    # Generic fallback works for unlisted tokens
    alt = make_futures_instrument("NEWCOINUSDT")
    assert str(alt.id) == "NEWCOINUSDT-PERP.BINANCE"
    assert alt.base_currency.code == "NEWCOIN"

    bundle = make_reference_instruments(["BTCUSDT", "ETHUSDT", "SOLUSDT"])
    assert len(bundle) == 6
    assert "BTCUSDT.BINANCE" in bundle
    assert "SOLUSDT-PERP.BINANCE" in bundle


# ---------------------------------------------------------------------------
# 2. clients.py: dual clients, LiveNodeBuilder attachment, diagnostics, snapshot
# ---------------------------------------------------------------------------


def test_build_binance_dual_clients_routing_sbe_and_leverage_caps(tmp_path: Path) -> None:
    settings = StudioSettings(
        binance_env="LIVE",
        data_dir=tmp_path,
        proxy_url="http://127.0.0.1:7890",
    )
    creds = BinanceCredentials(
        api_key="live-api-key",
        api_secret="live-api-secret",
        environment="LIVE",
        use_sbe=True,
    )
    bundle = build_binance_dual_clients(
        settings=settings,
        credentials=creds,
        symbols=["BTCUSDT", "ETHUSDT"],
        futures_leverages={"BTCUSDT": 20, "ETHUSDT": 2},
        futures_margin_types={"BTCUSDT": "ISOLATED"},
    )
    assert bundle.environment == BinanceEnvironment.LIVE
    assert bundle.is_sandbox is False
    assert bundle.spot is not None
    assert bundle.futures is not None

    # Spot uses SBE in LIVE + api_key + use_sbe=True
    assert bundle.spot.client_id == SPOT_CLIENT_ID_STR
    assert bundle.spot.data_config.product_type == BinanceProductType.SPOT
    assert bundle.spot.data_config.spot_market_data_mode == BinanceSpotMarketDataMode.Sbe
    assert bundle.spot.data_config.instrument_provider.load_all is False
    assert bundle.spot.data_config.instrument_provider.load_ids == [
        "BTCUSDT.BINANCE",
        "ETHUSDT.BINANCE",
    ]
    assert bundle.spot.data_config.has_proxy_url is True
    assert bundle.spot.exec_config.use_ws_trading is True

    # Futures uses USD_M, trade_lite, safe 3x leverage cap, margin types
    assert bundle.futures.client_id == FUTURES_CLIENT_ID_STR
    assert bundle.futures.data_config.product_type == BinanceProductType.USD_M
    assert bundle.futures.exec_config.use_ws_trading is True
    assert bundle.futures.exec_config.use_trade_lite is True
    assert bundle.futures.exec_config.futures_leverages == {"BTCUSDT": 3, "ETHUSDT": 2}
    assert bundle.futures.exec_config.futures_margin_types == {
        "BTCUSDT": BinanceMarginType.ISOLATED,
        "ETHUSDT": BinanceMarginType.CROSS,
    }
    assert bundle.futures.exec_config.instrument_provider.load_ids == [
        "BTCUSDT-PERP.BINANCE",
        "ETHUSDT-PERP.BINANCE",
    ]

    # Explicit RoutingConfig separation (zero venue ambiguity)
    assert bundle.spot.exec_routing.default is False
    assert bundle.futures.exec_routing.default is True
    assert bundle.futures.exec_routing.venues == [BINANCE_VENUE_STR]

    # SBE falls back to Json when not LIVE or without api_key or sbe_enabled=False
    testnet_bundle = build_binance_dual_clients(
        settings=StudioSettings(binance_env="TESTNET", data_dir=tmp_path),
        credentials={"api_key": "k", "api_secret": "s"},
        symbols=["BTCUSDT"],
        sbe_enabled=True,
    )
    assert testnet_bundle.spot is not None
    assert testnet_bundle.spot.data_config.spot_market_data_mode == BinanceSpotMarketDataMode.Json

    no_key_live = build_binance_dual_clients(
        settings=settings,
        credentials=None,
        symbols=["BTCUSDT"],
        sbe_enabled=True,
    )
    assert no_key_live.spot is not None
    assert no_key_live.spot.data_config.spot_market_data_mode == BinanceSpotMarketDataMode.Json

    # Attach dual clients to a real LiveNodeBuilder and verify clean build()
    builder = LiveNode.builder(
        "STUDIO-BINANCE-DUAL-TEST",
        TraderId.from_str("STUDIO-001"),
        Environment.LIVE,
    )
    builder = testnet_bundle.attach_to_builder(builder, include_execution=True)
    node = builder.build()
    try:
        assert str(node.trader_id) == "STUDIO-001"
    finally:
        node.dispose()
        del node
        gc.collect()


async def test_connection_diagnostic_detects_withdrawals_and_ed25519() -> None:
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path in ("/api/v3/ping", "/fapi/v1/ping"):
            return httpx.Response(200, json={})
        if request.url.path in ("/api/v3/time", "/fapi/v1/time"):
            return httpx.Response(200, json={"serverTime": 1_735_000_000_000})
        if request.url.path == "/api/v3/account/apiRestrictions":
            assert request.headers.get("X-MBX-APIKEY") == "my-key"
            assert "signature=" in str(request.url)
            return httpx.Response(
                200,
                json={
                    "ipRestrict": True,
                    "enableReading": True,
                    "enableSpotAndMarginTrading": True,
                    "enableFutures": True,
                    "enableWithdrawals": True,
                },
            )
        return httpx.Response(404, json={"msg": "not found"})

    # Test with Ed25519 PEM private key
    priv = Ed25519PrivateKey.generate()
    pem_secret = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await test_binance_connection(
            api_key="my-key",
            api_secret=pem_secret,
            environment="LIVE",
            http_client=client,
        )

    assert res["reachable"] is True
    assert res["spot_ok"] is True
    assert res["futures_ok"] is True
    assert res["rtt_ms"] is not None and res["rtt_ms"] >= 0
    assert res["authenticated"] is True
    assert res["withdraw_permission_warning"] is True
    assert "WITHDRAWALS" in res["permissions"]
    assert "SPOT_AND_MARGIN" in res["permissions"]
    assert "FUTURES" in res["permissions"]
    assert res["error"] is None

    # Safe key without withdrawals
    def safe_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in ("/api/v3/ping", "/fapi/v1/ping"):
            return httpx.Response(200, json={})
        if request.url.path in ("/api/v3/time", "/fapi/v1/time"):
            return httpx.Response(200, json={"serverTime": 1_735_000_000_000})
        if request.url.path == "/api/v3/account/apiRestrictions":
            return httpx.Response(
                200,
                json={
                    "ipRestrict": True,
                    "enableReading": True,
                    "enableSpotAndMarginTrading": True,
                    "enableFutures": True,
                    "enableWithdrawals": False,
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(safe_handler)) as client:
        safe_res = await test_binance_connection(
            api_key="my-key",
            api_secret="hmac-secret-value",
            environment="TESTNET",
            http_client=client,
        )
    assert safe_res["withdraw_permission_warning"] is False
    assert safe_res["authenticated"] is True
    assert "WITHDRAWALS" not in safe_res["permissions"]


async def test_fetch_live_market_snapshot_computes_basis_funding_and_depth() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v3/ticker/bookTicker":
            return httpx.Response(
                200,
                json={
                    "symbol": "BTCUSDT",
                    "bidPrice": "85000.00",
                    "bidQty": "1.50",
                    "askPrice": "85002.00",
                    "askQty": "1.20",
                },
            )
        if path == "/fapi/v1/ticker/bookTicker":
            return httpx.Response(
                200,
                json={
                    "symbol": "BTCUSDT",
                    "bidPrice": "85085.0",
                    "bidQty": "2.1",
                    "askPrice": "85087.0",
                    "askQty": "1.8",
                },
            )
        if path == "/fapi/v1/premiumIndex":
            return httpx.Response(
                200,
                json={
                    "symbol": "BTCUSDT",
                    "markPrice": "85086.0",
                    "indexPrice": "85001.0",
                    "lastFundingRate": "0.00025",
                    "nextFundingTime": 1_900_000_000_000,
                },
            )
        if path == "/fapi/v1/depth":
            return httpx.Response(
                200,
                json={
                    "bids": [["85085.0", "2.0"], ["85084.0", "3.5"]],
                    "asks": [["85087.0", "1.5"], ["85088.0", "4.0"]],
                },
            )
        if path == "/fapi/v1/klines":
            return httpx.Response(
                200,
                json=[
                    [
                        1_735_000_000_000,
                        "84900.0",
                        "85100.0",
                        "84850.0",
                        "85086.0",
                        "125.4",
                        1_735_000_899_999,
                    ]
                ],
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        snap = await fetch_live_market_snapshot(
            symbol="BTCUSDT",
            environment="LIVE",
            http_client=client,
        )

    assert snap["symbol"] == "BTCUSDT"
    assert snap["source"] == "binance_live"
    assert snap["spot_bid"] == 85000.0
    assert snap["perp_ask"] == 85087.0
    assert snap["mark_price"] == 85086.0
    assert snap["index_price"] == 85001.0
    assert snap["basis_usdt"] == pytest.approx(85.0, abs=0.01)
    assert snap["basis_bps"] == pytest.approx(10.0, abs=0.05)
    assert snap["funding_rate"] == pytest.approx(0.00025)
    assert snap["annual_funding_pct"] == pytest.approx(27.38, abs=0.05)
    assert len(snap["orderbook"]["bids"]) == 2
    assert snap["orderbook"]["bids"][1]["total"] == pytest.approx(5.5)
    assert len(snap["klines"]) == 1
    assert snap["klines"][0]["close"] == 85086.0


# ---------------------------------------------------------------------------
# 3. etl.py: kline conversion, pagination, backoff, incremental catalog writes
# ---------------------------------------------------------------------------


def test_klines_to_bars_precision_dedup_sorting_and_unclosed_filter() -> None:
    inst = make_spot_instrument("BTCUSDT")
    bt = build_bar_type(inst.id, "1h", product="SPOT")

    t0 = 1_735_000_000_000
    raw = [
        # Out-of-order + duplicate + unclosed bar
        [
            t0 + 3_600_000,
            "85100.12",
            "85300.55",
            "85000.01",
            "85250.99",
            "14.12345",
            t0 + 7_199_999,
        ],
        [t0, "85000.00", "85200.00", "84900.00", "85100.12", "10.00001", t0 + 3_599_999],
        # Duplicate timestamp with updated close
        [t0, "85000.00", "85200.00", "84900.00", "85105.50", "11.00001", t0 + 3_599_999],
        # Unclosed bar in the future
        [
            t0 + 7_200_000,
            "85250.99",
            "85400.00",
            "85200.00",
            "85350.00",
            "5.00000",
            t0 + 10_799_999,
        ],
    ]
    bars = klines_to_bars(raw, inst, bt, skip_unclosed=True, now_ms=t0 + 8_000_000)

    assert len(bars) == 2
    assert bars[0].ts_init < bars[1].ts_init
    assert bars[0].ts_event == (t0 + 3_599_999) * 1_000_000
    assert bars[0].ts_init == (t0 + 3_600_000) * 1_000_000
    assert bars[0].close.as_decimal() == Decimal("85105.50")
    assert bars[0].volume.as_decimal() == Decimal("11.00001")
    assert bars[1].close.as_decimal() == Decimal("85250.99")


def test_partition_non_overlapping_splits_gaps_cleanly() -> None:
    class _Item:
        def __init__(self, ts: int) -> None:
            self.ts_init = ts

    items = [_Item(t) for t in [10, 20, 30, 40, 50, 60, 70, 80, 90]]
    chunks, skipped = partition_non_overlapping(items, [(30, 50), (70, 70)])
    assert skipped == 4  # 30, 40, 50, 70
    assert [[x.ts_init for x in c] for c in chunks] == [[10, 20], [60], [80, 90]]


async def test_etl_pagination_429_backoff_and_incremental_catalog_writes(tmp_path: Path) -> None:
    catalog_dir = tmp_path / "catalog"
    start_dt = datetime(2025, 1, 1, 0, 0, 0, tzinfo=UTC)
    start_ms = int(start_dt.timestamp() * 1000)
    hour_ms = 3_600_000

    # Build 12 hourly klines split across two mocked pages + one 429 rate-limit response
    all_klines: list[list[Any]] = []
    for i in range(12):
        o_ms = start_ms + i * hour_ms
        c_ms = o_ms + hour_ms - 1
        px = Decimal("85000.0") + Decimal(i * 50)
        all_klines.append(
            [o_ms, str(px), str(px + 80), str(px - 40), str(px + 30), "25.5", c_ms]
        )

    funding_rows = [
        {
            "symbol": "BTCUSDT",
            "fundingTime": start_ms + k * 8 * hour_ms,
            "fundingRate": "0.00015000",
        }
        for k in range(2)
    ]

    kline_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal kline_calls
        if request.url.path == "/fapi/v1/klines":
            kline_calls += 1
            if kline_calls == 1:
                # Simulate HTTP 429 with tiny Retry-After header
                return httpx.Response(
                    429,
                    headers={"Retry-After": "0.01"},
                    json={"msg": "rate limit"},
                )
            req_start = int(request.url.params["startTime"])
            req_end = int(request.url.params["endTime"])
            matched = [row for row in all_klines if req_start <= row[0] <= req_end]
            # Return page size 5 to test multi-page pagination
            return httpx.Response(
                200,
                headers={"X-MBX-USED-WEIGHT-1M": "100"},
                json=matched[:5],
            )
        if request.url.path == "/fapi/v1/fundingRate":
            req_start = int(request.url.params["startTime"])
            req_end = int(request.url.params["endTime"])
            matched = [row for row in funding_rows if req_start <= row["fundingTime"] <= req_end]
            return httpx.Response(200, json=matched)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        etl = BinanceHistoricalETL(
            catalog_dir,
            environment="LIVE",
            initial_backoff_secs=0.005,
            http_client=client,
        )
        # First sync middle slice [3..8]
        res_mid = await etl.sync_bars(
            "BTCUSDT",
            "USD_M",
            "1h",
            start_ms + 3 * hour_ms,
            start_ms + 8 * hour_ms,
        )
        assert res_mid.written_count == 5  # page returned 5 rows
        assert kline_calls >= 2  # 429 retried cleanly

        # Re-sync exact overlapping full range [0..11] using direct incremental write
        inst = make_futures_instrument("BTCUSDT")
        bt = build_bar_type(inst.id, "1h", product="USD_M")
        all_bars = klines_to_bars(all_klines, inst, bt, skip_unclosed=False)
        res_full = etl.write_bars_incremental(all_bars, inst, bt)

        assert res_full.skipped_existing_count == 5
        assert res_full.written_count == 7
        assert res_full.chunks_written == 2  # before [0..2] + after [8..11]

        # Re-writing entire dataset again must skip all 12 without raising OSError
        res_noop = etl.write_bars_incremental(all_bars, inst, bt)
        assert res_noop.written_count == 0
        assert res_noop.skipped_existing_count == 12

        # Funding rate sync + idempotent re-sync
        fr_res = await etl.sync_funding_rates("BTCUSDT", start_ms, start_ms + 12 * hour_ms)
        assert fr_res.written_count == 2
        fr_noop = await etl.sync_funding_rates("BTCUSDT", start_ms, start_ms + 12 * hour_ms)
        assert fr_noop.written_count == 0
        assert fr_noop.skipped_existing_count == 2

    # Verify catalog queries, manifest, and chart loaders
    assert (catalog_dir / MANIFEST_FILENAME).exists()
    manifest = json.loads((catalog_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert f"bars:{bt}" in manifest["datasets"]

    datasets = list_catalog_datasets(catalog_dir)
    kinds = {(d["kind"], d["symbol"], d["product"]) for d in datasets}
    assert ("bars", "BTCUSDT", "USD_M") in kinds
    assert ("funding_rates", "BTCUSDT", "USD_M") in kinds

    chart_bars = load_bars_for_chart(catalog_dir, "BTCUSDT", "USD_M", "1h", limit=5)
    assert len(chart_bars) == 5
    assert chart_bars[0]["time"] < chart_bars[-1]["time"]
    assert all(b["low"] <= b["open"] <= b["high"] for b in chart_bars)

    fr_loaded = load_funding_rates(catalog_dir, "BTCUSDT")
    assert len(fr_loaded) == 2
    assert Decimal(fr_loaded[0]["funding_rate"]) == Decimal("0.00015000")


def test_funding_records_to_updates_dedup_and_sort() -> None:
    inst_id = to_futures_instrument_id("ETHUSDT")
    raw = [
        {"fundingTime": 1_735_028_800_000, "fundingRate": "-0.00012"},
        {"fundingTime": 1_735_000_000_000, "fundingRate": "0.00010"},
        {"fundingTime": 1_735_000_000_000, "fundingRate": "0.00011"},
    ]
    updates = funding_records_to_updates(raw, inst_id)
    assert len(updates) == 2
    assert updates[0].ts_init < updates[1].ts_init
    assert updates[0].rate == Decimal("0.00011")
    assert updates[1].rate == Decimal("-0.00012")


# ---------------------------------------------------------------------------
# 4. Synthetic realistic Binance demo dataset generator
# ---------------------------------------------------------------------------


def test_generate_demo_binance_dataset_deterministic_and_correlated(tmp_path: Path) -> None:
    cat_a = tmp_path / "demo_a"
    cat_b = tmp_path / "demo_b"
    anchor = datetime(2025, 10, 1, 0, 0, 0, tzinfo=UTC)

    summary_a = generate_demo_binance_dataset(
        cat_a,
        symbols=["BTCUSDT", "ETHUSDT"],
        interval="1h",
        days=10,
        start_time=anchor,
        seed=123,
    )
    summary_b = generate_demo_binance_dataset(
        cat_b,
        symbols=["BTCUSDT", "ETHUSDT"],
        interval="1h",
        days=10,
        start_time=anchor,
        seed=123,
    )

    assert summary_a["bars_written"] == 2 * 2 * 240  # 2 symbols * (spot + futures) * 240h
    assert summary_b["bars_written"] == summary_a["bars_written"]
    assert summary_a["funding_rows_written"] == 2 * 30  # 2 symbols * (10 days * 3/day)

    # Determinism check: identical bars & funding rates across runs with same seed
    bars_a = load_bars_for_chart(cat_a, "BTCUSDT", "USD_M", "1h", limit=500)
    bars_b = load_bars_for_chart(cat_b, "BTCUSDT", "USD_M", "1h", limit=500)
    assert len(bars_a) == 240
    assert bars_a == bars_b

    spot_bars = load_bars_for_chart(cat_a, "BTCUSDT", "SPOT", "1h", limit=500)
    assert len(spot_bars) == 240
    # Spot and Futures closes stay realistically correlated (within +/- 1.5% basis)
    for sb, fb in zip(spot_bars, bars_a, strict=True):
        rel_diff = abs(fb["close"] - sb["close"]) / sb["close"]
        assert rel_diff < 0.015

    # Funding rates include both positive carry and negative risk-off regimes
    funding = load_funding_rates(cat_a, "BTCUSDT")
    assert len(funding) == 30
    rates = [Decimal(row["funding_rate"]) for row in funding]
    assert any(r > Decimal(0) for r in rates)
    assert any(r < Decimal(0) for r in rates)

    # Catalog contains instruments, bars, and funding rates queryable directly by ParquetDataCatalog
    catalog = ParquetDataCatalog(str(cat_a))
    assert len(catalog.instruments()) == 4
    assert len(catalog.list_instruments(NautilusDataType.Bar)) == 4
    assert len(catalog.list_instruments(NautilusDataType.FundingRateUpdate)) == 2

    # Idempotent re-run writes 0 new bars and does not raise OSError
    summary_rerun = generate_demo_binance_dataset(
        cat_a,
        symbols=["BTCUSDT", "ETHUSDT"],
        interval="1h",
        days=10,
        start_time=anchor,
        seed=123,
    )
    assert summary_rerun["bars_written"] == 0
    assert summary_rerun["funding_rows_written"] == 0

    # Overwrite mode works cleanly
    summary_overwrite = generate_demo_binance_dataset(
        cat_a,
        symbols=["BTCUSDT"],
        interval="1h",
        days=3,
        start_time=anchor + timedelta(days=1),
        seed=123,
        overwrite=True,
    )
    assert summary_overwrite["bars_written"] == 2 * 72


def test_single_product_and_sandbox_dual_clients(tmp_path: Path) -> None:
    spot_only = build_binance_dual_clients(
        settings=StudioSettings(binance_env="TESTNET", data_dir=tmp_path),
        symbols=["BTCUSDT"],
        enable_spot=True,
        enable_futures=False,
    )
    assert spot_only.spot is not None and spot_only.futures is None
    assert spot_only.spot.exec_routing.default is True
    assert spot_only.spot.exec_routing.venues == [BINANCE_VENUE_STR]

    sandbox = build_binance_dual_clients(
        settings=StudioSettings(binance_env="SANDBOX", data_dir=tmp_path),
        symbols=["BTCUSDT", "SOLUSDT"],
    )
    assert sandbox.is_sandbox is True
    assert sandbox.environment == BinanceEnvironment.LIVE
    assert sandbox.spot is not None
    assert sandbox.spot.data_config.spot_market_data_mode == BinanceSpotMarketDataMode.Json

    builder = LiveNode.builder(
        "STUDIO-SANDBOX-DATA-ONLY",
        TraderId.from_str("STUDIO-002"),
        Environment.LIVE,
    )
    builder = sandbox.attach_to_builder(builder, include_execution=False)
    node = builder.build()
    try:
        assert str(node.trader_id) == "STUDIO-002"
    finally:
        node.dispose()
        del node
        gc.collect()


async def test_connection_unreachable_and_snapshot_spot_fallback() -> None:
    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(failing_handler)) as client:
        res = await test_binance_connection(environment="LIVE", http_client=client)
    assert res["reachable"] is False
    assert res["spot_ok"] is False
    assert res["futures_ok"] is False
    assert res["withdraw_permission_warning"] is False
    assert res["error"] is not None

    def partial_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v3/ticker/bookTicker":
            return httpx.Response(
                200,
                json={"bidPrice": "3200.00", "askPrice": "3201.00", "bidQty": "5", "askQty": "4"},
            )
        if path == "/api/v3/depth":
            return httpx.Response(
                200,
                json={"bids": [["3200.00", "10"]], "asks": [["3201.00", "8"]]},
            )
        if path == "/api/v3/klines":
            return httpx.Response(
                200,
                json=[
                    [1_735_000_000_000, "3190", "3210", "3185", "3200.5", "80", 1_735_000_899_999]
                ],
            )
        return httpx.Response(503, json={"msg": "futures maintenance"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(partial_handler)) as client:
        snap = await fetch_live_market_snapshot("ETHUSDT", environment="LIVE", http_client=client)
    assert snap["spot_bid"] == 3200.0
    assert len(snap["orderbook"]["bids"]) == 1
    assert len(snap["klines"]) == 1
    assert "futures_bbo" in snap["errors"]

