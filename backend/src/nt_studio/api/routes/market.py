"""Market data routes: live/catalog/demo klines with EMA/ATR overlays & Spot/Perp snapshots."""

from __future__ import annotations

import hashlib
import math
import time
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Query, Request

from nt_studio.api.db import now_timestamps, ns_to_iso
from nt_studio.api.schemas import (
    KlineBar,
    KlineInterval,
    MarketKlinesResponse,
    MarketSnapshotResponse,
    OrderBookLevel,
    ProductType,
    TradeMarker,
)
from nt_studio.api.state import StudioAppState

router = APIRouter(prefix="/market", tags=["market"])

_INTERVAL_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
}

_DEMO_BASE_PRICES: dict[str, float] = {
    "BTCUSDT": 94250.0,
    "ETHUSDT": 3340.0,
    "SOLUSDT": 192.5,
    "BNBUSDT": 685.0,
}


def _state(request: Request) -> StudioAppState:
    return request.app.state.studio


def _compute_overlays(
    bars: list[dict[str, Any]],
    *,
    fast_period: int = 21,
    slow_period: int = 55,
    atr_period: int = 14,
    atr_mult: float = 2.2,
) -> list[KlineBar]:
    """Attach EMA(fast/slow) and ATR trailing stop overlay values to each bar."""
    if not bars:
        return []

    k_fast = 2.0 / (fast_period + 1.0)
    k_slow = 2.0 / (slow_period + 1.0)
    ema_fast: float | None = None
    ema_slow: float | None = None
    atr: float | None = None
    prev_close: float | None = None

    result: list[KlineBar] = []
    for idx, b in enumerate(bars):
        o = float(b["open"])
        h = float(b["high"])
        lo = float(b["low"])
        c = float(b["close"])
        v = float(b.get("volume", 0.0))
        t_sec = int(b["time"])
        ts_ns = int(b.get("ts_ns") or t_sec * 1_000_000_000)
        ts_iso = str(b.get("ts_iso") or ns_to_iso(ts_ns))

        ema_fast = c if ema_fast is None else (c * k_fast + ema_fast * (1.0 - k_fast))
        ema_slow = c if ema_slow is None else (c * k_slow + ema_slow * (1.0 - k_slow))

        tr = (
            h - lo
            if prev_close is None
            else max(h - lo, abs(h - prev_close), abs(lo - prev_close))
        )
        atr = tr if atr is None else ((atr * (atr_period - 1) + tr) / atr_period)
        prev_close = c

        atr_stop: float | None = None
        if idx >= atr_period - 1 and atr is not None:
            if ema_fast >= ema_slow:
                atr_stop = round(c - atr_mult * atr, 4)
            else:
                atr_stop = round(c + atr_mult * atr, 4)

        result.append(
            KlineBar(
                time=t_sec,
                ts_ns=str(ts_ns),
                ts_iso=ts_iso,
                open=round(o, 4),
                high=round(h, 4),
                low=round(lo, 4),
                close=round(c, 4),
                volume=round(v, 4),
                ema_fast=round(ema_fast, 4) if idx >= 2 else None,
                ema_slow=round(ema_slow, 4) if idx >= 5 else None,
                atr_stop=atr_stop,
            )
        )
    return result


def _generate_deterministic_demo_bars(
    symbol: str,
    product: ProductType,
    interval: str,
    limit: int,
) -> list[dict[str, Any]]:
    """Generate realistic deterministic OHLCV bars when offline and catalog is empty."""
    step = _INTERVAL_SECONDS.get(interval, 900)
    now_sec = int(time.time())
    end_sec = now_sec - (now_sec % step)
    start_sec = end_sec - (limit - 1) * step

    base = _DEMO_BASE_PRICES.get(symbol.upper(), 100.0)
    if product == "USD_M":
        base *= 1.0007  # slight realistic positive perpetual basis (~7 bps)

    seed_int = int(hashlib.sha256(f"{symbol}:{product}:{interval}".encode()).hexdigest()[:8], 16)
    price = base * (0.97 + ((seed_int % 60) / 1000.0))

    bars: list[dict[str, Any]] = []
    for i in range(limit):
        t_sec = start_sec + i * step
        phase = (seed_int % 97) * 0.13 + i * 0.11
        drift = math.sin(phase) * 0.0022 + math.cos(phase * 0.37) * 0.0014
        shock = math.sin(i * 0.73 + (seed_int % 31)) * 0.0018
        o = price
        c = max(0.01, o * (1.0 + drift + shock))
        wick_up = abs(math.cos(i * 1.17 + seed_int)) * 0.0024 * max(o, c)
        wick_dn = abs(math.sin(i * 1.31 + seed_int)) * 0.0024 * min(o, c)
        h = max(o, c) + wick_up
        lo = max(0.01, min(o, c) - wick_dn)
        vol = round(120.0 + abs(math.sin(phase * 1.9)) * 480.0 + abs(drift) * 40000.0, 3)
        ts_ns = t_sec * 1_000_000_000
        bars.append(
            {
                "time": t_sec,
                "ts_ns": ts_ns,
                "ts_iso": ns_to_iso(ts_ns),
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": vol,
            }
        )
        price = c
    return bars


