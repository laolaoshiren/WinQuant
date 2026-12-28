import { useEffect, useState } from 'react';
import {
  Activity,
  Bell,
  CheckCircle2,
  ChevronDown,
  Globe,
  KeyRound,
  Lock,
  OctagonAlert,
  RefreshCw,
  Save,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sliders,
  Wifi,
  XCircle,
} from 'lucide-react';
import { BinanceIcon } from '@/components/icons/BrandIcons';
import { EmptyState } from '@/components/ui/EmptyState';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { ToggleSwitch } from '@/components/ui/ToggleSwitch';
import { useI18n } from '@/i18n';
import { studioApi } from '@/lib/api';
import { PREVIEW_ALERTS } from '@/lib/fallbackData';
import { formatNumber, formatPct, formatUsdt } from '@/lib/format';
import { formatNsTimestamp, formatUptime } from '@/lib/time';
import { useStudioStore } from '@/store/useStudioStore';
import type {
  AlertConfig,
  ConnectionTestResult,
  LogEntry,
  RiskConfig,
  SettingsTab,
  TradingEnvironment,
} from '@/types/api';

interface SettingsPageProps {
  onRequestKillSwitch: () => void;
  onRequestResumeRisk: () => void;
}

const SETTINGS_NAV: {
  id: SettingsTab;
  icon: typeof KeyRound;
  labelKey: 'navExchange' | 'navRisk' | 'navNotifications' | 'navGeneral';
  badgeBg: string;
  badgeColor: string;
}[] = [
  { id: 'exchange', icon: KeyRound, labelKey: 'navExchange', badgeBg: 'rgba(240, 185, 11, 0.14)', badgeColor: '#F0B90B' },
  { id: 'risk', icon: ShieldCheck, labelKey: 'navRisk', badgeBg: 'rgba(42, 199, 105, 0.14)', badgeColor: '#2AC769' },
  { id: 'notifications', icon: Bell, labelKey: 'navNotifications', badgeBg: 'rgba(59, 130, 246, 0.14)', badgeColor: '#3B82F6' },
  { id: 'general', icon: Sliders, labelKey: 'navGeneral', badgeBg: 'rgba(167, 139, 250, 0.14)', badgeColor: '#A78BFA' },
];

