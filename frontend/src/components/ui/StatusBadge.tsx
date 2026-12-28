import type { ReactNode } from 'react';

export type BadgeTone = 'neutral' | 'success' | 'warning' | 'danger' | 'primary';

const TONE_MAP: Record<BadgeTone, string> = {
  neutral: 'var(--text-secondary)',
  success: 'var(--sem-green)',
  warning: 'var(--sem-amber)',
  danger: 'var(--sem-red)',
  primary: 'var(--accent-primary)',
};

export interface StatusBadgeProps {
  tone?: BadgeTone;
  dot?: boolean;
  pulse?: boolean;
  children: ReactNode;
  className?: string;
}

export function StatusBadge({
  tone = 'neutral',
  dot = false,
  pulse = false,
  children,
  className = '',
}: StatusBadgeProps) {
  const accent = TONE_MAP[tone];
  return (
    <span
      className={`status-pill inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-medium whitespace-nowrap ${className}`}
      style={{
        color: tone === 'neutral' ? 'var(--text-secondary)' : accent,
        backgroundColor:
          tone === 'neutral'
            ? 'var(--bg-subtle)'
            : `color-mix(in srgb, ${accent} 11%, transparent)`,
        border: `1px solid ${
          tone === 'neutral'
            ? 'var(--border-subtle)'
            : `color-mix(in srgb, ${accent} 18%, transparent)`
        }`,
      }}
    >
      {dot && (
        <span
          className={`w-1.5 h-1.5 rounded-full shrink-0 ${pulse ? 'animate-pulse' : ''}`}
          style={{ backgroundColor: accent }}
        />
      )}
      {children}
    </span>
  );
}
