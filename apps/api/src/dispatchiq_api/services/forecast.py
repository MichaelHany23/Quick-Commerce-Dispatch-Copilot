"""Application service for persisted forecast interval retrieval and freshness checks (M05)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Protocol
from uuid import UUID

from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.geo import H3_RESOLUTION, validate_h3_resolution
from dispatchiq_core.models import Forecast, FreshnessStatus, Principal
from dispatchiq_core.ports import Clock

from dispatchiq_api.auth import require_store_access
from dispatchiq_api.schemas import ForecastBucketDTO, ForecastResponse

DEFAULT_FORECAST_STALE_AFTER_S = 3600


class ForecastRepositoryPort(Protocol):
    """Read port for persisted zone demand forecast buckets."""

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
    ) -> list[Forecast]: ...


class ForecastUnitOfWork(Protocol):
    """Transactional read boundary for forecast queries."""

    @property
    def forecasts(self) -> ForecastRepositoryPort: ...

    def __enter__(self) -> ForecastUnitOfWork: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...


ForecastUnitOfWorkFactory = Callable[[], ForecastUnitOfWork]


class ForecastService:
    """Serve zone/store demand forecast intervals with explicit freshness status."""

    def __init__(
        self,
        *,
        unit_of_work_factory: ForecastUnitOfWorkFactory,
        clock: Clock,
        stale_after_s: int = DEFAULT_FORECAST_STALE_AFTER_S,
    ) -> None:
        if isinstance(stale_after_s, bool) or stale_after_s <= 0:
            raise DomainValidationError("stale_after_s must be a positive integer")
        self._uow_factory = unit_of_work_factory
        self._clock = clock
        self._stale_after_s = stale_after_s

    def get_forecast(
        self,
        *,
        principal: Principal,
        zone_id: str | None = None,
        store_id: UUID | None = None,
        start_utc: datetime | None = None,
        horizon_minutes: int | None = None,
    ) -> ForecastResponse:
        require_store_access(principal, store_id)
        if zone_id is not None:
            validate_h3_resolution(zone_id, expected_resolution=H3_RESOLUTION)
        if horizon_minutes is not None and (horizon_minutes <= 0 or horizon_minutes % 15 != 0):
            raise DomainValidationError("horizon_minutes must be a positive multiple of 15")

        end_utc: datetime | None = None
        if start_utc is not None:
            if start_utc.tzinfo is None or start_utc.utcoffset() is None:
                raise DomainValidationError("start_utc must be timezone-aware UTC")
            start_utc = start_utc.astimezone(UTC)
            if horizon_minutes is not None:
                end_utc = start_utc + timedelta(minutes=horizon_minutes)

        with self._uow_factory() as uow:
            buckets = uow.forecasts.list_buckets(
                zone_id=zone_id,
                store_id=store_id,
                start_utc=start_utc,
                end_utc=end_utc,
                horizon_minutes=horizon_minutes,
            )

        if not buckets:
            return ForecastResponse(
                model_version=None,
                generated_at=None,
                freshness_status=FreshnessStatus.MISSING,
                buckets=[],
            )

        latest = max(buckets, key=lambda b: b.generated_at)
        now_utc = self._clock.now_utc().astimezone(UTC)
        age_s = (now_utc - latest.generated_at.astimezone(UTC)).total_seconds()

        if any(b.freshness_status is FreshnessStatus.BASELINE_FALLBACK for b in buckets):
            freshness = FreshnessStatus.BASELINE_FALLBACK
        elif age_s > self._stale_after_s or any(
            b.freshness_status is FreshnessStatus.STALE for b in buckets
        ):
            freshness = FreshnessStatus.STALE
        else:
            freshness = FreshnessStatus.FRESH

        return ForecastResponse(
            model_version=latest.model_version,
            generated_at=latest.generated_at,
            freshness_status=freshness,
            buckets=[ForecastBucketDTO.from_domain(b) for b in buckets],
        )


__all__ = [
    "DEFAULT_FORECAST_STALE_AFTER_S",
    "ForecastRepositoryPort",
    "ForecastService",
    "ForecastUnitOfWork",
    "ForecastUnitOfWorkFactory",
]
