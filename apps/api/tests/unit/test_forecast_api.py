"""Contract tests for M05 GET /api/v1/forecast freshness, persistence, and RBAC."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from dispatchiq_api.auth import JWTConfig, issue_access_token
from dispatchiq_api.dependencies import get_forecast_service
from dispatchiq_api.main import create_app
from dispatchiq_api.services.forecast import ForecastService
from dispatchiq_api.settings import APISettings
from dispatchiq_core.geo import H3_RESOLUTION, point_to_h3
from dispatchiq_core.models import Forecast, FreshnessStatus, Principal, UserRole
from dispatchiq_persistence.models import ForecastRow
from dispatchiq_persistence.repositories.forecasts import (
    SqlAlchemyForecastRepository,
    SqlAlchemyForecastUnitOfWork,
)
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

T0 = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
JWT_SECRET = "m05-test-signing-secret-at-least-32-chars"
STORE_A = UUID("00000000-0000-4000-8000-0000000000a1")
STORE_B = UUID("00000000-0000-4000-8000-0000000000b2")
ZONE_A = point_to_h3(30.0444, 31.2357, resolution=H3_RESOLUTION)


class _MutableClock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def now_utc(self) -> datetime:
        return self.now


def _token(role: UserRole, store_ids: frozenset[UUID] | None = None) -> str:
    principal = Principal(
        actor_id="forecast-user",
        roles=frozenset({role}),
        store_ids=store_ids,
        expires_at=T0 + timedelta(hours=1),
    )
    return issue_access_token(principal, config=JWTConfig(secret=JWT_SECRET), now=T0)


def test_forecast_persistence_and_api_fresh_stale_missing_and_fallback_states() -> None:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    ForecastRow.__table__.create(bind=engine)  # type: ignore[attr-defined]
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    clock = _MutableClock(T0)

    try:
        settings = APISettings(
            app_env="test",
            database_url="postgresql+psycopg://dispatchiq@127.0.0.1:55432/dispatchiq_test",
            jwt_secret=JWT_SECRET,
        )
        app = create_app(settings=settings, clock=clock)
        forecast_service = ForecastService(
            unit_of_work_factory=lambda: SqlAlchemyForecastUnitOfWork(session_factory),
            clock=clock,
            stale_after_s=1800,
        )
        app.dependency_overrides[get_forecast_service] = lambda: forecast_service
        client = TestClient(app)

        # Unauthenticated -> 401
        assert client.get("/api/v1/forecast").status_code == 401

        viewer_hdr = {"Authorization": f"Bearer {_token(UserRole.VIEWER)}"}
        scoped_hdr = {
            "Authorization": f"Bearer {_token(UserRole.DISPATCHER, frozenset({STORE_A}))}"
        }

        # Out-of-scope store -> 403
        assert (
            client.get(f"/api/v1/forecast?store_id={STORE_B}", headers=scoped_hdr).status_code
            == 403
        )

        # Empty table -> explicit MISSING status, never fabricated zero buckets.
        missing_resp = client.get(f"/api/v1/forecast?zone_id={ZONE_A}", headers=viewer_hdr)
        assert missing_resp.status_code == 200
        assert missing_resp.json() == {
            "model_version": None,
            "generated_at": None,
            "freshness_status": "missing",
            "buckets": [],
        }

        # Persist fresh forecast buckets (and verify upsert idempotency).
        bucket = Forecast(
            zone_id=ZONE_A,
            h3_resolution=H3_RESOLUTION,
            bucket_start=T0 + timedelta(minutes=15),
            horizon_minutes=60,
            yhat=4.5,
            yhat_lower=2.0,
            yhat_upper=7.0,
            model_version="v1-abc123456789",
            generated_at=T0 - timedelta(minutes=5),
            freshness_status=FreshnessStatus.FRESH,
        )
        with Session(engine) as session:
            repo = SqlAlchemyForecastRepository(session)
            assert repo.upsert_many([bucket], store_id=STORE_A) == 1
            assert repo.upsert_many([bucket], store_id=STORE_A) == 1
            session.commit()

        fresh_resp = client.get(
            f"/api/v1/forecast?zone_id={ZONE_A}&store_id={STORE_A}&horizon_minutes=60",
            headers=viewer_hdr,
        )
        assert fresh_resp.status_code == 200
        fresh_body = fresh_resp.json()
        assert fresh_body["freshness_status"] == "fresh"
        assert fresh_body["model_version"] == "v1-abc123456789"
        assert len(fresh_body["buckets"]) == 1
        assert fresh_body["buckets"][0]["yhat"] == 4.5

        # Advance clock past stale_after_s (1800s) -> explicitly reported as STALE.
        clock.now = T0 + timedelta(minutes=40)
        stale_resp = client.get(f"/api/v1/forecast?zone_id={ZONE_A}", headers=viewer_hdr)
        assert stale_resp.status_code == 200
        assert stale_resp.json()["freshness_status"] == "stale"

        # Baseline fallback status propagates explicitly.
        clock.now = T0
        fallback_bucket = bucket.model_copy(
            update={
                "model_version": "seasonal_naive_v1",
                "generated_at": T0,
                "freshness_status": FreshnessStatus.BASELINE_FALLBACK,
            }
        )
        with Session(engine) as session:
            SqlAlchemyForecastRepository(session).upsert_many([fallback_bucket], store_id=STORE_A)
            session.commit()

        fb_resp = client.get(f"/api/v1/forecast?zone_id={ZONE_A}", headers=viewer_hdr)
        assert fb_resp.status_code == 200
        assert fb_resp.json()["freshness_status"] == "baseline_fallback"
    finally:
        engine.dispose()
