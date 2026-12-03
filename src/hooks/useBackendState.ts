import { useSyncExternalStore, useRef, useCallback } from 'react';
import {
  AudioMetrics,
  DualBackendState,
  LogEntry,
  StreamTelemetry,
  TranscriptItem,
} from '../api';
import { DEFAULT_JITTER_BUFFER_MS, DEFAULT_MODEL_ID, WS_URL } from '../constants';

const DEFAULT_STATE: DualBackendState = {
  model_id: DEFAULT_MODEL_ID,
  is_call_active: false,
  is_dubbing_active: false,
  is_testing_active: false,
  is_mic_test_active: false,
  active_sample_id: null,
  partner_lang: "en",
  outgoing_voice: "Puck",
  incoming_voice: "Aoede",
  jitter_buffer_ms: DEFAULT_JITTER_BUFFER_MS,
  mic_test_latency_ms: null,
  last_error: null,
  logs: [],
  outgoing: { stt_text: "", translated_text: "", volume_db: -100 },
  incoming: { stt_text: "", translated_text: "", volume_db: -100, is_ducking: false },
};

type Listener = () => void;

function reuseTranscriptHistory(
  prev: TranscriptItem[] | undefined,
  next: TranscriptItem[] | undefined
): TranscriptItem[] {
  const safeNext = next ?? [];
  if (!prev || prev.length !== safeNext.length) return safeNext;
  if (safeNext.length === 0) return prev;
  const lastIdx = safeNext.length - 1;
  if (
    prev[lastIdx]?.text === safeNext[lastIdx]?.text &&
    prev[lastIdx]?.timestamp === safeNext[lastIdx]?.timestamp
  ) {
    return prev;
  }
  return safeNext;
}

function reuseLogs(prev: LogEntry[], next: LogEntry[] | undefined): LogEntry[] {
  const safeNext = next ?? prev;
  if (prev.length !== safeNext.length) return safeNext;
  if (safeNext.length === 0) return prev;
  const lastIdx = safeNext.length - 1;
  if (
    prev[lastIdx]?.timestamp === safeNext[lastIdx]?.timestamp &&
    prev[lastIdx]?.message === safeNext[lastIdx]?.message &&
    prev[lastIdx]?.level === safeNext[lastIdx]?.level
  ) {
    return prev;
  }
  return safeNext;
}

class BackendStateStore {
  private state: DualBackendState = DEFAULT_STATE;
  private listeners: Set<Listener> = new Set();
  private ws: WebSocket | null = null;
  private isClosing = false;
  private retryDelay = 1500;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private static readonly MAX_RETRY_DELAY = 30000;

  constructor() {
    this.connect();
  }

  private connect = (): void => {
    if (this.isClosing) return;

    this.ws = new WebSocket(WS_URL);

    this.ws.onopen = () => {
      this.retryDelay = 1500;
    };

    this.ws.onmessage = (event) => {
      try {
        const data: DualBackendState = JSON.parse(event.data);
        this.state = {
          ...data,
          model_id: data.model_id ?? this.state.model_id ?? DEFAULT_MODEL_ID,
          logs: reuseLogs(this.state.logs, data.logs),
          outgoing: {
            ...data.outgoing,
            stt_history: reuseTranscriptHistory(this.state.outgoing?.stt_history, data.outgoing?.stt_history),
            translated_history: reuseTranscriptHistory(
              this.state.outgoing?.translated_history,
              data.outgoing?.translated_history
            ),
          },
          incoming: {
            ...data.incoming,
            stt_history: reuseTranscriptHistory(this.state.incoming?.stt_history, data.incoming?.stt_history),
            translated_history: reuseTranscriptHistory(
              this.state.incoming?.translated_history,
              data.incoming?.translated_history
            ),
          },
        };
        this.emitChange();
      } catch (err) {
        console.error("[WS] Parse error:", err);
      }
    };

    this.ws.onerror = (err) => {
      console.warn("[WS] Connection error:", err);
    };

    this.ws.onclose = () => {
      if (!this.isClosing) {
        this.retryTimer = setTimeout(this.connect, this.retryDelay);
        this.retryDelay = Math.min(this.retryDelay * 2, BackendStateStore.MAX_RETRY_DELAY);
      }
    };
  };

