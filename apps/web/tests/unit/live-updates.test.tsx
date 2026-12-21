import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ProblemDetails, SSEEventData } from "../../src/api/types";
import { createSseParser } from "../../src/features/overview/sse";
import {
  DEFAULT_LIVE_UPDATE_OPTIONS,
  useLiveUpdates,
  type LiveUpdateOptions,
} from "../../src/features/overview/useLiveUpdates";

const encoder = new TextEncoder();

interface ControlledStream {
  response: Response;
  emit: (chunk: string) => void;
  close: () => void;
}

function createControlledStream(): ControlledStream {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  let closed = false;
  const stream = new ReadableStream<Uint8Array>({
    start(ctrl) {
      controller = ctrl;
    },
  });
  return {
    response: new Response(stream, {
      status: 200,
      headers: { "content-type": "text/event-stream" },
    }),
    emit(chunk: string) {
      if (!closed) controller.enqueue(encoder.encode(chunk));
    },
    close() {
      if (closed) return;
      closed = true;
      try {
        controller.close();
      } catch {
        // Already cancelled/closed by the hook cleanup.
      }
    },
  };
}

function jsonProblemResponse(status: number, code: string, detail: string): Response {
  const problem: ProblemDetails = {
    type: "about:blank",
    title: status === 410 ? "Gone" : "Service Unavailable",
    status,
    detail,
    code,
    request_id: "req-test",
    errors: [],
  };
  return new Response(JSON.stringify(problem), {
    status,
    headers: { "content-type": "application/problem+json" },
  });
}

function makeEvent(overrides: Partial<SSEEventData> = {}): SSEEventData {
  return {
    schema_version: 1,
    event_type: "plan.published",
    occurred_at: "2026-12-21T10:00:00Z",
    store_id: null,
    resource_id: "plan-1",
    plan_version: 1,
    job_id: null,
    ...overrides,
  };
}

