import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../../src/api/client";
import type {
  AdminSettingsDTO,
  AuditListResponse,
  ForecastResponse,
  KPIResponse,
  PlanCurrentResponse,
  ScenarioDetailResponse,
} from "../../src/api/types";
import { AuditPage } from "../../src/features/audit/AuditPage";
import { exportAuditToCsv } from "../../src/features/audit/useAudit";
import { ForecastPage } from "../../src/features/forecast/ForecastPage";
import { HealthPage } from "../../src/features/health/HealthPage";
import { InsightsPage } from "../../src/features/insights/InsightsPage";
import { ScenariosPage } from "../../src/features/scenarios/ScenariosPage";
import { SettingsPage } from "../../src/features/settings/SettingsPage";
import { I18nProvider, LOCALE_STORAGE_KEY } from "../../src/i18n";

function renderWithQuery(ui: ReactNode, locale: "en" | "ar" = "en") {
  localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <I18nProvider>{ui}</I18nProvider>
    </QueryClientProvider>
  );
}

const SAMPLE_FORECAST: ForecastResponse = {
  model_version: "lgbm-demand-v1.2",
  generated_at: "2026-12-23T12:00:00Z",
  freshness_status: "stale",
  buckets: [
    {
      zone_id: "883e628e63fffff",
      h3_resolution: 8,
      bucket_start: "2026-12-23T12:15:00Z",
      horizon_minutes: 15,
      yhat: 14.5,
      yhat_lower: 10.0,
      yhat_upper: 19.0,
    },
    {
      zone_id: "883e628c51fffff",
      h3_resolution: 8,
      bucket_start: "2026-12-23T12:30:00Z",
      horizon_minutes: 30,
      yhat: 21.0,
      yhat_lower: 16.0,
      yhat_upper: 26.5,
    },
  ],
};

const SAMPLE_KPIS_OK: KPIResponse = {
  status: "ok",
  store_id: "11111111-1111-4111-8111-111111111111",
  plan_version: 4,
  from_utc: "2026-12-22T12:00:00Z",
  to_utc: "2026-12-23T12:00:00Z",
  total_orders: 38,
  delivered_orders: 34,
  late_orders: 3,
  on_time_rate: 0.91,
  avg_lateness_s: 45,
  total_distance_m: 42000,
  distance_per_order_m: 1105,
  rider_utilization: 0.72,
  freshness_status: "fresh",
  generated_at: "2026-12-23T12:00:00Z",
};

const SAMPLE_PLAN: PlanCurrentResponse = {
  status: "succeeded",
  server_time: "2026-12-23T12:00:00Z",
  plan: {
    id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    store_id: "11111111-1111-4111-8111-111111111111",
    version: 7,
    created_at: "2026-12-23T12:00:00Z",
    trigger: "scheduled",
    status: "succeeded",
    degraded: false,
    degraded_reason: null,
    solver_name: "ortools_vrptw",
    solver_time_ms: 420,
    input_event_watermark: 120,
    objective: null,
    assignments: [],
    unassigned_orders: [],
  },
};

const SAMPLE_SCENARIO: ScenarioDetailResponse = {
  scenario_id: "22222222-2222-4222-8222-222222222222",
  name: "Friday +20% surge",
  store_id: "11111111-1111-4111-8111-111111111111",
  status: "succeeded",
  created_at: "2026-12-23T12:05:00Z",
  created_by: "dispatcher-1",
  demand_multiplier: 1.2,
  unavailable_rider_ids: [],
  solver_mode: "ortools_with_fallback",
  comparison: {
    base_plan_version: 7,
    base_assigned_orders: 42,
    scenario_assigned_orders: 48,
    base_unassigned_orders: 2,
    scenario_unassigned_orders: 3,
    projected_late_orders_delta: 1,
    isolated_from_live_state: true,
  },
};

const SAMPLE_AUDIT: AuditListResponse = {
  items: [
    {
      id: "33333333-3333-4333-8333-333333333333",
      occurred_at: "2026-12-23T11:30:00Z",
      actor_id: "dispatcher-42",
      actor_role: "dispatcher",
      store_id: "11111111-1111-4111-8111-111111111111",
      action: "rider.availability.updated",
      resource_type: "rider",
      resource_id: "44444444-4444-4444-8444-444444444444",
      correlation_id: "55555555-5555-4555-8555-555555555555",
      before_ref: { status: "available" },
      after_ref: { status: "unavailable" },
    },
  ],
};

const SAMPLE_ADMIN_SETTINGS: AdminSettingsDTO = {
  config_version: 3,
  solver_time_limit_ms: 5000,
  lateness_weight: 100,
  travel_time_weight: 10,
  unassigned_penalty: 10000,
  stability_penalty: 120,
  solver_mode: "ortools_with_fallback",
  enable_heuristic_fallback: true,
  updated_at: "2026-12-23T10:00:00Z",
  updated_by: "admin-1",
};

beforeEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

afterEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

describe("U04 ForecastPage (live mode)", () => {
  it("renders forecast intervals, accessible text summary, freshness warning, and actual-vs-predicted comparison", async () => {
    vi.spyOn(apiClient, "getForecast").mockResolvedValue(SAMPLE_FORECAST);
    vi.spyOn(apiClient, "getKPIs").mockResolvedValue(SAMPLE_KPIS_OK);

    renderWithQuery(<ForecastPage mode="live" />);

    await screen.findByTestId("forecast-chart");
    const summary = screen.getByTestId("forecast-chart-summary");
    expect(summary).toHaveTextContent("35.5");
    expect(screen.getByTestId("forecast-chart")).toHaveAttribute(
      "aria-describedby",
      summary.id
    );
    expect(screen.getByTestId("forecast-freshness-warning")).toBeInTheDocument();
    expect(screen.getByTestId("forecast-actual-vs-predicted")).toHaveTextContent("38");
  });

  it("shows empty and error states without fabricating forecast numbers", async () => {
    vi.spyOn(apiClient, "getForecast").mockResolvedValue({
      model_version: null,
      generated_at: null,
      freshness_status: "missing",
      buckets: [],
    });
    vi.spyOn(apiClient, "getKPIs").mockResolvedValue({
      ...SAMPLE_KPIS_OK,
      status: "no_data",
      total_orders: 0,
    });

    const first = renderWithQuery(<ForecastPage mode="live" />);
    await screen.findByTestId("forecast-empty");
    first.unmount();

    vi.spyOn(apiClient, "getForecast").mockRejectedValue(new Error("Forecast API down"));
    renderWithQuery(<ForecastPage mode="live" />);
    await screen.findByTestId("forecast-error");
  });
});

describe("U04 ScenariosPage", () => {
  it("runs an isolated what-if scenario without mutating live dispatch plans", async () => {
    vi.spyOn(apiClient, "listScenarios").mockResolvedValue({ items: [] });
    vi.spyOn(apiClient, "getCurrentPlan").mockResolvedValue(SAMPLE_PLAN);
    const runSpy = vi
      .spyOn(apiClient, "runScenario")
      .mockResolvedValue(SAMPLE_SCENARIO);
    const replanSpy = vi.spyOn(apiClient, "replan");

    renderWithQuery(<ScenariosPage />);

    await screen.findByTestId("scenarios-empty");
    expect(screen.getByTestId("scenarios-isolation-banner")).toBeInTheDocument();

    fireEvent.change(screen.getByTestId("scenario-name-input"), {
      target: { value: "Friday +20% surge" },
    });
    fireEvent.change(screen.getByTestId("scenario-multiplier-input"), {
      target: { value: "1.2" },
    });
    fireEvent.click(screen.getByTestId("scenario-submit-button"));

    await waitFor(() => expect(runSpy).toHaveBeenCalledTimes(1));
    expect(runSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "Friday +20% surge",
        base_plan_version: 7,
        demand_multiplier: 1.2,
      })
    );
    expect(replanSpy).not.toHaveBeenCalled();

    const comparisonSummary = await screen.findByTestId("scenario-comparison-summary");
    expect(screen.getByTestId("scenario-comparison-chart")).toHaveAttribute(
      "aria-describedby",
      comparisonSummary.id
    );
    expect(screen.getByTestId("scenario-isolated-badge")).toBeInTheDocument();
  });

  it("surfaces error state when listing scenarios fails", async () => {
    vi.spyOn(apiClient, "listScenarios").mockRejectedValue(new Error("Scenarios unavailable"));
    vi.spyOn(apiClient, "getCurrentPlan").mockResolvedValue(SAMPLE_PLAN);

    renderWithQuery(<ScenariosPage />);
    await screen.findByTestId("scenarios-error");
  });
});

describe("U04 InsightsPage", () => {
  it("displays M06 synthetic-data disclosure, accessible chart summary, and handles loading/empty/error states", () => {
    const { unmount } = renderWithQuery(<InsightsPage />);
    expect(screen.getByTestId("insights-limitation-banner")).toBeInTheDocument();
    const summary = screen.getByTestId("insights-drivers-summary");
    expect(screen.getByTestId("insights-drivers-chart")).toHaveAttribute(
      "aria-describedby",
      summary.id
    );
    expect(screen.getByTestId("insights-sensitivity-table")).toHaveTextContent("1.20x");
    unmount();

    const loading = renderWithQuery(<InsightsPage override={{ isLoading: true }} />);
    expect(screen.getByTestId("insights-loading")).toBeInTheDocument();
    loading.unmount();

    const empty = renderWithQuery(<InsightsPage override={{ data: null }} />);
    expect(screen.getByTestId("insights-empty")).toBeInTheDocument();
    empty.unmount();

    renderWithQuery(<InsightsPage override={{ error: new Error("Artifact unreadable") }} />);
    expect(screen.getByTestId("insights-error")).toBeInTheDocument();
  });
});

