import { useState } from "react";
import { getErrorMessage } from "../../api/client";
import type { UUID } from "../../api/types";
import {
  resolvePlanVersion,
  useCurrentPlan,
  useScopedStoreId,
} from "../../api/workflowHooks";
import { EmptyState, ErrorState, Icon, LoadingSkeleton } from "../../components";
import { formatCairoDateTime } from "../../lib/format";
import { useLocalizedText } from "../overview/useLocalizedText";
import { ScenarioComparison } from "./ScenarioComparison";
import { ScenarioForm } from "./ScenarioForm";
import { useRunScenario, useScenarios } from "./useScenarios";

const DEFAULT_STORE_ID: UUID = "11111111-1111-4111-8111-111111111111";

export interface ScenariosPageProps {
  storeId?: UUID;
}

export function ScenariosPage({ storeId }: ScenariosPageProps = {}) {
  const t = useLocalizedText();
  const scopedStoreId = useScopedStoreId(storeId);
  const scenariosQuery = useScenarios(scopedStoreId);
  const currentPlanQuery = useCurrentPlan(scopedStoreId);
  const effectiveStoreId =
    scopedStoreId ?? currentPlanQuery.data?.plan?.store_id ?? DEFAULT_STORE_ID;
  const runScenarioMutation = useRunScenario(scopedStoreId);
  const [selectedId, setSelectedId] = useState<UUID | null>(null);

  const items = scenariosQuery.data?.items ?? [];
  const selectedScenario =
    items.find((item) => item.scenario_id === selectedId) ??
    runScenarioMutation.data ??
    items[0] ??
    null;

  const basePlanVersion = resolvePlanVersion(currentPlanQuery.data);

  return (
    <div className="page scenarios-page" data-testid="scenarios-page">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="layers" size={14} /> {t("scenarios.eyebrow")}
          </p>
          <h1 className="page-title">{t("scenarios.title")}</h1>
          <p className="page-subtitle">{t("scenarios.subtitle")}</p>
        </div>
        <div className="page-actions">
          <button
            type="button"
            className="button button--secondary"
            onClick={() => void scenariosQuery.refetch()}
            disabled={scenariosQuery.isFetching}
            data-testid="scenarios-refresh"
          >
            <Icon name="refresh" size={15} />
            {t("scenarios.refresh")}
          </button>
        </div>
      </header>

      <div className="callout callout--info" data-testid="scenarios-isolation-banner">
        <Icon name="shield" size={16} />
        <div>
          <strong>{t("scenarios.isolationBanner.title")}</strong>
          <p>{t("scenarios.isolationBanner.body")}</p>
        </div>
      </div>

      <ScenarioForm
        storeId={effectiveStoreId}
        basePlanVersion={basePlanVersion}
        isSubmitting={runScenarioMutation.isPending}
        errorMessage={
          runScenarioMutation.error ? getErrorMessage(runScenarioMutation.error) : null
        }
        onSubmit={(request) => {
          runScenarioMutation.mutate(request, {
            onSuccess: (created) => {
              setSelectedId(created.scenario_id);
            },
          });
        }}
      />

      {scenariosQuery.error ? (
        <ErrorState
          error={
            scenariosQuery.error instanceof Error
              ? scenariosQuery.error
              : "Failed to load scenarios"
          }
          onRetry={() => void scenariosQuery.refetch()}
          testId="scenarios-error"
        />
      ) : scenariosQuery.isLoading ? (
        <div className="panel panel-body" data-testid="scenarios-loading">
          <LoadingSkeleton variant="card" count={2} />
        </div>
      ) : items.length === 0 && !runScenarioMutation.data ? (
        <div className="panel">
          <EmptyState
            title={t("scenarios.list.emptyTitle")}
            description={t("scenarios.list.emptyDescription")}
            testId="scenarios-empty"
          />
        </div>
      ) : (
        <div className="two-column-grid">
          <section className="panel">
            <div className="panel-header">
              <div>
                <p className="eyebrow">{t("scenarios.list.eyebrow")}</p>
                <h2>{t("scenarios.list.title")}</h2>
              </div>
              <span className="chip">{items.length}</span>
            </div>
            <div className="table-wrap">
              <table className="data-table" data-testid="scenarios-table">
                <thead>
                  <tr>
                    <th>{t("scenarios.form.name")}</th>
                    <th>{t("scenarios.form.demandMultiplier")}</th>
                    <th>{t("scenarios.form.solverMode")}</th>
                    <th>{t("scenarios.comparison.lateDelta")}</th>
                    <th>{t("audit.table.time")}</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((item) => {
                    const isSelected = selectedScenario?.scenario_id === item.scenario_id;
                    return (
                      <tr
                        key={item.scenario_id}
                        className={isSelected ? "row--selected" : undefined}
                      >
                        <td>
                          <button
                            type="button"
                            className="link-button"
                            onClick={() => setSelectedId(item.scenario_id)}
                            data-testid={`scenario-select-${item.scenario_id}`}
                          >
                            {item.name}
                          </button>
                        </td>
                        <td>{item.demand_multiplier.toFixed(2)}x</td>
                        <td className="mono">{item.solver_mode}</td>
                        <td>
                          {item.comparison.projected_late_orders_delta >= 0
                            ? `+${item.comparison.projected_late_orders_delta}`
                            : item.comparison.projected_late_orders_delta}
                        </td>
                        <td className="nowrap">{formatCairoDateTime(item.created_at)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>

          <ScenarioComparison scenario={selectedScenario} />
        </div>
      )}
    </div>
  );
}
