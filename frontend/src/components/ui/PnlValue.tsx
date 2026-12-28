import { getPnlMeta } from '@/lib/format';

export interface PnlValueProps {
  value: number | null | undefined;
  kind?: 'usdt' | 'pct' | 'bps' | 'raw';
  decimals?: number;
  badge?: boolean;
  showArrow?: boolean;
  className?: string;
}

/**
 * WCAG 1.4.1 compliant Apple-style financial delta display:
 * Always pairs directional arrows (▲/▼) and explicit +/- signs with semantic PnL colors.
 */
export function PnlValue({
  value,
  kind = 'usdt',
  decimals = 2,
  badge = false,
  showArrow = true,
  className = '',
}: PnlValueProps) {
  const meta = getPnlMeta(value, kind, decimals);

  const color =
    meta.direction === 'up'
      ? 'var(--pnl-up)'
      : meta.direction === 'down'
        ? 'var(--pnl-down)'
        : 'var(--text-secondary)';

  const bg =
    badge && meta.direction === 'up'
      ? 'var(--pnl-up-bg)'
      : badge && meta.direction === 'down'
        ? 'var(--pnl-down-bg)'
        : badge
          ? 'var(--bg-subtle)'
          : 'transparent';

  return (
    <span
      className={`font-mono-num inline-flex items-center gap-1 ${
        badge ? 'pnl-badge px-2 py-0.5 rounded-full text-[11.5px] font-medium' : ''
      } ${className}`}
      style={{ color, backgroundColor: bg }}
      data-direction={meta.direction}
    >
      {showArrow && meta.direction !== 'flat' && (
        <span aria-hidden="true" className="text-[0.65em] leading-none">
          {meta.arrow}
        </span>
      )}
      <span>{meta.formatted}</span>
    </span>
  );
}
