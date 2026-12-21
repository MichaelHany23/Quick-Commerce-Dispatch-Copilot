"""Server-Sent Events stream for plan, order, rider, and job updates.

Implements GET /api/v1/stream with resumable, store-scoped SSE delivery over the
persisted event log. See docs/adr/006-sse-cursor-and-fallback.md and
docs/contracts/api-contract.md for the authoritative contract.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, cast
from uuid import UUID

from dispatchiq_core.events import EventEnvelope, EventType
from dispatchiq_core.models import Principal
from dispatchiq_core.ports import Clock
from dispatchiq_persistence.repositories.events import SqlAlchemyEventRepository
from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

from dispatchiq_api.dependencies import ProblemError, get_clock, get_current_principal

router = APIRouter(tags=["stream"])

# Module-level so tests can monkeypatch them to fast values.
POLL_INTERVAL_S = 0.5
HEARTBEAT_INTERVAL_S = 15.0

REPLAY_PAGE_LIMIT = 500
CURSOR_VALIDATION_LIMIT = 1

_CURSOR_RE = re.compile(r"^[1-9][0-9]*$")
_MAX_STREAM_SEQ = (1 << 63) - 1
_MAX_STREAM_SEQ_STR = str(_MAX_STREAM_SEQ)

__all__ = ["router"]


def _cursor_expired(detail: str) -> ProblemError:
    return ProblemError(
        status=410,
        code="sse_cursor_expired",
        title="Gone",
        detail=detail,
    )


def _resolve_store_scope(principal: Principal, store_id: UUID | None) -> UUID | None:
    """Return the effective store scope for the principal, or raise 403."""
    if principal.store_ids is None:
        # Workspace-wide access: any explicit store or None (all stores) is allowed.
        return store_id

    allowed = principal.store_ids
    if store_id is not None:
        if store_id not in allowed:
            raise ProblemError(
                status=403,
                code="forbidden",
                title="Forbidden",
                detail="Requested store is not in the principal's permitted scope.",
            )
        return store_id

    # No explicit store_id.
    if len(allowed) == 1:
        return next(iter(allowed))

    # Multiple or zero allowed stores require an explicit permitted store_id.
    raise ProblemError(
        status=403,
        code="forbidden",
        title="Forbidden",
        detail="Principal has multiple permitted stores; an explicit store_id is required.",
    )


def _parse_cursor(value: str | None) -> int | None:
    """Parse Last-Event-ID into a positive integer stream_seq, or None if absent.

    Raises ProblemError(410, sse_cursor_expired) for any invalid or out-of-range format.
    """
    if value is None:
        return None
    if not _CURSOR_RE.match(value):
        raise _cursor_expired(
            "Invalid Last-Event-ID cursor: must be a positive integer stream_seq."
        )
    if len(value) > len(_MAX_STREAM_SEQ_STR) or (
        len(value) == len(_MAX_STREAM_SEQ_STR) and value > _MAX_STREAM_SEQ_STR
    ):
        raise _cursor_expired(
            "Last-Event-ID cursor is outside the supported stream sequence range."
        )
    return int(value)


def _format_utc(value: datetime) -> str:
    """Format an aware datetime as UTC RFC 3339 with a trailing Z."""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _uuid_str(value: UUID | None) -> str | None:
    return str(value) if value is not None else None


def _json_compact(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), default=_json_default)


def _json_default(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return _format_utc(obj)
    if isinstance(obj, UUID):
        return str(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _latest_seq(factory: sessionmaker[Session], store_id: UUID | None) -> int:
    session = factory()
    try:
        repo = SqlAlchemyEventRepository(session)
        return repo.latest_seq(store_id=store_id)
    finally:
        session.close()


def _load_cursor_event(
    factory: sessionmaker[Session], store_id: UUID | None, cursor_seq: int
) -> EventEnvelope | None:
    """Return the envelope for cursor_seq if it exists in scope, else None."""
    session = factory()
    try:
        repo = SqlAlchemyEventRepository(session)
        rows = repo.replay_since(
            after_seq=cursor_seq - 1, store_id=store_id, limit=CURSOR_VALIDATION_LIMIT
        )
        if not rows or rows[0][0] != cursor_seq:
            return None
        return rows[0][1]
    finally:
        session.close()


def _poll_events(
    factory: sessionmaker[Session], store_id: UUID | None, after_seq: int
) -> list[tuple[int, EventEnvelope]]:
    """Drain all pages of events strictly after after_seq in the effective scope."""
    session = factory()
    try:
        repo = SqlAlchemyEventRepository(session)
        collected: list[tuple[int, EventEnvelope]] = []
        current_after = after_seq
        while True:
            rows = repo.replay_since(
                after_seq=current_after, store_id=store_id, limit=REPLAY_PAGE_LIMIT
            )
            if not rows:
                break
            collected.extend(rows)
            current_after = rows[-1][0]
            if len(rows) < REPLAY_PAGE_LIMIT:
                break
        return collected
    finally:
        session.close()


def _map_event_to_sse(envelope: EventEnvelope) -> dict[str, Any] | None:
    """Map a persisted domain event to an SSEEventData dict, or None to skip.

    Returns None for unmapped/skipped event types (e.g. scenario.completed). The
    caller must still advance the internal cursor past the returned stream_seq.
    """
    event_type = envelope.event_type
    payload = envelope.parse_payload()
    occurred_at = envelope.occurred_at

    if event_type == EventType.PLAN_PUBLISHED:
        return {
            "schema_version": 1,
            "event_type": "plan.published",
            "occurred_at": _format_utc(occurred_at),
            "store_id": _uuid_str(getattr(payload, "store_id", None)),
            "resource_id": _uuid_str(getattr(payload, "plan_id", None)),
            "plan_version": getattr(payload, "version", None),
            "job_id": None,
        }

    if event_type == EventType.PLAN_REPLAN_REQUESTED:
        expected = getattr(payload, "expected_plan_version", None)
        plan_version = expected if isinstance(expected, int) and expected > 0 else None
        job_id = getattr(payload, "job_id", None)
        return {
            "schema_version": 1,
            "event_type": "plan.replan_requested",
            "occurred_at": _format_utc(occurred_at),
            "store_id": _uuid_str(getattr(payload, "store_id", None)),
            "resource_id": _uuid_str(job_id),
            "plan_version": plan_version,
            "job_id": _uuid_str(job_id),
        }

    if event_type == EventType.PLAN_APPLY_CONFIRMED:
        expected = getattr(payload, "expected_plan_version", None)
        plan_version = expected if isinstance(expected, int) and expected > 0 else None
        job_id = getattr(payload, "job_id", None)
        return {
            "schema_version": 1,
            "event_type": "plan.apply_confirmed",
            "occurred_at": _format_utc(occurred_at),
            "store_id": _uuid_str(getattr(payload, "store_id", None)),
            "resource_id": _uuid_str(job_id),
            "plan_version": plan_version,
            "job_id": _uuid_str(job_id),
        }

    if event_type.value.startswith("order."):
        return {
            "schema_version": 1,
            "event_type": event_type.value,
            "occurred_at": _format_utc(occurred_at),
            "store_id": _uuid_str(getattr(payload, "store_id", None)),
            "resource_id": _uuid_str(getattr(payload, "order_id", None) or envelope.aggregate_id),
            "plan_version": None,
            "job_id": None,
        }

    if event_type.value.startswith("rider."):
        return {
            "schema_version": 1,
            "event_type": event_type.value,
            "occurred_at": _format_utc(occurred_at),
            "store_id": _uuid_str(getattr(payload, "store_id", None)),
            "resource_id": _uuid_str(getattr(payload, "rider_id", None) or envelope.aggregate_id),
            "plan_version": None,
            "job_id": None,
        }

    # scenario.completed has no canonical SSE stream name yet: skip it but still
    # advance the cursor. kpi.updated has no persisted producer: do not fabricate.
    return None


def _sse_frame(seq: int, event_name: str, data: dict[str, Any]) -> str:
    return f"id: {seq}\nevent: {event_name}\ndata: {_json_compact(data)}\n\n"


def _heartbeat_frame(clock: Clock) -> str:
    data = {
        "schema_version": 1,
        "event_type": "heartbeat",
        "occurred_at": _format_utc(clock.now_utc()),
    }
    return f"event: heartbeat\ndata: {_json_compact(data)}\n\n"


async def _event_stream(
    request: Request,
    factory: sessionmaker[Session],
    store_id: UUID | None,
    start_seq: int | None,
    clock: Clock,
) -> Any:
    last_seq = (
        start_seq
        if start_seq is not None
        else await run_in_threadpool(_latest_seq, factory, store_id)
    )
    last_heartbeat = asyncio.get_event_loop().time()

    try:
        while True:
            if await request.is_disconnected():
                return

            events = await run_in_threadpool(_poll_events, factory, store_id, last_seq)
            for seq, envelope in events:
                last_seq = seq
                data = _map_event_to_sse(envelope)
                if data is not None:
                    event_name = _sse_event_name(envelope.event_type)
                    yield _sse_frame(seq, event_name, data)

            now = asyncio.get_event_loop().time()
            if now - last_heartbeat >= HEARTBEAT_INTERVAL_S:
                last_heartbeat = now
                yield _heartbeat_frame(clock)

            await asyncio.sleep(POLL_INTERVAL_S)
    except asyncio.CancelledError:
        # Client disconnected: exit quietly without a noisy traceback.
        return


def _sse_event_name(event_type: EventType) -> str:
    if event_type == EventType.PLAN_PUBLISHED:
        return "plan.published"
    if event_type in (EventType.PLAN_REPLAN_REQUESTED, EventType.PLAN_APPLY_CONFIRMED):
        return "job.updated"
    if event_type.value.startswith("order."):
        return "order.updated"
    if event_type.value.startswith("rider."):
        return "rider.updated"
    # scenario.completed and any unmapped types are skipped upstream.
    return event_type.value


@router.get(
    "/api/v1/stream",
    operation_id="streamEvents",
    summary="Resumable Server-Sent Events stream (24h replay window)",
)
async def stream_events(
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    clock: Annotated[Clock, Depends(get_clock)],
    store_id: Annotated[UUID | None, Query()] = None,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        raise RuntimeError("Database session factory is not configured")
    factory = cast(sessionmaker[Session], session_factory)

    # Scope and cursor validation happen before the streaming response so errors
    # are ordinary JSON problem responses, not error text inside an SSE stream.
    effective_store_id = _resolve_store_scope(principal, store_id)

    start_seq: int | None = None
    cursor_seq = _parse_cursor(last_event_id)
    if cursor_seq is not None:
        cursor_event = await run_in_threadpool(
            _load_cursor_event, factory, effective_store_id, cursor_seq
        )
        if cursor_event is None:
            raise ProblemError(
                status=410,
                code="sse_cursor_expired",
                title="Gone",
                detail=(
                    f"Last-Event-ID {cursor_seq} is unknown, out of range, or not "
                    "visible in this store scope."
                ),
            )
        cutoff = clock.now_utc() - timedelta(hours=24)
        if cursor_event.received_at < cutoff:
            raise ProblemError(
                status=410,
                code="sse_cursor_expired",
                title="Gone",
                detail="Last-Event-ID cursor is beyond the 24-hour replay window.",
            )
        start_seq = cursor_seq

    return StreamingResponse(
        _event_stream(request, factory, effective_store_id, start_seq, clock),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
