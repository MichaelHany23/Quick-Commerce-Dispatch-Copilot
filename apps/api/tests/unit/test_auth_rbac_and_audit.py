"""Unit tests for U05 JWT authentication, RBAC authorization, store scoping, and audit log."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

import pytest
from dispatchiq_api.auth import (
    AuthenticationError,
    JWTConfig,
    highest_role,
    issue_access_token,
    verify_access_token,
)
from dispatchiq_api.dependencies import (
    get_dispatch_service,
    get_order_service,
    require_admin_principal,
)
from dispatchiq_api.main import create_app
from dispatchiq_api.settings import APISettings
from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.models import Principal, UserRole
from dispatchiq_persistence.models import AuditLogRow
from dispatchiq_persistence.repositories.audit import AuditRecord, SqlAlchemyAuditRepository
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

T0 = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
JWT_SECRET = "u05-test-signing-secret-at-least-32-chars"
STORE_A = UUID("00000000-0000-4000-8000-0000000000a1")
STORE_B = UUID("00000000-0000-4000-8000-0000000000b2")


class _FixedClock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def now_utc(self) -> datetime:
        return self.now


def _jwt_config() -> JWTConfig:
    return JWTConfig(secret=JWT_SECRET, issuer="dispatchiq", audience="dispatchiq-api")


def _build_test_app(clock: _FixedClock | None = None) -> TestClient:
    settings = APISettings(
        app_env="test",
        database_url="postgresql+psycopg://dispatchiq:secret-db@127.0.0.1:55432/dispatchiq_test",
        local_demo_auth=False,
        jwt_secret=JWT_SECRET,
    )
    assert "secret-db" not in repr(settings)
    assert JWT_SECRET not in repr(settings)

    app = create_app(settings=settings, clock=clock or _FixedClock())
    app.dependency_overrides[get_dispatch_service] = lambda: object()
    app.dependency_overrides[get_order_service] = lambda: object()

    @app.get("/api/v1/admin/settings-probe")
    def admin_settings_probe(
        principal: Annotated[Principal, Depends(require_admin_principal)],
    ) -> dict[str, str]:
        return {"actor_id": principal.actor_id, "role": highest_role(principal).value}

    return TestClient(app)


def _token_for(
    *,
    actor_id: str,
    roles: frozenset[UserRole],
    store_ids: frozenset[UUID] | None = None,
    expires_in_s: int = 900,
    now: datetime = T0,
) -> str:
    principal = Principal(
        actor_id=actor_id,
        roles=roles,
        store_ids=store_ids,
        expires_at=now + timedelta(seconds=expires_in_s),
    )
    return issue_access_token(principal, config=_jwt_config(), now=now)


def test_jwt_issue_verify_auth_me_and_token_non_echo() -> None:
    client = _build_test_app()
    token = _token_for(
        actor_id="dispatcher-1",
        roles=frozenset({UserRole.DISPATCHER}),
        store_ids=frozenset({STORE_A}),
    )

    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["actor_id"] == "dispatcher-1"
    assert body["roles"] == ["dispatcher"]
    assert body["store_ids"] == [str(STORE_A)]
    # Bearer token must never be echoed in /api/v1/auth/me.
    assert token not in resp.text
    assert JWT_SECRET not in resp.text


def test_expired_tampered_wrong_alg_and_missing_tokens_return_401() -> None:
    clock = _FixedClock(T0)
    client = _build_test_app(clock=clock)

    # Missing header -> 401
    assert client.get("/api/v1/auth/me").status_code == 401

    # Expired token -> 401
    token = _token_for(actor_id="viewer-1", roles=frozenset({UserRole.VIEWER}), expires_in_s=60)
    clock.now = T0 + timedelta(seconds=61)
    expired_resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert expired_resp.status_code == 401
    assert expired_resp.json()["code"] == "unauthenticated"

    # Reset clock and test tampered signature -> 401
    clock.now = T0
    tampered = token[:-4] + ("aaaa" if not token.endswith("aaaa") else "bbbb")
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tampered}"}).status_code
        == 401
    )

    # alg=none forgery rejected -> 401
    h = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).rstrip(b"=")
    p = base64.urlsafe_b64encode(
        json.dumps(
            {
                "sub": "attacker",
                "roles": ["admin"],
                "iss": "dispatchiq",
                "aud": "dispatchiq-api",
                "exp": int((T0 + timedelta(minutes=10)).timestamp()),
            }
        ).encode()
    ).rstrip(b"=")
    none_token = f"{h.decode()}.{p.decode()}."
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {none_token}"}).status_code
        == 401
    )

    # TTL > max_ttl_s rejected on issuance.
    with pytest.raises(DomainValidationError):
        _token_for(actor_id="x", roles=frozenset({UserRole.VIEWER}), expires_in_s=7200)

    # Wrong issuer rejected directly by verify_access_token.
    with pytest.raises(AuthenticationError):
        verify_access_token(
            token,
            config=JWTConfig(secret=JWT_SECRET, issuer="other-issuer", audience="dispatchiq-api"),
            now=T0,
        )


def test_rbac_denies_viewer_mutations_out_of_scope_store_and_dispatcher_admin() -> None:
    client = _build_test_app()
    viewer_token = _token_for(actor_id="viewer-1", roles=frozenset({UserRole.VIEWER}))
    scoped_dispatcher_token = _token_for(
        actor_id="dispatcher-a",
        roles=frozenset({UserRole.DISPATCHER}),
        store_ids=frozenset({STORE_A}),
    )
    admin_token = _token_for(actor_id="admin-1", roles=frozenset({UserRole.ADMIN}))

    replan_body = {"store_id": str(STORE_B), "trigger": "manual_replan"}
    order_body = {
        "store_id": str(STORE_B),
        "customer_location": [31.2357, 30.0444],
        "promised_by": (T0 + timedelta(minutes=30)).isoformat(),
        "items": [{"sku": "SKU-1", "name": "Water", "quantity": 1, "unit_weight_g": 1000}],
    }

    # Viewer denied mutations (403).
    viewer_replan = client.post(
        "/api/v1/plan/replan",
        json=replan_body,
        headers={"Authorization": f"Bearer {viewer_token}", "Idempotency-Key": "k1"},
    )
    assert viewer_replan.status_code == 403
    assert viewer_replan.json()["code"] == "forbidden"

    viewer_order = client.post(
        "/api/v1/orders",
        json=order_body,
        headers={"Authorization": f"Bearer {viewer_token}", "Idempotency-Key": "k2"},
    )
    assert viewer_order.status_code == 403
    assert viewer_order.json()["code"] == "forbidden"

    # Store-scoped dispatcher denied mutation for out-of-scope STORE_B (403).
    cross_store_replan = client.post(
        "/api/v1/plan/replan",
        json=replan_body,
        headers={"Authorization": f"Bearer {scoped_dispatcher_token}", "Idempotency-Key": "k3"},
    )
    assert cross_store_replan.status_code == 403
    assert cross_store_replan.json()["code"] == "forbidden"

    # Dispatcher denied admin-only endpoint (403); admin succeeds (200).
    assert (
        client.get(
            "/api/v1/admin/settings-probe",
            headers={"Authorization": f"Bearer {scoped_dispatcher_token}"},
        ).status_code
        == 403
    )
    admin_resp = client.get(
        "/api/v1/admin/settings-probe",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_resp.status_code == 200
    assert admin_resp.json() == {"actor_id": "admin-1", "role": "admin"}


def test_audit_repository_appends_filters_and_redacts_secrets() -> None:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AuditLogRow.__table__.create(bind=engine)  # type: ignore[attr-defined]

    try:
        with Session(engine) as session:
            repo = SqlAlchemyAuditRepository(session)
            rec1 = repo.append(
                AuditRecord(
                    id=uuid4(),
                    occurred_at=T0,
                    actor_id="admin-1",
                    actor_role=UserRole.ADMIN.value,
                    store_id=STORE_A,
                    action="settings.updated",
                    resource_type="settings",
                    resource_id="solver_timeout_ms",
                    correlation_id=str(uuid4()),
                    before_ref={"solver_timeout_ms": 6000, "jwt_secret": "raw-secret"},
                    after_ref={
                        "solver_timeout_ms": 4000,
                        "headers": {"Authorization": "Bearer secret.jwt.token"},
                    },
                )
            )
            rec2 = repo.append(
                AuditRecord(
                    id=uuid4(),
                    occurred_at=T0 + timedelta(seconds=10),
                    actor_id="dispatcher-1",
                    actor_role=UserRole.DISPATCHER.value,
                    store_id=STORE_B,
                    action="plan.replan_requested",
                    resource_type="plan",
                    resource_id=str(uuid4()),
                    correlation_id=str(uuid4()),
                    before_ref=None,
                    after_ref={"trigger": "manual_replan"},
                )
            )
            session.commit()

            assert rec1.before_ref == {"solver_timeout_ms": 6000, "jwt_secret": "[REDACTED]"}
            assert rec1.after_ref == {
                "solver_timeout_ms": 4000,
                "headers": {"Authorization": "[REDACTED]"},
            }

            all_entries = repo.list_entries(limit=10)
            assert [entry.id for entry in all_entries] == [rec2.id, rec1.id]

            admin_entries = repo.list_entries(actor_id="admin-1")
            assert [entry.id for entry in admin_entries] == [rec1.id]

            store_a_entries = repo.list_entries(store_id=STORE_A, action="settings.updated")
            assert [entry.id for entry in store_a_entries] == [rec1.id]
    finally:
        engine.dispose()
