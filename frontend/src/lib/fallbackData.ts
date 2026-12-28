import type {
  AlertConfig,
  BacktestRunResult,
  DashboardSummary,
  FillRow,
  FundingRow,
  KlineBar,
  KlineInterval,
  LogEntry,
  MarketKlinesResponse,
  MarketSnapshot,
  MaskedCredentials,
  OrderRow,
  PositionRow,
  ProductType,
  RiskConfig,
  RiskEvent,
  RiskUtilization,
  StrategyInfo,
  SystemStatus,
  TradeMarker,
} from '@/types/api';

/**
 * Deterministic fallback state used ONLY when the backend is offline or unreachable.
 */

export const INITIAL_SYSTEM_STATUS: SystemStatus = {
  mode: 'local',
  environment: 'SANDBOX',
  engine_state: 'STOPPED',
  uptime_secs: 0,
  nautilus_version: '2.0.0rc12',
  binance_spot_connected: false,
  binance_futures_connected: false,
  binance_rtt_ms: null,
  active_strategies: 0,
  risk_halted: false,
  kill_switch_reason: null,
  cpu_pct: 0,
  memory_mb: 0,
  queue_warnings: 0,
  symbols: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT'],
  ts_iso: new Date().toISOString(),
};

export const INITIAL_RISK_CONFIG: RiskConfig = {
  enabled: true,
  max_drawdown_pct: 8.0,
  daily_loss_limit_usdt: 500,
  daily_loss_limit_pct: 4.0,
  max_total_notional_usdt: 50000,
  max_leverage: 3.0,
  min_margin_ratio_pct: 15.0,
  stale_quote_secs: 30,
  auto_exit_on_disconnect: false,
  max_queue_warnings_before_halt: 5,
};

export const INITIAL_RISK_UTILIZATION: RiskUtilization = {
  current_drawdown_pct: 0,
  daily_loss_usdt: 0,
  daily_loss_pct: 0,
  total_notional_usdt: 0,
  effective_leverage: 0,
  margin_ratio_pct: 100,
  max_quote_age_secs: 0,
  queue_warnings: 0,
};

export function buildPreviewEquityCurve(days = 45): DashboardSummary['equity_curve'] {
  const nowSec = Math.floor(Date.now() / 1000);
  const step = 3600 * 6;
  const points = days * 4;
  let equity = 10000;
  let peak = equity;
  const out: DashboardSummary['equity_curve'] = [];
  for (let i = points; i >= 0; i--) {
    const t = nowSec - i * step;
    const wave = Math.sin(i * 0.24) * 28 + Math.cos(i * 0.11) * 16;
    const drift = 4.2;
    equity = Math.max(9200, equity + drift + wave * 0.35);
    if (equity > peak) peak = equity;
    const dd = peak > 0 ? ((peak - equity) / peak) * 100 : 0;
    out.push({
      time: t,
      ts_iso: new Date(t * 1000).toISOString(),
      equity: Number(equity.toFixed(2)),
      drawdown_pct: Number(dd.toFixed(3)),
    });
  }
  return out;
}

export const PREVIEW_DASHBOARD_SUMMARY: DashboardSummary = {
  total_equity_usdt: 10000.0,
  available_balance_usdt: 10000.0,
  used_margin_usdt: 0,
  margin_ratio_pct: 100.0,
  daily_pnl_usdt: 0,
  daily_pnl_pct: 0,
  total_pnl_usdt: 0,
  max_drawdown_pct: 0,
  current_drawdown_pct: 0,
  sharpe_ratio: 0,
  win_rate_pct: 0,
  active_positions_count: 0,
  open_orders_count: 0,
  equity_curve: buildPreviewEquityCurve(45),
};

