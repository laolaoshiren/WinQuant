export type ThemeMode = 'dark' | 'light';
export type PnlColorMode = 'intl' | 'cn';
export type Locale = 'zh' | 'en';
export type TradingEnvironment = 'SANDBOX' | 'TESTNET' | 'DEMO' | 'LIVE';
export type EngineState = 'STOPPED' | 'STARTING' | 'RUNNING' | 'STOPPING' | 'HALTED' | 'ERROR';
export type ProductType = 'SPOT' | 'USD_M';
export type KlineInterval = '1m' | '5m' | '15m' | '1h' | '4h' | '1d';

export type RouteId = 'overview' | 'markets' | 'strategies' | 'activity' | 'settings';
export type SettingsTab = 'exchange' | 'risk' | 'notifications' | 'general';

export interface SystemStatus {
  mode: 'local' | 'production';
  environment: TradingEnvironment;
  engine_state: EngineState;
  uptime_secs: number;
  nautilus_version: string;
  binance_spot_connected: boolean;
  binance_futures_connected: boolean;
  binance_rtt_ms: number | null;
  active_strategies: number;
  risk_halted: boolean;
  kill_switch_reason: string | null;
  cpu_pct: number;
  memory_mb: number;
  queue_warnings: number;
  symbols?: string[];
  ts_iso?: string;
}

export interface EquityPoint {
  time: number; // UNIX seconds for Lightweight Charts
  ts_iso?: string;
  equity: number;
  drawdown_pct: number;
}

export interface DashboardSummary {
  total_equity_usdt: number;
  available_balance_usdt: number;
  used_margin_usdt: number;
  margin_ratio_pct: number;
  daily_pnl_usdt: number;
  daily_pnl_pct: number;
  total_pnl_usdt: number;
  max_drawdown_pct: number;
  current_drawdown_pct: number;
  sharpe_ratio: number;
  win_rate_pct: number;
  active_positions_count: number;
  open_orders_count: number;
  equity_curve: EquityPoint[];
}

export interface KlineBar {
  time: number; // UNIX seconds
  ts_iso?: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  ema_fast?: number | null;
  ema_slow?: number | null;
  atr_stop?: number | null;
}

export interface TradeMarker {
  time: number;
  side: 'BUY' | 'SELL';
  price: number;
  qty: number;
  text: string;
  strategy_id?: string;
}

export interface MarketKlinesResponse {
  symbol: string;
  product: ProductType;
  interval: KlineInterval;
  source: 'binance_live' | 'catalog' | 'demo';
  bars: KlineBar[];
  markers: TradeMarker[];
}

export interface OrderBookLevel {
  price: number;
  qty: number;
  total?: number;
}

export interface MarketSnapshot {
  symbol: string;
  source?: 'binance_live' | 'demo';
  spot_bid: number;
  spot_ask: number;
  spot_last: number;
  perp_bid: number;
  perp_ask: number;
  perp_last: number;
  mark_price: number;
  index_price: number;
  basis_bps: number;
  funding_rate: number; // raw e.g. 0.0001
  annual_funding_pct: number;
  next_funding_time_ms: number;
  bids: OrderBookLevel[];
  asks: OrderBookLevel[];
  ts_iso: string;
}

export interface StrategyParamSpec {
  name: string;
  label_zh: string;
  label_en: string;
  type: 'number' | 'integer' | 'boolean' | 'string' | 'select';
  default: number | boolean | string;
  min?: number;
  max?: number;
  step?: number;
  options?: string[];
  description_zh: string;
  description_en?: string;
  unit?: string;
}

export interface StrategyInfo {
  strategy_id: string;
  class_name: string;
  name_zh: string;
  name_en: string;
  description_zh: string;
  category: string;
  symbols: string[];
  status: 'RUNNING' | 'STOPPED' | 'PAUSED' | 'HALTED' | 'ERROR';
  entries_paused: boolean;
  risk_halted: boolean;
  params: Record<string, number | boolean | string>;
  param_schema: StrategyParamSpec[];
  metrics: {
    realized_pnl_usdt: number;
    unrealized_pnl_usdt: number;
    sharpe_ratio: number;
    win_rate_pct: number;
    total_trades: number;
    max_drawdown_pct: number;
  };
  live_signals: Record<string, number | string | boolean | null>;
  updated_at?: string;
}

export interface BacktestRequest {
  strategy_id: string;
  symbol: string;
  interval: KlineInterval;
  lookback_days?: number;
  auto_sync?: boolean;
  start_date?: string;
  end_date?: string;
  initial_capital_usdt: number;
  maker_fee_bps: number;
  taker_fee_bps: number;
  slippage_bps: number;
  leverage: number;
  run_stress_test: boolean;
  params: Record<string, number | boolean | string>;
}

export interface BacktestMetrics {
  total_return_pct: number;
  cagr_pct: number;
  sharpe_ratio: number;
  sortino_ratio: number;
  calmar_ratio: number;
  max_drawdown_pct: number;
  win_rate_pct: number;
  profit_factor: number;
  total_trades: number;
  total_fees_usdt: number;
  funding_pnl_usdt: number;
  final_equity_usdt: number;
}

export interface MonthlyReturnCell {
  year: number;
  month: number; // 1..12
  return_pct: number;
}

