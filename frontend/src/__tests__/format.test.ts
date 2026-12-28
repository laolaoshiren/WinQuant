import { describe, expect, it } from 'vitest';
import { formatBps, formatPrice, formatUsdt, getPnlMeta } from '@/lib/format';

describe('format.ts — institutional numeric formatting & WCAG direction markers', () => {
  it('always pairs non-zero PnL with explicit arrow and sign', () => {
    const pos = getPnlMeta(1234.5, 'usdt');
    expect(pos.direction).toBe('up');
    expect(pos.arrow).toBe('▲');
    expect(pos.sign).toBe('+');
    expect(pos.formatted).toBe('+$1,234.50');

    const neg = getPnlMeta(-42.15, 'pct');
    expect(neg.direction).toBe('down');
    expect(neg.arrow).toBe('▼');
    expect(neg.sign).toBe('-');
    expect(neg.formatted).toBe('-42.15%');

    const flat = getPnlMeta(0, 'bps');
    expect(flat.direction).toBe('flat');
    expect(flat.arrow).toBe('•');
    expect(flat.formatted).toBe('0.00 bps');
  });

  it('formats prices, USDT, and basis points with consistent precision', () => {
    expect(formatPrice(85420.5)).toBe('85,420.50');
    expect(formatPrice(0.45231)).toBe('0.45231');
    expect(formatUsdt(108426.52, 2)).toBe('$108,426.52');
    expect(formatBps(7.85)).toBe('+7.85 bps');
    expect(formatBps(-3.2)).toBe('-3.20 bps');
  });
});
