import type {
  OrderListResponse,
  OrderResponse,
  OrderDetailResponse,
  RiderListResponse,
  RiderResponse,
  PlanCurrentResponse,
  PlanSummaryDTO,
  KPIResponse,
  ForecastResponse,
  JobStatusResponse,
  ReplanAcceptedResponse,
  AuthMeResponse,
  HealthResponse,
  ReadinessResponse,
  SSEEventData,
  UUID,
  GeoJSONPointDTO,
  AssignmentDTO,
  FreshnessStatus,
  RiderStatus,
  OrderStatus,
  VehicleType,
  RiderCapacityDTO,
  DegradedReason,
  OrderItemDTO,
} from "./types";

const STORE_ID = "550e8400-e29b-41d4-a716-446655440000" as UUID;
const RIDER_ID_1 = "660e8400-e29b-41d4-a716-446655440001" as UUID;
const RIDER_ID_2 = "660e8400-e29b-41d4-a716-446655440002" as UUID;
const RIDER_ID_3 = "660e8400-e29b-41d4-a716-446655440003" as UUID;
const RIDER_ID_4 = "660e8400-e29b-41d4-a716-446655440004" as UUID;
const RIDER_ID_5 = "660e8400-e29b-41d4-a716-446655440005" as UUID;
const ORDER_ID_1 = "770e8400-e29b-41d4-a716-446655440001" as UUID;
const ORDER_ID_2 = "770e8400-e29b-41d4-a716-446655440002" as UUID;
const ORDER_ID_3 = "770e8400-e29b-41d4-a716-446655440003" as UUID;
const ORDER_ID_4 = "770e8400-e29b-41d4-a716-446655440004" as UUID;
const ORDER_ID_5 = "770e8400-e29b-41d4-a716-446655440005" as UUID;
const ORDER_ID_6 = "770e8400-e29b-41d4-a716-446655440006" as UUID;
const ORDER_ID_7 = "770e8400-e29b-41d4-a716-446655440007" as UUID;
const ORDER_ID_8 = "770e8400-e29b-41d4-a716-446655440008" as UUID;
const PLAN_ID = "880e8400-e29b-41d4-a716-446655440001" as UUID;
const JOB_ID = "990e8400-e29b-41d4-a716-446655440001" as UUID;

const CAIRO_CENTER: GeoJSONPointDTO = {
  type: "Point",
  coordinates: [31.2357, 30.0444],
};

const CAIRO_NASR_CITY: GeoJSONPointDTO = {
  type: "Point",
  coordinates: [31.3517, 30.0625],
};

const CAIRO_MAADI: GeoJSONPointDTO = {
  type: "Point",
  coordinates: [31.2537, 29.9625],
};

const CAIRO_HELIOPOLIS: GeoJSONPointDTO = {
  type: "Point",
  coordinates: [31.322, 30.091],
};

const CAIRO_ZAMALEK: GeoJSONPointDTO = {
  type: "Point",
  coordinates: [31.216, 30.06],
};

const CAIRO_NEW_CAIRO: GeoJSONPointDTO = {
  type: "Point",
  coordinates: [31.47, 30.03],
};

const CAIRO_GIZA: GeoJSONPointDTO = {
  type: "Point",
  coordinates: [31.21, 29.99],
};

const CAIRO_SHUBRA: GeoJSONPointDTO = {
  type: "Point",
  coordinates: [31.245, 30.115],
};

const BASKET_ITEMS: OrderItemDTO[] = [
  { sku: "SKU001", name: "Bottled Water 1.5L", quantity: 2, unit_weight_g: 1500 },
  { sku: "SKU002", name: "Egyptian Bread", quantity: 1, unit_weight_g: 300 },
];

const SMALL_BASKET: OrderItemDTO[] = [
  { sku: "SKU004", name: "Fresh Milk 1L", quantity: 1, unit_weight_g: 1050 },
  { sku: "SKU002", name: "Egyptian Bread", quantity: 1, unit_weight_g: 300 },
];

const LARGE_BASKET: OrderItemDTO[] = [
  { sku: "SKU001", name: "Bottled Water 1.5L", quantity: 4, unit_weight_g: 1500 },
  { sku: "SKU005", name: "Rice 1kg", quantity: 2, unit_weight_g: 1000 },
  { sku: "SKU006", name: "Tomato Pack", quantity: 1, unit_weight_g: 500 },
];

