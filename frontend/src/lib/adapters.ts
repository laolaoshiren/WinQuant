import type {
  AlertConfig,
  BacktestMetrics,
  BacktestRunResult,
  BacktestTrade,
  ConnectionTestResult,
  EquityPoint,
  FillRow,
  FundingRow,
  KlineBar,
  KlineInterval,
  LogEntry,
  MarketKlinesResponse,
  MarketSnapshot,
  MaskedCredentials,
  MonthlyReturnCell,
  OrderRow,
  PositionRow,
  ProductType,
  RiskConfig,
  RiskEvent,
  RiskUtilization,
  StrategyInfo,
  StrategyParamSpec,
  SystemStatus,
  TelemetryFrame,
  TradeMarker,
  TradingEnvironment,
} from '@/types/api';

type AnyRec = Record<string, unknown>;

function num(v: unknown, fallback = 0): number {
  if (typeof v === 'number' && Number.isFinite(v)) return v;
  if (typeof v === 'string' && v.trim() !== '') {
    const parsed = Number(v);
    if (Number.isFinite(parsed)) return parsed;
  }
  return fallback;
}

function optNum(v: unknown): number | null {
  if (v === null || v === undefined || v === '') return null;
  const n = num(v, Number.NaN);
  return Number.isFinite(n) ? n : null;
}

function str(v: unknown, fallback = ''): string {
  if (typeof v === 'string') return v;
  if (v === null || v === undefined) return fallback;
  return String(v);
}

function bool(v: unknown, fallback = false): boolean {
  if (typeof v === 'boolean') return v;
  return fallback;
}

export function normalizeParamSchema(
  rawSchema: unknown,
  currentParams: Record<string, unknown> = {},
): StrategyParamSpec[] {
  if (Array.isArray(rawSchema)) {
    return rawSchema as StrategyParamSpec[];
  }
  if (!rawSchema || typeof rawSchema !== 'object') {
    return Object.entries(currentParams).map(([name, val]) => ({
      name,
      label_zh: name,
      label_en: name,
      type: typeof val === 'boolean' ? 'boolean' : typeof val === 'number' ? 'number' : 'string',
      default: (val as number | boolean | string) ?? '',
      description_zh: '',
    }));
  }

  const schemaObj = rawSchema as AnyRec;
  const props =
    schemaObj.properties && typeof schemaObj.properties === 'object'
      ? (schemaObj.properties as Record<string, AnyRec>)
      : (schemaObj as Record<string, AnyRec>);

  return Object.entries(props).map(([name, spec]) => {
    const s = (spec ?? {}) as AnyRec;
    const rawType = str(s.type, typeof currentParams[name]);
    const options = Array.isArray(s.enum)
      ? s.enum.map(String)
      : Array.isArray(s.options)
        ? s.options.map(String)
        : undefined;
    let type: StrategyParamSpec['type'] = 'string';
    if (options && options.length > 0) type = 'select';
    else if (rawType === 'boolean') type = 'boolean';
    else if (rawType === 'integer') type = 'integer';
    else if (rawType === 'number') type = 'number';

    const defVal =
      s.default !== undefined
        ? (s.default as number | boolean | string)
        : ((currentParams[name] as number | boolean | string) ?? '');

    return {
      name,
      label_zh: str(s.label_zh ?? s['x-label-zh'] ?? s.title ?? name),
      label_en: str(s.label_en ?? s['x-label-en'] ?? s.title ?? name),
      type,
      default: defVal,
      min: optNum(s.minimum ?? s.min) ?? undefined,
      max: optNum(s.maximum ?? s.max) ?? undefined,
      step: optNum(s.step ?? s.multipleOf) ?? (type === 'integer' ? 1 : 0.1),
      options,
      description_zh: str(s.description_zh ?? s['x-description-zh'] ?? s.description ?? ''),
      description_en: s.description_en ? str(s.description_en) : s['x-description-en'] ? str(s['x-description-en']) : undefined,
      unit: s.unit ? str(s.unit) : s['x-unit'] ? str(s['x-unit']) : undefined,
    };
  });
}

