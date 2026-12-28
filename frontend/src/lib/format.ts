/**
 * Institutional financial number formatting utilities.
 * Designed for tabular-nums monospace alignment and WCAG 1.4.1 non-color-only
 * direction indicators (explicit ▲/▼ arrows and +/- signs).
 */

export function formatNumber(
  value: number | null | undefined,
  decimals = 2,
  fallback = '—',
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return fallback;
  }
  return new Intl.NumberFormat('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(value);
}

export function formatUsdt(
  value: number | null | undefined,
  decimals = 2,
  showSign = false,
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '—';
  }
  const sign = showSign ? (value > 0 ? '+' : value < 0 ? '-' : '') : value < 0 ? '-' : '';
  return `${sign}$${formatNumber(Math.abs(value), decimals)}`;
}

export function formatPrice(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '—';
  }
  const abs = Math.abs(value);
  const decimals = abs >= 1000 ? 2 : abs >= 10 ? 3 : abs >= 1 ? 4 : 5;
  return formatNumber(value, decimals);
}

export function formatQty(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '—';
  }
  const abs = Math.abs(value);
  const decimals = abs >= 100 ? 2 : abs >= 1 ? 4 : 5;
  return formatNumber(value, decimals);
}

export function formatPct(
  value: number | null | undefined,
  decimals = 2,
  showSign = false,
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '—';
  }
  const sign = showSign ? (value > 0 ? '+' : value < 0 ? '-' : '') : value < 0 ? '-' : '';
  return `${sign}${formatNumber(Math.abs(value), decimals)}%`;
}

export function formatBps(value: number | null | undefined, showSign = true): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '—';
  }
  const sign = showSign ? (value > 0 ? '+' : value < 0 ? '-' : '') : value < 0 ? '-' : '';
  return `${sign}${formatNumber(Math.abs(value), 2)} bps`;
}

export interface PnlDisplayMeta {
  direction: 'up' | 'down' | 'flat';
  arrow: '▲' | '▼' | '•';
  sign: '+' | '-' | '';
  formatted: string;
}

export function getPnlMeta(
  value: number | null | undefined,
  kind: 'usdt' | 'pct' | 'bps' | 'raw' = 'usdt',
  decimals = 2,
): PnlDisplayMeta {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return { direction: 'flat', arrow: '•', sign: '', formatted: '—' };
  }
  const eps = 1e-10;
  const direction: 'up' | 'down' | 'flat' =
    value > eps ? 'up' : value < -eps ? 'down' : 'flat';
  const arrow = direction === 'up' ? '▲' : direction === 'down' ? '▼' : '•';
  const sign = direction === 'up' ? '+' : direction === 'down' ? '-' : '';
  const absVal = Math.abs(value);

  let formatted: string;
  if (kind === 'usdt') {
    formatted = `${sign}$${formatNumber(absVal, decimals)}`;
  } else if (kind === 'pct') {
    formatted = `${sign}${formatNumber(absVal, decimals)}%`;
  } else if (kind === 'bps') {
    formatted = `${sign}${formatNumber(absVal, decimals)} bps`;
  } else {
    formatted = `${sign}${formatNumber(absVal, decimals)}`;
  }

  return { direction, arrow, sign, formatted };
}

export function downloadFile(content: string, filename: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
