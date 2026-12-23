"""SQLAlchemy repository and unit of work for persisted demand forecast intervals (M05)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from types import TracebackType
from uuid import UUID, uuid4

from dispatchiq_core.models import Forecast, FreshnessStatus
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from dispatchiq_persistence.models import ForecastRow


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _forecast_from_row(row: ForecastRow) -> Forecast:
    is_baseline = row.model_version.startswith(("seasonal_naive", "baseline"))
    return Forecast(
        zone_id=row.zone_id,
        h3_resolution=int(row.h3_resolution),
        bucket_start=_to_utc(row.bucket_start),
        horizon_minutes=int(row.horizon_minutes),
        yhat=float(row.yhat),
        yhat_lower=float(row.yhat_lower) if row.yhat_lower is not None else None,
        yhat_upper=float(row.yhat_upper) if row.yhat_upper is not None else None,
        model_version=row.model_version,
        generated_at=_to_utc(row.generated_at),
        freshness_status=(
            FreshnessStatus.BASELINE_FALLBACK if is_baseline else FreshnessStatus.FRESH
        ),
    )


class SqlAlchemyForecastRepository:
    """Idempotent persistence and query adapter for ``forecasts``."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert_many(
        self,
        forecasts: Sequence[Forecast],
        *,
        store_id: UUID | None = None,
    ) -> int:
        """Persist or update forecast buckets keyed by (zone, bucket, horizon, model_version)."""
        count = 0
        for item in forecasts:
            bucket_utc = _to_utc(item.bucket_start)
            generated_utc = _to_utc(item.generated_at)
            existing = self._session.scalar(
                select(ForecastRow).where(
                    ForecastRow.zone_id == item.zone_id,
                    ForecastRow.bucket_start == bucket_utc,
                    ForecastRow.horizon_minutes == item.horizon_minutes,
                    ForecastRow.model_version == item.model_version,
                )
            )
            if existing is not None:
                existing.store_id = store_id
                existing.yhat = float(item.yhat)
                existing.yhat_lower = (
                    float(item.yhat_lower) if item.yhat_lower is not None else None
                )
                existing.yhat_upper = (
                    float(item.yhat_upper) if item.yhat_upper is not None else None
                )
                existing.generated_at = generated_utc
            else:
                self._session.add(
                    ForecastRow(
                        id=uuid4(),
                        store_id=store_id,
                        zone_id=item.zone_id,
                        h3_resolution=item.h3_resolution,
                        bucket_start=bucket_utc,
                        horizon_minutes=item.horizon_minutes,
                        yhat=float(item.yhat),
                        yhat_lower=float(item.yhat_lower) if item.yhat_lower is not None else None,
                        yhat_upper=float(item.yhat_upper) if item.yhat_upper is not None else None,
                        model_version=item.model_version,
                        generated_at=generated_utc,
                    )
                )
            count += 1
        self._session.flush()
        return count

    def list_buckets(
        self,
        *,
        zone_id: str | None = None,
        store_id: UUID | None = None,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        horizon_minutes: int | None = None,
        model_version: str | None = None,
        limit: int = 500,
    ) -> list[Forecast]:
        """Query persisted forecast intervals ordered by (bucket_start, zone_id, horizon)."""
        stmt = select(ForecastRow)
        if zone_id is not None:
            stmt = stmt.where(ForecastRow.zone_id == zone_id)
        if store_id is not None:
            stmt = stmt.where(ForecastRow.store_id == store_id)
        if start_utc is not None:
            stmt = stmt.where(ForecastRow.bucket_start >= _to_utc(start_utc))
        if end_utc is not None:
            stmt = stmt.where(ForecastRow.bucket_start < _to_utc(end_utc))
        if horizon_minutes is not None:
            stmt = stmt.where(ForecastRow.horizon_minutes == horizon_minutes)
        if model_version is not None:
            stmt = stmt.where(ForecastRow.model_version == model_version)

        stmt = stmt.order_by(
            ForecastRow.bucket_start.asc(),
            ForecastRow.zone_id.asc(),
            ForecastRow.horizon_minutes.asc(),
        ).limit(limit)
        rows = list(self._session.execute(stmt).scalars().all())
        return [_forecast_from_row(row) for row in rows]


class SqlAlchemyForecastUnitOfWork:
    """Per-request unit of work exposing ``forecasts``."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._session: Session | None = None
        self._forecasts: SqlAlchemyForecastRepository | None = None

    @property
    def forecasts(self) -> SqlAlchemyForecastRepository:
        if self._forecasts is None:
            raise RuntimeError("Forecast unit of work is not active")
        return self._forecasts

    def __enter__(self) -> SqlAlchemyForecastUnitOfWork:
        session = self._session_factory()
        self._session = session
        self._forecasts = SqlAlchemyForecastRepository(session)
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


__all__ = ["SqlAlchemyForecastRepository", "SqlAlchemyForecastUnitOfWork"]
