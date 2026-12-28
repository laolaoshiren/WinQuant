"""Binance historical data ETL pipeline, ParquetDataCatalog persistence, and demo data generator.

Downloads Spot & USD-M Futures K-lines and historical funding rates from Binance public REST APIs,
converts them into NautilusTrader v2 ``Bar`` / ``FundingRateUpdate`` objects with exact decimal
precision, writes incrementally into ``ParquetDataCatalog`` without interval-overlap crashes, and
provides a deterministic multi-regime synthetic Binance dataset generator for offline backtesting.

All NautilusTrader v2 symbols are imported exclusively through ``nt_studio.compat.nautilus``.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from nt_studio.binance.clients import get_rest_base_urls, resolve_binance_environment
from nt_studio.binance.instruments import (
    bar_type_to_interval,
    build_bar_type,
    get_reference_spec,
    infer_product_from_instrument_id,
    instrument_id_to_binance_symbol,
    interval_to_ms,
    interval_to_ns,
    make_binance_instrument,
    make_futures_instrument,
    make_price_from_decimal,
    make_qty_from_decimal,
    make_spot_instrument,
    normalize_product,
    normalize_raw_symbol,
    product_to_str,
    to_futures_instrument_id,
)
from nt_studio.compat.nautilus import (
    Bar,
    BarType,
    BinanceEnvironment,
    BinanceProductType,
    CryptoPerpetual,
    CurrencyPair,
    FundingRateUpdate,
    InstrumentId,
    NautilusDataType,
    ParquetDataCatalog,
    unix_nanos_to_iso8601,
)

MANIFEST_FILENAME: str = "studio_manifest.json"
SPOT_KLINE_LIMIT_MAX: int = 1000
FUTURES_KLINE_LIMIT_MAX: int = 1000  # Binance supports 1500; 1000 keeps weight=5 instead of 10
FUNDING_RATE_LIMIT_MAX: int = 1000
EIGHT_HOURS_NS: int = 8 * 3600 * 1_000_000_000

ProgressCallback = Callable[[dict[str, Any]], None]


@dataclass(frozen=True, slots=True)
class SyncResult:
    """Summary of an ETL sync or synthetic generation write operation."""

    kind: str  # "bars" or "funding_rates"
    symbol: str
    product: str
    instrument_id: str
    identifier: str
    interval: str | None
    fetched_count: int
    written_count: int
    skipped_existing_count: int
    chunks_written: int
    start_ts_ns: int | None
    end_ts_ns: int | None
    source: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _to_epoch_ms(value: datetime | int | float | str) -> int:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return int(dt.timestamp() * 1000)
    if isinstance(value, str):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return int(dt.timestamp() * 1000)
    num = int(value)
    # Detect nanoseconds vs seconds vs milliseconds
    if num >= 10**16:
        return num // 1_000_000
    if num >= 10**12:
        return num
    return num * 1000


def _to_epoch_ns(value: datetime | int | float | str) -> int:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return int(dt.timestamp() * 1_000_000_000)
    if isinstance(value, str):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return int(dt.timestamp() * 1_000_000_000)
    num = int(value)
    if num >= 10**16:
        return num
    if num >= 10**12:
        return num * 1_000_000
    return num * 1_000_000_000


def _ns_to_iso(ts_ns: int | None) -> str | None:
    if ts_ns is None:
        return None
    try:
        return str(unix_nanos_to_iso8601(int(ts_ns)))
    except Exception:
        return datetime.fromtimestamp(ts_ns / 1_000_000_000, tz=UTC).isoformat()


def _open_catalog(catalog_dir: str | Path) -> ParquetDataCatalog:
    path = Path(catalog_dir).expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True)
    return ParquetDataCatalog(str(path))


def _manifest_path(catalog_dir: str | Path) -> Path:
    return Path(catalog_dir).expanduser().resolve() / MANIFEST_FILENAME


def _read_manifest(catalog_dir: str | Path) -> dict[str, Any]:
    path = _manifest_path(catalog_dir)
    if not path.exists():
        return {"version": 1, "datasets": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("datasets"), dict):
            return raw
    except Exception:
        pass
    return {"version": 1, "datasets": {}}


def _write_manifest(catalog_dir: str | Path, manifest: dict[str, Any]) -> None:
    path = _manifest_path(catalog_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest["updated_at"] = datetime.now(UTC).isoformat()
    payload = json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".studio_manifest.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _update_manifest_entry(
    catalog_dir: str | Path,
    *,
    dataset_key: str,
    entry: dict[str, Any],
) -> None:
    manifest = _read_manifest(catalog_dir)
    manifest["datasets"][dataset_key] = {
        **entry,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    _write_manifest(catalog_dir, manifest)


def partition_non_overlapping(
    items: Sequence[Any],
    existing_intervals: Sequence[tuple[int, int]],
) -> tuple[list[list[Any]], int]:
    """Partition sorted records into maximal contiguous chunks strictly outside existing intervals.

    Returns ``(chunks, skipped_count)``. Each returned chunk has a ``(min_ts_init, max_ts_init)``
    span that is provably disjoint from every ``(start, end)`` in ``existing_intervals``, so
    writing each chunk to ``ParquetDataCatalog`` will never fail with an overlap ``OSError``.
    """
    if not items:
        return [], 0
    if not existing_intervals:
        return [list(items)], 0

    # Merge any touching/overlapping existing intervals and sort ascending
    sorted_existing = sorted((int(s), int(e)) for s, e in existing_intervals)
    merged: list[tuple[int, int]] = []
    for start, end in sorted_existing:
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))

    chunks: list[list[Any]] = []
    current_chunk: list[Any] = []
    skipped = 0
    interval_idx = 0
    n_intervals = len(merged)

    for item in items:
        ts = int(item.ts_init)
        # Advance past existing intervals that end strictly before ts
        while interval_idx < n_intervals and merged[interval_idx][1] < ts:
            if current_chunk:
                chunks.append(current_chunk)
                current_chunk = []
            interval_idx += 1

        if interval_idx < n_intervals:
            ex_start, ex_end = merged[interval_idx]
            if ex_start <= ts <= ex_end:
                # Overlaps an existing written interval: close any prior gap chunk and skip item
                if current_chunk:
                    chunks.append(current_chunk)
                    current_chunk = []
                skipped += 1
                continue

        current_chunk.append(item)

    if current_chunk:
        chunks.append(current_chunk)

    return chunks, skipped


def klines_to_bars(
    raw_klines: Sequence[Sequence[Any]],
    instrument: CurrencyPair | CryptoPerpetual,
    bar_type: BarType,
    *,
    skip_unclosed: bool = True,
    now_ms: int | None = None,
) -> list[Bar]:
    """Convert raw Binance REST kline arrays into sorted, deduplicated Nautilus v2 ``Bar`` objects.

    Uses exact ``Decimal`` parsing quantized to ``instrument.price_precision`` and
    ``instrument.size_precision``. Sets ``ts_event = close_time_ms * 1e6`` and
    ``ts_init = (close_time_ms + 1) * 1e6`` to match NautilusTrader's Binance JSON REST contract.
    """
    cutoff_ms = int(time.time() * 1000) if now_ms is None else now_ms
    by_ts_init: dict[int, Bar] = {}

    for row in raw_klines:
        if len(row) < 7:
            continue
        close_ms = int(row[6])
        if skip_unclosed and close_ms > cutoff_ms:
            continue

        o_dec = Decimal(str(row[1]))
        h_dec = Decimal(str(row[2]))
        l_dec = Decimal(str(row[3]))
        c_dec = Decimal(str(row[4]))
        v_dec = Decimal(str(row[5]))

        # Preserve OHLC invariants after rounding
        h_dec = max(h_dec, o_dec, c_dec)
        l_dec = min(l_dec, o_dec, c_dec)
        if v_dec < Decimal(0):
            v_dec = Decimal(0)

        open_px = make_price_from_decimal(instrument, o_dec)
        high_px = make_price_from_decimal(instrument, h_dec)
        low_px = make_price_from_decimal(instrument, l_dec)
        close_px = make_price_from_decimal(instrument, c_dec)
        volume_qty = make_qty_from_decimal(instrument, v_dec)

        # Ensure Price-level OHLC invariants hold even after tick rounding
        if high_px < open_px:
            high_px = open_px
        if high_px < close_px:
            high_px = close_px
        if low_px > open_px:
            low_px = open_px
        if low_px > close_px:
            low_px = close_px

        ts_event = close_ms * 1_000_000
        ts_init = (close_ms + 1) * 1_000_000

        by_ts_init[ts_init] = Bar(
            bar_type=bar_type,
            open=open_px,
            high=high_px,
            low=low_px,
            close=close_px,
            volume=volume_qty,
            ts_event=ts_event,
            ts_init=ts_init,
        )

    return [by_ts_init[k] for k in sorted(by_ts_init)]


def funding_records_to_updates(
    raw_records: Sequence[Mapping[str, Any]],
    instrument_id: InstrumentId,
) -> list[FundingRateUpdate]:
    """Convert ``/fapi/v1/fundingRate`` records into sorted ``FundingRateUpdate`` objects."""
    by_ts_init: dict[int, FundingRateUpdate] = {}
    for row in raw_records:
        if "fundingTime" not in row or "fundingRate" not in row:
            continue
        ts_ms = int(row["fundingTime"])
        ts_ns = ts_ms * 1_000_000
        rate = Decimal(str(row["fundingRate"]))
        by_ts_init[ts_ns] = FundingRateUpdate(
            instrument_id=instrument_id,
            rate=rate,
            ts_event=ts_ns,
            ts_init=ts_ns,
        )
    return [by_ts_init[k] for k in sorted(by_ts_init)]


class BinanceHistoricalETL:
    """Async historical K-line and funding-rate downloader writing into ``ParquetDataCatalog``."""

    def __init__(
        self,
        catalog_dir: str | Path,
        *,
        environment: str | BinanceEnvironment = "LIVE",
        proxy_url: str | None = None,
        us: bool = False,
        timeout_secs: float = 15.0,
        max_retries: int = 5,
        initial_backoff_secs: float = 0.5,
        max_backoff_secs: float = 30.0,
        weight_soft_limit_spot: int = 1000,
        weight_soft_limit_futures: int = 2000,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.catalog_dir = Path(catalog_dir).expanduser().resolve()
        self.catalog_dir.mkdir(parents=True, exist_ok=True)
        self.binance_env, self.environment_name, _ = resolve_binance_environment(environment)
        self.spot_base_url, self.futures_base_url = get_rest_base_urls(self.binance_env, us=us)
        self.proxy_url = proxy_url or None
        self.timeout_secs = timeout_secs
        self.max_retries = max_retries
        self.initial_backoff_secs = initial_backoff_secs
        self.max_backoff_secs = max_backoff_secs
        self.weight_soft_limit_spot = weight_soft_limit_spot
        self.weight_soft_limit_futures = weight_soft_limit_futures
        self._external_client = http_client

    async def _request_with_backoff(
        self,
        client: httpx.AsyncClient,
        url: str,
        params: dict[str, Any],
        *,
        weight_soft_limit: int,
    ) -> Any:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = await client.get(url, params=params)
                # Gentle pacing if Binance reports high rolling weight usage
                used_weight_hdr = resp.headers.get("X-MBX-USED-WEIGHT-1M")
                if used_weight_hdr and used_weight_hdr.isdigit():
                    used_weight = int(used_weight_hdr)
                    if used_weight >= weight_soft_limit:
                        await asyncio.sleep(min(2.0, self.initial_backoff_secs * 2))

                if resp.status_code in (418, 429) or resp.status_code >= 500:
                    retry_after_hdr = resp.headers.get("Retry-After")
                    if retry_after_hdr:
                        try:
                            delay = float(retry_after_hdr)
                        except ValueError:
                            delay = self.initial_backoff_secs * (2**attempt)
                    else:
                        delay = self.initial_backoff_secs * (2**attempt)
                    delay = min(delay, self.max_backoff_secs)
                    if attempt < self.max_retries:
                        await asyncio.sleep(delay)
                        continue
                    resp.raise_for_status()

                resp.raise_for_status()
                return resp.json()
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt >= self.max_retries:
                    raise
                delay = min(self.initial_backoff_secs * (2**attempt), self.max_backoff_secs)
                await asyncio.sleep(delay)
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                raise

        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"Exhausted retries requesting {url}")

    async def fetch_klines(
        self,
        symbol: str,
        product: str | BinanceProductType,
        interval: str,
        start: datetime | int | str,
        end: datetime | int | str,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> list[list[Any]]:
        """Paginate Binance REST K-lines from ``start`` through ``end`` (inclusive)."""
        raw_symbol = normalize_raw_symbol(symbol)
        resolved_product = normalize_product(product)
        step_ms = interval_to_ms(interval)
        start_ms = _to_epoch_ms(start)
        end_ms = _to_epoch_ms(end)
        if end_ms < start_ms:
            raise ValueError("end timestamp must be >= start timestamp.")

        if resolved_product == BinanceProductType.SPOT:
            url = f"{self.spot_base_url}/api/v3/klines"
            limit = SPOT_KLINE_LIMIT_MAX
            weight_limit = self.weight_soft_limit_spot
        else:
            url = f"{self.futures_base_url}/fapi/v1/klines"
            limit = FUTURES_KLINE_LIMIT_MAX
            weight_limit = self.weight_soft_limit_futures

        owns_client = self._external_client is None
        client = self._external_client or httpx.AsyncClient(
            proxy=self.proxy_url,
            timeout=httpx.Timeout(self.timeout_secs),
        )

        rows: list[list[Any]] = []
        cursor_ms = start_ms
        total_span = max(1, end_ms - start_ms)
        page = 0

        try:
            while cursor_ms <= end_ms:
                page += 1
                batch = await self._request_with_backoff(
                    client,
                    url,
                    {
                        "symbol": raw_symbol,
                        "interval": interval,
                        "startTime": cursor_ms,
                        "endTime": end_ms,
                        "limit": limit,
                    },
                    weight_soft_limit=weight_limit,
                )
                if not isinstance(batch, list) or not batch:
                    break

                rows.extend(batch)
                last_open_ms = int(batch[-1][0])
                next_cursor = max(last_open_ms + step_ms, int(batch[-1][6]) + 1)

                if progress_callback is not None:
                    pct = min(99.0, ((last_open_ms - start_ms) / total_span) * 100.0)
                    progress_callback(
                        {
                            "stage": "fetch_klines",
                            "symbol": raw_symbol,
                            "product": product_to_str(resolved_product),
                            "interval": interval,
                            "page": page,
                            "rows_fetched": len(rows),
                            "progress_pct": round(pct, 1),
                        }
                    )

                if next_cursor <= cursor_ms or len(batch) < limit:
                    break
                cursor_ms = next_cursor
        finally:
            if owns_client:
                await client.aclose()

        return rows

    async def fetch_funding_rates(
        self,
        symbol: str,
        start: datetime | int | str,
        end: datetime | int | str,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> list[dict[str, Any]]:
        """Paginate Binance USD-M Futures historical funding rates from ``/fapi/v1/fundingRate``."""
        raw_symbol = normalize_raw_symbol(symbol)
        start_ms = _to_epoch_ms(start)
        end_ms = _to_epoch_ms(end)
        if end_ms < start_ms:
            raise ValueError("end timestamp must be >= start timestamp.")

        url = f"{self.futures_base_url}/fapi/v1/fundingRate"
        owns_client = self._external_client is None
        client = self._external_client or httpx.AsyncClient(
            proxy=self.proxy_url,
            timeout=httpx.Timeout(self.timeout_secs),
        )

        rows: list[dict[str, Any]] = []
        cursor_ms = start_ms
        total_span = max(1, end_ms - start_ms)
        page = 0

        try:
            while cursor_ms <= end_ms:
                page += 1
                batch = await self._request_with_backoff(
                    client,
                    url,
                    {
                        "symbol": raw_symbol,
                        "startTime": cursor_ms,
                        "endTime": end_ms,
                        "limit": FUNDING_RATE_LIMIT_MAX,
                    },
                    weight_soft_limit=self.weight_soft_limit_futures,
                )
                if not isinstance(batch, list) or not batch:
                    break

                rows.extend(batch)
                last_time_ms = int(batch[-1]["fundingTime"])
                next_cursor = last_time_ms + 1

                if progress_callback is not None:
                    pct = min(99.0, ((last_time_ms - start_ms) / total_span) * 100.0)
                    progress_callback(
                        {
                            "stage": "fetch_funding_rates",
                            "symbol": raw_symbol,
                            "product": "USD_M",
                            "page": page,
                            "rows_fetched": len(rows),
                            "progress_pct": round(pct, 1),
                        }
                    )

                if next_cursor <= cursor_ms or len(batch) < FUNDING_RATE_LIMIT_MAX:
                    break
                cursor_ms = next_cursor
        finally:
            if owns_client:
                await client.aclose()

        return rows

    def write_bars_incremental(
        self,
        bars: Sequence[Bar],
        instrument: CurrencyPair | CryptoPerpetual,
        bar_type: BarType,
        *,
        source: str = "binance_rest",
        overwrite: bool = False,
    ) -> SyncResult:
        """Write sorted ``Bar`` objects into ``ParquetDataCatalog`` without overlapping crashes."""
        catalog = _open_catalog(self.catalog_dir)
        catalog.write_instruments([instrument])

        # Ensure strictly sorted & deduplicated by ts_init
        dedup: dict[int, Bar] = {int(b.ts_init): b for b in bars}
        ordered = [dedup[k] for k in sorted(dedup)]

        identifier = str(bar_type)
        raw_symbol = instrument_id_to_binance_symbol(instrument.id)
        prod_str = product_to_str(infer_product_from_instrument_id(instrument.id))
        interval = bar_type_to_interval(bar_type)

        if not ordered:
            intervals = catalog.get_intervals(NautilusDataType.Bar, identifier)
            start_ns = intervals[0][0] if intervals else None
            end_ns = intervals[-1][1] if intervals else None
            return SyncResult(
                kind="bars",
                symbol=raw_symbol,
                product=prod_str,
                instrument_id=str(instrument.id),
                identifier=identifier,
                interval=interval,
                fetched_count=0,
                written_count=0,
                skipped_existing_count=0,
                chunks_written=0,
                start_ts_ns=start_ns,
                end_ts_ns=end_ns,
                source=source,
            )

        if overwrite:
            catalog.delete_data_range(
                NautilusDataType.Bar,
                identifier=identifier,
                start=int(ordered[0].ts_init),
                end=int(ordered[-1].ts_init),
            )

        existing_intervals = catalog.get_intervals(NautilusDataType.Bar, identifier)
        chunks, skipped = partition_non_overlapping(ordered, existing_intervals)

        written = 0
        for chunk in chunks:
            catalog.write_bars(chunk)
            written += len(chunk)

        final_intervals = catalog.get_intervals(NautilusDataType.Bar, identifier)
        start_ns = final_intervals[0][0] if final_intervals else int(ordered[0].ts_init)
        end_ns = final_intervals[-1][1] if final_intervals else int(ordered[-1].ts_init)

        # Count bars across stored files via catalog query
        total_bars = len(catalog.query_bars(identifiers=[identifier]))
        _update_manifest_entry(
            self.catalog_dir,
            dataset_key=f"bars:{identifier}",
            entry={
                "kind": "bars",
                "symbol": raw_symbol,
                "product": prod_str,
                "instrument_id": str(instrument.id),
                "bar_type": identifier,
                "interval": interval,
                "bar_count": total_bars,
                "start_ts_ns": start_ns,
                "start_ts_iso": _ns_to_iso(start_ns),
                "end_ts_ns": end_ns,
                "end_ts_iso": _ns_to_iso(end_ns),
                "source": source,
            },
        )

        return SyncResult(
            kind="bars",
            symbol=raw_symbol,
            product=prod_str,
            instrument_id=str(instrument.id),
            identifier=identifier,
            interval=interval,
            fetched_count=len(ordered),
            written_count=written,
            skipped_existing_count=skipped,
            chunks_written=len(chunks),
            start_ts_ns=start_ns,
            end_ts_ns=end_ns,
            source=source,
        )

    def write_funding_rates_incremental(
        self,
        updates: Sequence[FundingRateUpdate],
        instrument: CryptoPerpetual,
        *,
        source: str = "binance_rest",
        overwrite: bool = False,
    ) -> SyncResult:
        """Write ``FundingRateUpdate`` records incrementally into ``ParquetDataCatalog``."""
        catalog = _open_catalog(self.catalog_dir)
        catalog.write_instruments([instrument])

        dedup: dict[int, FundingRateUpdate] = {int(u.ts_init): u for u in updates}
        ordered = [dedup[k] for k in sorted(dedup)]

        identifier = str(instrument.id)
        raw_symbol = instrument_id_to_binance_symbol(instrument.id)

        if not ordered:
            intervals = catalog.get_intervals(NautilusDataType.FundingRateUpdate, identifier)
            start_ns = intervals[0][0] if intervals else None
            end_ns = intervals[-1][1] if intervals else None
            return SyncResult(
                kind="funding_rates",
                symbol=raw_symbol,
                product="USD_M",
                instrument_id=identifier,
                identifier=identifier,
                interval="8h",
                fetched_count=0,
                written_count=0,
                skipped_existing_count=0,
                chunks_written=0,
                start_ts_ns=start_ns,
                end_ts_ns=end_ns,
                source=source,
            )

        if overwrite:
            catalog.delete_data_range(
                NautilusDataType.FundingRateUpdate,
                identifier=identifier,
                start=int(ordered[0].ts_init),
                end=int(ordered[-1].ts_init),
            )

        existing_intervals = catalog.get_intervals(NautilusDataType.FundingRateUpdate, identifier)
        chunks, skipped = partition_non_overlapping(ordered, existing_intervals)

        written = 0
        for chunk in chunks:
            catalog.write_funding_rate_updates(chunk)
            written += len(chunk)

        final_intervals = catalog.get_intervals(NautilusDataType.FundingRateUpdate, identifier)
        start_ns = final_intervals[0][0] if final_intervals else int(ordered[0].ts_init)
        end_ns = final_intervals[-1][1] if final_intervals else int(ordered[-1].ts_init)

        total_rows = len(catalog.query_funding_rate_updates(identifiers=[identifier]))
        _update_manifest_entry(
            self.catalog_dir,
            dataset_key=f"funding_rates:{identifier}",
            entry={
                "kind": "funding_rates",
                "symbol": raw_symbol,
                "product": "USD_M",
                "instrument_id": identifier,
                "bar_type": f"{identifier}-FUNDING",
                "interval": "8h",
                "bar_count": total_rows,
                "start_ts_ns": start_ns,
                "start_ts_iso": _ns_to_iso(start_ns),
                "end_ts_ns": end_ns,
                "end_ts_iso": _ns_to_iso(end_ns),
                "source": source,
            },
        )

        return SyncResult(
            kind="funding_rates",
            symbol=raw_symbol,
            product="USD_M",
            instrument_id=identifier,
            identifier=identifier,
            interval="8h",
            fetched_count=len(ordered),
            written_count=written,
            skipped_existing_count=skipped,
            chunks_written=len(chunks),
            start_ts_ns=start_ns,
            end_ts_ns=end_ns,
            source=source,
        )

    async def sync_bars(
        self,
        symbol: str,
        product: str | BinanceProductType,
        interval: str,
        start: datetime | int | str,
        end: datetime | int | str,
        *,
        instrument: CurrencyPair | CryptoPerpetual | None = None,
        overwrite: bool = False,
        skip_unclosed: bool = True,
        progress_callback: ProgressCallback | None = None,
    ) -> SyncResult:
        """Download Binance klines and incrementally persist ``Bar`` records to catalog."""
        raw_symbol = normalize_raw_symbol(symbol)
        resolved_product = normalize_product(product)
        inst = instrument or make_binance_instrument(raw_symbol, resolved_product)
        bar_type = build_bar_type(inst.id, interval, product=resolved_product)

        raw_klines = await self.fetch_klines(
            raw_symbol,
            resolved_product,
            interval,
            start,
            end,
            progress_callback=progress_callback,
        )
        bars = klines_to_bars(raw_klines, inst, bar_type, skip_unclosed=skip_unclosed)
        return self.write_bars_incremental(
            bars,
            inst,
            bar_type,
            source="binance_rest",
            overwrite=overwrite,
        )

    async def sync_funding_rates(
        self,
        symbol: str,
        start: datetime | int | str,
        end: datetime | int | str,
        *,
        instrument: CryptoPerpetual | None = None,
        overwrite: bool = False,
        progress_callback: ProgressCallback | None = None,
    ) -> SyncResult:
        """Download Binance USD-M funding rates and incrementally persist to catalog."""
        raw_symbol = normalize_raw_symbol(symbol)
        inst = instrument or make_futures_instrument(raw_symbol)
        raw_records = await self.fetch_funding_rates(
            raw_symbol,
            start,
            end,
            progress_callback=progress_callback,
        )
        updates = funding_records_to_updates(raw_records, inst.id)
        return self.write_funding_rates_incremental(
            updates,
            inst,
            source="binance_rest",
            overwrite=overwrite,
        )

    async def sync_symbol_bundle(
        self,
        symbol: str,
        interval: str,
        start: datetime | int | str,
        end: datetime | int | str,
        *,
        include_spot: bool = True,
        include_futures: bool = True,
        include_funding: bool = True,
        overwrite: bool = False,
        progress_callback: ProgressCallback | None = None,
    ) -> dict[str, SyncResult]:
        """Sync Spot bars, USD-M Futures bars, and Funding Rates for a single symbol."""
        results: dict[str, SyncResult] = {}
        if include_spot:
            results["spot_bars"] = await self.sync_bars(
                symbol,
                BinanceProductType.SPOT,
                interval,
                start,
                end,
                overwrite=overwrite,
                progress_callback=progress_callback,
            )
        if include_futures:
            results["futures_bars"] = await self.sync_bars(
                symbol,
                BinanceProductType.USD_M,
                interval,
                start,
                end,
                overwrite=overwrite,
                progress_callback=progress_callback,
            )
        if include_funding and include_futures:
            results["funding_rates"] = await self.sync_funding_rates(
                symbol,
                start,
                end,
                overwrite=overwrite,
                progress_callback=progress_callback,
            )
        return results


def _directory_size_bytes(file_paths: Sequence[str]) -> int:
    total = 0
    for fp in file_paths:
        try:
            total += Path(fp).stat().st_size
        except OSError:
            continue
    return total


def list_catalog_datasets(catalog_dir: str | Path) -> list[dict[str, Any]]:
    """List all Bar and FundingRate datasets in ``catalog_dir`` enriched with manifest metadata."""
    root = Path(catalog_dir).expanduser().resolve()
    if not root.exists():
        return []

    catalog = ParquetDataCatalog(str(root))
    manifest_datasets = _read_manifest(root).get("datasets", {})
    datasets: list[dict[str, Any]] = []

    for bar_type_str in sorted(catalog.list_instruments(NautilusDataType.Bar)):
        intervals = catalog.get_intervals(NautilusDataType.Bar, bar_type_str)
        files = catalog.list_parquet_files(NautilusDataType.Bar, bar_type_str)
        bt = BarType.from_str(bar_type_str)
        inst_id = str(bt.instrument_id)
        symbol = instrument_id_to_binance_symbol(bt.instrument_id)
        product = product_to_str(infer_product_from_instrument_id(bt.instrument_id))
        interval = bar_type_to_interval(bt)

        meta = manifest_datasets.get(f"bars:{bar_type_str}", {})
        start_ns = intervals[0][0] if intervals else meta.get("start_ts_ns")
        end_ns = intervals[-1][1] if intervals else meta.get("end_ts_ns")
        if isinstance(meta.get("bar_count"), int):
            bar_count = meta["bar_count"]
        else:
            bar_count = len(catalog.query_bars(identifiers=[bar_type_str]))

        datasets.append(
            {
                "kind": "bars",
                "symbol": symbol,
                "product": product,
                "instrument_id": inst_id,
                "bar_type": bar_type_str,
                "interval": interval,
                "bar_count": bar_count,
                "start_ts_ns": start_ns,
                "start_ts_iso": _ns_to_iso(start_ns),
                "end_ts_ns": end_ns,
                "end_ts_iso": _ns_to_iso(end_ns),
                "file_count": len(files),
                "file_size_bytes": _directory_size_bytes(files),
                "source": str(meta.get("source", "catalog")),
                "updated_at": meta.get("updated_at"),
            }
        )

    for inst_id_str in sorted(catalog.list_instruments(NautilusDataType.FundingRateUpdate)):
        intervals = catalog.get_intervals(NautilusDataType.FundingRateUpdate, inst_id_str)
        files = catalog.list_parquet_files(NautilusDataType.FundingRateUpdate, inst_id_str)
        symbol = instrument_id_to_binance_symbol(inst_id_str)
        meta = manifest_datasets.get(f"funding_rates:{inst_id_str}", {})
        start_ns = intervals[0][0] if intervals else meta.get("start_ts_ns")
        end_ns = intervals[-1][1] if intervals else meta.get("end_ts_ns")
        if isinstance(meta.get("bar_count"), int):
            row_count = meta["bar_count"]
        else:
            row_count = len(catalog.query_funding_rate_updates(identifiers=[inst_id_str]))

        datasets.append(
            {
                "kind": "funding_rates",
                "symbol": symbol,
                "product": "USD_M",
                "instrument_id": inst_id_str,
                "bar_type": f"{inst_id_str}-FUNDING",
                "interval": "8h",
                "bar_count": row_count,
                "start_ts_ns": start_ns,
                "start_ts_iso": _ns_to_iso(start_ns),
                "end_ts_ns": end_ns,
                "end_ts_iso": _ns_to_iso(end_ns),
                "file_count": len(files),
                "file_size_bytes": _directory_size_bytes(files),
                "source": str(meta.get("source", "catalog")),
                "updated_at": meta.get("updated_at"),
            }
        )

    datasets.sort(key=lambda d: (d["symbol"], d["product"], d["kind"], d["interval"]))
    return datasets


def load_bars_for_chart(
    catalog_dir: str | Path,
    symbol: str,
    product: str | BinanceProductType = "USD_M",
    interval: str = "1h",
    limit: int = 300,
    *,
    start: datetime | int | str | None = None,
    end: datetime | int | str | None = None,
) -> list[dict[str, Any]]:
    """Load bars from ``ParquetDataCatalog`` formatted for Lightweight Charts rendering."""
    root = Path(catalog_dir).expanduser().resolve()
    if not root.exists():
        return []

    bar_type = build_bar_type(symbol, interval, product=product)
    catalog = ParquetDataCatalog(str(root))
    start_ns = _to_epoch_ns(start) if start is not None else None
    end_ns = _to_epoch_ns(end) if end is not None else None

    bars = catalog.query_bars(
        identifiers=[str(bar_type)],
        start=start_ns,
        end=end_ns,
    )
    if not bars:
        return []

    bars.sort(key=lambda b: int(b.ts_init))
    if limit > 0 and len(bars) > limit:
        bars = bars[-limit:]

    interval_sec = interval_to_ms(interval) // 1000
    result: list[dict[str, Any]] = []
    for bar in bars:
        ts_event_ns = int(bar.ts_event)
        ts_init_ns = int(bar.ts_init)
        # Lightweight Charts bar timestamp in Unix seconds (open time aligned to interval boundary)
        open_sec = max(0, (ts_init_ns // 1_000_000_000) - interval_sec)
        result.append(
            {
                "time": open_sec,
                "open": float(bar.open.as_double()),
                "high": float(bar.high.as_double()),
                "low": float(bar.low.as_double()),
                "close": float(bar.close.as_double()),
                "volume": float(bar.volume.as_double()),
                "ts_ns": ts_event_ns,
                "ts_event_ns": ts_event_ns,
                "ts_init_ns": ts_init_ns,
                "ts_iso": _ns_to_iso(ts_event_ns) or "",
            }
        )
    return result


def load_funding_rates(
    catalog_dir: str | Path,
    symbol: str,
    *,
    limit: int | None = None,
    start: datetime | int | str | None = None,
    end: datetime | int | str | None = None,
) -> list[dict[str, Any]]:
    """Load persisted USD-M ``FundingRateUpdate`` rows from ``ParquetDataCatalog``."""
    root = Path(catalog_dir).expanduser().resolve()
    if not root.exists():
        return []

    inst_id = to_futures_instrument_id(symbol)
    catalog = ParquetDataCatalog(str(root))
    start_ns = _to_epoch_ns(start) if start is not None else None
    end_ns = _to_epoch_ns(end) if end is not None else None

    updates = catalog.query_funding_rate_updates(
        identifiers=[str(inst_id)],
        start=start_ns,
        end=end_ns,
    )
    updates.sort(key=lambda u: int(u.ts_init))
    if limit is not None and limit > 0 and len(updates) > limit:
        updates = updates[-limit:]

    rows: list[dict[str, Any]] = []
    for upd in updates:
        ts_ns = int(upd.ts_event)
        rate_dec = Decimal(str(upd.rate))
        rows.append(
            {
                "instrument_id": str(upd.instrument_id),
                "symbol": instrument_id_to_binance_symbol(upd.instrument_id),
                "funding_rate": str(rate_dec),
                "annual_funding_pct": float(
                    (rate_dec * Decimal(3 * 365 * 100)).quantize(Decimal("0.01"))
                ),
                "ts_ns": ts_ns,
                "ts_iso": _ns_to_iso(ts_ns) or "",
            }
        )
    return rows


# Multi-regime parameters:
# (duration_fraction, annualized_drift, annualized_vol, base_funding_8h, basis_bps, vol_mult)
_MARKET_REGIMES: tuple[tuple[float, float, float, float, float, float], ...] = (
    # Calm accumulation (positive carry, low vol)
    (0.22, 0.15, 0.35, 0.00015, 7.0, 0.9),
    # Strong bull breakout (high efficiency, elevated funding & positive basis)
    (0.28, 1.35, 0.62, 0.00038, 22.0, 2.1),
    # Sideways chop (mean-reverting noise, tests breakout regime filter)
    (0.22, 0.00, 0.45, 0.00010, 4.0, 0.8),
    # Sharp risk-off selloff (negative trend, negative basis & funding, tests short & carry exit)
    (0.16, -1.25, 0.78, -0.00018, -14.0, 2.4),
    # Post-crash recovery & basis normalization
    (0.12, 0.65, 0.48, 0.00022, 12.0, 1.4),
)


def _regime_at_progress(progress: float) -> tuple[float, float, float, float, float]:
    acc = 0.0
    for frac, drift, vol, funding_8h, basis_bps, vol_mult in _MARKET_REGIMES:
        acc += frac
        if progress <= acc:
            return drift, vol, funding_8h, basis_bps, vol_mult
    _, drift, vol, funding_8h, basis_bps, vol_mult = _MARKET_REGIMES[-1]
    return drift, vol, funding_8h, basis_bps, vol_mult


def generate_demo_binance_dataset(
    catalog_dir: str | Path,
    symbols: Sequence[str] = ("BTCUSDT", "ETHUSDT", "SOLUSDT"),
    *,
    interval: str = "1h",
    days: int = 90,
    start_time: datetime | None = None,
    seed: int = 42,
    include_spot: bool = True,
    include_futures: bool = True,
    include_funding: bool = True,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Generate a deterministic realistic multi-month Spot + USD-M Futures Binance dataset.

    Produces correlated Spot & USD-M Perpetual OHLCV bars plus aligned 8-hour UTC funding rates
    across multiple market regimes (calm carry, trending bull breakout, choppy range, risk-off
    crash, recovery), writes everything into ``ParquetDataCatalog``, and updates the catalog
    manifest for instant offline backtesting and UI visualization.
    """
    if days < 1:
        raise ValueError(f"days must be >= 1, got {days}")

    step_ns = interval_to_ns(interval)
    step_secs = step_ns / 1_000_000_000.0
    bars_per_year = (365.0 * 86400.0) / step_secs
    total_bars = max(1, int((days * 86400) // int(step_secs)))

    if start_time is None:
        # Deterministic midnight-UTC anchor so repeated runs with the same args are identical
        anchor = datetime(2025, 10, 1, 0, 0, 0, tzinfo=UTC)
    else:
        anchor = start_time if start_time.tzinfo is not None else start_time.replace(tzinfo=UTC)
        anchor = anchor.replace(minute=0, second=0, microsecond=0)

    start_ns = int(anchor.timestamp() * 1_000_000_000)
    etl = BinanceHistoricalETL(catalog_dir)

    summary_symbols: dict[str, dict[str, Any]] = {}
    total_bars_written = 0
    total_funding_written = 0

    # Generate a shared market factor so BTC/ETH/SOL stay realistically correlated
    master_rng = random.Random(seed)
    market_shocks = [master_rng.gauss(0.0, 1.0) for _ in range(total_bars)]

    for sym_idx, sym in enumerate(symbols):
        raw_symbol = normalize_raw_symbol(sym)
        spec = get_reference_spec(raw_symbol)
        rng = random.Random(seed * 1009 + sym_idx * 97)

        spot_inst = make_spot_instrument(raw_symbol)
        futures_inst = make_futures_instrument(raw_symbol)
        spot_bar_type = build_bar_type(spot_inst.id, interval, product=BinanceProductType.SPOT)
        futures_bar_type = build_bar_type(
            futures_inst.id, interval, product=BinanceProductType.USD_M
        )

        # Higher beta for alts than BTC
        beta = 1.0 if raw_symbol == "BTCUSDT" else (1.18 if raw_symbol == "ETHUSDT" else 1.45)
        base_volume_usdt = (
            18_000_000.0
            if raw_symbol == "BTCUSDT"
            else (9_500_000.0 if raw_symbol == "ETHUSDT" else 4_000_000.0)
        ) * (step_secs / 3600.0)

        spot_price = float(spec.reference_price)
        basis_bps_state = 8.0
        spot_bars: list[Bar] = []
        futures_bars: list[Bar] = []
        funding_updates: list[FundingRateUpdate] = []
        seen_funding_ts: set[int] = set()

        for i in range(total_bars):
            progress = i / max(1, total_bars - 1)
            drift, vol, target_funding_8h, target_basis_bps, vol_mult = _regime_at_progress(
                progress
            )

            dt_year = 1.0 / bars_per_year
            step_vol = vol * beta * math.sqrt(dt_year)
            # Combine correlated market factor (70%) + idiosyncratic shock (30%)
            z = 0.72 * market_shocks[i] + 0.69 * rng.gauss(0.0, 1.0)
            log_ret = (drift * beta - 0.5 * (vol * beta) ** 2) * dt_year + step_vol * z

            spot_open = spot_price
            spot_close = max(spot_open * math.exp(log_ret), float(spec.reference_price) * 0.15)
            wick_up = abs(rng.gauss(0.0, step_vol * 0.65))
            wick_dn = abs(rng.gauss(0.0, step_vol * 0.65))
            spot_high = max(spot_open, spot_close) * (1.0 + wick_up)
            spot_low = min(spot_open, spot_close) * max(0.01, 1.0 - wick_dn)

            # Smoothly mean-reverting basis in bps correlated with regime & return momentum
            basis_bps_state = (
                0.86 * basis_bps_state
                + 0.14 * target_basis_bps
                + log_ret * 220.0
                + rng.gauss(0.0, 1.4)
            )
            basis_bps_state = max(-45.0, min(65.0, basis_bps_state))
            basis_mult = 1.0 + (basis_bps_state / 10_000.0)

            fut_open = spot_open * (1.0 + (basis_bps_state * 0.98) / 10_000.0)
            fut_close = spot_close * basis_mult
            fut_wick_hi = spot_high * basis_mult * (1.0 + abs(rng.gauss(0, 0.0004)))
            fut_wick_lo = spot_low * basis_mult * max(0.01, 1.0 - abs(rng.gauss(0, 0.0004)))
            fut_high = max(fut_open, fut_close, fut_wick_hi)
            fut_low = min(fut_open, fut_close, fut_wick_lo)

            notional_vol = base_volume_usdt * vol_mult * math.exp(rng.gauss(0.0, 0.35))
            spot_vol = max(0.001, notional_vol / max(spot_close, 1e-6))
            fut_vol = spot_vol * (1.75 + abs(rng.gauss(0.0, 0.25)))

            bar_open_ns = start_ns + i * step_ns
            ts_init = bar_open_ns + step_ns
            ts_event = ts_init - 1_000_000  # 1ms before close boundary (matches Binance REST JSON)

            if include_spot:
                s_o = make_price_from_decimal(spot_inst, Decimal(f"{spot_open:.8f}"))
                s_h = make_price_from_decimal(spot_inst, Decimal(f"{spot_high:.8f}"))
                s_l = make_price_from_decimal(spot_inst, Decimal(f"{spot_low:.8f}"))
                s_c = make_price_from_decimal(spot_inst, Decimal(f"{spot_close:.8f}"))
                if s_h < max(s_o, s_c):
                    s_h = max(s_o, s_c)
                if s_l > min(s_o, s_c):
                    s_l = min(s_o, s_c)
                spot_bars.append(
                    Bar(
                        bar_type=spot_bar_type,
                        open=s_o,
                        high=s_h,
                        low=s_l,
                        close=s_c,
                        volume=make_qty_from_decimal(spot_inst, Decimal(f"{spot_vol:.8f}")),
                        ts_event=ts_event,
                        ts_init=ts_init,
                    )
                )

            if include_futures:
                f_o = make_price_from_decimal(futures_inst, Decimal(f"{fut_open:.8f}"))
                f_h = make_price_from_decimal(futures_inst, Decimal(f"{fut_high:.8f}"))
                f_l = make_price_from_decimal(futures_inst, Decimal(f"{fut_low:.8f}"))
                f_c = make_price_from_decimal(futures_inst, Decimal(f"{fut_close:.8f}"))
                if f_h < max(f_o, f_c):
                    f_h = max(f_o, f_c)
                if f_l > min(f_o, f_c):
                    f_l = min(f_o, f_c)
                futures_bars.append(
                    Bar(
                        bar_type=futures_bar_type,
                        open=f_o,
                        high=f_h,
                        low=f_l,
                        close=f_c,
                        volume=make_qty_from_decimal(futures_inst, Decimal(f"{fut_vol:.8f}")),
                        ts_event=ts_event,
                        ts_init=ts_init,
                    )
                )

            if include_funding and include_futures:
                # Emit aligned 8h UTC funding events (00:00/08:00/16:00) in (bar_open, ts_init]
                first_slot = ((bar_open_ns // EIGHT_HOURS_NS) + 1) * EIGHT_HOURS_NS
                slot_ns = first_slot
                while slot_ns <= ts_init:
                    if slot_ns not in seen_funding_ts:
                        seen_funding_ts.add(slot_ns)
                        implied = (
                            target_funding_8h
                            + (basis_bps_state / 10_000.0) * 0.12
                            + rng.gauss(0.0, 0.00003)
                        )
                        clamped = max(-0.003, min(0.003, implied))
                        rate_dec = Decimal(f"{clamped:.6f}")
                        funding_updates.append(
                            FundingRateUpdate(
                                instrument_id=futures_inst.id,
                                rate=rate_dec,
                                ts_event=slot_ns,
                                ts_init=slot_ns,
                            )
                        )
                    slot_ns += EIGHT_HOURS_NS

            spot_price = spot_close

        sym_res: dict[str, Any] = {}
        if include_spot:
            spot_sync = etl.write_bars_incremental(
                spot_bars,
                spot_inst,
                spot_bar_type,
                source="synthetic_demo",
                overwrite=overwrite,
            )
            sym_res["spot_bars"] = spot_sync.to_dict()
            total_bars_written += spot_sync.written_count

        if include_futures:
            fut_sync = etl.write_bars_incremental(
                futures_bars,
                futures_inst,
                futures_bar_type,
                source="synthetic_demo",
                overwrite=overwrite,
            )
            sym_res["futures_bars"] = fut_sync.to_dict()
            total_bars_written += fut_sync.written_count

        if include_funding and include_futures:
            fund_sync = etl.write_funding_rates_incremental(
                funding_updates,
                futures_inst,
                source="synthetic_demo",
                overwrite=overwrite,
            )
            sym_res["funding_rates"] = fund_sync.to_dict()
            total_funding_written += fund_sync.written_count

        summary_symbols[raw_symbol] = sym_res

    end_dt = anchor + timedelta(seconds=total_bars * step_secs)
    return {
        "catalog_dir": str(Path(catalog_dir).expanduser().resolve()),
        "symbols": list(summary_symbols.keys()),
        "interval": interval,
        "days": days,
        "seed": seed,
        "start_iso": anchor.isoformat(),
        "end_iso": end_dt.isoformat(),
        "bars_written": total_bars_written,
        "funding_rows_written": total_funding_written,
        "details": summary_symbols,
        "datasets": list_catalog_datasets(catalog_dir),
    }


__all__ = [
    "FUNDING_RATE_LIMIT_MAX",
    "FUTURES_KLINE_LIMIT_MAX",
    "MANIFEST_FILENAME",
    "SPOT_KLINE_LIMIT_MAX",
    "BinanceHistoricalETL",
    "ProgressCallback",
    "SyncResult",
    "funding_records_to_updates",
    "generate_demo_binance_dataset",
    "klines_to_bars",
    "list_catalog_datasets",
    "load_bars_for_chart",
    "load_funding_rates",
    "partition_non_overlapping",
]
