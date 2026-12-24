import { useQuery } from "@tanstack/react-query";
import { apiClient } from "./client";
import type {
  AssignmentDTO,
  PlanCurrentResponse,
  UserRole,
  UUID,
} from "./types";

export const DISPATCH_ROLES: readonly UserRole[] = ["dispatcher", "admin"];
export const ADMIN_ROLES: readonly UserRole[] = ["admin"];

export function canDispatchWithRoles(roles: readonly UserRole[] | undefined): boolean {
  if (!roles) return false;
  return roles.some((role) => DISPATCH_ROLES.includes(role));
}

export function canAdminWithRoles(roles: readonly UserRole[] | undefined): boolean {
  if (!roles) return false;
  return roles.some((role) => ADMIN_ROLES.includes(role));
}

/**
 * Resolve the signed-in principal's roles from `/api/v1/auth/me`.
 *
 * This only shapes client-side affordances. Server-side RBAC (U05) remains
 * authoritative and rejects unauthorized mutations regardless of what the UI
 * renders.
 */
export function useAuthRoles(explicitRoles?: readonly UserRole[]) {
  const query = useQuery({
    queryKey: ["auth", "me"],
    queryFn: () => apiClient.authMe(),
    enabled: explicitRoles === undefined,
    staleTime: 60_000,
    retry: false,
  });

  const roles: readonly UserRole[] = explicitRoles ?? query.data?.roles ?? [];
  return {
    roles,
    principal: query.data ?? null,
    isLoading: explicitRoles === undefined && query.isLoading,
    error: explicitRoles === undefined ? query.error : null,
    refetch: query.refetch,
    canDispatch: canDispatchWithRoles(roles),
    canReadAudit: canDispatchWithRoles(roles),
    canAdmin: canAdminWithRoles(roles),
  };
}

export function useCurrentPlan(storeId?: UUID) {
  return useQuery({
    queryKey: ["plan", "current", storeId ?? "all"] as const,
    queryFn: () => apiClient.getCurrentPlan(storeId),
    staleTime: 15_000,
  });
}

export function resolvePlanVersion(data: PlanCurrentResponse | undefined): number {
  if (!data || data.status === "no_plan" || !data.plan) return 0;
  const version = data.plan.version;
  return Number.isInteger(version) && version >= 0 ? version : 0;
}

export function assignmentsFromPlan(
  data: PlanCurrentResponse | undefined
): AssignmentDTO[] {
  const assignments = data?.plan?.assignments;
  return Array.isArray(assignments) ? assignments : [];
}
