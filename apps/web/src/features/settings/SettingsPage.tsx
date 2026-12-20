import { PrototypeBoundary, usePrototype } from "../../app/PrototypeProvider";
import { SCENARIO_OPTIONS, STORE_OPTIONS } from "../../app/prototype-options";
import type { MockScenario } from "../../api/mock-adapter";
import type { UUID } from "../../api/types";
import { Icon } from "../../components/Icon";
import { formatCairoClock, formatCairoDateTime, shortId } from "../../lib/format";

const SCENARIO_HELP: Record<MockScenario, string> = {
  populated: "Nominal mock snapshot with plans, riders, orders, and forecasts.",
  empty: "Empty collections and no published plan to exercise empty states.",
  error: "Simulated API failure to exercise error states and retry affordances.",
  loading: "Injects a 2000 ms response delay to demonstrate loading skeletons.",
  no_plan: "Orders exist but no dispatch plan has been published yet.",
  degraded: "Plan published from a timeout incumbent fallback with warning badges.",
  stale: "KPI and forecast snapshots marked stale to demonstrate freshness warnings.",
};

export function SettingsPage() {
  return (
    <PrototypeBoundary>
      <SettingsPageContent />
    </PrototypeBoundary>
  );
}

function SettingsPageContent() {
  const {
    theme,
    setTheme,
    scenario,
    setScenario,
    selectedStoreId,
    setSelectedStoreId,
    planVersion,
    activeJob,
    orders,
    riders,
    audit,
    resetPrototype,
  } = usePrototype();

  const selectedStore = STORE_OPTIONS.find((store) => store.id === selectedStoreId) ?? STORE_OPTIONS[0];

  return (
    <div className="page settings-page" data-testid="settings-page">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="settings" size={14} /> Workspace configuration
          </p>
          <h1 className="page-title">Settings &amp; Prototype Controls</h1>
          <p className="page-subtitle">
            Demonstration controls for theme, mock scenarios, workspace context, and audit output.
          </p>
        </div>
        <span className="prototype-pill">Prototype · local browser state</span>
      </header>

      <div className="two-column-grid settings-grid">
        <section className="panel">
          <div className="panel-header">
            <div>
              <p className="eyebrow">Appearance</p>
              <h2>Theme</h2>
              <p className="panel-subtitle">Switch between dark and light operations themes.</p>
            </div>
          </div>
          <div className="panel-body">
            <div className="theme-options" role="group" aria-label="Theme selection">
              <button
                type="button"
                className={`theme-option ${theme === "dark" ? "theme-option--active" : ""}`}
                onClick={() => setTheme("dark")}
                aria-pressed={theme === "dark"}
                data-testid="theme-option-dark"
              >
                <span className="theme-preview theme-preview--dark" aria-hidden="true">
                  <span className="theme-preview__sidebar" />
                  <span className="theme-preview__main">
                    <span />
                    <span />
                  </span>
                </span>
                <span>
                  <strong>Dark control room</strong>
                  <small>High-contrast operations theme</small>
                </span>
                {theme === "dark" && <Icon name="check" size={16} />}
              </button>
              <button
                type="button"
                className={`theme-option ${theme === "light" ? "theme-option--active" : ""}`}
                onClick={() => setTheme("light")}
                aria-pressed={theme === "light"}
                data-testid="theme-option-light"
              >
                <span className="theme-preview theme-preview--light" aria-hidden="true">
                  <span className="theme-preview__sidebar" />
                  <span className="theme-preview__main">
                    <span />
                    <span />
                  </span>
                </span>
                <span>
                  <strong>Light dispatch desk</strong>
                  <small>Daytime daylight theme</small>
                </span>
                {theme === "light" && <Icon name="check" size={16} />}
              </button>
            </div>
          </div>
        </section>

        <section className="panel">
          <div className="panel-header">
            <div>
              <p className="eyebrow">Workspace</p>
              <h2>Store &amp; principal</h2>
              <p className="panel-subtitle">
                Single-workspace prototype context from the frozen auth contract.
              </p>
            </div>
          </div>
          <div className="panel-body">
            <div className="form-grid">
              <label className="form-field">
                <span>Active store</span>
                <select
                  value={selectedStoreId}
                  onChange={(event) => setSelectedStoreId(event.target.value as UUID)}
                  data-testid="settings-store-selector"
                >
                  {STORE_OPTIONS.map((store) => (
                    <option key={store.id} value={store.id}>
                      {store.code} · {store.name}
                    </option>
                  ))}
                </select>
              </label>
              <div className="form-field">
                <span>Demo principal</span>
                <div className="readonly-value">
                  <span className="avatar avatar--small" aria-hidden="true">
                    DA
                  </span>
                  <div>
                    <strong>Demo Dispatcher</strong>
                    <small>role: dispatcher · actor user-001</small>
                  </div>
                </div>
              </div>
            </div>
            <div className="callout callout--info">
              <Icon name="shield" size={16} />
              <div>
                <strong>UI visibility is not authorization</strong>
                <p>
                  The real API must enforce viewer, dispatcher, and admin permissions. This
                  prototype performs no network requests and stores no credentials.
                </p>
              </div>
            </div>
            <p className="panel-footnote">
              <Icon name="store" size={13} /> {selectedStore.code} · {selectedStore.area} ·{" "}
              <span className="mono">{shortId(selectedStore.id)}</span>
            </p>
          </div>
        </section>

        <section className="panel">
          <div className="panel-header">
            <div>
              <p className="eyebrow">Simulation</p>
              <h2>Mock scenario</h2>
              <p className="panel-subtitle">
                Switch response states without touching the backend or network.
              </p>
            </div>
          </div>
          <div className="panel-body">
            <label className="form-field">
              <span>Active scenario</span>
              <select
                value={scenario}
                onChange={(event) => setScenario(event.target.value as MockScenario)}
                data-testid="settings-scenario-selector"
              >
                {SCENARIO_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <p className="muted-copy scenario-help">{SCENARIO_HELP[scenario]}</p>
            <div className="button-row">
              <button
                type="button"
                className="button button--secondary"
                onClick={resetPrototype}
                data-testid="reset-prototype"
              >
                <Icon name="refresh" size={15} />
                Reset prototype data
              </button>
            </div>
            <p className="panel-footnote">
              <Icon name="alert" size={13} /> Resets orders, riders, plan version, events, audit,
              and Copilot state; theme preference is kept.
            </p>
          </div>
        </section>

        <section className="panel">
          <div className="panel-header">
            <div>
              <p className="eyebrow">Runtime snapshot</p>
              <h2>Simulated system state</h2>
            </div>
          </div>
          <div className="panel-body">
            <dl className="detail-grid detail-grid--two">
              <div className="detail-item">
                <dt>Plan version</dt>
                <dd className="mono">v{planVersion}</dd>
              </div>
              <div className="detail-item">
                <dt>Active job</dt>
                <dd>
                  {activeJob ? `${activeJob.status} · ${shortId(activeJob.job_id)}` : "none"}
                </dd>
              </div>
              <div className="detail-item">
                <dt>Orders in mock store</dt>
                <dd>{orders.length}</dd>
              </div>
              <div className="detail-item">
                <dt>Riders in mock store</dt>
                <dd>{riders.length}</dd>
              </div>
              <div className="detail-item">
                <dt>Audit entries</dt>
                <dd>{audit.length}</dd>
              </div>
              <div className="detail-item">
                <dt>Data source</dt>
                <dd>mock-adapter (offline)</dd>
              </div>
            </dl>
            <div className="source-list">
              <div className="source-item">
                <span className="status-dot status-dot--success" /> Orders / riders / plan / KPIs:
                in-memory mock adapter
              </div>
              <div className="source-item">
                <span className="status-dot status-dot--success" /> Map: inline SVG schematic (no
                tiles)
              </div>
              <div className="source-item">
                <span className="status-dot status-dot--success" /> Forecast: static fixture data
              </div>
              <div className="source-item">
                <span className="status-dot status-dot--warning" /> Worker / solver / Copilot
                gateway: simulated in browser
              </div>
            </div>
          </div>
        </section>
      </div>

      <section className="panel permissions-panel">
        <div className="panel-header">
          <div>
            <p className="eyebrow">Contract reference</p>
            <h2>Role capability preview</h2>
            <p className="panel-subtitle">
              From the shared authorization matrix; informational in this prototype.
            </p>
          </div>
        </div>
        <div className="permission-grid">
          <div className="permission-card">
            <span className="badge badge--neutral">Viewer</span>
            <ul>
              <li>Read operational snapshots</li>
              <li>Run isolated what-if scenarios</li>
              <li>Cannot mutate orders, riders, or proposals</li>
            </ul>
          </div>
          <div className="permission-card permission-card--active">
            <span className="badge badge--primary">Dispatcher · current</span>
            <ul>
              <li>Read operational snapshots</li>
              <li>Change rider/order state after validation</li>
              <li>Confirm Copilot proposals against plan version</li>
            </ul>
          </div>
          <div className="permission-card">
            <span className="badge badge--warning">Admin</span>
            <ul>
              <li>Everything a dispatcher can do</li>
              <li>Workspace settings and user controls</li>
              <li>Workspace-scoped audit access</li>
            </ul>
          </div>
        </div>
      </section>

      <section className="panel">
        <div className="panel-header">
          <div>
            <p className="eyebrow">Audit trail</p>
            <h2>Recent simulated audit records</h2>
            <p className="panel-subtitle">
              Every prototype mutation appends a local record; no sensitive values are shown.
            </p>
          </div>
          <span className="chip">{audit.length} records</span>
        </div>
        <div className="table-wrap">
          <table className="data-table" data-testid="audit-list">
            <thead>
              <tr>
                <th>Time (EET)</th>
                <th>Actor</th>
                <th>Action</th>
                <th>Target</th>
                <th>Detail</th>
              </tr>
            </thead>
            <tbody>
              {audit.slice(0, 12).map((entry) => (
                <tr key={entry.id}>
                  <td className="nowrap" title={formatCairoDateTime(entry.occurredAt)}>
                    {formatCairoClock(entry.occurredAt)}
                  </td>
                  <td>{entry.actor}</td>
                  <td className="mono">{entry.action}</td>
                  <td className="mono">{entry.target}</td>
                  <td>{entry.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
