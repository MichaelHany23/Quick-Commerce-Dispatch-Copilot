import { useEffect, useRef, useState } from "react";
import { Link, Outlet, useLocation } from "react-router-dom";
import { usePrototype } from "../app/PrototypeProvider";
import { CopilotDrawer } from "../features/copilot/CopilotDrawer";
import {
  I18nProvider,
  useI18n,
  useOptionalI18n,
  type TranslationKey,
} from "../i18n";
import { formatCairoClock } from "../lib/format";
import type { UUID } from "../api/types";
import { ConnectionStatus } from "./ConnectionStatus";
import { Icon, type IconName } from "./Icon";
import "./AppShell.css";

interface NavItem {
  labelKey: TranslationKey;
  to: string;
  icon: IconName;
  badgeKey?: TranslationKey;
}

const NAV_GROUPS: { headingKey: TranslationKey; items: NavItem[] }[] = [
  {
    headingKey: "shell.nav.operations",
    items: [
      { labelKey: "nav.overview", to: "/overview", icon: "overview" },
      { labelKey: "nav.orders", to: "/orders", icon: "orders" },
      { labelKey: "nav.riders", to: "/riders", icon: "riders" },
      { labelKey: "nav.forecast", to: "/forecast", icon: "forecast" },
    ],
  },
  {
    headingKey: "shell.nav.intelligence",
    items: [
      { labelKey: "nav.scenarios", to: "/scenarios", icon: "layers" },
      { labelKey: "nav.insights", to: "/insights", icon: "activity" },
      {
        labelKey: "nav.copilot",
        to: "/copilot",
        icon: "copilot",
        badgeKey: "nav.copilot.badge",
      },
    ],
  },
  {
    headingKey: "shell.nav.system",
    items: [
      { labelKey: "nav.health", to: "/health", icon: "activity" },
      { labelKey: "nav.audit", to: "/audit", icon: "shield" },
      { labelKey: "nav.settings", to: "/settings", icon: "settings" },
    ],
  },
];

const PAGE_TITLE_KEYS: Record<string, TranslationKey> = {
  "/": "nav.overview",
  "/overview": "nav.overview",
  "/orders": "nav.orders",
  "/riders": "nav.riders",
  "/forecast": "nav.forecast",
  "/scenarios": "nav.scenarios",
  "/insights": "nav.insights",
  "/copilot": "nav.copilot",
  "/health": "nav.health",
  "/audit": "nav.audit",
  "/settings": "nav.settings",
};

function DemoClock() {
  const { t } = useI18n();
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <div
      className="demo-clock"
      title={t("shell.clock.title")}
      data-testid="demo-clock"
    >
      <Icon name="clock" size={15} />
      <span className="demo-clock__copy">
        <span className="demo-clock__time">{formatCairoClock(now)}</span>
        <span className="demo-clock__label">{t("shell.clock.label")}</span>
      </span>
    </div>
  );
}

export function AppShell() {
  const i18n = useOptionalI18n();
  if (!i18n) {
    return (
      <I18nProvider>
        <AppShellContent />
      </I18nProvider>
    );
  }
  return <AppShellContent />;
}

