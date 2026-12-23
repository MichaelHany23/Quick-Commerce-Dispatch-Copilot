import type { ReactNode } from "react";
import type { UserRole } from "../api/types";
import { en, useOptionalI18n, type TranslationKey } from "../i18n";

const VALID_ROLES: readonly UserRole[] = ["viewer", "dispatcher", "admin"];

export type RouteGuardErrorCode = "invalid_role" | "invalid_roles";

export class RouteGuardError extends Error {
  readonly code: RouteGuardErrorCode;

  constructor(code: RouteGuardErrorCode, message: string) {
    super(message);
    this.name = "RouteGuardError";
    this.code = code;
  }
}

export interface RouteGuardProps {
  allowedRoles: readonly UserRole[];
  principalRoles: readonly UserRole[];
  children: ReactNode;
  fallback?: ReactNode;
}

function validateRoles(roles: readonly UserRole[], propName: string): void {
  if (!Array.isArray(roles)) {
    throw new RouteGuardError("invalid_roles", `${propName} must be an array of roles.`);
  }
  for (const role of roles) {
    if (!VALID_ROLES.includes(role)) {
      throw new RouteGuardError(
        "invalid_role",
        `${propName} contains an unsupported role: ${String(role)}.`
      );
    }
  }
}

/**
 * Client-side route visibility guard for role-aware UI states.
 *
 * This only decides what the shell renders. API authorization (including the
 * authoritative role and store-scope checks delivered with U05) remains the
 * source of truth and must reject unauthorized requests server-side.
 */
export function RouteGuard({
  allowedRoles,
  principalRoles,
  children,
  fallback,
}: RouteGuardProps) {
  validateRoles(allowedRoles, "allowedRoles");
  validateRoles(principalRoles, "principalRoles");

  const i18n = useOptionalI18n();
  const t = (key: TranslationKey): string => (i18n ? i18n.t(key) : en[key]);

  const isAllowed = principalRoles.some((role) => allowedRoles.includes(role));
  if (isAllowed) {
    return <>{children}</>;
  }

  if (fallback !== undefined) {
    return <>{fallback}</>;
  }

  return (
    <section
      className="panel route-guard"
      role="alert"
      aria-live="assertive"
      data-testid="route-guard-denied"
    >
      <h2>{t("routeGuard.denied.title")}</h2>
      <p>{t("routeGuard.denied.message")}</p>
      <p className="muted-copy">{t("routeGuard.denied.serverAuthority")}</p>
    </section>
  );
}