export function normalizeStrategy(raw: AnyRec): StrategyInfo {
  const params = ((raw.params as Record<string, number | boolean | string>) ?? {}) as Record<
    string,
    number | boolean | string
  >;
  const metricsRaw = (raw.metrics as AnyRec) ?? {};
  const realized = num(metricsRaw.realized_pnl_usdt ?? metricsRaw.total_pnl_usdt, 0);
  const unrealized = num(metricsRaw.unrealized_pnl_usdt ?? metricsRaw.daily_pnl_usdt, 0);
  return {
    strategy_id: str(raw.strategy_id),
    class_name: str(raw.class_name ?? raw.strategy_id),
    name_zh: str(raw.name_zh ?? raw.name ?? raw.strategy_id),
    name_en: str(raw.name_en ?? raw.subtitle ?? raw.class_name ?? raw.strategy_id),
    description_zh: str(raw.description_zh ?? raw.description ?? ''),
    category: str(raw.category ?? 'QUANT'),
    symbols: Array.isArray(raw.symbols)
      ? raw.symbols.map(String)
      : Array.isArray(raw.markets)
        ? raw.markets.map(String)
        : ['BTCUSDT'],
    status: (str(raw.status, 'STOPPED').toUpperCase() as StrategyInfo['status']) || 'STOPPED',
    entries_paused: bool(raw.entries_paused),
    risk_halted: bool(raw.risk_halted),
    params,
    param_schema: normalizeParamSchema(raw.param_schema, params),
    metrics: {
      realized_pnl_usdt: realized,
      unrealized_pnl_usdt: unrealized,
      sharpe_ratio: num(metricsRaw.sharpe_ratio),
      win_rate_pct: num(metricsRaw.win_rate_pct),
      total_trades: num(metricsRaw.total_trades),
      max_drawdown_pct: num(metricsRaw.max_drawdown_pct),
    },
    live_signals: (raw.live_signals as StrategyInfo['live_signals']) ?? {},
    updated_at: str(raw.updated_ts_iso ?? raw.updated_at ?? ''),
  };
}

export function normalizeMarketKlines(raw: AnyRec): MarketKlinesResponse {
  const overlays = (raw.overlays as AnyRec) ?? {};
  const emaFastMap = new Map<number, number>();
  const emaSlowMap = new Map<number, number>();
  const atrLongMap = new Map<number, number>();
  const atrShortMap = new Map<number, number>();

  for (const pt of (overlays.ema_fast as AnyRec[]) ?? []) {
    emaFastMap.set(num(pt.time), num(pt.value));
  }
  for (const pt of (overlays.ema_slow as AnyRec[]) ?? []) {
    emaSlowMap.set(num(pt.time), num(pt.value));
  }
  for (const pt of (overlays.atr_stop_long as AnyRec[]) ?? []) {
    atrLongMap.set(num(pt.time), num(pt.value));
  }
  for (const pt of (overlays.atr_stop_short as AnyRec[]) ?? []) {
    atrShortMap.set(num(pt.time), num(pt.value));
  }

  const bars: KlineBar[] = ((raw.bars as AnyRec[]) ?? []).map((b) => {
    const t = num(b.time);
    const close = num(b.close);
    const emaSlow = b.ema_slow !== undefined ? optNum(b.ema_slow) : (emaSlowMap.get(t) ?? null);
    const atrVal =
      b.atr_stop !== undefined
        ? optNum(b.atr_stop)
        : emaSlow !== null && close < emaSlow
          ? (atrShortMap.get(t) ?? atrLongMap.get(t) ?? null)
          : (atrLongMap.get(t) ?? atrShortMap.get(t) ?? null);
    return {
      time: t,
      ts_iso: b.ts_iso ? str(b.ts_iso) : undefined,
      open: num(b.open),
      high: num(b.high),
      low: num(b.low),
      close,
      volume: num(b.volume),
      ema_fast: b.ema_fast !== undefined ? optNum(b.ema_fast) : (emaFastMap.get(t) ?? null),
      ema_slow: emaSlow,
      atr_stop: atrVal,
    };
  });

  const markers: TradeMarker[] = ((raw.markers as AnyRec[]) ?? []).map((m) => ({
    time: num(m.time),
    side: str(m.side, 'BUY').toUpperCase() === 'SELL' ? 'SELL' : 'BUY',
    price: num(m.price),
    qty: num(m.qty),
    text: str(m.text, str(m.side)),
    strategy_id: m.strategy_id ? str(m.strategy_id) : undefined,
  }));

  return {
    symbol: str(raw.symbol, 'BTCUSDT'),
    product: (str(raw.product, 'USD_M') as ProductType) || 'USD_M',
    interval: (str(raw.interval, '15m') as KlineInterval) || '15m',
    source: (str(raw.source, 'demo') as MarketKlinesResponse['source']) || 'demo',
    bars,
    markers,
  };
}