async def _fetch_binance_live_klines(
    symbol: str,
    product: ProductType,
    interval: str,
    limit: int,
    proxy_url: str | None = None,
) -> list[dict[str, Any]] | None:
    """Fetch public REST klines directly from Binance Spot or USD-M Futures."""
    url = (
        "https://api.binance.com/api/v3/klines"
        if product == "SPOT"
        else "https://fapi.binance.com/fapi/v1/klines"
    )
    params = {"symbol": symbol.upper(), "interval": interval, "limit": min(limit, 1000)}
    try:
        async with httpx.AsyncClient(timeout=3.5, proxy=proxy_url) as client:
            resp = await client.get(url, params=params)
            if resp.status_code != 200:
                return None
            raw = resp.json()
            if not isinstance(raw, list) or not raw:
                return None
            out: list[dict[str, Any]] = []
            for row in raw:
                open_ms = int(row[0])
                t_sec = open_ms // 1000
                ts_ns = open_ms * 1_000_000
                out.append(
                    {
                        "time": t_sec,
                        "ts_ns": ts_ns,
                        "ts_iso": ns_to_iso(ts_ns),
                        "open": float(row[1]),
                        "high": float(row[2]),
                        "low": float(row[3]),
                        "close": float(row[4]),
                        "volume": float(row[5]),
                    }
                )
            return out
    except Exception:
        return None


def _load_catalog_klines(
    catalog_dir: Any,
    symbol: str,
    product: ProductType,
    interval: str,
    limit: int,
) -> list[dict[str, Any]] | None:
    try:
        from nt_studio.binance.etl import load_bars_for_chart

        rows = load_bars_for_chart(
            catalog_dir=catalog_dir,
            symbol=symbol.upper(),
            product=product,
            interval=interval,
            limit=limit,
        )
        if rows:
            return rows
    except Exception:
        pass
    return None


