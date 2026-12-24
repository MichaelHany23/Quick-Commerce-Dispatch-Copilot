import { createBrowserRouter, Navigate } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { AuditPage } from "./features/audit/AuditPage";
import { CopilotPage } from "./features/copilot/CopilotPage";
import { ForecastPage } from "./features/forecast/ForecastPage";
import { HealthPage } from "./features/health/HealthPage";
import { InsightsPage } from "./features/insights/InsightsPage";
import { NotFoundPage } from "./features/not-found/NotFoundPage";
import { OrdersPage } from "./features/orders/OrdersPage";
import { OverviewPage } from "./features/overview/OverviewPage";
import { RidersPage } from "./features/riders/RidersPage";
import { ScenariosPage } from "./features/scenarios/ScenariosPage";
import { SettingsPage } from "./features/settings/SettingsPage";

export const router = createBrowserRouter([
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: <Navigate to="/overview" replace /> },
      { path: "overview", element: <OverviewPage /> },
      { path: "orders", element: <OrdersPage /> },
      { path: "riders", element: <RidersPage /> },
      { path: "forecast", element: <ForecastPage /> },
      { path: "scenarios", element: <ScenariosPage /> },
      { path: "insights", element: <InsightsPage /> },
      { path: "copilot", element: <CopilotPage /> },
      { path: "health", element: <HealthPage /> },
      { path: "audit", element: <AuditPage /> },
      { path: "settings", element: <SettingsPage /> },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
]);
