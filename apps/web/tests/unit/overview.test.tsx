import { render, screen, waitFor, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { OverviewPage } from "../../src/features/overview/OverviewPage";
import { LoadingState, LoadingSkeleton, ErrorState, EmptyState, EmptyOrdersState, EmptyPlanState, EmptyForecastState } from "../../src/components";
import { mockApiClient, setMockScenario } from "../../src/api/mock-adapter";
import { vi, describe, it, expect, beforeEach, afterEach } from "vitest";

const createWrapper = () => {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
    },
  });
  return ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
};

describe("Mock Adapter", () => {
  beforeEach(() => {
    setMockScenario("populated");
  });

  afterEach(() => {
    setMockScenario("populated");
  });

  it("returns populated KPIs by default", async () => {
    const kpis = await mockApiClient.getKPIs();
    expect(kpis.status).toBe("ok");
    expect(kpis.total_orders).toBe(150);
    expect(kpis.on_time_rate).toBe(0.91);
  });

  it("returns empty KPIs for empty scenario", async () => {
    setMockScenario("empty");
    const kpis = await mockApiClient.getKPIs();
    expect(kpis.status).toBe("no_data");
    expect(kpis.total_orders).toBe(0);
    expect(kpis.on_time_rate).toBeNull();
  });

  it("returns stale KPIs for stale scenario", async () => {
    setMockScenario("stale");
    const kpis = await mockApiClient.getKPIs();
    expect(kpis.freshness_status).toBe("stale");
  });

  it("returns no_plan for no_plan scenario", async () => {
    setMockScenario("no_plan");
    const plan = await mockApiClient.getCurrentPlan();
    expect(plan.status).toBe("no_plan");
    expect(plan.plan).toBeNull();
  });

  it("returns degraded plan for degraded scenario", async () => {
    setMockScenario("degraded");
    const plan = await mockApiClient.getCurrentPlan();
    expect(plan.status).toBe("degraded");
    expect(plan.plan?.degraded).toBe(true);
    expect(plan.plan?.degraded_reason).toBe("timeout_incumbent");
  });

  it("throws error for error scenario", async () => {
    setMockScenario("error");
    await expect(mockApiClient.getKPIs()).rejects.toThrow("Mock API error");
  });

  it("simulates delay when configured", async () => {
    setMockScenario("populated", { delayMs: 100 });
    const start = Date.now();
    await mockApiClient.getKPIs();
    const elapsed = Date.now() - start;
    expect(elapsed).toBeGreaterThanOrEqual(90);
  });
});

