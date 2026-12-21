import type { ProblemDetails, UUID } from "../../api/types";

/** A parsed Server-Sent Events frame. */
export interface SSEFrame {
  id: string | null;
  event: string;
  data: string;
  retry: number | null;
}

/** Non-2xx response returned before the SSE stream could be opened. */
export class SSEStreamError extends Error {
  constructor(
    public readonly status: number,
    public readonly problem: ProblemDetails | null,
    message: string
  ) {
    super(message);
    this.name = "SSEStreamError";
  }
}

export function isCursorExpiredError(error: unknown): boolean {
  return error instanceof SSEStreamError && error.status === 410;
}

function emptyFrameState(): {
  id: string | null;
  event: string;
  data: string[];
  retry: number | null;
} {
  return { id: null, event: "", data: [], retry: null };
}

/**
 * Incremental SSE parser following the text/event-stream field rules.
 *
 * Frames are dispatched on blank lines. Comment lines (starting with ':') are
 * ignored, multiple data lines are joined with '\n', and CRLF line endings are
 * accepted. Heartbeats without an id/data pair are not emitted as frames.
 */
export function createSseParser(): {
  push: (chunk: string) => SSEFrame[];
  finish: () => SSEFrame[];
} {
  let buffer = "";
  let state = emptyFrameState();

  function processLine(line: string, frames: SSEFrame[]): void {
    if (line === "") {
      if (state.data.length > 0) {
        frames.push({
          id: state.id,
          event: state.event || "message",
          data: state.data.join("\n"),
          retry: state.retry,
        });
      }
      state = emptyFrameState();
      return;
    }

    if (line.startsWith(":")) {
      return;
    }

    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) {
      value = value.slice(1);
    }

    if (field === "data") {
      state.data.push(value);
    } else if (field === "event") {
      state.event = value;
    } else if (field === "id") {
      if (!value.includes("\0")) {
        state.id = value;
      }
    } else if (field === "retry") {
      const parsed = Number.parseInt(value, 10);
      if (Number.isInteger(parsed) && parsed >= 0) {
        state.retry = parsed;
      }
    }
  }

  return {
    push(chunk: string): SSEFrame[] {
      if (!chunk) return [];
      buffer += chunk;
      const frames: SSEFrame[] = [];
      let lineEnd = buffer.indexOf("\n");
      while (lineEnd !== -1) {
        let line = buffer.slice(0, lineEnd);
        buffer = buffer.slice(lineEnd + 1);
        if (line.endsWith("\r")) {
          line = line.slice(0, -1);
        }
        processLine(line, frames);
        lineEnd = buffer.indexOf("\n");
      }
      return frames;
    },
    finish(): SSEFrame[] {
      buffer = "";
      state = emptyFrameState();
      return [];
    },
  };
}

function authHeaders(): Record<string, string> {
  try {
    const token = localStorage.getItem("auth_token");
    return token ? { Authorization: `Bearer ${token}` } : {};
  } catch {
    return {};
  }
}

async function readProblem(response: Response): Promise<ProblemDetails | null> {
  const contentType = response.headers.get("content-type") ?? "";
  if (!contentType.includes("json")) {
    return null;
  }
  try {
    return (await response.json()) as ProblemDetails;
  } catch {
    return null;
  }
}

export interface OpenSseStreamParams {
  storeId?: UUID;
  lastEventId?: string | null;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
}

async function* readSseFrames(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  signal?: AbortSignal
): AsyncGenerator<SSEFrame> {
  const decoder = new TextDecoder();
  const parser = createSseParser();
  try {
    while (!signal?.aborted) {
      const result = await reader.read();
      if (result.done) break;
      const chunk = typeof result.value === "string" ? result.value : decoder.decode(result.value, { stream: true });
      for (const frame of parser.push(chunk)) {
        yield frame;
      }
    }
  } finally {
    reader.releaseLock();
  }
}

/**
 * Open GET /api/v1/stream and yield parsed SSE frames.
 *
 * The caller owns reconnection and passes the last processed id back as
 * Last-Event-ID. HTTP failures raise SSEStreamError before any frame is read.
 */
export async function openSseStream({
  storeId,
  lastEventId,
  signal,
  fetchImpl = fetch,
}: OpenSseStreamParams): Promise<AsyncGenerator<SSEFrame>> {
  const baseUrl = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";
  const searchParams = new URLSearchParams();
  if (storeId) {
    searchParams.set("store_id", storeId);
  }
  const query = searchParams.toString();

  const headers: Record<string, string> = {
    Accept: "text/event-stream",
    ...authHeaders(),
  };
  if (lastEventId) {
    headers["Last-Event-ID"] = lastEventId;
  }

  const response = await fetchImpl(`${baseUrl}/api/v1/stream${query ? `?${query}` : ""}`, {
    method: "GET",
    headers,
    signal,
  });

  if (!response.ok) {
    const problem = await readProblem(response);
    throw new SSEStreamError(
      response.status,
      problem,
      problem?.detail || `Live stream request failed with status ${response.status}.`
    );
  }

  const reader = response.body?.getReader();
  if (!reader) {
    throw new SSEStreamError(503, null, "Live stream response did not include a body.");
  }

  return readSseFrames(reader, signal);
}
