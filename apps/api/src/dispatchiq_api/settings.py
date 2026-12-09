"""Validated API process settings limited to database connectivity during P03."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit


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


@dataclass(frozen=True, repr=False)
class APISettings:
    """Validated API settings; database credentials are excluded from repr."""

    app_env: str
    database_url: str = field(repr=False)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> APISettings:
        """Load settings from an environment mapping or the process environment."""
        values = os.environ if environ is None else environ
        app_env = values.get("APP_ENV", "local").strip()
        if app_env not in {"local", "test", "production"}:
            raise ValueError("APP_ENV must be one of: local, test, production")
        return cls(app_env=app_env, database_url=_database_url(values))

    def __repr__(self) -> str:
        return f"APISettings(app_env={self.app_env!r}, database_url='[REDACTED]')"
