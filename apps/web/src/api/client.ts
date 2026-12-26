import type {
  UUID,
  RiderListResponse,
  RiderResponse,
  RiderAvailabilityRequest,
  RiderCapacityPatchRequest,
  OrderListResponse,
  OrderResponse,
  OrderDetailResponse,
  OrderCreateRequest,
  OrderPriorityPatchRequest,
  PlanCurrentResponse,
  KPIResponse,
  ForecastResponse,
  JobStatusResponse,
  ReplanAcceptedResponse,
  ReplanRequest,
  AuthMeResponse,
  HealthResponse,
  ReadinessResponse,
  ProblemDetails,
  SSEEventData,
  ScenarioListResponse,
  ScenarioDetailResponse,
  ScenarioRunRequest,
  AuditListResponse,
  AdminSettingsDTO,
  AdminSettingsPatchRequest,
  CopilotMessageRequest,
  CopilotMessageResponse,
  CopilotConfirmRequest,
  CopilotConfirmResponse,
  CopilotUndoRequest,
  CopilotUndoResponse,
} from "./types";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

export class APIError extends Error {
  constructor(
    public readonly problem: ProblemDetails,
    public readonly status: number
  ) {
    super(problem.detail || problem.title);
    this.name = "APIError";
  }
}

async function handleResponse<T>(response: Response): Promise<T> {
  const contentType = response.headers.get("content-type");
  const isJson = contentType?.includes("application/json");
  const isProblem = contentType?.includes("application/problem+json");

  if (response.ok) {
    if (response.status === 204) {
      return undefined as T;
    }
    return isJson ? response.json() : (response.text() as Promise<T>);
  }

  let problem: ProblemDetails;
  if (isProblem || isJson) {
    problem = await response.json();
  } else {
    const text = await response.text();
    problem = {
      type: "about:blank",
      title: response.statusText,
      status: response.status,
      detail: text || "Unknown error",
      code: "unknown_error",
      request_id: crypto.randomUUID(),
      errors: [],
    };
  }
  throw new APIError(problem, response.status);
}

export const DEMO_ROLE_STORAGE_KEY = "dispatchiq-demo-role";
export type DemoRole = "viewer" | "dispatcher" | "admin";

export function getStoredDemoRole(): DemoRole {
  try {
    const raw = localStorage.getItem(DEMO_ROLE_STORAGE_KEY);
    if (raw === "viewer" || raw === "dispatcher" || raw === "admin") {
      return raw;
    }
  } catch {
    // Storage can be unavailable in restricted environments.
  }
  return "dispatcher";
}

export function setStoredDemoRole(role: DemoRole): void {
  try {
    localStorage.setItem(DEMO_ROLE_STORAGE_KEY, role);
  } catch {
    // In-memory state still works if storage is unavailable.
  }
}

export function getAuthHeaders(): Record<string, string> {
  try {
    const token = localStorage.getItem("auth_token");
    if (token) {
      return { Authorization: `Bearer ${token}` };
    }
    const storedDemoRole = localStorage.getItem(DEMO_ROLE_STORAGE_KEY);
    if (
      storedDemoRole === "viewer" ||
      storedDemoRole === "dispatcher" ||
      storedDemoRole === "admin"
    ) {
      return { "X-Demo-Role": storedDemoRole };
    }
  } catch {
    // Storage can be unavailable in restricted environments.
  }
  return {};
}

function getIdempotencyKey(): string {
  return crypto.randomUUID();
}

export interface ListOrdersParams {
  store_id?: UUID;
  status?: string;
  cursor?: string;
  limit?: number;
}

export interface ListRidersParams {
  store_id?: UUID;
  status?: string;
  cursor?: string;
  limit?: number;
}

export interface ListAuditParams {
  store_id?: UUID;
  actor_id?: string;
  action?: string;
  limit?: number;
}

async function sendRiderAvailability(
  riderId: UUID,
  data: RiderAvailabilityRequest,
  idempotencyKey?: string
): Promise<RiderResponse> {
  const response = await fetch(
    `${API_BASE_URL}/api/v1/riders/${riderId}/availability`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey || getIdempotencyKey(),
        ...getAuthHeaders(),
      },
      body: JSON.stringify(data),
    }
  );
  return handleResponse(response);
}

