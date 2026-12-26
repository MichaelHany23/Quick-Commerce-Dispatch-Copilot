"""Unit tests for /health, /ready, guarded LOCAL_DEMO_AUTH, and CORS settings."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

import pytest
from dispatchiq_api.dependencies import get_current_principal
from dispatchiq_api.main import create_app
from dispatchiq_api.settings import APISettings
from dispatchiq_core.models import Principal, UserRole
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Column, Integer, MetaData, Table, create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import StaticPool


class _FixedClock:
    def now_utc(self) -> datetime:
        return datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def test_health_succeeds_without_database() -> None:
    app = create_app(clock=_FixedClock())
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_returns_503_when_engine_missing() -> None:
    app = create_app(clock=_FixedClock())
    client = TestClient(app)

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "database": "unavailable",
        "worker_queue": "unavailable",
    }


def test_ready_returns_200_when_db_and_jobs_table_reachable() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    metadata = MetaData()
    Table("jobs", metadata, Column("id", Integer, primary_key=True))
    metadata.create_all(engine)

    app = create_app(clock=_FixedClock())
    app.state.engine = engine
    client = TestClient(app)
    try:
        response = client.get("/ready")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ready",
            "database": "ok",
            "worker_queue": "ok",
        }
    finally:
        engine.dispose()


def test_ready_returns_503_when_jobs_table_is_unavailable() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    app = create_app(clock=_FixedClock())
    app.state.engine = engine
    client = TestClient(app)
    try:
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {
            "status": "not_ready",
            "database": "ok",
            "worker_queue": "unavailable",
        }
    finally:
        engine.dispose()


def test_ready_returns_503_when_database_probe_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    import dispatchiq_api.routers.health as health_module

    def _boom(_engine: Any) -> None:
        raise OperationalError("SELECT 1", {}, RuntimeError("db down"))

    monkeypatch.setattr(health_module, "check_database_ready", _boom)
    engine = create_engine("sqlite://")
    app = create_app(clock=_FixedClock())
    app.state.engine = engine
    client = TestClient(app)
    try:
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {
            "status": "not_ready",
            "database": "unavailable",
            "worker_queue": "unavailable",
        }
    finally:
        engine.dispose()


def test_local_demo_auth_defaults_false_and_rejects_non_local_env() -> None:
    default_settings = APISettings.from_env(
        {
            "APP_ENV": "local",
            "DATABASE_URL": "postgresql://dispatchiq@127.0.0.1:55432/dispatchiq",
        }
    )
    assert default_settings.local_demo_auth is False
    assert default_settings.cors_allowed_origins == ()

    for forbidden_env in ("test", "production"):
        with pytest.raises(ValueError, match="LOCAL_DEMO_AUTH"):
            APISettings.from_env(
                {
                    "APP_ENV": forbidden_env,
                    "LOCAL_DEMO_AUTH": "true",
                    "DATABASE_URL": "postgresql://dispatchiq@127.0.0.1:55432/dispatchiq",
                }
            )
        with pytest.raises(ValueError, match="LOCAL_DEMO_AUTH"):
            APISettings(
                app_env=forbidden_env,
                database_url="postgresql://dispatchiq@127.0.0.1:55432/dispatchiq",
                local_demo_auth=True,
            )


def test_local_demo_auth_rejects_invalid_boolean() -> None:
    with pytest.raises(ValueError, match="LOCAL_DEMO_AUTH"):
        APISettings.from_env(
            {
                "APP_ENV": "local",
                "LOCAL_DEMO_AUTH": "maybe",
                "DATABASE_URL": "postgresql://dispatchiq@127.0.0.1:55432/dispatchiq",
            }
        )


def test_get_current_principal_denies_by_default_and_allows_explicit_local_demo() -> None:
    denied_app = create_app(
        settings=APISettings(
            app_env="local",
            database_url="postgresql://dispatchiq@127.0.0.1:55432/dispatchiq",
            local_demo_auth=False,
        ),
        clock=_FixedClock(),
    )

    @denied_app.get("/_test/principal")
    def _denied_probe(
        principal: Annotated[Principal, Depends(get_current_principal)],
    ) -> dict[str, Any]:
        return {"actor_id": principal.actor_id}

    assert TestClient(denied_app).get("/_test/principal").status_code == 401

    demo_app = create_app(
        settings=APISettings(
            app_env="local",
            database_url="postgresql://dispatchiq@127.0.0.1:55432/dispatchiq",
            local_demo_auth=True,
        ),
        clock=_FixedClock(),
    )

    @demo_app.get("/_test/principal")
    def _demo_probe(
        principal: Annotated[Principal, Depends(get_current_principal)],
    ) -> dict[str, Any]:
        return {
            "actor_id": principal.actor_id,
            "roles": [role.value for role in principal.roles],
            "store_ids": principal.store_ids,
        }

    response = TestClient(demo_app).get("/_test/principal")
    assert response.status_code == 200
    assert response.json() == {
        "actor_id": "local-demo-dispatcher",
        "roles": [UserRole.DISPATCHER.value],
        "store_ids": None,
    }

    demo_client = TestClient(demo_app)
    for role_name, expected_role in (
        ("viewer", UserRole.VIEWER),
        ("dispatcher", UserRole.DISPATCHER),
        ("admin", UserRole.ADMIN),
    ):
        role_resp = demo_client.get(
            "/_test/principal", headers={"X-Demo-Role": f"  {role_name.upper()} "}
        )
        assert role_resp.status_code == 200
        assert role_resp.json() == {
            "actor_id": f"local-demo-{expected_role.value}",
            "roles": [expected_role.value],
            "store_ids": None,
        }

    invalid_role_resp = demo_client.get("/_test/principal", headers={"X-Demo-Role": "superadmin"})
    assert invalid_role_resp.status_code == 422
    assert invalid_role_resp.json()["code"] == "validation_error"

    # X-Demo-Role is completely ignored when LOCAL_DEMO_AUTH is disabled.
    assert (
        TestClient(denied_app).get("/_test/principal", headers={"X-Demo-Role": "admin"}).status_code
        == 401
    )


def test_cors_allowed_origins_parsing_and_header_enforcement() -> None:
    settings = APISettings.from_env(
        {
            "APP_ENV": "local",
            "DATABASE_URL": "postgresql://dispatchiq@127.0.0.1:55432/dispatchiq",
            "CORS_ALLOWED_ORIGINS": " http://127.0.0.1:5173 , http://localhost:5173 , ",
        }
    )
    assert settings.cors_allowed_origins == (
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    )

    app: FastAPI = create_app(settings=settings, clock=_FixedClock())
    client = TestClient(app)

    allowed = client.get("/health", headers={"Origin": "http://127.0.0.1:5173"})
    assert allowed.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"

    preflight = client.options(
        "/api/v1/auth/me",
        headers={
            "Origin": "http://127.0.0.1:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "X-Demo-Role",
        },
    )
    assert preflight.status_code == 200
    allow_headers = (preflight.headers.get("access-control-allow-headers") or "").lower()
    assert "x-demo-role" in allow_headers

    blocked = client.get("/health", headers={"Origin": "https://untrusted.example"})
    assert blocked.headers.get("access-control-allow-origin") is None
