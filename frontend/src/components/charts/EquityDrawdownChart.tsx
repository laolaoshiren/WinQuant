import { useEffect, useRef } from 'react';
import {
  AreaSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineStyle,
  createChart,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from 'lightweight-charts';
import { useI18n } from '@/i18n';
import { useStudioStore } from '@/store/useStudioStore';
import type { EquityPoint } from '@/types/api';

export interface EquityDrawdownChartProps {
  data: EquityPoint[];
  height?: number;
  showDrawdown?: boolean;
}

/**
 * Apple Stocks-inspired frameless Equity & Drawdown Area Chart:
 * - Transparent canvas floating directly on Liquid Glass cards
 * - Zero heavy gridlines or boxy price-scale borders
 * - SF Pro / Inter tabular typography
 */
export function EquityDrawdownChart({
  data,
  height = 280,
  showDrawdown = true,
}: EquityDrawdownChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const equitySeriesRef = useRef<ISeriesApi<'Area'> | null>(null);
  const ddSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null);

  const theme = useStudioStore((s) => s.theme);
  const { locale, t } = useI18n();
  const hasDrawdownData = showDrawdown && data.some((pt) => Math.abs(pt.drawdown_pct) > 0.001);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const isDark = theme === 'dark';
    const chart = createChart(el, {
      width: el.clientWidth || 640,
      height,
      localization: {
        locale: locale === 'zh' ? 'zh-CN' : 'en-US',
      },
      layout: {
        attributionLogo: false,
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: isDark ? 'rgba(235, 235, 245, 0.46)' : 'rgba(29, 29, 31, 0.48)',
        fontFamily:
          "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Inter Variable', 'Inter', 'PingFang SC', sans-serif",
        fontSize: 11,
        panes: {
          separatorColor: isDark ? 'rgba(255, 255, 255, 0.06)' : 'rgba(0, 0, 0, 0.06)',
          separatorHoverColor: isDark ? 'rgba(255, 255, 255, 0.14)' : 'rgba(0, 0, 0, 0.14)',
        },
      },
      grid: {
        vertLines: { visible: false },
        horzLines: {
          color: isDark ? 'rgba(255, 255, 255, 0.04)' : 'rgba(0, 0, 0, 0.045)',
          style: LineStyle.Dashed,
        },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: isDark ? 'rgba(255, 255, 255, 0.2)' : 'rgba(29, 29, 31, 0.2)',
          labelBackgroundColor: isDark ? '#1b1e26' : '#1d1d1f',
        },
        horzLine: {
          color: isDark ? 'rgba(255, 255, 255, 0.16)' : 'rgba(29, 29, 31, 0.16)',
          labelBackgroundColor: isDark ? '#1b1e26' : '#1d1d1f',
        },
      },
      rightPriceScale: {
        borderVisible: false,
        scaleMargins: { top: 0.12, bottom: 0.12 },
      },
      timeScale: {
        borderVisible: false,
        timeVisible: true,
        secondsVisible: false,
        fixLeftEdge: true,
        fixRightEdge: true,
      },
    });

    const eqSeries = chart.addSeries(AreaSeries, {
      lineColor: isDark ? '#8B92A5' : '#6B7280',
      topColor: isDark ? 'rgba(139, 146, 165, 0.14)' : 'rgba(107, 114, 128, 0.12)',
      bottomColor: 'rgba(139, 146, 165, 0.0)',
      lineWidth: 2,
      priceLineVisible: false,
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    });

    let ddSeries: ISeriesApi<'Histogram'> | null = null;
    if (hasDrawdownData) {
      ddSeries = chart.addSeries(
        HistogramSeries,
        {
          color: isDark ? 'rgba(255, 77, 79, 0.36)' : 'rgba(220, 38, 38, 0.28)',
          priceLineVisible: false,
          lastValueVisible: false,
          priceFormat: { type: 'custom', formatter: (v: number) => `${v.toFixed(2)}%` },
          base: 0,
        },
        1,
      );
      const panes = chart.panes();
      if (panes[1]) {
        panes[1].setStretchFactor(0.22);
      }
    }

    chartRef.current = chart;
    equitySeriesRef.current = eqSeries;
    ddSeriesRef.current = ddSeries;

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.floor(entry.contentRect.width);
        if (w > 0) {
          chart.applyOptions({ width: w });
          chart.timeScale().fitContent();
        }
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
      chartRef.current = null;
      equitySeriesRef.current = null;
      ddSeriesRef.current = null;
    };
  }, [theme, height, hasDrawdownData]);

  useEffect(() => {
    chartRef.current?.applyOptions({
      localization: {
        locale: locale === 'zh' ? 'zh-CN' : 'en-US',
      },
    });
  }, [locale]);

  useEffect(() => {
    const eqSeries = equitySeriesRef.current;
    const ddSeries = ddSeriesRef.current;
    if (!eqSeries || data.length === 0) return;

    const sorted = [...data]
      .filter((pt) => Number.isFinite(pt.time) && Number.isFinite(pt.equity))
      .sort((a, b) => a.time - b.time);

    const deduped: EquityPoint[] = [];
    let lastT = -Infinity;
    for (const pt of sorted) {
      if (pt.time > lastT) {
        deduped.push(pt);
        lastT = pt.time;
      } else if (deduped.length > 0) {
        deduped[deduped.length - 1] = pt;
      }
    }

    // Dynamic Apple Pro Stocks line tone: emerald on profit, coral on loss, clean graphite when flat
    const isDark = theme === 'dark';
    let minEq = Infinity;
    let maxEq = -Infinity;
    for (const pt of deduped) {
      if (pt.equity < minEq) minEq = pt.equity;
      if (pt.equity > maxEq) maxEq = pt.equity;
    }
    const isFlatCurve = Number.isFinite(minEq) && Number.isFinite(maxEq) && maxEq - minEq < 1;

    if (deduped.length >= 2) {
      const startEq = deduped[0].equity;
      const endEq = deduped[deduped.length - 1].equity;
      if (endEq > startEq + 0.01) {
        eqSeries.applyOptions({
          lineColor: isDark ? '#2AC769' : '#16A34A',
          topColor: isDark ? 'rgba(42, 199, 105, 0.20)' : 'rgba(22, 163, 74, 0.16)',
          bottomColor: 'rgba(42, 199, 105, 0.0)',
          autoscaleInfoProvider: undefined,
        });
      } else if (endEq < startEq - 0.01) {
        eqSeries.applyOptions({
          lineColor: isDark ? '#FF4D4F' : '#DC2626',
          topColor: isDark ? 'rgba(255, 77, 79, 0.18)' : 'rgba(220, 38, 38, 0.15)',
          bottomColor: 'rgba(255, 77, 79, 0.0)',
          autoscaleInfoProvider: undefined,
        });
      } else {
        eqSeries.applyOptions({
          lineColor: isDark ? '#8B92A5' : '#6B7280',
          topColor: isDark ? 'rgba(139, 146, 165, 0.14)' : 'rgba(107, 114, 128, 0.12)',
          bottomColor: 'rgba(139, 146, 165, 0.0)',
          autoscaleInfoProvider: isFlatCurve
            ? () => {
                const pad = Math.max(50, Math.round(minEq * 0.02));
                return {
                  priceRange: {
                    minValue: minEq - pad,
                    maxValue: maxEq + pad,
                  },
                };
              }
            : undefined,
        });
      }
    }

    eqSeries.setData(
      deduped.map((pt) => ({
        time: pt.time as UTCTimestamp,
        value: pt.equity,
      })),
    );
    if (ddSeries && hasDrawdownData) {
      ddSeries.setData(
        deduped.map((pt) => ({
          time: pt.time as UTCTimestamp,
          value: -Math.abs(pt.drawdown_pct),
        })),
      );
    }
    chartRef.current?.timeScale().fitContent();
  }, [data, theme, hasDrawdownData]);

  return (
    <div
      ref={containerRef}
      className="w-full overflow-hidden"
      style={{ height: `${height}px` }}
      aria-label={t.overview.equityChartAria}
    />
  );
}