  getSnapshot = (): DualBackendState => this.state;

  subscribe = (listener: Listener): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  private emitChange(): void {
    for (const listener of this.listeners) listener();
  }

  destroy(): void {
    this.isClosing = true;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (this.ws) this.ws.close();
  }
}

const store = new BackendStateStore();

export interface SessionStatusSlice {
  model_id: string;
  is_call_active: boolean;
  is_dubbing_active: boolean;
  is_testing_active: boolean;
  is_mic_test_active: boolean;
  active_sample_id: string | null;
  is_stopping: boolean;
}

export interface LogsSlice {
  logs: LogEntry[];
  last_error: string | null;
}

function useBackendSlice<T>(
  selector: (state: DualBackendState) => T,
  isEqual: (a: T, b: T) => boolean
): T {
  const selectorRef = useRef(selector);
  selectorRef.current = selector;
  const equalityRef = useRef(isEqual);
  equalityRef.current = isEqual;
  const cachedRef = useRef<{ initialized: boolean; value: T }>({
    initialized: false,
    value: undefined as unknown as T,
  });

  const getSnapshot = useCallback((): T => {
    const next = selectorRef.current(store.getSnapshot());
    if (cachedRef.current.initialized && equalityRef.current(cachedRef.current.value, next)) {
      return cachedRef.current.value;
    }
    cachedRef.current = { initialized: true, value: next };
    return next;
  }, []);

  return useSyncExternalStore(store.subscribe, getSnapshot);
}

export function useSessionStatus(): SessionStatusSlice {
  return useBackendSlice<SessionStatusSlice>(
    (s) => ({
      model_id: s.model_id ?? DEFAULT_MODEL_ID,
      is_call_active: s.is_call_active,
      is_dubbing_active: Boolean(s.is_dubbing_active),
      is_testing_active: s.is_testing_active,
      is_mic_test_active: s.is_mic_test_active,
      active_sample_id: s.active_sample_id,
      is_stopping: Boolean(s.is_stopping),
    }),
    (a, b) =>
      a.model_id === b.model_id &&
      a.is_call_active === b.is_call_active &&
      a.is_dubbing_active === b.is_dubbing_active &&
      a.is_testing_active === b.is_testing_active &&
      a.is_mic_test_active === b.is_mic_test_active &&
      a.active_sample_id === b.active_sample_id &&
      a.is_stopping === b.is_stopping
  );
}

export function useChannelTelemetry(channel: "outgoing" | "incoming"): StreamTelemetry {
  return useBackendSlice<StreamTelemetry>(
    (s) => s[channel],
    (a, b) =>
      a.volume_db === b.volume_db &&
      a.is_ducking === b.is_ducking &&
      a.stt_text === b.stt_text &&
      a.translated_text === b.translated_text &&
      a.stt_history === b.stt_history &&
      a.translated_history === b.translated_history
  );
}

export function useAudioMetrics(): AudioMetrics | undefined {
  return useBackendSlice<AudioMetrics | undefined>(
    (s) => s.audio_metrics,
    (a, b) => a === b
  );
}

export function useLogsAndError(): LogsSlice {
  return useBackendSlice<LogsSlice>(
    (s) => ({ logs: s.logs, last_error: s.last_error }),
    (a, b) => a.logs === b.logs && a.last_error === b.last_error
  );
}

export function useBackendState(): DualBackendState;
export function useBackendState<T>(selector: (state: DualBackendState) => T): T;
export function useBackendState<T>(selector?: (state: DualBackendState) => T): T | DualBackendState {
  const selectorRef = useRef(selector);
  selectorRef.current = selector;

  const getSnapshot = useCallback(() => {
    const state = store.getSnapshot();
    return selectorRef.current ? selectorRef.current(state) : state;
  }, []);

  return useSyncExternalStore(store.subscribe, getSnapshot);
}

export { store as backendStateStore };
