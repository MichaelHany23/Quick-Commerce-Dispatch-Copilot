import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "../../api/client";
import type {
  CopilotConfirmRequest,
  CopilotMessageRequest,
  CopilotUndoRequest,
  UUID,
} from "../../api/types";

export function useCopilotMessage() {
  return useMutation({
    mutationFn: (request: CopilotMessageRequest) => apiClient.copilotMessage(request),
  });
}

export function useCopilotConfirm(storeId?: UUID) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      request,
      idempotencyKey,
    }: {
      request: CopilotConfirmRequest;
      idempotencyKey?: string;
    }) => apiClient.copilotConfirm(request, idempotencyKey),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["plan", "current", storeId ?? "all"] });
      void queryClient.invalidateQueries({ queryKey: ["orders", "live", storeId ?? "all"] });
      void queryClient.invalidateQueries({ queryKey: ["riders", "live", storeId ?? "all"] });
      void queryClient.invalidateQueries({ queryKey: ["audit"] });
    },
  });
}

export function useCopilotUndo(storeId?: UUID) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      request,
      idempotencyKey,
    }: {
      request: CopilotUndoRequest;
      idempotencyKey?: string;
    }) => apiClient.copilotUndo(request, idempotencyKey),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["plan", "current", storeId ?? "all"] });
      void queryClient.invalidateQueries({ queryKey: ["orders", "live", storeId ?? "all"] });
      void queryClient.invalidateQueries({ queryKey: ["riders", "live", storeId ?? "all"] });
      void queryClient.invalidateQueries({ queryKey: ["audit"] });
    },
  });
}
