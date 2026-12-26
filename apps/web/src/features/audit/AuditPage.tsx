import { useMemo, useState } from "react";
import { triggerCsvDownload } from "../../api/csv";
import type { UserRole, UUID } from "../../api/types";
import { useAuthRoles, useScopedStoreId } from "../../api/workflowHooks";
import {
  EmptyState,
  ErrorState,
  Icon,
  LoadingSkeleton,
  RouteGuard,
} from "../../components";
import { useLocalizedText } from "../overview/useLocalizedText";
import { AuditTable } from "./AuditTable";
import { exportAuditToCsv, useAuditEntries } from "./useAudit";

export interface AuditPageProps {
  storeId?: UUID;
  explicitRoles?: readonly UserRole[];
}

export function AuditPage({ storeId, explicitRoles }: AuditPageProps = {}) {
  const t = useLocalizedText();
  const resolvedStoreId = useScopedStoreId(storeId);
  const auth = useAuthRoles(explicitRoles);
  const [actorFilter, setActorFilter] = useState("");
  const [actionFilter, setActionFilter] = useState("");
  const [searchQuery, setSearchQuery] = useState("");

  const auditQuery = useAuditEntries(
    {
      store_id: resolvedStoreId,
      actor_id: actorFilter.trim() || undefined,
      action: actionFilter.trim() || undefined,
      limit: 100,
    },
    auth.canReadAudit
  );

  const items = auditQuery.data?.items ?? [];
  const filteredItems = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (entry) =>
        entry.actor_id.toLowerCase().includes(q) ||
        entry.action.toLowerCase().includes(q) ||
        entry.resource_type.toLowerCase().includes(q) ||
        entry.resource_id.toLowerCase().includes(q) ||
        entry.correlation_id.toLowerCase().includes(q)
    );
  }, [items, searchQuery]);

  const handleExport = () => {
    const csv = exportAuditToCsv(filteredItems);
    triggerCsvDownload("dispatchiq-audit.csv", csv);
  };

  if (auth.isLoading) {
    return (
      <div className="page audit-page" data-testid="audit-page">
        <div className="panel panel-body" data-testid="audit-loading">
          <LoadingSkeleton variant="card" count={2} />
        </div>
      </div>
    );
  }

  return (
    <div className="page audit-page" data-testid="audit-page">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="shield" size={14} /> {t("audit.eyebrow")}
          </p>
          <h1 className="page-title">{t("audit.title")}</h1>
          <p className="page-subtitle">{t("audit.subtitle")}</p>
        </div>
        {auth.canReadAudit && (
          <div className="page-actions">
            <button
              type="button"
              className="button button--secondary"
              onClick={handleExport}
              disabled={filteredItems.length === 0}
              data-testid="audit-export-csv"
            >
              {t("audit.export")}
            </button>
            <button
              type="button"
              className="button button--secondary"
              onClick={() => void auditQuery.refetch()}
              disabled={auditQuery.isFetching}
              data-testid="audit-refresh"
            >
              <Icon name="refresh" size={15} />
              {t("audit.refresh")}
            </button>
          </div>
        )}
      </header>

      <RouteGuard
        allowedRoles={["dispatcher", "admin"]}
        principalRoles={auth.roles}
        fallback={
          <section
            className="panel route-guard"
            role="alert"
            aria-live="assertive"
            data-testid="audit-access-denied"
          >
            <h2>{t("audit.forbidden.title")}</h2>
            <p>{t("audit.forbidden.body")}</p>
          </section>
        }
      >
        <section className="panel">
          <div className="table-toolbar toolbar">
            <div className="search-field">
              <Icon name="search" size={16} />
              <input
                type="search"
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                placeholder={t("audit.filter.search")}
                aria-label={t("audit.filter.search")}
                data-testid="audit-search-input"
              />
            </div>
            <div className="filter-group">
              <input
                type="text"
                className="input"
                value={actorFilter}
                onChange={(event) => setActorFilter(event.target.value)}
                placeholder={t("audit.filter.actor")}
                aria-label={t("audit.filter.actor")}
                data-testid="audit-actor-filter"
              />
              <input
                type="text"
                className="input"
                value={actionFilter}
                onChange={(event) => setActionFilter(event.target.value)}
                placeholder={t("audit.filter.action")}
                aria-label={t("audit.filter.action")}
                data-testid="audit-action-filter"
              />
              <button
                type="button"
                className="button button--ghost"
                onClick={() => {
                  setSearchQuery("");
                  setActorFilter("");
                  setActionFilter("");
                }}
                data-testid="audit-filter-reset"
              >
                {t("audit.filter.reset")}
              </button>
            </div>
          </div>

          {auditQuery.error ? (
            <ErrorState
              error={
                auditQuery.error instanceof Error
                  ? auditQuery.error
                  : "Failed to load audit entries"
              }
              onRetry={() => void auditQuery.refetch()}
              testId="audit-error"
            />
          ) : auditQuery.isLoading ? (
            <div className="panel-body" data-testid="audit-loading">
              <LoadingSkeleton variant="card" count={2} />
            </div>
          ) : filteredItems.length === 0 ? (
            <EmptyState
              title={t("audit.emptyTitle")}
              description={t("audit.emptyDescription")}
              testId="audit-empty"
            />
          ) : (
            <AuditTable entries={filteredItems} />
          )}
        </section>
      </RouteGuard>
    </div>
  );
}
