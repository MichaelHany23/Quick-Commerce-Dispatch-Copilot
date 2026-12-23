"""Append-only SQLAlchemy repository for ``audit_log`` entries (U05)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from dispatchiq_persistence.models import AuditLogRow

_REDACTED_KEY_TOKENS = frozenset(
    {"authorization", "bearer", "token", "secret", "password", "passwd", "api_key", "database_url"}
)


def _redact_document(value: Any) -> Any:
    """Recursively redact sensitive credential/token keys before persisting audit JSON."""
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            key_lower = str(key).lower()
            if any(token in key_lower for token in _REDACTED_KEY_TOKENS):
                sanitized[str(key)] = "[REDACTED]"
            else:
                sanitized[str(key)] = _redact_document(item)
        return sanitized
    if isinstance(value, list):
        return [_redact_document(item) for item in value]
    return value


@dataclass(frozen=True)
class AuditRecord:
    """Immutable domain view of one append-only audit log entry."""

    id: UUID
    occurred_at: datetime
    actor_id: str
    actor_role: str
    store_id: UUID | None
    action: str
    resource_type: str
    resource_id: str
    correlation_id: str
    before_ref: dict[str, Any] | None = None
    after_ref: dict[str, Any] | None = None


class SqlAlchemyAuditRepository:
    """Append-only INSERT and filtered SELECT access to ``audit_log``."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def append(self, record: AuditRecord) -> AuditRecord:
        """Persist a new immutable audit record with secret/token redaction."""
        sanitized_before = (
            _redact_document(record.before_ref) if record.before_ref is not None else None
        )
        sanitized_after = (
            _redact_document(record.after_ref) if record.after_ref is not None else None
        )
        occurred_utc = record.occurred_at.astimezone(UTC)
        row = AuditLogRow(
            id=record.id,
            occurred_at=occurred_utc,
            actor_id=record.actor_id,
            actor_role=record.actor_role,
            store_id=record.store_id,
            action=record.action,
            resource_type=record.resource_type,
            resource_id=record.resource_id,
            correlation_id=record.correlation_id,
            before_ref=sanitized_before,
            after_ref=sanitized_after,
        )
        self._session.add(row)
        self._session.flush()
        return AuditRecord(
            id=row.id,
            occurred_at=occurred_utc,
            actor_id=row.actor_id,
            actor_role=row.actor_role,
            store_id=row.store_id,
            action=row.action,
            resource_type=row.resource_type,
            resource_id=row.resource_id,
            correlation_id=row.correlation_id,
            before_ref=sanitized_before,
            after_ref=sanitized_after,
        )

    def list_entries(
        self,
        *,
        store_id: UUID | None = None,
        actor_id: str | None = None,
        action: str | None = None,
        limit: int = 50,
    ) -> list[AuditRecord]:
        """List audit records ordered newest-first with optional filters."""
        stmt = select(AuditLogRow).order_by(AuditLogRow.occurred_at.desc()).limit(limit)
        if store_id is not None:
            stmt = stmt.where(AuditLogRow.store_id == store_id)
        if actor_id is not None:
            stmt = stmt.where(AuditLogRow.actor_id == actor_id)
        if action is not None:
            stmt = stmt.where(AuditLogRow.action == action)

        rows = list(self._session.execute(stmt).scalars().all())
        return [
            AuditRecord(
                id=row.id,
                occurred_at=row.occurred_at.astimezone(UTC)
                if row.occurred_at.tzinfo is not None
                else row.occurred_at.replace(tzinfo=UTC),
                actor_id=row.actor_id,
                actor_role=row.actor_role,
                store_id=row.store_id,
                action=row.action,
                resource_type=row.resource_type,
                resource_id=row.resource_id,
                correlation_id=row.correlation_id,
                before_ref=row.before_ref,
                after_ref=row.after_ref,
            )
            for row in rows
        ]


__all__ = ["AuditRecord", "SqlAlchemyAuditRepository"]
