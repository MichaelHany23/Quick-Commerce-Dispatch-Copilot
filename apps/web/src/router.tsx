import { createBrowserRouter } from "react-router-dom";
import { OverviewPage } from "./features/overview/OverviewPage";

export const router = createBrowserRouter([
  {
    path: "/",
    element: <OverviewPage />,
  },
  {
    path: "/overview",
    element: <OverviewPage />,
  },
  {
    path: "*",
    element: (
      <div className="flex items-center justify-center min-h-[60vh]">
        <div className="text-center">
          <h1 className="text-4xl font-bold text-foreground mb-2">404</h1>
          <p className="text-muted-foreground">Page not found</p>
        </div>
      </div>
    ),
  },
]);