function createOrder(
  id: UUID,
  location: GeoJSONPointDTO,
  status: OrderStatus = "created",
  priority: number = 1,
  items: OrderItemDTO[] = BASKET_ITEMS
): OrderResponse {
  const weightG = items.reduce((total, item) => total + item.quantity * item.unit_weight_g, 0);
  return {
    id,
    store_id: STORE_ID,
    customer_location: location,
    created_at: "2026-12-13T10:00:00Z",
    ready_at: "2026-12-13T10:05:00Z",
    promised_by: "2026-12-13T10:35:00Z",
    items,
    weight_g: weightG,
    status,
    priority,
  };
}

function createRider(
  id: UUID,
  location: GeoJSONPointDTO,
  status: RiderStatus = "available",
  options: {
    vehicleType?: VehicleType;
    isBusy?: boolean;
    activeOrdersCount?: number;
    activeWeightG?: number;
    capacity?: RiderCapacityDTO;
    activePlanId?: UUID | null;
  } = {}
): RiderResponse {
  const isBusy = options.isBusy ?? false;
  return {
    id,
    store_id: STORE_ID,
    vehicle_type: options.vehicleType ?? "scooter",
    capacity: options.capacity ?? { max_orders: 5, max_weight_g: 15000 },
    shift_start: "2026-12-13T08:00:00Z",
    shift_end: "2026-12-13T20:00:00Z",
    status,
    is_busy: isBusy,
    active_orders_count: options.activeOrdersCount ?? (isBusy ? 2 : 0),
    active_weight_g: options.activeWeightG ?? (isBusy ? 4500 : 0),
    current_location: location,
    active_plan_id: options.activePlanId ?? (isBusy ? PLAN_ID : null),
    location_updated_at: new Date(Date.now() - 15000).toISOString(),
  };
}

function createAssignment(
  orderId: UUID,
  riderId: UUID,
  sequence: number
): AssignmentDTO {
  return {
    plan_id: PLAN_ID,
    plan_version: 1,
    order_id: orderId,
    rider_id: riderId,
    sequence,
    planned_pickup_at: "2026-12-13T10:10:00Z",
    planned_delivery_at: "2026-12-13T10:30:00Z",
    explanation: {
      marginal_cost_s: 1200,
      next_best_rider_id: null,
      slack_s: 300,
      binding_constraints: ["capacity", "time_window"],
    },
  };
}

function createPlanSummary(): PlanSummaryDTO {
  return {
    id: PLAN_ID,
    store_id: STORE_ID,
    version: 1,
    created_at: "2026-12-13T10:00:00Z",
    trigger: "scheduled",
    status: "succeeded",
    degraded: false,
    degraded_reason: null,
    solver_name: "ortools_vrptw",
    solver_time_ms: 1500,
    input_event_watermark: 42,
    objective: {
      lateness_s: 120,
      travel_time_s: 7200,
      unassigned_count: 1,
      workload_imbalance_s: 180,
      total_cost: 7500,
    },
    assignments: [
      createAssignment(ORDER_ID_1, RIDER_ID_1, 1),
      createAssignment(ORDER_ID_2, RIDER_ID_1, 2),
      createAssignment(ORDER_ID_3, RIDER_ID_2, 1),
      createAssignment(ORDER_ID_5, RIDER_ID_3, 1),
    ],
    unassigned_orders: [
      {
        order_id: ORDER_ID_4,
        reason_code: "time_window_risk",
        detail: "High-priority order needs a feasible rider within the promise window",
      },
    ],
  };
}

