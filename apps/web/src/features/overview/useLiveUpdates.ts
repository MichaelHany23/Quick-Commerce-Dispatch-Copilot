import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SSEEventData, UUID } from "../../api/types";
import { isCursorExpiredError, openSseStream, SSEStreamError } from "./sse";

export type LiveConnectionState =
  | "connecting"
  | "live"
  | "reconnecting"
  | "polling"
  | "disconnected";

export interface LiveEventEntry {
  key: string;
  id: string | null;
  eventName: string;
  eventType: string;
  occurredAt: string;
  planVersion: number | null;
  jobId: UUID | null;
  resourceId: UUID | null;
}

export interface LiveUpdateOptions {
  /** No stream frame (including heartbeat) for this long marks data stale. */
  staleAfterMs?: number;
  /** Snapshot polling interval after the stream falls back. */
  pollIntervalMs?: number;
  /** Base delay before retrying a failed SSE connection. */
  reconnectDelayMs?: number;
  /** Consecutive SSE failures before switching to polling fallback. */
  maxStreamFailures?: number;
  /** Coalesce bursts of domain events into one snapshot refresh. */
  refreshDebounceMs?: number;
  /** Maximum number of stream entries kept in memory. */
  maxEvents?: number;
}

export interface LiveUpdatesState {
  connection: LiveConnectionState;
  stale: boolean;
  lastEventId: string | null;
  lastMessageAt: number | null;
  lastSnapshotRefreshAt: number | null;
  reconnectAttempts: number;
  fallbackReason: string | null;
  streamError: string | null;
  events: LiveEventEntry[];
}

export const DEFAULT_LIVE_UPDATE_OPTIONS: Required<LiveUpdateOptions> = {
  staleAfterMs: 30_000,
  pollIntervalMs: 5_000,
  reconnectDelayMs: 1_000,
  maxStreamFailures: 3,
  refreshDebounceMs: 150,
  maxEvents: 25,
};

export interface UseLiveUpdatesParams {
  enabled: boolean;
  storeId?: UUID;
  onRefresh: () => Promise<void>;
  options?: LiveUpdateOptions;
}

export interface LiveUpdatesController extends LiveUpdatesState {
  retry: () => void;
}

const INITIAL_STATE: LiveUpdatesState = {
  connection: "connecting",
  stale: false,
  lastEventId: null,
  lastMessageAt: null,
  lastSnapshotRefreshAt: null,
  reconnectAttempts: 0,
  fallbackReason: null,
  streamError: null,
  events: [],
};

const SEEN_ID_LIMIT = 500;

function describeError(error: unknown): string {
  if (error instanceof SSEStreamError) {
    return error.problem?.detail || error.message;
  }
  if (error instanceof Error) {
    return error.message;
  }
  return "Live stream request failed.";
}

function isSSEEventData(value: unknown): value is SSEEventData {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Record<string, unknown>;
  return typeof candidate.event_type === "string" && typeof candidate.occurred_at === "string";
}

function makeEventEntry(frameId: string | null, eventName: string, data: SSEEventData): LiveEventEntry {
  return {
    key: frameId ? `stream-${frameId}` : `${data.event_type}-${data.occurred_at}`,
    id: frameId,
    eventName,
    eventType: data.event_type,
    occurredAt: data.occurred_at,
    planVersion: typeof data.plan_version === "number" ? data.plan_version : null,
    jobId: data.job_id,
    resourceId: data.resource_id,
  };
}

function resolveOptions(options?: LiveUpdateOptions): Required<LiveUpdateOptions> {
  return {
    staleAfterMs: options?.staleAfterMs ?? DEFAULT_LIVE_UPDATE_OPTIONS.staleAfterMs,
    pollIntervalMs: options?.pollIntervalMs ?? DEFAULT_LIVE_UPDATE_OPTIONS.pollIntervalMs,
    reconnectDelayMs: options?.reconnectDelayMs ?? DEFAULT_LIVE_UPDATE_OPTIONS.reconnectDelayMs,
    maxStreamFailures:
      options?.maxStreamFailures ?? DEFAULT_LIVE_UPDATE_OPTIONS.maxStreamFailures,
    refreshDebounceMs:
      options?.refreshDebounceMs ?? DEFAULT_LIVE_UPDATE_OPTIONS.refreshDebounceMs,
    maxEvents: options?.maxEvents ?? DEFAULT_LIVE_UPDATE_OPTIONS.maxEvents,
  };
}

/**
 * Subscribe to GET /api/v1/stream while a live overview is mounted.
 *
 * Implements Last-Event-ID resume, id-based deduplication, heartbeat tracking,
 * bounded SSE retries, 410 cursor-expiry snapshot reload, and 5-second polling
 * fallback with explicit stale/disconnected state.
 */
