import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '@/App';
import { MarketsPage } from '@/pages/MarketsPage';
import { INITIAL_RISK_CONFIG, INITIAL_SYSTEM_STATUS, PREVIEW_CREDENTIALS, PREVIEW_DASHBOARD_SUMMARY } from '@/lib/fallbackData';
import { useStudioStore } from '@/store/useStudioStore';

vi.mock('@/components/charts/MarketKlineChart', () => ({
  MarketKlineChart: ({ symbol, product, bars }: { symbol: string; product: string; bars: { close: number }[] }) => (
    <div data-testid="kline-chart-stub">
      {symbol}:{product}:{bars[bars.length - 1]?.close ?? 'none'}
    </div>
  ),
}));

vi.mock('@/components/charts/EquityDrawdownChart', () => ({
  EquityDrawdownChart: () => <div data-testid="equity-chart-stub" />,
}));

function makeKlinesResponse(symbol: string, closePrice: number, product = 'USD_M', interval = '15m') {
  return {
    symbol,
    product,
    interval,
    source: 'binance_live',
    bars: [
      {
        time: 1770000000,
        open: closePrice - 10,
        high: closePrice + 5,
        low: closePrice - 15,
        close: closePrice - 2,
        volume: 100,
      },
      {
        time: 1770000900,
        open: closePrice - 2,
        high: closePrice + 10,
        low: closePrice - 5,
        close: closePrice,
        volume: 120,
      },
    ],
    markers: [],
  };
}

function makeSnapshotResponse(symbol: string, price: number) {
  return {
    symbol,
    source: 'binance_live',
    spot_bid: price - 1,
    spot_ask: price - 0.5,
    spot_last: price - 0.75,
    perp_bid: price,
    perp_ask: price + 0.5,
    perp_last: price,
    mark_price: price + 0.1,
    index_price: price - 0.6,
    basis_bps: 5.2,
    funding_rate: 0.0001,
    annual_funding_pct: 10.95,
    next_funding_time_ms: Date.now() + 3600_000,
    bids: [{ price: price - 1, qty: 1.5 }],
    asks: [{ price: price + 1, qty: 1.2 }],
    ts_iso: new Date().toISOString(),
  };
}

describe('Bug #7 regression guards: MarketsPage abort/race safety & non-auto-start env switch', () => {
  beforeEach(() => {
    window.localStorage.clear();
    useStudioStore.setState({
      locale: 'zh',
      activeRoute: 'markets',
      selectedChartSymbol: 'BTCUSDT',
      highlightedTradeTime: 1770000000,
      system: { ...INITIAL_SYSTEM_STATUS, environment: 'SANDBOX', engine_state: 'STOPPED' },
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('aborts stale requests, prevents out-of-order overwrites, clears focus time, and never flashes fake preview prices or starts engine', async () => {
    const user = userEvent.setup();
    const calledUrls: string[] = [];

    let resolveSlowBtcKlines!: (value: Response) => void;
    let resolveSlowBtcSnap!: (value: Response) => void;

    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calledUrls.push(url);

      if (url.includes('symbol=BTCUSDT') && url.includes('/market/klines')) {
        return new Promise<Response>((resolve, reject) => {
          resolveSlowBtcKlines = resolve;
          init?.signal?.addEventListener('abort', () => {
            reject(new DOMException('Aborted', 'AbortError'));
          });
        });
      }
      if (url.includes('symbol=BTCUSDT') && url.includes('/market/snapshot')) {
        return new Promise<Response>((resolve, reject) => {
          resolveSlowBtcSnap = resolve;
          init?.signal?.addEventListener('abort', () => {
            reject(new DOMException('Aborted', 'AbortError'));
          });
        });
      }
      if (url.includes('symbol=ETHUSDT') && url.includes('/market/klines')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => makeKlinesResponse('ETHUSDT', 3512.45),
        } as Response);
      }
      if (url.includes('symbol=ETHUSDT') && url.includes('/market/snapshot')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => makeSnapshotResponse('ETHUSDT', 3512.45),
        } as Response);
      }

      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({}),
      } as Response);
    });

    vi.stubGlobal('fetch', fetchMock);

    render(<MarketsPage />);

    // Before BTC resolves, NO fake preview price like $94,250 or $85,420.50 is flashed
    expect(screen.queryByText('94,250.00')).toBeNull();
    expect(screen.queryByText('85,420.50')).toBeNull();
    expect(screen.getByText('正在加载行情数据...')).toBeInTheDocument();

    // Rapidly switch to ETH/USDT before slow BTC response settles
    await user.click(screen.getByRole('button', { name: /ETH\/USDT/ }));

    // Highlighted trade time cleared on manual switch
    expect(useStudioStore.getState().highlightedTradeTime).toBeNull();

    // ETH live data renders cleanly
    await waitFor(() => {
      expect(screen.getByTestId('kline-chart-stub')).toHaveTextContent('ETHUSDT:USD_M:3512.45');
    });

    // Even if the slow BTC promises somehow resolved late, ETH must NOT be overwritten
    resolveSlowBtcKlines({
      ok: true,
      status: 200,
      json: async () => makeKlinesResponse('BTCUSDT', 99999),
    } as Response);
    resolveSlowBtcSnap({
      ok: true,
      status: 200,
      json: async () => makeSnapshotResponse('BTCUSDT', 99999),
    } as Response);

    await waitFor(() => {
      expect(screen.getByTestId('kline-chart-stub')).toHaveTextContent('ETHUSDT:USD_M:3512.45');
    });

    // Switching symbol/product/interval NEVER triggers engine start or backtests
    expect(calledUrls.some((u) => u.includes('/system/engine/start'))).toBe(false);
    expect(calledUrls.some((u) => u.includes('/backtest/run'))).toBe(false);
  });

  it('switching environment in TopBar calls POST /api/v1/system/environment without auto-starting engine', async () => {
    const user = userEvent.setup();
    const called: { url: string; method: string; body?: string }[] = [];

    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      called.push({
        url,
        method: init?.method ?? 'GET',
        body: init?.body ? String(init.body) : undefined,
      });

      if (url.endsWith('/system/environment')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            ...INITIAL_SYSTEM_STATUS,
            environment: 'TESTNET',
            engine_state: 'STOPPED',
          }),
        } as Response);
      }

      if (url.endsWith('/system/status')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => INITIAL_SYSTEM_STATUS,
        } as Response);
      }

      if (url.endsWith('/dashboard/summary')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => PREVIEW_DASHBOARD_SUMMARY,
        } as Response);
      }

      if (url.endsWith('/ops/credentials')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => PREVIEW_CREDENTIALS,
        } as Response);
      }

      if (url.endsWith('/risk/config')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({ config: INITIAL_RISK_CONFIG }),
        } as Response);
      }

      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => [],
      } as Response);
    });

    vi.stubGlobal('fetch', fetchMock);
    vi.stubGlobal(
      'WebSocket',
      class MockWebSocket {
        close() {}
      },
    );

    useStudioStore.setState({ activeRoute: 'overview' });
    render(<App />);

    await user.click(screen.getByRole('button', { name: '测试网' }));

    await waitFor(() => {
      expect(called.some((c) => c.url === '/api/v1/system/environment' && c.method === 'POST')).toBe(
        true,
      );
    });

    expect(called.some((c) => c.url.includes('/system/engine/start'))).toBe(false);
    expect(useStudioStore.getState().system.environment).toBe('TESTNET');
    expect(useStudioStore.getState().system.engine_state).toBe('STOPPED');
  });
});
