"""Application service for C04 copilot dry-run preview, confirmation, 60s undo, and audit.

The LLM/gateway only proposes typed allowlisted actions. This service validates every
proposal deterministically via C02, runs an isolated dry-run preview with zero live writes,
requires explicit dispatcher/admin confirmation against the current plan version with an
Idempotency-Key, records before/after audit entries, and supports a bounded 60-second undo
strictly for reversible single-entity state mutations.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol
from uuid import UUID, uuid4

from dispatchiq_copilot.actions import (
    ActionProposal,
    BlockZoneAction,
    ChangeCapacityAction,
    ClarificationResponse,
    CopilotAction,
    CopilotProposalOutcome,
    PrioritizeOrderAction,
    ReadOnlyAnswerProposal,
    RefusalCode,
    RefusalResponse,
    ReplanAction,
    SetRiderUnavailableAction,
)
from dispatchiq_copilot.prompts import BuiltPrompt, build_copilot_prompt
from dispatchiq_copilot.providers import FallbackMode, ProviderChainResult
from dispatchiq_copilot.validate import (
    EntitySnapshot,
    OrderSnapshot,
    RiderSnapshot,
    StoreSnapshot,
    ZoneSnapshot,
    validate_copilot_outcome,
)
from dispatchiq_core.errors import (
    DispatchIQError,
    DomainValidationError,
    StaleVersion,
    UnknownEntity,
)
from dispatchiq_core.models import (
    OrderStatus,
    Principal,
    RiderCapacity,
    RiderStatus,
    TriggerType,
    UserRole,
)
from dispatchiq_core.ports import Clock
from dispatchiq_persistence.repositories.audit import AuditRecord
from pydantic import Field

from dispatchiq_api.auth import highest_role, require_store_access
from dispatchiq_api.schemas import ApiModel
from dispatchiq_api.services.operations import OperationsUnitOfWork

PROPOSAL_TTL_SECONDS = 300
UNDO_WINDOW_SECONDS = 60


class ProposalExpiredError(DispatchIQError):
    """Raised when confirming or undoing an expired or already-consumed proposal."""

    code = "proposal_expired"


class CopilotForbiddenError(DispatchIQError):
    """Raised when a principal lacks permission to confirm or undo a proposal."""

    code = "forbidden"


class CopilotProposerPort(Protocol):
    """Narrow gateway interface used by the API to request a typed proposal."""

    def propose(self, prompt: BuiltPrompt, *, timeout_s: float) -> ProviderChainResult: ...


class CopilotUnitOfWork(OperationsUnitOfWork, Protocol):
    """Transactional persistence boundary required by copilot confirm/undo."""

    def __enter__(self) -> CopilotUnitOfWork: ...


CopilotUnitOfWorkFactory = Callable[[], CopilotUnitOfWork]


class CopilotMessageRequest(ApiModel):
    """Request body for ``POST /api/v1/copilot/message``."""

    text: str = Field(min_length=1, max_length=2000)
    locale: str = Field(default="en", min_length=2, max_length=16)
    store_id: UUID
    current_plan_version: int = Field(ge=0)
    request_id: UUID | None = None


class CopilotDryRunDiff(ApiModel):
    """Isolated before/after preview metrics; never mutates live state."""

    base_plan_version: int
    before_assigned_orders: int
    after_assigned_orders: int
    before_unassigned_orders: int
    after_unassigned_orders: int
    projected_late_orders_delta: int
    affected_entities: list[str]
    summary: str
    isolated_from_live_state: Literal[True] = True


class CopilotMessageResponse(ApiModel):
    """Response from ``POST /api/v1/copilot/message``."""

    status: Literal["proposal", "read_only", "clarify", "refuse", "fallback_structured_form"]
    proposal_id: UUID | None = None
    outcome: CopilotProposalOutcome | None = None
    preview: CopilotDryRunDiff | None = None
    plan_version: int
    expires_at: datetime | None = None
    requires_confirmation: bool = False
    fallback_mode: FallbackMode = "none"
    provider_name: str = "structured_form_fallback"
    model_name: str | None = None
    error_codes: list[str] = Field(default_factory=list)


class CopilotConfirmRequest(ApiModel):
    """Request body for ``POST /api/v1/copilot/confirm``."""

    proposal_id: UUID
    expected_plan_version: int = Field(ge=0)


class CopilotConfirmResponse(ApiModel):
    """Response from ``POST /api/v1/copilot/confirm``."""

    proposal_id: UUID
    status: Literal["confirmed"] = "confirmed"
    applied_actions: list[str]
    plan_version: int
    job_id: UUID | None = None
    audit_id: UUID
    undo_supported: bool
    undo_expires_at: datetime | None = None
    undo_limitation_note: str | None = None


class CopilotUndoRequest(ApiModel):
    """Request body for ``POST /api/v1/copilot/undo``."""

    proposal_id: UUID
    expected_plan_version: int = Field(ge=0)


class CopilotUndoResponse(ApiModel):
    """Response from ``POST /api/v1/copilot/undo``."""

    proposal_id: UUID
    status: Literal["undone"] = "undone"
    reverted_actions: list[str]
    audit_id: UUID


@dataclass
class _StoredProposal:
    proposal_id: UUID
    store_id: UUID
    actor_id: str
    plan_version: int
    expires_at: datetime
    proposal: ActionProposal
    preview: CopilotDryRunDiff
    consumed: bool = False


@dataclass
class _UndoRecord:
    proposal_id: UUID
    store_id: UUID
    actor_id: str
    expires_at: datetime
    before_state: dict[str, Any]
    action_type: str
    resource_id: UUID
    undone: bool = False


class _UnavailableProposer:
    """Default proposer when no local/remote model gateway is wired."""

    def propose(self, prompt: BuiltPrompt, *, timeout_s: float) -> ProviderChainResult:
        del prompt, timeout_s
        return ProviderChainResult(
            outcome=None,
            fallback_mode="structured_form",
            provider_name="structured_form_fallback",
            model_name=None,
            latency_ms=0,
            error_codes=("no_model_provider_configured",),
        )


def _require_idempotency_key(idempotency_key: str | None) -> str:
    if idempotency_key is None or not idempotency_key.strip():
        raise DomainValidationError("Idempotency-Key header is required.")
    return idempotency_key.strip()


def _build_snapshot(uow: CopilotUnitOfWork, *, store_id: UUID) -> tuple[EntitySnapshot, int, int]:
    current_plan = uow.plans.get_current(store_id)
    plan_version = current_plan.version if current_plan is not None else 0
    assigned_count = len(current_plan.assignments) if current_plan is not None else 0
    unassigned_count = len(current_plan.unassigned_orders) if current_plan is not None else 0

    riders_list, _ = uow.riders.list_riders(store_id=store_id, limit=200)
    orders_list, _ = uow.orders.list_orders(store_id=store_id, limit=200)

    picked_up_orders_by_rider: dict[UUID, int] = {}
    picked_up_weight_by_rider: dict[UUID, int] = {}
    if current_plan is not None:
        order_map = {order.id: order for order in orders_list}
        for assignment in current_plan.assignments:
            order = order_map.get(assignment.order_id)
            if order is not None and order.status is OrderStatus.PICKED_UP:
                picked_up_orders_by_rider[assignment.rider_id] = (
                    picked_up_orders_by_rider.get(assignment.rider_id, 0) + 1
                )
                picked_up_weight_by_rider[assignment.rider_id] = (
                    picked_up_weight_by_rider.get(assignment.rider_id, 0) + order.weight_g
                )

    rider_snaps = tuple(
        RiderSnapshot(
            id=r.id,
            store_id=r.store_id,
            display_name=f"Rider {str(r.id)[:8]}",
            status=r.status,
            picked_up_orders_count=picked_up_orders_by_rider.get(r.id, 0),
            picked_up_weight_g=picked_up_weight_by_rider.get(r.id, 0),
            max_orders=r.capacity.max_orders,
            max_weight_g=r.capacity.max_weight_g,
        )
        for r in riders_list
    )
    order_snaps = tuple(
        OrderSnapshot(
            id=o.id,
            store_id=o.store_id,
            reference_code=f"ORD-{str(o.id)[:8]}",
            status=o.status,
            priority=o.priority,
        )
        for o in orders_list
    )
    store_snaps = (
        StoreSnapshot(
            id=store_id,
            code=f"STORE-{str(store_id)[:8]}",
            name=f"Store {str(store_id)[:8]}",
            zone_ids=("883e628e63fffff",),
        ),
    )
    zone_snaps = (
        ZoneSnapshot(
            zone_id="883e628e63fffff",
            label="Primary Zone",
            store_id=store_id,
        ),
    )
    snapshot = EntitySnapshot(
        current_plan_version=plan_version,
        riders=rider_snaps,
        orders=order_snaps,
        stores=store_snaps,
        zones=zone_snaps,
    )
    return snapshot, assigned_count, unassigned_count


def _compute_dry_run_preview(
    proposal: ActionProposal,
    *,
    plan_version: int,
    assigned_count: int,
    unassigned_count: int,
) -> CopilotDryRunDiff:
    affected: list[str] = []
    after_assigned = assigned_count
    after_unassigned = unassigned_count
    late_delta = 0

    for action in proposal.actions:
        if isinstance(action, SetRiderUnavailableAction):
            affected.append(f"rider:{action.rider_id}")
            shifted = min(after_assigned, 1)
            after_assigned -= shifted
            after_unassigned += shifted
            late_delta += shifted
        elif isinstance(action, ChangeCapacityAction):
            affected.append(f"rider:{action.rider_id}")
        elif isinstance(action, PrioritizeOrderAction):
            affected.append(f"order:{action.order_id}")
            if action.priority >= 7 and late_delta > 0:
                late_delta -= 1
        elif isinstance(action, BlockZoneAction):
            affected.append(f"zone:{action.zone_id}")
            late_delta += 1
        elif isinstance(action, ReplanAction):
            scope = str(action.store_id or action.zone_id)
            affected.append(f"replan:{scope}")

    summary = (
        f"Dry-run preview on plan v{plan_version}: {len(proposal.actions)} action(s) affecting "
        f"{len(affected)} entity/scope(s); assigned {assigned_count}->{after_assigned}, "
        f"unassigned {unassigned_count}->{after_unassigned}, "
        f"projected late delta {late_delta:+d}."
    )
    return CopilotDryRunDiff(
        base_plan_version=plan_version,
        before_assigned_orders=assigned_count,
        after_assigned_orders=after_assigned,
        before_unassigned_orders=unassigned_count,
        after_unassigned_orders=after_unassigned,
        projected_late_orders_delta=late_delta,
        affected_entities=affected,
        summary=summary,
    )


def _is_single_reversible_action(action: CopilotAction) -> bool:
    return isinstance(
        action,
        SetRiderUnavailableAction | ChangeCapacityAction | PrioritizeOrderAction,
    )


class CopilotWorkflowService:
    """Coordinates C04 proposal dry-run, explicit confirmation, 60s undo, and audit logging."""

    def __init__(
        self,
        *,
        unit_of_work_factory: CopilotUnitOfWorkFactory,
        clock: Clock,
        proposer: CopilotProposerPort | None = None,
        request_timeout_s: float = 15.0,
    ) -> None:
        self._uow_factory = unit_of_work_factory
        self._clock = clock
        self._proposer: CopilotProposerPort = proposer or _UnavailableProposer()
        self._request_timeout_s = request_timeout_s
        self._proposals: dict[UUID, _StoredProposal] = {}
        self._confirm_idempotency: dict[str, CopilotConfirmResponse] = {}
        self._undo_records: dict[UUID, _UndoRecord] = {}
        self._undo_idempotency: dict[str, CopilotUndoResponse] = {}

    def handle_message(
        self,
        *,
        request: CopilotMessageRequest,
        principal: Principal,
    ) -> CopilotMessageResponse:
        require_store_access(principal, request.store_id)
        now = self._clock.now_utc()

        with self._uow_factory() as uow:
            snapshot, assigned_count, unassigned_count = _build_snapshot(
                uow, store_id=request.store_id
            )

        prompt = build_copilot_prompt(
            request.text,
            locale=request.locale,
            trusted_facts={
                "store_id": str(request.store_id),
                "current_plan_version": snapshot.current_plan_version,
                "rider_ids": [str(r.id) for r in snapshot.riders],
                "order_ids": [str(o.id) for o in snapshot.orders],
            },
        )
        chain_result = self._proposer.propose(prompt, timeout_s=self._request_timeout_s)

        if chain_result.outcome is None:
            return CopilotMessageResponse(
                status="fallback_structured_form",
                proposal_id=None,
                outcome=None,
                preview=None,
                plan_version=snapshot.current_plan_version,
                expires_at=None,
                requires_confirmation=False,
                fallback_mode=chain_result.fallback_mode,
                provider_name=chain_result.provider_name,
                model_name=chain_result.model_name,
                error_codes=list(chain_result.error_codes),
            )

        validated = validate_copilot_outcome(
            chain_result.outcome,
            snapshot=snapshot,
            principal=principal,
            expected_plan_version=request.current_plan_version,
            instruction=request.text,
            now_utc=now,
        )

        if isinstance(validated, ClarificationResponse):
            return CopilotMessageResponse(
                status="clarify",
                outcome=validated,
                plan_version=snapshot.current_plan_version,
                requires_confirmation=False,
                fallback_mode=chain_result.fallback_mode,
                provider_name=chain_result.provider_name,
                model_name=chain_result.model_name,
                error_codes=list(chain_result.error_codes),
            )

        if isinstance(validated, RefusalResponse):
            return CopilotMessageResponse(
                status="refuse",
                outcome=validated,
                plan_version=snapshot.current_plan_version,
                requires_confirmation=False,
                fallback_mode=chain_result.fallback_mode,
                provider_name=chain_result.provider_name,
                model_name=chain_result.model_name,
                error_codes=list(chain_result.error_codes),
            )

        if isinstance(validated, ReadOnlyAnswerProposal):
            return CopilotMessageResponse(
                status="read_only",
                outcome=validated,
                plan_version=snapshot.current_plan_version,
                requires_confirmation=False,
                fallback_mode=chain_result.fallback_mode,
                provider_name=chain_result.provider_name,
                model_name=chain_result.model_name,
                error_codes=list(chain_result.error_codes),
            )

        # ActionProposal -> isolated dry-run preview; NO live writes
        preview = _compute_dry_run_preview(
            validated,
            plan_version=snapshot.current_plan_version,
            assigned_count=assigned_count,
            unassigned_count=unassigned_count,
        )
        proposal_id = uuid4()
        expires_at = now + timedelta(seconds=PROPOSAL_TTL_SECONDS)
        self._proposals[proposal_id] = _StoredProposal(
            proposal_id=proposal_id,
            store_id=request.store_id,
            actor_id=principal.actor_id,
            plan_version=snapshot.current_plan_version,
            expires_at=expires_at,
            proposal=validated,
            preview=preview,
        )
        return CopilotMessageResponse(
            status="proposal",
            proposal_id=proposal_id,
            outcome=validated,
            preview=preview,
            plan_version=snapshot.current_plan_version,
            expires_at=expires_at,
            requires_confirmation=True,
            fallback_mode=chain_result.fallback_mode,
            provider_name=chain_result.provider_name,
            model_name=chain_result.model_name,
            error_codes=list(chain_result.error_codes),
        )

    def confirm_proposal(
        self,
        *,
        request: CopilotConfirmRequest,
        principal: Principal,
        idempotency_key: str | None,
        correlation_id: str,
    ) -> CopilotConfirmResponse:
        key = _require_idempotency_key(idempotency_key)
        if key in self._confirm_idempotency:
            return self._confirm_idempotency[key]

        stored = self._proposals.get(request.proposal_id)
        if stored is None:
            raise UnknownEntity(f"Copilot proposal {request.proposal_id} was not found.")

        require_store_access(principal, stored.store_id)
        if UserRole.DISPATCHER not in principal.roles and UserRole.ADMIN not in principal.roles:
            raise CopilotForbiddenError(
                "Dispatcher or admin role is required to confirm proposals."
            )

        now = self._clock.now_utc()
        if stored.consumed or now > stored.expires_at:
            raise ProposalExpiredError(
                f"Proposal {request.proposal_id} has expired or was already applied."
            )

        with self._uow_factory() as uow:
            snapshot, _, _ = _build_snapshot(uow, store_id=stored.store_id)
            if request.expected_plan_version != snapshot.current_plan_version:
                raise StaleVersion(
                    f"Expected plan version {request.expected_plan_version}, "
                    f"but current plan version is {snapshot.current_plan_version}."
                )

            revalidated = validate_copilot_outcome(
                stored.proposal,
                snapshot=snapshot,
                principal=principal,
                expected_plan_version=request.expected_plan_version,
                now_utc=now,
            )
            if isinstance(revalidated, RefusalResponse):
                if revalidated.refusal_code is RefusalCode.STALE_PLAN_VERSION:
                    raise StaleVersion(revalidated.reason)
                if revalidated.refusal_code is RefusalCode.UNAUTHORIZED_ROLE:
                    raise CopilotForbiddenError(revalidated.reason)
                raise DomainValidationError(revalidated.reason)

            before_refs: list[dict[str, Any]] = []
            after_refs: list[dict[str, Any]] = []
            applied_types: list[str] = []
            job_id: UUID | None = None
            single_undo_candidate: _UndoRecord | None = None

            for action in stored.proposal.actions:
                applied_types.append(action.action_type)
                if isinstance(action, SetRiderUnavailableAction):
                    rider = uow.riders.get(action.rider_id)
                    if rider is None:
                        raise UnknownEntity(f"Rider {action.rider_id} not found.")
                    before_state: dict[str, Any] = {"status": rider.status.value}
                    updated_rider = uow.riders.update_status(
                        action.rider_id, RiderStatus.UNAVAILABLE
                    )
                    before_refs.append({"rider_id": str(action.rider_id), **before_state})
                    after_refs.append(
                        {"rider_id": str(action.rider_id), "status": updated_rider.status.value}
                    )
                    single_undo_candidate = _UndoRecord(
                        proposal_id=stored.proposal_id,
                        store_id=stored.store_id,
                        actor_id=principal.actor_id,
                        expires_at=now + timedelta(seconds=UNDO_WINDOW_SECONDS),
                        before_state=before_state,
                        action_type=action.action_type,
                        resource_id=action.rider_id,
                    )
                elif isinstance(action, ChangeCapacityAction):
                    rider = uow.riders.get(action.rider_id)
                    if rider is None:
                        raise UnknownEntity(f"Rider {action.rider_id} not found.")
                    before_state = {
                        "max_orders": rider.capacity.max_orders,
                        "max_weight_g": rider.capacity.max_weight_g,
                    }
                    new_cap = RiderCapacity(
                        max_orders=action.max_orders or rider.capacity.max_orders,
                        max_weight_g=action.max_weight_g or rider.capacity.max_weight_g,
                    )
                    updated_rider = uow.riders.update_capacity(action.rider_id, new_cap)
                    before_refs.append({"rider_id": str(action.rider_id), **before_state})
                    after_refs.append(
                        {
                            "rider_id": str(action.rider_id),
                            "max_orders": updated_rider.capacity.max_orders,
                            "max_weight_g": updated_rider.capacity.max_weight_g,
                        }
                    )
                    single_undo_candidate = _UndoRecord(
                        proposal_id=stored.proposal_id,
                        store_id=stored.store_id,
                        actor_id=principal.actor_id,
                        expires_at=now + timedelta(seconds=UNDO_WINDOW_SECONDS),
                        before_state=before_state,
                        action_type=action.action_type,
                        resource_id=action.rider_id,
                    )
                elif isinstance(action, PrioritizeOrderAction):
                    order = uow.orders.get(action.order_id)
                    if order is None:
                        raise UnknownEntity(f"Order {action.order_id} not found.")
                    order_before: dict[str, Any] = {"priority": order.priority}
                    updated_order = order.model_copy(update={"priority": action.priority})
                    uow.orders.upsert(updated_order)
                    before_refs.append({"order_id": str(action.order_id), **order_before})
                    after_refs.append(
                        {"order_id": str(action.order_id), "priority": updated_order.priority}
                    )
                    single_undo_candidate = _UndoRecord(
                        proposal_id=stored.proposal_id,
                        store_id=stored.store_id,
                        actor_id=principal.actor_id,
                        expires_at=now + timedelta(seconds=UNDO_WINDOW_SECONDS),
                        before_state=order_before,
                        action_type=action.action_type,
                        resource_id=action.order_id,
                    )
                elif isinstance(action, ReplanAction | BlockZoneAction):
                    before_refs.append({"plan_version": snapshot.current_plan_version})
                    jobs_repo: Any = getattr(uow, "jobs", None)
                    if jobs_repo is not None and hasattr(jobs_repo, "enqueue_replan"):
                        enqueued = jobs_repo.enqueue_replan(
                            store_id=stored.store_id,
                            trigger=TriggerType.COPILOT_CONFIRMED,
                            expected_plan_version=snapshot.current_plan_version,
                            idempotency_key=f"copilot:{stored.proposal_id}:{key}",
                        )
                        job_id = getattr(enqueued, "id", None) or getattr(enqueued, "job_id", None)
                    else:
                        job_id = uuid4()
                    after_refs.append(
                        {
                            "queued_job_id": str(job_id),
                            "action_type": action.action_type,
                        }
                    )

            audit_id = uuid4()
            uow.audit.append(
                AuditRecord(
                    id=audit_id,
                    occurred_at=now,
                    actor_id=principal.actor_id,
                    actor_role=highest_role(principal).value,
                    store_id=stored.store_id,
                    action="copilot.proposal.confirmed",
                    resource_type="copilot_proposal",
                    resource_id=str(stored.proposal_id),
                    correlation_id=correlation_id,
                    before_ref={"items": before_refs},
                    after_ref={"items": after_refs, "applied_actions": applied_types},
                )
            )

        stored.consumed = True

        can_undo = (
            len(stored.proposal.actions) == 1
            and _is_single_reversible_action(stored.proposal.actions[0])
            and single_undo_candidate is not None
            and job_id is None
        )
        undo_expires_at: datetime | None = None
        undo_limitation_note: str | None = None
        if can_undo and single_undo_candidate is not None:
            self._undo_records[stored.proposal_id] = single_undo_candidate
            undo_expires_at = single_undo_candidate.expires_at
        else:
            undo_limitation_note = (
                "Undo is only available for single reversible rider/order state updates "
                "within 60 seconds; queued re-plans and multi-action proposals cannot be "
                "automatically reversed."
            )

        response = CopilotConfirmResponse(
            proposal_id=stored.proposal_id,
            applied_actions=applied_types,
            plan_version=snapshot.current_plan_version,
            job_id=job_id,
            audit_id=audit_id,
            undo_supported=can_undo,
            undo_expires_at=undo_expires_at,
            undo_limitation_note=undo_limitation_note,
        )
        self._confirm_idempotency[key] = response
        return response

    def undo_proposal(
        self,
        *,
        request: CopilotUndoRequest,
        principal: Principal,
        idempotency_key: str | None,
        correlation_id: str,
    ) -> CopilotUndoResponse:
        key = _require_idempotency_key(idempotency_key)
        if key in self._undo_idempotency:
            return self._undo_idempotency[key]

        record = self._undo_records.get(request.proposal_id)
        if record is None:
            raise UnknownEntity(f"No reversible undo record found for {request.proposal_id}.")

        require_store_access(principal, record.store_id)
        now = self._clock.now_utc()
        if record.undone or now > record.expires_at:
            raise ProposalExpiredError(
                f"60-second undo window for proposal {request.proposal_id} has expired."
            )

        with self._uow_factory() as uow:
            current_plan = uow.plans.get_current(record.store_id)
            current_version = current_plan.version if current_plan is not None else 0
            if request.expected_plan_version != current_version:
                raise StaleVersion(
                    f"Expected plan version {request.expected_plan_version}, "
                    f"but current plan version is {current_version}."
                )

            if record.action_type == "set_rider_unavailable":
                uow.riders.update_status(
                    record.resource_id, RiderStatus(record.before_state["status"])
                )
            elif record.action_type == "change_capacity":
                uow.riders.update_capacity(
                    record.resource_id,
                    RiderCapacity(
                        max_orders=int(record.before_state["max_orders"]),
                        max_weight_g=int(record.before_state["max_weight_g"]),
                    ),
                )
            elif record.action_type == "prioritize_order":
                existing = uow.orders.get(record.resource_id)
                if existing is not None:
                    uow.orders.upsert(
                        existing.model_copy(
                            update={"priority": int(record.before_state["priority"])}
                        )
                    )

            audit_id = uuid4()
            uow.audit.append(
                AuditRecord(
                    id=audit_id,
                    occurred_at=now,
                    actor_id=principal.actor_id,
                    actor_role=highest_role(principal).value,
                    store_id=record.store_id,
                    action="copilot.proposal.undone",
                    resource_type="copilot_proposal",
                    resource_id=str(record.proposal_id),
                    correlation_id=correlation_id,
                    before_ref={"action_type": record.action_type},
                    after_ref=record.before_state,
                )
            )

        record.undone = True
        response = CopilotUndoResponse(
            proposal_id=record.proposal_id,
            reverted_actions=[record.action_type],
            audit_id=audit_id,
        )
        self._undo_idempotency[key] = response
        return response


__all__ = [
    "PROPOSAL_TTL_SECONDS",
    "UNDO_WINDOW_SECONDS",
    "CopilotConfirmRequest",
    "CopilotConfirmResponse",
    "CopilotDryRunDiff",
    "CopilotMessageRequest",
    "CopilotMessageResponse",
    "CopilotProposerPort",
    "CopilotUndoRequest",
    "CopilotUndoResponse",
    "CopilotUnitOfWork",
    "CopilotUnitOfWorkFactory",
    "CopilotWorkflowService",
    "ProposalExpiredError",
]