export function useLiveUpdates({
  enabled,
  storeId,
  onRefresh,
  options,
}: UseLiveUpdatesParams): LiveUpdatesController {
  const [state, setState] = useState<LiveUpdatesState>(INITIAL_STATE);
  const [generation, setGeneration] = useState(0);

  const onRefreshRef = useRef(onRefresh);
  onRefreshRef.current = onRefresh;

  const lastEventIdRef = useRef<string | null>(null);
  const seenIdsRef = useRef<Set<string>>(new Set());
  const seenOrderRef = useRef<string[]>([]);
  const scopeRef = useRef<UUID | undefined>(storeId);

  const staleAfterMs = options?.staleAfterMs ?? DEFAULT_LIVE_UPDATE_OPTIONS.staleAfterMs;
  const pollIntervalMs = options?.pollIntervalMs ?? DEFAULT_LIVE_UPDATE_OPTIONS.pollIntervalMs;
  const reconnectDelayMs =
    options?.reconnectDelayMs ?? DEFAULT_LIVE_UPDATE_OPTIONS.reconnectDelayMs;
  const maxStreamFailures =
    options?.maxStreamFailures ?? DEFAULT_LIVE_UPDATE_OPTIONS.maxStreamFailures;
  const refreshDebounceMs =
    options?.refreshDebounceMs ?? DEFAULT_LIVE_UPDATE_OPTIONS.refreshDebounceMs;
  const maxEvents = options?.maxEvents ?? DEFAULT_LIVE_UPDATE_OPTIONS.maxEvents;

  const resolved = useMemo(
    () =>
      resolveOptions({
        staleAfterMs,
        pollIntervalMs,
        reconnectDelayMs,
        maxStreamFailures,
        refreshDebounceMs,
        maxEvents,
      }),
    [
      staleAfterMs,
      pollIntervalMs,
      reconnectDelayMs,
      maxStreamFailures,
      refreshDebounceMs,
      maxEvents,
    ]
  );

  const retry = useCallback(() => {
    setGeneration((current) => current + 1);
  }, []);

  useEffect(() => {
    if (!enabled) {
      return;
    }

    const scopeChanged = scopeRef.current !== storeId;
    if (scopeChanged) {
      scopeRef.current = storeId;
      lastEventIdRef.current = null;
      seenIdsRef.current.clear();
      seenOrderRef.current = [];
    }

    let disposed = false;
    let abortController: AbortController | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let pollTimer: ReturnType<typeof setInterval> | null = null;
    let refreshTimer: ReturnType<typeof setTimeout> | null = null;
    let staleTimer: ReturnType<typeof setInterval> | null = null;
    let failureCount = 0;
    let polling = false;
    let lastSeenAt = Date.now();
    const seen = seenIdsRef.current;
    const seenOrder = seenOrderRef.current;

    const setStateSafe = (updater: (previous: LiveUpdatesState) => LiveUpdatesState): void => {
      if (!disposed) {
        setState(updater);
      }
    };

    const rememberSeen = (eventId: string): boolean => {
      if (seen.has(eventId)) {
        return false;
      }
      seen.add(eventId);
      seenOrder.push(eventId);
      while (seenOrder.length > SEEN_ID_LIMIT) {
        const oldest = seenOrder.shift();
        if (oldest) {
          seen.delete(oldest);
        }
      }
      return true;
    };

    const markSeen = (now: number): void => {
      lastSeenAt = now;
      setStateSafe((previous) =>
        previous.stale ? { ...previous, stale: false, lastMessageAt: now } : { ...previous, lastMessageAt: now }
      );
    };

    const refreshSnapshot = async (): Promise<void> => {
      try {
        await onRefreshRef.current();
        if (disposed) return;
        const now = Date.now();
        lastSeenAt = now;
        setStateSafe((previous) => ({
          ...previous,
          stale: false,
          streamError: null,
          lastSnapshotRefreshAt: now,
        }));
      } catch (error) {
        if (disposed) return;
        setStateSafe((previous) => ({
          ...previous,
          streamError: describeError(error),
        }));
        throw error;
      }
    };

    const scheduleRefresh = (): void => {
      if (disposed || refreshTimer !== null) return;
      refreshTimer = setTimeout(() => {
        refreshTimer = null;
        void refreshSnapshot().catch(() => undefined);
      }, resolved.refreshDebounceMs);
    };

    const startPolling = (reason: string): void => {
      if (disposed || polling) return;
      polling = true;
      if (reconnectTimer !== null) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (refreshTimer !== null) {
        clearTimeout(refreshTimer);
        refreshTimer = null;
      }
      abortController?.abort();
      abortController = null;

      setStateSafe((previous) => ({
        ...previous,
        connection: "polling",
        fallbackReason: reason,
        reconnectAttempts: 0,
      }));

      const pollOnce = async (): Promise<void> => {
        if (disposed || !polling) return;
        try {
          await onRefreshRef.current();
          if (disposed || !polling) return;
          const now = Date.now();
          lastSeenAt = now;
          setStateSafe((previous) => ({
            ...previous,
            connection: "polling",
            stale: false,
            streamError: null,
            lastSnapshotRefreshAt: now,
          }));
        } catch (error) {
          if (disposed) return;
          setStateSafe((previous) => ({
            ...previous,
            connection: "disconnected",
            stale: true,
            streamError: describeError(error),
          }));
        }
      };

      void pollOnce();
      pollTimer = setInterval(() => {
        void pollOnce();
      }, resolved.pollIntervalMs);
    };

    const connectSse = async (): Promise<void> => {
      if (disposed || polling) return;

      abortController = new AbortController();

      setStateSafe((previous) => ({
        ...previous,
        connection:
          previous.connection === "reconnecting" || failureCount > 0
            ? "reconnecting"
            : "connecting",
      }));

      try {
        const frames = await openSseStream({
          storeId,
          lastEventId: lastEventIdRef.current,
          signal: abortController.signal,
        });
        setStateSafe((previous) => ({
          ...previous,
          connection: "live",
          streamError: null,
        }));

        for await (const frame of frames) {
          if (disposed) return;
          failureCount = 0;
          const now = Date.now();
          markSeen(now);

          const frameId = frame.id && frame.id.trim().length > 0 ? frame.id.trim() : null;
          if (frameId !== null) {
            lastEventIdRef.current = frameId;
            setStateSafe((previous) => ({
              ...previous,
              lastEventId: frameId,
              connection: "live",
              reconnectAttempts: 0,
            }));
          }

          if (frame.event === "heartbeat") {
            continue;
          }

          let parsed: unknown;
          try {
            parsed = JSON.parse(frame.data);
          } catch {
            setStateSafe((previous) => ({
              ...previous,
              streamError: "Received an invalid JSON stream frame.",
            }));
            continue;
          }
          if (!isSSEEventData(parsed)) {
            continue;
          }
          if (parsed.event_type === "heartbeat") {
            continue;
          }

          if (frameId !== null && !rememberSeen(frameId)) {
            continue;
          }

          const entry = makeEventEntry(frameId, frame.event, parsed);
          setStateSafe((previous) => ({
            ...previous,
            connection: "live",
            stale: false,
            streamError: null,
            fallbackReason: null,
            reconnectAttempts: 0,
            events: [entry, ...previous.events].slice(0, resolved.maxEvents),
          }));
          scheduleRefresh();
        }

        throw new SSEStreamError(503, null, "Live stream closed by the server.");
      } catch (error) {
        if (disposed || abortController?.signal.aborted) return;

        if (isCursorExpiredError(error)) {
          lastEventIdRef.current = null;
          setStateSafe((previous) => ({
            ...previous,
            lastEventId: null,
          }));
          startPolling("Stream cursor expired; reloaded snapshot and switched to 5s polling.");
          return;
        }

        failureCount += 1;
        if (failureCount >= resolved.maxStreamFailures) {
          startPolling("Stream unavailable; switched to 5s polling.");
          return;
        }

        const message = describeError(error);
        setStateSafe((previous) => ({
          ...previous,
          connection: "reconnecting",
          reconnectAttempts: failureCount,
          streamError: message,
        }));
        const delay = resolved.reconnectDelayMs * failureCount;
        reconnectTimer = setTimeout(() => {
          reconnectTimer = null;
          void connectSse();
        }, delay);
      }
    };

    setState((previous) => ({
      ...previous,
      connection: "connecting",
      stale: false,
      reconnectAttempts: 0,
      fallbackReason: null,
      streamError: null,
      lastEventId: lastEventIdRef.current,
      events: scopeChanged ? [] : previous.events,
    }));

    staleTimer = setInterval(() => {
      if (disposed) return;
      const isStale = Date.now() - lastSeenAt >= resolved.staleAfterMs;
      setStateSafe((previous) =>
        previous.stale === isStale ? previous : { ...previous, stale: isStale }
      );
    }, Math.max(10, Math.min(1_000, Math.floor(resolved.staleAfterMs / 4))));

    void connectSse();

    return () => {
      disposed = true;
      if (reconnectTimer !== null) clearTimeout(reconnectTimer);
      if (pollTimer !== null) clearInterval(pollTimer);
      if (refreshTimer !== null) clearTimeout(refreshTimer);
      if (staleTimer !== null) clearInterval(staleTimer);
      abortController?.abort();
    };
  }, [
    enabled,
    storeId,
    generation,
    resolved,
    maxStreamFailures,
    pollIntervalMs,
    reconnectDelayMs,
    refreshDebounceMs,
    staleAfterMs,
  ]);

  return { ...state, retry };
}
