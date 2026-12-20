import { createBrowserRouter, Navigate } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { CopilotPage } from "./features/copilot/CopilotPage";
import { ForecastPage } from "./features/forecast/ForecastPage";
import { NotFoundPage } from "./features/not-found/NotFoundPage";
import { OrdersPage } from "./features/orders/OrdersPage";
import { OverviewPage } from "./features/overview/OverviewPage";
import { RidersPage } from "./features/riders/RidersPage";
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
      { path: "copilot", element: <CopilotPage /> },
      { path: "settings", element: <SettingsPage /> },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
]);
