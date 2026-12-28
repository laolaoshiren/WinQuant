import { useEffect, useMemo, useState } from 'react';
import {
  ArrowRight,
  ChevronRight,
  OctagonAlert,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react';
import { EquityDrawdownChart } from '@/components/charts/EquityDrawdownChart';
import { BinanceIcon, CoinIcon, formatPairLabel } from '@/components/icons/BrandIcons';
import { EmptyState } from '@/components/ui/EmptyState';
import { PnlValue } from '@/components/ui/PnlValue';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { ToggleSwitch } from '@/components/ui/ToggleSwitch';
import { getStrategyDisplay, useI18n } from '@/i18n';
import { studioApi } from '@/lib/api';
import { buildPreviewSnapshot } from '@/lib/fallbackData';
import { formatBps, formatPct, formatPrice, formatQty, formatUsdt } from '@/lib/format';
import { formatNsTimestamp } from '@/lib/time';
import { useStudioStore } from '@/store/useStudioStore';
import type { MarketSnapshot, StrategyInfo, TradingEnvironment } from '@/types/api';

type EquityRange = '7D' | '30D' | 'ALL';

const PULSE_SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT'] as const;

interface OverviewPageProps {
  onRequestStartEngine: (env: TradingEnvironment) => void;
  onRequestStopEngine: () => void;
  onRequestResumeRisk: () => void;
  onRequestKillSwitch: () => void;
  engineBusy: boolean;
}

/** Splits formatted USDT "$10,000.00" into sculpted integer ("$10,000") and muted cents (".00") */
function splitHeroCurrency(value: number): { whole: string; frac: string } {
  const formatted = formatUsdt(value, 2);
  const dotIdx = formatted.lastIndexOf('.');
  if (dotIdx === -1) return { whole: formatted, frac: '' };
  return {
    whole: formatted.slice(0, dotIdx),
    frac: formatted.slice(dotIdx),
  };
}

export function OverviewPage({
  onRequestResumeRisk,
  onRequestKillSwitch,
  engineBusy,
}: OverviewPageProps) {
  const system = useStudioStore((s) => s.system);
  const summary = useStudioStore((s) => s.summary);
  const strategies = useStudioStore((s) => s.strategies);
  const credentials = useStudioStore((s) => s.credentials);
  const riskConfig = useStudioStore((s) => s.riskConfig);
  const positions = useStudioStore((s) => s.positions);
  const fills = useStudioStore((s) => s.fills);
  const setActiveRoute = useStudioStore((s) => s.setActiveRoute);
  const setSelectedChartSymbol = useStudioStore((s) => s.setSelectedChartSymbol);
  const navigateToSettings = useStudioStore((s) => s.navigateToSettings);
  const refreshStrategies = useStudioStore((s) => s.refreshStrategies);
  const pushToast = useStudioStore((s) => s.pushToast);

  const { locale, t } = useI18n();
  const [range, setRange] = useState<EquityRange>('30D');
  const [activityTab, setActivityTab] = useState<'positions' | 'fills'>('positions');
  const [togglingStrategyId, setTogglingStrategyId] = useState<string | null>(null);
  const [pulseSnapshots, setPulseSnapshots] = useState<Record<string, MarketSnapshot | null>>({
    BTCUSDT: null,
    ETHUSDT: null,
    SOLUSDT: null,
  });

  const currentEnv: TradingEnvironment =
    system.environment === 'DEMO' ? 'SANDBOX' : system.environment;
  const isRunning = system.engine_state === 'RUNNING' || system.engine_state === 'STARTING';
  const isHalted = system.risk_halted || system.engine_state === 'HALTED';

  // Visibility-aware live Binance market pulse polling with AbortController & clean fallback
  useEffect(() => {
    let activeController: AbortController | null = null;
    let cancelled = false;

    const fetchPulse = async () => {
      if (document.hidden || cancelled) return;
      activeController?.abort();
      const controller = new AbortController();
      activeController = controller;

      const results = await Promise.allSettled(
        PULSE_SYMBOLS.map((sym) => studioApi.getMarketSnapshot(sym, controller.signal)),
      );
      if (cancelled || controller.signal.aborted) return;

      setPulseSnapshots((prev) => {
        const next = { ...prev };
        PULSE_SYMBOLS.forEach((sym, idx) => {
          const res = results[idx];
          if (res.status === 'fulfilled' && res.value && res.value.perp_last > 0) {
            next[sym] = res.value;
          } else if (!next[sym]) {
            next[sym] = buildPreviewSnapshot(sym);
          }
        });
        return next;
      });
    };

    void fetchPulse();
    const timer = window.setInterval(() => {
      void fetchPulse();
    }, 8000);

    const onVisibilityChange = () => {
      if (!document.hidden) {
        void fetchPulse();
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibilityChange);
      activeController?.abort();
    };
  }, []);

  const filteredCurve = useMemo(() => {
    const curve = Array.isArray(summary.equity_curve) ? summary.equity_curve : [];
    if (curve.length === 0 || range === 'ALL') return curve;
    const latestTime = curve[curve.length - 1].time;
    const windowSecs = range === '7D' ? 7 * 86400 : 30 * 86400;
    const cutoff = latestTime - windowSecs;
    const sliced = curve.filter((pt) => pt.time >= cutoff);
    return sliced.length >= 2 ? sliced : curve;
  }, [summary.equity_curve, range]);

  const totalReturnPct = useMemo(() => {
    const base = summary.total_equity_usdt - summary.total_pnl_usdt;
    if (base <= 0) return 0;
    return (summary.total_pnl_usdt / base) * 100;
  }, [summary.total_equity_usdt, summary.total_pnl_usdt]);

  const heroEquity = useMemo(
    () => splitHeroCurrency(summary.total_equity_usdt),
    [summary.total_equity_usdt],
  );

  const envModeLabel = useMemo(() => {
    if (currentEnv === 'LIVE') return t.status.liveMode;
    if (currentEnv === 'TESTNET') return t.status.testnetMode;
    return t.status.sandboxMode;
  }, [currentEnv, t]);

  const statusMeta = useMemo(() => {
    if (isHalted) {
      return { tone: 'danger' as const, label: t.status.halted, pulse: false };
    }
    if (isRunning) {
      const label =
        currentEnv === 'LIVE'
          ? t.status.runningLive
          : currentEnv === 'TESTNET'
            ? t.status.runningTestnet
            : t.status.runningSandbox;
      return { tone: 'success' as const, label, pulse: true };
    }
    return { tone: 'neutral' as const, label: t.status.stopped, pulse: false };
  }, [isHalted, isRunning, currentEnv, t]);

  const handleToggleStrategy = async (strategy: StrategyInfo, nextEnabled: boolean) => {
    setTogglingStrategyId(strategy.strategy_id);
    try {
      if (nextEnabled) {
        await studioApi.startStrategy(strategy.strategy_id);
        pushToast('success', t.toasts.strategyStarted);
      } else {
        await studioApi.stopStrategy(strategy.strategy_id);
        pushToast('info', t.toasts.strategyStopped);
      }
      await refreshStrategies();
    } catch (err) {
      pushToast(
        'error',
        t.toasts.actionFailed(err instanceof Error ? err.message : String(err)),
      );
    } finally {
      setTogglingStrategyId(null);
    }
  };

  const handleOpenMarketSymbol = (symbol: string) => {
    setSelectedChartSymbol(symbol);
    setActiveRoute('markets');
  };

  return (
    <div className="space-y-5">
      {/* Top Row: Symmetrical Zero-Void Institutional Bento Grid (8 cols Asset Hero + 4 cols Account & Market Pulse) */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-stretch">
        {/* Left 8 cols: Asset Hero Card */}
        <section className="xl:col-span-8 card p-6 flex flex-col justify-between gap-5">
          <div className="flex items-start justify-between gap-4">
            <div className="space-y-1.5 min-w-0">
              <div
                className="text-[13px] font-medium"
                style={{ color: 'var(--text-secondary)' }}
              >
                {t.overview.totalEquity}
              </div>

              {/* Sculpted Hero Balance */}
              <div className="font-mono-num flex items-baseline">
                <span
                  className="text-[40px] sm:text-[44px] font-semibold tracking-[-0.04em] leading-none"
                  style={{ color: 'var(--text-primary)' }}
                >
                  {heroEquity.whole}
                </span>
                <span
                  className="text-[22px] sm:text-[24px] font-medium tracking-[-0.02em] leading-none"
                  style={{ color: 'var(--text-muted)' }}
                >
                  {heroEquity.frac}
                </span>
                <span
                  className="ml-2 text-xs font-medium tracking-wide"
                  style={{ color: 'var(--text-muted)' }}
                >
                  USDT
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-3 pt-0.5">
                <div className="flex items-center gap-1.5 text-[13px]">
                  <span style={{ color: 'var(--text-muted)' }}>{t.overview.dailyPnl}</span>
                  <PnlValue value={summary.daily_pnl_usdt} kind="usdt" className="font-medium" />
                </div>
                <PnlValue value={totalReturnPct} kind="pct" badge />
              </div>
            </div>

            {/* Apple Segmented Range Control — always pinned top-right */}
            <div className="segmented-track shrink-0">
              {(
                [
                  { id: '7D', label: t.overview.range7d },
                  { id: '30D', label: t.overview.range30d },
                  { id: 'ALL', label: t.overview.rangeAll },
                ] as const
              ).map((item) => {
                const active = range === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setRange(item.id)}
                    className={`segmented-item px-3 py-1 text-xs cursor-pointer ${
                      active ? 'segmented-item-active' : ''
                    }`}
                    style={{
                      color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                    }}
                  >
                    {item.label}
                  </button>
                );
              })}
            </div>
          </div>

          <EquityDrawdownChart data={filteredCurve} height={280} />

          {/* Crisp 4-Metric Strip */}
          <div
            className="grid grid-cols-2 sm:grid-cols-4 gap-4 pt-4 border-t"
            style={{ borderColor: 'var(--border-subtle)' }}
          >
            <div>
              <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                {t.overview.availableBalance}
              </div>
              <div className="font-mono-num text-[15px] font-semibold mt-1 tracking-[-0.01em]">
                {formatUsdt(summary.available_balance_usdt, 2)}
              </div>
            </div>
            <div>
              <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                {t.overview.usedMargin}
              </div>
              <div className="font-mono-num text-[15px] font-semibold mt-1 tracking-[-0.01em]">
                {formatUsdt(summary.used_margin_usdt, 2)}
              </div>
            </div>
            <div>
              <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                {t.overview.maxDrawdown}
              </div>
              <div className="font-mono-num text-[15px] font-semibold mt-1 tracking-[-0.01em]">
                {formatPct(summary.max_drawdown_pct, 2)}
              </div>
            </div>
            <div>
              <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                {t.overview.marginHealth}
              </div>
              <div
                className="font-mono-num text-[15px] font-semibold mt-1 tracking-[-0.01em]"
                style={{
                  color:
                    summary.margin_ratio_pct >= 25
                      ? 'var(--sem-green)'
                      : summary.margin_ratio_pct >= 15
                        ? 'var(--sem-amber)'
                        : 'var(--sem-red)',
                }}
              >
                {formatPct(summary.margin_ratio_pct, 1)}
              </div>
            </div>
          </div>
        </section>

        {/* Right 4 cols: Two tightly proportioned stacked cards (ZERO dead void, flush bottom edge) */}
        <div className="xl:col-span-4 flex flex-col gap-5">
          {/* Card 1: Compact Account & Guardrail Status */}
          <section className="card p-5 flex flex-col gap-3.5">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-[14px] font-semibold tracking-tight">
                {t.overview.accountStatusTitle}
              </h2>
              <StatusBadge tone={statusMeta.tone} dot pulse={statusMeta.pulse}>
                {statusMeta.label}
              </StatusBadge>
            </div>

            {/* Exchange Connection Row */}
            <div className="surface-subtle px-3.5 py-3 flex items-center justify-between gap-2.5">
              <div className="flex items-center gap-2.5 min-w-0">
                <div
                  className="squircle-badge w-9 h-9"
                  style={{ backgroundColor: 'rgba(240, 185, 11, 0.14)' }}
                >
                  <BinanceIcon size={20} />
                </div>
                <div className="min-w-0">
                  <div className="text-[13.5px] font-semibold leading-tight truncate">
                    {t.overview.binanceName}
                  </div>
                  <div
                    className="text-[11px] mt-0.5 leading-tight whitespace-nowrap truncate"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    {envModeLabel}
                    <span className="mx-1 opacity-45">·</span>
                    {credentials.configured
                      ? credentials.api_key_masked || t.status.connected
                      : t.status.unconfigured}
                  </div>
                </div>
              </div>

              <button
                type="button"
                onClick={() => navigateToSettings('exchange')}
                className="btn-secondary px-2.5 py-1.5 text-xs shrink-0 whitespace-nowrap cursor-pointer"
              >
                {credentials.configured ? t.overview.manageKeys : t.overview.configureApi}
              </button>
            </div>

            {/* Compact Risk Shield Row */}
            <button
              type="button"
              onClick={() => navigateToSettings('risk')}
              className="surface-subtle px-3.5 py-3 w-full text-left flex items-center gap-3 cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
            >
              <div
                className="squircle-badge w-9 h-9"
                style={{
                  backgroundColor: isHalted
                    ? 'color-mix(in srgb, var(--sem-red) 14%, transparent)'
                    : 'color-mix(in srgb, var(--sem-green) 14%, transparent)',
                  color: isHalted ? 'var(--sem-red)' : 'var(--sem-green)',
                }}
              >
                {isHalted ? (
                  <ShieldAlert size={18} strokeWidth={1.9} />
                ) : (
                  <ShieldCheck size={18} strokeWidth={1.9} />
                )}
              </div>
              <div className="min-w-0 flex-1">
                <div className="text-[13px] font-semibold flex items-center justify-between gap-2">
                  <span className="truncate">
                    {isHalted ? t.overview.riskShieldHalted : t.overview.riskShieldActive}
                  </span>
                  <ChevronRight size={14} className="shrink-0" style={{ color: 'var(--text-muted)' }} />
                </div>
                <p
                  className="text-[11.5px] mt-0.5 font-mono-num truncate"
                  style={{ color: 'var(--text-muted)' }}
                >
                  {t.overview.riskShieldSummary(
                    riskConfig.max_drawdown_pct,
                    riskConfig.daily_loss_limit_usdt,
                  )}
                </p>
              </div>
            </button>

            {/* Contextual Emergency / Recovery Controls (shown only when halted or active) */}
            {isHalted && (
              <button
                type="button"
                disabled={engineBusy}
                onClick={onRequestResumeRisk}
                className="w-full py-2.5 px-4 rounded-full text-xs font-semibold inline-flex items-center justify-center gap-1.5 cursor-pointer transition-all active:scale-[0.98] disabled:opacity-50"
                style={{
                  backgroundColor: 'var(--sem-amber)',
                  color: '#0D0E12',
                }}
              >
                <ShieldCheck size={14} strokeWidth={2} />
                <span>{t.overview.ctaResume}</span>
              </button>
            )}

            {(isRunning || positions.length > 0) && (
              <button
                type="button"
                disabled={engineBusy}
                onClick={onRequestKillSwitch}
                className="w-full py-2 px-4 rounded-full text-xs font-medium inline-flex items-center justify-center gap-1.5 cursor-pointer transition-colors hover:bg-[color-mix(in_srgb,var(--sem-red)_15%,transparent)] disabled:opacity-50"
                style={{
                  color: 'var(--sem-red)',
                  backgroundColor: 'color-mix(in srgb, var(--sem-red) 9%, transparent)',
                }}
              >
                <OctagonAlert size={13} strokeWidth={1.9} />
                <span>{t.overview.quickFlatten}</span>
              </button>
            )}
          </section>

          {/* Card 2: Live Market Pulse (real-time Binance BTC/ETH/SOL prices & funding APR) */}
          <section className="card p-5 flex-1 flex flex-col justify-between gap-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <h2 className="text-[14px] font-semibold tracking-tight truncate">
                  {t.overview.marketPulseTitle}
                </h2>
                <span
                  className="text-[10.5px] font-medium px-2 py-0.5 rounded-full shrink-0"
                  style={{
                    backgroundColor: 'var(--bg-subtle)',
                    color: 'var(--text-muted)',
                  }}
                >
                  {t.markets.productPerp}
                </span>
              </div>

              <button
                type="button"
                onClick={() => setActiveRoute('markets')}
                className="inline-flex items-center gap-1 text-xs font-medium shrink-0 cursor-pointer transition-opacity hover:opacity-80"
                style={{ color: 'var(--accent-primary)' }}
              >
                <span>{t.overview.viewMarkets}</span>
                <ArrowRight size={13} strokeWidth={1.85} />
              </button>
            </div>

            <div className="flex-1 flex flex-col">
              {PULSE_SYMBOLS.map((sym, idx) => {
                const snap = pulseSnapshots[sym];
                const apr = snap?.annual_funding_pct ?? null;
                return (
                  <div
                    key={sym}
                    className={`flex-1 flex items-center ${idx > 0 ? 'border-t' : ''}`}
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <button
                      type="button"
                      onClick={() => handleOpenMarketSymbol(sym)}
                      className="w-full py-2.5 -mx-2 px-2 rounded-xl flex items-center justify-between gap-2.5 text-left cursor-pointer transition-colors hover:bg-[var(--bg-hover)] group"
                    >
                      <div className="flex items-center gap-2.5 min-w-0">
                        <CoinIcon symbol={sym} size={28} />
                        <div className="min-w-0">
                          <div className="font-mono-num text-[13.5px] font-semibold tracking-[-0.01em] whitespace-nowrap">
                            {formatPairLabel(sym)}
                          </div>
                          <div
                            className="font-mono-num text-[11px] mt-0.5 whitespace-nowrap truncate"
                            style={{ color: 'var(--text-muted)' }}
                          >
                            {snap
                              ? `${t.overview.basisShort} ${formatBps(snap.basis_bps)}`
                              : t.markets.productPerp}
                          </div>
                        </div>
                      </div>

                      <div className="flex items-center gap-2 shrink-0">
                        <div className="text-right shrink-0 whitespace-nowrap">
                          <div
                            className="font-mono-num text-[13.5px] font-semibold tracking-[-0.01em]"
                            style={{ color: 'var(--text-primary)' }}
                          >
                            {snap ? `$${formatPrice(snap.perp_last)}` : '—'}
                          </div>
                          <div className="flex items-center justify-end gap-1 mt-0.5 shrink-0 whitespace-nowrap">
                            <span className="text-[10.5px]" style={{ color: 'var(--text-muted)' }}>
                              {t.overview.aprShort}
                            </span>
                            {apr !== null ? (
                              <span
                                className="font-mono-num text-[11px] font-medium px-1.5 py-0.5 rounded-full leading-none shrink-0 whitespace-nowrap"
                                style={{
                                  color:
                                    apr > 0
                                      ? 'var(--pnl-up)'
                                      : apr < 0
                                        ? 'var(--pnl-down)'
                                        : 'var(--text-secondary)',
                                  backgroundColor:
                                    apr > 0
                                      ? 'var(--pnl-up-bg)'
                                      : apr < 0
                                        ? 'var(--pnl-down-bg)'
                                        : 'var(--bg-subtle)',
                                }}
                              >
                                {formatPct(apr, 2, true)}
                              </span>
                            ) : (
                              <span
                                className="font-mono-num text-[11px]"
                                style={{ color: 'var(--text-muted)' }}
                              >
                                —
                              </span>
                            )}
                          </div>
                        </div>

                        <ChevronRight
                          size={14}
                          className="shrink-0 transition-transform duration-150 group-hover:translate-x-0.5"
                          style={{ color: 'var(--text-muted)' }}
                        />
                      </div>
                    </button>
                  </div>
                );
              })}
            </div>
          </section>
        </div>
      </div>

      {/* Bottom Row: Symmetrical 6-col Automated Strategies + 6-col Positions & Recent Fills */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-stretch">
        {/* Left 6 cols: Automated Strategies */}
        <section className="xl:col-span-6 card p-5 lg:p-6 flex flex-col gap-3.5">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-[15px] font-semibold tracking-tight">
              {t.overview.strategiesTitle}
            </h2>
            <button
              type="button"
              onClick={() => setActiveRoute('strategies')}
              className="inline-flex items-center gap-1 text-xs font-medium cursor-pointer transition-opacity hover:opacity-80"
              style={{ color: 'var(--accent-primary)' }}
            >
              <span>{t.overview.strategiesConfigure}</span>
              <ArrowRight size={13} strokeWidth={1.85} />
            </button>
          </div>

          <div className="divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
            {strategies.map((strat) => {
              const display = getStrategyDisplay(strat.strategy_id, locale, strat);
              const totalPnl =
                strat.metrics.realized_pnl_usdt + strat.metrics.unrealized_pnl_usdt;
              const active = strat.status === 'RUNNING';
              return (
                <div
                  key={strat.strategy_id}
                  className="py-3.5 first:pt-1 last:pb-1 flex items-center justify-between gap-4"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="text-[14px] font-semibold truncate">{display.name}</div>
                    <p
                      className="text-xs leading-relaxed line-clamp-1"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      {display.summary}
                    </p>
                    <div className="flex items-center gap-3 pt-1">
                      <div className="flex items-center -space-x-1.5">
                        {strat.symbols.slice(0, 3).map((sym) => (
                          <CoinIcon key={sym} symbol={sym} size={20} />
                        ))}
                      </div>
                      <span className="text-xs" style={{ color: 'var(--text-muted)' }}>
                        {t.strategies.cumPnl}
                      </span>
                      <PnlValue value={totalPnl} kind="usdt" className="text-xs font-semibold" />
                    </div>
                  </div>

                  <ToggleSwitch
                    checked={active}
                    disabled={togglingStrategyId === strat.strategy_id || isHalted}
                    onChange={(next) => void handleToggleStrategy(strat, next)}
                    ariaLabel={display.name}
                  />
                </div>
              );
            })}
          </div>
        </section>

        {/* Right 6 cols: Segmented Positions & Recent Fills (centered compact empty state, flush height) */}
        <section className="xl:col-span-6 card p-5 lg:p-6 flex flex-col gap-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="segmented-track" role="tablist">
              {(
                [
                  { id: 'positions', label: t.overview.tabPositions, count: positions.length },
                  { id: 'fills', label: t.overview.tabRecentFills, count: fills.length },
                ] as const
              ).map((item) => {
                const active = activityTab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setActivityTab(item.id)}
                    className={`segmented-item px-3.5 py-1 text-xs cursor-pointer inline-flex items-center gap-1.5 ${
                      active ? 'segmented-item-active' : ''
                    }`}
                    style={{
                      color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                    }}
                  >
                    <span>{item.label}</span>
                    <span className="font-mono-num text-[11px] opacity-70">{item.count}</span>
                  </button>
                );
              })}
            </div>

            <button
              type="button"
              onClick={() => setActiveRoute('activity')}
              className="inline-flex items-center gap-1 text-xs font-medium cursor-pointer transition-opacity hover:opacity-80"
              style={{ color: 'var(--accent-primary)' }}
            >
              <span>{t.overview.viewAllActivity}</span>
              <ArrowRight size={13} strokeWidth={1.85} />
            </button>
          </div>

          <div className="flex-1 flex flex-col justify-center">
            {activityTab === 'positions' ? (
              positions.length === 0 ? (
                <EmptyState
                  title={t.overview.noPositionsTitle}
                  description={t.overview.noPositionsDesc}
                />
              ) : (
                <div className="divide-y self-stretch" style={{ borderColor: 'var(--border-subtle)' }}>
                  {positions.slice(0, 5).map((pos) => (
                    <div
                      key={pos.position_id}
                      className="py-3 first:pt-1 last:pb-1 flex items-center justify-between gap-3 text-xs"
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <CoinIcon symbol={pos.symbol} size={24} />
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="font-mono-num text-[13px] font-semibold">
                              {formatPairLabel(pos.symbol)}
                            </span>
                            <StatusBadge tone={pos.side === 'LONG' ? 'success' : 'danger'}>
                              {pos.side === 'LONG'
                                ? t.strategies.sideLong
                                : t.strategies.sideShort}
                            </StatusBadge>
                          </div>
                          <div
                            className="font-mono-num text-[11px] mt-0.5"
                            style={{ color: 'var(--text-muted)' }}
                          >
                            {formatQty(pos.qty)} · {formatPrice(pos.avg_entry_price)}
                          </div>
                        </div>
                      </div>
                      <div className="text-right shrink-0">
                        <PnlValue
                          value={pos.unrealized_pnl_usdt}
                          kind="usdt"
                          className="font-semibold"
                        />
                        <div
                          className="font-mono-num text-[11px] mt-0.5"
                          style={{ color: 'var(--text-muted)' }}
                        >
                          {formatUsdt(pos.notional_usdt, 0)}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )
            ) : fills.length === 0 ? (
              <EmptyState
                title={t.overview.noFillsTitle}
                description={t.overview.noFillsDesc}
              />
            ) : (
              <div className="divide-y self-stretch" style={{ borderColor: 'var(--border-subtle)' }}>
                {fills.slice(0, 5).map((fill) => (
                  <div
                    key={fill.fill_id}
                    className="py-3 first:pt-1 last:pb-1 flex items-center justify-between gap-3 text-xs"
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <CoinIcon symbol={fill.instrument_id} size={24} />
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-mono-num text-[13px] font-semibold">
                            {formatPairLabel(fill.instrument_id)}
                          </span>
                          <StatusBadge tone={fill.side === 'BUY' ? 'success' : 'danger'}>
                            {fill.side === 'BUY' ? t.strategies.sideBuy : t.strategies.sideSell}
                          </StatusBadge>
                        </div>
                        <div
                          className="font-mono-num text-[11px] mt-0.5"
                          style={{ color: 'var(--text-muted)' }}
                        >
                          {formatNsTimestamp(fill.ts_iso, 'ms')}
                        </div>
                      </div>
                    </div>
                    <div className="text-right shrink-0">
                      <div className="font-mono-num font-semibold">
                        {formatQty(fill.qty)} @ {formatPrice(fill.price)}
                      </div>
                      {fill.realized_pnl_usdt !== 0 && (
                        <PnlValue
                          value={fill.realized_pnl_usdt}
                          kind="usdt"
                          className="text-[11px] mt-0.5"
                        />
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
