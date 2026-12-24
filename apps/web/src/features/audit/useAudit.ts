import { useQuery } from "@tanstack/react-query";
import { apiClient, type ListAuditParams } from "../../api/client";
import { buildCsv } from "../../api/csv";
import type { AuditEntryDTO } from "../../api/types";

export function auditQueryKey(params?: ListAuditParams) {
  return [
    "audit",
    params?.store_id ?? "all",
    params?.actor_id ?? "",
    params?.action ?? "",
    params?.limit ?? 50,
  ] as const;
}

export function useAuditEntries(params?: ListAuditParams, enabled = true) {
  return useQuery({
    queryKey: auditQueryKey(params),
    queryFn: () => apiClient.listAudit(params),
    enabled,
    staleTime: 15_000,
    retry: false,
  });
}

export function exportAuditToCsv(entries: readonly AuditEntryDTO[]): string {
  const header = [
    "occurred_at",
    "actor_id",
    "actor_role",
    "store_id",
    "action",
    "resource_type",
    "resource_id",
    "correlation_id",
  ];
  const rows = entries.map((entry) => [
    entry.occurred_at,
    entry.actor_id,
    entry.actor_role,
    entry.store_id ?? "",
    entry.action,
    entry.resource_type,
    entry.resource_id,
    entry.correlation_id,
  ]);
  return buildCsv([header, ...rows]);
}
