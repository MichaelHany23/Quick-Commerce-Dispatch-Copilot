"""Transactional SQLAlchemy unit of work for T10 operational and audit routes."""

from __future__ import annotations

from types import TracebackType

from sqlalchemy.orm import Session, sessionmaker

from dispatchiq_persistence.repositories.audit import SqlAlchemyAuditRepository
from dispatchiq_persistence.repositories.events import SqlAlchemyEventRepository
from dispatchiq_persistence.repositories.orders import SqlAlchemyOrderRepository
from dispatchiq_persistence.repositories.plans import SqlAlchemyPlanRepository
from dispatchiq_persistence.repositories.riders import SqlAlchemyRiderRepository


class SqlAlchemyOperationsUnitOfWork:
    """Per-request transactional unit of work combining orders, riders, plans, events, and audit."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._session: Session | None = None
        self._orders: SqlAlchemyOrderRepository | None = None
        self._riders: SqlAlchemyRiderRepository | None = None
        self._plans: SqlAlchemyPlanRepository | None = None
        self._events: SqlAlchemyEventRepository | None = None
        self._audit: SqlAlchemyAuditRepository | None = None

    @property
    def orders(self) -> SqlAlchemyOrderRepository:
        if self._orders is None:
            raise RuntimeError("Unit of work is not active")
        return self._orders

    @property
    def riders(self) -> SqlAlchemyRiderRepository:
        if self._riders is None:
            raise RuntimeError("Unit of work is not active")
        return self._riders

    @property
    def plans(self) -> SqlAlchemyPlanRepository:
        if self._plans is None:
            raise RuntimeError("Unit of work is not active")
        return self._plans

    @property
    def events(self) -> SqlAlchemyEventRepository:
        if self._events is None:
            raise RuntimeError("Unit of work is not active")
        return self._events

    @property
    def audit(self) -> SqlAlchemyAuditRepository:
        if self._audit is None:
            raise RuntimeError("Unit of work is not active")
        return self._audit

    def __enter__(self) -> SqlAlchemyOperationsUnitOfWork:
        session = self._session_factory()
        self._session = session
        self._orders = SqlAlchemyOrderRepository(session)
        self._riders = SqlAlchemyRiderRepository(session)
        self._plans = SqlAlchemyPlanRepository(session)
        self._events = SqlAlchemyEventRepository(session)
        self._audit = SqlAlchemyAuditRepository(session)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_value, traceback
        session = self._session
        self._session = None
        if session is None:
            return
        try:
            if exc_type is None:
                session.commit()
            else:
                session.rollback()
        finally:
            session.close()

    def commit(self) -> None:
        if self._session is not None:
            self._session.commit()

    def rollback(self) -> None:
        if self._session is not None:
            self._session.rollback()


__all__ = ["SqlAlchemyOperationsUnitOfWork"]