export const apiClient = {
  async health(): Promise<HealthResponse> {
    const response = await fetch(`${API_BASE_URL}/health`, {
      method: "GET",
      headers: { "Content-Type": "application/json" },
    });
    return handleResponse(response);
  },

  async readiness(): Promise<ReadinessResponse> {
    const response = await fetch(`${API_BASE_URL}/ready`, {
      method: "GET",
      headers: { "Content-Type": "application/json" },
    });
    return handleResponse(response);
  },

  async authMe(): Promise<AuthMeResponse> {
    const response = await fetch(`${API_BASE_URL}/api/v1/auth/me`, {
      method: "GET",
      headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    });
    return handleResponse(response);
  },

  async listOrders(params?: ListOrdersParams): Promise<OrderListResponse> {
    const searchParams = new URLSearchParams();
    if (params?.store_id) searchParams.set("store_id", params.store_id);
    if (params?.status) searchParams.set("status", params.status);
    if (params?.cursor) searchParams.set("cursor", params.cursor);
    if (params?.limit) searchParams.set("limit", String(params.limit));

    const response = await fetch(
      `${API_BASE_URL}/api/v1/orders?${searchParams.toString()}`,
      {
        method: "GET",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      }
    );
    return handleResponse(response);
  },

  async getOrder(orderId: UUID): Promise<OrderDetailResponse> {
    const response = await fetch(`${API_BASE_URL}/api/v1/orders/${orderId}`, {
      method: "GET",
      headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    });
    return handleResponse(response);
  },

  async createOrder(
    data: OrderCreateRequest,
    idempotencyKey?: string
  ): Promise<OrderResponse> {
    const response = await fetch(`${API_BASE_URL}/api/v1/orders`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey || getIdempotencyKey(),
        ...getAuthHeaders(),
      },
      body: JSON.stringify(data),
    });
    return handleResponse(response);
  },

  async updateOrderPriority(
    orderId: UUID,
    data: OrderPriorityPatchRequest,
    idempotencyKey?: string
  ): Promise<OrderResponse> {
    const response = await fetch(
      `${API_BASE_URL}/api/v1/orders/${orderId}/priority`,
      {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": idempotencyKey || getIdempotencyKey(),
          ...getAuthHeaders(),
        },
        body: JSON.stringify(data),
      }
    );
    return handleResponse(response);
  },

  async listRiders(params?: ListRidersParams): Promise<RiderListResponse> {
    const searchParams = new URLSearchParams();
    if (params?.store_id) searchParams.set("store_id", params.store_id);
    if (params?.status) searchParams.set("status", params.status);
    if (params?.cursor) searchParams.set("cursor", params.cursor);
    if (params?.limit) searchParams.set("limit", String(params.limit));

    const response = await fetch(
      `${API_BASE_URL}/api/v1/riders?${searchParams.toString()}`,
      {
        method: "GET",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      }
    );
    return handleResponse(response);
  },

  async updateRiderAvailability(
    riderId: UUID,
    data: RiderAvailabilityRequest,
    idempotencyKey?: string
  ): Promise<RiderResponse> {
    return sendRiderAvailability(riderId, data, idempotencyKey);
  },

  async setRiderAvailability(
    riderId: UUID,
    data: RiderAvailabilityRequest,
    idempotencyKey?: string
  ): Promise<RiderResponse> {
    return sendRiderAvailability(riderId, data, idempotencyKey);
  },

  async updateRiderCapacity(
    riderId: UUID,
    data: RiderCapacityPatchRequest,
    idempotencyKey?: string
  ): Promise<RiderResponse> {
    const response = await fetch(
      `${API_BASE_URL}/api/v1/riders/${riderId}/capacity`,
      {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": idempotencyKey || getIdempotencyKey(),
          ...getAuthHeaders(),
        },
        body: JSON.stringify(data),
      }
    );
    return handleResponse(response);
  },

  async getCurrentPlan(storeId?: UUID): Promise<PlanCurrentResponse> {
    const searchParams = new URLSearchParams();
    if (storeId) searchParams.set("store_id", storeId);

    const response = await fetch(
      `${API_BASE_URL}/api/v1/plan/current?${searchParams.toString()}`,
      {
        method: "GET",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      }
    );
    return handleResponse(response);
  },

  async replan(
    data: ReplanRequest,
    idempotencyKey?: string
  ): Promise<ReplanAcceptedResponse> {
    const response = await fetch(`${API_BASE_URL}/api/v1/plan/replan`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey || getIdempotencyKey(),
        ...getAuthHeaders(),
      },
      body: JSON.stringify(data),
    });
    return handleResponse(response);
  },

  async getJob(jobId: UUID): Promise<JobStatusResponse> {
    const response = await fetch(`${API_BASE_URL}/api/v1/jobs/${jobId}`, {
      method: "GET",
      headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    });
    return handleResponse(response);
  },

  async getKPIs(params: {
    from_utc: string;
    to_utc: string;
    store_id?: UUID;
    plan_version?: number;
  }): Promise<KPIResponse> {
    const searchParams = new URLSearchParams();
    searchParams.set("from_utc", params.from_utc);
    searchParams.set("to_utc", params.to_utc);
    if (params.store_id) searchParams.set("store_id", params.store_id);
    if (params.plan_version)
      searchParams.set("plan_version", String(params.plan_version));

    const response = await fetch(
      `${API_BASE_URL}/api/v1/kpis?${searchParams.toString()}`,
      {
        method: "GET",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      }
    );
    return handleResponse(response);
  },

  async getForecast(params?: {
    zone_id?: string;
    store_id?: UUID;
    start_utc?: string;
    horizon_minutes?: number;
  }): Promise<ForecastResponse> {
    const searchParams = new URLSearchParams();
    if (params?.zone_id) searchParams.set("zone_id", params.zone_id);
    if (params?.store_id) searchParams.set("store_id", params.store_id);
    if (params?.start_utc) searchParams.set("start_utc", params.start_utc);
    if (params?.horizon_minutes)
      searchParams.set("horizon_minutes", String(params.horizon_minutes));

    const query = searchParams.toString();
    const response = await fetch(
      `${API_BASE_URL}/api/v1/forecast${query ? `?${query}` : ""}`,
      {
        method: "GET",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      }
    );
    return handleResponse(response);
  },

  async listScenarios(storeId?: UUID): Promise<ScenarioListResponse> {
    const searchParams = new URLSearchParams();
    if (storeId) searchParams.set("store_id", storeId);
    const query = searchParams.toString();
    const response = await fetch(
      `${API_BASE_URL}/api/v1/scenarios${query ? `?${query}` : ""}`,
      {
        method: "GET",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      }
    );
    return handleResponse(response);
  },

  async runScenario(data: ScenarioRunRequest): Promise<ScenarioDetailResponse> {
    const response = await fetch(`${API_BASE_URL}/api/v1/scenarios/run`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
      },
      body: JSON.stringify(data),
    });
    return handleResponse(response);
  },

  async getScenario(scenarioId: UUID): Promise<ScenarioDetailResponse> {
    const response = await fetch(`${API_BASE_URL}/api/v1/scenarios/${scenarioId}`, {
      method: "GET",
      headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    });
    return handleResponse(response);
  },

  async listAudit(params?: ListAuditParams): Promise<AuditListResponse> {
    const searchParams = new URLSearchParams();
    if (params?.store_id) searchParams.set("store_id", params.store_id);
    if (params?.actor_id) searchParams.set("actor_id", params.actor_id);
    if (params?.action) searchParams.set("action", params.action);
    if (params?.limit) searchParams.set("limit", String(params.limit));
    const query = searchParams.toString();
    const response = await fetch(
      `${API_BASE_URL}/api/v1/audit${query ? `?${query}` : ""}`,
      {
        method: "GET",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      }
    );
    return handleResponse(response);
  },

  async getAdminSettings(): Promise<AdminSettingsDTO> {
    const response = await fetch(`${API_BASE_URL}/api/v1/admin/settings`, {
      method: "GET",
      headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    });
    return handleResponse(response);
  },

  async patchAdminSettings(
    data: AdminSettingsPatchRequest
  ): Promise<AdminSettingsDTO> {
    const response = await fetch(`${API_BASE_URL}/api/v1/admin/settings`, {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
      },
      body: JSON.stringify(data),
    });
    return handleResponse(response);
  },

  async copilotMessage(data: CopilotMessageRequest): Promise<CopilotMessageResponse> {
    const response = await fetch(`${API_BASE_URL}/api/v1/copilot/message`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
      },
      body: JSON.stringify(data),
    });
    return handleResponse(response);
  },

  async copilotConfirm(
    data: CopilotConfirmRequest,
    idempotencyKey?: string
  ): Promise<CopilotConfirmResponse> {
    const response = await fetch(`${API_BASE_URL}/api/v1/copilot/confirm`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey || getIdempotencyKey(),
        ...getAuthHeaders(),
      },
      body: JSON.stringify(data),
    });
    return handleResponse(response);
  },

  async copilotUndo(
    data: CopilotUndoRequest,
    idempotencyKey?: string
  ): Promise<CopilotUndoResponse> {
    const response = await fetch(`${API_BASE_URL}/api/v1/copilot/undo`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey || getIdempotencyKey(),
        ...getAuthHeaders(),
      },
      body: JSON.stringify(data),
    });
    return handleResponse(response);
  },

  async *streamEvents(params: {
    store_id?: UUID;
    lastEventId?: string;
    signal?: AbortSignal;
  }): AsyncGenerator<SSEEventData> {
    const searchParams = new URLSearchParams();
    if (params.store_id) searchParams.set("store_id", params.store_id);

    const headers: Record<string, string> = {
      Accept: "text/event-stream",
      ...getAuthHeaders(),
    };
    if (params.lastEventId) {
      headers["Last-Event-ID"] = params.lastEventId;
    }

    const response = await fetch(
      `${API_BASE_URL}/api/v1/stream?${searchParams.toString()}`,
      {
        method: "GET",
        headers,
        signal: params.signal,
      }
    );

    if (!response.ok) {
      const problem = await response.json();
      throw new APIError(problem, response.status);
    }

    const reader = response.body?.getReader();
    if (!reader) {
      throw new Error("No response body");
    }

    const decoder = new TextDecoder();
    let buffer = "";

    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() || "";

        for (const line of lines) {
          if (line.startsWith("data: ")) {
            const data = line.slice(6);
            if (data.trim()) {
              yield JSON.parse(data) as SSEEventData;
            }
          }
        }
      }
    } finally {
      reader.releaseLock();
    }
  },
};

export function isAPIError(error: unknown): error is APIError {
  return error instanceof APIError;
}

export function getErrorMessage(error: unknown): string {
  if (isAPIError(error)) {
    return error.problem.detail || error.problem.title;
  }
  if (error instanceof Error) {
    return error.message;
  }
  return "Unknown error";
}