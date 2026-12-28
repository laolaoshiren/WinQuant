import { en } from '@/i18n/en';
import { zh, type TranslationDict } from '@/i18n/zh';
import { useStudioStore } from '@/store/useStudioStore';
import type { StrategyParamSpec } from '@/types/api';

export type Locale = 'zh' | 'en';

export const TRANSLATIONS: Record<Locale, TranslationDict> = {
  zh,
  en,
};

export function getTranslations(locale: Locale): TranslationDict {
  return TRANSLATIONS[locale] ?? zh;
}

export function useI18n() {
  const locale = useStudioStore((s) => s.locale);
  const setLocale = useStudioStore((s) => s.setLocale);
  const toggleLocale = useStudioStore((s) => s.toggleLocale);
  const t = TRANSLATIONS[locale];
  return { locale, t, setLocale, toggleLocale };
}

const PARAM_EN_META: Record<string, { label: string; description: string; unit?: string }> = {
  // Funding & Basis Cash-and-Carry
  target_notional_usdt: {
    label: 'Target Leg Notional',
    description: 'Target notional exposure per leg (Spot long & Perp short) in USDT.',
    unit: 'USDT',
  },
  slice_notional_usdt: {
    label: 'Tranche Slice Notional',
    description: 'Per-tranche notional slice size to minimize market impact and legging risk.',
    unit: 'USDT',
  },
  min_annual_funding_pct: {
    label: 'Min Annualized Funding',
    description: 'Minimum EMA-smoothed annualized funding rate required to open a carry position.',
    unit: '%',
  },
  exit_annual_funding_pct: {
    label: 'Exit Annualized Funding',
    description: 'Unwinds both legs when smoothed annualized funding stays below this floor.',
    unit: '%',
  },
  exit_confirm_periods: {
    label: 'Exit Confirm Periods',
    description: 'Consecutive low-funding checks required before unwinding to filter brief dips.',
    unit: 'checks',
  },
  funding_ema_alpha: {
    label: 'Funding EMA Alpha',
    description: 'Exponential smoothing weight (0.05 – 1.0) for 8-hour funding rate observations.',
  },
  min_entry_basis_bps: {
    label: 'Min Entry Basis',
    description: 'Minimum perpetual-over-spot spread required before opening a hedge.',
    unit: 'bps',
  },
  take_profit_basis_bps: {
    label: 'Basis Take-Profit Target',
    description: 'Exits proactively to lock in profit once basis compresses below this threshold.',
    unit: 'bps',
  },
  estimated_roundtrip_cost_bps: {
    label: 'Estimated Roundtrip Cost',
    description: 'Fee and slippage hurdle across both legs that carry yield must cover.',
    unit: 'bps',
  },
  max_delta_drift_pct: {
    label: 'Max Delta Drift',
    description: 'Automatically rebalances the perp hedge if spot/perp size drift exceeds this cap.',
    unit: '%',
  },
  min_margin_ratio_pct: {
    label: 'Min Margin Cushion',
    description: 'Automatically unwinds both legs if futures free-margin cushion falls below this floor.',
    unit: '%',
  },
  use_post_only_primary: {
    label: 'Post-Only Primary Leg',
    description: 'Prefer maker Post-Only limit orders on the primary leg to cut fees.',
  },

  // Adaptive Regime Breakout
  efficiency_period: {
    label: 'Efficiency Ratio Period',
    description: 'Lookback bars for Kaufman Efficiency Ratio to separate trends from sideways chop.',
    unit: 'bars',
  },
  min_efficiency_ratio: {
    label: 'Min Trend Efficiency',
    description: 'Stays flat in sideways markets when efficiency ratio falls below this level.',
  },
  fast_ema_period: {
    label: 'Fast EMA Period',
    description: 'Short-term moving average period used to confirm momentum slope.',
    unit: 'bars',
  },
  slow_ema_period: {
    label: 'Slow EMA Period',
    description: 'Primary moving average period defining overarching trend direction.',
    unit: 'bars',
  },
  atr_period: {
    label: 'ATR Volatility Period',
    description: 'Average True Range lookback used for volatility sizing and trailing stops.',
    unit: 'bars',
  },
  entry_lookback: {
    label: 'Breakout Lookback',
    description: 'Number of prior candles forming the Donchian high/low breakout channel.',
    unit: 'bars',
  },
  min_volume_mult: {
    label: 'Min Volume Multiplier',
    description: 'Minimum breakout candle volume relative to rolling average volume.',
    unit: 'x',
  },
  max_long_funding_annual_pct: {
    label: 'Max Long Funding Cap',
    description: 'Skips new long entries when annualized funding exceeds this crowding cap.',
    unit: '%',
  },
  min_short_funding_annual_pct: {
    label: 'Min Short Funding Floor',
    description: 'Skips new short entries when negative funding drops below this squeeze floor.',
    unit: '%',
  },
  risk_per_trade_pct: {
    label: 'Risk Per Trade',
    description: 'Account equity percentage risked to the initial ATR hard stop-loss.',
    unit: '%',
  },
  stop_atr_mult: {
    label: 'Initial Stop (ATR)',
    description: 'Initial reduce-only hard stop distance measured in ATR multiples.',
    unit: 'ATR',
  },
  breakeven_r_mult: {
    label: 'Breakeven Trigger (R)',
    description: 'Moves stop to breakeven and takes partial profit at this R-multiple.',
    unit: 'R',
  },
  partial_tp_ratio: {
    label: 'Partial Take-Profit Ratio',
    description: 'Fraction of position closed at the breakeven trigger (0 disables partial TP).',
  },
  trail_atr_mult: {
    label: 'Chandelier Trail (ATR)',
    description: 'Trailing stop distance from the best favorable price extreme.',
    unit: 'ATR',
  },
  max_leverage: {
    label: 'Max Effective Leverage',
    description: 'Hard leverage ceiling applied to volatility-targeted position sizing.',
    unit: 'x',
  },
  max_notional_usdt: {
    label: 'Max Position Notional',
    description: 'Absolute cap on single-strategy position notional value in USDT.',
    unit: 'USDT',
  },
  algo_threshold_usdt: {
    label: 'Execution Algo Threshold',
    description: 'Notional threshold above which large orders split automatically via SPLIT/TWAP.',
    unit: 'USDT',
  },
  exec_algorithm_type: {
    label: 'Execution Algorithm',
    description: 'Order slicing algorithm used when order size exceeds the threshold.',
  },
  allow_short: {
    label: 'Enable Short Positions',
    description: 'Allow short breakouts to capture downside trend momentum.',
  },
};

