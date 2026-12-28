import { type ReactNode, useState } from 'react';
import { CheckCircle2, Info, X, XCircle } from 'lucide-react';
import { Sidebar } from '@/components/layout/Sidebar';
import { TopCommandBar } from '@/components/layout/TopCommandBar';
import { useStudioStore } from '@/store/useStudioStore';
import type { TradingEnvironment } from '@/types/api';

interface AppShellProps {
  children: ReactNode;
  onSelectEnvironment: (env: TradingEnvironment) => void;
  onRequestStartEngine: (env: TradingEnvironment) => void;
  onRequestStopEngine: () => void;
  onRequestResumeRisk: () => void;
  onRequestKillSwitch: () => void;
  engineBusy: boolean;
}

export function AppShell({
  children,
  onSelectEnvironment,
  onRequestStartEngine,
  onRequestStopEngine,
  onRequestResumeRisk,
  onRequestKillSwitch,
  engineBusy,
}: AppShellProps) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const toast = useStudioStore((s) => s.toast);
  const clearToast = useStudioStore((s) => s.clearToast);

  return (
    <div className="apple-canvas flex h-screen w-screen overflow-hidden">
      <Sidebar mobileOpen={mobileOpen} onCloseMobile={() => setMobileOpen(false)} />

      {/* Single unified scroll viewport so header and main share exact 0.0px left/right edges at all resolutions */}
      <div className="flex-1 min-w-0 h-full overflow-y-auto flex flex-col">
        <TopCommandBar
          onOpenMobileMenu={() => setMobileOpen(true)}
          onSelectEnvironment={onSelectEnvironment}
          onRequestStartEngine={onRequestStartEngine}
          onRequestStopEngine={onRequestStopEngine}
          onRequestResumeRisk={onRequestResumeRisk}
          onRequestKillSwitch={onRequestKillSwitch}
          engineBusy={engineBusy}
        />

        <main className="flex-1 px-5 pb-8 pt-1.5 lg:px-7 lg:pb-10">
          <div className="w-full">{children}</div>
        </main>
      </div>

      {/* macOS Liquid Glass Notification Pill */}
      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="fixed bottom-6 right-6 z-50 max-w-sm px-4 py-3 rounded-2xl flex items-center gap-3 text-xs font-medium"
          style={{
            background: 'var(--bg-elevated)',
            backdropFilter: 'blur(32px) saturate(190%)',
            WebkitBackdropFilter: 'blur(32px) saturate(190%)',
            border: '1px solid var(--border-default)',
            boxShadow: 'var(--shadow-modal)',
            color: 'var(--text-primary)',
          }}
        >
          {toast.tone === 'success' ? (
            <CheckCircle2 size={16} style={{ color: 'var(--sem-green)' }} className="shrink-0" />
          ) : toast.tone === 'error' ? (
            <XCircle size={16} style={{ color: 'var(--sem-red)' }} className="shrink-0" />
          ) : (
            <Info
              size={16}
              style={{
                color: toast.tone === 'warn' ? 'var(--sem-amber)' : 'var(--accent-primary)',
              }}
              className="shrink-0"
            />
          )}
          <span className="flex-1 leading-snug">{toast.message}</span>
          <button
            type="button"
            onClick={clearToast}
            className="w-6 h-6 rounded-full flex items-center justify-center hover:bg-[var(--bg-hover)] cursor-pointer"
            style={{ color: 'var(--text-muted)' }}
          >
            <X size={13} />
          </button>
        </div>
      )}
    </div>
  );
}
