"""Short-lived HS256 JWT authentication, RBAC guards, and workspace/store scoping (U05).

Implements ADR-005 using Python standard library primitives (no extra dependencies):
- Short-lived signed HS256 JWT bearer tokens with ``sub``, ``roles``, optional
  ``store_ids``, ``iss``, ``aud``, ``iat``, and ``exp``.
- Constant-time HMAC verification; rejects ``alg != "HS256"``, expired tokens,
  invalid issuers/audiences, missing/invalid roles, or malformed claims with 401.
- Role-based access control (``viewer``, ``dispatcher``, ``admin``) and store-scope
  enforcement raising ``AuthorizationError`` (403).
- Never echoes or logs raw bearer tokens or signing secrets.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from dispatchiq_core.errors import AuthorizationError, DomainValidationError
from dispatchiq_core.models import Principal, UserRole

_ROLE_RANK: dict[UserRole, int] = {
    UserRole.VIEWER: 1,
    UserRole.DISPATCHER: 2,
    UserRole.ADMIN: 3,
}

VIEWER_ROLES: frozenset[UserRole] = frozenset(
    {UserRole.VIEWER, UserRole.DISPATCHER, UserRole.ADMIN}
)
DISPATCHER_ROLES: frozenset[UserRole] = frozenset({UserRole.DISPATCHER, UserRole.ADMIN})
ADMIN_ROLES: frozenset[UserRole] = frozenset({UserRole.ADMIN})


class AuthenticationError(Exception):
    """Raised when a bearer token is missing, malformed, tampered, or expired."""

    def __init__(self, detail: str = "Authentication is required.") -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True, repr=False)
class JWTConfig:
    """Validated HS256 JWT verification/issuance configuration (secret redacted)."""

    secret: str = field(repr=False)
    issuer: str = "dispatchiq"
    audience: str = "dispatchiq-api"
    max_ttl_s: int = 3600
    leeway_s: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.secret, str) or len(self.secret) < 16:
            raise ValueError("JWT_SECRET must be a string of at least 16 characters")
        if not self.issuer.strip():
            raise ValueError("JWT_ISSUER cannot be empty")
        if not self.audience.strip():
            raise ValueError("JWT_AUDIENCE cannot be empty")
        if isinstance(self.max_ttl_s, bool) or self.max_ttl_s <= 0:
            raise ValueError("JWT_MAX_TTL_S must be a positive integer")
        if isinstance(self.leeway_s, bool) or self.leeway_s < 0:
            raise ValueError("JWT leeway_s must be non-negative")

    def __repr__(self) -> str:
        return (
            f"JWTConfig(issuer={self.issuer!r}, audience={self.audience!r}, "
            f"max_ttl_s={self.max_ttl_s}, secret='[REDACTED]')"
        )


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(segment + padding)
    except (ValueError, TypeError) as exc:
        raise AuthenticationError("Bearer token is malformed.") from exc


def issue_access_token(
    principal: Principal,
    *,
    config: JWTConfig,
    now: datetime,
) -> str:
    """Issue a signed short-lived HS256 JWT for ``principal``."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise DomainValidationError("now must be a timezone-aware UTC datetime")
    now_utc = now.astimezone(UTC)
    exp_utc = principal.expires_at.astimezone(UTC)
    ttl_s = int((exp_utc - now_utc).total_seconds())
    if ttl_s <= 0:
        raise DomainValidationError("principal.expires_at must be in the future")
    if ttl_s > config.max_ttl_s:
        raise DomainValidationError(
            f"Token TTL ({ttl_s}s) exceeds configured max_ttl_s ({config.max_ttl_s}s)"
        )

    header = {"alg": "HS256", "typ": "JWT"}
    payload: dict[str, Any] = {
        "sub": principal.actor_id,
        "roles": sorted(role.value for role in principal.roles),
        "store_ids": (
            sorted(str(sid) for sid in principal.store_ids)
            if principal.store_ids is not None
            else None
        ),
        "iss": config.issuer,
        "aud": config.audience,
        "iat": int(now_utc.timestamp()),
        "exp": int(exp_utc.timestamp()),
    }

    header_b64 = _b64url_encode(
        json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    payload_b64 = _b64url_encode(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = hmac.new(
        config.secret.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(signature)}"


def verify_access_token(
    token: str,
    *,
    config: JWTConfig,
    now: datetime,
) -> Principal:
    """Verify an HS256 JWT bearer token and return the authenticated ``Principal``."""
    if not isinstance(token, str) or not token.strip():
        raise AuthenticationError("Bearer token is missing.")
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise AuthenticationError("Bearer token is malformed.")

    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise AuthenticationError("Bearer token encoding is invalid.") from exc

    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise AuthenticationError("Unsupported JWT signing algorithm.")
    if not isinstance(payload, dict):
        raise AuthenticationError("Bearer token payload is invalid.")

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(
        config.secret.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    actual_sig = _b64url_decode(sig_b64)
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise AuthenticationError("Bearer token signature is invalid.")

    if payload.get("iss") != config.issuer or payload.get("aud") != config.audience:
        raise AuthenticationError("Bearer token issuer or audience is invalid.")

    exp_raw = payload.get("exp")
    if isinstance(exp_raw, bool) or not isinstance(exp_raw, int | float):
        raise AuthenticationError("Bearer token expiration claim is invalid.")
    now_utc = now.astimezone(UTC)
    exp_dt = datetime.fromtimestamp(float(exp_raw), tz=UTC)
    if exp_dt <= now_utc - timedelta(seconds=config.leeway_s):
        raise AuthenticationError("Bearer token has expired.")

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip() or len(sub.strip()) > 128:
        raise AuthenticationError("Bearer token subject is invalid.")

    raw_roles = payload.get("roles")
    if not isinstance(raw_roles, list) or not raw_roles:
        raise AuthenticationError("Bearer token roles claim is invalid.")
    try:
        roles = frozenset(UserRole(role) for role in raw_roles)
    except ValueError as exc:
        raise AuthenticationError("Bearer token contains an unknown role.") from exc

    raw_store_ids = payload.get("store_ids")
    store_ids: frozenset[UUID] | None
    if raw_store_ids is None:
        store_ids = None
    elif isinstance(raw_store_ids, list):
        try:
            store_ids = frozenset(UUID(str(item)) for item in raw_store_ids)
        except ValueError as exc:
            raise AuthenticationError("Bearer token store_ids claim is invalid.") from exc
    else:
        raise AuthenticationError("Bearer token store_ids claim is invalid.")

    return Principal(
        actor_id=sub.strip(),
        roles=roles,
        store_ids=store_ids,
        expires_at=exp_dt,
    )


def highest_role(principal: Principal) -> UserRole:
    """Return the highest-privilege role held by ``principal`` for audit attribution."""
    return max(principal.roles, key=lambda role: _ROLE_RANK[role])


def require_roles(principal: Principal, allowed_roles: frozenset[UserRole]) -> Principal:
    """Enforce that ``principal`` holds at least one role in ``allowed_roles``."""
    if not (principal.roles & allowed_roles):
        allowed = ", ".join(sorted(role.value for role in allowed_roles))
        raise AuthorizationError(
            f"Principal '{principal.actor_id}' lacks required role ({allowed}).",
            details={
                "actor_id": principal.actor_id,
                "required_roles": sorted(role.value for role in allowed_roles),
            },
        )
    return principal


def require_store_access(principal: Principal, store_id: UUID | None) -> None:
    """Enforce workspace/store scoping per ADR-005 (admins have workspace-wide access)."""
    if store_id is None or UserRole.ADMIN in principal.roles:
        return
    if principal.store_ids is not None and store_id not in principal.store_ids:
        raise AuthorizationError(
            f"Principal '{principal.actor_id}' is not authorized for store {store_id}.",
            details={"actor_id": principal.actor_id, "store_id": str(store_id)},
        )


__all__ = [
    "ADMIN_ROLES",
    "AuthenticationError",
    "DISPATCHER_ROLES",
    "JWTConfig",
    "VIEWER_ROLES",
    "highest_role",
    "issue_access_token",
    "require_roles",
    "require_store_access",
    "verify_access_token",
]
