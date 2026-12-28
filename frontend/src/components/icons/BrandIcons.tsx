import { useId, useState } from 'react';

export interface IconProps {
  size?: number;
  className?: string;
}

/**
 * WinQuant (稳赢量化) luxury champagne-gold & platinum W monogram emblem.
 * Renders studio-rendered `/brand-logo.png` with a refined monochrome-gold W vector fallback.
 * Exported as both `BrandLogo` and `HelixLogo` for backwards compatibility.
 */
export function HelixLogo({ size = 30, className = '' }: IconProps) {
  const [imgFailed, setImgFailed] = useState(false);
  const bgId = useId();
  const goldId = useId();

  if (imgFailed) {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 32 32"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className={`shrink-0 ${className}`}
        aria-hidden="true"
      >
        <defs>
          <linearGradient id={bgId} x1="2" y1="2" x2="30" y2="30" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#1D1F27" />
            <stop offset="100%" stopColor="#0D0E12" />
          </linearGradient>
          <linearGradient id={goldId} x1="7" y1="8" x2="25" y2="24" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#F3E2B8" />
            <stop offset="50%" stopColor="#D4AF6A" />
            <stop offset="100%" stopColor="#A68242" />
          </linearGradient>
        </defs>
        <rect x="1" y="1" width="30" height="30" rx="8.5" fill={`url(#${bgId})`} />
        <rect
          x="1"
          y="1"
          width="30"
          height="30"
          rx="8.5"
          stroke="#D4AF6A"
          strokeOpacity="0.32"
          strokeWidth="1"
        />
        <path
          d="M7.5 10.5L11.6 22.5L16 12.8L20.4 22.5L24.5 10.5"
          stroke={`url(#${goldId})`}
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  }

  return (
    <img
      src="/brand-logo.png?v=2"
      alt=""
      aria-hidden="true"
      width={size}
      height={size}
      onError={() => setImgFailed(true)}
      className={`shrink-0 rounded-[9px] object-cover shadow-sm select-none ${className}`}
      style={{
        width: size,
        height: size,
        border: '1px solid var(--border-default)',
      }}
    />
  );
}

export const BrandLogo = HelixLogo;

/**
 * Authentic Binance diamond geometric brand mark in official Binance Gold (#F0B90B).
 */
export function BinanceIcon({ size = 18, className = '' }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={`shrink-0 ${className}`}
      aria-hidden="true"
    >
      <path
        d="M12 2.5L15.65 6.15L9.55 12.25L5.9 8.6L12 2.5Z"
        fill="#F0B90B"
      />
      <path
        d="M17.85 8.35L21.5 12L12 21.5L8.35 17.85L17.85 8.35Z"
        fill="#F0B90B"
      />
      <path
        d="M6.15 15.65L2.5 12L6.15 8.35L9.8 12L6.15 15.65Z"
        fill="#F0B90B"
      />
      <path
        d="M12 9.45L14.55 12L12 14.55L9.45 12L12 9.45Z"
        fill="#F0B90B"
      />
    </svg>
  );
}

/**
 * Extracts canonical base ticker from strings like "BTCUSDT", "BTC/USDT", "BTCUSDT-PERP.BINANCE".
 */
export function parseBaseCoin(symbol: string): string {
  const clean = symbol.toUpperCase().split('.')[0].split('-')[0].split('/')[0];
  if (clean === 'USDT' || clean === 'USDC') return clean;
  if (clean.endsWith('USDT') && clean.length > 4) return clean.slice(0, -4);
  if (clean.endsWith('USDC') && clean.length > 4) return clean.slice(0, -4);
  return clean;
}

/**
 * Formats raw Binance symbol ("BTCUSDT") into human-readable pair ("BTC/USDT").
 */
export function formatPairLabel(symbol: string): string {
  const base = parseBaseCoin(symbol);
  if (symbol.toUpperCase().includes('USDT') && base !== 'USDT') {
    return `${base}/USDT`;
  }
  return base;
}

/**
 * Authentic high-craft vector coin icons for BTC, ETH, SOL, BNB, USDT.
 */