export const mockData = {
  health: { status: "ok" } as HealthResponse,

  readiness: {
    status: "ready",
    database: "ok",
    worker_queue: "ok",
  } as ReadinessResponse,

  authMe: {
    actor_id: "user-001",
    roles: ["dispatcher"],
    store_ids: [STORE_ID],
    expires_at: new Date(Date.now() + 3600000).toISOString(),
  } as AuthMeResponse,

  orders: {
    populated: {
      items: [
        createOrder(ORDER_ID_1, CAIRO_NASR_CITY, "created", 1),
        createOrder(ORDER_ID_2, CAIRO_MAADI, "accepted", 2, SMALL_BASKET),
        createOrder(ORDER_ID_3, CAIRO_CENTER, "picked_up", 1),
        createOrder(ORDER_ID_4, CAIRO_HELIOPOLIS, "created", 3, LARGE_BASKET),
        createOrder(ORDER_ID_5, CAIRO_ZAMALEK, "accepted", 1, SMALL_BASKET),
        createOrder(ORDER_ID_6, CAIRO_NEW_CAIRO, "created", 2, LARGE_BASKET),
        createOrder(ORDER_ID_7, CAIRO_GIZA, "delivered", 1),
        createOrder(ORDER_ID_8, CAIRO_SHUBRA, "cancelled", 1, SMALL_BASKET),
      ],
      next_cursor: null,
    } as OrderListResponse,

    empty: {
      items: [],
      next_cursor: null,
    } as OrderListResponse,

    error: null,
  },

  orderDetail: {
    populated: {
      order: createOrder(ORDER_ID_1, CAIRO_NASR_CITY, "created", 1),
      assignment: createAssignment(ORDER_ID_1, RIDER_ID_1, 1),
      late_risk_score: 0.15,
    } as OrderDetailResponse,

    unassigned: {
      order: createOrder(ORDER_ID_1, CAIRO_NASR_CITY, "created", 1),
      assignment: null,
      late_risk_score: 0.85,
    } as OrderDetailResponse,
  },

  orderRisk: {
    [ORDER_ID_1]: 0.18,
    [ORDER_ID_2]: 0.42,
    [ORDER_ID_3]: 0.31,
    [ORDER_ID_4]: 0.86,
    [ORDER_ID_5]: 0.22,
    [ORDER_ID_6]: 0.57,
    [ORDER_ID_7]: 0.04,
    [ORDER_ID_8]: 0.0,
  } as Record<UUID, number>,

  riders: {
    populated: {
      items: [
        createRider(RIDER_ID_1, CAIRO_NASR_CITY, "available", {
          isBusy: true,
          activeOrdersCount: 2,
          activeWeightG: 3600,
        }),
        createRider(RIDER_ID_2, CAIRO_MAADI, "available"),
        createRider(RIDER_ID_3, CAIRO_HELIOPOLIS, "available", {
          vehicleType: "motorbike",
          capacity: { max_orders: 4, max_weight_g: 12000 },
        }),
        createRider(RIDER_ID_4, CAIRO_GIZA, "unavailable", {
          vehicleType: "scooter",
          capacity: { max_orders: 5, max_weight_g: 15000 },
        }),
        createRider(RIDER_ID_5, CAIRO_CENTER, "offline", {
          vehicleType: "bicycle",
          capacity: { max_orders: 3, max_weight_g: 8000 },
        }),
      ],
      next_cursor: null,
    } as RiderListResponse,

    empty: {
      items: [],
      next_cursor: null,
    } as RiderListResponse,
  },

  plan: {
    noPlan: {
      status: "no_plan",
      server_time: new Date().toISOString(),
      plan: null,
    } as PlanCurrentResponse,

    populated: {
      status: "succeeded",
      server_time: new Date().toISOString(),
      plan: createPlanSummary(),
    } as PlanCurrentResponse,

    degraded: {
      status: "degraded",
      server_time: new Date().toISOString(),
      plan: {
        ...createPlanSummary(),
        status: "degraded",
        degraded: true,
        degraded_reason: "timeout_incumbent" as DegradedReason,
      },
    } as PlanCurrentResponse,
  },

  kpis: {
    populated: {
      status: "ok",
      store_id: STORE_ID,
      plan_version: 1,
      from_utc: "2026-12-13T00:00:00Z",
      to_utc: "2026-12-13T23:59:59Z",
      total_orders: 150,
      delivered_orders: 135,
      late_orders: 12,
      on_time_rate: 0.91,
      avg_lateness_s: 420,
      total_distance_m: 450000,
      distance_per_order_m: 3333,
      rider_utilization: 0.72,
      freshness_status: "fresh" as FreshnessStatus,
      generated_at: new Date().toISOString(),
    } as KPIResponse,

    noData: {
      status: "no_data",
      store_id: STORE_ID,
      plan_version: null,
      from_utc: "2026-12-13T00:00:00Z",
      to_utc: "2026-12-13T23:59:59Z",
      total_orders: 0,
      delivered_orders: 0,
      late_orders: 0,
      on_time_rate: null,
      avg_lateness_s: null,
      total_distance_m: null,
      distance_per_order_m: null,
      rider_utilization: null,
      freshness_status: "missing" as FreshnessStatus,
      generated_at: new Date().toISOString(),
    } as KPIResponse,

    stale: {
      status: "ok",
      store_id: STORE_ID,
      plan_version: 1,
      from_utc: "2026-12-12T00:00:00Z",
      to_utc: "2026-12-12T23:59:59Z",
      total_orders: 140,
      delivered_orders: 125,
      late_orders: 18,
      on_time_rate: 0.87,
      avg_lateness_s: 580,
      total_distance_m: 420000,
      distance_per_order_m: 3360,
      rider_utilization: 0.68,
      freshness_status: "stale" as FreshnessStatus,
      generated_at: "2026-12-12T23:59:59Z",
    } as KPIResponse,
  },

  forecast: {
    populated: {
      model_version: "lightgbm_demand_v3",
      generated_at: new Date().toISOString(),
      freshness_status: "fresh" as FreshnessStatus,
      buckets: [
        {
          zone_id: "8928308280fffff",
          h3_resolution: 8,
          bucket_start: "2026-12-13T10:00:00Z",
          horizon_minutes: 60,
          yhat: 24.5,
          yhat_lower: 18.2,
          yhat_upper: 31.8,
        },
        {
          zone_id: "8928308280fffff",
          h3_resolution: 8,
          bucket_start: "2026-12-13T10:15:00Z",
          horizon_minutes: 60,
          yhat: 28.1,
          yhat_lower: 21.0,
          yhat_upper: 36.4,
        },
        {
          zone_id: "89283085c7fffff",
          h3_resolution: 8,
          bucket_start: "2026-12-13T10:00:00Z",
          horizon_minutes: 60,
          yhat: 15.3,
          yhat_lower: 10.5,
          yhat_upper: 21.2,
        },
        {
          zone_id: "89283085c7fffff",
          h3_resolution: 8,
          bucket_start: "2026-12-13T10:15:00Z",
          horizon_minutes: 60,
          yhat: 19.8,
          yhat_lower: 14.1,
          yhat_upper: 25.6,
        },
      ],
    } as ForecastResponse,

    empty: {
      model_version: null,
      generated_at: null,
      freshness_status: "missing" as FreshnessStatus,
      buckets: [],
    } as ForecastResponse,
  },

  job: {
    queued: {
      job_id: JOB_ID,
      job_type: "replan",
      store_id: STORE_ID,
      status: "queued",
      expected_plan_version: 1,
      result_plan_id: null,
      error_code: null,
      error_detail: null,
      attempts: 0,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    } as JobStatusResponse,

    running: {
      job_id: JOB_ID,
      job_type: "replan",
      store_id: STORE_ID,
      status: "running",
      expected_plan_version: 1,
      result_plan_id: null,
      error_code: null,
      error_detail: null,
      attempts: 1,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    } as JobStatusResponse,

    succeeded: {
      job_id: JOB_ID,
      job_type: "replan",
      store_id: STORE_ID,
      status: "succeeded",
      expected_plan_version: 1,
      result_plan_id: PLAN_ID,
      error_code: null,
      error_detail: null,
      attempts: 1,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    } as JobStatusResponse,

    failed: {
      job_id: JOB_ID,
      job_type: "replan",
      store_id: STORE_ID,
      status: "failed",
      expected_plan_version: 1,
      result_plan_id: null,
      error_code: "solver_timeout",
      error_detail: "Solver exceeded time limit without incumbent",
      attempts: 3,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    } as JobStatusResponse,
  },

  replanAccepted: {
    job_id: JOB_ID,
    status: "queued",
    store_id: STORE_ID,
    expected_plan_version: 1,
  } as ReplanAcceptedResponse,

  sseEvents: {
    orderCreated: {
      schema_version: 1,
      event_type: "order.created",
      occurred_at: new Date().toISOString(),
      store_id: STORE_ID,
      resource_id: ORDER_ID_1,
      plan_version: null,
      job_id: null,
    } as SSEEventData,

    planPublished: {
      schema_version: 1,
      event_type: "plan.published",
      occurred_at: new Date().toISOString(),
      store_id: STORE_ID,
      resource_id: PLAN_ID,
      plan_version: 2,
      job_id: JOB_ID,
    } as SSEEventData,
  },
};

