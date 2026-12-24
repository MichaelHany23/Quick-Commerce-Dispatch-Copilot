import { expect, test } from "@playwright/test";
import { mockDispatchApi } from "./fixtures";

test.describe("U06 Cold-start retry and first-load latency", () => {
  test("surfaces cold-start error state and recovers on retry", async ({ page }) => {
    await mockDispatchApi(page, {
      roles: ["dispatcher"],
      failInitialOrdersCount: 2,
    });

    await page.goto("/orders");
    await expect(page.getByTestId("orders-error")).toBeVisible();

    await page.getByTestId("orders-error").getByRole("button").click();
    await expect(page.getByTestId("orders-table")).toBeVisible();
  });

  test("renders initial shell within the 3-second first-load budget", async ({ page }) => {
    await mockDispatchApi(page, { roles: ["dispatcher"] });

    const start = Date.now();
    await page.goto("/overview");
    await expect(page.getByTestId("app-shell")).toBeVisible();
    const elapsedMs = Date.now() - start;

    expect(elapsedMs).toBeLessThan(3000);
  });
});
