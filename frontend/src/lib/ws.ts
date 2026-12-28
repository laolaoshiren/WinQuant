import { normalizeWsFrame } from '@/lib/adapters';
import type { KlineBar, MarketSnapshot, ProductType, TelemetryFrame } from '@/types/api';

export type WsConnectionState = 'connecting' | 'connected' | 'reconnecting' | 'disconnected';

type FrameHandler = (frame: TelemetryFrame) => void;
type StateHandler = (state: WsConnectionState) => void;
export type MarketTickListener = (tick: {
  symbol: string;
  product: ProductType;
  bar?: KlineBar;
  snapshot?: Partial<MarketSnapshot>;
}) => void;

/**
 * Imperative pub/sub bus for 60fps Canvas charts so live price/bar ticks
 * go straight to Lightweight Charts `series.update()` without causing React re-renders.
 */
const marketTickListeners = new Set<MarketTickListener>();

export function subscribeMarketTicks(listener: MarketTickListener): () => void {
  marketTickListeners.add(listener);
  return () => {
    marketTickListeners.delete(listener);
  };
}

export function emitMarketTick(tick: {
  symbol: string;
  product: ProductType;
  bar?: KlineBar;
  snapshot?: Partial<MarketSnapshot>;
}): void {
  for (const listener of marketTickListeners) {
    try {
      listener(tick);
    } catch {
      // isolate chart callback failures
    }
  }
}

/**
 * Auto-reconnecting WebSocket client for `/ws/telemetry` with exponential backoff,
 * 100ms client-side delta coalescing, and heartbeat tracking.
 */
export class TelemetryWsClient {
  private ws: WebSocket | null = null;
  private closedByUser = false;
  private retryAttempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private pendingFrames: TelemetryFrame[] = [];
  private flushTimer: ReturnType<typeof setTimeout> | null = null;
  private onFrame: FrameHandler;
  private onState: StateHandler;
  private url: string;

  constructor(onFrame: FrameHandler, onState: StateHandler, url?: string) {
    this.onFrame = onFrame;
    this.onState = onState;
    if (url) {
      this.url = url;
    } else if (typeof window !== 'undefined') {
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const token = window.localStorage.getItem('nt_studio_token');
      const tokenQuery = token ? `?token=${encodeURIComponent(token)}` : '';
      this.url = `${proto}//${window.location.host}/ws/telemetry${tokenQuery}`;
    } else {
      this.url = 'ws://127.0.0.1:28471/ws/telemetry';
    }
  }

  connect(): void {
    this.closedByUser = false;
    this.clearReconnectTimer();
    this.onState(this.retryAttempt === 0 ? 'connecting' : 'reconnecting');

    try {
      this.ws = new WebSocket(this.url);
    } catch {
      this.scheduleReconnect();
      return;
    }

    this.ws.onopen = () => {
      this.retryAttempt = 0;
      this.onState('connected');
    };

    this.ws.onmessage = (event: MessageEvent) => {
      try {
        const raw = JSON.parse(String(event.data)) as Record<string, unknown>;
        const frame = normalizeWsFrame(raw);
        // Dispatch high-frequency market ticks immediately to imperative Canvas listeners
        if (frame.payload?.market_tick) {
          emitMarketTick(frame.payload.market_tick);
        }
        this.enqueueFrame(frame);
      } catch {
        // ignore malformed frames
      }
    };

    this.ws.onerror = () => {
      // onclose handles reconnect
    };

    this.ws.onclose = () => {
      this.ws = null;
      if (this.closedByUser) {
        this.onState('disconnected');
        return;
      }
      this.scheduleReconnect();
    };
  }

  disconnect(): void {
    this.closedByUser = true;
    this.clearReconnectTimer();
    if (this.flushTimer) {
      clearTimeout(this.flushTimer);
      this.flushTimer = null;
    }
    this.pendingFrames = [];
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
    this.onState('disconnected');
  }

  private enqueueFrame(frame: TelemetryFrame): void {
    if (frame.type === 'snapshot') {
      // Flush snapshots immediately for instant first paint
      this.pendingFrames = [];
      this.onFrame(frame);
      return;
    }
    this.pendingFrames.push(frame);
    if (!this.flushTimer) {
      this.flushTimer = setTimeout(() => {
        this.flushTimer = null;
        this.flushCoalesced();
      }, 100);
    }
  }

  private flushCoalesced(): void {
    if (this.pendingFrames.length === 0) return;
    const frames = this.pendingFrames;
    this.pendingFrames = [];

    // Coalesce multiple deltas arriving within the 100ms window into one atomic commit
    const last = frames[frames.length - 1];
    const mergedPayload: NonNullable<TelemetryFrame['payload']> = {};
    for (const f of frames) {
      const p = f.payload;
      if (!p) continue;
      if (p.system) mergedPayload.system = { ...mergedPayload.system, ...p.system };
      if (p.summary) mergedPayload.summary = { ...mergedPayload.summary, ...p.summary };
      if (p.strategies) mergedPayload.strategies = p.strategies;
      if (p.positions) mergedPayload.positions = p.positions;
      if (p.orders) mergedPayload.orders = p.orders;
      if (p.fills) mergedPayload.fills = p.fills;
      if (p.funding) mergedPayload.funding = p.funding;
      if (p.risk_events) {
        mergedPayload.risk_events = [...(mergedPayload.risk_events ?? []), ...p.risk_events];
      }
      if (p.logs) {
        mergedPayload.logs = [...(mergedPayload.logs ?? []), ...p.logs];
      }
    }

    this.onFrame({
      type: last.type,
      seq: last.seq,
      ts_iso: last.ts_iso,
      payload: Object.keys(mergedPayload).length > 0 ? mergedPayload : last.payload,
    });
  }

  private scheduleReconnect(): void {
    this.onState('reconnecting');
    this.retryAttempt += 1;
    const delayMs = Math.min(15000, 800 * Math.pow(1.6, Math.min(this.retryAttempt - 1, 7)));
    this.reconnectTimer = setTimeout(() => {
      if (!this.closedByUser) {
        this.connect();
      }
    }, delayMs);
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }
}
