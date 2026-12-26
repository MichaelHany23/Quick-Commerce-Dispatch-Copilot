import { useContext, useMemo, useState } from "react";
import { QueryClientContext, useQueryClient } from "@tanstack/react-query";
import { PrototypeBoundary, usePrototype } from "../../app/PrototypeProvider";
import { triggerCsvDownload } from "../../api/csv";
import { mockData } from "../../api/mock-adapter";
import type { OrderResponse, UUID } from "../../api/types";
import {
  assignmentsFromPlan,
  resolvePlanVersion,
  useAuthRoles,
  useCurrentPlan,
  useScopedStoreId,
} from "../../api/workflowHooks";
import { EmptyOrdersState, ErrorState, Icon, LoadingSkeleton } from "../../components";
import { formatGrams } from "../../lib/format";
import { useLocalizedText, type LocalizedText } from "../overview/useLocalizedText";
import { OrderDetailDrawer } from "./OrderDetailDrawer";
import {
  DEFAULT_ORDER_SORT,
  exportOrdersToCsv,
  filterOrders as filterWorkflowOrders,
  paginateOrders,
  sortOrders,
  type OrderPriorityFilter,
  type OrderRiskFilter,
  type OrderSortKey,
  type OrderSortState,
  type OrderStatusFilter,
} from "./ordersWorkflow";
import { OrdersTable } from "./OrdersTable";
import { useOrders } from "./useOrders";
import { ordersQueryKey, useLiveOrders } from "./useLiveOrders";

export type OrdersMode = "prototype" | "live";

export interface OrdersPageProps {
  /**
   * Explicit mode. When omitted, a surrounding TanStack Query client selects
   * the live API workflow (as mounted by App), while bare standalone renders
   * keep the offline prototype fixtures used by legacy tests.
   */
  mode?: OrdersMode;
  storeId?: UUID;
}

export function OrdersPage({ mode, storeId }: OrdersPageProps = {}) {
  const queryClient = useContext(QueryClientContext);
  const resolvedStoreId = useScopedStoreId(storeId);
  const resolvedMode: OrdersMode = mode ?? (queryClient ? "live" : "prototype");

  if (resolvedMode === "live") {
    return <LiveOrdersContent storeId={resolvedStoreId} />;
  }

  return (
    <PrototypeBoundary>
      <PrototypeOrdersContent />
    </PrototypeBoundary>
  );
}

const STATUS_FILTERS: { value: OrderStatusFilter; labelKey: Parameters<LocalizedText>[0] }[] = [
  { value: "all", labelKey: "orders.filter.status.all" },
  { value: "created", labelKey: "orders.filter.status.created" },
  { value: "accepted", labelKey: "orders.filter.status.accepted" },
  { value: "picked_up", labelKey: "orders.filter.status.picked_up" },
  { value: "delivered", labelKey: "orders.filter.status.delivered" },
  { value: "cancelled", labelKey: "orders.filter.status.cancelled" },
];

const RISK_FILTERS: { value: OrderRiskFilter; labelKey: Parameters<LocalizedText>[0] }[] = [
  { value: "all", labelKey: "orders.filter.risk.all" },
  { value: "high", labelKey: "orders.filter.risk.high" },
  { value: "medium", labelKey: "orders.filter.risk.medium" },
  { value: "low", labelKey: "orders.filter.risk.low" },
];