export function SettingsPage({
  onRequestKillSwitch,
  onRequestResumeRisk,
}: SettingsPageProps) {
  const settingsTab = useStudioStore((s) => s.settingsTab);
  const setSettingsTab = useStudioStore((s) => s.setSettingsTab);
  const system = useStudioStore((s) => s.system);
  const backendOnline = useStudioStore((s) => s.backendOnline);
  const credentials = useStudioStore((s) => s.credentials);
  const refreshCredentials = useStudioStore((s) => s.refreshCredentials);
  const riskConfig = useStudioStore((s) => s.riskConfig);
  const riskUtilization = useStudioStore((s) => s.riskUtilization);
  const riskEvents = useStudioStore((s) => s.riskEvents);
  const refreshRisk = useStudioStore((s) => s.refreshRisk);
  const logsFromStore = useStudioStore((s) => s.logs);
  const theme = useStudioStore((s) => s.theme);
  const setTheme = useStudioStore((s) => s.setTheme);
  const pnlMode = useStudioStore((s) => s.pnlMode);
  const setPnlMode = useStudioStore((s) => s.setPnlMode);
  const pushToast = useStudioStore((s) => s.pushToast);
  const { locale, setLocale, t } = useI18n();

  // Exchange Credentials draft
  const [credEnv, setCredEnv] = useState<TradingEnvironment>(
    credentials.environment === 'DEMO' ? 'SANDBOX' : credentials.environment,
  );
  const [apiKeyInput, setApiKeyInput] = useState('');
  const [apiSecretInput, setApiSecretInput] = useState('');
  const [proxyUrl, setProxyUrl] = useState(credentials.proxy_url);
  const [sbeEnabled, setSbeEnabled] = useState(credentials.sbe_enabled);
  const [savingCreds, setSavingCreds] = useState(false);
  const [testingConn, setTestingConn] = useState(false);
  const [connResult, setConnResult] = useState<ConnectionTestResult | null>(null);

  // Risk Guard draft
  const [riskDraft, setRiskDraft] = useState<RiskConfig>(riskConfig);
  const [savingRisk, setSavingRisk] = useState(false);

  // Notifications draft
  const [alertDraft, setAlertDraft] = useState<AlertConfig>(PREVIEW_ALERTS);
  const [tgTokenInput, setTgTokenInput] = useState('');
  const [feishuSecretInput, setFeishuSecretInput] = useState('');
  const [savingAlerts, setSavingAlerts] = useState(false);
  const [testingAlerts, setTestingAlerts] = useState(false);

  // Collapsible Diagnostics logs
  const [logs, setLogs] = useState<LogEntry[]>(logsFromStore);
  const [logLevel, setLogLevel] = useState('ALL');
  const [loadingLogs, setLoadingLogs] = useState(false);

  useEffect(() => {
    setCredEnv(credentials.environment === 'DEMO' ? 'SANDBOX' : credentials.environment);
    setProxyUrl(credentials.proxy_url);
    setSbeEnabled(credentials.sbe_enabled);
  }, [credentials]);

  useEffect(() => {
    setRiskDraft(riskConfig);
  }, [riskConfig]);

  useEffect(() => {
    studioApi
      .getAlerts()
      .then(setAlertDraft)
      .catch(() => {
        // keep defaults
      });
  }, []);

  useEffect(() => {
    if (logsFromStore.length > 0) {
      setLogs(logsFromStore);
    }
  }, [logsFromStore]);

  const handleSaveCredentials = async () => {
    setSavingCreds(true);
    try {
      await studioApi.updateCredentials({
        environment: credEnv,
        api_key: apiKeyInput.trim() || undefined,
        api_secret: apiSecretInput.trim() || undefined,
        proxy_url: proxyUrl.trim(),
        sbe_enabled: sbeEnabled,
      });
      setApiKeyInput('');
      setApiSecretInput('');
      await refreshCredentials();
      pushToast('success', t.toasts.credentialsSaved);
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setSavingCreds(false);
    }
  };

  const handleTestConnection = async () => {
    setTestingConn(true);
    try {
      const res = await studioApi.testCredentials({
        environment: credEnv,
        api_key: apiKeyInput.trim() || undefined,
        api_secret: apiSecretInput.trim() || undefined,
        proxy_url: proxyUrl.trim() || undefined,
      });
      setConnResult(res);
    } catch (err) {
      setConnResult({
        reachable: false,
        rtt_ms: null,
        spot_ok: false,
        futures_ok: false,
        withdraw_permission_warning: false,
        permissions: [],
        error: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setTestingConn(false);
    }
  };

  const handleSaveRisk = async () => {
    setSavingRisk(true);
    try {
      await studioApi.updateRiskConfig(riskDraft);
      await refreshRisk();
      pushToast('success', t.toasts.riskSaved);
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setSavingRisk(false);
    }
  };

  const handleSaveAlerts = async () => {
    setSavingAlerts(true);
    try {
      const saved = await studioApi.updateAlerts({
        ...alertDraft,
        telegram_bot_token: tgTokenInput.trim() || undefined,
        feishu_secret: feishuSecretInput.trim() || undefined,
      });
      setAlertDraft(saved);
      setTgTokenInput('');
      setFeishuSecretInput('');
      pushToast('success', t.toasts.alertsSaved);
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setSavingAlerts(false);
    }
  };

  const handleTestAlerts = async () => {
    setTestingAlerts(true);
    try {
      const res = await studioApi.testAlerts();
      pushToast(res.ok ? 'success' : 'warn', res.message ?? t.toasts.testAlertSent);
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setTestingAlerts(false);
    }
  };

  const handleLoadLogs = async (lvl = logLevel) => {
    setLoadingLogs(true);
    try {
      const res = await studioApi.getLogs({ level: lvl, limit: 150 });
      setLogs(res);
    } catch {
      // keep existing logs
    } finally {
      setLoadingLogs(false);
    }
  };

  // Helper for Risk progress bar color
  const barTone = (ratioPct: number) =>
    ratioPct >= 85 ? 'var(--sem-red)' : ratioPct >= 60 ? 'var(--sem-amber)' : 'var(--sem-green)';

  const ddRatio = Math.min(
    100,
    (riskUtilization.current_drawdown_pct / Math.max(0.1, riskDraft.max_drawdown_pct)) * 100,
  );
  const dailyLossRatio = Math.min(
    100,
    (riskUtilization.daily_loss_usdt / Math.max(1, riskDraft.daily_loss_limit_usdt)) * 100,
  );
  const notionalRatio = Math.min(
    100,
    (riskUtilization.total_notional_usdt / Math.max(1, riskDraft.max_total_notional_usdt)) * 100,
  );
  const levRatio = Math.min(
    100,
    (riskUtilization.effective_leverage / Math.max(0.5, riskDraft.max_leverage)) * 100,
  );
  const marginRiskPct = Math.min(
    100,
    Math.max(0, (riskDraft.min_margin_ratio_pct / Math.max(1, riskUtilization.margin_ratio_pct)) * 100),
  );
  const staleRatio = Math.min(
    100,
    (riskUtilization.max_quote_age_secs / Math.max(1, riskDraft.stale_quote_secs)) * 100,
  );
  const queueRatio = Math.min(
    100,
    (riskUtilization.queue_warnings / Math.max(1, riskDraft.max_queue_warnings_before_halt)) * 100,
  );

  const activeChannelCount =
    Number(alertDraft.telegram_enabled) +
    Number(alertDraft.feishu_enabled) +
    Number(alertDraft.webhook_enabled);

  const engineStateLabel =
    system.engine_state === 'RUNNING'
      ? t.status.running
      : system.engine_state === 'STARTING'
        ? t.status.starting
        : system.engine_state === 'STOPPING'
          ? t.status.stopping
          : system.engine_state === 'HALTED'
            ? t.status.halted
            : system.engine_state === 'ERROR'
              ? t.status.error
              : t.status.stopped;

  const liveRttMs = connResult?.rtt_ms ?? system.binance_rtt_ms;
  const spotHealthy = connResult ? connResult.spot_ok : system.binance_spot_connected;
  const futuresHealthy = connResult ? connResult.futures_ok : system.binance_futures_connected;

  return (
    <div className="flex flex-col lg:flex-row gap-5 items-start w-full">
      {/* macOS System Settings Grouped Left Sub-Nav — Clean Apple Pro Monochrome Active State */}
      <nav
        aria-label="Settings navigation"
        className="card !rounded-[18px] p-2 w-full lg:w-[220px] shrink-0 flex lg:flex-col gap-1 overflow-x-auto"
      >
        {SETTINGS_NAV.map((item) => {
          const Icon = item.icon;
          const active = settingsTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setSettingsTab(item.id)}
              aria-current={active ? 'page' : undefined}
              className="flex items-center gap-3 px-3 py-2.5 rounded-[12px] text-[13px] whitespace-nowrap cursor-pointer transition-colors"
              style={{
                backgroundColor: active ? 'var(--nav-active-bg)' : 'transparent',
                color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                fontWeight: active ? 600 : 500,
              }}
            >
              <span
                className="squircle-badge w-7 h-7 !rounded-[8px]"
                style={{ backgroundColor: item.badgeBg, color: item.badgeColor }}
              >
                <Icon size={14} strokeWidth={2} />
              </span>
              <span>{t.settings[item.labelKey]}</span>
            </button>
          );
        })}
      </nav>

      {/* Full-Width Fluid Right Content Pane (Zero max-w-3xl Void) */}
      <div className="flex-1 min-w-0 w-full space-y-5">
        {/* SECTION 1: EXCHANGE CONNECTION — Balanced 7 / 5 Bento */}
        {settingsTab === 'exchange' && (
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-stretch">
            {/* Left 7 cols: Binance API Key/Secret & Environment Config */}
            <section className="card p-5 lg:p-6 xl:col-span-7 flex flex-col justify-between gap-5">
              <div className="space-y-5">
                <div className="flex items-start justify-between gap-4">
                  <div className="flex items-center gap-3">
                    <div
                      className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0"
                      style={{ backgroundColor: 'var(--bg-subtle)' }}
                    >
                      <BinanceIcon size={24} />
                    </div>
                    <div>
                      <h2 className="text-[15px] font-semibold tracking-tight">
                        {t.settings.exchangeTitle}
                      </h2>
                      <p className="text-xs mt-0.5" style={{ color: 'var(--text-muted)' }}>
                        {t.settings.exchangeSubtitle}
                      </p>
                    </div>
                  </div>

                  <StatusBadge tone={credentials.configured ? 'success' : 'neutral'} dot>
                    {credentials.configured ? t.status.connected : t.status.unconfigured}
                  </StatusBadge>
                </div>

                {/* Environment Default */}
                <div className="space-y-2">
                  <label className="block text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                    {t.settings.envDefaultLabel}
                  </label>
                  <div className="segmented-track">
                    {(
                      [
                        { value: 'SANDBOX', label: t.envNames.SANDBOX },
                        { value: 'TESTNET', label: t.envNames.TESTNET },
                        { value: 'LIVE', label: t.envNames.LIVE },
                      ] as const
                    ).map((env) => {
                      const active = credEnv === env.value;
                      return (
                        <button
                          key={env.value}
                          type="button"
                          onClick={() => setCredEnv(env.value)}
                          className={`segmented-item px-4 py-1.5 text-xs cursor-pointer ${
                            active ? 'segmented-item-active' : ''
                          }`}
                          style={{
                            color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                          }}
                        >
                          {env.label}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* API Key & Secret */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div className="space-y-1.5">
                    <label
                      htmlFor="binance-api-key"
                      className="block text-xs font-medium"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      {t.settings.apiKeyLabel}
                    </label>
                    <input
                      id="binance-api-key"
                      type="password"
                      autoComplete="off"
                      value={apiKeyInput}
                      onChange={(e) => setApiKeyInput(e.target.value)}
                      placeholder={t.settings.apiKeyPlaceholder}
                      className="input-field font-mono-num w-full"
                    />
                    {credentials.api_key_masked && (
                      <p className="text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                        {t.settings.apiKeyConfiguredHint(credentials.api_key_masked)}
                      </p>
                    )}
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="binance-api-secret"
                      className="block text-xs font-medium"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      {t.settings.apiSecretLabel}
                    </label>
                    <input
                      id="binance-api-secret"
                      type="password"
                      autoComplete="off"
                      value={apiSecretInput}
                      onChange={(e) => setApiSecretInput(e.target.value)}
                      placeholder={t.settings.apiSecretPlaceholder}
                      className="input-field font-mono-num w-full"
                    />
                    {credentials.has_api_secret && (
                      <p className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {t.settings.apiSecretConfiguredHint}
                      </p>
                    )}
                  </div>
                </div>

                {/* Collapsible Network & Proxy Options */}
                <details
                  className="rounded-xl border group overflow-hidden"
                  style={{
                    backgroundColor: 'var(--bg-subtle)',
                    borderColor: 'var(--border-subtle)',
                  }}
                >
                  <summary className="px-4 py-2.5 flex items-center justify-between cursor-pointer select-none text-xs font-medium">
                    <span>{t.settings.networkAdvanced}</span>
                    <ChevronDown
                      size={15}
                      strokeWidth={1.75}
                      className="transition-transform group-open:rotate-180"
                      style={{ color: 'var(--text-muted)' }}
                    />
                  </summary>
                  <div
                    className="p-4 border-t space-y-4"
                    style={{
                      borderColor: 'var(--border-subtle)',
                      backgroundColor: 'var(--bg-surface)',
                    }}
                  >
                    <div className="space-y-1.5">
                      <label className="block text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                        {t.settings.proxyLabel}
                      </label>
                      <input
                        type="text"
                        value={proxyUrl}
                        onChange={(e) => setProxyUrl(e.target.value)}
                        placeholder={t.settings.proxyPlaceholder}
                        className="input-field font-mono-num w-full"
                      />
                    </div>
                    <div className="flex items-center justify-between gap-4">
                      <span className="text-xs">{t.settings.sbeLabel}</span>
                      <ToggleSwitch
                        size="sm"
                        checked={sbeEnabled}
                        onChange={setSbeEnabled}
                        ariaLabel={t.settings.sbeLabel}
                      />
                    </div>
                  </div>
                </details>

                {/* Active Environment Guide & Permission Requirements */}
                <div
                  className="surface-subtle p-4 border space-y-3"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 space-y-0.5">
                      <div className="text-xs font-semibold">
                        {credEnv === 'LIVE'
                          ? t.status.liveMode
                          : credEnv === 'TESTNET'
                            ? t.status.testnetMode
                            : t.overview.step1Title}
                      </div>
                      <p className="text-[11px] leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                        {credEnv === 'LIVE'
                          ? t.dialogs.liveDescription
                          : credEnv === 'TESTNET'
                            ? t.overview.step2Desc
                            : t.overview.step1Desc}
                      </p>
                    </div>
                    <StatusBadge
                      tone={credEnv === 'LIVE' ? 'danger' : credEnv === 'TESTNET' ? 'warning' : 'neutral'}
                    >
                      {t.envNames[credEnv]}
                    </StatusBadge>
                  </div>

                  <div
                    className="pt-2.5 border-t grid grid-cols-1 sm:grid-cols-3 gap-2 text-[11px]"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="flex items-center gap-1.5 min-w-0">
                      <CheckCircle2 size={13} className="shrink-0" style={{ color: 'var(--sem-green)' }} />
                      <span className="truncate" style={{ color: 'var(--text-secondary)' }}>
                        {t.settings.spotPerm}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5 min-w-0">
                      <CheckCircle2 size={13} className="shrink-0" style={{ color: 'var(--sem-green)' }} />
                      <span className="truncate" style={{ color: 'var(--text-secondary)' }}>
                        {t.settings.futuresPerm}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5 min-w-0">
                      <ShieldCheck size={13} className="shrink-0" style={{ color: 'var(--sem-green)' }} />
                      <span className="truncate" style={{ color: 'var(--text-secondary)' }}>
                        {t.settings.secNoWithdrawTitle}
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              {/* Action Buttons */}
              <div
                className="pt-4 border-t flex flex-wrap items-center gap-3"
                style={{ borderColor: 'var(--border-subtle)' }}
              >
                <button
                  type="button"
                  disabled={savingCreds}
                  onClick={() => void handleSaveCredentials()}
                  className="btn-primary inline-flex items-center gap-1.5 px-4 py-2 text-xs cursor-pointer"
                >
                  <Save size={13} strokeWidth={1.85} />
                  <span>{t.settings.saveCredentials}</span>
                </button>

                <button
                  type="button"
                  disabled={testingConn}
                  onClick={() => void handleTestConnection()}
                  className="btn-secondary inline-flex items-center gap-1.5 px-4 py-2 text-xs cursor-pointer"
                >
                  <Wifi size={13} strokeWidth={1.75} />
                  <span>
                    {testingConn ? t.settings.testingConnection : t.settings.testConnection}
                  </span>
                </button>
              </div>
            </section>

            {/* Right 5 cols: Live Connection Status, Security Checklist & Diagnostic Test Result */}
            <aside className="card p-5 lg:p-6 xl:col-span-5 flex flex-col justify-between gap-4">
              <div className="space-y-4">
                <div className="flex items-center justify-between gap-3">
                  <h3 className="text-sm font-semibold tracking-tight">
                    {t.settings.connStatusTitle}
                  </h3>
                  <StatusBadge tone={backendOnline ? 'success' : 'neutral'} dot>
                    {backendOnline ? t.nav.connected : t.nav.offline}
                  </StatusBadge>
                </div>

                {/* Live Connection Telemetry Grid */}
                <div className="grid grid-cols-2 gap-2.5">
                  <div className="surface-subtle p-3 space-y-0.5">
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.settings.diagMode}
                    </div>
                    <div className="text-xs font-semibold">
                      {t.envNames[credentials.environment]}
                    </div>
                  </div>

                  <div className="surface-subtle p-3 space-y-0.5">
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.settings.latencyLabel}
                    </div>
                    <div className="text-xs font-semibold font-mono-num">
                      {liveRttMs !== null ? `${formatNumber(liveRttMs, 0)} ms` : '—'}
                    </div>
                  </div>

                  <div className="surface-subtle p-3 space-y-0.5">
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.settings.spotPerm}
                    </div>
                    <div
                      className="text-xs font-semibold"
                      style={{ color: spotHealthy ? 'var(--sem-green)' : 'var(--text-secondary)' }}
                    >
                      {connResult
                        ? connResult.spot_ok
                          ? t.settings.okLabel
                          : t.settings.failLabel
                        : system.binance_spot_connected
                          ? t.status.connected
                          : t.status.unconfigured}
                    </div>
                  </div>

                  <div className="surface-subtle p-3 space-y-0.5">
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.settings.futuresPerm}
                    </div>
                    <div
                      className="text-xs font-semibold"
                      style={{ color: futuresHealthy ? 'var(--sem-green)' : 'var(--text-secondary)' }}
                    >
                      {connResult
                        ? connResult.futures_ok
                          ? t.settings.okLabel
                          : t.settings.failLabel
                        : system.binance_futures_connected
                          ? t.status.connected
                          : t.status.unconfigured}
                    </div>
                  </div>
                </div>

                {/* Security Checklist */}
                <div className="space-y-2">
                  <div className="text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>
                    {t.settings.securityChecklistTitle}
                  </div>
                  <div className="surface-subtle p-3 space-y-2.5">
                    <div className="flex items-start gap-2.5">
                      <Lock size={14} className="shrink-0 mt-0.5" style={{ color: 'var(--sem-green)' }} />
                      <div className="min-w-0">
                        <div className="text-xs font-medium">{t.settings.secEncryptTitle}</div>
                        <p className="text-[11px] mt-0.5 leading-snug" style={{ color: 'var(--text-muted)' }}>
                          {t.settings.secEncryptDesc}
                        </p>
                      </div>
                    </div>

                    <div
                      className="pt-2 border-t flex items-start gap-2.5"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      {connResult?.withdraw_permission_warning ? (
                        <ShieldAlert
                          size={14}
                          className="shrink-0 mt-0.5"
                          style={{ color: 'var(--sem-red)' }}
                        />
                      ) : (
                        <ShieldCheck
                          size={14}
                          className="shrink-0 mt-0.5"
                          style={{
                            color: connResult?.reachable ? 'var(--sem-green)' : 'var(--text-secondary)',
                          }}
                        />
                      )}
                      <div className="min-w-0">
                        <div className="text-xs font-medium">{t.settings.secNoWithdrawTitle}</div>
                        <p className="text-[11px] mt-0.5 leading-snug" style={{ color: 'var(--text-muted)' }}>
                          {t.settings.secNoWithdrawDesc}
                        </p>
                      </div>
                    </div>

                    <div
                      className="pt-2 border-t flex items-start gap-2.5"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <Globe
                        size={14}
                        className="shrink-0 mt-0.5"
                        style={{ color: 'var(--text-secondary)' }}
                      />
                      <div className="min-w-0">
                        <div className="text-xs font-medium">{t.settings.secIpWhitelistTitle}</div>
                        <p className="text-[11px] mt-0.5 leading-snug" style={{ color: 'var(--text-muted)' }}>
                          {t.settings.secIpWhitelistDesc}
                        </p>
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              {/* Diagnostic Test Result */}
              <div className="space-y-2.5">
                {connResult ? (
                  <>
                    {connResult.withdraw_permission_warning && (
                      <div
                        role="alert"
                        className="p-3 rounded-xl flex items-start gap-2.5"
                        style={{
                          backgroundColor: 'color-mix(in srgb, var(--sem-red) 12%, transparent)',
                          border: '1px solid var(--sem-red)',
                        }}
                      >
                        <ShieldAlert
                          size={16}
                          strokeWidth={2}
                          style={{ color: 'var(--sem-red)' }}
                          className="shrink-0 mt-0.5"
                        />
                        <div className="space-y-1">
                          <div className="text-xs font-bold" style={{ color: 'var(--sem-red)' }}>
                            {t.settings.withdrawWarningTitle}
                          </div>
                          <p className="text-[11px] leading-snug" style={{ color: 'var(--text-primary)' }}>
                            {t.settings.withdrawWarningDesc}
                          </p>
                        </div>
                      </div>
                    )}

                    <div
                      className="surface-subtle p-3 space-y-1.5 text-xs border"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="inline-flex items-center gap-2 font-semibold">
                          {connResult.reachable ? (
                            <CheckCircle2 size={14} style={{ color: 'var(--sem-green)' }} />
                          ) : (
                            <XCircle size={14} style={{ color: 'var(--sem-red)' }} />
                          )}
                          <span>
                            {connResult.reachable
                              ? t.settings.testReachable
                              : t.settings.testUnreachable}
                          </span>
                        </div>
                        {connResult.rtt_ms !== null && (
                          <span className="font-mono-num" style={{ color: 'var(--text-secondary)' }}>
                            {formatNumber(connResult.rtt_ms, 0)} ms
                          </span>
                        )}
                      </div>

                      {connResult.error && (
                        <p className="text-[11px]" style={{ color: 'var(--sem-red)' }}>
                          {connResult.error}
                        </p>
                      )}
                    </div>
                  </>
                ) : (
                  <div
                    className="surface-subtle p-3 flex items-start gap-2.5 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <Wifi size={15} className="shrink-0 mt-0.5" style={{ color: 'var(--text-muted)' }} />
                    <div className="min-w-0">
                      <div className="text-xs font-medium">{t.settings.diagReadyTitle}</div>
                      <p className="text-[11px] mt-0.5 leading-snug" style={{ color: 'var(--text-muted)' }}>
                        {t.settings.diagReadyDesc}
                      </p>
                    </div>
                  </div>
                )}
              </div>
            </aside>
          </div>
        )}

        {/* SECTION 2: RISK GUARDRAILS — Balanced 2-Col Guardrails + Right Emergency & Audit Card */}
        {settingsTab === 'risk' && (
          <div className="space-y-5">
            {system.risk_halted && (
              <div
                role="alert"
                className="p-4 rounded-2xl flex flex-wrap items-center justify-between gap-3"
                style={{
                  backgroundColor: 'color-mix(in srgb, var(--sem-red) 11%, transparent)',
                  border: '1px solid color-mix(in srgb, var(--sem-red) 40%, transparent)',
                }}
              >
                <div className="flex items-center gap-2.5">
                  <ShieldAlert size={18} style={{ color: 'var(--sem-red)' }} />
                  <div>
                    <div className="text-xs font-semibold" style={{ color: 'var(--sem-red)' }}>
                      {t.settings.riskHaltedBannerTitle}
                    </div>
                    {system.kill_switch_reason && (
                      <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                        {system.kill_switch_reason}
                      </p>
                    )}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={onRequestResumeRisk}
                  className="btn-primary px-3.5 py-1.5 text-xs cursor-pointer"
                >
                  {t.settings.riskHaltedBannerAction}
                </button>
              </div>
            )}

            <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-stretch">
              {/* Left 8 cols: 2-Column Grid of All 7 Risk Guardrails */}
              <section className="card p-6 xl:col-span-8 flex flex-col justify-between gap-5">
                <div className="space-y-5">
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div>
                      <h2 className="text-[15px] font-semibold tracking-tight">
                        {t.settings.riskTitle}
                      </h2>
                      <p className="text-xs mt-0.5" style={{ color: 'var(--text-muted)' }}>
                        {t.settings.riskSubtitle}
                      </p>
                    </div>

                    <div className="flex items-center gap-3 shrink-0">
                      <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                        {t.settings.riskMasterLabel}
                      </span>
                      <ToggleSwitch
                        checked={riskDraft.enabled}
                        onChange={(enabled) => setRiskDraft((prev) => ({ ...prev, enabled }))}
                        ariaLabel={t.settings.riskMasterLabel}
                      />
                    </div>
                  </div>

                  {/* All 7 Automatic Guardrails in a Crisp 2-Column Grid */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
                    {/* 1. Max Drawdown */}
                    <div
                      className="surface-subtle p-4 flex flex-col justify-between gap-3 border"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <div className="flex items-start justify-between gap-2.5">
                        <div className="min-w-0">
                          <div className="text-xs font-semibold">1. {t.settings.guard1Name}</div>
                          <p className="text-[11px] mt-0.5 leading-snug" style={{ color: 'var(--text-muted)' }}>
                            {t.settings.guard1Desc}
                          </p>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <input
                            type="number"
                            min={1}
                            max={50}
                            step={0.5}
                            value={riskDraft.max_drawdown_pct}
                            onChange={(e) =>
                              setRiskDraft((p) => ({ ...p, max_drawdown_pct: Number(e.target.value) }))
                            }
                            className="input-field font-mono-num w-20 text-right !py-1.5"
                          />
                          <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                            %
                          </span>
                        </div>
                      </div>
                      <div className="space-y-1.5">
                        <div className="h-1.5 rounded-full overflow-hidden" style={{ backgroundColor: 'var(--bg-hover)' }}>
                          <div
                            className="h-full rounded-full transition-all"
                            style={{ width: `${ddRatio}%`, backgroundColor: barTone(ddRatio) }}
                          />
                        </div>
                        <div className="flex justify-between text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                          <span>
                            {t.settings.currentUsage} {formatPct(riskUtilization.current_drawdown_pct, 2)}
                          </span>
                          <span>
                            {t.settings.limitLabel} {formatPct(riskDraft.max_drawdown_pct, 1)}
                          </span>
                        </div>
                      </div>
                    </div>

                    {/* 2. Daily Loss Limit */}
                    <div
                      className="surface-subtle p-4 flex flex-col justify-between gap-3 border"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <div className="flex items-start justify-between gap-2.5">
                        <div className="min-w-0">
                          <div className="text-xs font-semibold">2. {t.settings.guard2Name}</div>
                          <p className="text-[11px] mt-0.5 leading-snug" style={{ color: 'var(--text-muted)' }}>
                            {t.settings.guard2Desc}
                          </p>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <input
                            type="number"
                            min={50}
                            step={50}
                            value={riskDraft.daily_loss_limit_usdt}
                            onChange={(e) =>
                              setRiskDraft((p) => ({
                                ...p,
                                daily_loss_limit_usdt: Number(e.target.value),
                              }))
                            }
                            className="input-field font-mono-num w-24 text-right !py-1.5"
                          />
                          <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                            $
                          </span>
                        </div>
                      </div>
                      <div className="space-y-1.5">
                        <div className="h-1.5 rounded-full overflow-hidden" style={{ backgroundColor: 'var(--bg-hover)' }}>
                          <div
                            className="h-full rounded-full transition-all"
                            style={{
                              width: `${dailyLossRatio}%`,
                              backgroundColor: barTone(dailyLossRatio),
                            }}
                          />
                        </div>
                        <div className="flex justify-between text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                          <span>
                            {t.settings.currentUsage} {formatUsdt(riskUtilization.daily_loss_usdt, 2)}
                          </span>
                          <span>
                            {t.settings.limitLabel} {formatUsdt(riskDraft.daily_loss_limit_usdt, 0)}
                          </span>
                        </div>
                      </div>
                    </div>

                    {/* 3. Total Exposure */}
                    <div
                      className="surface-subtle p-4 flex flex-col justify-between gap-3 border"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <div className="flex items-start justify-between gap-2.5">
                        <div className="min-w-0">
                          <div className="text-xs font-semibold">3. {t.settings.guard3Name}</div>
                          <p className="text-[11px] mt-0.5 leading-snug" style={{ color: 'var(--text-muted)' }}>
                            {t.settings.guard3Desc}
                          </p>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <input
                            type="number"
                            min={500}
                            step={1000}
                            value={riskDraft.max_total_notional_usdt}
                            onChange={(e) =>
                              setRiskDraft((p) => ({
                                ...p,
                                max_total_notional_usdt: Number(e.target.value),
                              }))
                            }
                            className="input-field font-mono-num w-24 text-right !py-1.5"
                          />
                          <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                            $
                          </span>
                        </div>
                      </div>
                      <div className="space-y-1.5">
                        <div className="h-1.5 rounded-full overflow-hidden" style={{ backgroundColor: 'var(--bg-hover)' }}>
                          <div
                            className="h-full rounded-full transition-all"
                            style={{
                              width: `${notionalRatio}%`,
                              backgroundColor: barTone(notionalRatio),
                            }}
                          />
                        </div>
                        <div className="flex justify-between text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                          <span>
                            {t.settings.currentUsage} {formatUsdt(riskUtilization.total_notional_usdt, 0)}
                          </span>
                          <span>
                            {t.settings.limitLabel} {formatUsdt(riskDraft.max_total_notional_usdt, 0)}
                          </span>
                        </div>
                      </div>
                    </div>

                    {/* 4. Max Leverage */}
                    <div
                      className="surface-subtle p-4 flex flex-col justify-between gap-3 border"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <div className="flex items-start justify-between gap-2.5">
                        <div className="min-w-0">
                          <div className="text-xs font-semibold">4. {t.settings.guard4Name}</div>
                          <p className="text-[11px] mt-0.5 leading-snug" style={{ color: 'var(--text-muted)' }}>
                            {t.settings.guard4Desc}
                          </p>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <input
                            type="number"
                            min={1}
                            max={20}
                            step={0.5}
                            value={riskDraft.max_leverage}
                            onChange={(e) =>
                              setRiskDraft((p) => ({ ...p, max_leverage: Number(e.target.value) }))
                            }
                            className="input-field font-mono-num w-20 text-right !py-1.5"
                          />
                          <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                            x
                          </span>
                        </div>
                      </div>
                      <div className="space-y-1.5">
                        <div className="h-1.5 rounded-full overflow-hidden" style={{ backgroundColor: 'var(--bg-hover)' }}>
                          <div
                            className="h-full rounded-full transition-all"
                            style={{ width: `${levRatio}%`, backgroundColor: barTone(levRatio) }}
                          />
                        </div>
                        <div className="flex justify-between text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                          <span>
                            {t.settings.currentUsage} {formatNumber(riskUtilization.effective_leverage, 2)}x
                          </span>
                          <span>
                            {t.settings.limitLabel} {formatNumber(riskDraft.max_leverage, 1)}x
                          </span>
                        </div>
                      </div>
                    </div>

                    {/* 5. Min Margin Ratio */}
                    <div
                      className="surface-subtle p-4 flex flex-col justify-between gap-3 border"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <div className="flex items-start justify-between gap-2.5">
                        <div className="min-w-0">
                          <div className="text-xs font-semibold">5. {t.settings.guard5Name}</div>
                          <p className="text-[11px] mt-0.5 leading-snug" style={{ color: 'var(--text-muted)' }}>
                            {t.settings.guard5Desc}
                          </p>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <input
                            type="number"
                            min={5}
                            max={80}
                            step={1}
                            value={riskDraft.min_margin_ratio_pct}
                            onChange={(e) =>
                              setRiskDraft((p) => ({
                                ...p,
                                min_margin_ratio_pct: Number(e.target.value),
                              }))
                            }
                            className="input-field font-mono-num w-20 text-right !py-1.5"
                          />
                          <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                            %
                          </span>
                        </div>
                      </div>
                      <div className="space-y-1.5">
                        <div className="h-1.5 rounded-full overflow-hidden" style={{ backgroundColor: 'var(--bg-hover)' }}>
                          <div
                            className="h-full rounded-full transition-all"
                            style={{
                              width: `${marginRiskPct}%`,
                              backgroundColor: barTone(marginRiskPct),
                            }}
                          />
                        </div>
                        <div className="flex justify-between text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                          <span>
                            {t.settings.currentUsage} {formatPct(riskUtilization.margin_ratio_pct, 1)}
                          </span>
                          <span>
                            {t.settings.floorLabel} {formatPct(riskDraft.min_margin_ratio_pct, 1)}
                          </span>
                        </div>
                      </div>
                    </div>

                    {/* 6. Stale Quote / Disconnect Guard */}
                    <div
                      className="surface-subtle p-4 flex flex-col justify-between gap-3 border"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <div className="flex items-start justify-between gap-2.5">
                        <div className="min-w-0">
                          <div className="text-xs font-semibold">6. {t.settings.guard6Name}</div>
                          <p className="text-[11px] mt-0.5 leading-snug" style={{ color: 'var(--text-muted)' }}>
                            {t.settings.guard6Desc}
                          </p>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <input
                            type="number"
                            min={3}
                            max={300}
                            step={1}
                            value={riskDraft.stale_quote_secs}
                            onChange={(e) =>
                              setRiskDraft((p) => ({
                                ...p,
                                stale_quote_secs: Math.trunc(Number(e.target.value)),
                              }))
                            }
                            className="input-field font-mono-num w-20 text-right !py-1.5"
                          />
                          <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                            s
                          </span>
                        </div>
                      </div>
                      <div className="space-y-2">
                        <div className="h-1.5 rounded-full overflow-hidden" style={{ backgroundColor: 'var(--bg-hover)' }}>
                          <div
                            className="h-full rounded-full transition-all"
                            style={{ width: `${staleRatio}%`, backgroundColor: barTone(staleRatio) }}
                          />
                        </div>
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[11px] truncate" style={{ color: 'var(--text-secondary)' }}>
                            {t.settings.guard6AutoExit}
                          </span>
                          <ToggleSwitch
                            size="sm"
                            checked={riskDraft.auto_exit_on_disconnect}
                            onChange={(auto_exit_on_disconnect) =>
                              setRiskDraft((p) => ({ ...p, auto_exit_on_disconnect }))
                            }
                            ariaLabel={t.settings.guard6AutoExit}
                          />
                        </div>
                      </div>
                    </div>

                    {/* 7. Queue Pressure Guard (Full-width balanced bottom row) */}
                    <div
                      className="surface-subtle p-4 md:col-span-2 flex flex-col sm:flex-row sm:items-center justify-between gap-4 border"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      <div className="flex-1 min-w-0 space-y-2">
                        <div>
                          <div className="text-xs font-semibold">7. {t.settings.guard7Name}</div>
                          <p className="text-[11px] mt-0.5" style={{ color: 'var(--text-muted)' }}>
                            {t.settings.guard7Desc}
                          </p>
                        </div>
                        <div className="h-1.5 rounded-full overflow-hidden" style={{ backgroundColor: 'var(--bg-hover)' }}>
                          <div
                            className="h-full rounded-full transition-all"
                            style={{ width: `${queueRatio}%`, backgroundColor: barTone(queueRatio) }}
                          />
                        </div>
                        <div className="flex justify-between text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                          <span>
                            {t.settings.currentUsage} {riskUtilization.queue_warnings}
                          </span>
                          <span>
                            {t.settings.limitLabel} {riskDraft.max_queue_warnings_before_halt}
                          </span>
                        </div>
                      </div>

                      <input
                        type="number"
                        min={1}
                        max={100}
                        step={1}
                        value={riskDraft.max_queue_warnings_before_halt}
                        onChange={(e) =>
                          setRiskDraft((p) => ({
                            ...p,
                            max_queue_warnings_before_halt: Math.trunc(Number(e.target.value)),
                          }))
                        }
                        className="input-field font-mono-num w-24 text-right shrink-0"
                      />
                    </div>
                  </div>
                </div>

                {/* Footer Save Bar */}
                <div
                  className="pt-4 border-t flex flex-wrap items-center justify-between gap-3"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <p className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                    {t.settings.riskMasterDesc}
                  </p>
                  <button
                    type="button"
                    disabled={savingRisk}
                    onClick={() => void handleSaveRisk()}
                    className="btn-primary inline-flex items-center gap-1.5 px-4 py-2 text-xs cursor-pointer shrink-0"
                  >
                    <Save size={13} strokeWidth={1.85} />
                    <span>{t.settings.saveRisk}</span>
                  </button>
                </div>
              </section>

              {/* Right 4 cols: Portfolio Guard Status, Emergency Control & Risk Event Audit */}
              <aside className="card p-6 xl:col-span-4 flex flex-col justify-between gap-5">
                <div className="space-y-4">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold tracking-tight">
                      {t.settings.riskStatusTitle}
                    </h3>
                    <StatusBadge
                      tone={system.risk_halted ? 'danger' : riskDraft.enabled ? 'success' : 'warning'}
                      dot
                    >
                      {system.risk_halted
                        ? t.status.halted
                        : riskDraft.enabled
                          ? t.overview.riskShieldActive
                          : t.status.stopped}
                    </StatusBadge>
                  </div>

                  {/* Live Utilization Compact Matrix */}
                  <div className="grid grid-cols-2 gap-2.5">
                    <div className="surface-subtle p-3 space-y-0.5">
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {t.overview.maxDrawdown}
                      </div>
                      <div className="text-xs font-semibold font-mono-num">
                        {formatPct(riskUtilization.current_drawdown_pct, 2)} /{' '}
                        {formatPct(riskDraft.max_drawdown_pct, 1)}
                      </div>
                    </div>
                    <div className="surface-subtle p-3 space-y-0.5">
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {t.overview.marginHealth}
                      </div>
                      <div className="text-xs font-semibold font-mono-num">
                        {formatPct(riskUtilization.margin_ratio_pct, 1)}
                      </div>
                    </div>
                    <div className="surface-subtle p-3 space-y-0.5">
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {t.settings.guard4Name}
                      </div>
                      <div className="text-xs font-semibold font-mono-num">
                        {formatNumber(riskUtilization.effective_leverage, 2)}x /{' '}
                        {formatNumber(riskDraft.max_leverage, 1)}x
                      </div>
                    </div>
                    <div className="surface-subtle p-3 space-y-0.5">
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {t.settings.guard2Name.replace(/\s*\(USDT\)/, '')}
                      </div>
                      <div className="text-xs font-semibold font-mono-num">
                        {formatUsdt(riskUtilization.daily_loss_usdt, 0)} /{' '}
                        {formatUsdt(riskDraft.daily_loss_limit_usdt, 0)}
                      </div>
                    </div>
                  </div>

                  {/* Emergency Kill Switch */}
                  <button
                    type="button"
                    onClick={onRequestKillSwitch}
                    className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-full text-xs font-semibold cursor-pointer transition-colors hover:bg-[color-mix(in_srgb,var(--sem-red)_14%,transparent)]"
                    style={{
                      color: 'var(--sem-red)',
                      backgroundColor: 'color-mix(in srgb, var(--sem-red) 8%, transparent)',
                      border: '1px solid color-mix(in srgb, var(--sem-red) 32%, transparent)',
                    }}
                  >
                    <OctagonAlert size={14} strokeWidth={1.85} />
                    <span>{t.settings.emergencyKillBtn}</span>
                  </button>
                </div>

                {/* Risk Event Audit Log */}
                <div
                  className="pt-4 border-t flex-1 flex flex-col min-h-[200px]"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <div className="flex items-center justify-between mb-3">
                    <h4 className="text-xs font-semibold">{t.settings.riskEventsTitle}</h4>
                    <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-muted)' }}>
                      {riskEvents.length}
                    </span>
                  </div>

                  {riskEvents.length === 0 ? (
                    <div className="flex-1 flex items-center justify-center">
                      <EmptyState
                        icon={<ShieldCheck size={18} strokeWidth={1.75} />}
                        title={t.settings.riskEventsEmpty}
                      />
                    </div>
                  ) : (
                    <div
                      className="divide-y overflow-y-auto max-h-[320px] pr-1"
                      style={{ borderColor: 'var(--border-subtle)' }}
                    >
                      {riskEvents.slice(0, 20).map((ev) => (
                        <div key={ev.event_id} className="py-2.5 space-y-1 text-xs">
                          <div className="flex items-center justify-between gap-2">
                            <StatusBadge
                              tone={
                                ev.severity === 'CRITICAL'
                                  ? 'danger'
                                  : ev.severity === 'WARN'
                                    ? 'warning'
                                    : 'neutral'
                              }
                            >
                              {ev.rule}
                            </StatusBadge>
                            <span
                              className="font-mono-num text-[11px]"
                              style={{ color: 'var(--text-muted)' }}
                            >
                              {formatNsTimestamp(ev.ts_iso, 'ms')}
                            </span>
                          </div>
                          <p className="text-[11px] leading-snug" style={{ color: 'var(--text-secondary)' }}>
                            {ev.message}
                          </p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </aside>
            </div>
          </div>
        )}

        {/* SECTION 3: NOTIFICATIONS — Balanced 8 / 4 Bento */}
        {settingsTab === 'notifications' && (
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-stretch">
            {/* Left 8 cols: 2-Column Channel Grid */}
            <section className="card p-6 xl:col-span-8 flex flex-col justify-between gap-5">
              <div className="space-y-5">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div>
                    <h2 className="text-[15px] font-semibold tracking-tight">
                      {t.settings.notifTitle}
                    </h2>
                    <p className="text-xs mt-0.5" style={{ color: 'var(--text-muted)' }}>
                      {t.settings.notifSubtitle}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-4">
                    <div className="flex items-center gap-2.5">
                      <ToggleSwitch
                        checked={alertDraft.enabled}
                        onChange={(enabled) => setAlertDraft((p) => ({ ...p, enabled }))}
                        ariaLabel={t.settings.notifMasterLabel}
                      />
                      <span className="text-xs font-medium">{t.settings.notifMasterLabel}</span>
                    </div>

                    <div className="flex items-center gap-2 text-xs">
                      <label style={{ color: 'var(--text-secondary)' }}>
                        {t.settings.cooldownLabel}
                      </label>
                      <input
                        type="number"
                        min={0}
                        max={86400}
                        value={alertDraft.cooldown_secs}
                        onChange={(e) =>
                          setAlertDraft((p) => ({ ...p, cooldown_secs: Number(e.target.value) }))
                        }
                        className="input-field font-mono-num w-20 text-right"
                      />
                    </div>
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {/* Telegram */}
                  <div
                    className="surface-subtle p-4 space-y-3 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold">{t.settings.telegramTitle}</span>
                      <ToggleSwitch
                        size="sm"
                        checked={alertDraft.telegram_enabled}
                        onChange={(telegram_enabled) =>
                          setAlertDraft((p) => ({ ...p, telegram_enabled }))
                        }
                        ariaLabel={t.settings.telegramTitle}
                      />
                    </div>
                    <div className="space-y-2.5">
                      <input
                        type="password"
                        value={tgTokenInput}
                        onChange={(e) => setTgTokenInput(e.target.value)}
                        placeholder={
                          alertDraft.telegram_bot_token_masked || t.settings.telegramTokenPlaceholder
                        }
                        aria-label={t.settings.telegramToken}
                        className="input-field font-mono-num w-full"
                      />
                      <input
                        type="text"
                        value={alertDraft.telegram_chat_id}
                        onChange={(e) =>
                          setAlertDraft((p) => ({ ...p, telegram_chat_id: e.target.value }))
                        }
                        placeholder={t.settings.telegramChatId}
                        aria-label={t.settings.telegramChatId}
                        className="input-field font-mono-num w-full"
                      />
                    </div>
                  </div>

                  {/* Feishu */}
                  <div
                    className="surface-subtle p-4 space-y-3 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold">{t.settings.feishuTitle}</span>
                      <ToggleSwitch
                        size="sm"
                        checked={alertDraft.feishu_enabled}
                        onChange={(feishu_enabled) =>
                          setAlertDraft((p) => ({ ...p, feishu_enabled }))
                        }
                        ariaLabel={t.settings.feishuTitle}
                      />
                    </div>
                    <div className="space-y-2.5">
                      <input
                        type="url"
                        value={alertDraft.feishu_webhook_url}
                        onChange={(e) =>
                          setAlertDraft((p) => ({ ...p, feishu_webhook_url: e.target.value }))
                        }
                        placeholder={t.settings.feishuWebhook}
                        aria-label={t.settings.feishuWebhook}
                        className="input-field w-full"
                      />
                      <input
                        type="password"
                        value={feishuSecretInput}
                        onChange={(e) => setFeishuSecretInput(e.target.value)}
                        placeholder={t.settings.feishuSecret}
                        aria-label={t.settings.feishuSecret}
                        className="input-field w-full"
                      />
                    </div>
                  </div>

                  {/* Custom Webhook */}
                  <div
                    className="surface-subtle p-4 md:col-span-2 space-y-3 border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold">{t.settings.webhookTitle}</span>
                      <ToggleSwitch
                        size="sm"
                        checked={alertDraft.webhook_enabled}
                        onChange={(webhook_enabled) =>
                          setAlertDraft((p) => ({ ...p, webhook_enabled }))
                        }
                        ariaLabel={t.settings.webhookTitle}
                      />
                    </div>
                    <input
                      type="url"
                      value={alertDraft.webhook_url}
                      onChange={(e) =>
                        setAlertDraft((p) => ({ ...p, webhook_url: e.target.value }))
                      }
                      placeholder={t.settings.webhookUrl}
                      aria-label={t.settings.webhookUrl}
                      className="input-field w-full"
                    />
                  </div>
                </div>
              </div>

              <div
                className="pt-4 border-t flex flex-wrap items-center gap-3"
                style={{ borderColor: 'var(--border-subtle)' }}
              >
                <button
                  type="button"
                  disabled={savingAlerts}
                  onClick={() => void handleSaveAlerts()}
                  className="btn-primary inline-flex items-center gap-1.5 px-4 py-2 text-xs cursor-pointer"
                >
                  <Save size={13} strokeWidth={1.85} />
                  <span>{t.settings.saveNotif}</span>
                </button>

                <button
                  type="button"
                  disabled={testingAlerts}
                  onClick={() => void handleTestAlerts()}
                  className="btn-secondary inline-flex items-center gap-1.5 px-4 py-2 text-xs cursor-pointer"
                >
                  <Send size={13} strokeWidth={1.75} />
                  <span>
                    {testingAlerts ? t.settings.sendingTest : t.settings.sendTestNotif}
                  </span>
                </button>
              </div>
            </section>

            {/* Right 4 cols: Channel Delivery Status & Alert Trigger Rules */}
            <aside className="card p-6 xl:col-span-4 flex flex-col justify-between gap-5">
              <div className="space-y-5">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold tracking-tight">
                    {t.settings.notifStatusTitle}
                  </h3>
                  <StatusBadge
                    tone={alertDraft.enabled && activeChannelCount > 0 ? 'success' : 'neutral'}
                    dot
                  >
                    {t.settings.notifActiveCount(activeChannelCount)}
                  </StatusBadge>
                </div>

                {/* Channels Matrix */}
                <div className="surface-subtle p-3.5 divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
                  {[
                    { name: t.settings.telegramTitle, active: alertDraft.telegram_enabled },
                    { name: t.settings.feishuTitle, active: alertDraft.feishu_enabled },
                    { name: t.settings.webhookTitle, active: alertDraft.webhook_enabled },
                  ].map((ch) => (
                    <div
                      key={ch.name}
                      className="py-2.5 first:pt-0 last:pb-0 flex items-center justify-between text-xs"
                    >
                      <span className="font-medium">{ch.name}</span>
                      <StatusBadge tone={ch.active ? 'success' : 'neutral'}>
                        {ch.active ? t.settings.notifConfigured : t.settings.notifDisabled}
                      </StatusBadge>
                    </div>
                  ))}
                </div>

                {/* Trigger Rules */}
                <div className="space-y-2.5">
                  {[
                    t.settings.notifRuleRisk,
                    t.settings.notifRuleDisconnect,
                    t.settings.notifRuleFills,
                  ].map((rule) => (
                    <div key={rule} className="flex items-start gap-2 text-xs">
                      <CheckCircle2
                        size={14}
                        className="shrink-0 mt-0.5"
                        style={{ color: alertDraft.enabled ? 'var(--sem-green)' : 'var(--text-muted)' }}
                      />
                      <span style={{ color: 'var(--text-secondary)' }}>{rule}</span>
                    </div>
                  ))}
                </div>
              </div>

              <div
                className="surface-subtle p-3.5 flex items-center justify-between text-xs border"
                style={{ borderColor: 'var(--border-subtle)' }}
              >
                <span style={{ color: 'var(--text-muted)' }}>{t.settings.cooldownLabel}</span>
                <span className="font-mono-num font-semibold">{alertDraft.cooldown_secs}s</span>
              </div>
            </aside>
          </div>
        )}

        {/* SECTION 4: GENERAL & SERVICE HEALTH — Balanced 5 / 7 Bento */}
        {settingsTab === 'general' && (
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-stretch">
            {/* Left 5 cols: Appearance / Language / PnL Preferences */}
            <section className="card p-6 xl:col-span-5 flex flex-col justify-between gap-5">
              <div className="space-y-5">
                <div>
                  <h2 className="text-[15px] font-semibold tracking-tight">
                    {t.settings.generalTitle}
                  </h2>
                  <p className="text-xs mt-0.5" style={{ color: 'var(--text-muted)' }}>
                    {t.settings.generalSubtitle}
                  </p>
                </div>

                <div className="divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
                  {/* Language */}
                  <div className="py-4 flex items-center justify-between gap-4">
                    <span className="text-xs font-medium">{t.settings.languageLabel}</span>
                    <div className="segmented-track">
                      {(
                        [
                          { id: 'zh', label: '中文' },
                          { id: 'en', label: 'English' },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => setLocale(opt.id)}
                          className={`segmented-item px-3.5 py-1.5 text-xs cursor-pointer ${
                            locale === opt.id ? 'segmented-item-active' : ''
                          }`}
                          style={{
                            color: locale === opt.id ? 'var(--text-primary)' : 'var(--text-muted)',
                          }}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* Theme */}
                  <div className="py-4 flex items-center justify-between gap-4">
                    <span className="text-xs font-medium">{t.settings.themeLabel}</span>
                    <div className="segmented-track">
                      {(
                        [
                          { id: 'dark', label: t.settings.themeDark },
                          { id: 'light', label: t.settings.themeLight },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => setTheme(opt.id)}
                          className={`segmented-item px-3.5 py-1.5 text-xs cursor-pointer ${
                            theme === opt.id ? 'segmented-item-active' : ''
                          }`}
                          style={{
                            color: theme === opt.id ? 'var(--text-primary)' : 'var(--text-muted)',
                          }}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* PnL Color Scheme */}
                  <div className="py-4 flex items-center justify-between gap-4">
                    <span className="text-xs font-medium">{t.settings.pnlColorLabel}</span>
                    <div className="segmented-track">
                      {(
                        [
                          { id: 'intl', label: t.settings.pnlIntl },
                          { id: 'cn', label: t.settings.pnlCn },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => setPnlMode(opt.id)}
                          className={`segmented-item px-3.5 py-1.5 text-xs cursor-pointer ${
                            pnlMode === opt.id ? 'segmented-item-active' : ''
                          }`}
                          style={{
                            color: pnlMode === opt.id ? 'var(--text-primary)' : 'var(--text-muted)',
                          }}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              </div>

              {/* Compact Runtime Build Summary */}
              <div
                className="surface-subtle p-3.5 flex items-center justify-between gap-3 text-xs border"
                style={{ borderColor: 'var(--border-subtle)' }}
              >
                <span style={{ color: 'var(--text-muted)' }}>{t.settings.coreVersionLabel}</span>
                <span className="font-mono-num font-medium">
                  NautilusTrader {system.nautilus_version}
                </span>
              </div>
            </section>

            {/* Right 7 cols: Service Health & Expandable System Logs */}
            <section className="card p-6 xl:col-span-7 flex flex-col justify-between gap-5">
              <div className="space-y-5">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <h3 className="text-[15px] font-semibold tracking-tight">
                      {t.settings.serviceHealthTitle}
                    </h3>
                    <p className="text-xs mt-0.5" style={{ color: 'var(--text-muted)' }}>
                      {t.settings.diagnosticsSubtitle}
                    </p>
                  </div>

                  <StatusBadge tone={backendOnline ? 'success' : 'neutral'} dot>
                    {backendOnline ? t.nav.connected : t.nav.offline}
                  </StatusBadge>
                </div>

                {/* 4-Metric Service Health Strip */}
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                  <div className="surface-subtle p-3.5 space-y-1">
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.settings.diagBackend}
                    </div>
                    <div className="text-xs font-semibold">
                      {backendOnline ? t.nav.connected : t.nav.offline}
                    </div>
                  </div>

                  <div className="surface-subtle p-3.5 space-y-1">
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.settings.engineStateLabel}
                    </div>
                    <div className="text-xs font-semibold">{engineStateLabel}</div>
                  </div>

                  <div className="surface-subtle p-3.5 space-y-1">
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.settings.activeStrategiesLabel}
                    </div>
                    <div className="text-xs font-semibold font-mono-num">
                      {system.active_strategies}
                    </div>
                  </div>

                  <div className="surface-subtle p-3.5 space-y-1">
                    <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {t.settings.diagUptime}
                    </div>
                    <div className="text-xs font-semibold font-mono-num">
                      {formatUptime(system.uptime_secs)}
                    </div>
                  </div>
                </div>

                {/* Exchange Feed Status Row */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
                  <div
                    className="surface-subtle px-3.5 py-2.5 flex items-center justify-between border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <span style={{ color: 'var(--text-muted)' }}>{t.settings.diagMode}</span>
                    <span className="font-medium">{t.envNames[system.environment]}</span>
                  </div>
                  <div
                    className="surface-subtle px-3.5 py-2.5 flex items-center justify-between border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <span style={{ color: 'var(--text-muted)' }}>{t.settings.spotPerm}</span>
                    <span
                      className="font-medium"
                      style={{
                        color: system.binance_spot_connected
                          ? 'var(--sem-green)'
                          : 'var(--text-secondary)',
                      }}
                    >
                      {system.binance_spot_connected ? t.status.connected : t.status.unconfigured}
                    </span>
                  </div>
                  <div
                    className="surface-subtle px-3.5 py-2.5 flex items-center justify-between border"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <span style={{ color: 'var(--text-muted)' }}>{t.settings.futuresPerm}</span>
                    <span
                      className="font-medium"
                      style={{
                        color: system.binance_futures_connected
                          ? 'var(--sem-green)'
                          : 'var(--text-secondary)',
                      }}
                    >
                      {system.binance_futures_connected
                        ? t.status.connected
                        : t.status.unconfigured}
                    </span>
                  </div>
                </div>
              </div>

              {/* Expandable System Logs Accordion */}
              <details
                className="rounded-xl border overflow-hidden group"
                style={{
                  backgroundColor: 'var(--bg-subtle)',
                  borderColor: 'var(--border-subtle)',
                }}
                onToggle={(e) => {
                  if ((e.currentTarget as HTMLDetailsElement).open) {
                    void handleLoadLogs();
                  }
                }}
              >
                <summary className="px-4 py-3 flex items-center justify-between cursor-pointer select-none">
                  <div className="flex items-center gap-2 text-xs font-semibold">
                    <Activity size={14} style={{ color: 'var(--text-secondary)' }} />
                    <span>{t.settings.expandLogsLabel}</span>
                    <span
                      className="font-mono-num text-[11px] font-normal px-2 py-0.5 rounded-full"
                      style={{
                        backgroundColor: 'var(--bg-hover)',
                        color: 'var(--text-muted)',
                      }}
                    >
                      {logs.length}
                    </span>
                  </div>
                  <ChevronDown
                    size={15}
                    strokeWidth={1.75}
                    className="transition-transform group-open:rotate-180"
                    style={{ color: 'var(--text-muted)' }}
                  />
                </summary>

                <div
                  className="p-4 border-t space-y-3"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface)',
                  }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <select
                      value={logLevel}
                      onChange={(e) => {
                        setLogLevel(e.target.value);
                        void handleLoadLogs(e.target.value);
                      }}
                      className="input-field text-xs"
                      style={{ backgroundColor: 'var(--bg-input)' }}
                    >
                      <option value="ALL">{t.settings.logFilterAll}</option>
                      <option value="INFO">INFO</option>
                      <option value="WARN">WARN</option>
                      <option value="ERROR">ERROR</option>
                    </select>

                    <button
                      type="button"
                      onClick={() => void handleLoadLogs()}
                      className="w-9 h-9 rounded-lg flex items-center justify-center cursor-pointer hover:bg-[var(--bg-hover)]"
                      style={{
                        border: '1px solid var(--border-default)',
                        color: 'var(--text-secondary)',
                      }}
                    >
                      <RefreshCw size={13} className={loadingLogs ? 'animate-spin' : ''} />
                    </button>
                  </div>

                  <div
                    className="rounded-lg border max-h-60 overflow-y-auto font-code text-[11px] divide-y"
                    style={{
                      backgroundColor: 'var(--bg-canvas)',
                      borderColor: 'var(--border-subtle)',
                    }}
                  >
                    {logs.length === 0 ? (
                      <div className="p-4 text-center font-sans" style={{ color: 'var(--text-muted)' }}>
                        {t.settings.noLogs}
                      </div>
                    ) : (
                      logs.map((entry) => (
                        <div key={entry.log_id} className="px-3 py-2 flex items-start gap-2.5">
                          <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>
                            {formatNsTimestamp(entry.ts_iso, 'ms')}
                          </span>
                          <span
                            className="shrink-0 font-semibold w-11"
                            style={{
                              color:
                                entry.level === 'ERROR'
                                  ? 'var(--sem-red)'
                                  : entry.level === 'WARN'
                                    ? 'var(--sem-amber)'
                                    : 'var(--text-secondary)',
                            }}
                          >
                            {entry.level}
                          </span>
                          <span className="break-all" style={{ color: 'var(--text-primary)' }}>
                            {entry.message}
                          </span>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </details>
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