export type MockScenario =
  | "populated"
  | "empty"
  | "error"
  | "loading"
  | "no_plan"
  | "degraded"
  | "stale";

export interface MockAdapterConfig {
  scenario: MockScenario;
  delayMs?: number;
  shouldFail?: boolean;
}

let currentConfig: MockAdapterConfig = { scenario: "populated" };

export function setMockScenario(scenario: MockScenario, options?: { delayMs?: number; shouldFail?: boolean }) {
  currentConfig = { scenario, ...options };
}

export function getMockScenario(): MockScenario {
  return currentConfig.scenario;
}

async function simulateDelay(): Promise<void> {
  if (currentConfig.delayMs) {
    await new Promise((resolve) => setTimeout(resolve, currentConfig.delayMs));
  }
  if (currentConfig.scenario === "error") {
    throw new Error("Mock API error");
  }
}

function populatedRiders(): RiderResponse[] {
  return mockData.riders.populated.items;
}

export const mockApiClient = {
  async health(): Promise<HealthResponse> {
    await simulateDelay();
    return mockData.health;
  },

  async readiness(): Promise<ReadinessResponse> {
    await simulateDelay();
    return mockData.readiness;
  },

  async authMe(): Promise<AuthMeResponse> {
    await simulateDelay();
    return mockData.authMe;
  },

  async listOrders(): Promise<OrderListResponse> {
    await simulateDelay();
    if (currentConfig.shouldFail) throw new Error("Mock network error");
    switch (currentConfig.scenario) {
      case "empty":
        return mockData.orders.empty;
      case "error":
        throw new Error("Mock API error");
      default:
        return mockData.orders.populated;
    }
  },

  async getOrder(orderId: UUID): Promise<OrderDetailResponse> {
    await simulateDelay();
    if (currentConfig.shouldFail) throw new Error("Mock network error");
    const order = mockData.orders.populated.items.find((item) => item.id === orderId);
    if (!order) {
      throw new Error("Order not found");
    }
    const plan = mockData.plan.populated.plan;
    const assignment = plan?.assignments.find((item) => item.order_id === orderId) ?? null;
    return {
      order,
      assignment,
      late_risk_score: mockData.orderRisk[orderId] ?? 0.2,
    };
  },

  async createOrder(): Promise<OrderResponse> {
    await simulateDelay();
    return mockData.orders.populated.items[0];
  },

  async updateOrderPriority(): Promise<OrderResponse> {
    await simulateDelay();
    return mockData.orders.populated.items[0];
  },

  async listRiders(): Promise<RiderListResponse> {
    await simulateDelay();
    if (currentConfig.shouldFail) throw new Error("Mock network error");
    switch (currentConfig.scenario) {
      case "empty":
        return mockData.riders.empty;
      default:
        return mockData.riders.populated;
    }
  },

  async setRiderAvailability(): Promise<RiderResponse> {
    await simulateDelay();
    return populatedRiders()[0];
  },

  async updateRiderCapacity(): Promise<RiderResponse> {
    await simulateDelay();
    return populatedRiders()[0];
  },

  async getCurrentPlan(): Promise<PlanCurrentResponse> {
    await simulateDelay();
    if (currentConfig.shouldFail) throw new Error("Mock network error");
    switch (currentConfig.scenario) {
      case "no_plan":
      case "empty":
        return mockData.plan.noPlan;
      case "degraded":
        return mockData.plan.degraded;
      default:
        return mockData.plan.populated;
    }
  },

  async replan(): Promise<ReplanAcceptedResponse> {
    await simulateDelay();
    return mockData.replanAccepted;
  },

  async getJob(): Promise<JobStatusResponse> {
    await simulateDelay();
    switch (currentConfig.scenario) {
      case "error":
        return mockData.job.failed;
      default:
        return mockData.job.succeeded;
    }
  },

  async getKPIs(): Promise<KPIResponse> {
    await simulateDelay();
    if (currentConfig.shouldFail) throw new Error("Mock network error");
    switch (currentConfig.scenario) {
      case "no_plan":
      case "empty":
        return mockData.kpis.noData;
      case "stale":
        return mockData.kpis.stale;
      default:
        return mockData.kpis.populated;
    }
  },

  async getForecast(): Promise<ForecastResponse> {
    await simulateDelay();
    if (currentConfig.shouldFail) throw new Error("Mock network error");
    switch (currentConfig.scenario) {
      case "empty":
        return mockData.forecast.empty;
      case "stale":
        return {
          ...mockData.forecast.populated,
          freshness_status: "stale" as FreshnessStatus,
        };
      case "degraded":
        return {
          ...mockData.forecast.populated,
          freshness_status: "baseline_fallback" as FreshnessStatus,
        };
      default:
        return mockData.forecast.populated;
    }
  },

  async *streamEvents(): AsyncGenerator<SSEEventData> {
    await simulateDelay();
    yield mockData.sseEvents.orderCreated;
    yield mockData.sseEvents.planPublished;
  },
};

export function createMockQueryKey(key: string[], scenario?: MockScenario) {
  return [...key, { scenario: scenario || currentConfig.scenario }];
}
