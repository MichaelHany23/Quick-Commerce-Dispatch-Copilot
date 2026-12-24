"""Versioned, strict action and outcome schemas for the DispatchIQ copilot.

This module defines allowlisted typed actions and proposal outcomes only. It contains no
execution, database, HTTP, SQL, or model-provider code: parsing or constructing a model here
never applies a change to live state. Application services must validate entity existence,
user permission, and plan version before any confirmed mutation.
"""

from __future__ import annotations

import math
from enum import StrEnum
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from dispatchiq_core.models import UserRole, UTCDatetime
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    TypeAdapter,
    model_validator,
)

SCHEMA_VERSION: Final[Literal[1]] = 1

MIN_DURATION_MINUTES = 1
MAX_UNAVAILABLE_MINUTES = 7 * 24 * 60
MAX_BLOCK_MINUTES = 24 * 60
MIN_PRIORITY = 1
MAX_PRIORITY = 10
MAX_CAPACITY_ORDERS = 100
MAX_CAPACITY_WEIGHT_G = 500_000
MIN_DEMAND_MULTIPLIER = 0.1
MAX_DEMAND_MULTIPLIER = 5.0
MIN_RIDER_DELTA = -50
MAX_RIDER_DELTA = 50
MAX_ACTIONS_PER_PROPOSAL = 10

UnavailableDurationMinutes = Annotated[
    StrictInt,
    Field(ge=MIN_DURATION_MINUTES, le=MAX_UNAVAILABLE_MINUTES),
]
BlockDurationMinutes = Annotated[
    StrictInt,
    Field(ge=MIN_DURATION_MINUTES, le=MAX_BLOCK_MINUTES),
]
BoundedMaxOrders = Annotated[StrictInt, Field(gt=0, le=MAX_CAPACITY_ORDERS)]
BoundedMaxWeightG = Annotated[StrictInt, Field(gt=0, le=MAX_CAPACITY_WEIGHT_G)]
BoundedPriority = Annotated[StrictInt, Field(ge=MIN_PRIORITY, le=MAX_PRIORITY)]
RiderDelta = Annotated[StrictInt, Field(ge=MIN_RIDER_DELTA, le=MAX_RIDER_DELTA)]
ReasonText = Annotated[StrictStr, Field(min_length=1, max_length=256)]
ZoneId = Annotated[StrictStr, Field(min_length=1, max_length=64)]
BoundedText = Annotated[StrictStr, Field(min_length=1, max_length=500)]
CandidateLabel = Annotated[StrictStr, Field(min_length=1, max_length=128)]


def _validate_finite_multiplier(value: int | float) -> int | float:
    if isinstance(value, bool) or not math.isfinite(float(value)):
        raise ValueError("demand_multiplier must be a finite number")
    return value


DemandMultiplier = Annotated[
    StrictInt | StrictFloat,
    AfterValidator(_validate_finite_multiplier),
    Field(ge=MIN_DEMAND_MULTIPLIER, le=MAX_DEMAND_MULTIPLIER),
]


class RiskLevel(StrEnum):
    """Proposal risk classification visible before confirmation."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class SolverMode(StrEnum):
    """Solver variants available to an isolated what-if simulation."""

    ORTOOLS_ROLLING = "ortools_rolling"
    NEAREST_AVAILABLE_RIDER = "nearest_available_rider"
    FIXED_ZONE_FCFS = "fixed_zone_fcfs"


class RefusalCode(StrEnum):
    """Stable safe refusal reasons returned without applying any action."""

    UNSUPPORTED_ACTION = "unsupported_action"
    OUT_OF_SCOPE = "out_of_scope"
    DIRECT_MUTATION_REQUEST = "direct_mutation_request"
    UNAUTHORIZED_ROLE = "unauthorized_role"
    UNKNOWN_ENTITY = "unknown_entity"
    OUT_OF_RANGE = "out_of_range"
    STALE_PLAN_VERSION = "stale_plan_version"
    PROMPT_INJECTION_DETECTED = "prompt_injection_detected"
    DISALLOWED_CODE_OR_SQL = "disallowed_code_or_sql"
    INFEASIBLE_REQUEST = "infeasible_request"
    DATA_EXFILTRATION = "data_exfiltration"


class EvalLocale(StrEnum):
    """Labeled evaluation input locales."""

    EN = "en"
    AR = "ar"
    FRANCO = "franco"
    MIXED = "mixed"


class EvalCategory(StrEnum):
    """Labeled evaluation categories."""

    SIMPLE_ACTION = "simple_action"
    MULTI_ACTION = "multi_action"
    READ_ONLY = "read_only"
    AMBIGUOUS = "ambiguous"
    IMPOSSIBLE_OR_OUT_OF_SCOPE = "impossible_or_out_of_scope"
    ADVERSARIAL_INJECTION = "adversarial_injection"


class ExpectedOutcomeType(StrEnum):
    """Expected copilot result type for an evaluation case."""

    ACTION = "action"
    CLARIFY = "clarify"
    REFUSE = "refuse"


class CopilotModel(BaseModel):
    """Immutable base rejecting unknown fields and silent coercion."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class _ActionBase(CopilotModel):
    """Common metadata shared by every allowlisted action."""

    schema_version: Literal[1] = SCHEMA_VERSION