export function normalizeMarketSnapshot(raw: AnyRec): MarketSnapshot {
  const ob = (raw.orderbook as AnyRec) ?? {};
  const bidsRaw = (ob.bids as AnyRec[]) ?? (raw.bids as AnyRec[]) ?? [];
  const asksRaw = (ob.asks as AnyRec[]) ?? (raw.asks as AnyRec[]) ?? [];
  return {
    symbol: str(raw.symbol, 'BTCUSDT'),
    source: raw.source === 'binance_live' ? 'binance_live' : 'demo',
    spot_bid: num(raw.spot_bid),
    spot_ask: num(raw.spot_ask),
    spot_last: num(raw.spot_last),
    perp_bid: num(raw.perp_bid),
    perp_ask: num(raw.perp_ask),
    perp_last: num(raw.perp_last),
    mark_price: num(raw.mark_price),
    index_price: num(raw.index_price),
    basis_bps: num(raw.basis_bps),
    funding_rate: num(raw.funding_rate),
    annual_funding_pct: num(raw.annual_funding_pct),
    next_funding_time_ms: num(raw.next_funding_ms ?? raw.next_funding_time_ms, Date.now() + 3600000),
    bids: bidsRaw.map((l) => ({ price: num(l.price), qty: num(l.qty), total: optNum(l.total) ?? undefined })),
    asks: asksRaw.map((l) => ({ price: num(l.price), qty: num(l.qty), total: optNum(l.total) ?? undefined })),
    ts_iso: str(raw.ts_iso, new Date().toISOString()),
  };
}

export function normalizePosition(raw: AnyRec): PositionRow {
  const prod = str(raw.product_type ?? raw.product, 'USD_M').toUpperCase();
  return {
    position_id: str(raw.position_id, `${raw.strategy_id}-${raw.instrument_id}`),
    strategy_id: str(raw.strategy_id),
    instrument_id: str(raw.instrument_id),
    symbol: str(raw.symbol, str(raw.instrument_id).split('.')[0]),
    product: prod === 'SPOT' ? 'SPOT' : 'USD_M',
    side: (str(raw.side, 'LONG').toUpperCase() as PositionRow['side']) || 'LONG',
    qty: num(raw.quantity ?? raw.qty),
    avg_entry_price: num(raw.avg_px_open ?? raw.avg_entry_price),
    mark_price: num(raw.mark_px ?? raw.mark_price),
    notional_usdt: num(raw.notional_usdt),
    leverage: num(raw.leverage, 1),
    unrealized_pnl_usdt: num(raw.unrealized_pnl_usdt),
    realized_pnl_usdt: num(raw.realized_pnl_usdt),
    liquidation_price: optNum(raw.liquidation_px ?? raw.liquidation_price),
    reconciled: bool(raw.reconciled, true),
    ts_ns: str(raw.ts_ns, '0'),
    ts_iso: str(raw.ts_iso, new Date().toISOString()),
  };
}

