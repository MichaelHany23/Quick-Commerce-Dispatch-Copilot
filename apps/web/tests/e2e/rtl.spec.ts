import { expect, test } from "@playwright/test";
import { expectNoCriticalA11yViolations, mockDispatchApi } from "./fixtures";

test.describe("U06 Arabic RTL layout and accessibility", () => {
  test("switches cleanly between English LTR and Arabic RTL across pages with no overflow", async ({
    page,
  }) => {
    await mockDispatchApi(page, { roles: ["dispatcher"] });

    await page.goto("/health");
    await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
    await expect(page.locator("html")).toHaveAttribute("lang", "en");

    await page.getByTestId("locale-toggle").click();
    await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
    await expect(page.locator("html")).toHaveAttribute("lang", "ar");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("حالة النظام");

    // Verify RTL persists across navigation and reload
    await page.goto("/scenarios");
    await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("السيناريوهات المعزولة");

    const hasHorizontalOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth + 2
    );
    expect(hasHorizontalOverflow).toBe(false);

    await expectNoCriticalA11yViolations(page);
  });
});
