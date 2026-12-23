import { APIError, getErrorMessage, isAPIError } from "./client";
import type { FieldError } from "./types";

export type ActionErrorKind =
  | "stale_plan_version"
  | "capacity_exceeded"
  | "forbidden"
  | "validation_error"
  | "other";

export interface ClassifiedActionError {
  kind: ActionErrorKind;
  status: number | null;
  code: string | null;
  message: string;
  detail: string;
  fieldErrors: FieldError[];
  requestId: string | null;
}

/**
 * Normalize an RFC 7807 Problem Details response into a typed UI error.
 *
 * The API's stable `code` is authoritative; HTTP status is only used as a
 * fallback when a code is absent. Non-API errors retain their message instead
 * of being converted into a fabricated success or a generic conflict.
 */
export function classifyActionError(error: unknown): ClassifiedActionError {
  if (isAPIError(error)) {
    return classifyProblem(error.problem, error.status);
  }

  return {
    kind: "other",
    status: null,
    code: null,
    message: getErrorMessage(error),
    detail: getErrorMessage(error),
    fieldErrors: [],
    requestId: null,
  };
}

function classifyProblem(
  problem: APIError["problem"],
  status: number
): ClassifiedActionError {
  const code = problem.code || null;
  let kind: ActionErrorKind = "other";
  if (code === "stale_plan_version") {
    kind = "stale_plan_version";
  } else if (code === "capacity_exceeded") {
    kind = "capacity_exceeded";
  } else if (code === "forbidden" || status === 403) {
    kind = "forbidden";
  } else if (code === "validation_error" || status === 422) {
    kind = "validation_error";
  }

  const detail = problem.detail || problem.title || getErrorMessage(new APIError(problem, status));
  return {
    kind,
    status,
    code,
    message: detail,
    detail,
    fieldErrors: problem.errors ?? [],
    requestId: problem.request_id ?? null,
  };
}
