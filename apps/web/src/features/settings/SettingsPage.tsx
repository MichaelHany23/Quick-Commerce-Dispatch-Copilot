import { useContext, useEffect, useState, type FormEvent } from "react";
import { QueryClientContext } from "@tanstack/react-query";
import { getErrorMessage } from "../../api/client";
import type {
  AdminSettingsDTO,
  MockScenario,
  SolverMode,
  UserRole,
  UUID,
} from "../../api/types";
import { useAuthRoles } from "../../api/workflowHooks";
import { PrototypeBoundary, usePrototype } from "../../app/PrototypeProvider";
import { SCENARIO_OPTIONS, STORE_OPTIONS } from "../../app/prototype-options";
import { ErrorState, Icon, LoadingSkeleton, RouteGuard } from "../../components";
import { formatCairoClock, formatCairoDateTime, shortId } from "../../lib/format";
import { useLocalizedText } from "../overview/useLocalizedText";
import { useAdminSettings, usePatchAdminSettings } from "./useSettings";

export type SettingsMode = "prototype" | "live";

export interface SettingsPageProps {
  mode?: SettingsMode;
  explicitRoles?: readonly UserRole[];
}

const SCENARIO_HELP: Record<MockScenario, string> = {
  populated: "Nominal mock snapshot with plans, riders, orders, and forecasts.",
  empty: "Empty collections and no published plan to exercise empty states.",
  error: "Simulated API failure to exercise error states and retry affordances.",
  loading: "Injects a 2000 ms response delay to demonstrate loading skeletons.",
  no_plan: "Orders exist but no dispatch plan has been published yet.",
  degraded: "Plan published from a timeout incumbent fallback with warning badges.",
  stale: "KPI and forecast snapshots marked stale to demonstrate freshness warnings.",
};

export function SettingsPage({ mode, explicitRoles }: SettingsPageProps = {}) {
  const queryClient = useContext(QueryClientContext);
  const resolvedMode: SettingsMode = mode ?? (queryClient ? "live" : "prototype");

  if (resolvedMode === "live") {
    return <LiveAdminSettingsContent explicitRoles={explicitRoles} />;
  }

  return (
    <PrototypeBoundary>
      <PrototypeSettingsContent />
    </PrototypeBoundary>
  );
}