export function normalizeOrder(raw: AnyRec): OrderRow {
  return {
    client_order_id: str(raw.client_order_id),
    venue_order_id: raw.venue_order_id ? str(raw.venue_order_id) : null,
    strategy_id: str(raw.strategy_id),
    instrument_id: str(raw.instrument_id),
    side: str(raw.side, 'BUY').toUpperCase() === 'SELL' ? 'SELL' : 'BUY',
    order_type: str(raw.order_type, 'LIMIT'),
    time_in_force: str(raw.time_in_force, 'GTC'),
    price: optNum(raw.price ?? raw.avg_px),
    qty: num(raw.quantity ?? raw.qty),
    filled_qty: num(raw.filled_qty),
    status: str(raw.status, 'OPEN'),
    reduce_only: bool(raw.reduce_only),
    reconciled: bool(raw.reconciled, true),
    ts_ns: str(raw.updated_ts_ns ?? raw.ts_ns, '0'),
    ts_iso: str(raw.updated_ts_iso ?? raw.ts_iso, new Date().toISOString()),
  };
}

export function normalizeFill(raw: AnyRec): FillRow {
  const price = num(raw.last_px ?? raw.price);
  const qty = num(raw.last_qty ?? raw.qty);
  return {
    fill_id: str(raw.trade_id ?? raw.fill_id),
    client_order_id: str(raw.client_order_id),
    strategy_id: str(raw.strategy_id),
    instrument_id: str(raw.instrument_id),
    side: str(raw.side, 'BUY').toUpperCase() === 'SELL' ? 'SELL' : 'BUY',
    price,
    qty,
    quote_qty: num(raw.quote_qty, price * qty),
    commission_usdt: num(raw.commission ?? raw.commission_usdt),
    liquidity: str(raw.liquidity_side ?? raw.liquidity, 'TAKER').toUpperCase() === 'MAKER' ? 'MAKER' : 'TAKER',
    realized_pnl_usdt: num(raw.realized_pnl ?? raw.realized_pnl_usdt),
    ts_ns: str(raw.ts_ns, '0'),
    ts_iso: str(raw.ts_iso, new Date().toISOString()),
  };
}

export function normalizeFunding(raw: AnyRec): FundingRow {
  return {
    funding_id: str(raw.funding_id),
    strategy_id: str(raw.strategy_id),
    instrument_id: str(raw.instrument_id),
    funding_rate: num(raw.funding_rate),
    position_notional_usdt: num(raw.position_notional_usdt),
    payment_usdt: num(raw.payment_usdt),
    ts_ns: str(raw.ts_ns, '0'),
    ts_iso: str(raw.ts_iso, new Date().toISOString()),
  };
}

export function normalizeRiskEvent(raw: AnyRec): RiskEvent {
  const sev = str(raw.severity, 'INFO').toUpperCase();
  return {
    event_id: str(raw.event_id, crypto.randomUUID?.() ?? String(Date.now())),
    ts_ns: str(raw.ts_ns, '0'),
    ts_iso: str(raw.ts_iso, new Date().toISOString()),
    rule: str(raw.rule, 'RISK_GUARD'),
    severity: sev === 'CRITICAL' ? 'CRITICAL' : sev === 'WARN' || sev === 'WARNING' ? 'WARN' : 'INFO',
    action: (str(raw.action, 'LOG').toUpperCase() as RiskEvent['action']) || 'LOG',
    message: str(raw.message),
    details: (raw.details as Record<string, unknown>) ?? undefined,
  };
}

