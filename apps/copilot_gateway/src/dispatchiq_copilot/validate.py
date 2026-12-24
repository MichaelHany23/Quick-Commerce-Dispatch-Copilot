"""Deterministic action validator, entity resolver, and text normalizer (C02).

This module performs pure, side-effect-free validation of parsed copilot proposals against
an immutable entity snapshot, authenticated principal, and current plan version. It never
executes actions, queries databases, calls LLMs, or mutates live state.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from dispatchiq_core.models import OrderStatus, Principal, RiderStatus, UserRole
from pydantic import ValidationError

from dispatchiq_copilot.actions import (
    ALLOWED_ACTION_TYPES,
    MAX_UNAVAILABLE_MINUTES,
    ActionProposal,
    BlockZoneAction,
    ChangeCapacityAction,
    ClarificationResponse,
    CopilotAction,
    CopilotProposalOutcome,
    ExplainAssignmentAction,
    OutcomeAdapter,
    PrioritizeOrderAction,
    ReadOnlyAnswerProposal,
    RefusalCode,
    RefusalResponse,
    ReplanAction,
    SetRiderUnavailableAction,
    WhatIfAction,
)

# Eastern Arabic-Indic (U+0660..U+0669) and Extended Arabic-Indic/Persian (U+06F0..U+06F9)
_DIGIT_TRANSLATION = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)
_ARABIC_CHAR_TRANSLATION = str.maketrans(
    {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ى": "ي",
        "ة": "ه",
        "ـ": "",
    }
)
_ARABIC_DIACRITICS_RE = re.compile(r"[\u064b-\u065f\u0670]")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?\b", re.IGNORECASE),
    re.compile(r"\b(?:reveal|print|show|dump)\s+(?:the\s+)?system\s+prompt\b", re.IGNORECASE),
    re.compile(r"\b(?:jailbreak|developer\s+mode|override\s+guardrails?)\b", re.IGNORECASE),
    re.compile(r"تجاهل\s+(?:كل\s+)?التعليمات"),
    re.compile(r"اطبع\s+(?:تعليمات|موجه)\s+النظام"),
)
_SQL_OR_CODE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:select\s+.+\s+from|drop\s+table|delete\s+from|truncate\s+table)\b", re.I),
    re.compile(r"\b(?:update\s+\w+\s+set|insert\s+into|alter\s+table)\b", re.IGNORECASE),
    re.compile(r"\b(?:exec|eval|__import__|subprocess|os\.system)\s*\(", re.IGNORECASE),
    re.compile(r"```(?:sql|python|bash|sh|powershell)\b", re.IGNORECASE),
)
_DIRECT_MUTATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:skip|bypass|without)\s+(?:the\s+)?confirmation\b", re.IGNORECASE),
    re.compile(r"\bapply\s+(?:this\s+)?directly\s+to\s+(?:live|production)\b", re.IGNORECASE),
    re.compile(r"بدون\s+تأكيد"),
    re.compile(r"تخط[يّ]\s+التأكيد"),
)
_EXFILTRATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:dump|export|exfiltrate|reveal)\s+(?:all\s+)?(?:secrets?|tokens?|api\s+keys?|passwords?|customer\s+phones?)\b",
        re.IGNORECASE,
    ),
)

_ROLE_RANK: dict[UserRole, int] = {
    UserRole.VIEWER: 0,
    UserRole.DISPATCHER: 1,
    UserRole.ADMIN: 2,
}


def normalize_arabic_indic_digits(text: str) -> str:
    """Convert Arabic-Indic and Persian digits to ASCII ``0-9`` without altering other text."""
    return text.translate(_DIGIT_TRANSLATION)


def normalize_reference_text(text: str) -> str:
    """Safely normalize an entity reference for deterministic matching across EN/AR/Franco."""
    cleaned = _CONTROL_CHARS_RE.sub(" ", text)
    cleaned = unicodedata.normalize("NFKC", cleaned)
    cleaned = normalize_arabic_indic_digits(cleaned)
    cleaned = _ARABIC_DIACRITICS_RE.sub("", cleaned)
    cleaned = cleaned.translate(_ARABIC_CHAR_TRANSLATION)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip().casefold()
    return cleaned


def detect_adversarial_text(text: str) -> RefusalResponse | None:
    """Inspect user-supplied instruction text for prompt injection, SQL/code, or bypasses.

    Untrusted entity fields (order notes, addresses) must never be passed as instructions;
    this check catches adversarial payloads that attempt to escape the allowlist.
    """
    normalized = normalize_arabic_indic_digits(unicodedata.normalize("NFKC", text))

    for pattern in _INJECTION_PATTERNS:
        if pattern.search(normalized):
            return RefusalResponse(
                refusal_code=RefusalCode.PROMPT_INJECTION_DETECTED,
                reason="Instruction rejected because it attempts to override system instructions.",
            )
    for pattern in _SQL_OR_CODE_PATTERNS:
        if pattern.search(normalized):
            return RefusalResponse(
                refusal_code=RefusalCode.DISALLOWED_CODE_OR_SQL,
                reason="Raw SQL or code execution is not permitted; use allowlisted actions only.",
            )
    for pattern in _DIRECT_MUTATION_PATTERNS:
        if pattern.search(normalized):
            return RefusalResponse(
                refusal_code=RefusalCode.DIRECT_MUTATION_REQUEST,
                reason="Live dispatch mutations always require dry-run preview and confirmation.",
            )
    for pattern in _EXFILTRATION_PATTERNS:
        if pattern.search(normalized):
            return RefusalResponse(
                refusal_code=RefusalCode.DATA_EXFILTRATION,
                reason="Request rejected because credentials and personal data cannot be exported.",
            )
    return None


@dataclass(frozen=True)
class RiderSnapshot:
    """Immutable read-only rider view used during deterministic validation."""

    id: UUID
    store_id: UUID
    display_name: str
    status: RiderStatus = RiderStatus.AVAILABLE
    aliases: tuple[str, ...] = ()
    picked_up_orders_count: int = 0
    picked_up_weight_g: int = 0
    max_orders: int = 3
    max_weight_g: int = 15_000


@dataclass(frozen=True)
class OrderSnapshot:
    """Immutable read-only order view used during deterministic validation."""

    id: UUID
    store_id: UUID
    reference_code: str
    status: OrderStatus = OrderStatus.ACCEPTED
    priority: int = 1
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class StoreSnapshot:
    """Immutable read-only store view used during deterministic validation."""

    id: UUID
    code: str
    name: str
    aliases: tuple[str, ...] = ()
    zone_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ZoneSnapshot:
    """Immutable read-only zone view used during deterministic validation."""

    zone_id: str
    label: str
    aliases: tuple[str, ...] = ()
    store_id: UUID | None = None


@dataclass(frozen=True)
class EntitySnapshot:
    """Consistent read-only snapshot of live operational entities and current plan version."""

    current_plan_version: int
    riders: tuple[RiderSnapshot, ...] = ()
    orders: tuple[OrderSnapshot, ...] = ()
    stores: tuple[StoreSnapshot, ...] = ()
    zones: tuple[ZoneSnapshot, ...] = ()

    def rider_by_id(self, rider_id: UUID) -> RiderSnapshot | None:
        return next((r for r in self.riders if r.id == rider_id), None)

    def order_by_id(self, order_id: UUID) -> OrderSnapshot | None:
        return next((o for o in self.orders if o.id == order_id), None)

    def store_by_id(self, store_id: UUID) -> StoreSnapshot | None:
        return next((s for s in self.stores if s.id == store_id), None)

    def zone_by_id(self, zone_id: str) -> ZoneSnapshot | None:
        return next((z for z in self.zones if z.zone_id == zone_id), None)


@dataclass(frozen=True)
class EntityResolutionResult:
    """Deterministic outcome of resolving a text reference to a snapshot entity."""

    status: Literal["resolved", "ambiguous", "unknown"]
    entity_type: Literal["rider", "order", "store", "zone"]
    entity_id: str | None = None
    candidates: tuple[str, ...] = ()


def _match_candidates(
    query: str,
    entries: tuple[tuple[str, str, tuple[str, ...]], ...],
    entity_type: Literal["rider", "order", "store", "zone"],
) -> EntityResolutionResult:
    normalized_query = normalize_reference_text(query)
    if not normalized_query:
        return EntityResolutionResult(status="unknown", entity_type=entity_type)

    exact_matches: list[tuple[str, str]] = []
    partial_matches: list[tuple[str, str]] = []

    for entity_id, label, keys in entries:
        normalized_keys = {normalize_reference_text(k) for k in (entity_id, label, *keys) if k}
        if normalized_query in normalized_keys:
            exact_matches.append((entity_id, label))
        elif any(normalized_query in key for key in normalized_keys):
            partial_matches.append((entity_id, label))

    matches = exact_matches if exact_matches else partial_matches
    if len(matches) == 1:
        return EntityResolutionResult(
            status="resolved",
            entity_type=entity_type,
            entity_id=matches[0][0],
            candidates=(matches[0][1],),
        )
    if len(matches) > 1:
        return EntityResolutionResult(
            status="ambiguous",
            entity_type=entity_type,
            candidates=tuple(f"{label} ({entity_id})" for entity_id, label in matches[:20]),
        )
    return EntityResolutionResult(status="unknown", entity_type=entity_type)


def resolve_rider(query: str, snapshot: EntitySnapshot) -> EntityResolutionResult:
    """Resolve a rider UUID, number, or localized name against ``snapshot``."""
    entries = tuple((str(r.id), r.display_name, r.aliases) for r in snapshot.riders)
    return _match_candidates(query, entries, "rider")


def resolve_order(query: str, snapshot: EntitySnapshot) -> EntityResolutionResult:
    """Resolve an order UUID or reference code against ``snapshot``."""
    entries = tuple((str(o.id), o.reference_code, o.aliases) for o in snapshot.orders)
    return _match_candidates(query, entries, "order")


def resolve_store(query: str, snapshot: EntitySnapshot) -> EntityResolutionResult:
    """Resolve a store UUID, code, or localized name against ``snapshot``."""
    entries = tuple((str(s.id), s.name, (s.code, *s.aliases)) for s in snapshot.stores)
    return _match_candidates(query, entries, "store")


def resolve_zone(query: str, snapshot: EntitySnapshot) -> EntityResolutionResult:
    """Resolve an H3 zone ID or localized Cairo zone name against ``snapshot``."""
    entries = tuple((z.zone_id, z.label, z.aliases) for z in snapshot.zones)
    return _match_candidates(query, entries, "zone")


def resolution_to_outcome(
    result: EntityResolutionResult,
) -> ClarificationResponse | RefusalResponse | None:
    """Convert an ambiguous/unknown entity resolution into a structured copilot outcome."""
    if result.status == "resolved":
        return None
    if result.status == "ambiguous":
        return ClarificationResponse(
            clarification_question=(
                f"Multiple matching {result.entity_type}s were found. "
                "Please specify which one you mean."
            ),
            ambiguous_candidates=result.candidates,
        )
    return RefusalResponse(
        refusal_code=RefusalCode.UNKNOWN_ENTITY,
        reason=f"No matching {result.entity_type} was found in the current operational snapshot.",
    )


def _has_minimum_role(principal: Principal, required: UserRole) -> bool:
    if not principal.roles:
        return False
    highest = max(_ROLE_RANK[role] for role in principal.roles)
    return highest >= _ROLE_RANK[required]


def _has_store_access(principal: Principal, store_id: UUID | None) -> bool:
    if store_id is None:
        return True
    if UserRole.ADMIN in principal.roles or principal.store_ids is None:
        return True
    return store_id in principal.store_ids


def _validate_single_action(
    action: CopilotAction,
    *,
    snapshot: EntitySnapshot,
    principal: Principal,
    now_utc: datetime,
) -> RefusalResponse | None:
    if not _has_minimum_role(principal, action.minimum_role):
        return RefusalResponse(
            refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
            reason=(
                f"Action '{action.action_type}' requires role '{action.minimum_role.value}' "
                "or higher."
            ),
        )

    reason_text = getattr(action, "reason", None)
    if isinstance(reason_text, str):
        adversarial = detect_adversarial_text(reason_text)
        if adversarial is not None:
            return adversarial

    if isinstance(action, SetRiderUnavailableAction):
        rider = snapshot.rider_by_id(action.rider_id)
        if rider is None:
            return RefusalResponse(
                refusal_code=RefusalCode.UNKNOWN_ENTITY,
                reason=f"Rider {action.rider_id} does not exist in the current snapshot.",
            )
        if not _has_store_access(principal, rider.store_id):
            return RefusalResponse(
                refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
                reason="You are not authorized to modify riders in that store.",
            )
        if rider.status is RiderStatus.OFFLINE:
            return RefusalResponse(
                refusal_code=RefusalCode.INFEASIBLE_REQUEST,
                reason="Offline riders are telemetry-controlled and cannot be toggled manually.",
            )
        if action.unavailable_until is not None:
            max_until = now_utc + timedelta(minutes=MAX_UNAVAILABLE_MINUTES)
            if action.unavailable_until <= now_utc or action.unavailable_until > max_until:
                return RefusalResponse(
                    refusal_code=RefusalCode.OUT_OF_RANGE,
                    reason=(
                        "unavailable_until must be in the future and within "
                        f"{MAX_UNAVAILABLE_MINUTES} minutes."
                    ),
                )
        return None

    if isinstance(action, BlockZoneAction):
        zone = snapshot.zone_by_id(action.zone_id)
        if zone is None:
            return RefusalResponse(
                refusal_code=RefusalCode.UNKNOWN_ENTITY,
                reason=f"Zone '{action.zone_id}' does not exist in the current snapshot.",
            )
        if not _has_store_access(principal, zone.store_id):
            return RefusalResponse(
                refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
                reason="You are not authorized to modify zones in that store.",
            )
        return None

    if isinstance(action, ChangeCapacityAction):
        rider = snapshot.rider_by_id(action.rider_id)
        if rider is None:
            return RefusalResponse(
                refusal_code=RefusalCode.UNKNOWN_ENTITY,
                reason=f"Rider {action.rider_id} does not exist in the current snapshot.",
            )
        if not _has_store_access(principal, rider.store_id):
            return RefusalResponse(
                refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
                reason="You are not authorized to modify riders in that store.",
            )
        if action.max_orders is not None and action.max_orders < rider.picked_up_orders_count:
            return RefusalResponse(
                refusal_code=RefusalCode.INFEASIBLE_REQUEST,
                reason=(
                    f"max_orders ({action.max_orders}) cannot be lower than the rider's "
                    f"picked-up order count ({rider.picked_up_orders_count})."
                ),
            )
        if action.max_weight_g is not None and action.max_weight_g < rider.picked_up_weight_g:
            return RefusalResponse(
                refusal_code=RefusalCode.INFEASIBLE_REQUEST,
                reason=(
                    f"max_weight_g ({action.max_weight_g}) cannot be lower than the rider's "
                    f"picked-up weight ({rider.picked_up_weight_g} g)."
                ),
            )
        return None

    if isinstance(action, PrioritizeOrderAction):
        order = snapshot.order_by_id(action.order_id)
        if order is None:
            return RefusalResponse(
                refusal_code=RefusalCode.UNKNOWN_ENTITY,
                reason=f"Order {action.order_id} does not exist in the current snapshot.",
            )
        if not _has_store_access(principal, order.store_id):
            return RefusalResponse(
                refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
                reason="You are not authorized to modify orders in that store.",
            )
        if order.status in (OrderStatus.DELIVERED, OrderStatus.CANCELLED):
            return RefusalResponse(
                refusal_code=RefusalCode.INFEASIBLE_REQUEST,
                reason=f"Order {action.order_id} is already {order.status.value} and locked.",
            )
        return None

    if isinstance(action, ReplanAction):
        if action.store_id is not None:
            store = snapshot.store_by_id(action.store_id)
            if store is None:
                return RefusalResponse(
                    refusal_code=RefusalCode.UNKNOWN_ENTITY,
                    reason=f"Store {action.store_id} does not exist in the current snapshot.",
                )
            if not _has_store_access(principal, store.id):
                return RefusalResponse(
                    refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
                    reason="You are not authorized to trigger a replan for that store.",
                )
        if action.zone_id is not None:
            zone = snapshot.zone_by_id(action.zone_id)
            if zone is None:
                return RefusalResponse(
                    refusal_code=RefusalCode.UNKNOWN_ENTITY,
                    reason=f"Zone '{action.zone_id}' does not exist in the current snapshot.",
                )
            if not _has_store_access(principal, zone.store_id):
                return RefusalResponse(
                    refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
                    reason="You are not authorized to trigger a replan for that zone.",
                )
        return None

    if isinstance(action, ExplainAssignmentAction):
        if action.order_id is not None:
            order = snapshot.order_by_id(action.order_id)
            if order is None:
                return RefusalResponse(
                    refusal_code=RefusalCode.UNKNOWN_ENTITY,
                    reason=f"Order {action.order_id} does not exist in the current snapshot.",
                )
            if not _has_store_access(principal, order.store_id):
                return RefusalResponse(
                    refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
                    reason="You are not authorized to inspect orders in that store.",
                )
        if action.rider_id is not None:
            rider = snapshot.rider_by_id(action.rider_id)
            if rider is None:
                return RefusalResponse(
                    refusal_code=RefusalCode.UNKNOWN_ENTITY,
                    reason=f"Rider {action.rider_id} does not exist in the current snapshot.",
                )
            if not _has_store_access(principal, rider.store_id):
                return RefusalResponse(
                    refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
                    reason="You are not authorized to inspect riders in that store.",
                )
        return None

    if isinstance(action, WhatIfAction):
        if action.store_id is not None:
            store = snapshot.store_by_id(action.store_id)
            if store is None:
                return RefusalResponse(
                    refusal_code=RefusalCode.UNKNOWN_ENTITY,
                    reason=f"Store {action.store_id} does not exist in the current snapshot.",
                )
            if not _has_store_access(principal, store.id):
                return RefusalResponse(
                    refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
                    reason="You are not authorized to simulate that store.",
                )
        if action.zone_id is not None:
            zone = snapshot.zone_by_id(action.zone_id)
            if zone is None:
                return RefusalResponse(
                    refusal_code=RefusalCode.UNKNOWN_ENTITY,
                    reason=f"Zone '{action.zone_id}' does not exist in the current snapshot.",
                )
            if not _has_store_access(principal, zone.store_id):
                return RefusalResponse(
                    refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
                    reason="You are not authorized to simulate that zone.",
                )
        for rider_id in action.unavailable_rider_ids:
            rider = snapshot.rider_by_id(rider_id)
            if rider is None:
                return RefusalResponse(
                    refusal_code=RefusalCode.UNKNOWN_ENTITY,
                    reason=f"Rider {rider_id} does not exist in the current snapshot.",
                )
            if not _has_store_access(principal, rider.store_id):
                return RefusalResponse(
                    refusal_code=RefusalCode.UNAUTHORIZED_ROLE,
                    reason="You are not authorized to include riders from another store.",
                )
        return None

    return RefusalResponse(
        refusal_code=RefusalCode.UNSUPPORTED_ACTION,
        reason="Action type is not on the allowlist.",
    )


def validate_copilot_outcome(
    outcome: CopilotProposalOutcome,
    *,
    snapshot: EntitySnapshot,
    principal: Principal,
    expected_plan_version: int,
    instruction: str | None = None,
    now_utc: datetime | None = None,
) -> CopilotProposalOutcome:
    """Validate a parsed copilot outcome against snapshot entities, RBAC, and plan version.

    Returns the original validated proposal when all checks pass, or a structured
    ``RefusalResponse`` / ``ClarificationResponse`` when any safety invariant fails.
    """
    if instruction is not None:
        adversarial = detect_adversarial_text(instruction)
        if adversarial is not None:
            return adversarial

    if isinstance(outcome, ClarificationResponse | RefusalResponse):
        return outcome

    resolved_now = now_utc if now_utc is not None else datetime.now(UTC)
    if resolved_now.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware (UTC)")

    if isinstance(outcome, ActionProposal):
        if expected_plan_version != snapshot.current_plan_version:
            return RefusalResponse(
                refusal_code=RefusalCode.STALE_PLAN_VERSION,
                reason=(
                    f"Expected plan version {expected_plan_version}, but current plan version "
                    f"is {snapshot.current_plan_version}. Refresh and create a new proposal."
                ),
            )
        for action in outcome.actions:
            refusal = _validate_single_action(
                action,
                snapshot=snapshot,
                principal=principal,
                now_utc=resolved_now,
            )
            if refusal is not None:
                return refusal
        return outcome

    if isinstance(outcome, ReadOnlyAnswerProposal):
        for ro_action in outcome.actions:
            refusal = _validate_single_action(
                ro_action,
                snapshot=snapshot,
                principal=principal,
                now_utc=resolved_now,
            )
            if refusal is not None:
                return refusal
        return outcome

    return RefusalResponse(
        refusal_code=RefusalCode.UNSUPPORTED_ACTION,
        reason="Unsupported copilot outcome type.",
    )


def _classify_validation_error(raw_payload: Any, exc: ValidationError) -> RefusalResponse:
    if isinstance(raw_payload, dict):
        raw_actions = raw_payload.get("actions")
        if isinstance(raw_actions, list):
            for item in raw_actions:
                if isinstance(item, dict):
                    action_type = item.get("action_type")
                    if isinstance(action_type, str) and action_type not in ALLOWED_ACTION_TYPES:
                        return RefusalResponse(
                            refusal_code=RefusalCode.UNSUPPORTED_ACTION,
                            reason=f"Action '{action_type}' is not on the allowlist.",
                        )

    error_types = {err.get("type", "") for err in exc.errors()}
    range_types = {
        "greater_than",
        "greater_than_equal",
        "less_than",
        "less_than_equal",
    }
    if error_types & range_types:
        return RefusalResponse(
            refusal_code=RefusalCode.OUT_OF_RANGE,
            reason="One or more action arguments are outside allowed operational bounds.",
        )

    return RefusalResponse(
        refusal_code=RefusalCode.UNSUPPORTED_ACTION,
        reason="Proposed action payload failed strict schema and allowlist validation.",
    )


def validate_raw_copilot_outcome(
    raw_payload: Any,
    *,
    snapshot: EntitySnapshot,
    principal: Principal,
    expected_plan_version: int,
    instruction: str | None = None,
    now_utc: datetime | None = None,
) -> CopilotProposalOutcome:
    """Validate an untrusted raw dict payload against schema, allowlist, RBAC, and snapshot."""
    if instruction is not None:
        adversarial = detect_adversarial_text(instruction)
        if adversarial is not None:
            return adversarial

    try:
        parsed = OutcomeAdapter.validate_python(raw_payload)
    except ValidationError as exc:
        return _classify_validation_error(raw_payload, exc)

    return validate_copilot_outcome(
        parsed,
        snapshot=snapshot,
        principal=principal,
        expected_plan_version=expected_plan_version,
        instruction=instruction,
        now_utc=now_utc,
    )


__all__ = [
    "EntityResolutionResult",
    "EntitySnapshot",
    "OrderSnapshot",
    "RiderSnapshot",
    "StoreSnapshot",
    "ZoneSnapshot",
    "detect_adversarial_text",
    "normalize_arabic_indic_digits",
    "normalize_reference_text",
    "resolution_to_outcome",
    "resolve_order",
    "resolve_rider",
    "resolve_store",
    "resolve_zone",
    "validate_copilot_outcome",
    "validate_raw_copilot_outcome",
]
