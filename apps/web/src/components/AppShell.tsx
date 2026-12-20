import { useEffect, useState } from "react";
import { Link, Outlet, useLocation } from "react-router-dom";
import { usePrototype } from "../app/PrototypeProvider";
import { CopilotDrawer } from "../features/copilot/CopilotDrawer";
import { formatCairoClock } from "../lib/format";
import type { UUID } from "../api/types";
import { ConnectionStatus } from "./ConnectionStatus";
import { Icon, type IconName } from "./Icon";

interface NavItem {
  label: string;
  to: string;
  icon: IconName;
  badge?: string;
}

const NAV_GROUPS: { heading: string; items: NavItem[] }[] = [
  {
    heading: "Operations",
    items: [
      { label: "Overview", to: "/overview", icon: "overview" },
      { label: "Orders", to: "/orders", icon: "orders" },
      { label: "Riders", to: "/riders", icon: "riders" },
      { label: "Forecast", to: "/forecast", icon: "forecast" },
    ],
  },
  {
    heading: "Intelligence",
    items: [{ label: "Copilot", to: "/copilot", icon: "copilot", badge: "AI" }],
  },
  {
    heading: "System",
    items: [{ label: "Settings", to: "/settings", icon: "settings" }],
  },
];

const PAGE_TITLES: Record<string, string> = {
  "/": "Overview",
  "/overview": "Overview",
  "/orders": "Orders",
  "/riders": "Riders",
  "/forecast": "Forecast",
  "/copilot": "Copilot",
  "/settings": "Settings",
};

function DemoClock() {
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <div className="demo-clock" title="Simulated operations clock (Africa/Cairo)" data-testid="demo-clock">
      <Icon name="clock" size={15} />
      <span className="demo-clock__copy">
        <span className="demo-clock__time">{formatCairoClock(now)}</span>
        <span className="demo-clock__label">Demo clock · EET</span>
      </span>
    </div>
  );
}

export function AppShell() {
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
  const [mobileOpen, setMobileOpen] = useState(false);
  const [copilotOpen, setCopilotOpen] = useState(false);
  const pathname = location.pathname || "/";
  const pageTitle = PAGE_TITLES[pathname] ?? "Control room";
  const selectedStore = stores.find((store) => store.id === selectedStoreId) ?? stores[0];
  const hasPendingProposal = copilotProposal?.status === "pending";
  const jobInFlight = activeJob?.status === "queued" || activeJob?.status === "running";

  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  return (
    <div className="app-shell" data-testid="app-shell">
      {mobileOpen && (
        <button
          type="button"
          className="sidebar-scrim"
          aria-label="Close navigation"
          onClick={() => setMobileOpen(false)}
        />
      )}

      <aside className={`sidebar ${mobileOpen ? "sidebar--open" : ""}`} data-testid="sidebar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            <Icon name="route" size={20} />
          </span>
          <div className="brand-copy">
            <span className="brand-name">DispatchIQ</span>
            <span className="brand-tagline">Operations control room</span>
          </div>
        </div>

        <div className="sidebar-store">
          <p className="eyebrow">Active store</p>
          <div className="sidebar-store__card">
            <span className="avatar avatar--store" aria-hidden="true">
              <Icon name="store" size={16} />
            </span>
            <div>
              <strong>{selectedStore?.name ?? "Dark store"}</strong>
              <span>
                {selectedStore?.code} · {selectedStore?.area}
              </span>
            </div>
          </div>
        </div>

        <nav className="sidebar-nav" aria-label="Primary navigation">
          {NAV_GROUPS.map((group) => (
            <div key={group.heading} className="nav-group">
              <p className="nav-group__heading">{group.heading}</p>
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
                        <span>{item.label}</span>
                        {item.badge && <span className="nav-badge">{item.badge}</span>}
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
              <strong>Prototype mode</strong>
              <p>All data, jobs, and Copilot responses are simulated in the browser.</p>
            </div>
          </div>
          <div className="operator-card">
            <span className="avatar" aria-hidden="true">
              DA
            </span>
            <div className="operator-card__copy">
              <strong>Demo Dispatcher</strong>
              <span>Dispatcher · Cairo workspace</span>
            </div>
            <span className="status-dot status-dot--success" title="Signed in (demo)" />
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
              aria-label="Toggle navigation"
              data-testid="mobile-menu-button"
            >
              <Icon name="menu" size={20} />
            </button>
            <div className="topbar__title">
              <span className="topbar__eyebrow">Workspace</span>
              <strong>{pageTitle}</strong>
            </div>
            <label className="store-select">
              <span className="sr-only">Active store</span>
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
            <span className="prototype-pill">Prototype · simulated data</span>
            <ConnectionStatus />
            <DemoClock />
            <button
              type="button"
              className={`button button--copilot ${hasPendingProposal ? "button--attention" : ""}`}
              onClick={() => setCopilotOpen(true)}
              data-testid="copilot-open-button"
            >
              <Icon name="sparkles" size={16} />
              <span>Copilot</span>
              {hasPendingProposal && <span className="button-dot" aria-label="Proposal pending" />}
              {jobInFlight && <span className="button-live" aria-label="Re-plan in progress" />}
            </button>
            <button
              type="button"
              className="icon-button"
              onClick={toggleTheme}
              aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              title={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              data-testid="theme-toggle"
            >
              <Icon name={theme === "dark" ? "sun" : "moon"} size={18} />
            </button>
          </div>
        </header>

        <main className="shell-content">
          <Outlet />
        </main>
      </div>

      <CopilotDrawer open={copilotOpen} onClose={() => setCopilotOpen(false)} />
    </div>
  );
}
