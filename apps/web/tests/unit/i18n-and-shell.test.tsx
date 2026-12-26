import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, renderHook, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getAuthHeaders } from "../../src/api/client";
import { setMockScenario } from "../../src/api/mock-adapter";
import type { UserRole } from "../../src/api/types";
import { PrototypeProvider } from "../../src/app/PrototypeProvider";
import { AppShell } from "../../src/components/AppShell";
import { RouteGuard } from "../../src/components/RouteGuard";
import {
  I18nError,
  I18nProvider,
  LOCALE_STORAGE_KEY,
  ar,
  en,
  translate,
  useI18n,
  type Locale,
  type TranslationKey,
} from "../../src/i18n";

function renderShell() {
  return render(
    <MemoryRouter>
      <I18nProvider>
        <PrototypeProvider>
          <AppShell />
        </PrototypeProvider>
      </I18nProvider>
    </MemoryRouter>
  );
}

function renderRouteGuard(
  principalRoles: UserRole[],
  allowedRoles: UserRole[] = ["admin"]
) {
  return render(
    <I18nProvider>
      <RouteGuard allowedRoles={allowedRoles} principalRoles={principalRoles}>
        <div data-testid="admin-content">Admin settings</div>
      </RouteGuard>
    </I18nProvider>
  );
}

beforeEach(() => {
  setMockScenario("populated", { delayMs: 0 });
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  document.documentElement.lang = "en";
  document.documentElement.dir = "ltr";
});

afterEach(() => {
  setMockScenario("populated", { delayMs: 0 });
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  document.documentElement.lang = "en";
  document.documentElement.dir = "ltr";
});

describe("i18n catalogs and provider", () => {
  it("keeps English and Arabic catalogs in exact key parity with non-empty copy", () => {
    const englishKeys = Object.keys(en).sort();
    const arabicKeys = Object.keys(ar).sort();

    expect(arabicKeys).toEqual(englishKeys);
    for (const key of englishKeys as TranslationKey[]) {
      expect(en[key].trim().length).toBeGreaterThan(0);
      expect(ar[key].trim().length).toBeGreaterThan(0);
    }
  });

  it("exposes locale, direction, setter, toggler, and strict translation lookup", () => {
    const wrapper = ({ children }: { children: ReactNode }) => (
      <I18nProvider>{children}</I18nProvider>
    );
    const { result } = renderHook(() => useI18n(), { wrapper });

    expect(result.current.locale).toBe("en");
    expect(result.current.dir).toBe("ltr");
    expect(result.current.t("nav.orders")).toBe("Orders");
    expect(document.documentElement.lang).toBe("en");
    expect(document.documentElement.dir).toBe("ltr");

    act(() => {
      result.current.toggleLocale();
    });
    expect(result.current.locale).toBe("ar");
    expect(result.current.dir).toBe("rtl");
    expect(result.current.t("nav.orders")).toBe("الطلبات");
    expect(document.documentElement.lang).toBe("ar");
    expect(document.documentElement.dir).toBe("rtl");
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("ar");

    act(() => {
      result.current.setLocale("en");
    });
    expect(result.current.locale).toBe("en");
    expect(result.current.dir).toBe("ltr");
    expect(document.documentElement.lang).toBe("en");
    expect(document.documentElement.dir).toBe("ltr");

    const missingKey = "missing.translation.key" as TranslationKey;
    expect(() => result.current.t(missingKey)).toThrow(I18nError);
    expect(() => translate("ar", missingKey)).toThrow(/Missing translation key/);
    expect(() => result.current.setLocale("fr" as Locale)).toThrow(I18nError);
  });

  it("restores persisted locale and ignores invalid stored values", () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, "ar");
    const first = renderShell();
    expect(document.documentElement.lang).toBe("ar");
    expect(document.documentElement.dir).toBe("rtl");
    expect(screen.getByTestId("locale-toggle")).toHaveAttribute(
      "aria-label",
      "EN / العربية — التبديل إلى اللغة الإنجليزية"
    );

    first.unmount();
    localStorage.setItem(LOCALE_STORAGE_KEY, "invalid-locale");
    renderShell();
    expect(document.documentElement.lang).toBe("en");
    expect(document.documentElement.dir).toBe("ltr");
    expect(screen.getByRole("link", { name: "Orders" })).toBeInTheDocument();
  });
});

