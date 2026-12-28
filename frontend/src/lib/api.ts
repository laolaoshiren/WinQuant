import {
  normalizeAlerts,
  normalizeBacktestRun,
  normalizeConnectionTest,
  normalizeCredentials,
  normalizeFill,
  normalizeFunding,
  normalizeLogEntry,
  normalizeMarketKlines,
  normalizeMarketSnapshot,
  normalizeOrder,
  normalizePosition,
  normalizeRiskConfigResponse,
  normalizeRiskEvent,
  normalizeStrategy,
} from '@/lib/adapters';
import type {
  AlertConfig,
  BacktestRequest,
  BacktestRunResult,
  ConnectionTestResult,
  DashboardSummary,
  FillRow,
  FundingRow,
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
  TradingEnvironment,
} from '@/types/api';

const API_BASE = '/api/v1';

type AnyRec = Record<string, unknown>;

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail || `HTTP ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

function getAuthHeaders(): Record<string, string> {
  const token =
    typeof window !== 'undefined' ? window.localStorage.getItem('nt_studio_token') : null;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...getAuthHeaders(),
      ...(init?.headers ?? {}),
    },
  });

  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = (await res.json()) as { detail?: string; message?: string };
      detail = body.detail ?? body.message ?? detail;
    } catch {
      // keep statusText
    }
    throw new ApiError(res.status, detail);
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

function unwrapArray(raw: unknown, key: string): AnyRec[] {
  if (Array.isArray(raw)) return raw as AnyRec[];
  if (raw && typeof raw === 'object') {
    const rec = raw as AnyRec;
    if (Array.isArray(rec[key])) return rec[key] as AnyRec[];
    if (Array.isArray(rec.items)) return rec.items as AnyRec[];
  }
  return [];
}

export const studioApi = {
  // System & Dashboard
  getSystemStatus: () => request<SystemStatus>('/system/status'),

  /**
   * Switches selected trading environment WITHOUT auto-starting the engine.
   */
  setEnvironment: (environment: TradingEnvironment) =>
    request<SystemStatus>('/system/environment', {
      method: 'POST',
      body: JSON.stringify({ environment }),
    }),

  startEngine: (payload: {
    environment: TradingEnvironment;
    symbols: string[];
    confirm_live?: boolean;
  }) =>
    request<{ ok: boolean; engine_state?: string; message?: string }>('/system/engine/start', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  stopEngine: (marketExitAll = false) =>
    request<{ ok: boolean; engine_state?: string; message?: string }>('/system/engine/stop', {
      method: 'POST',
      body: JSON.stringify({ market_exit_all: marketExitAll }),
    }),

  triggerKillSwitch: (payload: {
    confirm_phrase: string;
    reason: string;
    market_exit_all: boolean;
  }) =>
    request<{ ok: boolean; risk_halted?: boolean; message?: string }>('/system/kill-switch', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  resumeRisk: (confirm_phrase: string, reason = 'Operator resumed trading') =>
    request<{ ok: boolean; risk_halted?: boolean; message?: string }>('/system/risk/resume', {
      method: 'POST',
      body: JSON.stringify({ confirm_phrase, reason }),
    }),

  getDashboardSummary: () => request<DashboardSummary>('/dashboard/summary'),

  // Market (supports AbortSignal so stale requests never overwrite newer selections)
  getMarketKlines: async (
    params: {
      symbol: string;
      product: ProductType;
      interval: KlineInterval;
      limit?: number;
    },
    signal?: AbortSignal,
  ): Promise<MarketKlinesResponse> => {
    const q = new URLSearchParams({
      symbol: params.symbol,
      product: params.product,
      interval: params.interval,
      limit: String(params.limit ?? 300),
    });
    const raw = await request<AnyRec>(`/market/klines?${q.toString()}`, { signal });
    return normalizeMarketKlines(raw);
  },

  getMarketSnapshot: async (symbol: string, signal?: AbortSignal): Promise<MarketSnapshot> => {
    const raw = await request<AnyRec>(
      `/market/snapshot?symbol=${encodeURIComponent(symbol)}`,
      { signal },
    );
    return normalizeMarketSnapshot(raw);
  },

  // Strategies
  getStrategies: async (): Promise<StrategyInfo[]> => {
    const raw = await request<unknown>('/strategies');
    return unwrapArray(raw, 'strategies').map(normalizeStrategy);
  },

  startStrategy: async (strategyId: string) => {
    const raw = await request<AnyRec>(`/strategies/${encodeURIComponent(strategyId)}/start`, {
      method: 'POST',
      body: JSON.stringify({ reason: 'UI start' }),
    });
    return {
      ok: Boolean(raw.ok ?? true),
      message: String(raw.message ?? ''),
      strategy: raw.strategy ? normalizeStrategy(raw.strategy as AnyRec) : undefined,
    };
  },

  stopStrategy: async (strategyId: string) => {
    const raw = await request<AnyRec>(`/strategies/${encodeURIComponent(strategyId)}/stop`, {
      method: 'POST',
      body: JSON.stringify({ reason: 'UI stop' }),
    });
    return {
      ok: Boolean(raw.ok ?? true),
      message: String(raw.message ?? ''),
      strategy: raw.strategy ? normalizeStrategy(raw.strategy as AnyRec) : undefined,
    };
  },

  pauseStrategyEntries: async (strategyId: string, paused = true) => {
    const raw = await request<AnyRec>(
      `/strategies/${encodeURIComponent(strategyId)}/pause-entries`,
      {
        method: 'POST',
        body: JSON.stringify({ paused }),
      },
    );
    return {
      ok: Boolean(raw.ok ?? true),
      message: String(raw.message ?? ''),
      strategy: raw.strategy ? normalizeStrategy(raw.strategy as AnyRec) : undefined,
    };
  },

  marketExitStrategy: async (strategyId: string) => {
    const raw = await request<AnyRec>(
      `/strategies/${encodeURIComponent(strategyId)}/market-exit`,
      {
        method: 'POST',
        body: JSON.stringify({ reason: 'Operator market exit' }),
      },
    );
    return {
      ok: Boolean(raw.ok ?? true),
      message: String(raw.message ?? ''),
    };
  },

  updateStrategyParams: async (
    strategyId: string,
    params: Record<string, number | boolean | string>,
  ) => {
    const raw = await request<AnyRec>(`/strategies/${encodeURIComponent(strategyId)}/params`, {
      method: 'PUT',
      body: JSON.stringify({ params }),
    });
    return {
      ok: Boolean(raw.ok ?? true),
      message: String(raw.message ?? ''),
      strategy: raw.strategy ? normalizeStrategy(raw.strategy as AnyRec) : undefined,
    };
  },

  // One-Click Automated Backtest (auto_sync=true eliminates manual ETL step)
  runBacktest: async (payload: BacktestRequest): Promise<BacktestRunResult> => {
    const body: Record<string, unknown> = {
      strategy_id: payload.strategy_id,
      symbol: payload.symbol,
      interval: payload.interval,
      initial_capital_usdt: payload.initial_capital_usdt,
      maker_fee_bps: payload.maker_fee_bps,
      taker_fee_bps: payload.taker_fee_bps,
      slippage_bps: payload.slippage_bps,
      leverage: payload.leverage,
      params: payload.params,
      run_stress_test: payload.run_stress_test,
      use_demo_if_missing: true,
      auto_sync: payload.auto_sync ?? true,
    };

    if (payload.lookback_days !== undefined) {
      body.lookback_days = payload.lookback_days;
      body.days = payload.lookback_days;
    }
    if (payload.start_date) {
      body.start_date = payload.start_date.includes('T')
        ? payload.start_date
        : `${payload.start_date}T00:00:00Z`;
    }
    if (payload.end_date) {
      body.end_date = payload.end_date.includes('T')
        ? payload.end_date
        : `${payload.end_date}T23:59:59Z`;
    }

    const raw = await request<AnyRec>('/backtest/run', {
      method: 'POST',
      body: JSON.stringify(body),
    });
    return normalizeBacktestRun(raw);
  },

  getBacktestRuns: async (): Promise<BacktestRunResult[]> => {
    const raw = await request<unknown>('/backtest/runs');
    return unwrapArray(raw, 'runs').map(normalizeBacktestRun);
  },

  getBacktestRun: async (runId: string): Promise<BacktestRunResult> => {
    const raw = await request<AnyRec>(`/backtest/runs/${encodeURIComponent(runId)}`);
    return normalizeBacktestRun(raw);
  },

  // Risk Guard
  getRiskConfig: async (): Promise<{ config: RiskConfig; utilization?: RiskUtilization }> => {
    const raw = await request<AnyRec>('/risk/config');
    return normalizeRiskConfigResponse(raw);
  },

  updateRiskConfig: async (
    config: RiskConfig,
  ): Promise<{ config: RiskConfig; utilization?: RiskUtilization }> => {
    const raw = await request<AnyRec>('/risk/config', {
      method: 'PUT',
      body: JSON.stringify(config),
    });
    return normalizeRiskConfigResponse(raw);
  },

  getRiskEvents: async (limit = 100): Promise<RiskEvent[]> => {
    const raw = await request<unknown>(`/risk/events?limit=${limit}`);
    return unwrapArray(raw, 'events').map(normalizeRiskEvent);
  },

  // Activity / Ledger
  getPositions: async (params?: { strategy_id?: string; symbol?: string }): Promise<PositionRow[]> => {
    const q = new URLSearchParams();
    if (params?.strategy_id) q.set('strategy_id', params.strategy_id);
    if (params?.symbol) q.set('symbol', params.symbol);
    const qs = q.toString();
    const raw = await request<unknown>(`/ledger/positions${qs ? `?${qs}` : ''}`);
    return unwrapArray(raw, 'items').map(normalizePosition);
  },

  getOrders: async (params?: { strategy_id?: string; status?: string }): Promise<OrderRow[]> => {
    const q = new URLSearchParams();
    if (params?.strategy_id) q.set('strategy_id', params.strategy_id);
    if (params?.status) q.set('status', params.status);
    const qs = q.toString();
    const raw = await request<unknown>(`/ledger/orders${qs ? `?${qs}` : ''}`);
    return unwrapArray(raw, 'items').map(normalizeOrder);
  },

  getFills: async (params?: { strategy_id?: string; symbol?: string }): Promise<FillRow[]> => {
    const q = new URLSearchParams();
    if (params?.strategy_id) q.set('strategy_id', params.strategy_id);
    if (params?.symbol) q.set('symbol', params.symbol);
    const qs = q.toString();
    const raw = await request<unknown>(`/ledger/fills${qs ? `?${qs}` : ''}`);
    return unwrapArray(raw, 'items').map(normalizeFill);
  },

  getFunding: async (params?: { strategy_id?: string }): Promise<FundingRow[]> => {
    const q = new URLSearchParams();
    if (params?.strategy_id) q.set('strategy_id', params.strategy_id);
    const qs = q.toString();
    const raw = await request<unknown>(`/ledger/funding${qs ? `?${qs}` : ''}`);
    return unwrapArray(raw, 'items').map(normalizeFunding);
  },

  // Settings: Exchange Credentials, Notifications & Logs
  getCredentials: async (): Promise<MaskedCredentials> => {
    const raw = await request<AnyRec>('/ops/credentials');
    return normalizeCredentials(raw);
  },

  updateCredentials: async (payload: {
    environment: TradingEnvironment;
    api_key?: string;
    api_secret?: string;
    proxy_url?: string;
    sbe_enabled?: boolean;
  }): Promise<MaskedCredentials> => {
    const raw = await request<AnyRec>('/ops/credentials', {
      method: 'PUT',
      body: JSON.stringify({
        environment: payload.environment,
        api_key: payload.api_key ?? null,
        api_secret: payload.api_secret ?? null,
        proxy_url: payload.proxy_url ?? '',
        sbe_enabled: payload.sbe_enabled ?? false,
      }),
    });
    return normalizeCredentials(raw);
  },

  testCredentials: async (payload?: {
    environment?: TradingEnvironment;
    api_key?: string;
    api_secret?: string;
    proxy_url?: string;
  }): Promise<ConnectionTestResult> => {
    const raw = await request<AnyRec>('/ops/credentials/test', {
      method: 'POST',
      body: JSON.stringify(payload ?? {}),
    });
    return normalizeConnectionTest(raw);
  },

  getAlerts: async (): Promise<AlertConfig> => {
    const raw = await request<AnyRec>('/ops/alerts');
    return normalizeAlerts(raw);
  },

  updateAlerts: async (
    payload: AlertConfig & { telegram_bot_token?: string; feishu_secret?: string },
  ): Promise<AlertConfig> => {
    const hasTelegram = Boolean(
      payload.telegram_chat_id.trim() ||
        payload.telegram_bot_token?.trim() ||
        payload.telegram_bot_token_masked,
    );
    const hasFeishu = Boolean(payload.feishu_webhook_url.trim());
    const hasWebhook = Boolean(payload.webhook_url.trim());
    const raw = await request<AnyRec>('/ops/alerts', {
      method: 'PUT',
      body: JSON.stringify({
        enabled: payload.enabled,
        cooldown_secs: payload.cooldown_secs,
        telegram_enabled: payload.enabled && (payload.telegram_enabled || hasTelegram),
        telegram_bot_token: payload.telegram_bot_token ?? null,
        telegram_chat_id: payload.telegram_chat_id,
        feishu_enabled: payload.enabled && (payload.feishu_enabled || hasFeishu),
        feishu_webhook_url: payload.feishu_webhook_url,
        feishu_secret: payload.feishu_secret ?? null,
        webhook_enabled: payload.enabled && (payload.webhook_enabled || hasWebhook),
        webhook_url: payload.webhook_url,
      }),
    });
    return normalizeAlerts(raw);
  },

  testAlerts: () =>
    request<{ ok: boolean; results?: Record<string, unknown>; message?: string }>(
      '/ops/alerts/test',
      {
        method: 'POST',
        body: JSON.stringify({ message: 'Helix notification test' }),
      },
    ),

  getLogs: async (params?: { level?: string; limit?: number }): Promise<LogEntry[]> => {
    const q = new URLSearchParams();
    if (params?.level && params.level !== 'ALL') q.set('level', params.level);
    if (params?.limit) q.set('limit', String(params.limit));
    const qs = q.toString();
    const raw = await request<unknown>(`/ops/logs${qs ? `?${qs}` : ''}`);
    return unwrapArray(raw, 'logs').map((l, idx) => normalizeLogEntry(l, idx));
  },
};
