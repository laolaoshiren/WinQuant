/**
 * Nanosecond-precise timestamp utilities built on TC39 Temporal.Instant
 * with lazy conditional fallback to `temporal-polyfill`.
 *
 * NautilusTrader events carry nanosecond-resolution timestamps (`ts_ns` / ISO-8601
 * with up to 9 fractional digits). Standard JS `Date` truncates sub-millisecond
 * precision to milliseconds, causing nondeterministic order/fill sorting.
 */

import { Temporal as PolyfillTemporal } from 'temporal-polyfill';

interface InstantLike {
  readonly epochNanoseconds: bigint;
  readonly epochMilliseconds: number;
  toString(): string;
}

interface TemporalInstantNamespace {
  from(item: string): InstantLike;
  fromEpochNanoseconds(epochNanoseconds: bigint): InstantLike;
  compare(one: InstantLike, two: InstantLike): -1 | 0 | 1;
}

interface TemporalLike {
  Instant: TemporalInstantNamespace;
}

let cachedTemporal: TemporalLike | null = null;

/**
 * Returns native `globalThis.Temporal` when available in modern Chromium/Firefox,
 * otherwise falls back transparently to `temporal-polyfill`.
 */
export function getTemporal(): TemporalLike {
  if (cachedTemporal) {
    return cachedTemporal;
  }
  const g = globalThis as unknown as { Temporal?: TemporalLike };
  if (g.Temporal && typeof g.Temporal.Instant?.from === 'function') {
    cachedTemporal = g.Temporal;
  } else {
    cachedTemporal = PolyfillTemporal as unknown as TemporalLike;
  }
  return cachedTemporal;
}

/**
 * Parses an ISO-8601 nanosecond string (e.g. "2026-04-12T08:15:30.123456789Z")
 * or integer nanosecond string into a Temporal.Instant.
 */
export function parseInstant(tsIsoOrNs: string | bigint | number): InstantLike {
  const { Instant } = getTemporal();
  if (typeof tsIsoOrNs === 'bigint') {
    return Instant.fromEpochNanoseconds(tsIsoOrNs);
  }
  if (typeof tsIsoOrNs === 'number') {
    if (tsIsoOrNs > 1e15) {
      return Instant.fromEpochNanoseconds(BigInt(Math.trunc(tsIsoOrNs)));
    }
    if (tsIsoOrNs > 1e12) {
      return Instant.fromEpochNanoseconds(BigInt(Math.trunc(tsIsoOrNs)) * 1_000_000n);
    }
    return Instant.fromEpochNanoseconds(BigInt(Math.trunc(tsIsoOrNs * 1000)) * 1_000_000n);
  }
  const trimmed = tsIsoOrNs.trim();
  if (/^\d{16,20}$/.test(trimmed)) {
    return Instant.fromEpochNanoseconds(BigInt(trimmed));
  }
  const normalized =
    trimmed.endsWith('Z') || /[+-]\d{2}:\d{2}$/.test(trimmed) ? trimmed : `${trimmed}Z`;
  return Instant.from(normalized);
}

/**
 * Deterministic nanosecond comparison using `Temporal.Instant.compare`.
 * Returns -1 if a < b, 0 if equal, 1 if a > b.
 */
export function compareNanosecondTimestamps(
  a: string | bigint,
  b: string | bigint,
): -1 | 0 | 1 {
  const { Instant } = getTemporal();
  try {
    return Instant.compare(parseInstant(a), parseInstant(b));
  } catch {
    const sa = String(a);
    const sb = String(b);
    return sa < sb ? -1 : sa > sb ? 1 : 0;
  }
}

/**
 * Extracts exact epoch nanoseconds as BigInt.
 */
export function toEpochNanoseconds(tsIsoOrNs: string | bigint | number): bigint {
  return parseInstant(tsIsoOrNs).epochNanoseconds;
}

/**
 * Formats an ISO-8601 / nanosecond timestamp with full micro/nanosecond tail
 * for institutional ledger display (e.g., "04-12 08:15:30.123456789").
 */
export function formatNsTimestamp(
  tsIsoOrNs: string | bigint | undefined | null,
  precision: 'ms' | 'us' | 'ns' = 'us',
): string {
  if (tsIsoOrNs === undefined || tsIsoOrNs === null || tsIsoOrNs === '') {
    return '—';
  }
  try {
    const inst = parseInstant(tsIsoOrNs);
    const ns = inst.epochNanoseconds;
    const ms = Number(ns / 1_000_000n);
    const subMsNs = Number(((ns % 1_000_000n) + 1_000_000n) % 1_000_000n);
    const d = new Date(ms);
    const pad2 = (n: number) => String(n).padStart(2, '0');
    const pad3 = (n: number) => String(n).padStart(3, '0');
    const datePart = `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
    const timePart = `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}.${pad3(d.getMilliseconds())}`;
    if (precision === 'ms') {
      return `${datePart} ${timePart}`;
    }
    const subStr = String(subMsNs).padStart(6, '0');
    if (precision === 'us') {
      return `${datePart} ${timePart}${subStr.slice(0, 3)}`;
    }
    return `${datePart} ${timePart}${subStr}`;
  } catch {
    return String(tsIsoOrNs);
  }
}

/**
 * Formats uptime seconds cleanly (e.g., "3d 14h 22m" or "02:15:08").
 */
export function formatUptime(totalSecs: number): string {
  const safe = Math.max(0, Math.floor(totalSecs));
  const days = Math.floor(safe / 86400);
  const hours = Math.floor((safe % 86400) / 3600);
  const mins = Math.floor((safe % 3600) / 60);
  const secs = safe % 60;
  const pad2 = (n: number) => String(n).padStart(2, '0');
  if (days > 0) {
    return `${days}d ${pad2(hours)}h ${pad2(mins)}m`;
  }
  return `${pad2(hours)}:${pad2(mins)}:${pad2(secs)}`;
}

/**
 * Formats countdown to next Binance 8-hour funding settlement.
 */
export function formatCountdownMs(targetEpochMs: number, nowMs = Date.now()): string {
  const diff = Math.max(0, Math.floor((targetEpochMs - nowMs) / 1000));
  const h = Math.floor(diff / 3600);
  const m = Math.floor((diff % 3600) / 60);
  const s = diff % 60;
  const pad2 = (n: number) => String(n).padStart(2, '0');
  return `${pad2(h)}:${pad2(m)}:${pad2(s)}`;
}
