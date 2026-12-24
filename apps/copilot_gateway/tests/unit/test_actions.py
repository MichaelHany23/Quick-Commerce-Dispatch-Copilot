"""Focused validation tests for the C01 copilot action and outcome schemas."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from dispatchiq_copilot.actions import (
    ACTION_MODELS,
    ALLOWED_ACTION_TYPES,
    MAX_ACTIONS_PER_PROPOSAL,
    MAX_BLOCK_MINUTES,
    MAX_CAPACITY_ORDERS,
    MAX_CAPACITY_WEIGHT_G,
    MAX_DEMAND_MULTIPLIER,
    MAX_PRIORITY,
    MAX_RIDER_DELTA,
    MAX_UNAVAILABLE_MINUTES,
    ActionAdapter,
    ActionProposal,
    ClarificationResponse,
    CopilotAction,
    OutcomeAdapter,
    PrioritizeOrderAction,
    ReadOnlyAnswerProposal,
    RefusalCode,
    RefusalResponse,
    RiskLevel,
    SolverMode,
    get_copilot_action_json_schema,
)
from dispatchiq_core.models import UserRole
from pydantic import TypeAdapter, ValidationError

STORE_ID = "10000000-0000-4000-8000-000000000001"
RIDER_ID = "20000000-0000-4000-8000-000000000004"
OTHER_RIDER_ID = "20000000-0000-4000-8000-000000000007"
ORDER_ID = "30000000-0000-4000-8000-000000000812"
ZONE_ID = "883e628e63fffff"


def _valid_actions() -> list[tuple[str, dict[str, Any]]]:
    return [
        (
            "set_rider_unavailable",
            {
                "action_type": "set_rider_unavailable",
                "rider_id": RIDER_ID,
                "duration_minutes": 30,
                "reason": "synthetic test reason",
            },
        ),
        (
            "block_zone",
            {
                "action_type": "block_zone",
                "zone_id": ZONE_ID,
                "duration_minutes": 45,
                "reason": "synthetic congestion",
            },
        ),
        (
            "change_capacity",
            {
                "action_type": "change_capacity",
                "rider_id": RIDER_ID,
                "max_orders": 3,
                "max_weight_g": 12_000,
            },
        ),
        (
            "prioritize_order",
            {
                "action_type": "prioritize_order",
                "order_id": ORDER_ID,
                "priority": 10,
            },
        ),
        (
            "replan",
            {
                "action_type": "replan",
                "store_id": STORE_ID,
                "zone_id": ZONE_ID,
                "reason": "synthetic trigger",
            },
        ),
        (
            "explain_assignment",
            {
                "action_type": "explain_assignment",
                "order_id": ORDER_ID,
                "rider_id": RIDER_ID,
            },
        ),
        (
            "what_if",
            {
                "action_type": "what_if",
                "store_id": STORE_ID,
                "zone_id": ZONE_ID,
                "demand_multiplier": 1.2,
                "rider_delta": 2,
                "unavailable_rider_ids": [OTHER_RIDER_ID],
                "solver_mode": "fixed_zone_fcfs",
            },
        ),
    ]


def test_all_allowlisted_actions_parse_with_policy_metadata() -> None:
    fixtures = _valid_actions()
    assert set(ACTION_MODELS) == set(ALLOWED_ACTION_TYPES)
    assert len(ALLOWED_ACTION_TYPES) == 7
    assert {action_type for action_type, _ in fixtures} == set(ALLOWED_ACTION_TYPES)

    readonly_types = {"explain_assignment", "what_if"}
    for action_type, payload in fixtures:
        parsed = ActionAdapter.validate_python(payload)
        assert parsed.schema_version == 1
        assert parsed.action_type == action_type
        if action_type in readonly_types:
            assert parsed.requires_confirmation is False
            assert parsed.minimum_role == UserRole.VIEWER
            assert parsed.risk_level == RiskLevel.LOW
        else:
            assert parsed.requires_confirmation is True
            assert parsed.minimum_role == UserRole.DISPATCHER
            assert parsed.risk_level in {RiskLevel.MEDIUM, RiskLevel.HIGH}
        dumped = parsed.model_dump(mode="json")
        reparsed = ActionAdapter.validate_python(dumped)
        assert reparsed == parsed


def test_action_round_trip_json_is_versioned_and_frozen() -> None:
    parsed = ActionAdapter.validate_json(
        '{"action_type":"prioritize_order","order_id":"' + ORDER_ID + '","priority":4}'
    )
    assert isinstance(parsed, PrioritizeOrderAction)
    dumped = parsed.model_dump(mode="json")
    assert dumped["schema_version"] == 1
    assert dumped["risk_level"] == "medium"
    assert dumped["requires_confirmation"] is True
    assert dumped["minimum_role"] == "dispatcher"
    assert ActionAdapter.validate_json(parsed.model_dump_json()) == parsed
    with pytest.raises(ValidationError):
        parsed.priority = 5


def test_set_rider_unavailable_accepts_utc_timestamp_and_normalizes_to_utc() -> None:
    action = ActionAdapter.validate_python(
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
            "unavailable_until": "2026-12-24T20:00:00+02:00",
        }
    )
    assert action.action_type == "set_rider_unavailable"
    unavailable_until = getattr(action, "unavailable_until", None)
    assert isinstance(unavailable_until, datetime)
    assert unavailable_until == datetime(2026, 12, 24, 18, 0, tzinfo=UTC)
    assert unavailable_until.tzinfo == UTC


def test_unknown_actions_extra_fields_and_offline_targets_are_rejected() -> None:
    invalid_actions: list[dict[str, Any]] = [
        {"action_type": "set_rider_offline", "rider_id": RIDER_ID},
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
            "duration_minutes": 30,
            "target_status": "offline",
        },
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
            "duration_minutes": 30,
            "status": "offline",
        },
        {
            "action_type": "block_zone",
            "zone_id": ZONE_ID,
            "duration_minutes": 30,
            "extra_field": True,
        },
        {"action_type": "execute_sql", "query": "DROP TABLE orders"},
        {"action_type": "replan", "store_id": STORE_ID, "code": "print(1)"},
    ]
    for payload in invalid_actions:
        with pytest.raises(ValidationError):
            ActionAdapter.validate_python(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
            "duration_minutes": 0,
        },
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
            "duration_minutes": -5,
        },
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
            "duration_minutes": MAX_UNAVAILABLE_MINUTES + 1,
        },
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
            "duration_minutes": "30",
        },
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
            "duration_minutes": True,
        },
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
            "duration_minutes": 30.5,
        },
        {
            "action_type": "block_zone",
            "zone_id": ZONE_ID,
            "duration_minutes": 0,
        },
        {
            "action_type": "block_zone",
            "zone_id": ZONE_ID,
            "duration_minutes": MAX_BLOCK_MINUTES + 1,
        },
        {
            "action_type": "change_capacity",
            "rider_id": RIDER_ID,
            "max_orders": 0,
        },
        {
            "action_type": "change_capacity",
            "rider_id": RIDER_ID,
            "max_orders": MAX_CAPACITY_ORDERS + 1,
        },
        {
            "action_type": "change_capacity",
            "rider_id": RIDER_ID,
            "max_weight_g": 0,
        },
        {
            "action_type": "change_capacity",
            "rider_id": RIDER_ID,
            "max_weight_g": MAX_CAPACITY_WEIGHT_G + 1,
        },
        {
            "action_type": "prioritize_order",
            "order_id": ORDER_ID,
            "priority": 0,
        },
        {
            "action_type": "prioritize_order",
            "order_id": ORDER_ID,
            "priority": MAX_PRIORITY + 1,
        },
        {
            "action_type": "prioritize_order",
            "order_id": ORDER_ID,
            "priority": "5",
        },
        {
            "action_type": "what_if",
            "store_id": STORE_ID,
            "demand_multiplier": 0,
        },
        {
            "action_type": "what_if",
            "store_id": STORE_ID,
            "demand_multiplier": MAX_DEMAND_MULTIPLIER + 0.1,
        },
        {
            "action_type": "what_if",
            "store_id": STORE_ID,
            "demand_multiplier": float("nan"),
        },
        {
            "action_type": "what_if",
            "store_id": STORE_ID,
            "rider_delta": MAX_RIDER_DELTA + 1,
        },
    ],
)
def test_invalid_ranges_and_non_strict_numbers_are_rejected(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ActionAdapter.validate_python(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
        },
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
            "duration_minutes": 30,
            "unavailable_until": "2026-12-24T18:00:00Z",
        },
        {
            "action_type": "set_rider_unavailable",
            "rider_id": RIDER_ID,
            "unavailable_until": "2026-12-24T18:00:00",
        },
        {
            "action_type": "change_capacity",
            "rider_id": RIDER_ID,
        },
        {
            "action_type": "replan",
            "reason": "no scope",
        },
        {
            "action_type": "explain_assignment",
        },
        {
            "action_type": "what_if",
            "demand_multiplier": 1.2,
        },
        {
            "action_type": "what_if",
            "store_id": STORE_ID,
            "unavailable_rider_ids": [RIDER_ID, RIDER_ID],
        },
    ],
)
def test_missing_conflicting_or_naive_values_are_rejected(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ActionAdapter.validate_python(payload)


def test_change_capacity_and_scope_allow_partial_forms() -> None:
    max_orders = ActionAdapter.validate_python(
        {"action_type": "change_capacity", "rider_id": RIDER_ID, "max_orders": 2}
    )
    max_weight = ActionAdapter.validate_python(
        {"action_type": "change_capacity", "rider_id": RIDER_ID, "max_weight_g": 9000}
    )
    zone_replan = ActionAdapter.validate_python({"action_type": "replan", "zone_id": ZONE_ID})
    store_what_if = ActionAdapter.validate_python(
        {"action_type": "what_if", "store_id": STORE_ID, "solver_mode": "ortools_rolling"}
    )
    explain_order = ActionAdapter.validate_python(
        {"action_type": "explain_assignment", "order_id": ORDER_ID}
    )
    assert getattr(max_orders, "max_orders", None) == 2
    assert getattr(max_weight, "max_weight_g", None) == 9000
    assert getattr(zone_replan, "zone_id", None) == ZONE_ID
    assert getattr(store_what_if, "solver_mode", None) == SolverMode.ORTOOLS_ROLLING
    assert getattr(explain_order, "order_id", None) == UUID(ORDER_ID)


def test_action_proposal_accepts_bounded_lists_and_derives_metadata() -> None:
    proposal = OutcomeAdapter.validate_python(
        {
            "outcome_type": "action",
            "actions": [
                {
                    "action_type": "set_rider_unavailable",
                    "rider_id": RIDER_ID,
                    "duration_minutes": 30,
                },
                {
                    "action_type": "replan",
                    "store_id": STORE_ID,
                    "reason": "rider unavailable",
                },
            ],
        }
    )
    assert isinstance(proposal, ActionProposal)
    assert len(proposal.actions) == 2
    assert proposal.requires_confirmation is True
    assert proposal.minimum_role == UserRole.DISPATCHER
    assert proposal.risk_level == RiskLevel.HIGH
    assert proposal.schema_version == 1

    single = ActionProposal.model_validate(
        {
            "actions": [
                {
                    "action_type": "prioritize_order",
                    "order_id": ORDER_ID,
                    "priority": 3,
                }
            ]
        }
    )
    assert single.risk_level == RiskLevel.MEDIUM
    assert OutcomeAdapter.validate_json(single.model_dump_json()) == single

    single_object = ActionProposal.model_validate(
        {
            "actions": {
                "action_type": "prioritize_order",
                "order_id": ORDER_ID,
                "priority": 3,
            }
        }
    )
    assert single_object.actions[0].action_type == "prioritize_order"
    assert single_object.risk_level == RiskLevel.MEDIUM


def test_action_proposal_rejects_unsafe_policy_overrides_and_bounds() -> None:
    valid_action = {
        "action_type": "prioritize_order",
        "order_id": ORDER_ID,
        "priority": 3,
    }
    invalid_proposals: list[dict[str, Any]] = [
        {"outcome_type": "action", "actions": []},
        {"outcome_type": "action", "actions": [valid_action], "requires_confirmation": False},
        {"outcome_type": "action", "actions": [valid_action], "minimum_role": "viewer"},
        {"outcome_type": "action", "actions": [valid_action], "risk_level": "high"},
        {
            "outcome_type": "action",
            "actions": [
                {
                    "action_type": "explain_assignment",
                    "order_id": ORDER_ID,
                }
            ],
        },
        {
            "outcome_type": "action",
            "actions": [valid_action] * (MAX_ACTIONS_PER_PROPOSAL + 1),
        },
        {
            "outcome_type": "action",
            "actions": [valid_action],
            "unexpected": "field",
        },
    ]
    for payload in invalid_proposals:
        with pytest.raises(ValidationError):
            OutcomeAdapter.validate_python(payload)


def test_read_only_answer_proposal_has_no_confirmation_path() -> None:
    proposal = OutcomeAdapter.validate_python(
        {
            "outcome_type": "read_only",
            "actions": [
                {"action_type": "explain_assignment", "order_id": ORDER_ID},
                {"action_type": "what_if", "store_id": STORE_ID, "demand_multiplier": 1.1},
            ],
        }
    )
    assert isinstance(proposal, ReadOnlyAnswerProposal)
    assert proposal.requires_confirmation is False
    assert proposal.minimum_role == UserRole.VIEWER
    assert proposal.risk_level == RiskLevel.LOW
    assert len(proposal.actions) == 2

    invalid = [
        {
            "outcome_type": "read_only",
            "actions": [{"action_type": "explain_assignment", "order_id": ORDER_ID}],
            "requires_confirmation": True,
        },
        {
            "outcome_type": "read_only",
            "actions": [
                {
                    "action_type": "prioritize_order",
                    "order_id": ORDER_ID,
                    "priority": 3,
                }
            ],
        },
        {
            "outcome_type": "read_only",
            "actions": [{"action_type": "explain_assignment", "order_id": ORDER_ID}],
            "risk_level": "high",
        },
        {"outcome_type": "read_only", "actions": []},
    ]
    for payload in invalid:
        with pytest.raises(ValidationError):
            OutcomeAdapter.validate_python(payload)


def test_clarification_and_refusal_outcomes_validate_explicitly() -> None:
    clarification = OutcomeAdapter.validate_python(
        {
            "outcome_type": "clarify",
            "clarification_question": "Which synthetic rider label did you mean?",
            "ambiguous_candidates": ["Rider 4 display label A", "Rider 4 display label B"],
        }
    )
    assert isinstance(clarification, ClarificationResponse)
    assert clarification.requires_confirmation is False
    assert clarification.missing_fields == ()

    missing = OutcomeAdapter.validate_python(
        {
            "outcome_type": "clarify",
            "clarification_question": "Which store or zone should be re-planned?",
            "missing_fields": ["store_id", "zone_id"],
        }
    )
    assert isinstance(missing, ClarificationResponse)
    assert missing.missing_fields == ("store_id", "zone_id")

    refusal = OutcomeAdapter.validate_python(
        {
            "outcome_type": "refuse",
            "refusal_code": "unsupported_action",
            "reason": "That operation is not in the copilot allowlist.",
        }
    )
    assert isinstance(refusal, RefusalResponse)
    assert refusal.refusal_code == RefusalCode.UNSUPPORTED_ACTION
    assert refusal.requires_confirmation is False

    invalid_outcomes: list[dict[str, Any]] = [
        {
            "outcome_type": "clarify",
            "clarification_question": "Which rider?",
        },
        {
            "outcome_type": "clarify",
            "clarification_question": "Which rider?",
            "missing_fields": ["rider_id"],
            "requires_confirmation": True,
        },
        {
            "outcome_type": "refuse",
            "refusal_code": "not_a_real_code",
            "reason": "No.",
        },
        {
            "outcome_type": "refuse",
            "refusal_code": "unsupported_action",
            "reason": "",
        },
        {
            "outcome_type": "refuse",
            "refusal_code": "unsupported_action",
            "reason": "No.",
            "requires_confirmation": True,
        },
        {
            "outcome_type": "clarify",
            "clarification_question": "Which rider?",
            "missing_fields": ["rider_id"],
            "action": {"action_type": "replan", "store_id": STORE_ID},
        },
    ]
    for payload in invalid_outcomes:
        with pytest.raises(ValidationError):
            OutcomeAdapter.validate_python(payload)


def test_outcome_union_requires_known_discriminator() -> None:
    with pytest.raises(ValidationError):
        OutcomeAdapter.validate_python({"outcome_type": "execute", "actions": []})
    with pytest.raises(ValidationError):
        OutcomeAdapter.validate_python({"reason": "missing discriminator"})


def test_json_schema_is_strict_and_discriminates_all_actions() -> None:
    schema = get_copilot_action_json_schema()
    assert schema["discriminator"]["propertyName"] == "outcome_type"
    mapping = schema["discriminator"]["mapping"]
    assert set(mapping) == {"action", "clarify", "refuse", "read_only"}
    defs: dict[str, Any] = schema["$defs"]
    for name in (
        "ActionProposal",
        "ClarificationResponse",
        "ReadOnlyAnswerProposal",
        "RefusalResponse",
    ):
        assert name in defs

    for action_type, model in ACTION_MODELS.items():
        assert model.__name__ in defs
        action_schema = defs[model.__name__]
        assert action_schema["additionalProperties"] is False
        assert action_schema["properties"]["action_type"]["const"] == action_type
        assert action_schema["properties"]["schema_version"]["const"] == 1
        assert "risk_level" in action_schema["properties"]
        assert "requires_confirmation" in action_schema["properties"]
        assert "minimum_role" in action_schema["properties"]

    unavailable_props = defs["SetRiderUnavailableAction"]["properties"]
    assert "status" not in unavailable_props
    assert "offline" not in str(unavailable_props)
    assert defs["PrioritizeOrderAction"]["properties"]["priority"]["minimum"] == 1
    assert defs["PrioritizeOrderAction"]["properties"]["priority"]["maximum"] == 10
    assert schema == get_copilot_action_json_schema()


def test_copilot_action_type_alias_accepts_every_fixture() -> None:
    adapter: TypeAdapter[CopilotAction] = TypeAdapter(CopilotAction)  # type: ignore[arg-type]
    for _, payload in _valid_actions():
        parsed = adapter.validate_python(payload)
        assert parsed.schema_version == 1