function frame(id: number | null, event: string, data: SSEEventData): string {
  const idLine = id === null ? "" : `id: ${id}\n`;
  return `${idLine}event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

const openStreams: ControlledStream[] = [];

function createSseFetch(responder?: () => Response | Promise<Response>) {
  const connections: ControlledStream[] = [];
  const fetchMock = vi.fn(
    async (_input: RequestInfo | URL, _init?: RequestInit): Promise<Response> => {
      if (responder) return responder();
      const connection = createControlledStream();
      connections.push(connection);
      openStreams.push(connection);
      return connection.response;
    }
  );
  return {
    fetchMock,
    connections,
    latest: () => connections[connections.length - 1],
  };
}

async function flush(rounds = 8): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
  await flush();
}

function hookOptions(overrides: LiveUpdateOptions = {}): LiveUpdateOptions {
  return {
    ...DEFAULT_LIVE_UPDATE_OPTIONS,
    refreshDebounceMs: 10,
    ...overrides,
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-21T10:00:00Z"));
});

afterEach(() => {
  openStreams.splice(0).forEach((stream) => stream.close());
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("SSE frame parser", () => {
  it("parses id, event, data, retry, CRLF, comments, and multiline data", () => {
    const parser = createSseParser();
    expect(
      parser.push(": keepalive\r\nid: 7\r\nevent: plan.published\r\nretry: 1500\r\ndata: {\"a\":\r\ndata: 1}\r\n\r\n")
    ).toEqual([
      {
        id: "7",
        event: "plan.published",
        data: '{"a":\n1}',
        retry: 1500,
      },
    ]);

    // Split frames across chunks and ignore an id containing NUL.
    expect(parser.push("id: bad\0id\ndata: partial")).toEqual([]);
    const frames = parser.push("\n\n");
    expect(frames).toEqual([
      {
        id: null,
        event: "message",
        data: "partial",
        retry: null,
      },
    ]);
  });
});

describe("useLiveUpdates", () => {
  it("becomes live, records domain events, debounces refresh, and ignores heartbeats as events", async () => {
    const sse = createSseFetch();
    vi.stubGlobal("fetch", sse.fetchMock);
    const onRefresh = vi.fn(async () => {});

    const { result, unmount } = renderHook(() =>
      useLiveUpdates({
        enabled: true,
        onRefresh,
        options: hookOptions({ staleAfterMs: 5_000 }),
      })
    );

    await flush();
    expect(sse.fetchMock).toHaveBeenCalledTimes(1);
    const firstCall = sse.fetchMock.mock.calls[0];
    if (!firstCall) {
      throw new Error("Expected initial SSE fetch call");
    }
    const [requestUrl, requestInit] = firstCall;
    expect(String(requestUrl)).toContain("/api/v1/stream");
    expect(new Headers(requestInit?.headers).get("Accept")).toBe("text/event-stream");
    expect(result.current.connection).toBe("live");

    sse.latest().emit(frame(5, "plan.published", makeEvent({ plan_version: 2 })));
    await flush();
    expect(result.current.lastEventId).toBe("5");
    expect(result.current.events).toHaveLength(1);
    expect(result.current.events[0]).toMatchObject({
      id: "5",
      eventName: "plan.published",
      eventType: "plan.published",
      planVersion: 2,
    });

    await advance(10);
    expect(onRefresh).toHaveBeenCalledTimes(1);

    sse.latest().emit(
      `event: heartbeat\ndata: ${JSON.stringify(makeEvent({ event_type: "heartbeat", plan_version: null }))}\n\n`
    );
    await flush();
    expect(result.current.events).toHaveLength(1);
    expect(result.current.lastEventId).toBe("5");
    expect(result.current.stale).toBe(false);
    unmount();
  });

  it("reconnects with Last-Event-ID and deduplicates replayed ids", async () => {
    const sse = createSseFetch();
    vi.stubGlobal("fetch", sse.fetchMock);
    const onRefresh = vi.fn(async () => {});

    const { result, unmount } = renderHook(() =>
      useLiveUpdates({
        enabled: true,
        onRefresh,
        options: hookOptions({
          reconnectDelayMs: 100,
          maxStreamFailures: 4,
          refreshDebounceMs: 5,
        }),
      })
    );

    await flush();
    const first = sse.latest();
    first.emit(frame(10, "plan.published", makeEvent({ plan_version: 1 })));
    await flush();
    expect(result.current.lastEventId).toBe("10");

    first.close();
    await flush();
    expect(result.current.connection).toBe("reconnecting");
    expect(result.current.reconnectAttempts).toBe(1);

    await advance(100);
    expect(sse.fetchMock).toHaveBeenCalledTimes(2);
    const secondHeaders = new Headers(
      sse.fetchMock.mock.calls[1]?.[1]?.headers
    );
    expect(secondHeaders.get("Last-Event-ID")).toBe("10");
    expect(result.current.connection).toBe("live");

    const second = sse.latest();
    second.emit(frame(10, "plan.published", makeEvent({ plan_version: 1 })));
    second.emit(frame(11, "plan.published", makeEvent({ plan_version: 2 })));
    await flush();

    expect(result.current.events.map((entry) => entry.id)).toEqual(["11", "10"]);
    await advance(5);
    expect(onRefresh).toHaveBeenCalledTimes(2);
    unmount();
  });

  it("treats 410 sse_cursor_expired as snapshot reload plus 5-second polling fallback", async () => {
    const fetchMock = vi.fn(async () =>
      jsonProblemResponse(410, "sse_cursor_expired", "cursor is older than replay window")
    );
    vi.stubGlobal("fetch", fetchMock);
    let failRefresh = false;
    const onRefresh = vi.fn(async () => {
      if (failRefresh) throw new Error("snapshot unavailable");
    });

    const { result, unmount } = renderHook(() =>
      useLiveUpdates({
        enabled: true,
        onRefresh,
        options: hookOptions({ pollIntervalMs: 5_000, maxStreamFailures: 3 }),
      })
    );

    await flush();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(result.current.connection).toBe("polling");
    expect(result.current.lastEventId).toBeNull();
    expect(result.current.fallbackReason).toMatch(/cursor expired/i);
    expect(result.current.stale).toBe(false);
    expect(onRefresh).toHaveBeenCalledTimes(1);

    await advance(5_000);
    expect(onRefresh).toHaveBeenCalledTimes(2);
    expect(result.current.connection).toBe("polling");

    failRefresh = true;
    await advance(5_000);
    expect(result.current.connection).toBe("disconnected");
    expect(result.current.stale).toBe(true);
    expect(result.current.streamError).toBe("snapshot unavailable");

    failRefresh = false;
    await advance(5_000);
    expect(result.current.connection).toBe("polling");
    expect(result.current.stale).toBe(false);
    expect(onRefresh).toHaveBeenCalledTimes(4);
    unmount();
  });

  it("falls back to 5-second polling after repeated stream failures", async () => {
    const sse = createSseFetch(() => Promise.reject(new TypeError("network down")));
    vi.stubGlobal("fetch", sse.fetchMock);
    const onRefresh = vi.fn(async () => {});

    const { result, unmount } = renderHook(() =>
      useLiveUpdates({
        enabled: true,
        onRefresh,
        options: hookOptions({
          maxStreamFailures: 2,
          reconnectDelayMs: 50,
          pollIntervalMs: 5_000,
        }),
      })
    );

    await flush();
    expect(sse.fetchMock).toHaveBeenCalledTimes(1);
    expect(result.current.connection).toBe("reconnecting");
    expect(result.current.reconnectAttempts).toBe(1);

    await advance(50);
    expect(sse.fetchMock).toHaveBeenCalledTimes(2);
    expect(result.current.connection).toBe("polling");
    expect(result.current.fallbackReason).toMatch(/stream unavailable/i);
    expect(onRefresh).toHaveBeenCalledTimes(1);

    await advance(5_000);
    expect(onRefresh).toHaveBeenCalledTimes(2);
    expect(result.current.connection).toBe("polling");
    unmount();
  });

  it("marks stale without frames and clears stale on heartbeat", async () => {
    const sse = createSseFetch();
    vi.stubGlobal("fetch", sse.fetchMock);
    const onRefresh = vi.fn(async () => {});

    const { result, unmount } = renderHook(() =>
      useLiveUpdates({
        enabled: true,
        onRefresh,
        options: hookOptions({ staleAfterMs: 1_000 }),
      })
    );

    await flush();
    expect(result.current.connection).toBe("live");
    expect(result.current.stale).toBe(false);

    await advance(1_200);
    expect(result.current.stale).toBe(true);

    sse.latest().emit(
      `event: heartbeat\ndata: ${JSON.stringify(makeEvent({ event_type: "heartbeat", plan_version: null }))}\n\n`
    );
    await flush();
    expect(result.current.stale).toBe(false);

    await advance(1_200);
    expect(result.current.stale).toBe(true);
    unmount();
  });
});
