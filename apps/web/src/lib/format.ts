const cairoTimeFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Africa/Cairo",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

const cairoShortTimeFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Africa/Cairo",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const cairoDateTimeFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Africa/Cairo",
  day: "2-digit",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

function toValidDate(value: string | number | Date): Date | null {
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatCairoClock(value: string | number | Date): string {
  const date = toValidDate(value);
  return date ? cairoTimeFormatter.format(date) : "--:--:--";
}

export function formatCairoTime(value: string | number | Date): string {
  const date = toValidDate(value);
  return date ? cairoShortTimeFormatter.format(date) : "--:--";
}

export function formatCairoDateTime(value: string | number | Date): string {
  const date = toValidDate(value);
  return date ? cairoDateTimeFormatter.format(date) : "-";
}

export function formatRelativeSeconds(value: string | number | Date, nowMs = Date.now()): string {
  const date = toValidDate(value);
  if (!date) return "-";
  const seconds = Math.max(0, Math.round((nowMs - date.getTime()) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ago`;
}

export function formatNumber(value: number): string {
  return new Intl.NumberFormat("en-US").format(value);
}

export function formatGrams(grams: number): string {
  if (grams >= 1000) {
    const kg = grams / 1000;
    return `${Number.isInteger(kg) ? kg : kg.toFixed(1)} kg`;
  }
  return `${grams} g`;
}

export function formatSeconds(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  const remaining = seconds % 60;
  return remaining ? `${minutes}m ${remaining}s` : `${minutes}m`;
}

const SOLVER_DISPLAY_NAMES: Record<string, string> = {
  ortools_vrptw: "OR-Tools VRPTW",
  ortools_cvrptw_v1: "OR-Tools VRPTW",
  nearest_available_rider: "Nearest Rider Baseline",
  fixed_zone_fcfs: "Fixed-Zone FCFS Baseline",
};

export function formatSolverName(solverName: string): string {
  const normalized = solverName.trim().toLowerCase();
  if (SOLVER_DISPLAY_NAMES[normalized]) {
    return SOLVER_DISPLAY_NAMES[normalized];
  }
  return solverName.replaceAll("_", " ");
}

export function shortId(id: string, length = 8): string {
  return id.slice(-length).toUpperCase();
}

export function createId(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}