function PrototypeOrdersContent() {
  const { assignments, orders: allOrders } = usePrototype();
  const { orders, isLoading, isError, isEmptyScenario, retry } = useOrders();
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<OrderStatusFilter>("all");
  const [priorityFilter, setPriorityFilter] = useState<OrderPriorityFilter>("all");
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);

  const filtered = useMemo(
    () =>
      filterWorkflowOrders(
        orders,
        { query, status: statusFilter, priority: priorityFilter },
        { riskByOrderId: mockData.orderRisk }
      ),
    [orders, query, statusFilter, priorityFilter]
  );
  const selectedOrder = allOrders.find((order) => order.id === selectedOrderId) ?? null;
  const selectedAssignment =
    assignments.find((assignment) => assignment.order_id === selectedOrderId) ?? null;

  const openOrders = orders.filter(
    (order) => order.status === "created" || order.status === "accepted"
  ).length;
  const highPriority = orders.filter((order) => order.priority >= 3).length;
  const unassigned = orders.filter(
    (order) =>
      !assignments.some((assignment) => assignment.order_id === order.id) &&
      order.status !== "delivered" &&
      order.status !== "cancelled"
  ).length;

  const resetFilters = () => {
    setQuery("");
    setStatusFilter("all");
    setPriorityFilter("all");
  };

  return (
    <div className="page orders-page" data-testid="orders-page" data-mode="prototype">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="orders" size={14} /> Demand intake
          </p>
          <h1 className="page-title">Orders</h1>
          <p className="page-subtitle">
            Search, filter, inspect, and reprioritize orders against the current dispatch plan.
          </p>
        </div>
        <div className="page-actions">
          <span className="prototype-pill">Prototype · simulated mutations</span>
        </div>
      </header>

      <div className="stat-strip" aria-label="Order summary">
        <div className="stat-tile">
          <span className="stat-tile__label">Total orders</span>
          <strong className="stat-tile__value">{orders.length}</strong>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">Open queue</span>
          <strong className="stat-tile__value">{openOrders}</strong>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">High priority</span>
          <strong className="stat-tile__value">{highPriority}</strong>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">Awaiting plan</span>
          <strong className="stat-tile__value">{unassigned}</strong>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">Combined weight</span>
          <strong className="stat-tile__value">
            {formatGrams(orders.reduce((total, order) => total + order.weight_g, 0))}
          </strong>
        </div>
      </div>

      <section className="panel">
        <div className="table-toolbar">
          <div className="search-field">
            <Icon name="search" size={16} />
            <label className="sr-only" htmlFor="orders-search">
              Search orders
            </label>
            <input
              id="orders-search"
              type="search"
              placeholder="Search ID, status, priority, items..."
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              data-testid="orders-search"
            />
          </div>
          <div className="filter-group">
            <label className="select-field">
              <span className="sr-only">Filter by status</span>
              <Icon name="filter" size={15} />
              <select
                value={statusFilter}
                onChange={(event) => setStatusFilter(event.target.value as OrderStatusFilter)}
                className="select"
                data-testid="orders-status-filter"
              >
                {STATUS_FILTERS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.value === "all"
                      ? "All statuses"
                      : option.value === "picked_up"
                        ? "Picked up"
                        : option.value.charAt(0).toUpperCase() + option.value.slice(1)}
                  </option>
                ))}
              </select>
            </label>
            <label className="select-field">
              <span className="sr-only">Filter by priority</span>
              <Icon name="activity" size={15} />
              <select
                value={priorityFilter}
                onChange={(event) => setPriorityFilter(event.target.value as OrderPriorityFilter)}
                className="select"
                data-testid="orders-priority-filter"
              >
                <option value="all">All priorities</option>
                <option value="high">High priority (P3+)</option>
                <option value="standard">Standard (P1–P2)</option>
              </select>
            </label>
            <button type="button" className="button button--ghost" onClick={resetFilters}>
              Reset
            </button>
          </div>
        </div>

        {isLoading ? (
          <div className="panel-body">
            <LoadingSkeleton variant="table-row" count={6} />
          </div>
        ) : isError ? (
          <ErrorState
            error="Mock API error — the orders endpoint is unavailable in this scenario."
            onRetry={retry}
            testId="orders-error"
          />
        ) : isEmptyScenario || orders.length === 0 ? (
          <EmptyOrdersState />
        ) : filtered.length === 0 ? (
          <div className="empty-filter-state" data-testid="orders-filter-empty">
            <p>No orders match the current filters.</p>
            <button
              type="button"
              className="button button--secondary button--sm"
              onClick={resetFilters}
            >
              Clear filters
            </button>
          </div>
        ) : (
          <OrdersTable
            orders={filtered}
            assignments={assignments}
            riskByOrderId={mockData.orderRisk}
            selectedOrderId={selectedOrderId}
            onSelect={setSelectedOrderId}
          />
        )}
      </section>

      <p className="panel-footnote page-footnote">
        <Icon name="shield" size={13} /> Mutations are browser-only simulations. Priority changes
        validate 1–10, record an audit event, and wait for the next re-plan.
      </p>

      {selectedOrder && (
        <OrderDetailDrawer
          order={selectedOrder}
          assignment={selectedAssignment}
          onClose={() => setSelectedOrderId(null)}
          riskScore={mockData.orderRisk[selectedOrder.id]}
        />
      )}
    </div>
  );
}

