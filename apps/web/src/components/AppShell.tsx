import { useContext, useEffect, useMemo, useRef, useState } from "react";
import { QueryClientContext } from "@tanstack/react-query";
import { Link, Outlet, useLocation, useNavigate } from "react-router-dom";
import {
  apiClient,
  getStoredDemoRole,
  setStoredDemoRole,
  type DemoRole,
} from "../api/client";
import type { UUID } from "../api/types";
import {
  LiveScopeContext,
  resolveUrlStoreId,
  type LiveStoreOption,
} from "../api/workflowHooks";
import { usePrototype } from "../app/PrototypeProvider";
import { CopilotDrawer } from "../features/copilot/CopilotDrawer";
import { resolveOverviewMode } from "../features/overview/OverviewPage";
import {
  I18nProvider,
  useI18n,
  useOptionalI18n,
  type TranslationKey,
} from "../i18n";
import { formatCairoClock, shortId } from "../lib/format";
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

const CAIRO_STORE_AREAS = [
  { code: "CS-01", area: "Nasr City", name: "Nasr City Dark Store" },
  { code: "CS-02", area: "Maadi", name: "Maadi Corniche Dark Store" },
  { code: "CS-03", area: "Heliopolis", name: "Heliopolis Dark Store" },
  { code: "CS-04", area: "Dokki", name: "Dokki Dark Store" },
] as const;

const UUID_CHECK =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

function collectStoreIdsFromCacheData(data: unknown, target: Set<string>): void {
  if (!data || typeof data !== "object") return;
  if (Array.isArray(data)) {
    for (const entry of data) {
      if (typeof entry === "string" && UUID_CHECK.test(entry)) {
        target.add(entry);
      } else if (entry && typeof entry === "object") {
        const storeId = (entry as { store_id?: unknown }).store_id;
        if (typeof storeId === "string" && UUID_CHECK.test(storeId)) {
          target.add(storeId);
        }
      }
    }
    return;
  }
  const record = data as Record<string, unknown>;
  if (typeof record.store_id === "string" && UUID_CHECK.test(record.store_id)) {
    target.add(record.store_id);
  }
  if (Array.isArray(record.store_ids)) {
    collectStoreIdsFromCacheData(record.store_ids, target);
  }
  if (Array.isArray(record.items)) {
    collectStoreIdsFromCacheData(record.items, target);
  }
  if (Array.isArray(record.orders)) {
    collectStoreIdsFromCacheData(record.orders, target);
  }
  if (record.plan && typeof record.plan === "object") {
    collectStoreIdsFromCacheData(record.plan, target);
  }
}

function buildLiveStoreOptions(storeIds: readonly UUID[]): LiveStoreOption[] {
  return [...storeIds]
    .sort((a, b) => a.localeCompare(b))
    .map((id, index) => {
      const preset = CAIRO_STORE_AREAS[index];
      const short = shortId(id, 4);
      if (preset) {
        return {
          id,
          code: preset.code,
          area: `${preset.area} (${short})`,
          name: preset.name,
        };
      }
      return {
        id,
        code: `CS-0${index + 1}`,
        area: `Cairo (${short})`,
        name: `Cairo Store ${short}`,
      };
    });
}

const ROLE_AVATAR: Record<DemoRole, string> = {
  dispatcher: "DA",
  admin: "AD",
  viewer: "VW",
};

const ROLE_LABEL_KEY: Record<DemoRole, TranslationKey> = {
  dispatcher: "role.dispatcher",
  admin: "role.admin",
  viewer: "role.viewer",
};

