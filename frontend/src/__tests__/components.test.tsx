import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Sidebar } from '@/components/layout/Sidebar';
import { TopCommandBar } from '@/components/layout/TopCommandBar';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { PnlValue } from '@/components/ui/PnlValue';
import { ActivityPage } from '@/pages/ActivityPage';
import { SettingsPage } from '@/pages/SettingsPage';
import { StrategiesPage } from '@/pages/StrategiesPage';
import { INITIAL_RISK_CONFIG, INITIAL_SYSTEM_STATUS, PREVIEW_STRATEGIES } from '@/lib/fallbackData';
import { useStudioStore } from '@/store/useStudioStore';

vi.mock('@/components/charts/EquityDrawdownChart', () => ({
  EquityDrawdownChart: () => <div data-testid="equity-chart-stub" />,
}));

describe('WinQuant (稳赢量化) UI components, i18n & safety guards', () => {
  beforeEach(() => {
    window.localStorage.clear();
    useStudioStore.setState({
      locale: 'zh',
      theme: 'dark',
      pnlMode: 'intl',
      activeRoute: 'overview',
      settingsTab: 'risk',
      system: INITIAL_SYSTEM_STATUS,
      strategies: PREVIEW_STRATEGIES,
      riskConfig: INITIAL_RISK_CONFIG,
      positions: [],
      orders: [],
      fills: [],
      funding: [],
    });
    document.title = '稳赢量化';
    document.documentElement.lang = 'zh-CN';
  });

  it('ConfirmDialog uses native <dialog>, autofocuses Cancel, and enforces required phrase KILL', async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const onCancel = vi.fn();

    const { container } = render(
      <ConfirmDialog
        open={true}
        title="紧急熔断与一键平仓"
        description="将立即停止所有策略并平仓"
        confirmLabel="确认执行熔断"
        cancelLabel="取消"
        requiredPhrase="KILL"
        onConfirm={onConfirm}
        onCancel={onCancel}
      />,
    );

    const dialog = container.querySelector('dialog');
    expect(dialog).not.toBeNull();
    expect(dialog?.getAttribute('role')).toBeNull();

    const cancelBtn = screen.getByRole('button', { name: '取消' });
    const confirmBtn = screen.getByRole('button', { name: '确认执行熔断' });

    await waitFor(() => {
      expect(document.activeElement).toBe(cancelBtn);
    });
    expect(confirmBtn).toBeDisabled();

    const input = screen.getByPlaceholderText('KILL');
    await user.type(input, 'kill');
    expect(confirmBtn).toBeDisabled();

    await user.clear(input);
    await user.type(input, 'KILL');
    expect(confirmBtn).toBeEnabled();

    await user.click(confirmBtn);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onConfirm).toHaveBeenCalledWith({ phrase: 'KILL', checkboxChecked: true });
  });

  it('PnlValue renders WCAG 1.4.1 non-color directional arrows and explicit signs', () => {
    const { rerender } = render(<PnlValue value={250.5} kind="usdt" />);
    expect(screen.getByText('▲')).toBeInTheDocument();
    expect(screen.getByText('+$250.50')).toBeInTheDocument();

    rerender(<PnlValue value={-12.3} kind="pct" />);
    expect(screen.getByText('▼')).toBeInTheDocument();
    expect(screen.getByText('-12.30%')).toBeInTheDocument();
  });

  it('switches 100% between pure Chinese (稳赢量化) and pure English (WinQuant) with zero upstream sync UI', async () => {
    const user = userEvent.setup();
    render(
      <div>
        <Sidebar mobileOpen={false} onCloseMobile={vi.fn()} />
        <TopCommandBar
          onOpenMobileMenu={vi.fn()}
          onSelectEnvironment={vi.fn()}
          onRequestStartEngine={vi.fn()}
          onRequestStopEngine={vi.fn()}
          onRequestResumeRisk={vi.fn()}
          onRequestKillSwitch={vi.fn()}
          engineBusy={false}
        />
      </div>,
    );

    // Pure Chinese by default: brand = 稳赢量化, 5 clean nav items, no upstream sync / bilingual mashup
    expect(screen.getByText('稳赢量化')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '首页' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '行情' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '策略' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '记录' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '设置' })).toBeInTheDocument();
    expect(screen.queryByText(/上游同步|Upstream|Rust Core|WS 100ms|RISK OK/i)).toBeNull();

    // Switch to English
    await user.click(screen.getByRole('button', { name: '切换语言' }));

    expect(screen.getByText('WinQuant')).toBeInTheDocument();
    expect(document.title).toBe('WinQuant');
    expect(document.documentElement.lang).toBe('en');
    expect(screen.getByRole('button', { name: 'Overview' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Markets' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Strategies' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Activity' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Settings' })).toBeInTheDocument();
  });

  it('SettingsPage Risk Guard & Exchange sections render balanced full-width guardrails and security checklist', async () => {
    const user = userEvent.setup();
    render(<SettingsPage onRequestKillSwitch={vi.fn()} onRequestResumeRisk={vi.fn()} />);

    expect(screen.getByText(/1\. 最大回撤停机/)).toBeInTheDocument();
    expect(screen.getByText(/2\. 单日亏损上限/)).toBeInTheDocument();
    expect(screen.getByText(/3\. 总持仓敞口上限/)).toBeInTheDocument();
    expect(screen.getByText(/4\. 最大有效杠杆/)).toBeInTheDocument();
    expect(screen.getByText(/5\. 最低保证金率/)).toBeInTheDocument();
    expect(screen.getByText(/6\. 行情断流保护/)).toBeInTheDocument();
    expect(screen.getByText(/7\. 执行队列异常上限/)).toBeInTheDocument();
    expect(screen.getByText('组合风控状态与应急')).toBeInTheDocument();

    // Switch to Exchange tab and verify Security Checklist
    await user.click(screen.getByRole('button', { name: '交易所连接' }));
    expect(screen.getByText('连接状态与安全清单')).toBeInTheDocument();
    expect(screen.getByText('本地 Fernet 加密存储')).toBeInTheDocument();
  });

  it('ActivityPage renders 4-stat summary strip with live aggregates', () => {
    useStudioStore.setState({
      positions: [
        {
          position_id: 'P-1',
          strategy_id: 'funding_basis_carry',
          instrument_id: 'BTCUSDT-PERP.BINANCE',
          symbol: 'BTCUSDT',
          product: 'USD_M',
          side: 'SHORT',
          qty: 0.1,
          avg_entry_price: 85000,
          mark_price: 84500,
          notional_usdt: 8450,
          leverage: 2,
          unrealized_pnl_usdt: 50,
          realized_pnl_usdt: 0,
          liquidation_price: null,
          reconciled: true,
          ts_ns: '1776000900000000001',
          ts_iso: '2026-04-12T13:35:00.000000001Z',
        },
      ],
    });

    render(<ActivityPage />);
    expect(screen.getByText('当前持仓名义价值')).toBeInTheDocument();
    expect(screen.getAllByText('未实现盈亏').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('累计成交笔数')).toBeInTheDocument();
    expect(screen.getByText('累计资金费净额')).toBeInTheDocument();
    expect(screen.getAllByText('$8,450.00').length).toBeGreaterThanOrEqual(1);
  });

  it('StrategiesPage renders human-friendly strategies, 3-tier presets, telemetry panel, and native EXIT <dialog>', async () => {
    const user = userEvent.setup();
    const { container } = render(<StrategiesPage />);

    expect(screen.getByText('资金费套利（稳健中性）')).toBeInTheDocument();
    expect(screen.getByText('趋势突破（顺势波段）')).toBeInTheDocument();
    expect(screen.getByText('稳健')).toBeInTheDocument();
    expect(screen.getByText('均衡')).toBeInTheDocument();
    expect(screen.getByText('进取')).toBeInTheDocument();
    expect(screen.getByText('策略逻辑与实时信号')).toBeInTheDocument();
    // Zero drawdown renders cleanly as 0.00%, never negative zero -0.00%
    expect(screen.queryByText('-0.00%')).toBeNull();

    // Clicking Conservative preset updates target notional cleanly
    await user.click(screen.getByRole('button', { name: /低杠杆、严格过滤/ }));
    const capitalInput = screen.getByLabelText('投入资金 (USDT)') as HTMLInputElement;
    expect(capitalInput.value).toBe('5000');

    // Market Exit opens native <dialog> requiring EXIT
    await user.click(screen.getByRole('button', { name: '市价清仓' }));
    const openDialog = container.querySelector('dialog[open]');
    expect(openDialog).not.toBeNull();
    expect(openDialog?.querySelector('input[placeholder="EXIT"]')).not.toBeNull();
  });

  it('StrategiesPage Advanced Parameters renders zero Chinese text in English mode even with Chinese backend schema', () => {
    useStudioStore.setState({ locale: 'en' });
    const { container } = render(<StrategiesPage />);
    const details = container.querySelector('details');
    expect(details).not.toBeNull();
    details?.setAttribute('open', '');
    // Zero CJK characters anywhere inside Advanced Parameters when in EN mode
    expect(details?.textContent ?? '').not.toMatch(/[\u3400-\u9fff]/);
    expect(details?.textContent ?? '').toContain('Tranche Slice Notional');
    expect(details?.textContent ?? '').toContain('checks');
  });
});
