"""SQLAlchemy immutable plan repository and dispatch unit of work."""

from __future__ import annotations

from datetime import UTC
from types import TracebackType
from typing import Self
from uuid import UUID, uuid4

from dispatchiq_core.errors import (
    DomainValidationError,
    IdempotencyConflict,
    StaleVersion,
    UnknownEntity,
)
from dispatchiq_core.models import (
    Assignment,
    AssignmentExplanation,
    DegradedReason,
    ObjectiveBreakdown,
    Plan,
    PlanStatus,
    TriggerType,
    UnassignedOrderReason,
)
from dispatchiq_core.ports import Clock
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from dispatchiq_persistence.models import (
    AssignmentRow,
    PlanRow,
    StoreRow,
)
from dispatchiq_persistence.repositories.events import SqlAlchemyEventRepository
from dispatchiq_persistence.repositories.jobs import SqlAlchemyJobRepository
from dispatchiq_persistence.repositories.kpis import SqlAlchemyKPIRepository
from dispatchiq_persistence.repositories.orders import (
    SqlAlchemyIdempotencyRepository,
    SqlAlchemyOrderRepository,
)
from dispatchiq_persistence.repositories.riders import SqlAlchemyRiderRepository
from dispatchiq_persistence.unit_of_work import SqlAlchemyUnitOfWork


def _plan_from_rows(row: PlanRow, assignment_rows: list[AssignmentRow]) -> Plan:
    assignments = tuple(
        Assignment(
            plan_id=assignment.plan_id,
            plan_version=assignment.plan_version,
            order_id=assignment.order_id,
            rider_id=assignment.rider_id,
            sequence=assignment.sequence,
            planned_pickup_at=assignment.planned_pickup_at.astimezone(UTC),
            planned_delivery_at=assignment.planned_delivery_at.astimezone(UTC),
            explanation=AssignmentExplanation.model_validate(assignment.explanation_json),
        )
        for assignment in assignment_rows
    )
    unassigned = tuple(
        UnassignedOrderReason.model_validate(item) for item in (row.unassigned_json or [])
    )
    objective = (
        ObjectiveBreakdown.model_validate(row.objective_json)
        if row.objective_json is not None
        else None
    )
    return Plan(
        id=row.id,
        store_id=row.store_id,
        version=row.version,
        created_at=row.created_at.astimezone(UTC),
        trigger=TriggerType(row.trigger),
        status=PlanStatus(row.status),
        solver_name=row.solver_name,
        solver_time_ms=row.solver_time_ms,
        objective=objective,
        degraded_reason=(
            DegradedReason(row.degraded_reason) if row.degraded_reason is not None else None
        ),
        input_event_watermark=row.input_event_watermark,
        assignments=assignments,
        unassigned_orders=unassigned,
    )