describe("LoadingState Component", () => {
  it("renders with default message", () => {
    render(<LoadingState />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading...");
    expect(screen.getByTestId("loading-state")).toBeInTheDocument();
  });

  it("renders with custom message", () => {
    render(<LoadingState message="Fetching data..." />);
    expect(screen.getByRole("status")).toHaveTextContent("Fetching data...");
  });

  it("renders with different sizes", () => {
    const { rerender } = render(<LoadingState size="sm" />);
    expect(screen.getByTestId("loading-state")).toBeInTheDocument();
    rerender(<LoadingState size="lg" />);
    expect(screen.getByTestId("loading-state")).toBeInTheDocument();
  });
});

describe("LoadingSkeleton Component", () => {
  it("renders text variant", () => {
    render(<LoadingSkeleton variant="text" count={2} />);
    expect(screen.getByTestId("loading-skeleton")).toBeInTheDocument();
  });

  it("renders kpi variant", () => {
    render(<LoadingSkeleton variant="kpi" count={3} />);
    expect(screen.getByTestId("loading-skeleton")).toBeInTheDocument();
  });

  it("renders card variant", () => {
    render(<LoadingSkeleton variant="card" count={1} />);
    expect(screen.getByTestId("loading-skeleton")).toBeInTheDocument();
  });
});

describe("ErrorState Component", () => {
  it("renders error message", () => {
    render(<ErrorState error="Something went wrong" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Something went wrong");
    expect(screen.getByTestId("error-state")).toBeInTheDocument();
  });

  it("renders retry button when onRetry provided", () => {
    const onRetry = vi.fn();
    render(<ErrorState error="Error" onRetry={onRetry} retryLabel="Try again" />);
    const button = screen.getByRole("button", { name: /try again/i });
    expect(button).toBeInTheDocument();
    button.click();
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("renders APIError with code and status", () => {
    const apiError = {
      type: "about:blank",
      title: "Not Found",
      status: 404,
      detail: "Resource not found",
      code: "not_found",
      request_id: "test-id",
      errors: [],
    };
    render(<ErrorState error={apiError} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Resource not found");
    expect(screen.getByRole("alert")).toHaveTextContent("Code: not_found");
    expect(screen.getByRole("alert")).toHaveTextContent("Status: 404");
  });

  it("renders nothing when error is null", () => {
    render(<ErrorState error={null} />);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("EmptyState Components", () => {
  it("renders EmptyState with title and description", () => {
    render(<EmptyState title="Empty" description="No data" />);
    expect(screen.getByTestId("empty-state")).toBeInTheDocument();
    expect(screen.getByText("Empty")).toBeInTheDocument();
    expect(screen.getByText("No data")).toBeInTheDocument();
  });

  it("renders EmptyOrdersState", () => {
    render(<EmptyOrdersState />);
    expect(screen.getByTestId("empty-orders-state")).toBeInTheDocument();
    expect(screen.getByText("No orders found")).toBeInTheDocument();
  });

  it("renders EmptyPlanState", () => {
    render(<EmptyPlanState />);
    expect(screen.getByTestId("empty-plan-state")).toBeInTheDocument();
    expect(screen.getByText("No active dispatch plan")).toBeInTheDocument();
  });

  it("renders EmptyForecastState", () => {
    render(<EmptyForecastState />);
    expect(screen.getByTestId("empty-forecast-state")).toBeInTheDocument();
    expect(screen.getByText("No forecast data available")).toBeInTheDocument();
  });

  it("renders EmptyKPIState", () => {
    render(<EmptyState title="No KPI data" description="No KPIs" />);
    expect(screen.getByText("No KPI data")).toBeInTheDocument();
  });
});

describe("OverviewPage - Mocked States", () => {
  beforeEach(() => {
    setMockScenario("populated", { delayMs: 0 });
  });

  afterEach(() => {
    setMockScenario("populated");
  });

  it("renders populated state with KPIs, plan, and forecast", async () => {
    render(<OverviewPage />, { wrapper: createWrapper() });

    await waitFor(() => {
      expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent("150");
      expect(screen.getByTestId("kpi-delivered")).toHaveTextContent("135");
      expect(screen.getByTestId("kpi-late")).toHaveTextContent("12");
      expect(screen.getByTestId("kpi-on-time")).toHaveTextContent("91.0%");
    });

    await waitFor(() => {
      expect(screen.getByTestId("plan-status-badge")).toHaveTextContent("succeeded");
    });

    await waitFor(() => {
      expect(screen.getByTestId("forecast-table")).toBeInTheDocument();
    });
  });

  it("renders empty state for KPIs when empty scenario", async () => {
    setMockScenario("empty");
    render(<OverviewPage />, { wrapper: createWrapper() });

    await waitFor(() => {
      expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent("0");
      expect(screen.getByTestId("kpi-on-time")).toHaveTextContent("—");
    });

    await waitFor(() => {
      expect(screen.getByTestId("plan-card-empty")).toBeInTheDocument();
    });
  });

  it("renders error state when error scenario", async () => {
    setMockScenario("error");
    render(<OverviewPage />, { wrapper: createWrapper() });

    await waitFor(() => {
      expect(screen.getByTestId("overview-error")).toBeInTheDocument();
      expect(
        screen.getAllByRole("alert").some((alert) => alert.textContent?.includes("Mock API error"))
      ).toBe(true);
    });
  });

  it("renders loading state when loading scenario", async () => {
    setMockScenario("loading", { delayMs: 2000 });
    render(<OverviewPage />, { wrapper: createWrapper() });

    expect(screen.getByTestId("loading-indicator")).toHaveTextContent("Simulating 2000ms delay...");
  });

  it("renders no_plan state", async () => {
    setMockScenario("no_plan");
    render(<OverviewPage />, { wrapper: createWrapper() });

    await waitFor(() => {
      expect(screen.getByTestId("plan-card-empty")).toBeInTheDocument();
      expect(screen.getByText("No active dispatch plan")).toBeInTheDocument();
    });
  });

  it("renders degraded plan state", async () => {
    setMockScenario("degraded");
    render(<OverviewPage />, { wrapper: createWrapper() });

    await waitFor(() => {
      expect(screen.getByTestId("plan-status-badge")).toHaveTextContent("degraded");
      expect(screen.getByText("Degraded: timeout_incumbent")).toBeInTheDocument();
    });
  });

  it("renders stale data indicator", async () => {
    setMockScenario("stale");
    render(<OverviewPage />, { wrapper: createWrapper() });

    await waitFor(() => {
      expect(screen.getByText("stale")).toBeInTheDocument();
    });
  });

  it("switches scenarios via selector", async () => {
    render(<OverviewPage />, { wrapper: createWrapper() });

    await waitFor(() => {
      expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent("150");
    });

    const selector = screen.getByTestId("scenario-selector") as HTMLSelectElement;
    act(() => {
      selector.value = "empty";
      selector.dispatchEvent(new Event("change", { bubbles: true }));
    });

    await waitFor(() => {
      expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent("0");
    });
  });
});

describe("Shell Smoke Test", () => {
  it("renders app without crashing", () => {
    render(<OverviewPage />, { wrapper: createWrapper() });
    expect(screen.getByTestId("overview-page")).toBeInTheDocument();
    expect(screen.getByText("Dispatch Overview")).toBeInTheDocument();
  });

  it("has proper HTML structure", () => {
    const root = document.createElement("div");
    root.id = "root";
    document.body.appendChild(root);
    render(<OverviewPage />, { wrapper: createWrapper(), container: root });
    expect(document.querySelector("html")).toBeInTheDocument();
    expect(document.querySelector("body")).toBeInTheDocument();
    expect(root).toBeInTheDocument();
  });
});