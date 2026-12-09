from __future__ import annotations

from datetime import UTC, datetime, time
from uuid import UUID, uuid4

import pytest
from dispatchiq_persistence.models import EventRow, RiderRow, StoreRow
from geoalchemy2.elements import WKTElement
from sqlalchemy import Float, Integer, func, select, type_coerce
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def _store(session: Session, store_id: UUID | None = None) -> StoreRow:
    row = StoreRow(
        id=store_id or uuid4(),
        name="Synthetic test store",
        location=WKTElement("POINT(31.2357 30.0444)", srid=4326),
        opens_at_local=time(8),
        closes_at_local=time(23),
        prep_time_s=300,
        created_at=datetime(2026, 12, 9, 10, tzinfo=UTC),
    )
    session.add(row)
    session.flush()
    return row


def test_geometry_and_utc_timestamp_round_trip(database_engine: Engine) -> None:
    store_id = uuid4()
    expected_time = datetime(2026, 12, 9, 10, 15, tzinfo=UTC)
    with Session(database_engine) as session, session.begin():
        row = _store(session, store_id)
        row.created_at = expected_time
        session.flush()
        srid, longitude, latitude, created_at = session.execute(
            select(
                type_coerce(func.ST_SRID(StoreRow.location), Integer),
                type_coerce(func.ST_X(StoreRow.location), Float),
                type_coerce(func.ST_Y(StoreRow.location), Float),
                StoreRow.created_at,
            ).where(StoreRow.id == store_id)
        ).one()

    assert srid == 4326
    assert longitude == pytest.approx(31.2357)
    assert latitude == pytest.approx(30.0444)
    assert created_at == expected_time
    assert created_at.tzinfo is not None
    offset = created_at.utcoffset()
    assert offset is not None and offset.total_seconds() == 0


def test_primary_key_duplicate_is_rejected(database_engine: Engine) -> None:
    store_id = uuid4()
    with Session(database_engine) as session, pytest.raises(IntegrityError), session.begin():
        _store(session, store_id)
        _store(session, store_id)


def test_foreign_key_and_capacity_constraints_are_enforced(database_engine: Engine) -> None:
    with Session(database_engine) as session:
        with pytest.raises(IntegrityError), session.begin():
            session.add(
                RiderRow(
                    id=uuid4(),
                    store_id=uuid4(),
                    vehicle_type="scooter",
                    max_orders=2,
                    max_weight_g=10_000,
                    shift_start=datetime(2026, 12, 9, 8, tzinfo=UTC),
                    shift_end=datetime(2026, 12, 9, 16, tzinfo=UTC),
                    status="available",
                    current_location=WKTElement("POINT(31.2 30.0)", srid=4326),
                )
            )

        with pytest.raises(IntegrityError), session.begin():
            store = _store(session)
            session.add(
                RiderRow(
                    id=uuid4(),
                    store_id=store.id,
                    vehicle_type="scooter",
                    max_orders=0,
                    max_weight_g=10_000,
                    shift_start=datetime(2026, 12, 9, 8, tzinfo=UTC),
                    shift_end=datetime(2026, 12, 9, 16, tzinfo=UTC),
                    status="available",
                    current_location=WKTElement("POINT(31.2 30.0)", srid=4326),
                )
            )


def test_event_idempotency_key_is_unique_per_event_type(database_engine: Engine) -> None:
    store_id = uuid4()
    event_type = "order.created"
    with Session(database_engine) as session, session.begin():
        _store(session, store_id)
        session.add(
            EventRow(
                event_id=uuid4(),
                schema_version=1,
                event_type=event_type,
                aggregate_type="order",
                aggregate_id=uuid4(),
                aggregate_version=1,
                store_id=store_id,
                occurred_at=datetime(2026, 12, 9, 10, tzinfo=UTC),
                idempotency_key="same-operation",
                actor_json={"type": "system", "id": "test"},
                payload={"synthetic": True},
            )
        )

    with Session(database_engine) as session, pytest.raises(IntegrityError), session.begin():
        session.add(
            EventRow(
                event_id=uuid4(),
                schema_version=1,
                event_type=event_type,
                aggregate_type="order",
                aggregate_id=uuid4(),
                aggregate_version=1,
                store_id=store_id,
                occurred_at=datetime(2026, 12, 9, 10, 1, tzinfo=UTC),
                idempotency_key="same-operation",
                actor_json={"type": "system", "id": "test"},
                payload={"synthetic": True},
            )
        )