const UNIT_EN_MAP: Record<string, string> = {
  次: 'checks',
  根: 'bars',
  秒: 's',
  天: 'd',
};

const HAS_CJK_RE = /[\u3400-\u9fff]/;

export function getParamDisplay(spec: StrategyParamSpec, locale: Locale) {
  if (locale === 'zh') {
    return {
      label: spec.label_zh,
      description: spec.description_zh,
      unit: spec.unit ?? '',
    };
  }
  const mapped = PARAM_EN_META[spec.name];
  const rawUnit = mapped?.unit ?? spec.unit ?? '';
  const cleanUnit = UNIT_EN_MAP[rawUnit] ?? (HAS_CJK_RE.test(rawUnit) ? '' : rawUnit);
  const rawDesc = mapped?.description ?? spec.description_en ?? '';
  const cleanDesc = HAS_CJK_RE.test(rawDesc) ? '' : rawDesc;
  return {
    label: mapped?.label ?? spec.label_en ?? spec.name,
    description: cleanDesc,
    unit: cleanUnit,
  };
}

/**
 * Maps canonical strategy ID to crisp localized human-friendly copy.
 */
export function getStrategyDisplay(
  strategyId: string,
  locale: Locale,
  fallback?: { name_zh?: string; name_en?: string; description_zh?: string },
) {
  const t = TRANSLATIONS[locale];
  if (strategyId === 'funding_basis_carry') {
    return t.strategies.catalog.funding_basis_carry;
  }
  if (strategyId === 'adaptive_regime_breakout') {
    return t.strategies.catalog.adaptive_regime_breakout;
  }
  const name =
    locale === 'zh'
      ? (fallback?.name_zh ?? strategyId)
      : (fallback?.name_en ?? fallback?.name_zh ?? strategyId);
  return {
    name,
    shortName: name,
    tag: '',
    summary: locale === 'zh' ? (fallback?.description_zh ?? '') : '',
  };
}
