import { useEffect, useMemo, useState } from 'react';
import {
  Check,
  CheckCircle2,
  ChevronDown,
  FlaskConical,
  Pause,
  Play,
  Radio,
  RotateCcw,
  Save,
  SlidersHorizontal,
  TriangleAlert,
} from 'lucide-react';
import { EquityDrawdownChart } from '@/components/charts/EquityDrawdownChart';
import { CoinIcon, formatPairLabel } from '@/components/icons/BrandIcons';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { EmptyState } from '@/components/ui/EmptyState';
import { PnlValue } from '@/components/ui/PnlValue';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { ToggleSwitch } from '@/components/ui/ToggleSwitch';
import { getParamDisplay, getStrategyDisplay, useI18n } from '@/i18n';
import { studioApi } from '@/lib/api';
import { formatNumber, formatPct, formatPrice, formatQty, formatUsdt } from '@/lib/format';
import { formatNsTimestamp } from '@/lib/time';
import { useStudioStore } from '@/store/useStudioStore';
import type { BacktestRunResult, KlineInterval, StrategyInfo } from '@/types/api';

type SubTab = 'configure' | 'backtest';
type PresetTier = 'conservative' | 'balanced' | 'aggressive';

const COINS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT'] as const;
const LOOKBACK_OPTIONS = [30, 90, 180] as const;
const INTERVAL_OPTIONS: KlineInterval[] = ['15m', '1h', '4h'];

function formatDrawdownPct(raw: number): string {
  const abs = Math.abs(raw);
  if (abs < 0.005) return formatPct(0, 2);
  return `-${formatPct(abs, 2)}`;
}

const STRATEGY_PRESETS: Record<
  string,
  Record<PresetTier, Record<string, number | boolean | string>>
> = {
  funding_basis_carry: {
    conservative: {
      target_notional_usdt: 5000,
      slice_notional_usdt: 1500,
      min_annual_funding_pct: 15.0,
      exit_annual_funding_pct: 5.0,
      min_entry_basis_bps: 10.0,
      max_delta_drift_pct: 1.0,
      min_margin_ratio_pct: 25.0,
    },
    balanced: {
      target_notional_usdt: 10000,
      slice_notional_usdt: 2500,
      min_annual_funding_pct: 12.0,
      exit_annual_funding_pct: 3.0,
      min_entry_basis_bps: 8.0,
      max_delta_drift_pct: 1.5,
      min_margin_ratio_pct: 20.0,
    },
    aggressive: {
      target_notional_usdt: 25000,
      slice_notional_usdt: 5000,
      min_annual_funding_pct: 8.0,
      exit_annual_funding_pct: 1.0,
      min_entry_basis_bps: 4.0,
      max_delta_drift_pct: 2.5,
      min_margin_ratio_pct: 15.0,
    },
  },
  adaptive_regime_breakout: {
    conservative: {
      max_notional_usdt: 10000,
      risk_per_trade_pct: 0.5,
      max_leverage: 2.0,
      min_efficiency_ratio: 0.34,
      stop_atr_mult: 2.0,
      trail_atr_mult: 2.4,
    },
    balanced: {
      max_notional_usdt: 25000,
      risk_per_trade_pct: 1.0,
      max_leverage: 3.0,
      min_efficiency_ratio: 0.28,
      stop_atr_mult: 2.2,
      trail_atr_mult: 2.8,
    },
    aggressive: {
      max_notional_usdt: 50000,
      risk_per_trade_pct: 2.0,
      max_leverage: 5.0,
      min_efficiency_ratio: 0.22,
      stop_atr_mult: 2.6,
      trail_atr_mult: 3.2,
    },
  },
};

