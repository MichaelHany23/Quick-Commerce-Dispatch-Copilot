import { useState } from "react";
import { PrototypeBoundary, usePrototype } from "../../app/PrototypeProvider";
import { EmptyOrdersState, ErrorState, Icon, LoadingSkeleton } from "../../components";
import { formatGrams } from "../../lib/format";
import { OrderDetailDrawer } from "./OrderDetailDrawer";
import { OrdersTable } from "./OrdersTable";
import { filterOrders, useOrders, type OrderPriorityFilter, type OrderStatusFilter } from "./useOrders";

const STATUS_FILTERS: { value: OrderStatusFilter; label: string }[] = [
  { value: "all", label: "All statuses" },
  { value: "created", label: "Created" },
  { value: "accepted", label: "Accepted" },
  { value: "picked_up", label: "Picked up" },
  { value: "delivered", label: "Delivered" },
  { value: "cancelled", label: "Cancelled" },
];

export function OrdersPage() {
  return (
    <PrototypeBoundary>
      <OrdersPageContent />
    </PrototypeBoundary>
  );
}

function OrdersPageContent() {
  const { assignments, orders: allOrders } = usePrototype();
  const { orders, isLoading, isError, isEmptyScenario, retry } = useOrders();
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<OrderStatusFilter>("all");
  const [priorityFilter, setPriorityFilter] = useState<OrderPriorityFilter>("all");
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);

  const filtered = filterOrders(orders, {
    query,
    status: statusFilter,
    priority: priorityFilter,
  });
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
    <div className="page orders-page" data-testid="orders-page">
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
                    {option.label}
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
            <button type="button" className="button button--secondary button--sm" onClick={resetFilters}>
              Clear filters
            </button>
          </div>
        ) : (
          <OrdersTable
            orders={filtered}
            assignments={assignments}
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
        />
      )}
    </div>
  );
}
