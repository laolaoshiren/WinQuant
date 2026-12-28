import { useEffect, useRef } from 'react';
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';
import { useI18n } from '@/i18n';
import { subscribeMarketTicks } from '@/lib/ws';
import { useStudioStore } from '@/store/useStudioStore';
import type { KlineBar, ProductType, TradeMarker } from '@/types/api';

export interface MarketKlineChartProps {
  symbol: string;
  product: ProductType;
  bars: KlineBar[];
  markers: TradeMarker[];
  showEma: boolean;
  showAtrStop: boolean;
  focusTime?: number | null;
  height?: number;
}

/**
 * 60fps TradingView Lightweight Charts v5 Canvas chart with Carbon Slate / Clean Paper themes
 * and imperative zero-re-render live tick updates.
 */
export function MarketKlineChart({
  symbol,
  product,
  bars,
  markers,
  showEma,
  showAtrStop,
  focusTime,
  height = 510,
}: MarketKlineChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volumeRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const emaFastRef = useRef<ISeriesApi<'Line'> | null>(null);
  const emaSlowRef = useRef<ISeriesApi<'Line'> | null>(null);
  const atrStopRef = useRef<ISeriesApi<'Line'> | null>(null);
  const markersPluginRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);

  const theme = useStudioStore((s) => s.theme);
  const pnlMode = useStudioStore((s) => s.pnlMode);
  const { locale, t } = useI18n();

  const upColor =
    pnlMode === 'intl'
      ? theme === 'dark'
        ? '#2AC769'
        : '#16A34A'
      : theme === 'dark'
        ? '#FF4D4F'
        : '#DC2626';

  const downColor =
    pnlMode === 'intl'
      ? theme === 'dark'
        ? '#FF4D4F'
        : '#DC2626'
      : theme === 'dark'
        ? '#2AC769'
        : '#16A34A';

  const upVolColor =
    pnlMode === 'intl'
      ? theme === 'dark'
        ? 'rgba(42, 199, 105, 0.24)'
        : 'rgba(22, 163, 74, 0.20)'
      : theme === 'dark'
        ? 'rgba(255, 77, 79, 0.24)'
        : 'rgba(220, 38, 38, 0.20)';

  const downVolColor =
    pnlMode === 'intl'
      ? theme === 'dark'
        ? 'rgba(255, 77, 79, 0.24)'
        : 'rgba(220, 38, 38, 0.20)'
      : theme === 'dark'
        ? 'rgba(42, 199, 105, 0.24)'
        : 'rgba(22, 163, 74, 0.20)';

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const isDark = theme === 'dark';
    const initialHeight = Math.max(height, el.clientHeight || height);
    const chart = createChart(el, {
      width: el.clientWidth || 780,
      height: initialHeight,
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
        scaleMargins: { top: 0.08, bottom: 0.08 },
      },
      timeScale: {
        borderVisible: false,
        timeVisible: true,
        secondsVisible: false,
        fixLeftEdge: true,
        rightOffset: 2,
      },
    });

    const candle = chart.addSeries(CandlestickSeries, {
      upColor,
      downColor,
      borderVisible: false,
      wickUpColor: upColor,
      wickDownColor: downColor,
    });

    const emaFast = chart.addSeries(LineSeries, {
      color: isDark ? '#3B82F6' : '#0071E3',
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    const emaSlow = chart.addSeries(LineSeries, {
      color: isDark ? '#F5A623' : '#D97706',
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    const atrStop = chart.addSeries(LineSeries, {
      color: isDark ? '#94A3B8' : '#64748B',
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    const volume = chart.addSeries(
      HistogramSeries,
      {
        priceFormat: { type: 'volume' },
        priceLineVisible: false,
        lastValueVisible: false,
      },
      1,
    );

    const panes = chart.panes();
    if (panes[1]) {
      panes[1].setStretchFactor(0.22);
    }

    const markersPlugin = createSeriesMarkers(candle, []);

    chartRef.current = chart;
    candleRef.current = candle;
    volumeRef.current = volume;
    emaFastRef.current = emaFast;
    emaSlowRef.current = emaSlow;
    atrStopRef.current = atrStop;
    markersPluginRef.current = markersPlugin;

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.floor(entry.contentRect.width);
        const h = Math.floor(entry.contentRect.height);
        if (w > 0 && h > 0) {
          chart.applyOptions({ width: w, height: h });
        } else if (w > 0) {
          chart.applyOptions({ width: w });
        }
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      markersPlugin.detach();
      chart.remove();
      chartRef.current = null;
      candleRef.current = null;
      volumeRef.current = null;
      emaFastRef.current = null;
      emaSlowRef.current = null;
      atrStopRef.current = null;
      markersPluginRef.current = null;
    };
  }, [theme, pnlMode, height, upColor, downColor]);

  // Sync chart date/time localization immediately on language toggle
  useEffect(() => {
    chartRef.current?.applyOptions({
      localization: {
        locale: locale === 'zh' ? 'zh-CN' : 'en-US',
      },
    });
  }, [locale]);

  useEffect(() => {
    const candle = candleRef.current;
    const volume = volumeRef.current;
    const emaFast = emaFastRef.current;
    const emaSlow = emaSlowRef.current;
    const atrStop = atrStopRef.current;
    if (!candle || !volume || !emaFast || !emaSlow || !atrStop) return;

    const sorted = [...bars].sort((a, b) => a.time - b.time);
    const deduped: KlineBar[] = [];
    let lastT = -Infinity;
    for (const b of sorted) {
      if (b.time > lastT) {
        deduped.push(b);
        lastT = b.time;
      } else if (deduped.length > 0) {
        deduped[deduped.length - 1] = b;
      }
    }

    candle.setData(
      deduped.map((b) => ({
        time: b.time as UTCTimestamp,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      })),
    );

    volume.setData(
      deduped.map((b) => ({
        time: b.time as UTCTimestamp,
        value: b.volume,
        color: b.close >= b.open ? upVolColor : downVolColor,
      })),
    );

    emaFast.setData(
      showEma
        ? deduped
            .filter((b) => b.ema_fast !== null && b.ema_fast !== undefined)
            .map((b) => ({ time: b.time as UTCTimestamp, value: b.ema_fast as number }))
        : [],
    );

    emaSlow.setData(
      showEma
        ? deduped
            .filter((b) => b.ema_slow !== null && b.ema_slow !== undefined)
            .map((b) => ({ time: b.time as UTCTimestamp, value: b.ema_slow as number }))
        : [],
    );

    atrStop.setData(
      showAtrStop
        ? deduped
            .filter((b) => b.atr_stop !== null && b.atr_stop !== undefined)
            .map((b) => ({ time: b.time as UTCTimestamp, value: b.atr_stop as number }))
        : [],
    );

    if (markersPluginRef.current) {
      const formattedMarkers: SeriesMarker<Time>[] = [...markers]
        .sort((a, b) => a.time - b.time)
        .map((m) => ({
          time: m.time as UTCTimestamp,
          position: m.side === 'BUY' ? 'belowBar' : 'aboveBar',
          color: m.side === 'BUY' ? upColor : downColor,
          shape: m.side === 'BUY' ? 'arrowUp' : 'arrowDown',
          text: m.text || m.side,
        }));
      markersPluginRef.current.setMarkers(formattedMarkers);
    }

    if (focusTime && deduped.length > 0) {
      const idx = deduped.findIndex((b) => b.time >= focusTime);
      if (idx >= 0) {
        const fromIdx = Math.max(0, idx - 30);
        const toIdx = Math.min(deduped.length - 1, idx + 30);
        chartRef.current?.timeScale().setVisibleRange({
          from: deduped[fromIdx].time as UTCTimestamp,
          to: deduped[toIdx].time as UTCTimestamp,
        });
        return;
      }
    }

    chartRef.current?.timeScale().fitContent();
  }, [bars, markers, showEma, showAtrStop, focusTime, upColor, downColor, upVolColor, downVolColor, theme]);

  useEffect(() => {
    return subscribeMarketTicks((tick) => {
      if (tick.symbol !== symbol || tick.product !== product || !tick.bar) return;
      const b = tick.bar;
      candleRef.current?.update({
        time: b.time as UTCTimestamp,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      });
      volumeRef.current?.update({
        time: b.time as UTCTimestamp,
        value: b.volume,
        color: b.close >= b.open ? upVolColor : downVolColor,
      });
      if (showEma && b.ema_fast != null) {
        emaFastRef.current?.update({ time: b.time as UTCTimestamp, value: b.ema_fast });
      }
      if (showEma && b.ema_slow != null) {
        emaSlowRef.current?.update({ time: b.time as UTCTimestamp, value: b.ema_slow });
      }
      if (showAtrStop && b.atr_stop != null) {
        atrStopRef.current?.update({ time: b.time as UTCTimestamp, value: b.atr_stop });
      }
    });
  }, [symbol, product, showEma, showAtrStop, upVolColor, downVolColor]);

  return (
    <div
      ref={containerRef}
      className="w-full h-full flex-1 rounded-lg overflow-hidden"
      style={{ minHeight: `${height}px` }}
      aria-label={t.markets.chartAria(symbol)}
    />
  );
}