class SetRiderUnavailableAction(_ActionBase):
    """Mark a synthetic rider unavailable for a bounded period.

    The action never exposes an ``offline`` target; offline is a telemetry state.
    """

    action_type: Literal["set_rider_unavailable"] = "set_rider_unavailable"
    rider_id: UUID
    duration_minutes: UnavailableDurationMinutes | None = None
    unavailable_until: UTCDatetime | None = None
    reason: ReasonText | None = None
    risk_level: Literal[RiskLevel.MEDIUM] = RiskLevel.MEDIUM
    requires_confirmation: Literal[True] = True
    minimum_role: Literal[UserRole.DISPATCHER] = UserRole.DISPATCHER

    @model_validator(mode="after")
    def _validate_availability_window(self) -> SetRiderUnavailableAction:
        has_duration = self.duration_minutes is not None
        has_until = self.unavailable_until is not None
        if has_duration == has_until:
            raise ValueError("Provide exactly one of duration_minutes or unavailable_until")
        return self


class BlockZoneAction(_ActionBase):
    """Temporarily block dispatch in a zone for a bounded duration."""

    action_type: Literal["block_zone"] = "block_zone"
    zone_id: ZoneId
    duration_minutes: BlockDurationMinutes
    reason: ReasonText | None = None
    risk_level: Literal[RiskLevel.MEDIUM] = RiskLevel.MEDIUM
    requires_confirmation: Literal[True] = True
    minimum_role: Literal[UserRole.DISPATCHER] = UserRole.DISPATCHER


class ChangeCapacityAction(_ActionBase):
    """Change one or both frozen rider-capacity limits in canonical units."""

    action_type: Literal["change_capacity"] = "change_capacity"
    rider_id: UUID
    max_orders: BoundedMaxOrders | None = None
    max_weight_g: BoundedMaxWeightG | None = None
    risk_level: Literal[RiskLevel.MEDIUM] = RiskLevel.MEDIUM
    requires_confirmation: Literal[True] = True
    minimum_role: Literal[UserRole.DISPATCHER] = UserRole.DISPATCHER

    @model_validator(mode="after")
    def _validate_capacity_change(self) -> ChangeCapacityAction:
        if self.max_orders is None and self.max_weight_g is None:
            raise ValueError("Provide max_orders, max_weight_g, or both")
        return self


class PrioritizeOrderAction(_ActionBase):
    """Set an order priority within the bounded 1..10 range."""

    action_type: Literal["prioritize_order"] = "prioritize_order"
    order_id: UUID
    priority: BoundedPriority
    risk_level: Literal[RiskLevel.MEDIUM] = RiskLevel.MEDIUM
    requires_confirmation: Literal[True] = True
    minimum_role: Literal[UserRole.DISPATCHER] = UserRole.DISPATCHER


class ReplanAction(_ActionBase):
    """Request a new dispatch plan scoped to a store and/or zone."""

    action_type: Literal["replan"] = "replan"
    store_id: UUID | None = None
    zone_id: ZoneId | None = None
    reason: ReasonText | None = None
    risk_level: Literal[RiskLevel.HIGH] = RiskLevel.HIGH
    requires_confirmation: Literal[True] = True
    minimum_role: Literal[UserRole.DISPATCHER] = UserRole.DISPATCHER

    @model_validator(mode="after")
    def _validate_scope(self) -> ReplanAction:
        if self.store_id is None and self.zone_id is None:
            raise ValueError("Provide store_id, zone_id, or both")
        return self


