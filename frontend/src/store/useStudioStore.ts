import { create } from 'zustand';
import { studioApi } from '@/lib/api';
import {
  INITIAL_RISK_CONFIG,
  INITIAL_RISK_UTILIZATION,
  INITIAL_SYSTEM_STATUS,
  PREVIEW_CREDENTIALS,
  PREVIEW_DASHBOARD_SUMMARY,
  PREVIEW_FILLS,
  PREVIEW_FUNDING,
  PREVIEW_LOGS,
  PREVIEW_ORDERS,
  PREVIEW_POSITIONS,
  PREVIEW_RISK_EVENTS,
  PREVIEW_STRATEGIES,
} from '@/lib/fallbackData';
import type { WsConnectionState } from '@/lib/ws';
import type {
  DashboardSummary,
  FillRow,
  FundingRow,
  Locale,
  LogEntry,
  MaskedCredentials,
  OrderRow,
  PnlColorMode,
  PositionRow,
  RiskConfig,
  RiskEvent,
  RiskUtilization,
  RouteId,
  SettingsTab,
  StrategyInfo,
  SystemStatus,
  TelemetryFrame,
  ThemeMode,
} from '@/types/api';

function readStoredTheme(): ThemeMode {
  if (typeof window === 'undefined') return 'dark';
  const stored = window.localStorage.getItem('helix_theme') ?? window.localStorage.getItem('nt_studio_theme');
  if (stored === 'light' || stored === 'dark') return stored;
  return 'dark';
}

function readStoredPnlMode(): PnlColorMode {
  if (typeof window === 'undefined') return 'intl';
  const stored =
    window.localStorage.getItem('helix_pnl_mode') ?? window.localStorage.getItem('nt_studio_pnl_mode');
  if (stored === 'intl' || stored === 'cn') return stored;
  return 'intl';
}

function readStoredLocale(): Locale {
  if (typeof window === 'undefined') return 'zh';
  const stored = window.localStorage.getItem('helix_locale');
  if (stored === 'zh' || stored === 'en') return stored;
  return 'zh';
}

function readQuickstartDismissed(): boolean {
  if (typeof window === 'undefined') return false;
  return window.localStorage.getItem('helix_quickstart_dismissed') === '1';
}

export function applyDomPreferences(
  theme: ThemeMode,
  pnlMode: PnlColorMode,
  locale: Locale = 'zh',
): void {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.theme = theme;
  document.documentElement.dataset.pnlMode = pnlMode;
  document.documentElement.lang = locale === 'zh' ? 'zh-CN' : 'en';
  document.title = locale === 'zh' ? '稳赢量化' : 'WinQuant';
}

export interface StudioState {
  theme: ThemeMode;
  pnlMode: PnlColorMode;
  locale: Locale;
  activeRoute: RouteId;
  settingsTab: SettingsTab;
  quickstartDismissed: boolean;
  wsState: WsConnectionState;
  backendOnline: boolean;
  lastHeartbeatIso: string | null;
  telemetrySeq: number;
  selectedChartSymbol: string;
  highlightedTradeTime: number | null;
  toast: { id: number; tone: 'info' | 'success' | 'warn' | 'error'; message: string } | null;

  system: SystemStatus;
  summary: DashboardSummary;
  strategies: StrategyInfo[];
  credentials: MaskedCredentials;
  riskConfig: RiskConfig;
  riskUtilization: RiskUtilization;
  riskEvents: RiskEvent[];
  positions: PositionRow[];
  orders: OrderRow[];
  fills: FillRow[];
  funding: FundingRow[];
  logs: LogEntry[];

  setTheme: (theme: ThemeMode) => void;
  toggleTheme: () => void;
  setPnlMode: (mode: PnlColorMode) => void;
  togglePnlMode: () => void;
  setLocale: (locale: Locale) => void;
  toggleLocale: () => void;
  setActiveRoute: (route: RouteId) => void;
  navigateToSettings: (tab: SettingsTab) => void;
  setSettingsTab: (tab: SettingsTab) => void;
  dismissQuickstart: () => void;
  setWsState: (wsState: WsConnectionState) => void;
  setSelectedChartSymbol: (symbol: string) => void;
  clearHighlightedTradeTime: () => void;
  focusTradeOnChart: (symbol: string, tradeTime: number) => void;
  pushToast: (tone: 'info' | 'success' | 'warn' | 'error', message: string) => void;
  clearToast: () => void;

  applyTelemetryFrame: (frame: TelemetryFrame) => void;
  bootstrapFromApi: () => Promise<void>;
  refreshStrategies: () => Promise<void>;
  refreshRisk: () => Promise<void>;
  refreshLedger: () => Promise<void>;
  refreshCredentials: () => Promise<void>;
}