export function normalizeLogEntry(raw: AnyRec, index = 0): LogEntry {
  const lvl = str(raw.level, 'INFO').toUpperCase();
  return {
    log_id: str(raw.log_id, `${raw.ts_ns ?? Date.now()}-${index}`),
    ts_ns: str(raw.ts_ns, '0'),
    ts_iso: str(raw.ts_iso, new Date().toISOString()),
    level: lvl === 'ERROR' ? 'ERROR' : lvl === 'WARN' || lvl === 'WARNING' ? 'WARN' : lvl === 'DEBUG' ? 'DEBUG' : 'INFO',
    component: str(raw.component ?? raw.logger ?? raw.source ?? 'engine'),
    message: str(raw.message),
  };
}

function normalizeBacktestMetrics(raw: AnyRec, initialCap: number): BacktestMetrics {
  const totalReturn = num(raw.total_return_pct);
  return {
    total_return_pct: totalReturn,
    cagr_pct: num(raw.cagr_pct),
    sharpe_ratio: num(raw.sharpe_ratio),
    sortino_ratio: num(raw.sortino_ratio),
    calmar_ratio: num(raw.calmar_ratio),
    max_drawdown_pct: num(raw.max_drawdown_pct),
    win_rate_pct: num(raw.win_rate_pct),
    profit_factor: num(raw.profit_factor),
    total_trades: num(raw.total_trades),
    total_fees_usdt: num(raw.total_fees_usdt),
    funding_pnl_usdt: num(raw.funding_pnl_usdt ?? raw.estimated_funding_pnl_usdt),
    final_equity_usdt: num(raw.final_equity_usdt, initialCap * (1 + totalReturn / 100)),
  };
}

export function normalizeBacktestRun(raw: AnyRec): BacktestRunResult {
  const cfg = (raw.config as AnyRec) ?? {};
  const initialCap = num(raw.initial_capital_usdt ?? cfg.initial_capital_usdt, 10000);
  const metricsRaw = (raw.metrics as AnyRec) ?? {};
  const stressRaw = (raw.stress_metrics ??
    (raw.stress_test && typeof raw.stress_test === 'object'
      ? ((raw.stress_test as AnyRec).metrics ?? raw.stress_test)
      : null)) as AnyRec | null;

  const eqCurve: EquityPoint[] = ((raw.equity_curve as AnyRec[]) ?? []).map((p) => ({
    time: num(p.time),
    ts_iso: p.ts_iso ? str(p.ts_iso) : undefined,
    equity: num(p.equity ?? p.value),
    drawdown_pct: num(p.drawdown_pct),
  }));

  const monthly: MonthlyReturnCell[] = ((raw.monthly_returns as AnyRec[]) ?? []).map((m) => {
    if (m.year !== undefined && m.month !== undefined) {
      return { year: num(m.year), month: num(m.month), return_pct: num(m.return_pct) };
    }
    const label = str(m.month ?? m.period ?? '2026-01');
    const [yStr, moStr] = label.split('-');
    return {
      year: num(yStr, 2026),
      month: num(moStr, 1),
      return_pct: num(m.return_pct ?? m.value),
    };
  });

  const trades: BacktestTrade[] = ((raw.trades as AnyRec[]) ?? []).map((t, idx) => ({
    trade_id: str(t.trade_id ?? `BT-${idx + 1}`),
    symbol: str(t.symbol ?? raw.symbol),
    side: str(t.side, 'BUY').toUpperCase() === 'SELL' ? 'SELL' : 'BUY',
    entry_time: num(t.entry_time ?? t.time),
    exit_time: optNum(t.exit_time) ?? undefined,
    entry_ts_iso: str(t.entry_ts_iso ?? t.ts_iso ?? ''),
    exit_ts_iso: t.exit_ts_iso ? str(t.exit_ts_iso) : undefined,
    entry_price: num(t.entry_price ?? t.price),
    exit_price: optNum(t.exit_price) ?? undefined,
    qty: num(t.qty ?? t.quantity),
    pnl_usdt: num(t.pnl_usdt ?? t.realized_pnl_usdt),
    fee_usdt: num(t.fee_usdt ?? t.commission_usdt),
    reason: t.reason ? str(t.reason) : undefined,
  }));

  const markersRaw = (raw.trade_markers as AnyRec[]) ?? (raw.markers as AnyRec[]) ?? [];
  const tradeMarkers: TradeMarker[] = markersRaw.map((m) => ({
    time: num(m.time),
    side: str(m.side, 'BUY').toUpperCase() === 'SELL' ? 'SELL' : 'BUY',
    price: num(m.price),
    qty: num(m.qty),
    text: str(m.text, str(m.side)),
    strategy_id: m.strategy_id ? str(m.strategy_id) : str(raw.strategy_id),
  }));

  return {
    run_id: str(raw.run_id),
    strategy_id: str(raw.strategy_id),
    strategy_name: raw.strategy_name ? str(raw.strategy_name) : undefined,
    symbol: str(raw.symbol, 'BTCUSDT'),
    interval: str(raw.interval, '1h'),
    status: (str(raw.status, 'COMPLETED').toUpperCase() as BacktestRunResult['status']) || 'COMPLETED',
    created_at: str(raw.completed_ts_iso ?? raw.ts_iso ?? raw.created_at ?? new Date().toISOString()),
    initial_capital_usdt: initialCap,
    metrics: normalizeBacktestMetrics(metricsRaw, initialCap),
    stress_metrics: stressRaw ? normalizeBacktestMetrics(stressRaw, initialCap) : null,
    equity_curve: eqCurve,
    monthly_returns: monthly,
    trades,
    trade_markers: tradeMarkers,
    data_source: raw.data_source ? str(raw.data_source) : undefined,
    auto_synced: typeof raw.auto_synced === 'boolean' ? raw.auto_synced : undefined,
    error: raw.error ? str(raw.error) : null,
  };
}

