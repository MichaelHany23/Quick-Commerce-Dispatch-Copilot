"""Smoke tests verifying workspace Python package markers and import safety."""

import importlib
import sys

WORKSPACE_PACKAGES = (
    "dispatchiq_core",
    "dispatchiq_persistence",
    "dispatchiq_persistence.repositories",
    "dispatchiq_optimizer",
    "dispatchiq_forecasting",
    "dispatchiq_api",
    "dispatchiq_api.routers",
    "dispatchiq_api.services",
    "dispatchiq_worker",
    "dispatchiq_simulator",
    "dispatchiq_copilot",
)


def test_python_version_within_supported_bounds() -> None:
    """Workspace requires Python >=3.12,<3.14 per ADR-001."""
    assert (3, 12) <= sys.version_info[:2] < (3, 14)


def test_workspace_packages_import_cleanly() -> None:
    """Every workspace package marker imports cleanly with explicit __all__."""
    for module_name in WORKSPACE_PACKAGES:
        module = importlib.import_module(module_name)
        assert hasattr(module, "__all__"), f"{module_name} must define __all__"
        assert isinstance(module.__all__, list)