function LiveOrdersContent({ storeId }: { storeId?: UUID }) {
  const t = useLocalizedText();
  const queryClient = useQueryClient();
  const ordersQuery = useLiveOrders(storeId);
  const planQuery = useCurrentPlan(storeId);
  const { canDispatch } = useAuthRoles();

  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<OrderStatusFilter>("all");
  const [priorityFilter, setPriorityFilter] = useState<OrderPriorityFilter>("all");
  const [riskFilter, setRiskFilter] = useState<OrderRiskFilter>("all");
  const [sort, setSort] = useState<OrderSortState>(DEFAULT_ORDER_SORT);
  const [page, setPage] = useState(1);
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);

  const orders = ordersQuery.data ?? [];
  const assignments = assignmentsFromPlan(planQuery.data);
  const planVersion = resolvePlanVersion(planQuery.data);

  const filtered = useMemo(
    () =>
      filterWorkflowOrders(
        orders,
        { query, status: statusFilter, priority: priorityFilter, risk: riskFilter },
        { assignments }
      ),
    [orders, query, statusFilter, priorityFilter, riskFilter, assignments]
  );
  const sorted = useMemo(() => sortOrders(filtered, sort), [filtered, sort]);
  const pageData = useMemo(() => paginateOrders(sorted, page), [sorted, page]);

  const selectedOrder = orders.find((order) => order.id === selectedOrderId) ?? null;
  const selectedAssignment =
    assignments.find((assignment) => assignment.order_id === selectedOrderId) ?? null;

  const openOrders = orders.filter(
    (order) => order.status === "created" || order.status === "accepted"
  ).length;
  const highPriority = orders.filter((order) => order.priority >= 3).length;
  const awaitingPlan = orders.filter(
    (order) =>
      !assignments.some((assignment) => assignment.order_id === order.id) &&
      order.status !== "delivered" &&
      order.status !== "cancelled"
  ).length;
  const combinedWeight = orders.reduce((total, order) => total + order.weight_g, 0);

  const resetFilters = () => {
    setQuery("");
    setStatusFilter("all");
    setPriorityFilter("all");
    setRiskFilter("all");
    setPage(1);
  };

  const toggleSort = (key: OrderSortKey) => {
    setSort((previous) =>
      previous.key === key
        ? { key, direction: previous.direction === "asc" ? "desc" : "asc" }
        : { key, direction: "asc" }
    );
    setPage(1);
  };

  const handleExport = () => {
    const csv = exportOrdersToCsv(sorted, { assignments });
    triggerCsvDownload("dispatchiq-orders.csv", csv);
  };

  const handleOrderConfirmed = (updated: OrderResponse) => {
    queryClient.setQueryData<OrderResponse[]>(ordersQueryKey(storeId), (previous) => {
      if (!previous) return previous;
      return previous.map((order) => (order.id === updated.id ? updated : order));
    });
  };

  const reloadPlanAndOrders = async () => {
    await Promise.all([planQuery.refetch(), ordersQuery.refetch()]);
  };

  return (
    <div
      className="page orders-page"
      data-testid="orders-page"
      data-mode="live"
      dir="auto"
    >
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="orders" size={14} /> {t("orders.eyebrow")}
          </p>
          <h1 className="page-title">{t("orders.title")}</h1>
          <p className="page-subtitle">{t("orders.subtitle")}</p>
        </div>
        <div className="page-actions">
          <span
            className="prototype-pill"
            data-testid="orders-role-pill"
            data-can-dispatch={canDispatch ? "true" : "false"}
          >
            {canDispatch ? t("orders.pill.liveDispatcher") : t("orders.pill.liveViewer")}
          </span>
        </div>
      </header>

      <div className="stat-strip" aria-label={t("orders.summary.label")}>
        <div className="stat-tile">
          <span className="stat-tile__label">{t("orders.stat.total")}</span>
          <strong className="stat-tile__value" data-testid="orders-stat-total">
            {orders.length}
          </strong>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">{t("orders.stat.open")}</span>
          <strong className="stat-tile__value">{openOrders}</strong>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">{t("orders.stat.highPriority")}</span>
          <strong className="stat-tile__value">{highPriority}</strong>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">{t("orders.stat.awaitingPlan")}</span>
          <strong className="stat-tile__value">{awaitingPlan}</strong>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">{t("orders.stat.weight")}</span>
          <strong className="stat-tile__value">{formatGrams(combinedWeight)}</strong>
        </div>
      </div>

      <section className="panel">
        <div className="table-toolbar">
          <div className="search-field">
            <Icon name="search" size={16} />
            <label className="sr-only" htmlFor="orders-search">
              {t("orders.search.label")}
            </label>
            <input
              id="orders-search"
              type="search"
              placeholder={t("orders.search.placeholder")}
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
                setPage(1);
              }}
              data-testid="orders-search"
            />
          </div>
          <div className="filter-group">
            <label className="select-field">
              <span className="sr-only">{t("orders.filter.status.label")}</span>
              <Icon name="filter" size={15} />
              <select
                value={statusFilter}
                onChange={(event) => {
                  setStatusFilter(event.target.value as OrderStatusFilter);
                  setPage(1);
                }}
                className="select"
                data-testid="orders-status-filter"
              >
                {STATUS_FILTERS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {t(option.labelKey)}
                  </option>
                ))}
              </select>
            </label>
            <label className="select-field">
              <span className="sr-only">{t("orders.filter.priority.label")}</span>
              <Icon name="activity" size={15} />
              <select
                value={priorityFilter}
                onChange={(event) => {
                  setPriorityFilter(event.target.value as OrderPriorityFilter);
                  setPage(1);
                }}
                className="select"
                data-testid="orders-priority-filter"
              >
                <option value="all">{t("orders.filter.priority.all")}</option>
                <option value="high">{t("orders.filter.priority.high")}</option>
                <option value="standard">{t("orders.filter.priority.standard")}</option>
              </select>
            </label>
            <label className="select-field">
              <span className="sr-only">{t("orders.filter.risk.label")}</span>
              <Icon name="alert" size={15} />
              <select
                value={riskFilter}
                onChange={(event) => {
                  setRiskFilter(event.target.value as OrderRiskFilter);
                  setPage(1);
                }}
                className="select"
                data-testid="orders-risk-filter"
              >
                {RISK_FILTERS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {t(option.labelKey)}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className="button button--ghost"
              onClick={resetFilters}
              data-testid="orders-reset-filters"
            >
              {t("orders.filter.reset")}
            </button>
            <button
              type="button"
              className="button button--secondary"
              onClick={handleExport}
              aria-label={t("orders.export.aria")}
              data-testid="orders-export-csv"
            >
              <Icon name="layers" size={14} />
              {t("orders.export.button")}
            </button>
            <button
              type="button"
              className="button button--secondary"
              onClick={() => {
                void ordersQuery.refetch();
                void planQuery.refetch();
              }}
              disabled={ordersQuery.isFetching}
              data-testid="orders-refresh"
            >
              <Icon name="refresh" size={14} />
              {t("orders.refresh")}
            </button>
          </div>
        </div>

        {ordersQuery.isLoading ? (
          <div className="panel-body" role="status" aria-label={t("orders.loading")}>
            <LoadingSkeleton variant="table-row" count={6} />
          </div>
        ) : ordersQuery.isError ? (
          <ErrorState
            error={
              ordersQuery.error instanceof Error
                ? ordersQuery.error
                : getLiveErrorMessage(ordersQuery.error)
            }
            onRetry={() => void ordersQuery.refetch()}
            testId="orders-error"
          />
        ) : orders.length === 0 ? (
          <EmptyOrdersState />
        ) : filtered.length === 0 ? (
          <div className="empty-filter-state" data-testid="orders-filter-empty">
            <p>{t("orders.filter.empty")}</p>
            <button
              type="button"
              className="button button--secondary button--sm"
              onClick={resetFilters}
            >
              {t("orders.filter.clear")}
            </button>
          </div>
        ) : (
          <>
            <OrdersTable
              orders={pageData.items}
              assignments={assignments}
              selectedOrderId={selectedOrderId}
              onSelect={setSelectedOrderId}
              sort={sort}
              onSortChange={toggleSort}
            />
            <div
              className="table-toolbar"
              data-testid="orders-pagination"
              aria-label={t("orders.pagination.label")}
            >
              <span className="muted-copy" data-testid="orders-pagination-info">
                {t("orders.pagination.info", {
                  start: pageData.start,
                  end: pageData.end,
                  total: pageData.total,
                })}
              </span>
              <div className="filter-group">
                <button
                  type="button"
                  className="button button--secondary button--sm"
                  onClick={() => setPage((current) => Math.max(1, current - 1))}
                  disabled={pageData.page <= 1}
                  data-testid="orders-pagination-prev"
                >
                  {t("orders.pagination.previous")}
                </button>
                <span className="muted-copy" data-testid="orders-pagination-page">
                  {t("orders.pagination.page", {
                    page: pageData.page,
                    totalPages: pageData.totalPages,
                  })}
                </span>
                <button
                  type="button"
                  className="button button--secondary button--sm"
                  onClick={() =>
                    setPage((current) => Math.min(pageData.totalPages, current + 1))
                  }
                  disabled={pageData.page >= pageData.totalPages}
                  data-testid="orders-pagination-next"
                >
                  {t("orders.pagination.next")}
                </button>
              </div>
            </div>
          </>
        )}
      </section>

      <p className="panel-footnote page-footnote">
        <Icon name="shield" size={13} />{" "}
        {canDispatch ? t("orders.footnote.live") : t("orders.footnote.viewer")}
      </p>

      {selectedOrder && (
        <OrderDetailDrawer
          mode="live"
          order={selectedOrder}
          assignment={selectedAssignment}
          onClose={() => setSelectedOrderId(null)}
          riskScore={undefined}
          canDispatch={canDispatch}
          planVersion={planVersion}
          planReady={planQuery.isSuccess}
          planError={planQuery.isError}
          onOrderConfirmed={handleOrderConfirmed}
          onReload={reloadPlanAndOrders}
        />
      )}
    </div>
  );
}

function getLiveErrorMessage(error: unknown): string | null {
  if (!error) return null;
  if (typeof error === "string") return error;
  return null;
}