export const PREVIEW_STRATEGIES: StrategyInfo[] = [
  {
    strategy_id: 'funding_basis_carry',
    class_name: 'FundingBasisCarryStrategy',
    name_zh: '资金费套利（稳健中性）',
    name_en: 'Funding Rate Arbitrage',
    description_zh: '买现货 + 空永续，不赌涨跌，自动赚取币安每 8 小时资金费与基差回归收益。',
    category: 'ARBITRAGE',
    symbols: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT'],
    status: 'STOPPED',
    entries_paused: false,
    risk_halted: false,
    params: {
      target_notional_usdt: 10000,
      slice_notional_usdt: 2500,
      min_annual_funding_pct: 12.0,
      exit_annual_funding_pct: 3.0,
      exit_confirm_periods: 3,
      funding_ema_alpha: 0.4,
      min_entry_basis_bps: 8.0,
      take_profit_basis_bps: -5.0,
      estimated_roundtrip_cost_bps: 14.0,
      max_delta_drift_pct: 1.5,
      min_margin_ratio_pct: 20.0,
      use_post_only_primary: true,
    },
    param_schema: [
      {
        name: 'target_notional_usdt',
        label_zh: '单腿目标资金',
        label_en: 'Target Leg Notional',
        type: 'number',
        default: 10000,
        min: 100,
        max: 5000000,
        step: 100,
        unit: 'USDT',
        description_zh: '现货多头与永续空头各自的目标持仓名义金额',
      },
      {
        name: 'slice_notional_usdt',
        label_zh: '分批建仓单笔金额',
        label_en: 'Tranche Slice Size',
        type: 'number',
        default: 2500,
        min: 50,
        max: 500000,
        step: 50,
        unit: 'USDT',
        description_zh: '分批建仓以降低冲击成本与滑点',
      },
      {
        name: 'min_annual_funding_pct',
        label_zh: '最低开仓年化资金费率',
        label_en: 'Min Annualized Funding',
        type: 'number',
        default: 12.0,
        min: 0.0,
        max: 300.0,
        step: 0.5,
        unit: '%',
        description_zh: '平滑年化资金费率达到该值后才允许建仓',
      },
      {
        name: 'exit_annual_funding_pct',
        label_zh: '资金费率衰减离场阈值',
        label_en: 'Exit Annualized Funding',
        type: 'number',
        default: 3.0,
        min: -100.0,
        max: 100.0,
        step: 0.5,
        unit: '%',
        description_zh: '资金费率持续低于该阈值时双腿同步平仓',
      },
      {
        name: 'exit_confirm_periods',
        label_zh: '离场连续确认周期',
        label_en: 'Exit Confirm Periods',
        type: 'integer',
        default: 3,
        min: 1,
        max: 24,
        step: 1,
        description_zh: '连续满足离场条件的检查次数，避免短暂抖动',
      },
      {
        name: 'min_entry_basis_bps',
        label_zh: '最低入场正基差',
        label_en: 'Min Entry Basis',
        type: 'number',
        default: 8.0,
        min: -50.0,
        max: 200.0,
        step: 1.0,
        unit: 'bps',
        description_zh: '永续相对现货的最低正基差要求',
      },
      {
        name: 'take_profit_basis_bps',
        label_zh: '基差收敛止盈目标',
        label_en: 'Basis Take-Profit',
        type: 'number',
        default: -5.0,
        min: -200.0,
        max: 50.0,
        step: 1.0,
        unit: 'bps',
        description_zh: '基差回落至该水平以下时主动止盈',
      },
      {
        name: 'max_delta_drift_pct',
        label_zh: '最大对冲偏离容忍度',
        label_en: 'Max Delta Drift',
        type: 'number',
        default: 1.5,
        min: 0.1,
        max: 15.0,
        step: 0.1,
        unit: '%',
        description_zh: '现货与永续数量偏离超过该比例时自动再平衡',
      },
      {
        name: 'min_margin_ratio_pct',
        label_zh: '最低保证金安全垫',
        label_en: 'Min Margin Cushion',
        type: 'number',
        default: 20.0,
        min: 5.0,
        max: 80.0,
        step: 1.0,
        unit: '%',
        description_zh: '永续可用保证金比例低于该值时自动安全平仓',
      },
      {
        name: 'use_post_only_primary',
        label_zh: '优先挂单成交降低费率',
        label_en: 'Prefer Post-Only Maker Orders',
        type: 'boolean',
        default: true,
        description_zh: '优先以 Maker 限价单入场降低交易手续费',
      },
    ],
    metrics: {
      realized_pnl_usdt: 0,
      unrealized_pnl_usdt: 0,
      sharpe_ratio: 0,
      win_rate_pct: 0,
      total_trades: 0,
      max_drawdown_pct: 0,
    },
    live_signals: {},
  },
  {
    strategy_id: 'adaptive_regime_breakout',
    class_name: 'AdaptiveRegimeBreakoutStrategy',
    name_zh: '趋势突破（顺势波段）',
    name_en: 'Trend Breakout',
    description_zh: '过滤震荡噪音，在单边涨跌行情中双向顺势开仓，按波动率自动控仓并挂移动止损。',
    category: 'TREND_BREAKOUT',
    symbols: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT'],
    status: 'STOPPED',
    entries_paused: false,
    risk_halted: false,
    params: {
      efficiency_period: 14,
      min_efficiency_ratio: 0.28,
      fast_ema_period: 20,
      slow_ema_period: 60,
      atr_period: 14,
      entry_lookback: 20,
      min_volume_mult: 1.1,
      max_long_funding_annual_pct: 60.0,
      min_short_funding_annual_pct: -40.0,
      risk_per_trade_pct: 1.0,
      stop_atr_mult: 2.2,
      breakeven_r_mult: 1.5,
      partial_tp_ratio: 0.4,
      trail_atr_mult: 2.8,
      max_leverage: 3.0,
      max_notional_usdt: 25000.0,
      allow_short: true,
    },
    param_schema: [
      {
        name: 'max_notional_usdt',
        label_zh: '最大持仓资金上限',
        label_en: 'Max Position Notional',
        type: 'number',
        default: 25000,
        min: 100,
        max: 5000000,
        step: 500,
        unit: 'USDT',
        description_zh: '单策略允许的最大持仓名义金额上限',
      },
      {
        name: 'risk_per_trade_pct',
        label_zh: '单笔风险比例',
        label_en: 'Risk Per Trade',
        type: 'number',
        default: 1.0,
        min: 0.1,
        max: 5.0,
        step: 0.1,
        unit: '%',
        description_zh: '单笔初始止损对应的账户净值风险比例',
      },
      {
        name: 'max_leverage',
        label_zh: '最大有效杠杆',
        label_en: 'Max Leverage',
        type: 'number',
        default: 3.0,
        min: 1.0,
        max: 10.0,
        step: 0.5,
        unit: 'x',
        description_zh: '策略单笔持仓的最高杠杆限制',
      },
      {
        name: 'entry_lookback',
        label_zh: '突破回看周期',
        label_en: 'Breakout Lookback',
        type: 'integer',
        default: 20,
        min: 5,
        max: 120,
        step: 1,
        unit: 'bars',
        description_zh: '通道高低点突破判断的历史 K 线数量',
      },
      {
        name: 'min_efficiency_ratio',
        label_zh: '趋势过滤阈值',
        label_en: 'Min Trend Efficiency',
        type: 'number',
        default: 0.28,
        min: 0.05,
        max: 0.9,
        step: 0.02,
        description_zh: '过滤横盘震荡噪音，高于该值才确认趋势',
      },
      {
        name: 'stop_atr_mult',
        label_zh: '初始止损宽度 (ATR)',
        label_en: 'Initial Stop (ATR)',
        type: 'number',
        default: 2.2,
        min: 0.8,
        max: 6.0,
        step: 0.1,
        unit: 'ATR',
        description_zh: '开仓时立即挂出的保护性止损距离',
      },
      {
        name: 'trail_atr_mult',
        label_zh: '移动止损宽度 (ATR)',
        label_en: 'Trailing Stop (ATR)',
        type: 'number',
        default: 2.8,
        min: 1.0,
        max: 8.0,
        step: 0.1,
        unit: 'ATR',
        description_zh: '盈利后随趋势自动上移的追踪止损距离',
      },
      {
        name: 'partial_tp_ratio',
        label_zh: '分批止盈比例',
        label_en: 'Partial Take-Profit Ratio',
        type: 'number',
        default: 0.4,
        min: 0.0,
        max: 0.8,
        step: 0.05,
        description_zh: '达到目标盈亏比时落袋为安的平仓比例',
      },
      {
        name: 'allow_short',
        label_zh: '允许下跌趋势做空',
        label_en: 'Enable Short Positions',
        type: 'boolean',
        default: true,
        description_zh: '在确认下跌行情中顺势做空获取双向收益',
      },
    ],
    metrics: {
      realized_pnl_usdt: 0,
      unrealized_pnl_usdt: 0,
      sharpe_ratio: 0,
      win_rate_pct: 0,
      total_trades: 0,
      max_drawdown_pct: 0,
    },
    live_signals: {},
  },
];

