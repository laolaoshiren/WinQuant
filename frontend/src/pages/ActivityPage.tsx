import { useMemo, useRef, useState } from 'react';
import {
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
} from '@tanstack/react-table';
import { useVirtualizer } from '@tanstack/react-virtual';
import { ArrowUpDown, Download, Layers, RefreshCw, Search } from 'lucide-react';
import { CoinIcon, formatPairLabel } from '@/components/icons/BrandIcons';
import { EmptyState } from '@/components/ui/EmptyState';
import { PnlValue } from '@/components/ui/PnlValue';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { getStrategyDisplay, useI18n } from '@/i18n';
import { downloadFile, formatPct, formatPrice, formatQty, formatUsdt } from '@/lib/format';
import { compareNanosecondTimestamps, formatNsTimestamp } from '@/lib/time';
import { useStudioStore } from '@/store/useStudioStore';
import type { FillRow, FundingRow, OrderRow, PositionRow } from '@/types/api';

type ActivityTab = 'positions' | 'orders' | 'fills' | 'funding';

function toCsv(rows: readonly object[]): string {
  if (rows.length === 0) return '';
  const keys = Object.keys(rows[0] as Record<string, unknown>);
  const esc = (v: unknown) => {
    const s = v === null || v === undefined ? '' : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [
    keys.join(','),
    ...rows.map((r) => keys.map((k) => esc((r as Record<string, unknown>)[k])).join(',')),
  ].join('\n');
}

function VirtualizedTable<T extends object>({
  data,
  columns,
  emptyTitle,
  emptyDescription,
}: {
  data: T[];
  columns: ColumnDef<T, unknown>[];
  emptyTitle: string;
  emptyDescription: string;
}) {
  const [sorting, setSorting] = useState<SortingState>([{ id: 'ts_iso', desc: true }]);
  const parentRef = useRef<HTMLDivElement | null>(null);

  const table = useReactTable({
    data,
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  const rows = table.getRowModel().rows;
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 44,
    overscan: 16,
  });

  if (data.length === 0) {
    return (
      <div className="min-h-[340px] flex items-center justify-center">
        <EmptyState
          icon={<Layers size={20} strokeWidth={1.75} />}
          title={emptyTitle}
          description={emptyDescription}
        />
      </div>
    );
  }

  const virtualItems = virtualizer.getVirtualItems();
  const totalHeight = virtualizer.getTotalSize();
  const paddingTop = virtualItems.length > 0 ? virtualItems[0].start : 0;
  const paddingBottom =
    virtualItems.length > 0 ? totalHeight - virtualItems[virtualItems.length - 1].end : 0;

  return (
    <div className="ledger-container">
      <div
        ref={parentRef}
        className="overflow-auto min-h-[340px] max-h-[560px]"
        style={{ contain: 'strict', height: Math.min(560, Math.max(340, rows.length * 44 + 44)) }}
      >
        <table className="w-full text-xs border-collapse">
          <thead
            className="sticky top-0 z-10"
            style={{ backgroundColor: 'var(--bg-subtle)' }}
          >
            {table.getHeaderGroups().map((hg) => (
              <tr key={hg.id} className="border-b" style={{ borderColor: 'var(--border-subtle)' }}>
                {hg.headers.map((header) => {
                  const canSort = header.column.getCanSort();
                  return (
                    <th
                      key={header.id}
                      onClick={canSort ? header.column.getToggleSortingHandler() : undefined}
                      className={`ledger-cell py-3 px-4 text-left font-medium select-none whitespace-nowrap ${
                        canSort ? 'cursor-pointer hover:text-[var(--text-primary)]' : ''
                      }`}
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      <span className="inline-flex items-center gap-1">
                        {flexRender(header.column.columnDef.header, header.getContext())}
                        {canSort && <ArrowUpDown size={11} className="opacity-55" />}
                      </span>
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody>
            {paddingTop > 0 && (
              <tr>
                <td colSpan={columns.length} style={{ height: `${paddingTop}px` }} />
              </tr>
            )}
            {virtualItems.map((vi) => {
              const row = rows[vi.index];
              return (
                <tr
                  key={row.id}
                  className="border-b transition-colors hover:bg-[var(--bg-hover)]"
                  style={{ borderColor: 'var(--border-subtle)', height: '44px' }}
                >
                  {row.getVisibleCells().map((cell) => (
                    <td key={cell.id} className="ledger-cell py-2 px-4 whitespace-nowrap">
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </td>
                  ))}
                </tr>
              );
            })}
            {paddingBottom > 0 && (
              <tr>
                <td colSpan={columns.length} style={{ height: `${paddingBottom}px` }} />
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function ActivityPage() {
  const positions = useStudioStore((s) => s.positions);
  const orders = useStudioStore((s) => s.orders);
  const fills = useStudioStore((s) => s.fills);
  const funding = useStudioStore((s) => s.funding);
  const strategies = useStudioStore((s) => s.strategies);
  const refreshLedger = useStudioStore((s) => s.refreshLedger);
  const { locale, t } = useI18n();

  const [tab, setTab] = useState<ActivityTab>('positions');
  const [query, setQuery] = useState('');
  const [strategyFilter, setStrategyFilter] = useState('ALL');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [refreshing, setRefreshing] = useState(false);

  const qLower = query.trim().toLowerCase();

  const strategyLabel = (id: string) => getStrategyDisplay(id, locale).shortName;

  const filteredPositions = useMemo(
    () =>
      positions.filter(
        (p) =>
          (strategyFilter === 'ALL' || p.strategy_id === strategyFilter) &&
          (!qLower ||
            p.symbol.toLowerCase().includes(qLower) ||
            p.instrument_id.toLowerCase().includes(qLower) ||
            p.position_id.toLowerCase().includes(qLower)),
      ),
    [positions, strategyFilter, qLower],
  );

  const filteredOrders = useMemo(
    () =>
      orders.filter(
        (o) =>
          (strategyFilter === 'ALL' || o.strategy_id === strategyFilter) &&
          (statusFilter === 'ALL' || o.status === statusFilter) &&
          (!qLower ||
            o.instrument_id.toLowerCase().includes(qLower) ||
            o.client_order_id.toLowerCase().includes(qLower) ||
            (o.venue_order_id ?? '').toLowerCase().includes(qLower)),
      ),
    [orders, strategyFilter, statusFilter, qLower],
  );

  const filteredFills = useMemo(
    () =>
      fills.filter(
        (f) =>
          (strategyFilter === 'ALL' || f.strategy_id === strategyFilter) &&
          (!qLower ||
            f.instrument_id.toLowerCase().includes(qLower) ||
            f.fill_id.toLowerCase().includes(qLower) ||
            f.client_order_id.toLowerCase().includes(qLower)),
      ),
    [fills, strategyFilter, qLower],
  );

  const filteredFunding = useMemo(
    () =>
      funding.filter(
        (f) =>
          (strategyFilter === 'ALL' || f.strategy_id === strategyFilter) &&
          (!qLower ||
            f.instrument_id.toLowerCase().includes(qLower) ||
            f.funding_id.toLowerCase().includes(qLower)),
      ),
    [funding, strategyFilter, qLower],
  );

  // Portfolio Activity Summary Metrics
  const summaryStats = useMemo(() => {
    const openNotional = filteredPositions.reduce(
      (sum, p) => sum + Math.abs(p.notional_usdt || 0),
      0,
    );
    const unrealizedPnl = filteredPositions.reduce(
      (sum, p) => sum + (p.unrealized_pnl_usdt || 0),
      0,
    );
    const totalFees = filteredFills.reduce(
      (sum, f) => sum + Math.abs(f.commission_usdt || 0),
      0,
    );
    const netFunding = filteredFunding.reduce((sum, f) => sum + (f.payment_usdt || 0), 0);
    const openOrdersCount = filteredOrders.filter(
      (o) => o.status === 'OPEN' || o.status === 'ACCEPTED' || o.status === 'PARTIALLY_FILLED',
    ).length;

    return {
      openNotional,
      unrealizedPnl,
      totalFees,
      netFunding,
      openOrdersCount,
    };
  }, [filteredPositions, filteredOrders, filteredFills, filteredFunding]);

  const positionCols = useMemo<ColumnDef<PositionRow, unknown>[]>(
    () => [
      {
        accessorKey: 'ts_iso',
        header: t.activity.colUpdatedAt,
        sortingFn: (a, b) => compareNanosecondTimestamps(a.original.ts_iso, b.original.ts_iso),
        cell: ({ row }) => (
          <span className="font-mono-num" style={{ color: 'var(--text-secondary)' }}>
            {formatNsTimestamp(row.original.ts_iso, 'ms')}
          </span>
        ),
      },
      {
        accessorKey: 'symbol',
        header: t.activity.colSymbol,
        cell: ({ row }) => (
          <div className="inline-flex items-center gap-2">
            <CoinIcon symbol={row.original.symbol} size={20} />
            <div>
              <span className="font-mono-num font-semibold">
                {formatPairLabel(row.original.symbol)}
              </span>
              <span className="ml-1.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                {row.original.product === 'SPOT' ? t.markets.productSpot : t.markets.productPerp}
              </span>
            </div>
          </div>
        ),
      },
      {
        accessorKey: 'strategy_id',
        header: t.activity.colStrategy,
        cell: ({ row }) => (
          <span style={{ color: 'var(--text-secondary)' }}>
            {strategyLabel(row.original.strategy_id)}
          </span>
        ),
      },
      {
        accessorKey: 'side',
        header: t.activity.colSide,
        cell: ({ row }) => (
          <StatusBadge tone={row.original.side === 'LONG' ? 'success' : 'danger'}>
            {row.original.side === 'LONG' ? t.strategies.sideLong : t.strategies.sideShort}
          </StatusBadge>
        ),
      },
      {
        accessorKey: 'qty',
        header: t.activity.colQty,
        cell: ({ row }) => <span className="font-mono-num">{formatQty(row.original.qty)}</span>,
      },
      {
        accessorKey: 'avg_entry_price',
        header: t.activity.colEntryMark,
        cell: ({ row }) => (
          <span className="font-mono-num">
            {formatPrice(row.original.avg_entry_price)} / {formatPrice(row.original.mark_price)}
          </span>
        ),
      },
      {
        accessorKey: 'notional_usdt',
        header: t.activity.colNotional,
        cell: ({ row }) => (
          <span className="font-mono-num">{formatUsdt(row.original.notional_usdt, 2)}</span>
        ),
      },
      {
        accessorKey: 'unrealized_pnl_usdt',
        header: t.activity.colUnrealizedPnl,
        cell: ({ row }) => <PnlValue value={row.original.unrealized_pnl_usdt} kind="usdt" />,
      },
    ],
    [t, locale],
  );

  const orderCols = useMemo<ColumnDef<OrderRow, unknown>[]>(
    () => [
      {
        accessorKey: 'ts_iso',
        header: t.activity.colOrderTime,
        sortingFn: (a, b) => compareNanosecondTimestamps(a.original.ts_iso, b.original.ts_iso),
        cell: ({ row }) => (
          <span className="font-mono-num" style={{ color: 'var(--text-secondary)' }}>
            {formatNsTimestamp(row.original.ts_iso, 'us')}
          </span>
        ),
      },
      {
        accessorKey: 'instrument_id',
        header: t.activity.colSymbol,
        cell: ({ row }) => (
          <div className="inline-flex items-center gap-2">
            <CoinIcon symbol={row.original.instrument_id} size={20} />
            <span className="font-mono-num font-semibold">
              {formatPairLabel(row.original.instrument_id)}
            </span>
          </div>
        ),
      },
      {
        accessorKey: 'side',
        header: t.activity.colSide,
        cell: ({ row }) => (
          <StatusBadge tone={row.original.side === 'BUY' ? 'success' : 'danger'}>
            {row.original.side === 'BUY' ? t.strategies.sideBuy : t.strategies.sideSell}
          </StatusBadge>
        ),
      },
      {
        accessorKey: 'order_type',
        header: t.activity.colOrderType,
        cell: ({ row }) => (
          <span className="font-mono-num" style={{ color: 'var(--text-secondary)' }}>
            {row.original.order_type}
          </span>
        ),
      },
      {
        accessorKey: 'price',
        header: t.activity.colOrderPrice,
        cell: ({ row }) => (
          <span className="font-mono-num">
            {row.original.price !== null ? formatPrice(row.original.price) : t.activity.marketOrder}
          </span>
        ),
      },
      {
        accessorKey: 'qty',
        header: t.activity.colFilledQty,
        cell: ({ row }) => (
          <span className="font-mono-num">
            {formatQty(row.original.filled_qty)} / {formatQty(row.original.qty)}
          </span>
        ),
      },
      {
        accessorKey: 'status',
        header: t.activity.colStatus,
        cell: ({ row }) => (
          <StatusBadge
            tone={
              row.original.status === 'FILLED'
                ? 'success'
                : row.original.status === 'REJECTED' || row.original.status === 'CANCELED'
                  ? 'danger'
                  : 'primary'
            }
          >
            {t.activity.orderStatusMap[row.original.status] ?? row.original.status}
          </StatusBadge>
        ),
      },
      {
        accessorKey: 'client_order_id',
        header: t.activity.colOrderId,
        cell: ({ row }) => (
          <span className="font-mono-num text-[11px]" style={{ color: 'var(--text-muted)' }}>
            {row.original.client_order_id}
          </span>
        ),
      },
    ],
    [t, locale],
  );

  const fillCols = useMemo<ColumnDef<FillRow, unknown>[]>(
    () => [
      {
        accessorKey: 'ts_iso',
        header: t.activity.colFillTime,
        sortingFn: (a, b) => compareNanosecondTimestamps(a.original.ts_iso, b.original.ts_iso),
        cell: ({ row }) => (
          <span className="font-mono-num" style={{ color: 'var(--text-secondary)' }}>
            {formatNsTimestamp(row.original.ts_iso, 'us')}
          </span>
        ),
      },
      {
        accessorKey: 'instrument_id',
        header: t.activity.colSymbol,
        cell: ({ row }) => (
          <div className="inline-flex items-center gap-2">
            <CoinIcon symbol={row.original.instrument_id} size={20} />
            <span className="font-mono-num font-semibold">
              {formatPairLabel(row.original.instrument_id)}
            </span>
          </div>
        ),
      },
      {
        accessorKey: 'strategy_id',
        header: t.activity.colStrategy,
        cell: ({ row }) => (
          <span style={{ color: 'var(--text-secondary)' }}>
            {strategyLabel(row.original.strategy_id)}
          </span>
        ),
      },
      {
        accessorKey: 'side',
        header: t.activity.colSide,
        cell: ({ row }) => (
          <StatusBadge tone={row.original.side === 'BUY' ? 'success' : 'danger'}>
            {row.original.side === 'BUY' ? t.strategies.sideBuy : t.strategies.sideSell}
          </StatusBadge>
        ),
      },
      {
        accessorKey: 'price',
        header: t.activity.colFillPrice,
        cell: ({ row }) => <span className="font-mono-num">{formatPrice(row.original.price)}</span>,
      },
      {
        accessorKey: 'qty',
        header: t.activity.colQty,
        cell: ({ row }) => <span className="font-mono-num">{formatQty(row.original.qty)}</span>,
      },
      {
        accessorKey: 'commission_usdt',
        header: t.activity.colFee,
        cell: ({ row }) => (
          <span className="font-mono-num">{formatUsdt(row.original.commission_usdt, 4)}</span>
        ),
      },
      {
        accessorKey: 'realized_pnl_usdt',
        header: t.activity.colRealizedPnl,
        cell: ({ row }) => <PnlValue value={row.original.realized_pnl_usdt} kind="usdt" />,
      },
    ],
    [t, locale],
  );

  const fundingCols = useMemo<ColumnDef<FundingRow, unknown>[]>(
    () => [
      {
        accessorKey: 'ts_iso',
        header: t.activity.colSettleTime,
        sortingFn: (a, b) => compareNanosecondTimestamps(a.original.ts_iso, b.original.ts_iso),
        cell: ({ row }) => (
          <span className="font-mono-num" style={{ color: 'var(--text-secondary)' }}>
            {formatNsTimestamp(row.original.ts_iso, 'ms')}
          </span>
        ),
      },
      {
        accessorKey: 'instrument_id',
        header: t.activity.colSymbol,
        cell: ({ row }) => (
          <div className="inline-flex items-center gap-2">
            <CoinIcon symbol={row.original.instrument_id} size={20} />
            <span className="font-mono-num font-semibold">
              {formatPairLabel(row.original.instrument_id)}
            </span>
          </div>
        ),
      },
      {
        accessorKey: 'strategy_id',
        header: t.activity.colStrategy,
        cell: ({ row }) => (
          <span style={{ color: 'var(--text-secondary)' }}>
            {strategyLabel(row.original.strategy_id)}
          </span>
        ),
      },
      {
        accessorKey: 'funding_rate',
        header: t.activity.colFundingRate,
        cell: ({ row }) => (
          <span className="font-mono-num">
            {formatPct(row.original.funding_rate * 100, 4, true)}
          </span>
        ),
      },
      {
        accessorKey: 'position_notional_usdt',
        header: t.activity.colFundingNotional,
        cell: ({ row }) => (
          <span className="font-mono-num">
            {formatUsdt(row.original.position_notional_usdt, 2)}
          </span>
        ),
      },
      {
        accessorKey: 'payment_usdt',
        header: t.activity.colFundingPayment,
        cell: ({ row }) => <PnlValue value={row.original.payment_usdt} kind="usdt" />,
      },
    ],
    [t, locale],
  );

  const currentExportRows =
    tab === 'positions'
      ? filteredPositions
      : tab === 'orders'
        ? filteredOrders
        : tab === 'fills'
          ? filteredFills
          : filteredFunding;

  const handleExportCsv = () => {
    const filename = `winquant-${tab}-${new Date().toISOString().slice(0, 10)}.csv`;
    downloadFile(toCsv(currentExportRows), filename, 'text/csv;charset=utf-8');
  };

  return (
    <div className="space-y-5 w-full">
      {/* Sleek 4-Stat Summary Strip */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="card p-4 lg:p-5 flex flex-col justify-between gap-2">
          <span className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            {t.activity.statOpenNotional}
          </span>
          <div className="text-xl font-semibold font-mono-num tracking-tight">
            {formatUsdt(summaryStats.openNotional, 2)}
          </div>
          <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-secondary)' }}>
            {t.activity.statPositionsSub(filteredPositions.length)}
          </span>
        </div>

        <div className="card p-4 lg:p-5 flex flex-col justify-between gap-2">
          <span className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            {t.activity.statUnrealizedPnl}
          </span>
          <div className="text-xl font-semibold tracking-tight">
            <PnlValue value={summaryStats.unrealizedPnl} kind="usdt" />
          </div>
          <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-secondary)' }}>
            {t.activity.statOrdersSub(summaryStats.openOrdersCount)}
          </span>
        </div>

        <div className="card p-4 lg:p-5 flex flex-col justify-between gap-2">
          <span className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            {t.activity.statTotalFills}
          </span>
          <div className="text-xl font-semibold font-mono-num tracking-tight">
            {filteredFills.length}
          </div>
          <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-secondary)' }}>
            {t.activity.statFeesSub(formatUsdt(summaryStats.totalFees, 2))}
          </span>
        </div>

        <div className="card p-4 lg:p-5 flex flex-col justify-between gap-2">
          <span className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
            {t.activity.statNetFunding}
          </span>
          <div className="text-xl font-semibold tracking-tight">
            <PnlValue value={summaryStats.netFunding} kind="usdt" />
          </div>
          <span className="text-[11px] font-mono-num" style={{ color: 'var(--text-secondary)' }}>
            {t.activity.statSettlementsSub(filteredFunding.length)}
          </span>
        </div>
      </div>

      {/* Main Ledger Card */}
      <section className="card overflow-hidden">
        {/* Apple Segmented 4-Tab Bar + Harmonized Filters & CSV Export */}
        <div
          className="px-5 lg:px-6 py-4 border-b flex flex-wrap items-center justify-between gap-3"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          <div className="segmented-track" role="tablist">
            {(
              [
                { id: 'positions', label: t.activity.tabPositions, count: filteredPositions.length },
                { id: 'orders', label: t.activity.tabOrders, count: filteredOrders.length },
                { id: 'fills', label: t.activity.tabFills, count: filteredFills.length },
                { id: 'funding', label: t.activity.tabFunding, count: filteredFunding.length },
              ] as const
            ).map((item) => {
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  role="tab"
                  type="button"
                  aria-selected={active}
                  onClick={() => setTab(item.id)}
                  className={`segmented-item px-3.5 py-1.5 text-xs cursor-pointer inline-flex items-center gap-1.5 ${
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

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search
                size={13}
                strokeWidth={1.75}
                className="absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                style={{ color: 'var(--text-muted)' }}
              />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t.activity.searchPlaceholder}
                className="input-field !pl-8 w-52 h-9"
              />
            </div>

            <select
              aria-label={t.activity.allStrategies}
              value={strategyFilter}
              onChange={(e) => setStrategyFilter(e.target.value)}
              className="input-field h-9"
              style={{ backgroundColor: 'var(--bg-input)' }}
            >
              <option value="ALL">{t.activity.allStrategies}</option>
              {strategies.map((s) => (
                <option key={s.strategy_id} value={s.strategy_id}>
                  {getStrategyDisplay(s.strategy_id, locale, s).shortName}
                </option>
              ))}
            </select>

            {tab === 'orders' && (
              <select
                aria-label={t.activity.allStatuses}
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="input-field h-9"
                style={{ backgroundColor: 'var(--bg-input)' }}
              >
                <option value="ALL">{t.activity.allStatuses}</option>
                <option value="ACCEPTED">{t.activity.orderStatusMap.ACCEPTED}</option>
                <option value="PARTIALLY_FILLED">{t.activity.orderStatusMap.PARTIALLY_FILLED}</option>
                <option value="FILLED">{t.activity.orderStatusMap.FILLED}</option>
                <option value="CANCELED">{t.activity.orderStatusMap.CANCELED}</option>
                <option value="REJECTED">{t.activity.orderStatusMap.REJECTED}</option>
              </select>
            )}

            <button
              type="button"
              onClick={handleExportCsv}
              className="btn-secondary inline-flex items-center gap-1.5 px-3.5 h-9 text-xs cursor-pointer"
            >
              <Download size={13} strokeWidth={1.75} />
              <span>{t.activity.exportCsv}</span>
            </button>

            <button
              type="button"
              onClick={async () => {
                setRefreshing(true);
                await refreshLedger();
                setRefreshing(false);
              }}
              aria-label={t.activity.refresh}
              className="w-9 h-9 rounded-full flex items-center justify-center cursor-pointer transition-colors hover:bg-[var(--bg-hover)] border"
              style={{
                color: 'var(--text-secondary)',
                borderColor: 'var(--border-subtle)',
              }}
            >
              <RefreshCw size={14} strokeWidth={1.8} className={refreshing ? 'animate-spin' : ''} />
            </button>
          </div>
        </div>

        {tab === 'positions' && (
          <VirtualizedTable
            data={filteredPositions}
            columns={positionCols}
            emptyTitle={t.activity.emptyPositions}
            emptyDescription={t.activity.emptyFilterHint}
          />
        )}
        {tab === 'orders' && (
          <VirtualizedTable
            data={filteredOrders}
            columns={orderCols}
            emptyTitle={t.activity.emptyOrders}
            emptyDescription={t.activity.emptyFilterHint}
          />
        )}
        {tab === 'fills' && (
          <VirtualizedTable
            data={filteredFills}
            columns={fillCols}
            emptyTitle={t.activity.emptyFills}
            emptyDescription={t.activity.emptyFilterHint}
          />
        )}
        {tab === 'funding' && (
          <VirtualizedTable
            data={filteredFunding}
            columns={fundingCols}
            emptyTitle={t.activity.emptyFunding}
            emptyDescription={t.activity.emptyFilterHint}
          />
        )}
      </section>
    </div>
  );
}
