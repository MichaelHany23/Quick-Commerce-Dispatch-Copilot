import { expect, test } from "@playwright/test";
import { expectNoCriticalA11yViolations, mockDispatchApi } from "./fixtures";

test.describe("U06 Auth & RBAC flows", () => {
  test("viewer role is denied Audit Log and Admin Settings", async ({ page }) => {
    await mockDispatchApi(page, { roles: ["viewer"] });

    await page.goto("/audit");
    await expect(page.getByTestId("audit-access-denied")).toBeVisible();
    await expectNoCriticalA11yViolations(page);

    await page.goto("/settings");
    await expect(page.getByTestId("admin-settings-denied")).toBeVisible();
    await expectNoCriticalA11yViolations(page);
  });

  test("dispatcher role can inspect Audit Log but is denied Admin Settings", async ({ page }) => {
    await mockDispatchApi(page, { roles: ["dispatcher"] });

    await page.goto("/audit");
    await expect(page.getByTestId("audit-table")).toBeVisible();
    await expect(page.getByTestId("audit-table")).toContainText("dispatcher-1");
    await expectNoCriticalA11yViolations(page);

    await page.goto("/settings");
    await expect(page.getByTestId("admin-settings-denied")).toBeVisible();
  });

  test("admin role can view and update operational settings", async ({ page }) => {
    await mockDispatchApi(page, { roles: ["admin"] });

    await page.goto("/settings");
    await expect(page.getByTestId("admin-settings-form")).toBeVisible();
    await expect(page.getByTestId("admin-settings-version")).toHaveText("v3");

    await page.getByTestId("admin-solver-time-input").fill("6500");
    await page.getByTestId("admin-settings-save").click();

    await expect(page.getByTestId("admin-settings-saved")).toContainText("v4");
    await expectNoCriticalA11yViolations(page);
  });
});