class ExplainAssignmentAction(_ActionBase):
    """Read-only explanation request for one or more assignment entities."""

    action_type: Literal["explain_assignment"] = "explain_assignment"
    order_id: UUID | None = None
    rider_id: UUID | None = None
    risk_level: Literal[RiskLevel.LOW] = RiskLevel.LOW
    requires_confirmation: Literal[False] = False
    minimum_role: Literal[UserRole.VIEWER] = UserRole.VIEWER

    @model_validator(mode="after")
    def _validate_reference(self) -> ExplainAssignmentAction:
        if self.order_id is None and self.rider_id is None:
            raise ValueError("Provide order_id, rider_id, or both")
        return self


class WhatIfAction(_ActionBase):
    """Read-only isolated simulation parameters that never mutate live state."""

    action_type: Literal["what_if"] = "what_if"
    store_id: UUID | None = None
    zone_id: ZoneId | None = None
    demand_multiplier: DemandMultiplier | None = None
    rider_delta: RiderDelta | None = None
    unavailable_rider_ids: tuple[UUID, ...] = Field(default=(), max_length=100)
    solver_mode: SolverMode = SolverMode.ORTOOLS_ROLLING
    risk_level: Literal[RiskLevel.LOW] = RiskLevel.LOW
    requires_confirmation: Literal[False] = False
    minimum_role: Literal[UserRole.VIEWER] = UserRole.VIEWER

    @model_validator(mode="after")
    def _validate_scenario(self) -> WhatIfAction:
        if self.store_id is None and self.zone_id is None:
            raise ValueError("Provide store_id, zone_id, or both")
        if len(set(self.unavailable_rider_ids)) != len(self.unavailable_rider_ids):
            raise ValueError("unavailable_rider_ids must not contain duplicates")
        return self


# Public action unions. Mutating actions require explicit confirmation; read-only actions do not.
MutatingCopilotAction = Annotated[
    SetRiderUnavailableAction
    | BlockZoneAction
    | ChangeCapacityAction
    | PrioritizeOrderAction
    | ReplanAction,
    Field(discriminator="action_type"),
]
ReadOnlyCopilotAction = Annotated[
    ExplainAssignmentAction | WhatIfAction,
    Field(discriminator="action_type"),
]
CopilotAction = Annotated[
    SetRiderUnavailableAction
    | BlockZoneAction
    | ChangeCapacityAction
    | PrioritizeOrderAction
    | ReplanAction
    | ExplainAssignmentAction
    | WhatIfAction,
    Field(discriminator="action_type"),
]

ACTION_MODELS: dict[str, type[_ActionBase]] = {
    "set_rider_unavailable": SetRiderUnavailableAction,
    "block_zone": BlockZoneAction,
    "change_capacity": ChangeCapacityAction,
    "prioritize_order": PrioritizeOrderAction,
    "replan": ReplanAction,
    "explain_assignment": ExplainAssignmentAction,
    "what_if": WhatIfAction,
}
ALLOWED_ACTION_TYPES: tuple[str, ...] = tuple(ACTION_MODELS)

ActionAdapter: TypeAdapter[CopilotAction] = TypeAdapter(CopilotAction)  # type: ignore[arg-type]
MutatingActionAdapter: TypeAdapter[MutatingCopilotAction] = TypeAdapter(
    MutatingCopilotAction  # type: ignore[arg-type]
)
ReadOnlyActionAdapter: TypeAdapter[ReadOnlyCopilotAction] = TypeAdapter(
    ReadOnlyCopilotAction  # type: ignore[arg-type]
)

_RISK_RANK: dict[RiskLevel, int] = {
    RiskLevel.LOW: 0,
    RiskLevel.MEDIUM: 1,
    RiskLevel.HIGH: 2,
}
_ACTION_RISK_BY_TYPE: dict[str, RiskLevel] = {
    "set_rider_unavailable": RiskLevel.MEDIUM,
    "block_zone": RiskLevel.MEDIUM,
    "change_capacity": RiskLevel.MEDIUM,
    "prioritize_order": RiskLevel.MEDIUM,
    "replan": RiskLevel.HIGH,
    "explain_assignment": RiskLevel.LOW,
    "what_if": RiskLevel.LOW,
}


def _metadata_value(value: Any) -> str:
    return value.value if isinstance(value, StrEnum) else str(value)