function AppShellContent() {
  const { t, toggleLocale } = useI18n();
  const {
    theme,
    toggleTheme,
    stores,
    selectedStoreId,
    setSelectedStoreId,
    copilotProposal,
    activeJob,
  } = usePrototype();
  const location = useLocation();
  const mainRef = useRef<HTMLElement | null>(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [copilotOpen, setCopilotOpen] = useState(false);
  const pathname = location.pathname || "/";
  const pageTitleKey = PAGE_TITLE_KEYS[pathname] ?? "shell.page.fallback";
  const selectedStore = stores.find((store) => store.id === selectedStoreId) ?? stores[0];
  const hasPendingProposal = copilotProposal?.status === "pending";
  const jobInFlight = activeJob?.status === "queued" || activeJob?.status === "running";

  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!mobileOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMobileOpen(false);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [mobileOpen]);

  const themeLabel =
    theme === "dark" ? t("shell.theme.switchToLight") : t("shell.theme.switchToDark");
  const localeLabel = t("shell.locale.toggle");

  return (
    <div className="app-shell" data-testid="app-shell">
      <a
        className="skip-link"
        href="#main-content"
        onClick={(event) => {
          event.preventDefault();
          mainRef.current?.focus();
        }}
      >
        {t("shell.skipToContent")}
      </a>

      {mobileOpen && (
        <button
          type="button"
          className="sidebar-scrim"
          aria-label={t("shell.menu.close")}
          onClick={() => setMobileOpen(false)}
        />
      )}

      <aside
        id="primary-sidebar"
        className={`sidebar ${mobileOpen ? "sidebar--open" : ""}`}
        aria-label={t("shell.sidebar.label")}
        data-testid="sidebar"
      >
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            <Icon name="route" size={20} />
          </span>
          <div className="brand-copy">
            <span className="brand-name">{t("app.name")}</span>
            <span className="brand-tagline">{t("app.tagline")}</span>
          </div>
        </div>

        <div className="sidebar-store">
          <p className="eyebrow">{t("shell.store.active")}</p>
          <div className="sidebar-store__card">
            <span className="avatar avatar--store" aria-hidden="true">
              <Icon name="store" size={16} />
            </span>
            <div>
              <strong>{selectedStore?.name ?? t("shell.store.fallback")}</strong>
              <span>
                {selectedStore?.code} · {selectedStore?.area}
              </span>
            </div>
          </div>
        </div>

        <nav className="sidebar-nav" aria-label={t("shell.nav.primary")}>
          {NAV_GROUPS.map((group) => (
            <div key={group.headingKey} className="nav-group">
              <p className="nav-group__heading">{t(group.headingKey)}</p>
              <ul className="nav-list">
                {group.items.map((item) => {
                  const active =
                    pathname === "/"
                      ? item.to === "/overview"
                      : pathname === item.to || pathname.startsWith(`${item.to}/`);
                  return (
                    <li key={item.to}>
                      <Link
                        to={item.to}
                        className={`nav-link ${active ? "nav-link--active" : ""}`}
                        aria-current={active ? "page" : undefined}
                        onClick={() => setMobileOpen(false)}
                      >
                        <Icon name={item.icon} size={18} />
                        <span>{t(item.labelKey)}</span>
                        {item.badgeKey && (
                          <span className="nav-badge">{t(item.badgeKey)}</span>
                        )}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="sidebar-note">
            <span className="sidebar-note__icon" aria-hidden="true">
              <Icon name="sparkles" size={15} />
            </span>
            <div>
              <strong>{t("shell.prototypeMode.title")}</strong>
              <p>{t("shell.prototypeMode.description")}</p>
            </div>
          </div>
          <div className="operator-card">
            <span className="avatar" aria-hidden="true">
              DA
            </span>
            <div className="operator-card__copy">
              <strong>{t("shell.operator.name")}</strong>
              <span>{t("shell.operator.role")}</span>
            </div>
            <span
              className="status-dot status-dot--success"
              title={t("shell.operator.signedIn")}
            />
          </div>
        </div>
      </aside>

      <div className="shell-main">
        <header className="topbar">
          <div className="topbar__left">
            <button
              type="button"
              className="icon-button icon-button--mobile"
              onClick={() => setMobileOpen((open) => !open)}
              aria-label={t("shell.menu.toggle")}
              aria-expanded={mobileOpen}
              aria-controls="primary-sidebar"
              data-testid="mobile-menu-button"
            >
              <Icon name="menu" size={20} />
            </button>
            <div className="topbar__title">
              <span className="topbar__eyebrow">{t("shell.workspace.eyebrow")}</span>
              <strong>{t(pageTitleKey)}</strong>
            </div>
            <label className="store-select">
              <span className="sr-only">{t("shell.store.active")}</span>
              <Icon name="store" size={15} />
              <select
                value={selectedStoreId}
                onChange={(event) => setSelectedStoreId(event.target.value as UUID)}
                data-testid="store-selector"
              >
                {stores.map((store) => (
                  <option key={store.id} value={store.id}>
                    {store.code} · {store.area}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="topbar__right">
            <span className="prototype-pill">{t("shell.prototypePill")}</span>
            <ConnectionStatus />
            <DemoClock />
            <button
              type="button"
              className="button button--secondary button--sm locale-toggle"
              onClick={toggleLocale}
              aria-label={localeLabel}
              title={localeLabel}
              data-testid="locale-toggle"
            >
              {t("shell.locale.buttonLabel")}
            </button>
            <button
              type="button"
              className={`button button--copilot ${hasPendingProposal ? "button--attention" : ""}`}
              onClick={() => setCopilotOpen(true)}
              data-testid="copilot-open-button"
            >
              <Icon name="sparkles" size={16} />
              <span>{t("shell.copilot.open")}</span>
              {hasPendingProposal && (
                <span
                  className="button-dot"
                  aria-label={t("shell.copilot.pendingProposal")}
                />
              )}
              {jobInFlight && (
                <span
                  className="button-live"
                  aria-label={t("shell.copilot.replanInProgress")}
                />
              )}
            </button>
            <button
              type="button"
              className="icon-button"
              onClick={toggleTheme}
              aria-label={themeLabel}
              title={themeLabel}
              data-testid="theme-toggle"
            >
              <Icon name={theme === "dark" ? "sun" : "moon"} size={18} />
            </button>
          </div>
        </header>

        <main
          ref={mainRef}
          id="main-content"
          className="shell-content"
          tabIndex={-1}
          aria-label={t("shell.main.label")}
        >
          <Outlet />
        </main>
      </div>

      <CopilotDrawer open={copilotOpen} onClose={() => setCopilotOpen(false)} />
    </div>
  );
}