export function buildPreviewKlines(
  symbol = 'BTCUSDT',
  product: ProductType = 'USD_M',
  interval: KlineInterval = '15m',
  count = 160,
): MarketKlinesResponse {
  const basePrice = symbol === 'ETHUSDT' ? 3240 : symbol === 'SOLUSDT' ? 168 : 85400;
  const intervalSecs: Record<KlineInterval, number> = {
    '1m': 60,
    '5m': 300,
    '15m': 900,
    '1h': 3600,
    '4h': 14400,
    '1d': 86400,
  };
  const step = intervalSecs[interval];
  const nowSec = Math.floor(Date.now() / 1000 / step) * step;
  const bars: KlineBar[] = [];
  const markers: TradeMarker[] = [];

  let price = basePrice * 0.965;
  let emaFast = price;
  let emaSlow = price;
  const kFast = 2 / 22;
  const kSlow = 2 / 56;

  for (let i = count - 1; i >= 0; i--) {
    const t = nowSec - i * step;
    const seed = Math.sin(i * 0.37 + basePrice * 0.001) + Math.cos(i * 0.13) * 0.7;
    const open = price;
    const pctMove = seed * 0.0028 + 0.00022;
    const close = open * (1 + pctMove);
    const wick = Math.abs(seed) * 0.0018 + 0.0008;
    const high = Math.max(open, close) * (1 + wick);
    const low = Math.min(open, close) * (1 - wick);
    const volume = Number((120 + Math.abs(seed) * 280).toFixed(2));
    emaFast = close * kFast + emaFast * (1 - kFast);
    emaSlow = close * kSlow + emaSlow * (1 - kSlow);
    const atr = close * 0.0075;
    const atrStop = close >= emaSlow ? close - atr * 2.0 : close + atr * 2.0;

    bars.push({
      time: t,
      ts_iso: new Date(t * 1000).toISOString(),
      open: Number(open.toFixed(2)),
      high: Number(high.toFixed(2)),
      low: Number(low.toFixed(2)),
      close: Number(close.toFixed(2)),
      volume,
      ema_fast: Number(emaFast.toFixed(2)),
      ema_slow: Number(emaSlow.toFixed(2)),
      atr_stop: Number(atrStop.toFixed(2)),
    });
    price = close;
  }

  return { symbol, product, interval, source: 'demo', bars, markers };
}