@router.get("/klines", response_model=MarketKlinesResponse)
async def get_market_klines(
    request: Request,
    symbol: str = Query(default="BTCUSDT", min_length=3, max_length=24),
    product: ProductType = Query(default="USD_M"),
    interval: KlineInterval = Query(default="15m"),
    limit: int = Query(default=300, ge=20, le=1000),
) -> MarketKlinesResponse:
    st = _state(request)
    sym = symbol.upper()
    proxy_url = st.settings.proxy_url

    source: Literal["binance_live", "catalog", "demo"] = "demo"
    raw_bars = _load_catalog_klines(st.settings.catalog_dir, sym, product, interval, limit)
    if raw_bars:
        source = "catalog"

    # Prefer live public Binance klines when reachable (fresh up-to-the-second chart)
    live_bars = await _fetch_binance_live_klines(sym, product, interval, limit, proxy_url=proxy_url)
    if live_bars:
        raw_bars = live_bars
        source = "binance_live"

    if not raw_bars:
        raw_bars = _generate_deterministic_demo_bars(sym, product, interval, limit)
        source = "demo"

    bars = _compute_overlays(raw_bars)

    # Overlay strategy execution trade markers from persisted fill ledger
    fills = await st.get_fills(symbol=sym, limit=200)
    markers: list[TradeMarker] = []
    if bars:
        min_time = bars[0].time
        max_time = bars[-1].time
        for f in fills:
            f_sec = int(f.ts_ns) // 1_000_000_000
            if min_time <= f_sec <= max_time:
                markers.append(
                    TradeMarker(
                        time=f_sec,
                        side=f.side,
                        price=f.price,
                        qty=f.qty,
                        text=f"{f.side} {f.qty:g} @ {f.price:.2f}",
                        strategy_id=f.strategy_id,
                        ts_ns=f.ts_ns,
                        ts_iso=f.ts_iso,
                    )
                )

    ts_ns, ts_iso = now_timestamps()
    return MarketKlinesResponse(
        symbol=sym,
        product=product,
        interval=interval,
        source=source,
        bars=bars,
        markers=markers,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


def _demo_market_snapshot(symbol: str) -> MarketSnapshotResponse:
    ts_ns, ts_iso = now_timestamps()
    sym = symbol.upper()
    base = _DEMO_BASE_PRICES.get(sym, 100.0)
    tick = max(0.01, round(base * 0.00008, 4))
    wobble = math.sin(time.time() * 0.6) * tick * 4.0
    spot_mid = base + wobble
    spot_bid = round(spot_mid - tick * 0.5, 4)
    spot_ask = round(spot_mid + tick * 0.5, 4)

    basis_bps = 11.4
    perp_mid = spot_mid * (1.0 + basis_bps / 10000.0)
    perp_bid = round(perp_mid - tick * 0.5, 4)
    perp_ask = round(perp_mid + tick * 0.5, 4)
    mark_price = round(perp_mid, 4)
    index_price = round(spot_mid, 4)
    funding_rate = 0.000145  # 0.0145% per 8h -> ~15.88% annualized
    annual_funding_pct = round(funding_rate * 3.0 * 365.0 * 100.0, 2)

    now_ms = ts_ns // 1_000_000
    eight_hours_ms = 8 * 3600 * 1000
    next_funding_ms = ((now_ms // eight_hours_ms) + 1) * eight_hours_ms

    bids: list[OrderBookLevel] = []
    asks: list[OrderBookLevel] = []
    bid_cum = 0.0
    ask_cum = 0.0
    for lvl in range(1, 16):
        b_px = round(perp_bid - (lvl - 1) * tick, 4)
        a_px = round(perp_ask + (lvl - 1) * tick, 4)
        b_qty = round(0.45 + (lvl * 0.27) % 3.5, 4)
        a_qty = round(0.40 + (lvl * 0.31) % 3.5, 4)
        bid_cum = round(bid_cum + b_qty, 4)
        ask_cum = round(ask_cum + a_qty, 4)
        bids.append(OrderBookLevel(price=b_px, qty=b_qty, total=bid_cum))
        asks.append(OrderBookLevel(price=a_px, qty=a_qty, total=ask_cum))

    return MarketSnapshotResponse(
        symbol=sym,
        source="demo",
        spot_bid=spot_bid,
        spot_ask=spot_ask,
        spot_last=round(spot_mid, 4),
        perp_bid=perp_bid,
        perp_ask=perp_ask,
        perp_last=round(perp_mid, 4),
        mark_price=mark_price,
        index_price=index_price,
        basis_usdt=round(perp_bid - spot_ask, 4),
        basis_bps=round((perp_bid - spot_ask) / spot_ask * 10000.0, 2) if spot_ask > 0 else 0.0,
        funding_rate=funding_rate,
        annual_funding_pct=annual_funding_pct,
        next_funding_time_ms=next_funding_ms,
        next_funding_ms=next_funding_ms,
        bids=bids,
        asks=asks,
        ts_ns=str(ts_ns),
        ts_iso=ts_iso,
    )


@router.get("/snapshot", response_model=MarketSnapshotResponse)
async def get_market_snapshot(
    request: Request,
    symbol: str = Query(default="BTCUSDT", min_length=3, max_length=24),
) -> MarketSnapshotResponse:
    st = _state(request)
    sym = symbol.upper()
    proxy_url = st.settings.proxy_url

    # Prefer sibling `nt_studio.binance.clients.fetch_live_market_snapshot` when available
    try:
        from nt_studio.binance.clients import fetch_live_market_snapshot

        snap = await fetch_live_market_snapshot(
            symbol=sym,
            environment=st.environment,
            proxy_url=proxy_url,
        )
        if isinstance(snap, dict) and snap.get("perp_last"):
            ts_ns, ts_iso = now_timestamps()
            spot_ask = float(snap.get("spot_ask") or snap.get("spot_last") or 0.0)
            perp_bid = float(snap.get("perp_bid") or snap.get("perp_last") or 0.0)
            funding = float(snap.get("funding_rate") or 0.0)
            next_ms = int(snap.get("next_funding_time_ms") or snap.get("next_funding_ms") or 0)
            bids_raw = snap.get("bids") or (snap.get("orderbook") or {}).get("bids") or []
            asks_raw = snap.get("asks") or (snap.get("orderbook") or {}).get("asks") or []
            return MarketSnapshotResponse(
                symbol=sym,
                source="binance_live",
                spot_bid=float(snap.get("spot_bid") or spot_ask),
                spot_ask=spot_ask,
                spot_last=float(snap.get("spot_last") or spot_ask),
                perp_bid=perp_bid,
                perp_ask=float(snap.get("perp_ask") or perp_bid),
                perp_last=float(snap.get("perp_last") or perp_bid),
                mark_price=float(snap.get("mark_price") or perp_bid),
                index_price=float(snap.get("index_price") or spot_ask),
                basis_usdt=round(perp_bid - spot_ask, 4),
                basis_bps=float(
                    snap.get("basis_bps")
                    if snap.get("basis_bps") is not None
                    else (
                        round((perp_bid - spot_ask) / spot_ask * 10000.0, 2)
                        if spot_ask > 0
                        else 0.0
                    )
                ),
                funding_rate=funding,
                annual_funding_pct=float(
                    snap.get("annual_funding_pct")
                    if snap.get("annual_funding_pct") is not None
                    else round(funding * 3.0 * 365.0 * 100.0, 2)
                ),
                next_funding_time_ms=next_ms,
                next_funding_ms=next_ms,
                bids=[OrderBookLevel.model_validate(lvl) for lvl in bids_raw[:20]],
                asks=[OrderBookLevel.model_validate(lvl) for lvl in asks_raw[:20]],
                ts_ns=str(ts_ns),
                ts_iso=ts_iso,
            )
    except Exception:
        pass

    return _demo_market_snapshot(sym)
