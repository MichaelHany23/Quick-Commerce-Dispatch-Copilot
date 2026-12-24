import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "../../api/client";
import type { AdminSettingsPatchRequest } from "../../api/types";

export const ADMIN_SETTINGS_QUERY_KEY = ["admin", "settings"] as const;

export function useAdminSettings(enabled = true) {
  return useQuery({
    queryKey: ADMIN_SETTINGS_QUERY_KEY,
    queryFn: () => apiClient.getAdminSettings(),
    enabled,
    staleTime: 30_000,
    retry: false,
  });
}

export function usePatchAdminSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (patch: AdminSettingsPatchRequest) =>
      apiClient.patchAdminSettings(patch),
    onSuccess: (updated) => {
      queryClient.setQueryData(ADMIN_SETTINGS_QUERY_KEY, updated);
    },
  });
}
