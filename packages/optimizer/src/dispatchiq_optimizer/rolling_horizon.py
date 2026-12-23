"""Rolling-horizon event coalescing, freeze enforcement, stability penalty, and plan diff.

Implements O04 purely in the optimizer domain layer (no SQL/HTTP coupling):
- Consumes rider status/capacity, order creation/lifecycle/cancellation/priority,
  manual-replan, and plan-apply-confirmed events.
- Deduplicates duplicate events idempotently by ``event_id`` and ``idempotency_key``.
- Coalesces burst events into a single deterministic planning cycle and tracks a
  monotonic ``input_event_watermark``.
- Rejects stale plan applies/mutations with ``StaleVersion``.
- Freezes ``PICKED_UP`` orders so they are never dropped or reassigned.
- Starts riders at their current positions and ``decision_time``.
- Applies configurable ``stability_penalty`` and ``min_improvement_threshold`` so
  near-equal re-plan cycles do not churn assignments.
- Records structured ``PlanDiff`` metadata on every cycle.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

from dispatchiq_core.errors import DomainValidationError, StaleVersion
from dispatchiq_core.events import (
    EventEnvelope,
    OrderAcceptedPayload,
    OrderCancelledPayload,
    OrderCreatedPayload,
    OrderDeliveredPayload,
    OrderPickedUpPayload,
    OrderPriorityChangedPayload,
    PlanApplyConfirmedPayload,
    PlanReplanRequestedPayload,
    RiderCapacityChangedPayload,
    RiderStatusChangedPayload,
)
from dispatchiq_core.models import (
    Assignment,
    DispatchPlan,
    DispatchProblem,
    GeoPoint,
    Order,
    OrderStatus,
    Plan,
    Rider,
    RiderStatus,
    SolverConfig,
    Store,
    TriggerType,
    validate_order_transition,
)
from dispatchiq_core.ports import TravelTimeProvider

from dispatchiq_optimizer.fallback import (
    FallbackBranch,
    FallbackLadderConfig,
    FallbackOutcome,
    SolverCallable,
    solve_with_fallback,
)

_ELIGIBLE_ORDER_STATUSES = frozenset({OrderStatus.CREATED, OrderStatus.ACCEPTED})

_TRIGGER_PRIORITY: dict[TriggerType, int] = {
    TriggerType.COPILOT_CONFIRMED: 7,
    TriggerType.MANUAL_REPLAN: 6,
    TriggerType.RIDER_UNAVAILABLE: 5,
    TriggerType.ORDER_CANCELLED: 4,
    TriggerType.ORDER_INGESTED: 3,
    TriggerType.SIMULATOR: 2,
    TriggerType.SCHEDULED: 1,
}


def _require_non_negative_int(value: object, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DomainValidationError(
            f"{field_name} must be a non-negative integer",
            details={"field": field_name, "value": repr(value)},
        )
    return value


def _require_positive_int(value: object, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DomainValidationError(
            f"{field_name} must be a positive integer",
            details={"field": field_name, "value": repr(value)},
        )
    return value


def _require_utc(ts: datetime, *, field_name: str) -> datetime:
    if isinstance(ts, bool) or not isinstance(ts, datetime):
        raise DomainValidationError(f"{field_name} must be an aware datetime")
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise DomainValidationError(f"{field_name} must be timezone-aware UTC")
    return ts.astimezone(UTC)


def _point_key(point: GeoPoint) -> tuple[float, float]:
    return (point.latitude, point.longitude)


def _select_trigger(triggers: Sequence[TriggerType]) -> TriggerType:
    if not triggers:
        return TriggerType.SCHEDULED
    return max(triggers, key=lambda trigger: (_TRIGGER_PRIORITY[trigger], trigger.value))


@dataclass(frozen=True)
class RollingHorizonConfig:
    """Validated configuration for rolling-horizon coalescing and anti-churn stability."""

    burst_coalesce_window_s: int = 30
    stability_penalty: int = 120
    min_improvement_threshold: int = 120
    solver_time_limit_ms: int = 6000
    fallback_config: FallbackLadderConfig = FallbackLadderConfig()

    def __post_init__(self) -> None:
        _require_non_negative_int(
            self.burst_coalesce_window_s,
            field_name="burst_coalesce_window_s",
        )
        _require_non_negative_int(self.stability_penalty, field_name="stability_penalty")
        _require_non_negative_int(
            self.min_improvement_threshold,
            field_name="min_improvement_threshold",
        )
        _require_positive_int(self.solver_time_limit_ms, field_name="solver_time_limit_ms")
        if not isinstance(self.fallback_config, FallbackLadderConfig):
            raise DomainValidationError("fallback_config must be a FallbackLadderConfig instance")


@dataclass(frozen=True)
class PlanDiff:
    """Deterministic assignment diff between a prior plan and a candidate/next plan."""

    base_plan_version: int
    next_plan_version: int
    added_order_ids: tuple[UUID, ...]
    removed_order_ids: tuple[UUID, ...]
    reassigned_orders: tuple[tuple[UUID, UUID, UUID], ...]
    unchanged_order_ids: tuple[UUID, ...]
    frozen_order_ids: tuple[UUID, ...]

    @property
    def churn_count(self) -> int:
        """Number of orders reassigned to a different rider."""
        return len(self.reassigned_orders)


@dataclass(frozen=True)
class RollingEventBatch:
    """Coalesced, deduplicated event batch applied in a rolling-horizon cycle."""

    applied_events: tuple[EventEnvelope, ...]
    duplicate_event_ids: tuple[UUID, ...]
    coalesced_triggers: tuple[TriggerType, ...]
    selected_trigger: TriggerType
    input_event_watermark: int
    requires_replan: bool


@dataclass(frozen=True)
class RollingHorizonState:
    """Immutable store dispatch state maintained across rolling-horizon cycles."""

    store: Store
    riders: tuple[Rider, ...]
    orders: tuple[Order, ...]
    current_plan: Plan | None = None
    input_event_watermark: int = 0
    processed_event_ids: frozenset[UUID] = frozenset()
    processed_idempotency_keys: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _require_non_negative_int(
            self.input_event_watermark,
            field_name="input_event_watermark",
        )
        object.__setattr__(self, "riders", tuple(self.riders))
        object.__setattr__(self, "orders", tuple(self.orders))
        object.__setattr__(self, "processed_event_ids", frozenset(self.processed_event_ids))
        object.__setattr__(
            self,
            "processed_idempotency_keys",
            frozenset(self.processed_idempotency_keys),
        )


@dataclass(frozen=True)
class RollingHorizonResult:
    """Full traceable output of one rolling-horizon planning cycle."""

    state: RollingHorizonState
    batch: RollingEventBatch
    fallback_outcome: FallbackOutcome | None
    published_plan: Plan | None
    retained_without_churn: bool
    stability_penalty_cost: int
    plan_diff: PlanDiff


def compute_plan_diff(
    prior_plan: Plan | None,
    candidate_assignments: Sequence[Assignment],
    *,
    next_plan_version: int,
    frozen_order_ids: frozenset[UUID] = frozenset(),
) -> PlanDiff:
    """Compute a deterministic assignment diff from ``prior_plan`` to ``candidate_assignments``."""
    prior_by_order: dict[UUID, UUID] = (
        {assignment.order_id: assignment.rider_id for assignment in prior_plan.assignments}
        if prior_plan is not None
        else {}
    )
    next_by_order: dict[UUID, UUID] = {
        assignment.order_id: assignment.rider_id for assignment in candidate_assignments
    }

    added = tuple(sorted((set(next_by_order) - set(prior_by_order)), key=str))
    removed = tuple(sorted((set(prior_by_order) - set(next_by_order)), key=str))

    reassigned: list[tuple[UUID, UUID, UUID]] = []
    unchanged: list[UUID] = []
    for order_id in sorted(set(prior_by_order) & set(next_by_order), key=str):
        old_rider = prior_by_order[order_id]
        new_rider = next_by_order[order_id]
        if old_rider != new_rider:
            reassigned.append((order_id, old_rider, new_rider))
        else:
            unchanged.append(order_id)

    return PlanDiff(
        base_plan_version=prior_plan.version if prior_plan is not None else 0,
        next_plan_version=next_plan_version,
        added_order_ids=added,
        removed_order_ids=removed,
        reassigned_orders=tuple(reassigned),
        unchanged_order_ids=tuple(unchanged),
        frozen_order_ids=tuple(sorted(frozen_order_ids, key=str)),
    )


def _check_expected_version(
    *,
    expected_plan_version: int | None,
    current_version: int,
    event: EventEnvelope,
) -> None:
    if expected_plan_version is None:
        if current_version != 0:
            raise StaleVersion(
                f"Event {event.event_type.value} expected no prior plan, "
                f"but current plan version is {current_version}",
                details={
                    "event_id": str(event.event_id),
                    "event_type": event.event_type.value,
                    "expected_plan_version": None,
                    "current_plan_version": current_version,
                },
            )
        return
    if expected_plan_version != current_version:
        raise StaleVersion(
            f"Stale plan version on {event.event_type.value}: expected "
            f"{expected_plan_version}, current is {current_version}",
            details={
                "event_id": str(event.event_id),
                "event_type": event.event_type.value,
                "expected_plan_version": expected_plan_version,
                "current_plan_version": current_version,
            },
        )


def coalesce_and_apply_events(
    state: RollingHorizonState,
    events: Sequence[EventEnvelope | tuple[int, EventEnvelope]],
    *,
    rider_positions: Mapping[UUID, GeoPoint] | None = None,
) -> tuple[RollingHorizonState, RollingEventBatch]:
    """Deduplicate, coalesce, and apply an incoming batch of domain events.

    Events may be supplied either as bare ``EventEnvelope`` objects or as
    ``(stream_seq, EventEnvelope)`` pairs. Duplicate ``event_id`` or
    ``idempotency_key`` entries are skipped idempotently. Stale plan versions on
    plan confirms, replan requests, priority changes, or rider updates raise
    ``StaleVersion``.
    """
    current_version = state.current_plan.version if state.current_plan is not None else 0

    normalized_events: list[tuple[int | None, EventEnvelope]] = []
    for item in events:
        if isinstance(item, tuple):
            raw_seq, env = item
            _require_non_negative_int(raw_seq, field_name="stream_seq")
            if not isinstance(env, EventEnvelope):
                raise DomainValidationError("Event tuple second element must be EventEnvelope")
            normalized_events.append((raw_seq, env))
        elif isinstance(item, EventEnvelope):
            normalized_events.append((None, item))
        else:
            raise DomainValidationError(
                f"Expected EventEnvelope or (seq, EventEnvelope), got {type(item).__name__}"
            )

    normalized_events.sort(
        key=lambda pair: (
            pair[0] if pair[0] is not None else -1,
            pair[1].occurred_at,
            str(pair[1].event_id),
        )
    )

    riders_by_id: dict[UUID, Rider] = {rider.id: rider for rider in state.riders}
    orders_by_id: dict[UUID, Order] = {order.id: order for order in state.orders}
    seen_event_ids = set(state.processed_event_ids)
    seen_idempotency_keys = set(state.processed_idempotency_keys)
    watermark = state.input_event_watermark

    applied: list[EventEnvelope] = []
    duplicate_ids: list[UUID] = []
    triggers: list[TriggerType] = []

    for seq, event in normalized_events:
        if event.event_id in seen_event_ids or event.idempotency_key in seen_idempotency_keys:
            duplicate_ids.append(event.event_id)
            if seq is not None and seq > watermark:
                watermark = seq
            continue

        parsed = event.parse_payload()

        if isinstance(parsed, OrderCreatedPayload):
            if parsed.store_id == state.store.id:
                orders_by_id[parsed.order_id] = Order(
                    id=parsed.order_id,
                    store_id=parsed.store_id,
                    customer_location=parsed.customer_location,
                    created_at=parsed.created_at,
                    ready_at=parsed.ready_at,
                    promised_by=parsed.promised_by,
                    items=parsed.items,
                    weight_g=parsed.weight_g,
                    status=OrderStatus.CREATED,
                    priority=parsed.priority,
                )
                triggers.append(TriggerType.ORDER_INGESTED)

        elif isinstance(parsed, OrderAcceptedPayload):
            existing = orders_by_id.get(parsed.order_id)
            if existing is not None:
                validate_order_transition(existing.status, OrderStatus.ACCEPTED)
                orders_by_id[parsed.order_id] = existing.model_copy(
                    update={"status": OrderStatus.ACCEPTED}
                )

        elif isinstance(parsed, OrderPickedUpPayload):
            existing = orders_by_id.get(parsed.order_id)
            if existing is not None:
                validate_order_transition(existing.status, OrderStatus.PICKED_UP)
                orders_by_id[parsed.order_id] = existing.model_copy(
                    update={"status": OrderStatus.PICKED_UP}
                )

        elif isinstance(parsed, OrderDeliveredPayload):
            existing = orders_by_id.get(parsed.order_id)
            if existing is not None:
                validate_order_transition(existing.status, OrderStatus.DELIVERED)
                orders_by_id[parsed.order_id] = existing.model_copy(
                    update={"status": OrderStatus.DELIVERED}
                )

        elif isinstance(parsed, OrderCancelledPayload):
            existing = orders_by_id.get(parsed.order_id)
            if existing is not None:
                validate_order_transition(existing.status, OrderStatus.CANCELLED)
                orders_by_id[parsed.order_id] = existing.model_copy(
                    update={"status": OrderStatus.CANCELLED}
                )
                triggers.append(TriggerType.ORDER_CANCELLED)

        elif isinstance(parsed, OrderPriorityChangedPayload):
            _check_expected_version(
                expected_plan_version=parsed.expected_plan_version,
                current_version=current_version,
                event=event,
            )
            existing = orders_by_id.get(parsed.order_id)
            if existing is not None:
                orders_by_id[parsed.order_id] = existing.model_copy(
                    update={"priority": parsed.new_priority}
                )
                triggers.append(TriggerType.MANUAL_REPLAN)

        elif isinstance(parsed, RiderStatusChangedPayload):
            _check_expected_version(
                expected_plan_version=parsed.expected_plan_version,
                current_version=current_version,
                event=event,
            )
            rider = riders_by_id.get(parsed.rider_id)
            if rider is not None:
                riders_by_id[parsed.rider_id] = rider.model_copy(
                    update={"status": parsed.new_status}
                )
                if parsed.new_status != RiderStatus.AVAILABLE:
                    triggers.append(TriggerType.RIDER_UNAVAILABLE)
                else:
                    triggers.append(TriggerType.MANUAL_REPLAN)

        elif isinstance(parsed, RiderCapacityChangedPayload):
            _check_expected_version(
                expected_plan_version=parsed.expected_plan_version,
                current_version=current_version,
                event=event,
            )
            rider = riders_by_id.get(parsed.rider_id)
            if rider is not None:
                riders_by_id[parsed.rider_id] = rider.model_copy(
                    update={"capacity": parsed.new_capacity}
                )
                triggers.append(TriggerType.MANUAL_REPLAN)

        elif isinstance(parsed, PlanReplanRequestedPayload):
            if parsed.store_id == state.store.id:
                _check_expected_version(
                    expected_plan_version=parsed.expected_plan_version,
                    current_version=current_version,
                    event=event,
                )
                triggers.append(parsed.trigger)

        elif isinstance(parsed, PlanApplyConfirmedPayload) and parsed.store_id == state.store.id:
            _check_expected_version(
                expected_plan_version=parsed.expected_plan_version,
                current_version=current_version,
                event=event,
            )
            triggers.append(TriggerType.COPILOT_CONFIRMED)

        seen_event_ids.add(event.event_id)
        seen_idempotency_keys.add(event.idempotency_key)
        applied.append(event)
        if seq is not None:
            watermark = max(watermark, seq)
        else:
            watermark += 1

    if rider_positions:
        for rider_id, new_location in rider_positions.items():
            rider = riders_by_id.get(rider_id)
            if rider is not None:
                riders_by_id[rider_id] = rider.model_copy(update={"current_location": new_location})

    unique_triggers = tuple(dict.fromkeys(triggers))
    selected_trigger = _select_trigger(unique_triggers)
    next_state = RollingHorizonState(
        store=state.store,
        riders=tuple(riders_by_id[rid] for rid in sorted(riders_by_id, key=str)),
        orders=tuple(orders_by_id[oid] for oid in sorted(orders_by_id, key=str)),
        current_plan=state.current_plan,
        input_event_watermark=watermark,
        processed_event_ids=frozenset(seen_event_ids),
        processed_idempotency_keys=frozenset(seen_idempotency_keys),
    )
    batch = RollingEventBatch(
        applied_events=tuple(applied),
        duplicate_event_ids=tuple(duplicate_ids),
        coalesced_triggers=unique_triggers,
        selected_trigger=selected_trigger,
        input_event_watermark=watermark,
        requires_replan=bool(unique_triggers) or state.current_plan is None,
    )
    return next_state, batch


def _build_matrix_locations(
    store: Store,
    riders: Sequence[Rider],
    orders: Sequence[Order],
) -> tuple[GeoPoint, ...]:
    locations: list[GeoPoint] = [store.location]
    seen = {_point_key(store.location)}
    for rider in riders:
        key = _point_key(rider.current_location)
        if key not in seen:
            seen.add(key)
            locations.append(rider.current_location)
    for order in orders:
        key = _point_key(order.customer_location)
        if key not in seen:
            seen.add(key)
            locations.append(order.customer_location)
    return tuple(locations)


def _normalize_assignments(
    assignments: Sequence[Assignment],
    *,
    plan_id: UUID,
    plan_version: int,
) -> tuple[Assignment, ...]:
    ordered = sorted(
        assignments,
        key=lambda assignment: (
            str(assignment.rider_id),
            assignment.planned_pickup_at,
            str(assignment.order_id),
        ),
    )
    sequence_by_rider: dict[UUID, int] = {}
    normalized: list[Assignment] = []
    for assignment in ordered:
        sequence = sequence_by_rider.get(assignment.rider_id, 0) + 1
        sequence_by_rider[assignment.rider_id] = sequence
        normalized.append(
            Assignment(
                plan_id=plan_id,
                plan_version=plan_version,
                order_id=assignment.order_id,
                rider_id=assignment.rider_id,
                sequence=sequence,
                planned_pickup_at=assignment.planned_pickup_at,
                planned_delivery_at=assignment.planned_delivery_at,
                explanation=assignment.explanation,
            )
        )
    return tuple(normalized)


def _prior_plan_still_structurally_valid(
    prior_plan: Plan,
    *,
    decision_time: datetime,
    active_orders: Mapping[UUID, Order],
    riders_by_id: Mapping[UUID, Rider],
) -> bool:
    """Return True if prior_plan still covers all active orders with eligible riders."""
    assigned_ids = {assignment.order_id for assignment in prior_plan.assignments}
    if assigned_ids != set(active_orders):
        return False

    count_by_rider: dict[UUID, int] = {}
    weight_by_rider: dict[UUID, int] = {}
    for assignment in prior_plan.assignments:
        rider = riders_by_id.get(assignment.rider_id)
        if rider is None or rider.status is not RiderStatus.AVAILABLE:
            return False
        if not (rider.shift_start <= decision_time < rider.shift_end):
            return False
        order = active_orders[assignment.order_id]
        count_by_rider[rider.id] = count_by_rider.get(rider.id, 0) + 1
        weight_by_rider[rider.id] = weight_by_rider.get(rider.id, 0) + order.weight_g
        if count_by_rider[rider.id] > rider.capacity.max_orders:
            return False
        if weight_by_rider[rider.id] > rider.capacity.max_weight_g:
            return False
    return True


def _verify_frozen_invariants(
    frozen_assignments: Sequence[Assignment],
    candidate_assignments: Sequence[Assignment],
) -> None:
    candidate_by_order = {
        assignment.order_id: assignment.rider_id for assignment in candidate_assignments
    }
    for frozen in frozen_assignments:
        assigned_rider = candidate_by_order.get(frozen.order_id)
        if assigned_rider != frozen.rider_id:
            raise DomainValidationError(
                f"Frozen picked-up order {frozen.order_id} was dropped or reassigned",
                details={
                    "order_id": str(frozen.order_id),
                    "expected_rider_id": str(frozen.rider_id),
                    "actual_rider_id": str(assigned_rider) if assigned_rider else None,
                },
            )


def run_rolling_horizon_cycle(
    state: RollingHorizonState,
    *,
    decision_time: datetime,
    events: Sequence[EventEnvelope | tuple[int, EventEnvelope]] = (),
    rider_positions: Mapping[UUID, GeoPoint] | None = None,
    travel_time_provider: TravelTimeProvider,
    config: RollingHorizonConfig | None = None,
    primary_solver: SolverCallable | None = None,
    heuristic_solver: SolverCallable | None = None,
    force_replan: bool = False,
) -> RollingHorizonResult:
    """Execute one full rolling-horizon event-handling and planning cycle."""
    utc_decision = _require_utc(decision_time, field_name="decision_time")
    resolved_config = config if config is not None else RollingHorizonConfig()
    if not isinstance(resolved_config, RollingHorizonConfig):
        raise DomainValidationError("config must be a RollingHorizonConfig instance")

    updated_state, batch = coalesce_and_apply_events(
        state,
        events,
        rider_positions=rider_positions,
    )

    prior_plan = updated_state.current_plan
    current_version = prior_plan.version if prior_plan is not None else 0
    orders_by_id = {order.id: order for order in updated_state.orders}
    riders_by_id = {rider.id: rider for rider in updated_state.riders}

    frozen_assignments: list[Assignment] = []
    frozen_orders: dict[UUID, Order] = {}
    if prior_plan is not None:
        for assignment in prior_plan.assignments:
            order = orders_by_id.get(assignment.order_id)
            if order is not None and order.status is OrderStatus.PICKED_UP:
                frozen_assignments.append(assignment)
                frozen_orders[order.id] = order

    frozen_ids = frozenset(frozen_orders)
    eligible_orders = [
        order
        for order in updated_state.orders
        if order.status in _ELIGIBLE_ORDER_STATUSES and order.id not in frozen_ids
    ]

    if not batch.requires_replan and not force_replan and prior_plan is not None:
        no_op_diff = compute_plan_diff(
            prior_plan,
            prior_plan.assignments,
            next_plan_version=current_version,
            frozen_order_ids=frozen_ids,
        )
        return RollingHorizonResult(
            state=updated_state,
            batch=batch,
            fallback_outcome=None,
            published_plan=None,
            retained_without_churn=True,
            stability_penalty_cost=0,
            plan_diff=no_op_diff,
        )

    active_orders_map: dict[UUID, Order] = {order.id: order for order in eligible_orders}
    for order_id, frozen_order in frozen_orders.items():
        active_orders_map[order_id] = frozen_order
    active_orders = tuple(active_orders_map[oid] for oid in sorted(active_orders_map, key=str))

    matrix_locations = _build_matrix_locations(
        updated_state.store,
        updated_state.riders,
        active_orders,
    )
    matrix = travel_time_provider.compute_matrix(matrix_locations)

    problem = DispatchProblem(
        decision_time=utc_decision,
        store=updated_state.store,
        riders=updated_state.riders,
        orders=active_orders,
        frozen_assignments=tuple(frozen_assignments),
        matrix_locations=matrix_locations,
        travel_time_matrix_s=matrix.matrix_s,
        current_plan_version=current_version,
        solver_config=SolverConfig(
            time_limit_ms=resolved_config.solver_time_limit_ms,
            stability_penalty=resolved_config.stability_penalty,
        ),
    )

    outcome = solve_with_fallback(
        problem,
        primary_solver=primary_solver,
        heuristic_solver=heuristic_solver,
        prior_plan=prior_plan,
        config=resolved_config.fallback_config,
    )

    if outcome.branch is FallbackBranch.ALL_PATHS_FAILED or outcome.plan is None:
        empty_diff = compute_plan_diff(
            prior_plan,
            (),
            next_plan_version=current_version,
            frozen_order_ids=frozen_ids,
        )
        return RollingHorizonResult(
            state=updated_state,
            batch=batch,
            fallback_outcome=outcome,
            published_plan=None,
            retained_without_churn=False,
            stability_penalty_cost=0,
            plan_diff=empty_diff,
        )

    candidate: DispatchPlan = outcome.plan
    _verify_frozen_invariants(frozen_assignments, candidate.assignments)

    next_version = current_version + 1
    candidate_diff = compute_plan_diff(
        prior_plan,
        candidate.assignments,
        next_plan_version=next_version,
        frozen_order_ids=frozen_ids,
    )
    stability_penalty_cost = candidate_diff.churn_count * resolved_config.stability_penalty

    # Anti-churn / non-flapping guard: when the prior plan is still structurally valid
    # and the candidate reassigns orders without clearing min_improvement_threshold after
    # stability_penalty, retain the prior plan without publishing a churning version.
    if (
        prior_plan is not None
        and prior_plan.objective is not None
        and outcome.branch is FallbackBranch.PRIMARY_SUCCEEDED
        and candidate_diff.churn_count > 0
        and _prior_plan_still_structurally_valid(
            prior_plan,
            decision_time=utc_decision,
            active_orders=active_orders_map,
            riders_by_id=riders_by_id,
        )
    ):
        penalized_candidate_cost = candidate.objective.total_cost + stability_penalty_cost
        net_improvement = prior_plan.objective.total_cost - penalized_candidate_cost
        if net_improvement < resolved_config.min_improvement_threshold:
            retained_diff = compute_plan_diff(
                prior_plan,
                prior_plan.assignments,
                next_plan_version=current_version,
                frozen_order_ids=frozen_ids,
            )
            return RollingHorizonResult(
                state=updated_state,
                batch=batch,
                fallback_outcome=outcome,
                published_plan=None,
                retained_without_churn=True,
                stability_penalty_cost=stability_penalty_cost,
                plan_diff=retained_diff,
            )

    plan_id = uuid4()
    normalized_assignments = _normalize_assignments(
        candidate.assignments,
        plan_id=plan_id,
        plan_version=next_version,
    )
    published_plan = Plan(
        id=plan_id,
        store_id=updated_state.store.id,
        version=next_version,
        created_at=utc_decision,
        trigger=batch.selected_trigger,
        status=candidate.status,
        solver_name=candidate.solver_name,
        solver_time_ms=candidate.solver_time_ms,
        objective=candidate.objective,
        degraded_reason=candidate.degraded_reason,
        input_event_watermark=batch.input_event_watermark,
        assignments=normalized_assignments,
        unassigned_orders=candidate.unassigned_orders,
    )
    final_state = replace(updated_state, current_plan=published_plan)
    return RollingHorizonResult(
        state=final_state,
        batch=batch,
        fallback_outcome=outcome,
        published_plan=published_plan,
        retained_without_churn=False,
        stability_penalty_cost=stability_penalty_cost,
        plan_diff=candidate_diff,
    )


__all__ = [
    "PlanDiff",
    "RollingEventBatch",
    "RollingHorizonConfig",
    "RollingHorizonResult",
    "RollingHorizonState",
    "coalesce_and_apply_events",
    "compute_plan_diff",
    "run_rolling_horizon_cycle",
]