function LiveAdminSettingsContent({
  explicitRoles,
}: {
  explicitRoles?: readonly UserRole[];
}) {
  const t = useLocalizedText();
  const auth = useAuthRoles(explicitRoles);
  const settingsQuery = useAdminSettings(auth.canAdmin);
  const patchMutation = usePatchAdminSettings();

  const [solverTimeLimitMs, setSolverTimeLimitMs] = useState("5000");
  const [latenessWeight, setLatenessWeight] = useState("100");
  const [travelTimeWeight, setTravelTimeWeight] = useState("10");
  const [unassignedPenalty, setUnassignedPenalty] = useState("10000");
  const [stabilityPenalty, setStabilityPenalty] = useState("120");
  const [solverMode, setSolverMode] = useState<SolverMode>("ortools_with_fallback");
  const [enableFallback, setEnableFallback] = useState(true);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [savedVersion, setSavedVersion] = useState<number | null>(null);

  useEffect(() => {
    const data: AdminSettingsDTO | undefined = settingsQuery.data;
    if (!data) return;
    setSolverTimeLimitMs(String(data.solver_time_limit_ms));
    setLatenessWeight(String(data.lateness_weight));
    setTravelTimeWeight(String(data.travel_time_weight));
    setUnassignedPenalty(String(data.unassigned_penalty));
    setStabilityPenalty(String(data.stability_penalty));
    setSolverMode(data.solver_mode);
    setEnableFallback(data.enable_heuristic_fallback);
  }, [settingsQuery.data]);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const parsedTime = Number(solverTimeLimitMs);
    const parsedLateness = Number(latenessWeight);
    const parsedTravel = Number(travelTimeWeight);
    const parsedUnassigned = Number(unassignedPenalty);
    const parsedStability = Number(stabilityPenalty);

    const nums = [
      parsedTime,
      parsedLateness,
      parsedTravel,
      parsedUnassigned,
      parsedStability,
    ];
    if (
      nums.some((val) => !Number.isInteger(val) || val < 0) ||
      parsedTime < 100
    ) {
      setValidationError(t("adminSettings.validationError"));
      setSavedVersion(null);
      return;
    }

    setValidationError(null);
    setSavedVersion(null);
    patchMutation.mutate(
      {
        solver_time_limit_ms: parsedTime,
        lateness_weight: parsedLateness,
        travel_time_weight: parsedTravel,
        unassigned_penalty: parsedUnassigned,
        stability_penalty: parsedStability,
        solver_mode: solverMode,
        enable_heuristic_fallback: enableFallback,
      },
      {
        onSuccess: (updated) => {
          setSavedVersion(updated.config_version);
        },
      }
    );
  };

  if (auth.isLoading) {
    return (
      <div className="page settings-page" data-testid="settings-page" data-mode="live">
        <div className="panel panel-body" data-testid="admin-settings-loading">
          <LoadingSkeleton variant="card" count={2} />
        </div>
      </div>
    );
  }

  return (
    <div className="page settings-page" data-testid="settings-page" data-mode="live">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="settings" size={14} /> {t("adminSettings.eyebrow")}
          </p>
          <h1 className="page-title">{t("adminSettings.title")}</h1>
          <p className="page-subtitle">{t("adminSettings.subtitle")}</p>
        </div>
        <div className="page-actions">
          <span className="prototype-pill">{t("adminSettings.pill")}</span>
          {auth.canAdmin && (
            <button
              type="button"
              className="button button--secondary"
              onClick={() => void settingsQuery.refetch()}
              disabled={settingsQuery.isFetching}
              data-testid="admin-settings-refresh"
            >
              <Icon name="refresh" size={15} />
              {t("adminSettings.refresh")}
            </button>
          )}
        </div>
      </header>

      <RouteGuard
        allowedRoles={["admin"]}
        principalRoles={auth.roles}
        fallback={
          <section
            className="panel route-guard"
            role="alert"
            aria-live="assertive"
            data-testid="admin-settings-denied"
          >
            <h2>{t("adminSettings.denied.title")}</h2>
            <p>{t("adminSettings.denied.body")}</p>
          </section>
        }
      >
        {settingsQuery.error ? (
          <ErrorState
            error={
              settingsQuery.error instanceof Error
                ? settingsQuery.error
                : "Failed to load admin settings"
            }
            onRetry={() => void settingsQuery.refetch()}
            testId="admin-settings-error"
          />
        ) : settingsQuery.isLoading || !settingsQuery.data ? (
          <div className="panel panel-body" data-testid="admin-settings-loading">
            <LoadingSkeleton variant="card" count={2} />
          </div>
        ) : (
          <>
            <div className="stat-strip" aria-label="Settings metadata">
              <div className="stat-tile">
                <span className="stat-tile__label">{t("adminSettings.meta.version")}</span>
                <strong className="stat-tile__value mono" data-testid="admin-settings-version">
                  v{settingsQuery.data.config_version}
                </strong>
              </div>
              <div className="stat-tile">
                <span className="stat-tile__label">{t("adminSettings.meta.updatedAt")}</span>
                <strong className="stat-tile__value stat-tile__value--small">
                  {formatCairoDateTime(settingsQuery.data.updated_at)}
                </strong>
              </div>
              <div className="stat-tile">
                <span className="stat-tile__label">{t("adminSettings.meta.updatedBy")}</span>
                <strong className="stat-tile__value stat-tile__value--small mono">
                  {settingsQuery.data.updated_by}
                </strong>
              </div>
            </div>

            <section className="panel">
              <form
                className="panel-body form-grid"
                onSubmit={handleSubmit}
                data-testid="admin-settings-form"
                noValidate
              >
                <label className="form-field">
                  <span>{t("adminSettings.field.solverTimeLimit")}</span>
                  <input
                    type="number"
                    className="input"
                    min={100}
                    value={solverTimeLimitMs}
                    onChange={(event) => setSolverTimeLimitMs(event.target.value)}
                    data-testid="admin-solver-time-input"
                  />
                </label>

                <label className="form-field">
                  <span>{t("adminSettings.field.latenessWeight")}</span>
                  <input
                    type="number"
                    className="input"
                    min={0}
                    value={latenessWeight}
                    onChange={(event) => setLatenessWeight(event.target.value)}
                    data-testid="admin-lateness-weight-input"
                  />
                </label>

                <label className="form-field">
                  <span>{t("adminSettings.field.travelTimeWeight")}</span>
                  <input
                    type="number"
                    className="input"
                    min={0}
                    value={travelTimeWeight}
                    onChange={(event) => setTravelTimeWeight(event.target.value)}
                    data-testid="admin-travel-weight-input"
                  />
                </label>

                <label className="form-field">
                  <span>{t("adminSettings.field.unassignedPenalty")}</span>
                  <input
                    type="number"
                    className="input"
                    min={0}
                    value={unassignedPenalty}
                    onChange={(event) => setUnassignedPenalty(event.target.value)}
                    data-testid="admin-unassigned-penalty-input"
                  />
                </label>

                <label className="form-field">
                  <span>{t("adminSettings.field.stabilityPenalty")}</span>
                  <input
                    type="number"
                    className="input"
                    min={0}
                    value={stabilityPenalty}
                    onChange={(event) => setStabilityPenalty(event.target.value)}
                    data-testid="admin-stability-penalty-input"
                  />
                </label>

                <label className="form-field">
                  <span>{t("adminSettings.field.solverMode")}</span>
                  <select
                    className="select"
                    value={solverMode}
                    onChange={(event) => setSolverMode(event.target.value as SolverMode)}
                    data-testid="admin-solver-mode-select"
                  >
                    <option value="ortools_with_fallback">
                      {t("adminSettings.solverMode.ortoolsWithFallback")}
                    </option>
                    <option value="greedy_only">
                      {t("adminSettings.solverMode.greedyOnly")}
                    </option>
                    <option value="ortools_only">
                      {t("adminSettings.solverMode.ortoolsOnly")}
                    </option>
                  </select>
                </label>

                <label className="form-field checkbox-field">
                  <input
                    type="checkbox"
                    checked={enableFallback}
                    onChange={(event) => setEnableFallback(event.target.checked)}
                    data-testid="admin-fallback-checkbox"
                  />
                  <span>{t("adminSettings.field.heuristicFallback")}</span>
                </label>

                {(validationError || patchMutation.error) && (
                  <div
                    className="callout callout--warning"
                    role="alert"
                    data-testid="admin-settings-save-error"
                  >
                    <Icon name="alert" size={16} />
                    <p>
                      {validationError ?? getErrorMessage(patchMutation.error)}
                    </p>
                  </div>
                )}

                {savedVersion !== null && (
                  <div
                    className="callout callout--info"
                    role="status"
                    data-testid="admin-settings-saved"
                  >
                    <Icon name="check" size={16} />
                    <p>{t("adminSettings.saved", { version: savedVersion })}</p>
                  </div>
                )}

                <div className="button-row">
                  <button
                    type="submit"
                    className="button button--primary"
                    disabled={patchMutation.isPending}
                    data-testid="admin-settings-save"
                  >
                    {patchMutation.isPending
                      ? t("adminSettings.saving")
                      : t("adminSettings.save")}
                  </button>
                </div>
              </form>
            </section>
          </>
        )}
      </RouteGuard>
    </div>
  );
}

function PrototypeSettingsContent() {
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

  const selectedStore =
    STORE_OPTIONS.find((store) => store.id === selectedStoreId) ?? STORE_OPTIONS[0];

  return (
    <div className="page settings-page" data-testid="settings-page" data-mode="prototype">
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
          </div>
        </section>
      </div>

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
