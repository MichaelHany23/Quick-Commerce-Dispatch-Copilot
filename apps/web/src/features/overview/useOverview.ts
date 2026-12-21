import { useQuery } from "@tanstack/react-query";
import { apiClient } from "../../api/client";
import { mockApiClient, type MockScenario } from "../../api/mock-adapter";
import type {
  ForecastResponse,
  KPIResponse,
  OrderResponse,
  PlanCurrentResponse,
  UUID,
} from "../../api/types";

export interface OverviewData {
  kpis: KPIResponse;
  plan: PlanCurrentResponse;
  forecast: ForecastResponse;
}

export interface LiveOverviewSnapshot {
  orders: OrderResponse[];
  plan: PlanCurrentResponse;
  kpis: KPIResponse;
}

export function useOverview(scenario?: MockScenario) {
  const queryKey = ["overview", scenario || "populated"];

  return useQuery<OverviewData>({
    queryKey,
    queryFn: async () => {
      const [kpis, plan, forecast] = await Promise.all([
        mockApiClient.getKPIs(),
        mockApiClient.getCurrentPlan(),
        mockApiClient.getForecast(),
      ]);
      return { kpis, plan, forecast };
    },
    staleTime: 30_000,
  });
}

export function useKPIs(scenario?: MockScenario) {
  return useQuery({
    queryKey: ["kpis", scenario || "populated"],
    queryFn: () => mockApiClient.getKPIs(),
    staleTime: 30_000,
  });
}

export function useCurrentPlan(scenario?: MockScenario) {
  return useQuery({
    queryKey: ["plan", scenario || "populated"],
    queryFn: () => mockApiClient.getCurrentPlan(),
    staleTime: 30_000,
  });
}

export function useForecast(scenario?: MockScenario) {
  return useQuery({
    queryKey: ["forecast", scenario || "populated"],
    queryFn: () => mockApiClient.getForecast(),
    staleTime: 30_000,
  });
}

function parseTimestamp(value: string): number | null {
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * Derive an explicit UTC KPI window from the loaded orders.
 *
 * Using the order data's own time span keeps seeded historical demo days
 * queryable. A zero-order day falls back to the trailing 24 hours ending at
 * `now`, so the KPI endpoint returns an explicit no_data response.
 */
export function resolveKpiWindow(
  orders: readonly OrderResponse[],
  now: Date = new Date()
): { from_utc: string; to_utc: string } {
  let min: number | null = null;
  let max: number | null = null;

  for (const order of orders) {
    for (const raw of [order.created_at, order.promised_by]) {
      const parsed = parseTimestamp(raw);
      if (parsed === null) continue;
      min = min === null ? parsed : Math.min(min, parsed);
      max = max === null ? parsed : Math.max(max, parsed);
    }
  }

  if (min === null || max === null) {
    const to = now.getTime();
    const from = to - 24 * 60 * 60 * 1000;
    return {
      from_utc: new Date(from).toISOString(),
      to_utc: new Date(to).toISOString(),
    };
  }

  const effectiveMax = max > min ? max : min + 60_000;
  return {
    from_utc: new Date(min).toISOString(),
    to_utc: new Date(effectiveMax).toISOString(),
  };
}

const MAX_OVERVIEW_ORDER_PAGES = 8;
const OVERVIEW_ORDER_PAGE_SIZE = 200;

async function listBoundedOverviewOrders(storeId?: UUID): Promise<OrderResponse[]> {
  const collected: OrderResponse[] = [];
  const seenCursors = new Set<string>();
  let cursor: string | undefined;

  for (let page = 0; page < MAX_OVERVIEW_ORDER_PAGES; page += 1) {
    const response = await apiClient.listOrders({
      store_id: storeId,
      cursor,
      limit: OVERVIEW_ORDER_PAGE_SIZE,
    });
    collected.push(...response.items);
    const nextCursor = response.next_cursor;
    if (!nextCursor || seenCursors.has(nextCursor)) {
      break;
    }
    seenCursors.add(nextCursor);
    cursor = nextCursor;
  }

  return collected;
}

export async function fetchLiveOverviewSnapshot(
  storeId?: UUID
): Promise<LiveOverviewSnapshot> {
  const orders = await listBoundedOverviewOrders(storeId);
  const window = resolveKpiWindow(orders, new Date());
  const [plan, kpis] = await Promise.all([
    apiClient.getCurrentPlan(storeId),
    apiClient.getKPIs({
      from_utc: window.from_utc,
      to_utc: window.to_utc,
      store_id: storeId,
    }),
  ]);
  return {
    orders,
    plan,
    kpis,
  };
}

export function useLiveOverview(storeId: UUID | undefined, enabled: boolean) {
  return useQuery<LiveOverviewSnapshot>({
    queryKey: ["overview", "live", storeId ?? "all"],
    queryFn: () => fetchLiveOverviewSnapshot(storeId),
    enabled,
    staleTime: 0,
    retry: 1,
  });
}