class SqlAlchemyPlanRepository:
    """Persistence adapter for immutable, monotonically versioned plans."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def _load_plan(self, row: PlanRow) -> Plan:
        assignment_rows = list(
            self._session.execute(
                select(AssignmentRow)
                .where(AssignmentRow.plan_id == row.id)
                .order_by(
                    AssignmentRow.rider_id.asc(),
                    AssignmentRow.sequence.asc(),
                    AssignmentRow.order_id.asc(),
                )
            )
            .scalars()
            .all()
        )
        return _plan_from_rows(row, assignment_rows)

    def get_current(self, store_id: UUID | None = None) -> Plan | None:
        statement = select(PlanRow).where(PlanRow.is_current.is_(True))
        if store_id is not None:
            statement = statement.where(PlanRow.store_id == store_id)
        row = self._session.execute(
            statement.order_by(
                PlanRow.created_at.desc(),
                PlanRow.version.desc(),
                PlanRow.id.desc(),
            ).limit(1)
        ).scalar_one_or_none()
        if row is None:
            return None
        return self._load_plan(row)

    def get_by_version(self, store_id: UUID, version: int) -> Plan | None:
        if isinstance(version, bool) or not isinstance(version, int) or version <= 0:
            raise DomainValidationError(
                "Plan version must be a positive integer",
                details={"version": version},
            )
        row = self._session.execute(
            select(PlanRow).where(
                PlanRow.store_id == store_id,
                PlanRow.version == version,
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        return self._load_plan(row)

    def publish_next(self, plan: Plan, *, expected_version: int) -> Plan:
        if (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 0
        ):
            raise DomainValidationError(
                "expected_version must be a non-negative integer",
                details={"expected_version": expected_version},
            )
        if plan.version != expected_version + 1:
            raise DomainValidationError(
                "plan.version must equal expected_version + 1",
                details={
                    "plan_version": plan.version,
                    "expected_version": expected_version,
                },
            )

        # Serialize plan publication per store by locking the store row.
        store_row = self._session.execute(
            select(StoreRow).where(StoreRow.id == plan.store_id).with_for_update()
        ).scalar_one_or_none()
        if store_row is None:
            raise UnknownEntity(
                f"Store {plan.store_id} does not exist",
                code="unknown_store",
                details={"store_id": str(plan.store_id)},
            )

        plan_rows = list(
            self._session.execute(
                select(PlanRow)
                .where(PlanRow.store_id == plan.store_id)
                .order_by(PlanRow.version.desc())
                .with_for_update()
            )
            .scalars()
            .all()
        )
        current_version = plan_rows[0].version if plan_rows else 0
        if current_version != expected_version:
            raise StaleVersion(
                "Current plan version changed before publication",
                details={
                    "expected_version": expected_version,
                    "current_version": current_version,
                    "store_id": str(plan.store_id),
                },
            )
        if self._session.get(PlanRow, plan.id) is not None:
            raise IdempotencyConflict(
                f"Plan {plan.id} already exists",
                details={"plan_id": str(plan.id)},
            )

        for row in plan_rows:
            if row.is_current:
                row.is_current = False
        self._session.flush()

        new_row = PlanRow(
            id=plan.id,
            store_id=plan.store_id,
            version=plan.version,
            created_at=plan.created_at.astimezone(UTC),
            trigger=plan.trigger.value,
            status=plan.status.value,
            solver_name=plan.solver_name,
            solver_time_ms=plan.solver_time_ms,
            objective_json=(
                plan.objective.model_dump(mode="json") if plan.objective is not None else None
            ),
            degraded_reason=(
                plan.degraded_reason.value if plan.degraded_reason is not None else None
            ),
            input_event_watermark=plan.input_event_watermark,
            unassigned_json=[item.model_dump(mode="json") for item in plan.unassigned_orders],
            is_current=True,
        )
        self._session.add(new_row)
        self._session.flush()

        assignment_rows = [
            AssignmentRow(
                id=uuid4(),
                plan_id=plan.id,
                plan_version=plan.version,
                order_id=assignment.order_id,
                rider_id=assignment.rider_id,
                sequence=assignment.sequence,
                planned_pickup_at=assignment.planned_pickup_at.astimezone(UTC),
                planned_delivery_at=assignment.planned_delivery_at.astimezone(UTC),
                explanation_json=assignment.explanation.model_dump(mode="json"),
            )
            for assignment in plan.assignments
        ]
        if assignment_rows:
            self._session.add_all(assignment_rows)
            self._session.flush()
        return self._load_plan(new_row)


class SqlAlchemyDispatchUnitOfWork:
    """Transaction boundary for dispatch plan, job, rider, event, and KPI adapters."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        clock: Clock | None = None,
    ) -> None:
        self._uow = SqlAlchemyUnitOfWork(session_factory)
        self._clock = clock

    @property
    def orders(self) -> SqlAlchemyOrderRepository:
        return SqlAlchemyOrderRepository(self._uow.session)

    @property
    def riders(self) -> SqlAlchemyRiderRepository:
        return SqlAlchemyRiderRepository(self._uow.session)

    @property
    def plans(self) -> SqlAlchemyPlanRepository:
        return SqlAlchemyPlanRepository(self._uow.session)

    @property
    def jobs(self) -> SqlAlchemyJobRepository:
        return SqlAlchemyJobRepository(self._uow.session, clock=self._clock)

    @property
    def events(self) -> SqlAlchemyEventRepository:
        return SqlAlchemyEventRepository(self._uow.session)

    @property
    def idempotency(self) -> SqlAlchemyIdempotencyRepository:
        return SqlAlchemyIdempotencyRepository(self._uow.session)

    @property
    def kpis(self) -> SqlAlchemyKPIRepository:
        return SqlAlchemyKPIRepository(self._uow.session)

    def __enter__(self) -> Self:
        self._uow.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._uow.__exit__(exc_type, exc_value, traceback)

    def commit(self) -> None:
        self._uow.commit()

    def rollback(self) -> None:
        self._uow.rollback()


__all__ = [
    "SqlAlchemyDispatchUnitOfWork",
    "SqlAlchemyPlanRepository",
]
