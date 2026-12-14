import { useQuery } from "@tanstack/react-query";
import type { KPIResponse, PlanCurrentResponse, ForecastResponse } from "../../api/types";
import { mockApiClient, type MockScenario } from "../../api/mock-adapter";

export interface OverviewData {
  kpis: KPIResponse;
  plan: PlanCurrentResponse;
  forecast: ForecastResponse;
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