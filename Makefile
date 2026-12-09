.PHONY: setup lint test db-up db-down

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