function DemoClock({ isLiveMode }: { isLiveMode: boolean }) {
  const { t } = useI18n();
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <div
      className="demo-clock"
      title={isLiveMode ? t("shell.clock.liveTitle") : t("shell.clock.title")}
      data-testid="demo-clock"
    >
      <Icon name="clock" size={15} />
      <span className="demo-clock__copy">
        <span className="demo-clock__time">{formatCairoClock(now)}</span>
        <span className="demo-clock__label">
          {isLiveMode ? t("shell.clock.liveLabel") : t("shell.clock.label")}
        </span>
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
  const queryClient = useContext(QueryClientContext);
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
  const navigate = useNavigate();
  const mainRef = useRef<HTMLElement | null>(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [copilotOpen, setCopilotOpen] = useState(false);
  const [demoRole, setDemoRole] = useState<DemoRole>(() => getStoredDemoRole());
  const [discoveredStoreIds, setDiscoveredStoreIds] = useState<UUID[]>([]);

  const pathname = location.pathname || "/";
  const isLiveMode = resolveOverviewMode(location.search) === "live";
  const urlStoreId = useMemo(
    () => (isLiveMode ? resolveUrlStoreId(location.search) : undefined),
    [isLiveMode, location.search]
  );
  const pageTitleKey = PAGE_TITLE_KEYS[pathname] ?? "shell.page.fallback";
  const hasPendingProposal = copilotProposal?.status === "pending";
  const jobInFlight = activeJob?.status === "queued" || activeJob?.status === "running";

  useEffect(() => {
    if (!isLiveMode || !queryClient) return;

    const syncFromCache = () => {
      const found = new Set<string>();
      for (const query of queryClient.getQueryCache().getAll()) {
        collectStoreIdsFromCacheData(query.state.data, found);
      }
      if (urlStoreId) {
        found.add(urlStoreId);
      }
      if (found.size > 0) {
        setDiscoveredStoreIds((previous) => {
          const merged = Array.from(new Set([...previous, ...found])).sort();
          if (
            merged.length === previous.length &&
            merged.every((id, idx) => id === previous[idx])
          ) {
            return previous;
          }
          return merged;
        });
      }
    };

    syncFromCache();
    const unsubscribe = queryClient.getQueryCache().subscribe(() => {
      syncFromCache();
    });
    return () => {
      unsubscribe();
    };
  }, [isLiveMode, queryClient, urlStoreId]);

  useEffect(() => {
    if (!isLiveMode || !queryClient || discoveredStoreIds.length > 0) return;
    let cancelled = false;
    void apiClient
      .listRiders({ limit: 200 })
      .then((response) => {
        if (cancelled) return;
        const ids = Array.from(
          new Set(response.items.map((rider) => rider.store_id).filter(Boolean))
        ).sort();
        if (ids.length > 0) {
          setDiscoveredStoreIds((previous) =>
            Array.from(new Set([...previous, ...ids])).sort()
          );
        }
      })
      .catch(() => {
        // Optional background store discovery; pages still function with "all".
      });
    return () => {
      cancelled = true;
    };
  }, [discoveredStoreIds.length, isLiveMode, queryClient]);

  const liveStores = useMemo(() => {
    const ids = urlStoreId
      ? Array.from(new Set([...discoveredStoreIds, urlStoreId]))
      : discoveredStoreIds;
    return buildLiveStoreOptions(ids);
  }, [discoveredStoreIds, urlStoreId]);

  const activeLiveStore = urlStoreId
    ? liveStores.find((store) => store.id === urlStoreId) ?? {
        id: urlStoreId,
        code: "STORE",
        area: shortId(urlStoreId, 6),
        name: `Store ${shortId(urlStoreId, 6)}`,
      }
    : null;
  const selectedPrototypeStore =
    stores.find((store) => store.id === selectedStoreId) ?? stores[0];

  const handleStoreChange = (value: string) => {
    if (!isLiveMode) {
      setSelectedStoreId(value as UUID);
      return;
    }
    const params = new URLSearchParams(location.search);
    if (value === "all") {
      params.delete("store_id");
    } else {
      params.set("store_id", value);
    }
    const nextSearch = params.toString();
    navigate(
      {
        pathname: location.pathname,
        search: nextSearch ? `?${nextSearch}` : "",
      },
      { replace: true }
    );
  };

  const handleDemoRoleChange = (nextRole: DemoRole) => {
    setDemoRole(nextRole);
    setStoredDemoRole(nextRole);
    if (queryClient) {
      void queryClient.invalidateQueries();
    }
  };

  const liveScopeValue = useMemo(
    () => ({
      isLiveMode,
      scopedStoreId: urlStoreId,
      liveStores,
      demoRole,
    }),
    [demoRole, isLiveMode, liveStores, urlStoreId]
  );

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
  const activeRoleLabel = t(ROLE_LABEL_KEY[demoRole]);

  return (
    <LiveScopeContext.Provider value={liveScopeValue}>
      <div className="app-shell" data-testid="app-shell" data-runtime-mode={isLiveMode ? "live" : "prototype"}>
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
                {isLiveMode ? (
                  activeLiveStore ? (
                    <>
                      <strong>{activeLiveStore.name}</strong>
                      <span>
                        {activeLiveStore.code} · {activeLiveStore.area}
                      </span>
                    </>
                  ) : (
                    <>
                      <strong>{t("shell.store.allCairo")}</strong>
                      <span>{t("shell.store.allCairoArea")}</span>
                    </>
                  )
                ) : (
                  <>
                    <strong>
                      {selectedPrototypeStore?.name ?? t("shell.store.fallback")}
                    </strong>
                    <span>
                      {selectedPrototypeStore?.code} · {selectedPrototypeStore?.area}
                    </span>
                  </>
                )}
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
                    const linkTo =
                      isLiveMode && location.search
                        ? `${item.to}${location.search}`
                        : item.to;
                    return (
                      <li key={item.to}>
                        <Link
                          to={linkTo}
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
            <div className="sidebar-note" data-testid="sidebar-mode-note">
              <span className="sidebar-note__icon" aria-hidden="true">
                <Icon name={isLiveMode ? "activity" : "sparkles"} size={15} />
              </span>
              <div>
                <strong>
                  {isLiveMode
                    ? t("shell.liveMode.title")
                    : t("shell.prototypeMode.title")}
                </strong>
                <p>
                  {isLiveMode
                    ? t("shell.liveMode.description")
                    : t("shell.prototypeMode.description")}
                </p>
              </div>
            </div>
            <div className="operator-card">
              <span className="avatar" aria-hidden="true">
                {isLiveMode ? ROLE_AVATAR[demoRole] : "DA"}
              </span>
              <div className="operator-card__copy">
                <strong>
                  {isLiveMode ? t("shell.operator.liveName") : t("shell.operator.name")}
                </strong>
                <span>
                  {isLiveMode
                    ? t("shell.operator.roleScope", { role: activeRoleLabel })
                    : t("shell.operator.role")}
                </span>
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
                  value={isLiveMode ? (urlStoreId ?? "all") : selectedStoreId}
                  onChange={(event) => handleStoreChange(event.target.value)}
                  data-testid="store-selector"
                >
                  {isLiveMode ? (
                    <>
                      <option value="all">{t("shell.store.allCairo")}</option>
                      {liveStores.map((store) => (
                        <option key={store.id} value={store.id}>
                          {store.code} · {store.area}
                        </option>
                      ))}
                    </>
                  ) : (
                    stores.map((store) => (
                      <option key={store.id} value={store.id}>
                        {store.code} · {store.area}
                      </option>
                    ))
                  )}
                </select>
              </label>
            </div>

            <div className="topbar__right">
              <span
                className={isLiveMode ? "live-mode-pill" : "prototype-pill"}
                data-testid="runtime-mode-pill"
              >
                {isLiveMode ? t("shell.livePill") : t("shell.prototypePill")}
              </span>
              {isLiveMode && (
                <label className="role-select">
                  <span className="sr-only">{t("shell.role.label")}</span>
                  <Icon name="shield" size={14} />
                  <select
                    value={demoRole}
                    onChange={(event) =>
                      handleDemoRoleChange(event.target.value as DemoRole)
                    }
                    aria-label={t("shell.role.label")}
                    data-testid="demo-role-selector"
                  >
                    <option value="dispatcher">{t("role.dispatcher")}</option>
                    <option value="admin">{t("role.admin")}</option>
                    <option value="viewer">{t("role.viewer")}</option>
                  </select>
                </label>
              )}
              <ConnectionStatus isLiveMode={isLiveMode} />
              <DemoClock isLiveMode={isLiveMode} />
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
    </LiveScopeContext.Provider>
  );
}
