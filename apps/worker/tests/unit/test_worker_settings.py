import pytest
from dispatchiq_worker.settings import WorkerSettings


def test_worker_settings_load_defaults_and_redact_database_url() -> None:
    settings = WorkerSettings.from_env(
        {
            "DATABASE_URL": "postgresql://dispatch:top-secret@db:5432/dispatchiq",
            "WORKER_ID": "worker-test",
        }
    )

    assert settings.worker_id == "worker-test"
    assert settings.poll_interval_s == 1
    assert settings.lease_duration_s == 30
    assert "top-secret" not in repr(settings)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WORKER_POLL_INTERVAL_S", "0"),
        ("WORKER_POLL_INTERVAL_S", "nope"),
        ("WORKER_LEASE_DURATION_S", "1"),
        ("SOLVER_TIMEOUT_MS", "-1"),
        ("WORKER_MAX_CONCURRENT_JOBS", "0"),
    ],
)
def test_worker_settings_reject_invalid_limits(name: str, value: str) -> None:
    with pytest.raises(ValueError):
        WorkerSettings.from_env(
            {
                "DATABASE_URL": "postgresql://db/dispatchiq",
                "WORKER_POLL_INTERVAL_S": "1",
                name: value,
            }
        )


def test_worker_settings_reject_missing_database_url() -> None:
    with pytest.raises(ValueError, match="DATABASE_URL"):
        WorkerSettings.from_env({})


def test_worker_settings_parse_and_validate_solver_fallback_flags() -> None:
    settings = WorkerSettings.from_env(
        {
            "DATABASE_URL": "postgresql://db/dispatchiq",
            "DISPATCH_SOLVER_MODE": "ortools_with_fallback",
            "DISPATCH_ENABLE_HEURISTIC_FALLBACK": "false",
            "DISPATCH_RETAIN_PRIOR_PLAN_ON_FAILURE": "0",
        }
    )
    assert settings.solver_mode == "ortools_with_fallback"
    assert settings.enable_heuristic_fallback is False
    assert settings.retain_prior_plan_on_failure is False

    with pytest.raises(ValueError, match="DISPATCH_SOLVER_MODE"):
        WorkerSettings.from_env(
            {
                "DATABASE_URL": "postgresql://db/dispatchiq",
                "DISPATCH_SOLVER_MODE": "unknown_mode",
            }
        )

    with pytest.raises(ValueError, match="DISPATCH_ENABLE_HEURISTIC_FALLBACK"):
        WorkerSettings.from_env(
            {
                "DATABASE_URL": "postgresql://db/dispatchiq",
                "DISPATCH_ENABLE_HEURISTIC_FALLBACK": "maybe",
            }
        )
