import { useQuery } from "@tanstack/react-query";
import { apiClient } from "../../api/client";
import { mockApiClient } from "../../api/mock-adapter";
import type { UUID } from "../../api/types";
import { usePrototype } from "../../app/PrototypeProvider";

export function useForecastData() {
  const { scenario } = usePrototype();
  return useQuery({
    queryKey: ["forecast", "prototype", scenario],
    queryFn: () => mockApiClient.getForecast(),
    staleTime: 30_000,
  });
}

export interface LiveForecastParams {
  storeId?: UUID;
  zoneId?: string;
  horizonMinutes?: number;
}

export function useLiveForecast(params: LiveForecastParams = {}) {
  return useQuery({
    queryKey: [
      "forecast",
      "live",
      params.storeId ?? "all",
      params.zoneId ?? "all",
      params.horizonMinutes ?? 120,
    ] as const,
    queryFn: () =>
      apiClient.getForecast({
        store_id: params.storeId,
        zone_id: params.zoneId,
        horizon_minutes: params.horizonMinutes,
      }),
    staleTime: 30_000,
  });
}

export function useLiveForecastActuals(storeId?: UUID, enabled = true) {
  return useQuery({
    queryKey: ["forecast", "actuals-kpis", storeId ?? "all"] as const,
    queryFn: () => {
      const to = new Date();
      const from = new Date(to.getTime() - 24 * 60 * 60 * 1000);
      return apiClient.getKPIs({
        store_id: storeId,
        from_utc: from.toISOString(),
        to_utc: to.toISOString(),
      });
    },
    enabled,
    staleTime: 60_000,
    retry: false,
  });
}
