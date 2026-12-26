import type { ReactNode } from "react";
import { translate, useOptionalI18n, type TranslationKey } from "../i18n";

function useEmptyCopy() {
  const i18n = useOptionalI18n();
  return (key: TranslationKey) => (i18n ? i18n.t(key) : translate("en", key));
}

interface EmptyStateProps {
  title: string;
  description?: string;
  action?: ReactNode;
  icon?: ReactNode;
  className?: string;
  testId?: string;
}

export function EmptyState({
  title,
  description,
  action,
  icon,
  className = "",
  testId = "empty-state",
}: EmptyStateProps) {
  return (
    <div className={`empty-state ${className}`} data-testid={testId}>
      <div className="empty-state__icon" aria-hidden="true">
        {icon || (
          <svg fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5} width={30} height={30}>
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
            />
          </svg>
        )}
      </div>
      <div className="empty-state__copy">
        <h3 className="empty-state__title">{title}</h3>
        {description && <p className="empty-state__description">{description}</p>}
      </div>
      {action && <div className="empty-state__action">{action}</div>}
    </div>
  );
}

export function EmptyOrdersState({ onCreateOrder }: { onCreateOrder?: () => void } = {}) {
  const t = useEmptyCopy();
  return (
    <EmptyState
      title={t("empty.orders.title")}
      description={t("empty.orders.description")}
      action={
        onCreateOrder && (
          <button type="button" onClick={onCreateOrder} className="button button--primary">
            Create Order
          </button>
        )
      }
      icon={
        <svg fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5} width={30} height={30}>
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M16 11V7a4 4 0 00-8 0v4M5 9h14l1 12H4L5 9z"
          />
        </svg>
      }
      testId="empty-orders-state"
    />
  );
}

export function EmptyRidersState() {
  const t = useEmptyCopy();
  return (
    <EmptyState
      title={t("empty.riders.title")}
      description={t("empty.riders.description")}
      icon={
        <svg fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5} width={30} height={30}>
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0zm6 3a2 2 0 11-4 0 2 2 0 014 0zM7 10a2 2 0 11-4 0 2 2 0 014 0z"
          />
        </svg>
      }
      testId="empty-riders-state"
    />
  );
}

export function EmptyPlanState({ testId = "empty-plan-state" }: { testId?: string } = {}) {
  const t = useEmptyCopy();
  return (
    <EmptyState
      title={t("empty.plan.title")}
      description={t("empty.plan.description")}
      icon={
        <svg fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5} width={30} height={30}>
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4"
          />
        </svg>
      }
      testId={testId}
    />
  );
}

export function EmptyForecastState({ testId = "empty-forecast-state" }: { testId?: string } = {}) {
  const t = useEmptyCopy();
  return (
    <EmptyState
      title={t("empty.forecast.title")}
      description={t("empty.forecast.description")}
      icon={
        <svg fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5} width={30} height={30}>
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z"
          />
        </svg>
      }
      testId={testId}
    />
  );
}

export function EmptySearchState({ query }: { query: string }) {
  return (
    <EmptyState
      title="No results found"
      description={`Your search for "${query}" returned no results. Try a different search term or clear filters.`}
      icon={
        <svg fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5} width={30} height={30}>
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"
          />
        </svg>
      }
      testId="empty-search-state"
    />
  );
}

export function EmptyKPIState() {
  const t = useEmptyCopy();
  return (
    <EmptyState
      title={t("empty.kpis.title")}
      description={t("empty.kpis.description")}
      icon={
        <svg fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5} width={30} height={30}>
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z"
          />
        </svg>
      }
      testId="empty-kpi-state"
    />
  );
}
