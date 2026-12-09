"""Typed domain exceptions for DispatchIQ core without HTTP or SQL coupling."""

from __future__ import annotations

from typing import Any


class DispatchIQError(Exception):
    """Base exception for all typed DispatchIQ domain failures."""

    code: str = "domain_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.message = message
        self.details: dict[str, Any] = dict(details) if details is not None else {}

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


class DomainValidationError(DispatchIQError):
    """Raised when boundary or domain invariants fail validation."""

    code = "validation_error"


class InvalidTransition(DispatchIQError):
    """Raised on an illegal entity state transition."""

    code = "invalid_transition"


class UnknownEntity(DispatchIQError):
    """Raised when a referenced store, rider, order, plan, or job does not exist."""

    code = "unknown_entity"


class CapacityExceeded(DispatchIQError):
    """Raised when an assignment or capacity change violates max_orders or max_weight_g."""

    code = "capacity_exceeded"


class StaleVersion(DispatchIQError):
    """Raised when an operation targets an outdated plan or aggregate version."""

    code = "stale_plan_version"


class IdempotencyConflict(DispatchIQError):
    """Raised when an idempotency key is reused with a conflicting payload."""

    code = "idempotency_conflict"


class UnreachableLocation(DispatchIQError):
    """Raised when routing cannot reach a location within solver limits."""

    code = "unreachable_location"


class OutOfBoundsLocation(DispatchIQError):
    """Raised when coordinates fall outside valid geographic bounds or snap threshold."""

    code = "out_of_bounds_location"


class OutsideShiftError(DispatchIQError):
    """Raised when work is assigned outside a rider's shift or while unavailable/offline."""

    code = "outside_shift"


class AuthorizationError(DispatchIQError):
    """Raised when a principal lacks permission for a domain action."""

    code = "forbidden"
