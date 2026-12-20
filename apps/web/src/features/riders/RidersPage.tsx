import { useState, type FormEvent } from "react";
import { PrototypeBoundary, usePrototype } from "../../app/PrototypeProvider";
import type { RiderResponse } from "../../api/types";
import {
  EmptyRidersState,
  ErrorState,
  Icon,
  InlineError,
  LoadingSkeleton,
} from "../../components";
import { formatGrams, shortId } from "../../lib/format";
import { RidersTable } from "./RidersTable";
import { useRiders } from "./useRiders";

export function RidersPage() {
  return (
    <PrototypeBoundary>
      <RidersPageContent />
    </PrototypeBoundary>
  );
}

function RidersPageContent() {
  const { setRiderAvailability } = usePrototype();
  const { riders, isLoading, isError, isEmptyScenario, retry } = useRiders();
  const [editingRider, setEditingRider] = useState<RiderResponse | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const availableCount = riders.filter((rider) => rider.status === "available").length;
  const busyCount = riders.filter((rider) => rider.status === "available" && rider.is_busy).length;
  const unavailableCount = riders.filter((rider) => rider.status === "unavailable").length;
  const offlineCount = riders.filter((rider) => rider.status === "offline").length;
  const activeOrders = riders.reduce((total, rider) => total + rider.active_orders_count, 0);
  const maxOrders = riders.reduce((total, rider) => total + rider.capacity.max_orders, 0);

  const handleToggle = (rider: RiderResponse) => {
    const targetStatus = rider.status === "available" ? "unavailable" : "available";
    const result = setRiderAvailability(rider.id, targetStatus);
    setActionError(result.ok ? null : (result.error ?? "Rider update failed."));
  };

  const currentEditingRider = editingRider
    ? (riders.find((rider) => rider.id === editingRider.id) ?? null)
    : null;

  return (
    <div className="page riders-page" data-testid="riders-page">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="riders" size={14} /> Fleet control
          </p>
          <h1 className="page-title">Riders</h1>
          <p className="page-subtitle">
            Monitor rider availability, active load, capacity, and location freshness.
          </p>
        </div>
        <div className="page-actions">
          <span className="prototype-pill">Prototype · dispatcher role</span>
        </div>
      </header>

      <div className="stat-strip" aria-label="Rider summary">
        <div className="stat-tile">
          <span className="stat-tile__label">Available</span>
          <strong className="stat-tile__value">{availableCount}</strong>
          <span className="stat-tile__sub">{busyCount} on active routes</span>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">Unavailable</span>
          <strong className="stat-tile__value">{unavailableCount}</strong>
          <span className="stat-tile__sub">Operator controlled</span>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">Offline</span>
          <strong className="stat-tile__value">{offlineCount}</strong>
          <span className="stat-tile__sub">Telemetry controlled</span>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">Active order slots</span>
          <strong className="stat-tile__value">
            {activeOrders}/{maxOrders}
          </strong>
          <span className="stat-tile__sub">Across fleet capacity</span>
        </div>
        <div className="stat-tile">
          <span className="stat-tile__label">Fleet max weight</span>
          <strong className="stat-tile__value">
            {formatGrams(riders.reduce((total, rider) => total + rider.capacity.max_weight_g, 0))}
          </strong>
          <span className="stat-tile__sub">Combined active capacity</span>
        </div>
      </div>

      <section className="panel">
        <div className="panel-header">
          <div>
            <p className="eyebrow">Roster</p>
            <h2>Rider availability &amp; capacity</h2>
            <p className="panel-subtitle">
              Status toggles and capacity edits are simulated browser mutations with audit events.
            </p>
          </div>
          <span className="chip">
            <Icon name="shield" size={13} /> Offline cannot be set manually
          </span>
        </div>

        {actionError && (
          <div className="panel-body panel-body--tight">
            <InlineError message={actionError} />
          </div>
        )}

        {isLoading ? (
          <div className="panel-body">
            <LoadingSkeleton variant="table-row" count={5} />
          </div>
        ) : isError ? (
          <ErrorState
            error="Mock API error — the riders endpoint is unavailable in this scenario."
            onRetry={retry}
            testId="riders-error"
          />
        ) : isEmptyScenario || riders.length === 0 ? (
          <EmptyRidersState />
        ) : (
          <RidersTable
            riders={riders}
            onToggleAvailability={handleToggle}
            onEditCapacity={setEditingRider}
          />
        )}
      </section>

      <p className="panel-footnote page-footnote">
        <Icon name="shield" size={13} /> Capacity limits follow the frozen contract: max orders and
        max weight in grams are enforced together, and cannot drop below current active load.
      </p>

      {currentEditingRider && (
        <CapacityEditor
          key={currentEditingRider.id}
          rider={currentEditingRider}
          onClose={() => setEditingRider(null)}
        />
      )}
    </div>
  );
}

function CapacityEditor({ rider, onClose }: { rider: RiderResponse; onClose: () => void }) {
  const { updateRiderCapacity } = usePrototype();
  const [maxOrders, setMaxOrders] = useState(String(rider.capacity.max_orders));
  const [maxWeight, setMaxWeight] = useState(String(rider.capacity.max_weight_g));
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const parsedOrders = Number(maxOrders);
    const parsedWeight = Number(maxWeight);
    if (!Number.isInteger(parsedOrders) || parsedOrders <= 0) {
      setError("Max orders must be a positive whole number.");
      return;
    }
    if (!Number.isInteger(parsedWeight) || parsedWeight <= 0) {
      setError("Max weight must be a positive whole number of grams.");
      return;
    }
    const result = updateRiderCapacity(rider.id, {
      max_orders: parsedOrders,
      max_weight_g: parsedWeight,
    });
    if (!result.ok) {
      setError(result.error ?? "Capacity update failed.");
      return;
    }
    onClose();
  };

  return (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <form
        className="modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="capacity-modal-title"
        onSubmit={handleSubmit}
        data-testid="capacity-modal"
      >
        <header className="modal-card__header">
          <div>
            <p className="eyebrow">Rider capacity</p>
            <h2 id="capacity-modal-title" className="mono">
              Edit R-{shortId(rider.id, 3)}
            </h2>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label="Close capacity editor"
          >
            <Icon name="close" size={18} />
          </button>
        </header>

        <p className="muted-copy">
          Active load: {rider.active_orders_count} orders · {formatGrams(rider.active_weight_g)}.
          Capacity cannot be lowered below active load.
        </p>

        <div className="form-grid">
          <label className="form-field">
            <span>Max orders</span>
            <input
              type="number"
              min={1}
              step={1}
              value={maxOrders}
              onChange={(event) => setMaxOrders(event.target.value)}
              data-testid="capacity-orders-input"
            />
          </label>
          <label className="form-field">
            <span>Max weight (g)</span>
            <input
              type="number"
              min={1}
              step={500}
              value={maxWeight}
              onChange={(event) => setMaxWeight(event.target.value)}
              data-testid="capacity-weight-input"
            />
          </label>
        </div>

        {error && <InlineError message={error} />}

        <div className="modal-card__actions">
          <button
            type="button"
            className="button button--secondary"
            onClick={onClose}
            data-testid="capacity-cancel-button"
          >
            Cancel
          </button>
          <button
            type="submit"
            className="button button--primary"
            data-testid="capacity-save-button"
          >
            <Icon name="check" size={15} />
            Save capacity
          </button>
        </div>
      </form>
    </div>
  );
}