export function buildPreviewSnapshot(symbol = 'BTCUSDT'): MarketSnapshot {
  const base = symbol === 'ETHUSDT' ? 3248.5 : symbol === 'SOLUSDT' ? 171.2 : 85420.5;
  const tick = symbol === 'BTCUSDT' ? 0.5 : symbol === 'ETHUSDT' ? 0.05 : 0.01;
  const spotBid = base - tick * 6;
  const spotAsk = base - tick * 5;
  const perpBid = base;
  const perpAsk = base + tick;
  const basisBps = ((perpBid - spotAsk) / spotAsk) * 10000;

  const bids = Array.from({ length: 12 }, (_, idx) => {
    const price = Number((perpBid - idx * tick * 2).toFixed(2));
    const qty = Number((0.45 + ((idx * 17) % 11) * 0.28).toFixed(3));
    return { price, qty };
  });
  const asks = Array.from({ length: 12 }, (_, idx) => {
    const price = Number((perpAsk + idx * tick * 2).toFixed(2));
    const qty = Number((0.42 + ((idx * 13) % 11) * 0.31).toFixed(3));
    return { price, qty };
  });

  const nextFunding = Math.ceil(Date.now() / (8 * 3600 * 1000)) * (8 * 3600 * 1000);
  return {
    symbol,
    source: 'demo',
    spot_bid: Number(spotBid.toFixed(2)),
    spot_ask: Number(spotAsk.toFixed(2)),
    spot_last: Number(((spotBid + spotAsk) / 2).toFixed(2)),
    perp_bid: Number(perpBid.toFixed(2)),
    perp_ask: Number(perpAsk.toFixed(2)),
    perp_last: Number(perpBid.toFixed(2)),
    mark_price: Number((perpBid + tick * 0.4).toFixed(2)),
    index_price: Number((spotAsk + tick * 0.8).toFixed(2)),
    basis_bps: Number(basisBps.toFixed(2)),
    funding_rate: 0.000142,
    annual_funding_pct: 15.55,
    next_funding_time_ms: nextFunding,
    bids,
    asks,
    ts_iso: new Date().toISOString(),
  };
}

export const PREVIEW_POSITIONS: PositionRow[] = [];
export const PREVIEW_ORDERS: OrderRow[] = [];
export const PREVIEW_FILLS: FillRow[] = [];
export const PREVIEW_FUNDING: FundingRow[] = [];
export const PREVIEW_RISK_EVENTS: RiskEvent[] = [];
export const PREVIEW_LOGS: LogEntry[] = [];

export const PREVIEW_CREDENTIALS: MaskedCredentials = {
  configured: false,
  environment: 'SANDBOX',
  api_key_masked: '',
  has_api_secret: false,
  proxy_url: '',
  sbe_enabled: false,
  updated_at: null,
};

export const PREVIEW_ALERTS: AlertConfig = {
  enabled: false,
  cooldown_secs: 60,
  telegram_enabled: false,
  telegram_bot_token_masked: '',
  telegram_chat_id: '',
  feishu_enabled: false,
  feishu_webhook_url: '',
  feishu_has_secret: false,
  webhook_enabled: false,
  webhook_url: '',
};

export const PREVIEW_BACKTEST_RUNS: BacktestRunResult[] = [];
