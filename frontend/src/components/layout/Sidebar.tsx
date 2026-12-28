import {
  Activity,
  CandlestickChart,
  LayoutGrid,
  Settings,
  Sparkles,
  X,
} from 'lucide-react';
import { BrandLogo } from '@/components/icons/BrandIcons';
import { useI18n } from '@/i18n';
import { useStudioStore } from '@/store/useStudioStore';
import type { RouteId } from '@/types/api';

interface SidebarProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

const NAV_ITEMS: { id: RouteId; icon: typeof LayoutGrid }[] = [
  { id: 'overview', icon: LayoutGrid },
  { id: 'markets', icon: CandlestickChart },
  { id: 'strategies', icon: Sparkles },
  { id: 'activity', icon: Activity },
  { id: 'settings', icon: Settings },
];

/**
 * macOS 26 Tahoe / iPadOS 26 Detached Floating Liquid Glass Sidebar.
 */
export function Sidebar({ mobileOpen, onCloseMobile }: SidebarProps) {
  const activeRoute = useStudioStore((s) => s.activeRoute);
  const setActiveRoute = useStudioStore((s) => s.setActiveRoute);
  const wsState = useStudioStore((s) => s.wsState);
  const backendOnline = useStudioStore((s) => s.backendOnline);
  const { locale, t } = useI18n();

  const statusDotColor =
    wsState === 'connected' || backendOnline
      ? 'var(--sem-green)'
      : wsState === 'reconnecting' || wsState === 'connecting'
        ? 'var(--sem-amber)'
        : 'var(--text-muted)';

  const statusLabel =
    wsState === 'connected' || backendOnline
      ? t.nav.connected
      : wsState === 'reconnecting' || wsState === 'connecting'
        ? t.nav.reconnecting
        : t.nav.offline;

  const content = (
    <aside className="glass-sidebar flex flex-col h-full w-[216px] shrink-0 select-none overflow-hidden">
      {/* Brand Lockup aligned optically with TopCommandBar */}
      <div className="px-4 pt-4 pb-3.5 flex items-center justify-between shrink-0">
        <button
          type="button"
          onClick={() => {
            setActiveRoute('overview');
            onCloseMobile();
          }}
          className="flex items-center gap-2.5 cursor-pointer text-left group"
        >
          <BrandLogo
            size={30}
            className="transition-transform duration-200 group-hover:scale-[1.03]"
          />
          <span
            className={
              locale === 'zh'
                ? 'text-[15.5px] font-semibold tracking-[0.02em] whitespace-nowrap'
                : 'text-[15.5px] font-semibold tracking-[-0.02em] whitespace-nowrap'
            }
            style={{ color: 'var(--text-primary)' }}
          >
            {t.brand.name}
          </span>
        </button>

        <button
          type="button"
          onClick={onCloseMobile}
          aria-label={t.nav.closeMenu}
          className="lg:hidden w-7 h-7 rounded-full flex items-center justify-center cursor-pointer hover:bg-[var(--bg-hover)]"
          style={{ color: 'var(--text-muted)' }}
        >
          <X size={15} strokeWidth={1.8} />
        </button>
      </div>

      {/* 5 Clean Navigation Items */}
      <nav className="flex-1 px-2.5 py-1 space-y-0.5" aria-label="Main navigation">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeRoute === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                setActiveRoute(item.id);
                onCloseMobile();
              }}
              aria-current={active ? 'page' : undefined}
              className={`w-full flex items-center gap-2.5 px-3 py-2.5 rounded-[11px] text-[13.5px] font-medium cursor-pointer transition-colors duration-150 ${
                active ? '' : 'hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]'
              }`}
              style={{
                backgroundColor: active ? 'var(--nav-active-bg)' : undefined,
                color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                boxShadow: active ? 'inset 0 1px 0 var(--specular-top)' : undefined,
              }}
            >
              <Icon size={16} strokeWidth={active ? 2 : 1.75} />
              <span>{t.nav[item.id]}</span>
            </button>
          );
        })}
      </nav>

      {/* Whisper-quiet Connection Footer */}
      <div
        className="mx-3 px-1.5 py-3.5 border-t flex items-center gap-2.5"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <span
          className="w-2 h-2 rounded-full shrink-0"
          style={{
            backgroundColor: statusDotColor,
            boxShadow:
              wsState === 'connected' || backendOnline
                ? '0 0 6px color-mix(in srgb, var(--sem-green) 45%, transparent)'
                : 'none',
          }}
        />
        <span className="text-[12px] truncate" style={{ color: 'var(--text-muted)' }}>
          {statusLabel}
        </span>
      </div>
    </aside>
  );

  return (
    <>
      <div className="hidden lg:block h-full py-3 pl-3 shrink-0">{content}</div>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden flex p-3">
          <div className="relative z-10 h-full">{content}</div>
          <button
            type="button"
            aria-label={t.nav.closeMenu}
            onClick={onCloseMobile}
            className="flex-1 bg-black/45 backdrop-blur-sm -m-3"
          />
        </div>
      )}
    </>
  );
}
