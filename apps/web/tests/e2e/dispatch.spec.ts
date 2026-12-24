import { expect, test } from "@playwright/test";
import {
  ORDER_ID,
  expectNoCriticalA11yViolations,
  mockDispatchApi,
} from "./fixtures";

test.describe("U06 Dispatch, confirmed action conflict, and scenario flows", () => {
  test("loads overview and map cleanly without critical accessibility issues", async ({
    page,
  }) => {
    await mockDispatchApi(page, { roles: ["dispatcher"] });

    await page.goto("/overview");
    await expect(page.getByTestId("app-shell")).toBeVisible();
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expectNoCriticalA11yViolations(page);
  });

  test("handles stale 409 plan conflict on confirmed order priority change, then succeeds after reload", async ({
    page,
  }) => {
    await mockDispatchApi(page, {
      roles: ["dispatcher"],
      failNextOrderPriorityWithConflict: true,
    });

    await page.goto("/orders");
    await expect(page.getByTestId("orders-page")).toBeVisible();

    await page.getByTestId(`inspect-order-${ORDER_ID.slice(0, 8)}`).click();
    await expect(page.getByTestId("order-detail-drawer")).toBeVisible();

    await page.getByTestId("order-priority-increase").click();
    await page.getByTestId("order-priority-confirm").click();

    // First attempt returns 409 stale_plan_version
    await expect(page.getByTestId("order-stale-plan-banner")).toBeVisible();
    await expect(page.getByTestId("order-reload-plan-button")).toBeVisible();

    // Reload latest plan and re-confirm
    await page.getByTestId("order-reload-plan-button").click();
    await page.getByTestId("order-priority-increase").click();
    await page.getByTestId("order-priority-confirm").click();

    await expect(page.getByTestId("order-priority-status")).toHaveAttribute(
      "data-state",
      "confirmed"
    );
    await expectNoCriticalA11yViolations(page);
  });

  test("runs an isolated what-if scenario without mutating live dispatch plans", async ({
    page,
  }) => {
    await mockDispatchApi(page, { roles: ["viewer"] });

    await page.goto("/scenarios");
    await expect(page.getByTestId("scenarios-isolation-banner")).toBeVisible();

    await page.getByTestId("scenario-name-input").fill("Ramadan evening surge");
    await page.getByTestId("scenario-multiplier-input").fill("1.25");
    await page.getByTestId("scenario-submit-button").click();

    await expect(page.getByTestId("scenario-comparison")).toBeVisible();
    await expect(page.getByTestId("scenario-isolated-badge")).toBeVisible();
    await expectNoCriticalA11yViolations(page);
  });
});