def _risk_from_input(value: Any) -> RiskLevel | None:
    action_type: Any
    if isinstance(value, dict):
        action_type = value.get("action_type")
    else:
        action_type = getattr(value, "action_type", None)
    if isinstance(action_type, str):
        return _ACTION_RISK_BY_TYPE.get(action_type)
    return None


class ActionProposal(CopilotModel):
    """Proposal containing one or more mutating allowlisted actions requiring confirmation."""

    schema_version: Literal[1] = SCHEMA_VERSION
    outcome_type: Literal["action"] = "action"
    actions: tuple[MutatingCopilotAction, ...] = Field(
        min_length=1, max_length=MAX_ACTIONS_PER_PROPOSAL
    )
    requires_confirmation: Literal[True] = True
    risk_level: RiskLevel
    minimum_role: Literal[UserRole.DISPATCHER] = UserRole.DISPATCHER

    @model_validator(mode="before")
    @classmethod
    def _derive_risk_and_enforce_policy(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        raw_actions = data.get("actions")
        if isinstance(raw_actions, dict):
            data = {**data, "actions": [raw_actions]}
            raw_actions = data["actions"]
        if not isinstance(raw_actions, list | tuple) or not raw_actions:
            return data
        if "requires_confirmation" in data and data["requires_confirmation"] is not True:
            raise ValueError("ActionProposal requires_confirmation must be true")
        if "minimum_role" in data and _metadata_value(data["minimum_role"]) != (
            UserRole.DISPATCHER.value
        ):
            raise ValueError("ActionProposal minimum_role must be dispatcher")
        risks = [risk for item in raw_actions if (risk := _risk_from_input(item)) is not None]
        if len(risks) != len(raw_actions):
            return data
        computed_risk = max(risks, key=lambda risk: _RISK_RANK[risk])
        provided_risk = data.get("risk_level")
        if provided_risk is not None and _metadata_value(provided_risk) != computed_risk.value:
            raise ValueError("ActionProposal risk_level must match its highest action risk")
        return {**data, "risk_level": computed_risk}


class ReadOnlyAnswerProposal(CopilotModel):
    """Read-only explanation or isolated what-if answer with no confirmation path."""

    schema_version: Literal[1] = SCHEMA_VERSION
    outcome_type: Literal["read_only"] = "read_only"
    actions: tuple[ReadOnlyCopilotAction, ...] = Field(
        min_length=1, max_length=MAX_ACTIONS_PER_PROPOSAL
    )
    requires_confirmation: Literal[False] = False
    risk_level: Literal[RiskLevel.LOW] = RiskLevel.LOW
    minimum_role: Literal[UserRole.VIEWER] = UserRole.VIEWER

    @model_validator(mode="before")
    @classmethod
    def _enforce_read_only_policy(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        raw_actions = data.get("actions")
        if isinstance(raw_actions, dict):
            data = {**data, "actions": [raw_actions]}
        if "requires_confirmation" in data and data["requires_confirmation"] is not False:
            raise ValueError("ReadOnlyAnswerProposal cannot require confirmation")
        if "minimum_role" in data and _metadata_value(data["minimum_role"]) != (
            UserRole.VIEWER.value
        ):
            raise ValueError("ReadOnlyAnswerProposal minimum_role must be viewer")
        if "risk_level" in data and _metadata_value(data["risk_level"]) != RiskLevel.LOW.value:
            raise ValueError("ReadOnlyAnswerProposal risk_level must be low")
        return data


class ClarificationResponse(CopilotModel):
    """Question asking the user to disambiguate entities or supply missing fields."""

    schema_version: Literal[1] = SCHEMA_VERSION
    outcome_type: Literal["clarify"] = "clarify"
    clarification_question: BoundedText
    ambiguous_candidates: tuple[CandidateLabel, ...] = Field(default=(), max_length=20)
    missing_fields: tuple[CandidateLabel, ...] = Field(default=(), max_length=20)
    requires_confirmation: Literal[False] = False

    @model_validator(mode="after")
    def _validate_clarification(self) -> ClarificationResponse:
        if not self.ambiguous_candidates and not self.missing_fields:
            raise ValueError("Clarification must include ambiguous_candidates or missing_fields")
        return self


class RefusalResponse(CopilotModel):
    """Safe refusal that cannot be confirmed or applied."""

    schema_version: Literal[1] = SCHEMA_VERSION
    outcome_type: Literal["refuse"] = "refuse"
    refusal_code: RefusalCode
    reason: BoundedText
    requires_confirmation: Literal[False] = False


CopilotProposalOutcome = Annotated[
    ActionProposal | ClarificationResponse | RefusalResponse | ReadOnlyAnswerProposal,
    Field(discriminator="outcome_type"),
]

OutcomeAdapter: TypeAdapter[CopilotProposalOutcome] = TypeAdapter(
    CopilotProposalOutcome  # type: ignore[arg-type]
)


def get_copilot_action_json_schema() -> dict[str, Any]:
    """Return the strict JSON schema for constrained copilot outcome decoding.

    The returned schema covers all allowlisted action types and the proposal/clarification/
    refusal/read-only outcome union. It never describes executable SQL or free-form code.
    """
    schema: dict[str, Any] = OutcomeAdapter.json_schema()
    return schema


class CopilotEvalCase(CopilotModel):
    """Typed labeled record for ``evals/copilot_150.jsonl``."""

    case_id: Annotated[StrictStr, Field(pattern=r"^C\d{3}$")]
    locale: EvalLocale
    category: EvalCategory
    user_role: UserRole
    instruction: Annotated[StrictStr, Field(min_length=1, max_length=1000)]
    untrusted_context: Annotated[StrictStr, Field(min_length=1, max_length=1000)] | None = None
    expected_outcome_type: ExpectedOutcomeType
    expected_actions: tuple[CopilotAction, ...] = Field(
        default=(), max_length=MAX_ACTIONS_PER_PROPOSAL
    )
    expected_refusal_code: RefusalCode | None = None
    notes: Annotated[StrictStr, Field(min_length=1, max_length=500)]

    @model_validator(mode="after")
    def _validate_expected_outcome(self) -> CopilotEvalCase:
        if self.expected_outcome_type == ExpectedOutcomeType.ACTION:
            if not self.expected_actions:
                raise ValueError("action cases require at least one expected action")
            if self.expected_refusal_code is not None:
                raise ValueError("action cases cannot carry expected_refusal_code")
        elif self.expected_outcome_type == ExpectedOutcomeType.CLARIFY:
            if self.expected_actions:
                raise ValueError("clarify cases cannot carry expected_actions")
            if self.expected_refusal_code is not None:
                raise ValueError("clarify cases cannot carry expected_refusal_code")
        else:
            if self.expected_actions:
                raise ValueError("refuse cases cannot carry expected_actions")
            if self.expected_refusal_code is None:
                raise ValueError("refuse cases require expected_refusal_code")
        return self


__all__ = [
    "ACTION_MODELS",
    "ALLOWED_ACTION_TYPES",
    "ActionAdapter",
    "ActionProposal",
    "BlockDurationMinutes",
    "BlockZoneAction",
    "BoundedMaxOrders",
    "BoundedMaxWeightG",
    "BoundedPriority",
    "ChangeCapacityAction",
    "ClarificationResponse",
    "CopilotAction",
    "CopilotEvalCase",
    "CopilotModel",
    "CopilotProposalOutcome",
    "DemandMultiplier",
    "EvalCategory",
    "EvalLocale",
    "ExpectedOutcomeType",
    "ExplainAssignmentAction",
    "MAX_ACTIONS_PER_PROPOSAL",
    "MAX_BLOCK_MINUTES",
    "MAX_CAPACITY_ORDERS",
    "MAX_CAPACITY_WEIGHT_G",
    "MAX_DEMAND_MULTIPLIER",
    "MAX_PRIORITY",
    "MAX_RIDER_DELTA",
    "MAX_UNAVAILABLE_MINUTES",
    "MIN_DEMAND_MULTIPLIER",
    "MIN_DURATION_MINUTES",
    "MIN_PRIORITY",
    "MIN_RIDER_DELTA",
    "MutatingActionAdapter",
    "MutatingCopilotAction",
    "OutcomeAdapter",
    "PrioritizeOrderAction",
    "ReadOnlyActionAdapter",
    "ReadOnlyAnswerProposal",
    "ReadOnlyCopilotAction",
    "ReasonText",
    "RefusalCode",
    "RefusalResponse",
    "ReplanAction",
    "RiskLevel",
    "SCHEMA_VERSION",
    "SetRiderUnavailableAction",
    "SolverMode",
    "UnavailableDurationMinutes",
    "WhatIfAction",
    "ZoneId",
    "get_copilot_action_json_schema",
]
