"""Shared UTC time parsing, normalization, and Africa/Cairo display conversion.

All internal timestamps are timezone-aware UTC. Display conversion uses
zoneinfo (IANA tzdata) with Africa/Cairo, which handles DST transitions
automatically. Fixed UTC offsets are never used.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from dispatchiq_core.errors import DomainValidationError

CAIRO_TZ = ZoneInfo("Africa/Cairo")


def parse_utc(value: datetime | str) -> datetime:
    """Parse a datetime value and normalize to aware UTC.

    Rejects naive datetimes and fixed-offset substitutions. String values must
    be RFC 3339 / ISO 8601 with timezone information (e.g. trailing "Z" or
    explicit offset).
    """
    if isinstance(value, str):
        dt = _parse_iso_string(value)
    elif isinstance(value, datetime):
        dt = value
    else:
        raise DomainValidationError(
            f"Expected datetime or ISO 8601 string, got {type(value).__name__}"
        )

    if dt.tzinfo is None:
        raise DomainValidationError(
            "Naive datetime rejected; timezone-aware UTC required. "
            "Use Africa/Cairo at display boundaries only."
        )

    return dt.astimezone(UTC)


def to_cairo_display(utc_dt: datetime) -> datetime:
    """Convert an aware UTC datetime to Africa/Cairo local time for display.

    Uses zoneinfo (IANA tzdata); handles DST transitions automatically.
    Never uses a fixed UTC offset.
    """
    if utc_dt.tzinfo is None:
        raise DomainValidationError("Naive datetime rejected; timezone-aware UTC required")
    return utc_dt.astimezone(CAIRO_TZ)


def utc_now() -> datetime:
    """Return the current time as an aware UTC datetime."""
    return datetime.now(UTC)


def _parse_iso_string(value: str) -> datetime:
    """Parse an ISO 8601 / RFC 3339 string into a datetime."""
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise DomainValidationError(f"Invalid ISO 8601 datetime: {value!r}") from exc
