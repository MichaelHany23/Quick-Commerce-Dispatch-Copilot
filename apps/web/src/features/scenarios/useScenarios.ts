import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "../../api/client";
import type { ScenarioRunRequest, UUID } from "../../api/types";

export function scenariosQueryKey(storeId?: UUID) {
  return ["scenarios", storeId ?? "all"] as const;
}

export function useScenarios(storeId?: UUID) {
  return useQuery({
    queryKey: scenariosQueryKey(storeId),
    queryFn: () => apiClient.listScenarios(storeId),
    staleTime: 15_000,
  });
}

export function useRunScenario(storeId?: UUID) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: ScenarioRunRequest) => apiClient.runScenario(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: scenariosQueryKey(storeId) });
    },
  });
}
