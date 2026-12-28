import { useEffect, useState } from 'react';
import { AppShell } from '@/components/layout/AppShell';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { useI18n } from '@/i18n';
import { studioApi } from '@/lib/api';
import { TelemetryWsClient } from '@/lib/ws';
import { ActivityPage } from '@/pages/ActivityPage';
import { MarketsPage } from '@/pages/MarketsPage';
import { OverviewPage } from '@/pages/OverviewPage';
import { SettingsPage } from '@/pages/SettingsPage';
import { StrategiesPage } from '@/pages/StrategiesPage';
import { applyDomPreferences, useStudioStore } from '@/store/useStudioStore';
import type { TradingEnvironment } from '@/types/api';

export function App() {
  const activeRoute = useStudioStore((s) => s.activeRoute);
  const theme = useStudioStore((s) => s.theme);
  const pnlMode = useStudioStore((s) => s.pnlMode);
  const locale = useStudioStore((s) => s.locale);
  const system = useStudioStore((s) => s.system);
  const bootstrapFromApi = useStudioStore((s) => s.bootstrapFromApi);
  const applyTelemetryFrame = useStudioStore((s) => s.applyTelemetryFrame);
  const setWsState = useStudioStore((s) => s.setWsState);
  const pushToast = useStudioStore((s) => s.pushToast);
  const { t } = useI18n();

  const [killDialogOpen, setKillDialogOpen] = useState(false);
  const [liveConfirmEnv, setLiveConfirmEnv] = useState<TradingEnvironment | null>(null);
  const [stopConfirmOpen, setStopConfirmOpen] = useState(false);
  const [resumeDialogOpen, setResumeDialogOpen] = useState(false);
  const [engineBusy, setEngineBusy] = useState(false);

  // Sync theme, PnL colors, html[lang], and localized document.title
  useEffect(() => {
    applyDomPreferences(theme, pnlMode, locale);
  }, [theme, pnlMode, locale]);

  // Initial REST snapshot + auto-reconnecting /ws/telemetry client
  useEffect(() => {
    void bootstrapFromApi();
    const wsClient = new TelemetryWsClient(applyTelemetryFrame, setWsState);
    wsClient.connect();
    return () => {
      wsClient.disconnect();
    };
  }, [bootstrapFromApi, applyTelemetryFrame, setWsState]);

  /**
   * Switches selected trading environment via POST /api/v1/system/environment
   * WITHOUT ever auto-starting the trading engine.
   */
  const handleSelectEnvironment = async (env: TradingEnvironment) => {
    const current = system.environment === 'DEMO' ? 'SANDBOX' : system.environment;
    if (env === current) return;

    if (system.engine_state === 'RUNNING' || system.engine_state === 'STARTING') {
      pushToast('warn', t.topbar.stopBeforeSwitchEnv);
      return;
    }

    setEngineBusy(true);
    try {
      const updatedStatus = await studioApi.setEnvironment(env);
      useStudioStore.setState((s) => ({
        system: { ...s.system, ...updatedStatus },
        backendOnline: true,
      }));
      pushToast('info', t.topbar.envSwitched(t.envNames[env]));
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setEngineBusy(false);
    }
  };

  const executeStartEngine = async (env: TradingEnvironment, confirmLive = false) => {
    setEngineBusy(true);
    try {
      await studioApi.startEngine({
        environment: env,
        symbols: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT'],
        confirm_live: confirmLive,
      });
      pushToast('success', t.toasts.engineStarted(t.envNames[env]));
      await bootstrapFromApi();
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setEngineBusy(false);
    }
  };

  const handleRequestStartEngine = (env: TradingEnvironment) => {
    if (env === 'LIVE') {
      setLiveConfirmEnv('LIVE');
      return;
    }
    void executeStartEngine(env, false);
  };

  const handleKillSwitch = async ({
    phrase,
    checkboxChecked,
  }: {
    phrase: string;
    checkboxChecked: boolean;
  }) => {
    setEngineBusy(true);
    try {
      await studioApi.triggerKillSwitch({
        confirm_phrase: phrase,
        reason: 'Operator triggered emergency kill switch',
        market_exit_all: checkboxChecked,
      });
      setKillDialogOpen(false);
      pushToast('warn', t.toasts.killExecuted);
      await bootstrapFromApi();
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setEngineBusy(false);
    }
  };

  const handleStopEngine = async ({ checkboxChecked }: { checkboxChecked: boolean }) => {
    setEngineBusy(true);
    try {
      await studioApi.stopEngine(checkboxChecked);
      setStopConfirmOpen(false);
      pushToast('info', t.toasts.engineStopped);
      await bootstrapFromApi();
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setEngineBusy(false);
    }
  };

  const handleResumeRisk = async ({ phrase }: { phrase: string }) => {
    setEngineBusy(true);
    try {
      await studioApi.resumeRisk(phrase);
      setResumeDialogOpen(false);
      pushToast('success', t.toasts.riskResumed);
      await bootstrapFromApi();
    } catch (err) {
      pushToast('error', t.toasts.actionFailed(err instanceof Error ? err.message : String(err)));
    } finally {
      setEngineBusy(false);
    }
  };

  return (
    <>
      <AppShell
        onSelectEnvironment={(env) => void handleSelectEnvironment(env)}
        onRequestStartEngine={handleRequestStartEngine}
        onRequestStopEngine={() => setStopConfirmOpen(true)}
        onRequestResumeRisk={() => setResumeDialogOpen(true)}
        onRequestKillSwitch={() => setKillDialogOpen(true)}
        engineBusy={engineBusy}
      >
        {activeRoute === 'overview' && (
          <OverviewPage
            onRequestStartEngine={handleRequestStartEngine}
            onRequestStopEngine={() => setStopConfirmOpen(true)}
            onRequestResumeRisk={() => setResumeDialogOpen(true)}
            onRequestKillSwitch={() => setKillDialogOpen(true)}
            engineBusy={engineBusy}
          />
        )}
        {activeRoute === 'markets' && <MarketsPage />}
        {activeRoute === 'strategies' && <StrategiesPage />}
        {activeRoute === 'activity' && <ActivityPage />}
        {activeRoute === 'settings' && (
          <SettingsPage
            onRequestKillSwitch={() => setKillDialogOpen(true)}
            onRequestResumeRisk={() => setResumeDialogOpen(true)}
          />
        )}
      </AppShell>

      {/* Native <dialog> 1: Emergency Kill Switch */}
      <ConfirmDialog
        open={killDialogOpen}
        tone="danger"
        title={t.dialogs.killTitle}
        description={t.dialogs.killDescription}
        confirmLabel={t.dialogs.killConfirm}
        requiredPhrase="KILL"
        phraseHint={t.dialogs.killPhraseHint}
        extraCheckboxLabel={t.dialogs.killExitCheckbox}
        extraCheckboxDefault={true}
        busy={engineBusy}
        onCancel={() => setKillDialogOpen(false)}
        onConfirm={handleKillSwitch}
      />

      {/* Native <dialog> 2: LIVE Real-Capital Confirmation */}
      <ConfirmDialog
        open={liveConfirmEnv !== null}
        tone="danger"
        title={t.dialogs.liveTitle}
        description={t.dialogs.liveDescription}
        confirmLabel={t.dialogs.liveConfirm}
        requiredPhrase="LIVE"
        phraseHint={t.dialogs.livePhraseHint}
        busy={engineBusy}
        onCancel={() => setLiveConfirmEnv(null)}
        onConfirm={async () => {
          const target = liveConfirmEnv ?? 'LIVE';
          setLiveConfirmEnv(null);
          await executeStartEngine(target, true);
        }}
      />

      {/* Native <dialog> 3: Graceful Stop */}
      <ConfirmDialog
        open={stopConfirmOpen}
        tone="warning"
        title={t.dialogs.stopTitle}
        description={t.dialogs.stopDescription}
        confirmLabel={t.dialogs.stopConfirm}
        extraCheckboxLabel={t.dialogs.stopExitCheckbox}
        extraCheckboxDefault={false}
        busy={engineBusy}
        onCancel={() => setStopConfirmOpen(false)}
        onConfirm={handleStopEngine}
      />

      {/* Native <dialog> 4: Resume Risk Protection */}
      <ConfirmDialog
        open={resumeDialogOpen}
        tone="info"
        title={t.dialogs.resumeTitle}
        description={t.dialogs.resumeDescription}
        confirmLabel={t.dialogs.resumeConfirm}
        requiredPhrase="RESUME"
        phraseHint={t.dialogs.resumePhraseHint}
        busy={engineBusy}
        onCancel={() => setResumeDialogOpen(false)}
        onConfirm={handleResumeRisk}
      />
    </>
  );
}

export default App;