export interface BacktestTrade {
  trade_id: string;
  symbol: string;
  side: 'BUY' | 'SELL';
  entry_time: number;
  exit_time?: number;
  entry_ts_iso: string;
  exit_ts_iso?: string;
  entry_price: number;
  exit_price?: number;
  qty: number;
  pnl_usdt: number;
  fee_usdt: number;
  reason?: string;
}

export interface BacktestRunResult {
  run_id: string;
  strategy_id: string;
  strategy_name?: string;
  symbol: string;
  interval: string;
  status: 'COMPLETED' | 'RUNNING' | 'FAILED';
  created_at: string;
  initial_capital_usdt: number;
  metrics: BacktestMetrics;
  stress_metrics?: BacktestMetrics | null;
  equity_curve: EquityPoint[];
  monthly_returns: MonthlyReturnCell[];
  trades: BacktestTrade[];
  trade_markers: TradeMarker[];
  data_source?: string;
  auto_synced?: boolean;
  error?: string | null;
}

export interface RiskConfig {
  enabled: boolean;
  max_drawdown_pct: number;
  daily_loss_limit_usdt: number;
  daily_loss_limit_pct: number;
  max_total_notional_usdt: number;
  max_leverage: number;
  min_margin_ratio_pct: number;
  stale_quote_secs: number;
  auto_exit_on_disconnect: boolean;
  max_queue_warnings_before_halt: number;
}

export interface RiskUtilization {
  current_drawdown_pct: number;
  daily_loss_usdt: number;
  daily_loss_pct: number;
  total_notional_usdt: number;
  effective_leverage: number;
  margin_ratio_pct: number;
  max_quote_age_secs: number;
  queue_warnings: number;
}

export interface RiskEvent {
  event_id: string;
  ts_ns: string;
  ts_iso: string;
  rule: string;
  severity: 'INFO' | 'WARN' | 'CRITICAL';
  action: 'LOG' | 'WARN' | 'PAUSE_ENTRIES' | 'KILL_ALL' | 'RESUME';
  message: string;
  details?: Record<string, unknown>;
}

export interface PositionRow {
  position_id: string;
  strategy_id: string;
  instrument_id: string;
  symbol: string;
  product: ProductType;
  side: 'LONG' | 'SHORT' | 'FLAT';
  qty: number;
  avg_entry_price: number;
  mark_price: number;
  notional_usdt: number;
  leverage: number;
  unrealized_pnl_usdt: number;
  realized_pnl_usdt: number;
  liquidation_price: number | null;
  reconciled: boolean;
  ts_ns: string;
  ts_iso: string;
}

export interface OrderRow {
  client_order_id: string;
  venue_order_id: string | null;
  strategy_id: string;
  instrument_id: string;
  side: 'BUY' | 'SELL';
  order_type: string;
  time_in_force: string;
  price: number | null;
  qty: number;
  filled_qty: number;
  status: string;
  reduce_only: boolean;
  reconciled: boolean;
  ts_ns: string;
  ts_iso: string;
}

export interface FillRow {
  fill_id: string;
  client_order_id: string;
  strategy_id: string;
  instrument_id: string;
  side: 'BUY' | 'SELL';
  price: number;
  qty: number;
  quote_qty: number;
  commission_usdt: number;
  liquidity: 'MAKER' | 'TAKER';
  realized_pnl_usdt: number;
  ts_ns: string;
  ts_iso: string;
}

export interface FundingRow {
  funding_id: string;
  strategy_id: string;
  instrument_id: string;
  funding_rate: number;
  position_notional_usdt: number;
  payment_usdt: number;
  ts_ns: string;
  ts_iso: string;
}

export interface MaskedCredentials {
  configured: boolean;
  environment: TradingEnvironment;
  api_key_masked: string;
  has_api_secret: boolean;
  proxy_url: string;
  sbe_enabled: boolean;
  updated_at?: string | null;
}

export interface ConnectionTestResult {
  reachable: boolean;
  rtt_ms: number | null;
  spot_ok: boolean;
  futures_ok: boolean;
  withdraw_permission_warning: boolean;
  permissions: string[];
  error?: string | null;
}

export interface AlertConfig {
  enabled: boolean;
  cooldown_secs: number;
  telegram_enabled: boolean;
  telegram_bot_token_masked?: string;
  telegram_chat_id: string;
  feishu_enabled: boolean;
  feishu_webhook_url: string;
  feishu_has_secret?: boolean;
  webhook_enabled: boolean;
  webhook_url: string;
}

export interface LogEntry {
  log_id: string;
  ts_ns: string;
  ts_iso: string;
  level: 'DEBUG' | 'INFO' | 'WARN' | 'ERROR';
  component: string;
  message: string;
}

export interface TelemetryFrame {
  type: 'snapshot' | 'delta' | 'heartbeat';
  seq: number;
  ts_iso: string;
  payload?: {
    system?: Partial<SystemStatus>;
    summary?: Partial<DashboardSummary>;
    strategies?: StrategyInfo[];
    positions?: PositionRow[];
    orders?: OrderRow[];
    fills?: FillRow[];
    funding?: FundingRow[];
    risk_events?: RiskEvent[];
    logs?: LogEntry[];
    market_tick?: {
      symbol: string;
      product: ProductType;
      bar?: KlineBar;
      snapshot?: Partial<MarketSnapshot>;
    };
  };
}