export function StrategiesPage() {
  const strategies = useStudioStore((s) => s.strategies);
  const system = useStudioStore((s) => s.system);
  const refreshStrategies = useStudioStore((s) => s.refreshStrategies);
  const focusTradeOnChart = useStudioStore((s) => s.focusTradeOnChart);
  const pushToast = useStudioStore((s) => s.pushToast);
  const { locale, t } = useI18n();

  const [selectedId, setSelectedId] = useState<string>(
    () => strategies[0]?.strategy_id ?? 'funding_basis_carry',
  );
  const [subTab, setSubTab] = useState<SubTab>('configure');

  const selectedStrategy: StrategyInfo | undefined = useMemo(
    () => strategies.find((s) => s.strategy_id === selectedId) ?? strategies[0],
    [strategies, selectedId],
  );

  // Configuration draft state
  const [draftParams, setDraftParams] = useState<Record<string, number | boolean | string>>({});
  const [selectedCoins, setSelectedCoins] = useState<string[]>(['BTCUSDT', 'ETHUSDT', 'SOLUSDT']);
  const [activePreset, setActivePreset] = useState<PresetTier | null>('balanced');
  const [dirty, setDirty] = useState(false);
  const [busyAction, setBusyAction] = useState(false);
  const [exitDialogOpen, setExitDialogOpen] = useState(false);

  // Backtest state
  const [btSymbol, setBtSymbol] = useState<string>('BTCUSDT');
  const [btLookback, setBtLookback] = useState<number>(30);
  const [btCapital, setBtCapital] = useState<number>(10000);
  const [btInterval, setBtInterval] = useState<KlineInterval>('1h');
  const [btMakerFee, setBtMakerFee] = useState<number>(2);
  const [btTakerFee, setBtTakerFee] = useState<number>(5);
  const [btSlippage, setBtSlippage] = useState<number>(2);
  const [btLeverage, setBtLeverage] = useState<number>(3);
  const [btRunning, setBtRunning] = useState(false);
  const [runs, setRuns] = useState<BacktestRunResult[]>([]);
  const [activeRun, setActiveRun] = useState<BacktestRunResult | null>(null);

  // Sync draft params whenever strategy selection or server params update
  useEffect(() => {
    if (!selectedStrategy) return;
    setDraftParams({ ...selectedStrategy.params });
    setSelectedCoins(
      selectedStrategy.symbols.length > 0 ? [...selectedStrategy.symbols] : ['BTCUSDT'],
    );
    setDirty(false);
  }, [selectedStrategy?.strategy_id, selectedStrategy?.params]);

  // Load recent backtest history once
  useEffect(() => {
    studioApi
      .getBacktestRuns()
      .then((list) => {
        setRuns(list);
      })
      .catch(() => {
        // offline fallback keeps empty history
      });
  }, []);

  const strategyRuns = useMemo(
    () => runs.filter((r) => r.strategy_id === selectedStrategy?.strategy_id),
    [runs, selectedStrategy?.strategy_id],
  );

  useEffect(() => {
    if (
      activeRun &&
      selectedStrategy &&
      activeRun.strategy_id === selectedStrategy.strategy_id
    ) {
      return;
    }
    setActiveRun(strategyRuns[0] ?? null);
  }, [selectedStrategy?.strategy_id, strategyRuns, activeRun]);

  if (!selectedStrategy) return null;

  const isCarry = selectedStrategy.strategy_id === 'funding_basis_carry';
  const capitalKey = isCarry ? 'target_notional_usdt' : 'max_notional_usdt';
  const riskKey = isCarry ? 'min_margin_ratio_pct' : 'risk_per_trade_pct';
  const display = getStrategyDisplay(selectedStrategy.strategy_id, locale, selectedStrategy);
  const isRunning = selectedStrategy.status === 'RUNNING';
  const isHalted = system.risk_halted || selectedStrategy.risk_halted;
  const logicPoints = isCarry ? t.strategies.carryLogicPoints : t.strategies.breakoutLogicPoints;
  const liveSignalEntries = Object.entries(selectedStrategy.live_signals ?? {}).filter(
    ([, val]) => val !== null && val !== undefined && val !== '',
  );

  const updateParam = (name: string, value: number | boolean | string) => {
    setDraftParams((prev) => ({ ...prev, [name]: value }));
    setActivePreset(null);
    setDirty(true);
  };

  const applyPreset = (tier: PresetTier) => {
    const presetMap = STRATEGY_PRESETS[selectedStrategy.strategy_id]?.[tier];
    if (!presetMap) return;
    const validKeys = new Set([
      ...Object.keys(selectedStrategy.params),
      ...selectedStrategy.param_schema.map((p) => p.name),
    ]);
    const next = { ...draftParams };
    for (const [k, v] of Object.entries(presetMap)) {
      if (validKeys.has(k)) {
        next[k] = v;
      }
    }
    setDraftParams(next);
    setActivePreset(tier);
    setDirty(true);
  };

  const toggleCoin = (coin: string) => {
    setSelectedCoins((prev) => {
      if (prev.includes(coin)) {
        return prev.length > 1 ? prev.filter((c) => c !== coin) : prev;
      }
      return [...prev, coin];
    });
  };

  const handleToggleRunning = async (targetRun: boolean) => {
    setBusyAction(true);
    try {
      if (targetRun) {
        await studioApi.startStrategy(selectedStrategy.strategy_id);
        pushToast('success', t.toasts.strategyStarted);
      } else {
        await studioApi.stopStrategy(selectedStrategy.strategy_id);
        pushToast('info', t.toasts.strategyStopped);
      }
      await refreshStrategies();
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setBusyAction(false);
    }
  };

  const handleTogglePauseEntries = async () => {
    setBusyAction(true);
    try {
      const nextPaused = !selectedStrategy.entries_paused;
      await studioApi.pauseStrategyEntries(selectedStrategy.strategy_id, nextPaused);
      pushToast('info', nextPaused ? t.toasts.entriesPaused : t.toasts.entriesResumed);
      await refreshStrategies();
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setBusyAction(false);
    }
  };

  const handleSaveParams = async () => {
    setBusyAction(true);
    try {
      await studioApi.updateStrategyParams(selectedStrategy.strategy_id, draftParams);
      setDirty(false);
      pushToast('success', t.toasts.paramsSaved);
      await refreshStrategies();
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setBusyAction(false);
    }
  };

  const handleMarketExit = async () => {
    setBusyAction(true);
    try {
      await studioApi.marketExitStrategy(selectedStrategy.strategy_id);
      setExitDialogOpen(false);
      pushToast('warn', t.toasts.marketExitDone);
      await refreshStrategies();
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setBusyAction(false);
    }
  };

  const handleRunBacktest = async () => {
    setBtRunning(true);
    try {
      const result = await studioApi.runBacktest({
        strategy_id: selectedStrategy.strategy_id,
        symbol: btSymbol,
        interval: btInterval,
        lookback_days: btLookback,
        auto_sync: true,
        initial_capital_usdt: btCapital,
        maker_fee_bps: btMakerFee,
        taker_fee_bps: btTakerFee,
        slippage_bps: btSlippage,
        leverage: btLeverage,
        run_stress_test: true,
        params: draftParams,
      });
      setActiveRun(result);
      setRuns((prev) => [result, ...prev.filter((r) => r.run_id !== result.run_id)]);
      pushToast('success', t.toasts.backtestDone);
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setBtRunning(false);
    }
  };

  const advancedSchema = useMemo(
    () =>
      selectedStrategy.param_schema.filter(
        (spec) => spec.name !== capitalKey && spec.name !== riskKey,
      ),
    [selectedStrategy.param_schema, capitalKey, riskKey],
  );

  const stressPassed = useMemo(() => {
    if (!activeRun?.stress_metrics) return null;
    const base = activeRun.metrics.total_return_pct;
    const stress = activeRun.stress_metrics.total_return_pct;
    return stress >= 0 || base - stress <= 2.5;
  }, [activeRun]);

  const hasMonthly = (activeRun?.monthly_returns.length ?? 0) > 0;
  const hasTrades = (activeRun?.trades.length ?? 0) > 0;

  return (
    <div className="space-y-5 w-full">
      {/* Top 2 Equal-Height Strategy Selector Cards — Refined Monochrome Selection (Zero Neon Glow) */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5 items-stretch">
        {strategies.map((strat) => {
          const info = getStrategyDisplay(strat.strategy_id, locale, strat);
          const selected = strat.strategy_id === selectedStrategy.strategy_id;
          const active = strat.status === 'RUNNING';
          const pnl = strat.metrics.realized_pnl_usdt + strat.metrics.unrealized_pnl_usdt;

          return (
            <div
              key={strat.strategy_id}
              onClick={() => setSelectedId(strat.strategy_id)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  setSelectedId(strat.strategy_id);
                }
              }}
              className="card-interactive p-5 lg:p-6 text-left cursor-pointer flex flex-col justify-between gap-4"
              style={{
                backgroundColor: selected ? 'var(--bg-elevated)' : 'var(--bg-surface)',
                borderColor: selected ? 'var(--border-strong)' : 'var(--border-subtle)',
                boxShadow: selected
                  ? 'inset 0 1px 0 0 var(--specular-top), 0 0 0 1px var(--border-default), 0 10px 26px -14px rgba(0, 0, 0, 0.5)'
                  : 'var(--shadow-card)',
              }}
            >
              <div className="flex items-start justify-between gap-3">
                <div className="space-y-1.5 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className="w-2 h-2 rounded-full shrink-0 transition-opacity"
                      style={{
                        backgroundColor: selected ? 'var(--text-primary)' : 'var(--border-strong)',
                        opacity: selected ? 1 : 0.45,
                      }}
                    />
                    <h2 className="text-[15px] font-semibold tracking-tight truncate">
                      {info.name}
                    </h2>
                    <StatusBadge tone={active ? 'success' : 'neutral'} dot pulse={active}>
                      {active ? t.status.running : t.status.stopped}
                    </StatusBadge>
                  </div>
                  <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                    {info.summary}
                  </p>
                </div>

                <div
                  onClick={(e) => e.stopPropagation()}
                  className="pt-0.5 shrink-0"
                >
                  <ToggleSwitch
                    checked={active}
                    disabled={busyAction || isHalted}
                    onChange={(next) => {
                      setSelectedId(strat.strategy_id);
                      void handleToggleRunning(next);
                    }}
                    ariaLabel={info.name}
                  />
                </div>
              </div>

              <div
                className="pt-3.5 border-t flex items-center justify-between gap-3 text-xs"
                style={{ borderColor: 'var(--border-subtle)' }}
              >
                <div className="flex items-center gap-2">
                  <div className="flex items-center gap-1.5">
                    {strat.symbols.slice(0, 3).map((sym) => (
                      <CoinIcon key={sym} symbol={sym} size={18} />
                    ))}
                  </div>
                  {info.tag && (
                    <span
                      className="px-2 py-0.5 rounded-full text-[11px]"
                      style={{
                        backgroundColor: 'var(--bg-subtle)',
                        color: 'var(--text-muted)',
                      }}
                    >
                      {info.tag}
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-4">
                  <div className="flex items-center gap-1.5">
                    <span style={{ color: 'var(--text-muted)' }}>{t.strategies.cumPnl}</span>
                    <PnlValue value={pnl} kind="usdt" className="font-medium" />
                  </div>
                  <div className="font-mono-num" style={{ color: 'var(--text-muted)' }}>
                    {t.strategies.tradesCount} {strat.metrics.total_trades}
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Selected Strategy Workspace with 2 Clean Sub-Tabs */}
      <section className="card overflow-hidden">
        {/* Apple Segmented Sub-Tab Header */}
        <div
          className="px-6 py-4 border-b flex flex-wrap items-center justify-between gap-3"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          <div className="segmented-track" role="tablist">
            {(
              [
                { id: 'configure', label: t.strategies.tabConfigure, icon: SlidersHorizontal },
                { id: 'backtest', label: t.strategies.tabBacktest, icon: FlaskConical },
              ] as const
            ).map((tab) => {
              const Icon = tab.icon;
              const active = subTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setSubTab(tab.id)}
                  className={`segmented-item inline-flex items-center gap-2 px-4 py-1.5 text-xs cursor-pointer ${
                    active ? 'segmented-item-active' : ''
                  }`}
                  style={{
                    color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                  }}
                >
                  <Icon size={14} strokeWidth={1.85} />
                  <span>{tab.label}</span>
                </button>
              );
            })}
          </div>

          {/* Strategy Quick Controls */}
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={busyAction || isHalted}
              onClick={() => void handleTogglePauseEntries()}
              className="btn-secondary inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs cursor-pointer"
            >
              {selectedStrategy.entries_paused ? (
                <Play size={12} strokeWidth={1.75} />
              ) : (
                <Pause size={12} strokeWidth={1.75} />
              )}
              <span>
                {selectedStrategy.entries_paused
                  ? t.strategies.resumeEntries
                  : t.strategies.pauseEntries}
              </span>
            </button>

            <button
              type="button"
              disabled={busyAction}
              onClick={() => setExitDialogOpen(true)}
              className="px-3.5 py-1.5 rounded-full text-xs font-medium cursor-pointer transition-colors hover:bg-[color-mix(in_srgb,var(--sem-red)_15%,transparent)] disabled:opacity-40"
              style={{
                color: 'var(--sem-red)',
                backgroundColor: 'color-mix(in srgb, var(--sem-red) 10%, transparent)',
                border: '1px solid color-mix(in srgb, var(--sem-red) 24%, transparent)',
              }}
            >
              {t.strategies.marketExit}
            </button>
          </div>
        </div>

        {/* TAB 1: Run & Configure — Balanced 2-Column Flush Layout (Left 7 cols / Right 5 cols) */}
        {subTab === 'configure' && (
          <div className="p-6 grid grid-cols-1 xl:grid-cols-12 gap-6 items-stretch">
            {/* Left 7 cols: Style Presets + Coin Multi-Select + Capital/Risk Controls + Save Bar */}
            <div className="xl:col-span-7 flex flex-col">
              <div className="space-y-6">
              {/* 3-Tier Style Presets */}
              <div className="space-y-3">
                <div>
                  <h3 className="text-sm font-semibold">{t.strategies.presetTitle}</h3>
                  <p className="text-xs mt-0.5" style={{ color: 'var(--text-muted)' }}>
                    {t.strategies.presetSubtitle}
                  </p>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-stretch">
                  {(
                    [
                      {
                        id: 'conservative' as const,
                        title: t.strategies.presetConservative,
                        desc: t.strategies.presetConservativeDesc,
                      },
                      {
                        id: 'balanced' as const,
                        title: t.strategies.presetBalanced,
                        desc: t.strategies.presetBalancedDesc,
                      },
                      {
                        id: 'aggressive' as const,
                        title: t.strategies.presetAggressive,
                        desc: t.strategies.presetAggressiveDesc,
                      },
                    ] as const
                  ).map((preset) => {
                    const selected = activePreset === preset.id;
                    return (
                      <button
                        key={preset.id}
                        type="button"
                        onClick={() => applyPreset(preset.id)}
                        className="p-4 rounded-xl text-left cursor-pointer transition-colors flex flex-col justify-between gap-1.5"
                        style={{
                          backgroundColor: selected ? 'var(--bg-elevated)' : 'var(--bg-subtle)',
                          border: `1px solid ${selected ? 'var(--border-strong)' : 'var(--border-subtle)'}`,
                          boxShadow: selected ? 'inset 0 1px 0 var(--specular-top)' : 'none',
                        }}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className="text-xs font-semibold"
                            style={{
                              color: selected ? 'var(--text-primary)' : 'var(--text-secondary)',
                            }}
                          >
                            {preset.title}
                          </span>
                          {selected && (
                            <span
                              className="w-4 h-4 rounded-full inline-flex items-center justify-center shrink-0"
                              style={{
                                backgroundColor: 'var(--btn-primary-bg)',
                                color: 'var(--btn-primary-text)',
                              }}
                            >
                              <Check size={10} strokeWidth={2.75} />
                            </span>
                          )}
                        </div>
                        <p
                          className="text-[11px] leading-relaxed"
                          style={{ color: 'var(--text-muted)' }}
                        >
                          {preset.desc}
                        </p>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* 3 Core Top-Level Controls */}
              <div
                className="pt-5 border-t space-y-5"
                style={{ borderColor: 'var(--border-subtle)' }}
              >
                <h3 className="text-sm font-semibold">{t.strategies.coreSettingsTitle}</h3>

                {/* Control 1: Trading Coins Multi-select */}
                <div className="space-y-2">
                  <label className="block text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                    {t.strategies.tradingCoins}
                  </label>
                  <div className="flex flex-wrap gap-2">
                    {COINS.map((coin) => {
                      const active = selectedCoins.includes(coin);
                      return (
                        <button
                          key={coin}
                          type="button"
                          onClick={() => toggleCoin(coin)}
                          className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-medium cursor-pointer transition-colors"
                          style={{
                            backgroundColor: active ? 'var(--bg-elevated)' : 'var(--bg-subtle)',
                            color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                            border: `1px solid ${active ? 'var(--border-strong)' : 'var(--border-subtle)'}`,
                          }}
                        >
                          <CoinIcon symbol={coin} size={16} />
                          <span className="font-mono-num">{coin.replace('USDT', '')}</span>
                          {active && (
                            <span
                              className="w-1.5 h-1.5 rounded-full"
                              style={{ backgroundColor: 'var(--sem-green)' }}
                            />
                          )}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* Controls 2 & 3: Capital Allocation + Core Risk Control */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div
                    className="surface-subtle p-4 space-y-2 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <label
                      htmlFor="core-capital-input"
                      className="block text-xs font-medium"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      {t.strategies.capitalUsdt}
                    </label>
                    <input
                      id="core-capital-input"
                      type="number"
                      min={100}
                      step={500}
                      value={Number(draftParams[capitalKey] ?? 10000)}
                      onChange={(e) => updateParam(capitalKey, Number(e.target.value))}
                      className="input-field font-mono-num w-full"
                    />
                    <p className="text-[11px] leading-snug" style={{ color: 'var(--text-muted)' }}>
                      {isCarry ? t.strategies.capitalHintCarry : t.strategies.capitalHintBreakout}
                    </p>
                  </div>

                  <div
                    className="surface-subtle p-4 space-y-2 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <label
                      htmlFor="core-risk-input"
                      className="block text-xs font-medium"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      {isCarry ? t.strategies.riskControlCarry : t.strategies.riskControlBreakout}
                    </label>
                    <input
                      id="core-risk-input"
                      type="number"
                      min={isCarry ? 5 : 0.1}
                      max={isCarry ? 80 : 5}
                      step={isCarry ? 1 : 0.1}
                      value={Number(draftParams[riskKey] ?? (isCarry ? 20 : 1.0))}
                      onChange={(e) => updateParam(riskKey, Number(e.target.value))}
                      className="input-field font-mono-num w-full"
                    />
                    <p className="text-[11px] leading-snug" style={{ color: 'var(--text-muted)' }}>
                      {isCarry
                        ? t.strategies.riskControlCarryHint
                        : t.strategies.riskControlBreakoutHint}
                    </p>
                  </div>
                </div>
              </div>

              </div>

              {/* Footer Save Bar — Pinned Flush to Column Bottom */}
              <div
                className="mt-auto pt-4 border-t flex flex-wrap items-center justify-between gap-3"
                style={{ borderColor: 'var(--border-subtle)' }}
              >
                <div
                  className="text-xs"
                  style={{ color: dirty ? 'var(--sem-amber)' : 'var(--text-muted)' }}
                >
                  {dirty ? t.strategies.unsavedChanges : isRunning ? t.status.running : t.status.stopped}
                </div>

                <div className="flex items-center gap-2.5">
                  {dirty && (
                    <button
                      type="button"
                      disabled={busyAction}
                      onClick={() => {
                        setDraftParams({ ...selectedStrategy.params });
                        setDirty(false);
                      }}
                      className="btn-secondary inline-flex items-center gap-1.5 px-3.5 py-2 text-xs cursor-pointer"
                    >
                      <RotateCcw size={13} strokeWidth={1.75} />
                      <span>{t.strategies.resetParams}</span>
                    </button>
                  )}

                  <button
                    type="button"
                    disabled={busyAction || !dirty}
                    onClick={() => void handleSaveParams()}
                    className="btn-primary inline-flex items-center gap-1.5 px-4 py-2 text-xs cursor-pointer"
                  >
                    <Save size={13} strokeWidth={1.85} />
                    <span>{busyAction ? t.strategies.saving : t.strategies.saveParams}</span>
                  </button>
                </div>
              </div>
            </div>

            {/* Right 5 cols: Strategy Logic & Live Signal Telemetry + Collapsible 2-Col Advanced Parameters */}
            <div className="xl:col-span-5 flex flex-col gap-4">
              {/* Strategy Logic & Live Signal Telemetry Summary Card */}
              <div
                className="surface-subtle p-5 rounded-2xl border flex-1 flex flex-col justify-between gap-4"
                style={{ borderColor: 'var(--border-subtle)' }}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Radio size={14} style={{ color: isRunning ? 'var(--sem-green)' : 'var(--text-muted)' }} />
                    <h3 className="text-xs font-semibold">{t.strategies.logicTitle}</h3>
                  </div>
                  {display.tag && <StatusBadge tone="neutral">{display.tag}</StatusBadge>}
                </div>

                <ul className="space-y-2">
                  {logicPoints.map((point) => (
                    <li
                      key={point}
                      className="flex items-start gap-2 text-xs leading-relaxed"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      <span
                        className="w-1.5 h-1.5 rounded-full mt-1.5 shrink-0"
                        style={{ backgroundColor: 'var(--text-muted)' }}
                      />
                      <span>{point}</span>
                    </li>
                  ))}
                </ul>

                <div
                  className="pt-4 border-t space-y-3"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold">{t.strategies.liveTelemetryTitle}</span>
                    <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.activeCoinsLabel}:{' '}
                      {selectedCoins.map((c) => c.replace('USDT', '')).join(' · ')}
                    </span>
                  </div>

                  <div className="grid grid-cols-2 gap-2.5">
                    <div
                      className="p-3 rounded-xl border"
                      style={{
                        backgroundColor: 'var(--bg-surface)',
                        borderColor: 'var(--border-subtle)',
                      }}
                    >
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {t.strategies.metricSharpe}
                      </div>
                      <div className="text-xs font-semibold font-mono-num mt-0.5">
                        {formatNumber(selectedStrategy.metrics.sharpe_ratio, 2)}
                      </div>
                    </div>

                    <div
                      className="p-3 rounded-xl border"
                      style={{
                        backgroundColor: 'var(--bg-surface)',
                        borderColor: 'var(--border-subtle)',
                      }}
                    >
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {t.strategies.metricWinRate}
                      </div>
                      <div className="text-xs font-semibold font-mono-num mt-0.5">
                        {formatPct(selectedStrategy.metrics.win_rate_pct, 1)}
                      </div>
                    </div>

                    <div
                      className="p-3 rounded-xl border"
                      style={{
                        backgroundColor: 'var(--bg-surface)',
                        borderColor: 'var(--border-subtle)',
                      }}
                    >
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {t.strategies.metricMaxDd}
                      </div>
                      <div className="text-xs font-semibold font-mono-num mt-0.5">
                        {formatDrawdownPct(selectedStrategy.metrics.max_drawdown_pct)}
                      </div>
                    </div>

                    <div
                      className="p-3 rounded-xl border"
                      style={{
                        backgroundColor: 'var(--bg-surface)',
                        borderColor: 'var(--border-subtle)',
                      }}
                    >
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {t.strategies.entriesStatusLabel}
                      </div>
                      <div
                        className="text-xs font-semibold mt-0.5"
                        style={{
                          color: selectedStrategy.entries_paused
                            ? 'var(--sem-amber)'
                            : 'var(--sem-green)',
                        }}
                      >
                        {selectedStrategy.entries_paused
                          ? t.status.paused
                          : t.strategies.entriesAllowed}
                      </div>
                    </div>
                  </div>

                  {liveSignalEntries.length > 0 ? (
                    <div className="grid grid-cols-2 gap-2">
                      {liveSignalEntries.slice(0, 4).map(([k, v]) => (
                        <div
                          key={k}
                          className="px-3 py-2 rounded-lg flex items-center justify-between gap-2 text-[11px]"
                          style={{ backgroundColor: 'var(--bg-surface)' }}
                        >
                          <span className="truncate" style={{ color: 'var(--text-muted)' }}>
                            {k}
                          </span>
                          <span className="font-mono-num font-medium shrink-0">
                            {typeof v === 'number' ? formatNumber(v, 3) : String(v)}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="text-[11px] leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.noLiveSignals}
                    </p>
                  )}
                </div>
              </div>

              {/* Collapsible Advanced Parameters — Clean 2-Column Grid */}
              <details
                className="rounded-2xl border overflow-hidden group"
                style={{
                  backgroundColor: 'var(--bg-subtle)',
                  borderColor: 'var(--border-subtle)',
                }}
              >
                <summary className="px-4 py-3.5 flex items-center justify-between cursor-pointer select-none gap-2">
                  <div className="min-w-0">
                    <div className="text-xs font-semibold">{t.strategies.advancedParams}</div>
                    <p className="text-[11px] mt-0.5 truncate" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.advancedParamsHint}
                    </p>
                  </div>
                  <ChevronDown
                    size={16}
                    strokeWidth={1.75}
                    className="transition-transform group-open:rotate-180 shrink-0"
                    style={{ color: 'var(--text-muted)' }}
                  />
                </summary>

                <div
                  className="p-4 border-t grid grid-cols-1 sm:grid-cols-2 gap-3.5"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface)',
                  }}
                >
                  {advancedSchema.map((spec) => {
                    const val = draftParams[spec.name] ?? spec.default;
                    const { label, description: desc, unit } = getParamDisplay(spec, locale);

                    return (
                      <div key={spec.name} className="space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <label className="text-xs font-medium">{label}</label>
                          {unit && (
                            <span
                              className="text-[11px] font-mono-num"
                              style={{ color: 'var(--text-muted)' }}
                            >
                              {unit}
                            </span>
                          )}
                        </div>

                        {spec.type === 'boolean' ? (
                          <div className="pt-1">
                            <ToggleSwitch
                              size="sm"
                              checked={Boolean(val)}
                              onChange={(checked) => updateParam(spec.name, checked)}
                              ariaLabel={label}
                            />
                          </div>
                        ) : spec.type === 'select' && spec.options ? (
                          <select
                            value={String(val)}
                            onChange={(e) => updateParam(spec.name, e.target.value)}
                            className="input-field w-full"
                          >
                            {spec.options.map((opt) => (
                              <option key={opt} value={opt}>
                                {opt}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <input
                            type="number"
                            min={spec.min}
                            max={spec.max}
                            step={spec.step ?? (spec.type === 'integer' ? 1 : 0.1)}
                            value={Number(val)}
                            onChange={(e) =>
                              updateParam(
                                spec.name,
                                spec.type === 'integer'
                                  ? Math.trunc(Number(e.target.value))
                                  : Number(e.target.value),
                              )
                            }
                            className="input-field font-mono-num w-full"
                          />
                        )}

                        {desc && (
                          <p className="text-[11px] leading-snug" style={{ color: 'var(--text-muted)' }}>
                            {desc}
                          </p>
                        )}
                      </div>
                    );
                  })}
                </div>
              </details>
            </div>
          </div>
        )}

        {/* TAB 2: One-Click Automated Backtest */}
        {subTab === 'backtest' && (
          <div className="p-6 space-y-6">
            {/* Tight, Balanced Control Bar */}
            <div
              className="surface-subtle p-4 rounded-2xl border space-y-3"
              style={{ borderColor: 'var(--border-subtle)' }}
            >
              <div className="flex flex-wrap items-end justify-between gap-4">
                <div className="flex flex-wrap items-end gap-4">
                  {/* Coin Picker */}
                  <div className="space-y-1.5">
                    <span className="block text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                      {t.strategies.backtestCoin}
                    </span>
                    <div className="inline-flex items-center gap-1.5">
                      {COINS.map((coin) => {
                        const active = btSymbol === coin;
                        return (
                          <button
                            key={coin}
                            type="button"
                            onClick={() => setBtSymbol(coin)}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium cursor-pointer transition-colors"
                            style={{
                              backgroundColor: active ? 'var(--bg-elevated)' : 'var(--bg-surface)',
                              color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                              border: `1px solid ${active ? 'var(--border-strong)' : 'var(--border-subtle)'}`,
                            }}
                          >
                            <CoinIcon symbol={coin} size={16} />
                            <span className="font-mono-num">{coin.replace('USDT', '')}</span>
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  {/* Lookback Window */}
                  <div className="space-y-1.5">
                    <span className="block text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                      {t.strategies.backtestRange}
                    </span>
                    <div className="segmented-track">
                      {LOOKBACK_OPTIONS.map((days) => {
                        const active = btLookback === days;
                        const label =
                          days === 30
                            ? t.strategies.range30d
                            : days === 90
                              ? t.strategies.range90d
                              : t.strategies.range180d;
                        return (
                          <button
                            key={days}
                            type="button"
                            onClick={() => setBtLookback(days)}
                            className={`segmented-item px-3 py-1.5 text-xs cursor-pointer ${
                              active ? 'segmented-item-active' : ''
                            }`}
                            style={{
                              color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                            }}
                          >
                            {label}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  {/* Initial Capital */}
                  <div className="space-y-1.5 w-36">
                    <label
                      htmlFor="bt-capital-input"
                      className="block text-xs font-medium"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      {t.strategies.backtestCapital}
                    </label>
                    <input
                      id="bt-capital-input"
                      type="number"
                      min={500}
                      step={1000}
                      value={btCapital}
                      onChange={(e) => setBtCapital(Math.max(100, Number(e.target.value)))}
                      className="input-field font-mono-num w-full"
                    />
                  </div>
                </div>

                {/* Run CTA */}
                <button
                  type="button"
                  disabled={btRunning}
                  onClick={() => void handleRunBacktest()}
                  className="btn-primary inline-flex items-center gap-2 px-5 py-2.5 text-xs font-semibold cursor-pointer shrink-0"
                >
                  <Play size={13} strokeWidth={2.2} />
                  <span>{btRunning ? t.strategies.runningBacktest : t.strategies.runBacktest}</span>
                </button>
              </div>

              {/* Optional Collapsible Fee / Slippage / Interval Settings */}
              <details
                className="rounded-xl border group overflow-hidden"
                style={{
                  backgroundColor: 'var(--bg-surface)',
                  borderColor: 'var(--border-subtle)',
                }}
              >
                <summary className="px-3.5 py-2 flex items-center justify-between cursor-pointer select-none text-xs">
                  <span style={{ color: 'var(--text-secondary)' }}>{t.strategies.costSettings}</span>
                  <ChevronDown
                    size={14}
                    strokeWidth={1.75}
                    className="transition-transform group-open:rotate-180"
                    style={{ color: 'var(--text-muted)' }}
                  />
                </summary>

                <div
                  className="p-3.5 border-t grid grid-cols-2 sm:grid-cols-5 gap-3"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface)',
                  }}
                >
                  <div className="space-y-1">
                    <label className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.intervalLabel}
                    </label>
                    <select
                      value={btInterval}
                      onChange={(e) => setBtInterval(e.target.value as KlineInterval)}
                      className="input-field font-mono-num w-full"
                    >
                      {INTERVAL_OPTIONS.map((iv) => (
                        <option key={iv} value={iv}>
                          {iv}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.makerFeeBps}
                    </label>
                    <input
                      type="number"
                      min={0}
                      max={50}
                      step={0.5}
                      value={btMakerFee}
                      onChange={(e) => setBtMakerFee(Number(e.target.value))}
                      className="input-field font-mono-num w-full"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.takerFeeBps}
                    </label>
                    <input
                      type="number"
                      min={0}
                      max={50}
                      step={0.5}
                      value={btTakerFee}
                      onChange={(e) => setBtTakerFee(Number(e.target.value))}
                      className="input-field font-mono-num w-full"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.slippageBps}
                    </label>
                    <input
                      type="number"
                      min={0}
                      max={50}
                      step={0.5}
                      value={btSlippage}
                      onChange={(e) => setBtSlippage(Number(e.target.value))}
                      className="input-field font-mono-num w-full"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.leverageLabel}
                    </label>
                    <input
                      type="number"
                      min={1}
                      max={10}
                      step={0.5}
                      value={btLeverage}
                      onChange={(e) => setBtLeverage(Number(e.target.value))}
                      className="input-field font-mono-num w-full"
                    />
                  </div>
                </div>
              </details>
            </div>

            {btRunning && (
              <div className="loading-bar-track rounded-full">
                <div className="loading-bar-indicator" />
              </div>
            )}

            {/* Backtest Results */}
            {!activeRun ? (
              <div
                className="min-h-[300px] rounded-2xl border flex flex-col items-center justify-center p-6 gap-4"
                style={{
                  backgroundColor: 'var(--bg-subtle)',
                  borderColor: 'var(--border-subtle)',
                }}
              >
                <EmptyState
                  icon={<FlaskConical size={20} strokeWidth={1.75} />}
                  title={t.strategies.backtestEmptyTitle}
                  description={t.strategies.backtestEmptyDesc}
                />
                <div className="flex flex-wrap items-center justify-center gap-2 text-[11px]">
                  <span
                    className="px-2.5 py-1 rounded-full font-mono-num border"
                    style={{
                      backgroundColor: 'var(--bg-surface)',
                      borderColor: 'var(--border-subtle)',
                      color: 'var(--text-secondary)',
                    }}
                  >
                    {formatPairLabel(btSymbol)} · {btInterval} · {btLookback}d
                  </span>
                  <span
                    className="px-2.5 py-1 rounded-full font-mono-num border"
                    style={{
                      backgroundColor: 'var(--bg-surface)',
                      borderColor: 'var(--border-subtle)',
                      color: 'var(--text-secondary)',
                    }}
                  >
                    {formatUsdt(btCapital, 0)} · {btLeverage}x
                  </span>
                  <StatusBadge tone="success" dot>
                    {t.strategies.stressEnabledBadge}
                  </StatusBadge>
                </div>
              </div>
            ) : (
              <div className="space-y-5">
                {/* Recent Runs Selector if multiple exist */}
                {strategyRuns.length > 1 && (
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span style={{ color: 'var(--text-muted)' }}>{t.strategies.recentRuns}</span>
                    {strategyRuns.slice(0, 5).map((run) => {
                      const active = run.run_id === activeRun.run_id;
                      return (
                        <button
                          key={run.run_id}
                          type="button"
                          onClick={() => setActiveRun(run)}
                          className="px-2.5 py-1 rounded-lg font-mono-num cursor-pointer transition-colors border"
                          style={{
                            backgroundColor: active ? 'var(--bg-elevated)' : 'var(--bg-subtle)',
                            color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                            borderColor: active ? 'var(--border-strong)' : 'var(--border-subtle)',
                          }}
                        >
                          {formatPairLabel(run.symbol)} · {formatPct(run.metrics.total_return_pct, 2, true)}
                        </button>
                      );
                    })}
                  </div>
                )}

                {/* 2x Fee Stress Test Banner */}
                {activeRun.stress_metrics && stressPassed !== null && (
                  <div
                    className="px-4 py-3 rounded-xl flex flex-wrap items-center justify-between gap-2 text-xs"
                    style={{
                      backgroundColor: stressPassed
                        ? 'color-mix(in srgb, var(--sem-green) 10%, transparent)'
                        : 'color-mix(in srgb, var(--sem-amber) 12%, transparent)',
                      border: `1px solid color-mix(in srgb, ${stressPassed ? 'var(--sem-green)' : 'var(--sem-amber)'} 26%, transparent)`,
                    }}
                  >
                    <div className="inline-flex items-center gap-2 font-semibold">
                      {stressPassed ? (
                        <CheckCircle2 size={15} style={{ color: 'var(--sem-green)' }} />
                      ) : (
                        <TriangleAlert size={15} style={{ color: 'var(--sem-amber)' }} />
                      )}
                      <span>
                        {stressPassed ? t.strategies.stressPassed : t.strategies.stressWarning}
                      </span>
                    </div>
                    <span className="font-mono-num" style={{ color: 'var(--text-secondary)' }}>
                      {t.strategies.stressComparison(
                        formatPct(activeRun.metrics.total_return_pct, 2, true),
                        formatPct(activeRun.stress_metrics.total_return_pct, 2, true),
                        formatUsdt(activeRun.stress_metrics.total_fees_usdt, 2),
                      )}
                    </span>
                  </div>
                )}

                {/* Rich 6-Metric Strip */}
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
                  <div
                    className="surface-subtle p-3.5 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.metricReturn}
                    </div>
                    <div className="text-lg font-bold mt-1">
                      <PnlValue value={activeRun.metrics.total_return_pct} kind="pct" />
                    </div>
                  </div>
                  <div
                    className="surface-subtle p-3.5 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.metricMaxDd}
                    </div>
                    <div className="font-mono-num text-lg font-bold mt-1">
                      {formatDrawdownPct(activeRun.metrics.max_drawdown_pct)}
                    </div>
                  </div>
                  <div
                    className="surface-subtle p-3.5 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.metricSharpe}
                    </div>
                    <div className="font-mono-num text-lg font-bold mt-1">
                      {formatNumber(activeRun.metrics.sharpe_ratio, 2)}
                    </div>
                  </div>
                  <div
                    className="surface-subtle p-3.5 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.metricWinRate}
                    </div>
                    <div className="font-mono-num text-lg font-bold mt-1">
                      {formatPct(activeRun.metrics.win_rate_pct, 1)}
                    </div>
                  </div>
                  <div
                    className="surface-subtle p-3.5 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.metricTrades}
                    </div>
                    <div className="font-mono-num text-lg font-bold mt-1">
                      {activeRun.metrics.total_trades}
                    </div>
                  </div>
                  <div
                    className="surface-subtle p-3.5 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.strategies.metricFinalEquity}
                    </div>
                    <div className="font-mono-num text-lg font-bold mt-1">
                      {formatUsdt(activeRun.metrics.final_equity_usdt, 2)}
                    </div>
                  </div>
                </div>

                {/* Equity & Drawdown Curve */}
                {activeRun.equity_curve.length > 0 && (
                  <div className="space-y-2.5">
                    <h4 className="text-xs font-semibold">{t.strategies.equityCurveTitle}</h4>
                    <EquityDrawdownChart data={activeRun.equity_curve} height={280} />
                  </div>
                )}

                {/* Side-by-Side Monthly Returns & Clickable Trade Log (Zero Wide-Screen Void) */}
                {(hasMonthly || hasTrades) && (
                  <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-stretch">
                    {hasMonthly && (
                      <div
                        className={`surface-subtle p-4 rounded-2xl border space-y-3 ${
                          hasTrades ? 'xl:col-span-5' : 'xl:col-span-12'
                        }`}
                        style={{ borderColor: 'var(--border-subtle)' }}
                      >
                        <h4 className="text-xs font-semibold">{t.strategies.monthlyReturnsTitle}</h4>
                        <div className="grid grid-cols-3 sm:grid-cols-4 gap-2">
                          {activeRun.monthly_returns.map((cell) => {
                            const positive = cell.return_pct >= 0;
                            return (
                              <div
                                key={`${cell.year}-${cell.month}`}
                                className="p-2.5 rounded-xl text-center"
                                style={{
                                  backgroundColor: positive ? 'var(--pnl-up-bg)' : 'var(--pnl-down-bg)',
                                }}
                              >
                                <div
                                  className="text-[11px] font-mono-num"
                                  style={{ color: 'var(--text-secondary)' }}
                                >
                                  {cell.year}-{String(cell.month).padStart(2, '0')}
                                </div>
                                <div className="mt-0.5 text-xs font-semibold">
                                  <PnlValue value={cell.return_pct} kind="pct" showArrow={false} />
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {hasTrades && (
                      <div
                        className={`surface-subtle p-4 rounded-2xl border space-y-3 flex flex-col ${
                          hasMonthly ? 'xl:col-span-7' : 'xl:col-span-12'
                        }`}
                        style={{ borderColor: 'var(--border-subtle)' }}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <h4 className="text-xs font-semibold">{t.strategies.tradesTitle}</h4>
                          <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                            {t.strategies.tradesClickHint}
                          </span>
                        </div>

                        <div
                          className="overflow-x-auto rounded-xl border max-h-[340px] overflow-y-auto flex-1"
                          style={{
                            borderColor: 'var(--border-subtle)',
                            backgroundColor: 'var(--bg-surface)',
                          }}
                        >
                          <table className="w-full text-xs border-collapse">
                            <thead
                              className="sticky top-0"
                              style={{ backgroundColor: 'var(--bg-subtle)' }}
                            >
                              <tr className="border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                                <th className="py-2.5 px-3 text-left font-medium" style={{ color: 'var(--text-secondary)' }}>
                                  {t.strategies.colTime}
                                </th>
                                <th className="py-2.5 px-3 text-left font-medium" style={{ color: 'var(--text-secondary)' }}>
                                  {t.strategies.colSide}
                                </th>
                                <th className="py-2.5 px-3 text-right font-medium" style={{ color: 'var(--text-secondary)' }}>
                                  {t.strategies.colEntryPrice}
                                </th>
                                <th className="py-2.5 px-3 text-right font-medium" style={{ color: 'var(--text-secondary)' }}>
                                  {t.strategies.colQty}
                                </th>
                                <th className="py-2.5 px-3 text-right font-medium" style={{ color: 'var(--text-secondary)' }}>
                                  {t.strategies.colFee}
                                </th>
                                <th className="py-2.5 px-3 text-right font-medium" style={{ color: 'var(--text-secondary)' }}>
                                  {t.strategies.colPnl}
                                </th>
                              </tr>
                            </thead>
                            <tbody className="divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
                              {activeRun.trades.slice(0, 120).map((tr) => (
                                <tr
                                  key={tr.trade_id}
                                  onClick={() => focusTradeOnChart(tr.symbol, tr.entry_time)}
                                  className="cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
                                >
                                  <td className="py-2 px-3 font-mono-num">
                                    {formatNsTimestamp(tr.entry_ts_iso, 'ms')}
                                  </td>
                                  <td className="py-2 px-3">
                                    <StatusBadge tone={tr.side === 'BUY' ? 'success' : 'danger'}>
                                      {tr.side === 'BUY' ? t.strategies.sideBuy : t.strategies.sideSell}
                                    </StatusBadge>
                                  </td>
                                  <td className="py-2 px-3 text-right font-mono-num">
                                    {formatPrice(tr.entry_price)}
                                  </td>
                                  <td className="py-2 px-3 text-right font-mono-num">
                                    {formatQty(tr.qty)}
                                  </td>
                                  <td className="py-2 px-3 text-right font-mono-num">
                                    {formatUsdt(tr.fee_usdt, 2)}
                                  </td>
                                  <td className="py-2 px-3 text-right">
                                    <PnlValue value={tr.pnl_usdt} kind="usdt" />
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </section>

      {/* Native <dialog> Market Exit Confirmation */}
      <ConfirmDialog
        open={exitDialogOpen}
        tone="danger"
        title={t.dialogs.marketExitTitle(display.name)}
        description={t.dialogs.marketExitDesc}
        confirmLabel={t.dialogs.marketExitConfirm}
        requiredPhrase="EXIT"
        phraseHint={t.dialogs.marketExitPhraseHint}
        busy={busyAction}
        onCancel={() => setExitDialogOpen(false)}
        onConfirm={handleMarketExit}
      />
    </div>
  );
}