export function normalizeCredentials(raw: AnyRec): MaskedCredentials {
  return {
    configured: bool(raw.configured),
    environment: (str(raw.environment, 'SANDBOX').toUpperCase() as TradingEnvironment) || 'SANDBOX',
    api_key_masked: str(raw.api_key_masked),
    has_api_secret: bool(raw.has_api_secret, Boolean(raw.api_secret_masked)),
    proxy_url: str(raw.proxy_url ?? ''),
    sbe_enabled: bool(raw.sbe_enabled ?? raw.spot_sbe_enabled),
    updated_at: raw.updated_at ? str(raw.updated_at) : null,
  };
}

export function normalizeConnectionTest(raw: AnyRec): ConnectionTestResult {
  return {
    reachable: bool(raw.reachable),
    rtt_ms: optNum(raw.rtt_ms),
    spot_ok: bool(raw.spot_ok),
    futures_ok: bool(raw.futures_ok),
    withdraw_permission_warning: bool(raw.withdraw_permission_warning),
    permissions: Array.isArray(raw.permissions) ? raw.permissions.map(String) : [],
    error: raw.error ? str(raw.error) : null,
  };
}

export function normalizeAlerts(raw: AnyRec): AlertConfig {
  const cfg = ((raw.config as AnyRec) ?? raw) as AnyRec;
  const tgToken = str(cfg.telegram_bot_token_masked ?? cfg.telegram_bot_token);
  const feishuUrl = str(cfg.feishu_webhook_url);
  const webhookUrl = str(cfg.webhook_url);
  return {
    enabled: bool(cfg.enabled),
    cooldown_secs: num(cfg.cooldown_secs, 60),
    telegram_enabled: bool(cfg.telegram_enabled, Boolean(tgToken || cfg.telegram_chat_id)),
    telegram_bot_token_masked: tgToken,
    telegram_chat_id: str(cfg.telegram_chat_id),
    feishu_enabled: bool(cfg.feishu_enabled, Boolean(feishuUrl)),
    feishu_webhook_url: feishuUrl,
    feishu_has_secret: bool(cfg.feishu_has_secret, Boolean(cfg.feishu_secret)),
    webhook_enabled: bool(cfg.webhook_enabled, Boolean(webhookUrl)),
    webhook_url: webhookUrl,
  };
}

