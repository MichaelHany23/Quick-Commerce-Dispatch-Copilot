import pytest
from dispatchiq_api.settings import APISettings


def test_api_settings_validate_database_url_and_redact_credentials() -> None:
    settings = APISettings.from_env(
        {
            "APP_ENV": "test",
            "DATABASE_URL": "postgresql://dispatch:top-secret@localhost:5432/dispatchiq",
        }
    )

    assert settings.app_env == "test"
    assert "top-secret" not in repr(settings)


@pytest.mark.parametrize(
    "url",
    ["", "sqlite:///dispatchiq.db", "postgresql://localhost", "postgresql://localhost/"],
)
def test_api_settings_reject_invalid_database_url(url: str) -> None:
    with pytest.raises(ValueError, match="DATABASE_URL"):
        APISettings.from_env({"DATABASE_URL": url})


def test_api_settings_reject_unknown_environment() -> None:
    with pytest.raises(ValueError, match="APP_ENV"):
        APISettings.from_env({"APP_ENV": "staging", "DATABASE_URL": "postgresql://db/app"})