export const useStudioStore = create<StudioState>((set, get) => ({
  theme: readStoredTheme(),
  pnlMode: readStoredPnlMode(),
  locale: readStoredLocale(),
  activeRoute: 'overview',
  settingsTab: 'exchange',
  quickstartDismissed: readQuickstartDismissed(),
  wsState: 'disconnected',
  backendOnline: false,
  lastHeartbeatIso: null,
  telemetrySeq: 0,
  selectedChartSymbol: 'BTCUSDT',
  highlightedTradeTime: null,
  toast: null,

  system: INITIAL_SYSTEM_STATUS,
  summary: PREVIEW_DASHBOARD_SUMMARY,
  strategies: PREVIEW_STRATEGIES,
  credentials: PREVIEW_CREDENTIALS,
  riskConfig: INITIAL_RISK_CONFIG,
  riskUtilization: INITIAL_RISK_UTILIZATION,
  riskEvents: PREVIEW_RISK_EVENTS,
  positions: PREVIEW_POSITIONS,
  orders: PREVIEW_ORDERS,
  fills: PREVIEW_FILLS,
  funding: PREVIEW_FUNDING,
  logs: PREVIEW_LOGS,

  setTheme: (theme) => {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem('helix_theme', theme);
    }
    applyDomPreferences(theme, get().pnlMode, get().locale);
    set({ theme });
  },

  toggleTheme: () => {
    const next: ThemeMode = get().theme === 'dark' ? 'light' : 'dark';
    get().setTheme(next);
  },

  setPnlMode: (pnlMode) => {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem('helix_pnl_mode', pnlMode);
    }
    applyDomPreferences(get().theme, pnlMode, get().locale);
    set({ pnlMode });
  },

  togglePnlMode: () => {
    const next: PnlColorMode = get().pnlMode === 'intl' ? 'cn' : 'intl';
    get().setPnlMode(next);
  },

  setLocale: (locale) => {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem('helix_locale', locale);
    }
    applyDomPreferences(get().theme, get().pnlMode, locale);
    set({ locale });
  },

  toggleLocale: () => {
    const next: Locale = get().locale === 'zh' ? 'en' : 'zh';
    get().setLocale(next);
  },

  setActiveRoute: (activeRoute) => set({ activeRoute }),

  navigateToSettings: (tab) => set({ activeRoute: 'settings', settingsTab: tab }),

  setSettingsTab: (settingsTab) => set({ settingsTab }),

  dismissQuickstart: () => {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem('helix_quickstart_dismissed', '1');
    }
    set({ quickstartDismissed: true });
  },

  setWsState: (wsState) =>
    set((s) => ({
      wsState,
      backendOnline: wsState === 'connected' ? true : s.backendOnline,
    })),

  setSelectedChartSymbol: (selectedChartSymbol) =>
    set({ selectedChartSymbol, highlightedTradeTime: null }),

  clearHighlightedTradeTime: () => set({ highlightedTradeTime: null }),

  focusTradeOnChart: (symbol, tradeTime) =>
    set({
      selectedChartSymbol: symbol,
      highlightedTradeTime: tradeTime,
      activeRoute: 'markets',
    }),

  pushToast: (tone, message) => {
    const id = Date.now();
    set({ toast: { id, tone, message } });
    setTimeout(() => {
      if (get().toast?.id === id) {
        set({ toast: null });
      }
    }, 4200);
  },

  clearToast: () => set({ toast: null }),

  applyTelemetryFrame: (frame) => {
    set((state) => {
      const next: Partial<StudioState> = {
        backendOnline: true,
        lastHeartbeatIso: frame.ts_iso,
        telemetrySeq: Math.max(state.telemetrySeq, frame.seq ?? state.telemetrySeq),
      };
      const p = frame.payload;
      if (!p) return next;

      if (p.system) {
        next.system = { ...state.system, ...p.system };
      }
      if (p.summary) {
        next.summary = {
          ...state.summary,
          ...p.summary,
          equity_curve: p.summary.equity_curve ?? state.summary.equity_curve,
        };
      }
      if (p.strategies) {
        next.strategies = p.strategies;
      }
      if (p.positions) {
        next.positions = p.positions;
      }
      if (p.orders) {
        next.orders = p.orders;
      }
      if (p.fills) {
        if (frame.type === 'snapshot') {
          next.fills = p.fills.slice(0, 2000);
        } else if (p.fills.length > 0) {
          const seen = new Set(state.fills.map((f) => f.fill_id));
          next.fills = [
            ...p.fills.filter((f) => !seen.has(f.fill_id)),
            ...state.fills,
          ].slice(0, 2000);
        }
      }
      if (p.funding) {
        if (frame.type === 'snapshot') {
          next.funding = p.funding.slice(0, 2000);
        } else if (p.funding.length > 0) {
          const seen = new Set(state.funding.map((f) => f.funding_id));
          next.funding = [
            ...p.funding.filter((f) => !seen.has(f.funding_id)),
            ...state.funding,
          ].slice(0, 2000);
        }
      }
      if (p.risk_events && p.risk_events.length > 0) {
        if (frame.type === 'snapshot') {
          next.riskEvents = p.risk_events.slice(0, 200);
        } else {
          const seen = new Set(state.riskEvents.map((e) => e.event_id));
          next.riskEvents = [
            ...p.risk_events.filter((e) => !seen.has(e.event_id)),
            ...state.riskEvents,
          ].slice(0, 200);
        }
      }
      if (p.logs && p.logs.length > 0) {
        if (frame.type === 'snapshot') {
          next.logs = p.logs.slice(0, 400);
        } else {
          const seen = new Set(state.logs.map((l) => l.log_id));
          next.logs = [
            ...p.logs.filter((l) => !seen.has(l.log_id)),
            ...state.logs,
          ].slice(0, 400);
        }
      }
      return next;
    });
  },

  bootstrapFromApi: async () => {
    try {
      const [
        sysRes,
        sumRes,
        stratRes,
        credRes,
        riskRes,
        riskEvRes,
        posRes,
        ordRes,
        fillRes,
        fundRes,
      ] = await Promise.allSettled([
        studioApi.getSystemStatus(),
        studioApi.getDashboardSummary(),
        studioApi.getStrategies(),
        studioApi.getCredentials(),
        studioApi.getRiskConfig(),
        studioApi.getRiskEvents(100),
        studioApi.getPositions(),
        studioApi.getOrders(),
        studioApi.getFills(),
        studioApi.getFunding(),
      ]);

      const anySucceeded = [sysRes, sumRes, stratRes].some((r) => r.status === 'fulfilled');

      set((state) => {
        const next: Partial<StudioState> = { backendOnline: anySucceeded };
        if (sysRes.status === 'fulfilled' && sysRes.value && !Array.isArray(sysRes.value)) {
          next.system = { ...state.system, ...sysRes.value };
        }
        if (sumRes.status === 'fulfilled' && sumRes.value && !Array.isArray(sumRes.value)) {
          next.summary = {
            ...state.summary,
            ...sumRes.value,
            equity_curve: Array.isArray(sumRes.value.equity_curve)
              ? sumRes.value.equity_curve
              : state.summary.equity_curve,
          };
        }
        if (stratRes.status === 'fulfilled' && stratRes.value.length > 0) {
          next.strategies = stratRes.value;
        }
        if (credRes.status === 'fulfilled') next.credentials = credRes.value;
        if (riskRes.status === 'fulfilled') {
          next.riskConfig = riskRes.value.config;
          if (riskRes.value.utilization) {
            next.riskUtilization = riskRes.value.utilization;
          }
        }
        if (riskEvRes.status === 'fulfilled') next.riskEvents = riskEvRes.value;
        if (posRes.status === 'fulfilled') next.positions = posRes.value;
        if (ordRes.status === 'fulfilled') next.orders = ordRes.value;
        if (fillRes.status === 'fulfilled') next.fills = fillRes.value;
        if (fundRes.status === 'fulfilled') next.funding = fundRes.value;

        if (sumRes.status === 'fulfilled' && !next.riskUtilization) {
          const totalNotional = (next.positions ?? state.positions).reduce(
            (acc, p) => acc + Math.abs(p.notional_usdt),
            0,
          );
          const eq = Math.max(1, sumRes.value.total_equity_usdt);
          next.riskUtilization = {
            current_drawdown_pct: sumRes.value.current_drawdown_pct,
            daily_loss_usdt: Math.max(0, -sumRes.value.daily_pnl_usdt),
            daily_loss_pct: Math.max(0, -sumRes.value.daily_pnl_pct),
            total_notional_usdt: totalNotional,
            effective_leverage: Number((totalNotional / eq).toFixed(2)),
            margin_ratio_pct: sumRes.value.margin_ratio_pct,
            max_quote_age_secs: 0,
            queue_warnings: (next.system ?? state.system).queue_warnings,
          };
        }
        return next;
      });
    } catch {
      set({ backendOnline: false });
    }
  },

  refreshStrategies: async () => {
    try {
      const strategies = await studioApi.getStrategies();
      set({ strategies, backendOnline: true });
    } catch {
      // keep existing
    }
  },

  refreshRisk: async () => {
    try {
      const [cfgRes, evRes] = await Promise.all([
        studioApi.getRiskConfig(),
        studioApi.getRiskEvents(100),
      ]);
      set((s) => ({
        backendOnline: true,
        riskConfig: cfgRes.config,
        riskUtilization: cfgRes.utilization ?? s.riskUtilization,
        riskEvents: evRes,
      }));
    } catch {
      // keep existing
    }
  },

  refreshLedger: async () => {
    try {
      const [positions, orders, fills, funding] = await Promise.all([
        studioApi.getPositions(),
        studioApi.getOrders(),
        studioApi.getFills(),
        studioApi.getFunding(),
      ]);
      set({ positions, orders, fills, funding, backendOnline: true });
    } catch {
      // keep existing
    }
  },

  refreshCredentials: async () => {
    try {
      const credentials = await studioApi.getCredentials();
      set({ credentials, backendOnline: true });
    } catch {
      // keep existing
    }
  },
}));
