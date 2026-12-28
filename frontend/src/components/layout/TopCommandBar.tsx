import { Menu, Moon, OctagonAlert, Play, ShieldCheck, Square, Sun } from 'lucide-react';
import { useI18n } from '@/i18n';
import { useStudioStore } from '@/store/useStudioStore';
import type { TradingEnvironment } from '@/types/api';

interface TopCommandBarProps {
  onOpenMobileMenu: () => void;
  onSelectEnvironment: (env: TradingEnvironment) => void;
  onRequestStartEngine: (env: TradingEnvironment) => void;
  onRequestStopEngine: () => void;
  onRequestResumeRisk: () => void;
  onRequestKillSwitch: () => void;
  engineBusy: boolean;
}

const ENV_OPTIONS: { value: TradingEnvironment; key: 'envSandbox' | 'envTestnet' | 'envLive' }[] = [
  { value: 'SANDBOX', key: 'envSandbox' },
  { value: 'TESTNET', key: 'envTestnet' },
  { value: 'LIVE', key: 'envLive' },
];

/**
 * Frameless macOS Large-Title Header with Floating Liquid Glass Action Capsule.
 * Zero heavy opaque bar or border cutting across the canvas.
 */
export function TopCommandBar({
  onOpenMobileMenu,
  onSelectEnvironment,
  onRequestStartEngine,
  onRequestStopEngine,
  onRequestResumeRisk,
  onRequestKillSwitch,
  engineBusy,
}: TopCommandBarProps) {
  const activeRoute = useStudioStore((s) => s.activeRoute);
  const system = useStudioStore((s) => s.system);
  const theme = useStudioStore((s) => s.theme);
  const toggleTheme = useStudioStore((s) => s.toggleTheme);
  const { locale, t, toggleLocale } = useI18n();

  const currentEnv: TradingEnvironment =
    system.environment === 'DEMO' ? 'SANDBOX' : system.environment;
  const isRunning = system.engine_state === 'RUNNING' || system.engine_state === 'STARTING';
  const isHalted = system.risk_halted || system.engine_state === 'HALTED';

  return (
    <header
      className="sticky top-0 z-20 shrink-0 px-5 pt-3.5 pb-3 lg:px-7 lg:pt-4 lg:pb-3.5"
      style={{
        background: 'var(--bg-header-glass)',
        backdropFilter: 'blur(20px) saturate(150%)',
        WebkitBackdropFilter: 'blur(20px) saturate(150%)',
      }}
    >
      <div className="w-full flex items-center justify-between gap-4">
        {/* Left: Crisp Apple Pro Window Title */}
        <div className="flex items-center gap-3 min-w-0">
          <button
            type="button"
            onClick={onOpenMobileMenu}
            aria-label={t.nav.openMenu}
            className="lg:hidden glass-pill w-8 h-8 flex items-center justify-center cursor-pointer"
            style={{ color: 'var(--text-primary)' }}
          >
            <Menu size={16} strokeWidth={1.8} />
          </button>
          <h1
            className="text-[22px] lg:text-[24px] font-semibold tracking-[-0.025em] leading-none truncate"
            style={{ color: 'var(--text-primary)' }}
          >
            {t.nav[activeRoute]}
          </h1>
        </div>

        {/* Right: Precision Single-Row Action Capsule aligned flush to page right edge */}
        <div className="glass-pill px-1.5 py-1.5 flex items-center gap-1.5 shrink-0">
          {/* Mode Segmented Control (switches target environment without auto-starting) */}
          <div
            role="group"
            aria-label={t.topbar.envSwitchLabel}
            className="hidden sm:inline-flex segmented-track"
          >
            {ENV_OPTIONS.map((opt) => {
              const active = currentEnv === opt.value;
              const isLiveOpt = opt.value === 'LIVE';
              return (
                <button
                  key={opt.value}
                  type="button"
                  disabled={engineBusy}
                  onClick={() => onSelectEnvironment(opt.value)}
                  className={`segmented-item px-2.5 py-1 text-xs cursor-pointer disabled:opacity-50 ${
                    active ? 'segmented-item-active' : ''
                  }`}
                  style={{
                    color: active
                      ? isLiveOpt
                        ? 'var(--sem-red)'
                        : 'var(--text-primary)'
                      : 'var(--text-muted)',
                  }}
                >
                  {t.topbar[opt.key]}
                </button>
              );
            })}
          </div>

          {/* Primary Monochrome Pill Trading Action */}
          {isHalted ? (
            <button
              type="button"
              disabled={engineBusy}
              onClick={onRequestResumeRisk}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-semibold cursor-pointer transition-all active:scale-[0.97] disabled:opacity-50"
              style={{
                backgroundColor: 'var(--sem-amber)',
                color: '#0d0e12',
              }}
            >
              <ShieldCheck size={13} strokeWidth={2.1} />
              <span>{t.topbar.resumeTrading}</span>
            </button>
          ) : isRunning ? (
            <button
              type="button"
              disabled={engineBusy}
              onClick={onRequestStopEngine}
              className="btn-secondary inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs cursor-pointer"
            >
              <Square size={10} strokeWidth={2.3} />
              <span>{t.topbar.stopTrading}</span>
            </button>
          ) : (
            <button
              type="button"
              disabled={engineBusy}
              onClick={() => onRequestStartEngine(currentEnv)}
              className="btn-primary inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs cursor-pointer"
            >
              <Play size={10} strokeWidth={2.2} fill="currentColor" />
              <span>{t.topbar.startTrading}</span>
            </button>
          )}

          {/* Subtle Emergency Flatten Circle Button */}
          <button
            type="button"
            onClick={onRequestKillSwitch}
            disabled={engineBusy}
            title={t.topbar.emergencyFlatten}
            aria-label={t.topbar.emergencyFlatten}
            className="w-7 h-7 rounded-full flex items-center justify-center cursor-pointer transition-colors hover:bg-[color-mix(in_srgb,var(--sem-red)_14%,transparent)] disabled:opacity-50"
            style={{ color: 'var(--sem-red)' }}
          >
            <OctagonAlert size={14} strokeWidth={1.85} />
          </button>

          <div
            className="h-3.5 w-px hidden sm:block mx-0.5"
            style={{ backgroundColor: 'var(--border-default)' }}
          />

          {/* Language Toggle */}
          <button
            type="button"
            onClick={toggleLocale}
            title={t.topbar.switchLanguage}
            aria-label={t.topbar.switchLanguage}
            className="h-7 px-2 rounded-full text-xs font-medium cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-secondary)' }}
          >
            {locale === 'zh' ? 'EN' : '中'}
          </button>

          {/* Theme Toggle */}
          <button
            type="button"
            onClick={toggleTheme}
            title={theme === 'dark' ? t.topbar.switchToLight : t.topbar.switchToDark}
            aria-label={theme === 'dark' ? t.topbar.switchToLight : t.topbar.switchToDark}
            className="w-7 h-7 rounded-full flex items-center justify-center cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-secondary)' }}
          >
            {theme === 'dark' ? (
              <Sun size={14} strokeWidth={1.8} />
            ) : (
              <Moon size={14} strokeWidth={1.8} />
            )}
          </button>
        </div>
      </div>
    </header>
  );
}
