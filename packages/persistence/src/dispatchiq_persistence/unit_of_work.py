"""SQLAlchemy session transaction boundary for application services."""

from __future__ import annotations

from types import TracebackType
from typing import Self

from sqlalchemy.orm import Session, sessionmaker


class SqlAlchemyUnitOfWork:
    """Own one session and commit or roll back it at the context boundary."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._session: Session | None = None

    @property
    def session(self) -> Session:
        """Return the active session, rejecting access outside the context."""
        if self._session is None:
            raise RuntimeError("Unit of work is not active")
        return self._session

    def __enter__(self) -> Self:
        if self._session is not None:
            raise RuntimeError("Unit of work is already active")
        self._session = self._session_factory()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        session = self.session
        try:
            if exc_type is not None:
                session.rollback()
            else:
                try:
                    session.commit()
                except BaseException:
                    session.rollback()
                    raise
        finally:
            session.close()
            self._session = None

    def commit(self) -> None:
        """Commit the active transaction."""
        self.session.commit()

    def rollback(self) -> None:
        """Roll back the active transaction."""
        self.session.rollback()


__all__ = ["SqlAlchemyUnitOfWork"]
