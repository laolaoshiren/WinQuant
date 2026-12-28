import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Clock, RefreshCw } from 'lucide-react';
import { MarketKlineChart } from '@/components/charts/MarketKlineChart';
import { CoinIcon, formatPairLabel } from '@/components/icons/BrandIcons';
import { PnlValue } from '@/components/ui/PnlValue';
import { useI18n } from '@/i18n';
import { studioApi } from '@/lib/api';
import { buildPreviewKlines, buildPreviewSnapshot } from '@/lib/fallbackData';
import { formatBps, formatPct, formatPrice, formatQty } from '@/lib/format';
import { formatCountdownMs } from '@/lib/time';
import { useStudioStore } from '@/store/useStudioStore';
import type {
  KlineInterval,
  MarketKlinesResponse,
  MarketSnapshot,
  ProductType,
} from '@/types/api';

const SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT'] as const;
const INTERVALS: KlineInterval[] = ['1m', '5m', '15m', '1h', '4h', '1d'];

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === 'AbortError';
}

export function MarketsPage() {
  const selectedChartSymbol = useStudioStore((s) => s.selectedChartSymbol);
  const setSelectedChartSymbol = useStudioStore((s) => s.setSelectedChartSymbol);
  const highlightedTradeTime = useStudioStore((s) => s.highlightedTradeTime);
  const clearHighlightedTradeTime = useStudioStore((s) => s.clearHighlightedTradeTime);
  const { t } = useI18n();

  const [product, setProduct] = useState<ProductType>('USD_M');
  const [interval, setIntervalVal] = useState<KlineInterval>('15m');
  const [showEma, setShowEma] = useState(true);
  const [showAtrStop, setShowAtrStop] = useState(false);
  const [loading, setLoading] = useState(true);
  const [offlineFallback, setOfflineFallback] = useState(false);

  // Start null so we NEVER flash fake preview prices over real Binance market quotes
  const [klineData, setKlineData] = useState<MarketKlinesResponse | null>(null);
  const [snapshot, setSnapshot] = useState<MarketSnapshot | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());

  // Monotonic request ID & AbortController guarantee stale responses never overwrite newer selections
  const requestIdRef = useRef(0);
  const activeAbortRef = useRef<AbortController | null>(null);

  const fetchMarketData = useCallback(
    async (sym: string, prod: ProductType, iv: KlineInterval) => {
      activeAbortRef.current?.abort();
      const controller = new AbortController();
      activeAbortRef.current = controller;
      const reqId = ++requestIdRef.current;

      setLoading(true);
      try {
        const [klines, snap] = await Promise.all([
          studioApi.getMarketKlines(
            { symbol: sym, product: prod, interval: iv, limit: 280 },
            controller.signal,
          ),
          studioApi.getMarketSnapshot(sym, controller.signal),
        ]);
        if (controller.signal.aborted || reqId !== requestIdRef.current) return;
        setKlineData(klines);
        setSnapshot(snap);
        setOfflineFallback(false);
      } catch (err) {
        if (isAbortError(err) || controller.signal.aborted || reqId !== requestIdRef.current) {
          return;
        }
        setKlineData(buildPreviewKlines(sym, prod, iv));
        setSnapshot(buildPreviewSnapshot(sym));
        setOfflineFallback(true);
      } finally {
        if (reqId === requestIdRef.current) {
          setLoading(false);
        }
      }
    },
    [],
  );

  // Fetch on symbol / product / interval change; never starts engine or triggers backtests
  useEffect(() => {
    void fetchMarketData(selectedChartSymbol, product, interval);
    return () => {
      activeAbortRef.current?.abort();
    };
  }, [selectedChartSymbol, product, interval, fetchMarketData]);

  // 1s funding countdown + 4s background snapshot poll paused whenever tab is hidden
  useEffect(() => {
    const pollAbortRef = { current: null as AbortController | null };
    const currentSym = selectedChartSymbol;

    const tickTimer = window.setInterval(() => {
      if (!document.hidden) {
        setNowMs(Date.now());
      }
    }, 1000);

    const pollSnapshot = () => {
      if (document.hidden) return;
      pollAbortRef.current?.abort();
      const ctrl = new AbortController();
      pollAbortRef.current = ctrl;
      const expectedReqId = requestIdRef.current;

      studioApi
        .getMarketSnapshot(currentSym, ctrl.signal)
        .then((snap) => {
          if (!ctrl.signal.aborted && expectedReqId === requestIdRef.current) {
            setSnapshot(snap);
            setOfflineFallback(false);
          }
        })
        .catch(() => {
          // keep current snapshot quietly
        });
    };

    const snapTimer = window.setInterval(pollSnapshot, 4000);
    const onVisibilityChange = () => {
      if (!document.hidden) {
        setNowMs(Date.now());
        pollSnapshot();
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);

    return () => {
      window.clearInterval(tickTimer);
      window.clearInterval(snapTimer);
      document.removeEventListener('visibilitychange', onVisibilityChange);
      pollAbortRef.current?.abort();
    };
  }, [selectedChartSymbol]);

  const handleSelectSymbol = (sym: string) => {
    clearHighlightedTradeTime();
    setSelectedChartSymbol(sym);
  };

  const handleSelectProduct = (prod: ProductType) => {
    clearHighlightedTradeTime();
    setProduct(prod);
  };

  const handleSelectInterval = (iv: KlineInterval) => {
    clearHighlightedTradeTime();
    setIntervalVal(iv);
  };

  const topAsks = useMemo(() => (snapshot?.asks ?? []).slice(0, 8), [snapshot]);
  const topBids = useMemo(() => (snapshot?.bids ?? []).slice(0, 8), [snapshot]);

  const maxDepthQty = useMemo(() => {
    const all = [...topBids, ...topAsks];
    return Math.max(0.0001, ...all.map((l) => l.qty));
  }, [topBids, topAsks]);

  const lastBar = klineData?.bars[klineData.bars.length - 1];
  const prevBar = klineData?.bars[klineData.bars.length - 2];
  const barChangePct =
    lastBar && prevBar && prevBar.close > 0
      ? ((lastBar.close - prevBar.close) / prevBar.close) * 100
      : 0;

  const displayPrice =
    snapshot != null
      ? product === 'SPOT'
        ? snapshot.spot_last
        : snapshot.perp_last
      : (lastBar?.close ?? null);

  const spreadBps =
    snapshot && snapshot.perp_bid > 0
      ? ((snapshot.perp_ask - snapshot.perp_bid) / snapshot.perp_bid) * 10000
      : 0;

  const basisGaugePct = snapshot
    ? Math.max(0, Math.min(100, ((snapshot.basis_bps + 20) / 50) * 100))
    : 50;

  return (
    <div className="space-y-4">
      {/* Floating Liquid Glass Market Toolbar */}
      <div className="card !rounded-2xl overflow-hidden">
        <div className="px-4 py-2.5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-3">
            {/* Apple Pro Segmented Coin Picker */}
            <div className="segmented-track">
              {SYMBOLS.map((sym) => {
                const active = selectedChartSymbol === sym;
                return (
                  <button
                    key={sym}
                    type="button"
                    onClick={() => handleSelectSymbol(sym)}
                    className={`segmented-item inline-flex items-center gap-1.5 px-3 py-1 text-xs cursor-pointer ${
                      active ? 'segmented-item-active' : ''
                    }`}
                    style={{
                      color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                    }}
                  >
                    <CoinIcon symbol={sym} size={16} />
                    <span className="font-mono-num font-semibold">{formatPairLabel(sym)}</span>
                  </button>
                );
              })}
            </div>

            <div className="h-4 w-px hidden sm:block" style={{ backgroundColor: 'var(--border-subtle)' }} />

            {/* Apple Segmented Product Control */}
            <div className="segmented-track">
              {(
                [
                  { id: 'USD_M', label: t.markets.productPerp },
                  { id: 'SPOT', label: t.markets.productSpot },
                ] as const
              ).map((p) => {
                const active = product === p.id;
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => handleSelectProduct(p.id)}
                    className={`segmented-item px-3 py-1 text-xs cursor-pointer ${
                      active ? 'segmented-item-active' : ''
                    }`}
                    style={{
                      color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                    }}
                  >
                    {p.label}
                  </button>
                );
              })}
            </div>

            {/* Interval Pills */}
            <div className="inline-flex items-center gap-0.5">
              {INTERVALS.map((iv) => {
                const active = interval === iv;
                return (
                  <button
                    key={iv}
                    type="button"
                    onClick={() => handleSelectInterval(iv)}
                    className="px-2.5 py-1 rounded-full text-xs font-mono-num font-medium cursor-pointer transition-colors"
                    style={{
                      backgroundColor: active ? 'var(--bg-segment-active)' : 'transparent',
                      color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                    }}
                  >
                    {iv}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Overlay Pills & Refresh */}
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setShowEma((v) => !v)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium cursor-pointer transition-colors"
              style={{
                backgroundColor: showEma ? 'var(--bg-segment-active)' : 'var(--bg-subtle)',
                color: showEma ? 'var(--text-primary)' : 'var(--text-muted)',
                border: showEma ? '1px solid var(--border-default)' : '1px solid transparent',
              }}
            >
              <span
                className="w-1.5 h-1.5 rounded-full"
                style={{
                  backgroundColor: showEma ? 'var(--accent-primary)' : 'var(--text-muted)',
                  opacity: showEma ? 1 : 0.45,
                }}
              />
              <span>{t.markets.overlayEma}</span>
            </button>

            <button
              type="button"
              onClick={() => setShowAtrStop((v) => !v)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium cursor-pointer transition-colors"
              style={{
                backgroundColor: showAtrStop ? 'var(--bg-segment-active)' : 'var(--bg-subtle)',
                color: showAtrStop ? 'var(--text-primary)' : 'var(--text-muted)',
                border: showAtrStop ? '1px solid var(--border-default)' : '1px solid transparent',
              }}
            >
              <span
                className="w-1.5 h-1.5 rounded-full"
                style={{
                  backgroundColor: showAtrStop ? 'var(--sem-amber)' : 'var(--text-muted)',
                  opacity: showAtrStop ? 1 : 0.45,
                }}
              />
              <span>{t.markets.overlayAtr}</span>
            </button>

            <button
              type="button"
              onClick={() => void fetchMarketData(selectedChartSymbol, product, interval)}
              disabled={loading}
              aria-label={t.markets.refresh}
              className="w-8 h-8 rounded-full flex items-center justify-center cursor-pointer transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
              style={{ color: 'var(--text-secondary)' }}
            >
              <RefreshCw size={14} strokeWidth={1.8} className={loading ? 'animate-spin' : ''} />
            </button>
          </div>
        </div>

        {/* Clean subtle top loading bar (zero fake price flash) */}
        <div className="loading-bar-track">
          {loading && <div className="loading-bar-indicator" />}
        </div>
      </div>

      {offlineFallback && (
        <div
          className="px-4 py-2.5 rounded-xl text-xs"
          style={{
            backgroundColor: 'var(--bg-subtle)',
            color: 'var(--text-secondary)',
            border: '1px solid var(--border-subtle)',
          }}
        >
          {t.markets.offlineNotice}
        </div>
      )}

      {/* Flush 2-Column Pro Grid: 75% Execution Chart (9 cols) + 25% Order Book & Basis/Funding (3 cols) */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-stretch">
        {/* Left 75%: Execution Chart */}
        <section className="xl:col-span-9 card p-5 flex flex-col gap-4">
          <div className="flex flex-wrap items-center justify-between gap-3 min-h-[34px] shrink-0">
            <div className="flex flex-wrap items-center gap-3">
              <CoinIcon symbol={selectedChartSymbol} size={28} />
              <span className="font-mono-num text-[28px] sm:text-[30px] font-semibold tracking-[-0.03em] leading-none">
                {displayPrice !== null ? formatPrice(displayPrice) : '—'}
              </span>
              {klineData && <PnlValue value={barChangePct} kind="pct" badge />}
              {snapshot && (
                <div
                  className="flex items-center gap-2.5 text-xs font-mono-num"
                  style={{ color: 'var(--text-muted)' }}
                >
                  <span>
                    {t.markets.markPrice} {formatPrice(snapshot.mark_price)}
                  </span>
                  <span className="opacity-35">·</span>
                  <span>
                    {t.markets.indexPrice} {formatPrice(snapshot.index_price)}
                  </span>
                </div>
              )}
            </div>

            <div className="flex items-center gap-3 text-[11px]" style={{ color: 'var(--text-muted)' }}>
              {showEma && (
                <>
                  <span className="inline-flex items-center gap-1.5">
                    <span
                      className="w-2.5 h-0.5 rounded-full"
                      style={{ backgroundColor: 'var(--accent-primary)' }}
                    />
                    {t.markets.emaFast}
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span
                      className="w-2.5 h-0.5 rounded-full"
                      style={{ backgroundColor: 'var(--sem-amber)' }}
                    />
                    {t.markets.emaSlow}
                  </span>
                </>
              )}
              {showAtrStop && (
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-0.5 border-t border-dashed border-[#94A3B8]" />
                  {t.markets.atrStop}
                </span>
              )}
            </div>
          </div>

          <div className="flex-1 min-h-[540px] w-full flex flex-col">
            {klineData ? (
              <MarketKlineChart
                symbol={selectedChartSymbol}
                product={product}
                bars={klineData.bars}
                markers={klineData.markers}
                showEma={showEma}
                showAtrStop={showAtrStop}
                focusTime={highlightedTradeTime}
                height={540}
              />
            ) : (
              <div
                className="flex-1 min-h-[540px] w-full rounded-xl flex items-center justify-center text-xs"
                style={{
                  backgroundColor: 'var(--bg-subtle)',
                  color: 'var(--text-muted)',
                }}
              >
                {t.markets.loadingChart}
              </div>
            )}
          </div>
        </section>

        {/* Right 25%: 8-Level Order Book + Perpetual Basis & Funding (flush with left chart bottom) */}
        <div className="xl:col-span-3 flex flex-col gap-4">
          {/* Order Book */}
          <section className="card p-4 flex flex-col gap-2">
            <div className="h-5 flex items-center justify-between gap-2">
              <h2 className="text-xs font-semibold tracking-tight">{t.markets.orderBookTitle}</h2>
              {snapshot && (
                <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                  {t.markets.spread} {formatBps(spreadBps, false)}
                </span>
              )}
            </div>

            <div
              className="h-4 grid grid-cols-2 items-center text-[11px] px-1.5"
              style={{ color: 'var(--text-muted)' }}
            >
              <span>{t.markets.priceHeader}</span>
              <span className="text-right">{t.markets.qtyHeader}</span>
            </div>

            {/* Asks: flex-col-reverse anchors Best Ask (index 0) directly above Mid Price */}
            <div className="flex flex-col-reverse gap-[1px] min-h-[151px]">
              {topAsks.map((lvl, idx) => {
                const widthPct = Math.min(100, (lvl.qty / maxDepthQty) * 100);
                return (
                  <div
                    key={`ask-${idx}-${lvl.price}`}
                    className="relative grid grid-cols-2 items-center h-[18px] px-1.5 text-[11px] leading-[18px] font-mono-num rounded-[4px] overflow-hidden shrink-0"
                  >
                    <div
                      className="absolute inset-y-0 right-0 pointer-events-none"
                      style={{ width: `${widthPct}%`, backgroundColor: 'var(--pnl-down-bg)' }}
                    />
                    <span className="relative" style={{ color: 'var(--pnl-down)' }}>
                      {formatPrice(lvl.price)}
                    </span>
                    <span className="relative text-right">{formatQty(lvl.qty)}</span>
                  </div>
                );
              })}
            </div>

            {/* Mid Price Bar */}
            <div
              className="h-7 px-2.5 rounded-xl flex items-center justify-between font-mono-num text-xs font-semibold"
              style={{ backgroundColor: 'var(--bg-subtle)' }}
            >
              <span>{snapshot ? formatPrice(snapshot.perp_last) : '—'}</span>
              {snapshot && (
                <span className="text-[11px] font-normal" style={{ color: 'var(--text-muted)' }}>
                  {formatPrice(snapshot.mark_price)}
                </span>
              )}
            </div>

            {/* Bids */}
            <div className="flex flex-col gap-[1px] min-h-[151px]">
              {topBids.map((lvl, idx) => {
                const widthPct = Math.min(100, (lvl.qty / maxDepthQty) * 100);
                return (
                  <div
                    key={`bid-${idx}-${lvl.price}`}
                    className="relative grid grid-cols-2 items-center h-[18px] px-1.5 text-[11px] leading-[18px] font-mono-num rounded-[4px] overflow-hidden shrink-0"
                  >
                    <div
                      className="absolute inset-y-0 right-0 pointer-events-none"
                      style={{ width: `${widthPct}%`, backgroundColor: 'var(--pnl-up-bg)' }}
                    />
                    <span className="relative" style={{ color: 'var(--pnl-up)' }}>
                      {formatPrice(lvl.price)}
                    </span>
                    <span className="relative text-right">{formatQty(lvl.qty)}</span>
                  </div>
                );
              })}
            </div>
          </section>

          {/* Perpetual Spread / Basis & Annualized Funding */}
          <section className="card p-4 flex-1 flex flex-col justify-between gap-2.5">
            <h2 className="text-xs font-semibold tracking-tight">{t.markets.basisFundingTitle}</h2>

            <div className="grid grid-cols-2 gap-3 text-xs">
              <div>
                <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  {t.markets.spotPrice}
                </div>
                <div className="font-mono-num font-semibold mt-0.5">
                  {snapshot ? formatPrice(snapshot.spot_last) : '—'}
                </div>
              </div>
              <div>
                <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  {t.markets.perpPrice}
                </div>
                <div className="font-mono-num font-semibold mt-0.5">
                  {snapshot ? formatPrice(snapshot.perp_last) : '—'}
                </div>
              </div>
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between text-xs">
                <span style={{ color: 'var(--text-secondary)' }}>{t.markets.netBasis}</span>
                <PnlValue value={snapshot?.basis_bps} kind="bps" />
              </div>
              <div
                className="h-1.5 rounded-full overflow-hidden"
                style={{ backgroundColor: 'var(--bg-subtle)' }}
              >
                <div
                  className="h-full rounded-full transition-all duration-300"
                  style={{
                    width: `${basisGaugePct}%`,
                    backgroundColor:
                      (snapshot?.basis_bps ?? 0) >= 0 ? 'var(--pnl-up)' : 'var(--pnl-down)',
                  }}
                />
              </div>
              <div className="flex justify-between text-[10px]" style={{ color: 'var(--text-muted)' }}>
                <span>{t.markets.basisDiscount}</span>
                <span>{t.markets.basisPremium}</span>
              </div>
            </div>

            <div
              className="pt-2.5 border-t flex items-center justify-between gap-2"
              style={{ borderColor: 'var(--border-subtle)' }}
            >
              <div>
                <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  {t.markets.annualFunding}
                </div>
                <div className="text-sm font-semibold mt-0.5 flex items-baseline gap-1.5">
                  <PnlValue value={snapshot?.annual_funding_pct} kind="pct" />
                  <span className="text-[10px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                    APR
                  </span>
                </div>
                {snapshot && (
                  <div className="text-[10px] font-mono-num mt-0.5" style={{ color: 'var(--text-muted)' }}>
                    {t.markets.fundingPer8h} {formatPct(snapshot.funding_rate * 100, 4, true)}
                  </div>
                )}
              </div>

              <div className="text-right">
                <div
                  className="text-[11px] inline-flex items-center gap-1"
                  style={{ color: 'var(--text-muted)' }}
                >
                  <Clock size={11} strokeWidth={1.75} />
                  <span>{t.markets.nextSettlement}</span>
                </div>
                <div
                  className="font-mono-num text-sm font-semibold mt-0.5"
                  style={{ color: 'var(--text-primary)' }}
                >
                  {snapshot ? formatCountdownMs(snapshot.next_funding_time_ms, nowMs) : '--:--:--'}
                </div>
              </div>
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