export function CoinIcon({
  symbol,
  size = 20,
  className = '',
}: {
  symbol: string;
  size?: number;
  className?: string;
}) {
  const coin = parseBaseCoin(symbol);
  const solId = useId();

  if (coin === 'BTC') {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className={`shrink-0 ${className}`}
        aria-hidden="true"
      >
        <circle cx="12" cy="12" r="11" fill="#F7931A" />
        <path
          d="M15.6 10.65C15.82 9.2 14.72 8.42 13.22 7.9L13.7 5.95L12.52 5.65L12.05 7.55C11.74 7.47 11.42 7.4 11.1 7.33L11.58 5.42L10.4 5.12L9.92 7.07C9.66 7.01 9.41 6.95 9.16 6.89L7.53 6.48L7.22 7.74C7.22 7.74 8.09 7.94 8.07 7.95C8.55 8.07 8.64 8.39 8.62 8.64L8.07 10.85L7.3 13.94C7.24 14.09 7.08 14.32 6.72 14.23C6.73 14.25 5.87 14.02 5.87 14.02L5.29 15.38L6.83 15.76C7.12 15.83 7.4 15.91 7.68 15.98L7.19 17.95L8.37 18.25L8.85 16.3C9.17 16.39 9.49 16.47 9.8 16.54L9.32 18.48L10.5 18.78L10.99 16.81C13.02 17.19 14.55 17.04 15.19 15.2C15.71 13.72 15.16 12.86 14.1 12.31C14.88 12.13 15.46 11.62 15.6 10.65ZM13.27 14.42C12.91 15.88 10.46 15.09 9.67 14.89L10.31 12.32C11.1 12.52 13.65 12.9 13.27 14.42ZM13.64 10.63C13.31 11.96 11.27 11.28 10.61 11.12L11.19 8.79C11.85 8.95 13.98 9.25 13.64 10.63Z"
          fill="#FFFFFF"
        />
      </svg>
    );
  }

  if (coin === 'ETH') {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className={`shrink-0 ${className}`}
        aria-hidden="true"
      >
        <circle cx="12" cy="12" r="11" fill="#627EEA" />
        <path d="M12 4.5V10.04L16.68 12.13L12 4.5Z" fill="#FFFFFF" fillOpacity="0.65" />
        <path d="M12 4.5L7.32 12.13L12 10.04V4.5Z" fill="#FFFFFF" />
        <path d="M12 15.73V19.5L16.68 13.02L12 15.73Z" fill="#FFFFFF" fillOpacity="0.65" />
        <path d="M12 19.5V15.73L7.32 13.02L12 19.5Z" fill="#FFFFFF" />
        <path d="M12 14.86L16.68 12.13L12 10.04V14.86Z" fill="#FFFFFF" fillOpacity="0.35" />
        <path d="M7.32 12.13L12 14.86V10.04L7.32 12.13Z" fill="#FFFFFF" fillOpacity="0.8" />
      </svg>
    );
  }

  if (coin === 'SOL') {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className={`shrink-0 ${className}`}
        aria-hidden="true"
      >
        <defs>
          <linearGradient id={solId} x1="4" y1="20" x2="20" y2="4" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#9945FF" />
            <stop offset="50%" stopColor="#43B4CA" />
            <stop offset="100%" stopColor="#14F195" />
          </linearGradient>
        </defs>
        <circle cx="12" cy="12" r="11" fill="#12161C" stroke={`url(#${solId})`} strokeWidth="1.2" />
        <path
          d="M7.6 15.35C7.72 15.23 7.88 15.16 8.05 15.16H17.3C17.58 15.16 17.72 15.5 17.52 15.7L16.1 17.12C15.98 17.24 15.82 17.31 15.65 17.31H6.4C6.12 17.31 5.98 16.97 6.18 16.77L7.6 15.35Z"
          fill={`url(#${solId})`}
        />
        <path
          d="M7.6 6.88C7.72 6.76 7.88 6.69 8.05 6.69H17.3C17.58 6.69 17.72 7.03 17.52 7.23L16.1 8.65C15.98 8.77 15.82 8.84 15.65 8.84H6.4C6.12 8.84 5.98 8.5 6.18 8.3L7.6 6.88Z"
          fill={`url(#${solId})`}
        />
        <path
          d="M16.1 11.1C15.98 10.98 15.82 10.91 15.65 10.91H6.4C6.12 10.91 5.98 11.25 6.18 11.45L7.6 12.87C7.72 12.99 7.88 13.06 8.05 13.06H17.3C17.58 13.06 17.72 12.72 17.52 12.52L16.1 11.1Z"
          fill={`url(#${solId})`}
        />
      </svg>
    );
  }

  if (coin === 'BNB') {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className={`shrink-0 ${className}`}
        aria-hidden="true"
      >
        <circle cx="12" cy="12" r="11" fill="#F0B90B" />
        <path d="M12 6L14.5 8.5L10.35 12.65L7.85 10.15L12 6Z" fill="#FFFFFF" />
        <path d="M16.15 10.15L18.65 12.65L12 19.3L9.5 16.8L16.15 10.15Z" fill="#FFFFFF" />
        <path d="M7.85 14.5L5.35 12L7.85 9.5L10.35 12L7.85 14.5Z" fill="#FFFFFF" />
        <path d="M12 10.25L13.75 12L12 13.75L10.25 12L12 10.25Z" fill="#FFFFFF" />
      </svg>
    );
  }

  if (coin === 'USDT') {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className={`shrink-0 ${className}`}
        aria-hidden="true"
      >
        <circle cx="12" cy="12" r="11" fill="#26A17B" />
        <path
          d="M13.2 12.55V12.54C13.08 12.55 12.52 12.58 11.98 12.58C11.53 12.58 10.97 12.55 10.8 12.54V12.55C8.55 12.45 6.87 12.06 6.87 11.59C6.87 11.12 8.55 10.73 10.8 10.63V12.16C10.98 12.17 11.54 12.2 12 12.2C12.54 12.2 13.06 12.17 13.2 12.16V10.63C15.44 10.73 17.12 11.12 17.12 11.59C17.12 12.06 15.44 12.45 13.2 12.55ZM13.2 10.47V9.1H16.38V7H7.62V9.1H10.8V10.47C8.24 10.59 6.32 11.1 6.32 11.71C6.32 12.32 8.24 12.83 10.8 12.95V17.4H13.2V12.95C15.75 12.83 17.68 12.32 17.68 11.71C17.68 11.1 15.75 10.59 13.2 10.47Z"
          fill="#FFFFFF"
        />
      </svg>
    );
  }

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={`shrink-0 ${className}`}
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="11" fill="#3B82F6" fillOpacity="0.2" stroke="#3B82F6" strokeWidth="1.2" />
      <text
        x="12"
        y="15.5"
        textAnchor="middle"
        fill="#60A5FA"
        fontSize="9"
        fontWeight="600"
        fontFamily="Inter, sans-serif"
      >
        {coin.slice(0, 3)}
      </text>
    </svg>
  );
}
