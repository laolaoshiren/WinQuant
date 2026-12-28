import { describe, expect, it } from 'vitest';
import {
  compareNanosecondTimestamps,
  formatCountdownMs,
  formatNsTimestamp,
  formatUptime,
  toEpochNanoseconds,
} from '@/lib/time';

describe('time.ts — Temporal.Instant nanosecond utilities', () => {
  it('deterministically sorts ISO timestamps differing by 1 nanosecond', () => {
    const t1 = '2026-04-12T08:15:30.123456788Z';
    const t2 = '2026-04-12T08:15:30.123456789Z';
    const t3 = '2026-04-12T08:15:30.123456790Z';

    // Standard JS Date truncates sub-ms digits and treats all three as equal
    expect(Date.parse(t1)).toBe(Date.parse(t2));

    // Temporal.Instant preserves full nanosecond ordering
    expect(compareNanosecondTimestamps(t1, t2)).toBe(-1);
    expect(compareNanosecondTimestamps(t2, t1)).toBe(1);
    expect(compareNanosecondTimestamps(t2, t2)).toBe(0);

    const shuffled = [t3, t1, t2];
    shuffled.sort(compareNanosecondTimestamps);
    expect(shuffled).toEqual([t1, t2, t3]);
  });

  it('extracts exact BigInt epoch nanoseconds from ISO strings and numeric ns strings', () => {
    const iso = '2026-04-12T08:15:30.000000123Z';
    const ns = toEpochNanoseconds(iso);
    expect(ns % 1_000_000_000n).toBe(123n);
    expect(toEpochNanoseconds(ns.toString())).toBe(ns);
  });

  it('formats nanosecond timestamps with requested sub-millisecond precision', () => {
    const iso = '2026-04-12T08:15:30.123456789Z';
    const formattedNs = formatNsTimestamp(iso, 'ns');
    const formattedUs = formatNsTimestamp(iso, 'us');
    const formattedMs = formatNsTimestamp(iso, 'ms');

    expect(formattedNs).toContain('456789');
    expect(formattedUs).toContain('456');
    expect(formattedUs).not.toContain('456789');
    expect(formattedMs).toMatch(/\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.123/);
    expect(formatNsTimestamp(null)).toBe('—');
  });

  it('formats uptime and funding settlement countdown cleanly', () => {
    expect(formatUptime(3665)).toBe('01:01:05');
    expect(formatUptime(90061)).toBe('1d 01h 01m');

    const now = 1_700_000_000_000;
    const target = now + (2 * 3600 + 15 * 60 + 9) * 1000;
    expect(formatCountdownMs(target, now)).toBe('02:15:09');
    expect(formatCountdownMs(now - 5000, now)).toBe('00:00:00');
  });
});