describe("AppShell localization, accessibility, and responsive navigation", () => {
  it("switches the shell between English/LTR and Arabic/RTL at runtime", () => {
    renderShell();

    expect(document.documentElement.lang).toBe("en");
    expect(document.documentElement.dir).toBe("ltr");
    expect(screen.getByRole("link", { name: "Orders" })).toHaveAttribute(
      "href",
      "/orders"
    );
    expect(screen.getByRole("navigation", { name: "Primary navigation" })).toBeInTheDocument();
    expect(screen.getByTestId("connection-status")).toHaveTextContent("Simulated live");

    const localeToggle = screen.getByTestId("locale-toggle");
    expect(localeToggle).toHaveTextContent("EN / العربية");
    expect(localeToggle).toHaveAttribute(
      "aria-label",
      "EN / العربية — Switch language to Arabic"
    );

    fireEvent.click(localeToggle);

    expect(document.documentElement.lang).toBe("ar");
    expect(document.documentElement.dir).toBe("rtl");
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("ar");
    const arabicNav = screen.getByRole("navigation", { name: "التنقل الرئيسي" });
    expect(within(arabicNav).getByRole("link", { name: "الطلبات" })).toHaveAttribute(
      "href",
      "/orders"
    );
    expect(within(arabicNav).getByText("العمليات")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Orders" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "تخطَّ إلى المحتوى الرئيسي" })).toHaveAttribute(
      "href",
      "#main-content"
    );
    expect(screen.getByRole("main", { name: "المحتوى الرئيسي" })).toBeInTheDocument();
    expect(screen.getByTestId("connection-status")).toHaveTextContent("محاكاة مباشرة");
    expect(screen.getByTestId("locale-toggle")).toHaveAttribute(
      "aria-label",
      "EN / العربية — التبديل إلى اللغة الإنجليزية"
    );

    fireEvent.click(screen.getByTestId("locale-toggle"));

    expect(document.documentElement.lang).toBe("en");
    expect(document.documentElement.dir).toBe("ltr");
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("en");
    expect(screen.getByRole("link", { name: "Orders" })).toBeInTheDocument();
  });

  it("provides skip link, landmarks, focusable controls, and keyboard drawer handling", () => {
    const { container } = renderShell();

    const skipLink = screen.getByRole("link", { name: "Skip to main content" });
    expect(skipLink).toHaveAttribute("href", "#main-content");

    const main = screen.getByRole("main", { name: "Main content" });
    expect(main).toHaveAttribute("id", "main-content");
    expect(main).toHaveAttribute("tabindex", "-1");

    expect(screen.getByRole("navigation", { name: "Primary navigation" })).toBeInTheDocument();
    expect(
      screen.getByRole("complementary", { name: "Workspace sidebar" })
    ).toBeInTheDocument();

    const focusables = Array.from(
      container.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), select:not([disabled]), input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      )
    );
    expect(focusables[0]).toBe(skipLink);

    skipLink.focus();
    expect(skipLink).toHaveFocus();
    fireEvent.click(skipLink);
    expect(main).toHaveFocus();

    const localeToggle = screen.getByTestId("locale-toggle");
    localeToggle.focus();
    expect(localeToggle).toHaveFocus();
    expect(screen.getByTestId("theme-toggle")).toHaveAttribute("type", "button");

    const menuButton = screen.getByTestId("mobile-menu-button");
    expect(menuButton).toHaveAttribute("aria-expanded", "false");
    expect(menuButton).toHaveAttribute("aria-controls", "primary-sidebar");

    fireEvent.click(menuButton);
    expect(menuButton).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("sidebar")).toHaveClass("sidebar--open");
    expect(screen.getByRole("button", { name: "Close navigation" })).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(menuButton).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByTestId("sidebar")).not.toHaveClass("sidebar--open");
    expect(
      screen.queryByRole("button", { name: "Close navigation" })
    ).not.toBeInTheDocument();
  });
});

describe("RouteGuard role visibility", () => {
  it("denies a viewer from an admin route with an authoritative-server notice", () => {
    renderRouteGuard(["viewer"]);

    expect(screen.queryByTestId("admin-content")).not.toBeInTheDocument();
    const denied = screen.getByRole("alert");
    expect(denied).toHaveTextContent("Access denied");
    expect(denied).toHaveTextContent("Your role does not permit access to this page.");
    expect(denied).toHaveTextContent(/Server-side role checks remain authoritative/);
  });

  it("allows an admin principal to view the guarded admin route", () => {
    renderRouteGuard(["admin"]);

    expect(screen.getByTestId("admin-content")).toHaveTextContent("Admin settings");
    expect(screen.queryByTestId("route-guard-denied")).not.toBeInTheDocument();
  });
});

describe("AppShell live mode badges, store scoping, and demo role switcher", () => {
  it("renders live badges, All Cairo Stores default, and switches X-Demo-Role with query invalidation", () => {
    const originalUrl = window.location.href;
    window.history.pushState({}, "", "/overview?mode=live");
    try {
      const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false } },
      });
      const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
      queryClient.setQueryData(["orders", "live", "all"], [
        { store_id: "11111111-1111-4111-8111-111111111111" },
        { store_id: "22222222-2222-4222-8222-222222222222" },
      ]);

      render(
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={["/overview?mode=live"]}>
            <I18nProvider>
              <PrototypeProvider>
                <AppShell />
              </PrototypeProvider>
            </I18nProvider>
          </MemoryRouter>
        </QueryClientProvider>
      );

      expect(screen.getByTestId("app-shell")).toHaveAttribute("data-runtime-mode", "live");
      expect(screen.getByTestId("runtime-mode-pill")).toHaveTextContent(
        "LIVE API · POSTGIS + WORKER"
      );
      expect(screen.getByTestId("connection-status")).toHaveTextContent("Live API");
      expect(screen.getByTestId("sidebar-mode-note")).toHaveTextContent(
        "Live control room"
      );

      const storeSelector = screen.getByTestId("store-selector") as HTMLSelectElement;
      expect(storeSelector.value).toBe("all");
      expect(within(storeSelector).getByText("All Cairo Stores")).toBeInTheDocument();
      expect(storeSelector.options.length).toBe(3);

      const roleSelector = screen.getByTestId("demo-role-selector") as HTMLSelectElement;
      expect(roleSelector.value).toBe("dispatcher");
      expect(getAuthHeaders()).toEqual({});

      fireEvent.change(roleSelector, { target: { value: "admin" } });
      expect(roleSelector.value).toBe("admin");
      expect(getAuthHeaders()).toEqual({ "X-Demo-Role": "admin" });
      expect(invalidateSpy).toHaveBeenCalled();

      fireEvent.change(roleSelector, { target: { value: "viewer" } });
      expect(roleSelector.value).toBe("viewer");
      expect(getAuthHeaders()).toEqual({ "X-Demo-Role": "viewer" });
    } finally {
      window.history.pushState({}, "", originalUrl);
    }
  });
});