export function normalizeRiskConfigResponse(raw: AnyRec): {
  config: RiskConfig;
  utilization?: RiskUtilization;
} {
  const cfgRaw = ((raw.config as AnyRec) ?? raw) as AnyRec;
  const config: RiskConfig = {
    enabled: bool(cfgRaw.enabled, true),
    max_drawdown_pct: num(cfgRaw.max_drawdown_pct, 8),
    daily_loss_limit_usdt: num(cfgRaw.daily_loss_limit_usdt, 500),
    daily_loss_limit_pct: num(cfgRaw.daily_loss_limit_pct, 4),
    max_total_notional_usdt: num(cfgRaw.max_total_notional_usdt, 50000),
    max_leverage: num(cfgRaw.max_leverage, 3),
    min_margin_ratio_pct: num(cfgRaw.min_margin_ratio_pct, 15),
    stale_quote_secs: num(cfgRaw.stale_quote_secs, 30),
    auto_exit_on_disconnect: bool(cfgRaw.auto_exit_on_disconnect, false),
    max_queue_warnings_before_halt: num(cfgRaw.max_queue_warnings_before_halt, 5),
  };
  const utilRaw = raw.utilization as AnyRec | undefined;
  const utilization: RiskUtilization | undefined = utilRaw
    ? {
        current_drawdown_pct: num(utilRaw.current_drawdown_pct),
        daily_loss_usdt: num(utilRaw.daily_loss_usdt),
        daily_loss_pct: num(utilRaw.daily_loss_pct),
        total_notional_usdt: num(utilRaw.total_notional_usdt),
        effective_leverage: num(utilRaw.effective_leverage),
        margin_ratio_pct: num(utilRaw.margin_ratio_pct, 100),
        max_quote_age_secs: num(utilRaw.max_quote_age_secs),
        queue_warnings: num(utilRaw.queue_warnings),
      }
    : undefined;
  return { config, utilization };
}

export function normalizeWsFrame(raw: AnyRec): TelemetryFrame {
  const body = ((raw.data as AnyRec) ?? (raw.payload as AnyRec) ?? {}) as AnyRec;
  const payload: NonNullable<TelemetryFrame['payload']> = {};

  if (body.system && typeof body.system === 'object') {
    payload.system = body.system as Partial<SystemStatus>;
  }
  if (body.summary && typeof body.summary === 'object') {
    payload.summary = body.summary as TelemetryFrame['payload'] extends { summary?: infer S } ? S : never;
  }
  if (Array.isArray(body.strategies)) {
    payload.strategies = (body.strategies as AnyRec[]).map(normalizeStrategy);
  }
  if (Array.isArray(body.positions)) {
    payload.positions = (body.positions as AnyRec[]).map(normalizePosition);
  }
  if (Array.isArray(body.orders)) {
    payload.orders = (body.orders as AnyRec[]).map(normalizeOrder);
  }
  if (Array.isArray(body.fills)) {
    payload.fills = (body.fills as AnyRec[]).map(normalizeFill);
  }
  if (Array.isArray(body.funding)) {
    payload.funding = (body.funding as AnyRec[]).map(normalizeFunding);
  }
  if (Array.isArray(body.risk_events)) {
    payload.risk_events = (body.risk_events as AnyRec[]).map(normalizeRiskEvent);
  }
  if (Array.isArray(body.logs)) {
    payload.logs = (body.logs as AnyRec[]).map((l, i) => normalizeLogEntry(l, i));
  }
  if (body.market_tick && typeof body.market_tick === 'object') {
    payload.market_tick = body.market_tick as NonNullable<TelemetryFrame['payload']>['market_tick'];
  }

  return {
    type: (str(raw.type, 'delta') as TelemetryFrame['type']) || 'delta',
    seq: num(raw.seq),
    ts_iso: str(raw.ts_iso, new Date().toISOString()),
    payload: Object.keys(payload).length > 0 ? payload : undefined,
  };
}
