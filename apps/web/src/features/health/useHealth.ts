import { useQuery } from "@tanstack/react-query";
import { apiClient } from "../../api/client";

export function useHealthProbes() {
  const livenessQuery = useQuery({
    queryKey: ["health", "liveness"],
    queryFn: () => apiClient.health(),
    staleTime: 10_000,
    retry: false,
  });

  const readinessQuery = useQuery({
    queryKey: ["health", "readiness"],
    queryFn: () => apiClient.readiness(),
    staleTime: 10_000,
    retry: false,
  });

  const refresh = () => {
    void livenessQuery.refetch();
    void readinessQuery.refetch();
  };

  return {
    liveness: livenessQuery.data,
    readiness: readinessQuery.data,
    isLoading: livenessQuery.isLoading || readinessQuery.isLoading,
    isFetching: livenessQuery.isFetching || readinessQuery.isFetching,
    error: livenessQuery.error ?? readinessQuery.error,
    dataUpdatedAt: Math.max(
      livenessQuery.dataUpdatedAt,
      readinessQuery.dataUpdatedAt
    ),
    refresh,
  };
}
