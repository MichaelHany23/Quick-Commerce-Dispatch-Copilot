docker compose -f infra/docker/compose.yaml up --wait db# ADR-001: Python/Node Versions, Package Managers, and Monorepo Workspace Layout

- **Status:** accepted
- **Date:** 2026-12-08
- **Owner:** Project Lead
- **Review trigger:** Upgrading Python or Node major versions, changing package managers, or adding/removing top-level workspace packages.

## Context

`AGENTS.md` and `docs/implementation-contracts.md` require freezing the Python/Node runtime pins, Python/JavaScript package managers, and monorepo workspace layout before `P01` creates manifests and lockfiles. Local developer tooling has Python `3.13.7`, `uv 0.10.11`, Node `v24.16.0`, and Corepack `0.35.0`.

## Decision

1. **Python runtime and workspace:** Support Python `>=3.12,<3.14` (pinned to `3.13` locally and in CI via `.python-version` / `requires-python`) managed as a single `uv` workspace at the repository root (`pyproject.toml` + `uv.lock`).
   - Workspace members: `apps/api`, `apps/worker`, `apps/simulator`, `apps/copilot_gateway`, `packages/core`, `packages/persistence`, `packages/optimizer`, `packages/forecasting`.
   - Shared Python dev tools (`ruff`, `mypy`, `pytest`) are pinned in the root `pyproject.toml` dependency group, while runtime dependencies stay strictly inside their owning member `pyproject.toml`.
2. **Node runtime and JavaScript workspace:** Target Node `24` (`>=24,<25`) with `pnpm` (managed via Corepack and `packageManager` in root `package.json`) and `pnpm-workspace.yaml` pointing to `apps/web`.
3. **Dependency direction:** Lower-level packages (`packages/core`) never depend on higher-level packages or applications (`apps/*`, `packages/persistence`, `packages/optimizer`, `packages/forecasting`), matching `docs/architecture.md`.

## Alternatives Considered

- **Python `>=3.11,<3.14` pinned to `3.11`:** Supported by the blueprint, but rejected in favor of matching the active `3.13` toolchain while keeping `>=3.12,<3.14` bounds.
- **`pip`/`venv` + `npm` workspaces:** Viable built-in tooling, but rejected because `uv` and `pnpm` match `docs/implementation-contracts.md` and provide faster, stricter workspace lockfiles (`uv.lock` and `pnpm-lock.yaml`).

## Consequences

- `P01` can generate `pyproject.toml` manifests, `uv.lock`, `package.json`, `pnpm-workspace.yaml`, and `pnpm-lock.yaml` without further contract changes to `docs/implementation-contracts.md`.
- Contributors and CI must use `uv` and `corepack` / `pnpm` with Node `24` and Python `3.13`.
- Shared lockfiles (`uv.lock`, `pnpm-lock.yaml`) are regenerated only through the integration owner after approved manifest updates.
