.PHONY: setup lint test db-up db-down demo-up sim-day demo-down demo-reset

setup:
	uv sync --all-packages --locked
	corepack pnpm install --frozen-lockfile

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy packages apps
	corepack pnpm lint
	corepack pnpm typecheck

test:
	uv run pytest
	corepack pnpm test

db-up:
	docker compose -f infra/docker/compose.yaml up --wait db

db-down:
	docker compose -f infra/docker/compose.yaml down

demo-up:
	docker compose -f infra/docker/compose.yaml up --build --wait

sim-day:
	docker compose -f infra/docker/compose.yaml run --rm seed

demo-down:
	docker compose -f infra/docker/compose.yaml down

demo-reset:
	docker compose -f infra/docker/compose.yaml down --volumes
