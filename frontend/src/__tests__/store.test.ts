import { beforeEach, describe, expect, it, vi } from 'vitest';
import { normalizeCredentials, normalizeWsFrame } from '@/lib/adapters';
import { studioApi } from '@/lib/api';
import { INITIAL_SYSTEM_STATUS, PREVIEW_STRATEGIES } from '@/lib/fallbackData';
import { useStudioStore } from '@/store/useStudioStore';

describe('useStudioStore, i18n persistence & backend API contracts', () => {
  beforeEach(() => {
    window.localStorage.clear();
    useStudioStore.setState({
      theme: 'dark',
      pnlMode: 'intl',
      locale: 'zh',
      telemetrySeq: 0,
      backendOnline: false,
      system: INITIAL_SYSTEM_STATUS,
      fills: [
        {
          fill_id: 'F-EXISTING',
          client_order_id: 'O-1',
          strategy_id: 'funding_basis_carry',
          instrument_id: 'BTCUSDT.BINANCE',
          side: 'BUY',
          price: 85000,
          qty: 0.1,
          quote_qty: 8500,
          commission_usdt: 1.7,
          liquidity: 'MAKER',
          realized_pnl_usdt: 0,
          ts_ns: '1776000900000000001',
          ts_iso: '2026-04-12T13:35:00.000000001Z',
        },
      ],
      funding: [
        {
          funding_id: 'FUND-EXISTING',
          strategy_id: 'funding_basis_carry',
          instrument_id: 'BTCUSDT-PERP.BINANCE',
          funding_rate: 0.0001,
          position_notional_usdt: 10000,
          payment_usdt: 1.0,
          ts_ns: '1776000900000000001',
          ts_iso: '2026-04-12T13:35:00.000000001Z',
        },
      ],
    });
  });

  it('toggles theme, PnL color mode, and locale and syncs documentElement & title', () => {
    const store = useStudioStore.getState();

    store.toggleTheme();
    expect(useStudioStore.getState().theme).toBe('light');
    expect(document.documentElement.dataset.theme).toBe('light');

    store.togglePnlMode();
    expect(useStudioStore.getState().pnlMode).toBe('cn');
    expect(document.documentElement.dataset.pnlMode).toBe('cn');

    store.toggleLocale();
    expect(useStudioStore.getState().locale).toBe('en');
    expect(document.documentElement.lang).toBe('en');
    expect(document.title).toBe('WinQuant');
    expect(window.localStorage.getItem('helix_locale')).toBe('en');

    store.toggleLocale();
    expect(useStudioStore.getState().locale).toBe('zh');
    expect(document.documentElement.lang).toBe('zh-CN');
    expect(document.title).toBe('稳赢量化');
  });

  it('merges incremental WS delta frames for fills, funding, and risk events without wiping prior rows', () => {
    const rawBackendFrame = {
      type: 'delta',
      seq: 42,
      ts_ns: 1776000999000000123,
      ts_iso: '2026-04-12T13:36:39.000000123Z',
      data: {
        system: {
          engine_state: 'RUNNING',
          binance_rtt_ms: 4.2,
          binance_spot_connected: true,
          binance_futures_connected: true,
        },
        fills: [
          {
            fill_id: 'F-NEW-1',
            client_order_id: 'O-2',
            strategy_id: 'funding_basis_carry',
            instrument_id: 'BTCUSDT-PERP.BINANCE',
            side: 'SELL',
            price: 85100,
            qty: 0.1,
            quote_qty: 8510,
            commission_usdt: 3.4,
            liquidity: 'TAKER',
            realized_pnl_usdt: 10,
            ts_ns: '1776000999000000123',
            ts_iso: '2026-04-12T13:36:39.000000123Z',
          },
        ],
        funding: [
          {
            funding_id: 'FUND-NEW-1',
            strategy_id: 'funding_basis_carry',
            instrument_id: 'BTCUSDT-PERP.BINANCE',
            funding_rate: 0.00015,
            position_notional_usdt: 10000,
            payment_usdt: 1.5,
            ts_ns: '1776000999000000123',
            ts_iso: '2026-04-12T13:36:39.000000123Z',
          },
        ],
        risk_events: [
          {
            event_id: 'RE-NEW-1',
            ts_ns: 1776000999000000123,
            ts_iso: '2026-04-12T13:36:39.000000123Z',
            rule: 'MAX_LEVERAGE',
            severity: 'WARN',
            action: 'PAUSE_ENTRIES',
            message: 'Effective leverage exceeded 3.0x',
          },
        ],
      },
    };

    const normalized = normalizeWsFrame(rawBackendFrame);
    useStudioStore.getState().applyTelemetryFrame(normalized);

    const next = useStudioStore.getState();
    expect(next.backendOnline).toBe(true);
    expect(next.telemetrySeq).toBe(42);
    expect(next.system.engine_state).toBe('RUNNING');
    expect(next.riskEvents[0].event_id).toBe('RE-NEW-1');
    expect(next.fills.map((f) => f.fill_id)).toEqual(['F-NEW-1', 'F-EXISTING']);
    expect(next.funding.map((f) => f.funding_id)).toEqual(['FUND-NEW-1', 'FUND-EXISTING']);
  });

  it('sends exact backend contract payloads for environment switch, one-click backtest, credentials, and alerts', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({}),
    });
    vi.stubGlobal('fetch', fetchMock);

    try {
      // 1. Safe environment switch endpoint (never calls /engine/start)
      await studioApi.setEnvironment('TESTNET');
      expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/system/environment');
      expect(JSON.parse(String(fetchMock.mock.calls[0][1].body))).toEqual({
        environment: 'TESTNET',
      });

      // 2. One-click backtest with lookback_days + auto_sync: true
      await studioApi.runBacktest({
        strategy_id: 'adaptive_regime_breakout',
        symbol: 'BTCUSDT',
        interval: '1h',
        lookback_days: 90,
        auto_sync: true,
        initial_capital_usdt: 10000,
        maker_fee_bps: 2,
        taker_fee_bps: 5,
        slippage_bps: 2,
        leverage: 3,
        run_stress_test: true,
        params: {},
      });
      const btBody = JSON.parse(String(fetchMock.mock.calls[1][1].body));
      expect(btBody).toMatchObject({
        strategy_id: 'adaptive_regime_breakout',
        symbol: 'BTCUSDT',
        interval: '1h',
        lookback_days: 90,
        auto_sync: true,
        run_stress_test: true,
      });

      // 3. Credentials contract
      await studioApi.updateCredentials({
        environment: 'TESTNET',
        sbe_enabled: false,
      });
      const credBody = JSON.parse(String(fetchMock.mock.calls[2][1].body));
      expect(credBody.sbe_enabled).toBe(false);
      expect(credBody.spot_sbe_enabled).toBeUndefined();

      const unconfiguredCreds = normalizeCredentials({
        configured: false,
        environment: 'SANDBOX',
        sbe_enabled: false,
        updated_at: null,
      });
      expect(unconfiguredCreds.updated_at).toBeNull();

      // 4. Alerts contract
      await studioApi.updateAlerts({
        enabled: true,
        cooldown_secs: 60,
        telegram_enabled: false,
        telegram_chat_id: '12345',
        feishu_enabled: false,
        feishu_webhook_url: 'https://open.feishu.cn/hook/abc',
        webhook_enabled: false,
        webhook_url: '',
      });
      const alertBody = JSON.parse(String(fetchMock.mock.calls[3][1].body));
      expect(alertBody.telegram_enabled).toBe(true);
      expect(alertBody.feishu_enabled).toBe(true);
      expect(alertBody.webhook_enabled).toBe(false);
    } finally {
      vi.unstubAllGlobals();
    }

    // Verify PREVIEW_STRATEGIES contain no unknown backend keys
    for (const s of PREVIEW_STRATEGIES) {
      expect('symbol' in s.params).toBe(false);
      expect('use_post_only' in s.params).toBe(false);
    }
  });
});