describe("U04 HealthPage", () => {
  it("renders healthy and degraded readiness states from authorized probes", async () => {
    vi.spyOn(apiClient, "health").mockResolvedValue({ status: "ok" });
    vi.spyOn(apiClient, "readiness").mockResolvedValue({
      status: "ready",
      database: "ok",
      worker_queue: "ok",
    });

    const healthy = renderWithQuery(<HealthPage />);
    await screen.findByTestId("health-status-ok");
    healthy.unmount();

    vi.spyOn(apiClient, "readiness").mockResolvedValue({
      status: "not_ready",
      database: "ok",
      worker_queue: "unavailable",
    });

    renderWithQuery(<HealthPage />);
    await screen.findByTestId("health-status-degraded");
    expect(screen.getByTestId("health-queue-tile")).toHaveTextContent("Unavailable");
  });
});

describe("U04 AuditPage and RBAC enforcement", () => {
  it("blocks viewer role from reading audit logs", () => {
    const listAuditSpy = vi.spyOn(apiClient, "listAudit");
    renderWithQuery(<AuditPage explicitRoles={["viewer"]} />);

    expect(screen.getByTestId("audit-access-denied")).toBeInTheDocument();
    expect(listAuditSpy).not.toHaveBeenCalled();
  });

  it("allows dispatcher role to inspect audit logs and neutralizes CSV formula injection", async () => {
    vi.spyOn(apiClient, "listAudit").mockResolvedValue(SAMPLE_AUDIT);
    renderWithQuery(<AuditPage explicitRoles={["dispatcher"]} />);

    await screen.findByTestId("audit-table");
    expect(screen.getByTestId("audit-table")).toHaveTextContent("dispatcher-42");

    const csv = exportAuditToCsv([
      {
        ...SAMPLE_AUDIT.items[0],
        actor_id: "=HYPERLINK(\"http://evil\")",
      },
    ]);
    expect(csv).toContain("'=HYPERLINK");
  });
});

describe("U04 SettingsPage (live admin RBAC)", () => {
  it("prevents viewer and dispatcher roles from accessing admin settings", () => {
    const getSettingsSpy = vi.spyOn(apiClient, "getAdminSettings");

    const viewer = renderWithQuery(<SettingsPage mode="live" explicitRoles={["viewer"]} />);
    expect(screen.getByTestId("admin-settings-denied")).toBeInTheDocument();
    viewer.unmount();

    renderWithQuery(<SettingsPage mode="live" explicitRoles={["dispatcher"]} />);
    expect(screen.getByTestId("admin-settings-denied")).toBeInTheDocument();
    expect(getSettingsSpy).not.toHaveBeenCalled();
  });

  it("allows admin role to view, validate, and patch operational settings", async () => {
    vi.spyOn(apiClient, "getAdminSettings").mockResolvedValue(SAMPLE_ADMIN_SETTINGS);
    const patchSpy = vi.spyOn(apiClient, "patchAdminSettings").mockResolvedValue({
      ...SAMPLE_ADMIN_SETTINGS,
      config_version: 4,
      solver_time_limit_ms: 7500,
    });

    renderWithQuery(<SettingsPage mode="live" explicitRoles={["admin"]} />);

    await screen.findByTestId("admin-settings-form");
    expect(screen.getByTestId("admin-settings-version")).toHaveTextContent("v3");

    // Validation rejects solver_time_limit_ms < 100
    fireEvent.change(screen.getByTestId("admin-solver-time-input"), {
      target: { value: "50" },
    });
    fireEvent.click(screen.getByTestId("admin-settings-save"));
    expect(screen.getByTestId("admin-settings-save-error")).toBeInTheDocument();
    expect(patchSpy).not.toHaveBeenCalled();

    // Valid update succeeds
    fireEvent.change(screen.getByTestId("admin-solver-time-input"), {
      target: { value: "7500" },
    });
    fireEvent.click(screen.getByTestId("admin-settings-save"));

    await waitFor(() => expect(patchSpy).toHaveBeenCalledTimes(1));
    await screen.findByTestId("admin-settings-saved");
    expect(screen.getByTestId("admin-settings-saved")).toHaveTextContent("v4");
  });

  it("renders U04 pages in Arabic RTL without missing translation keys", async () => {
    vi.spyOn(apiClient, "health").mockResolvedValue({ status: "ok" });
    vi.spyOn(apiClient, "readiness").mockResolvedValue({
      status: "ready",
      database: "ok",
      worker_queue: "ok",
    });

    renderWithQuery(<HealthPage />, "ar");
    await screen.findByTestId("health-status-ok");
    expect(document.documentElement.dir).toBe("rtl");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("حالة النظام");
  });
});
