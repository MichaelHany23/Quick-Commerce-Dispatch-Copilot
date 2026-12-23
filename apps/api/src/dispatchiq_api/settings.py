"""Validated API process settings with guarded local demo auth and CORS."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def _database_url(environ: Mapping[str, str]) -> str:
    value = environ.get("DATABASE_URL", "").strip()
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"postgresql", "postgresql+psycopg"}
        or not parsed.hostname
        or not parsed.path.strip("/")
    ):
        raise ValueError("DATABASE_URL must be a PostgreSQL URL with a host and database name")
    return value


def _parse_bool(environ: Mapping[str, str], name: str, *, default: bool = False) -> bool:
    raw = environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in _TRUE_VALUES:
        return True
    if raw in _FALSE_VALUES:
        return False
    raise ValueError(f"{name} must be a boolean value (true/false)")


def _parse_cors_origins(environ: Mapping[str, str]) -> tuple[str, ...]:
    raw = environ.get("CORS_ALLOWED_ORIGINS", "")
    return tuple(origin for part in raw.split(",") if (origin := part.strip()))


def _parse_positive_int(environ: Mapping[str, str], name: str, *, default: int) -> int:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@dataclass(frozen=True, repr=False)
class APISettings:
    """Validated API settings; database credentials and JWT secrets are excluded from repr."""

    app_env: str
    database_url: str = field(repr=False)
    local_demo_auth: bool = False
    cors_allowed_origins: tuple[str, ...] = ()
    jwt_secret: str | None = field(default=None, repr=False)
    jwt_issuer: str = "dispatchiq"
    jwt_audience: str = "dispatchiq-api"
    jwt_max_ttl_s: int = 3600

    def __post_init__(self) -> None:
        if self.app_env not in {"local", "test", "production"}:
            raise ValueError("APP_ENV must be one of: local, test, production")
        if self.local_demo_auth and self.app_env != "local":
            raise ValueError("LOCAL_DEMO_AUTH can only be enabled when APP_ENV=local")
        if self.jwt_secret is not None and len(self.jwt_secret) < 16:
            raise ValueError("JWT_SECRET must be at least 16 characters when configured")
        if isinstance(self.jwt_max_ttl_s, bool) or self.jwt_max_ttl_s <= 0:
            raise ValueError("JWT_MAX_TTL_S must be a positive integer")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> APISettings:
        """Load settings from an environment mapping or the process environment."""
        values = os.environ if environ is None else environ
        app_env = values.get("APP_ENV", "local").strip()
        if app_env not in {"local", "test", "production"}:
            raise ValueError("APP_ENV must be one of: local, test, production")
        local_demo_auth = _parse_bool(values, "LOCAL_DEMO_AUTH", default=False)
        if local_demo_auth and app_env != "local":
            raise ValueError("LOCAL_DEMO_AUTH can only be enabled when APP_ENV=local")
        raw_jwt_secret = values.get("JWT_SECRET", "").strip()
        return cls(
            app_env=app_env,
            database_url=_database_url(values),
            local_demo_auth=local_demo_auth,
            cors_allowed_origins=_parse_cors_origins(values),
            jwt_secret=raw_jwt_secret or None,
            jwt_issuer=values.get("JWT_ISSUER", "dispatchiq").strip() or "dispatchiq",
            jwt_audience=values.get("JWT_AUDIENCE", "dispatchiq-api").strip() or "dispatchiq-api",
            jwt_max_ttl_s=_parse_positive_int(values, "JWT_MAX_TTL_S", default=3600),
        )

    def __repr__(self) -> str:
        return (
            f"APISettings(app_env={self.app_env!r}, database_url='[REDACTED]', "
            f"local_demo_auth={self.local_demo_auth!r}, "
            f"cors_allowed_origins={self.cors_allowed_origins!r}, "
            f"jwt_configured={self.jwt_secret is not None!r})"
        )
