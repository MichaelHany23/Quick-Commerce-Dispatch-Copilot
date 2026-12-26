# DispatchIQ — Quick-Commerce Dispatch Copilot

**DispatchIQ** is a project to design and build a quick-commerce demand forecasting, dynamic dispatch optimization, and plain-language operations copilot for dark-store delivery operations in Greater Cairo. Its proposed architecture combines free/open-source components, free-tier hosting where suitable, and local GPU compute.

> **Project status: release candidate (50 / 50 roadmap packages implemented across Waves 0–7, plus full live UI/UX & WCAG 2 AA polish).**
> All planned components — PostGIS persistence & migrations, deterministic Greater Cairo simulator, FastAPI + PostgreSQL job-queue worker + SSE stream, OR-Tools VRPTW optimizer with rolling-horizon stability & fallback ladder, leakage-safe forecasting & ablation harnesses, bilingual EN/AR (RTL) React dashboard with Playwright/axe gates, guardrailed Copilot (allowlist, 150-case eval set, validator, Ollama/llama.cpp gateway with structured-form fallback, dry-run/confirm/60s-undo/audit), and Wave 7 observability/backup/chaos/deploy/runbook tooling — are implemented and tested. All operational data remains synthetic; see disclosures below before commercial use.

![DispatchIQ Live Greater Cairo Operations Control Room](./docs/assets/demo/screenshots/01-overview-live-dark.png)

> **Product Demo & 4K Snapshot Gallery:** Watch the [**1080p Full HD Walkthrough Video (MP4)**](./docs/assets/demo/dispatchiq-demo-1080p.mp4) ([WebM](./docs/assets/demo/dispatchiq-demo-1080p.webm)) and browse all 12 4K Retina feature snapshots in [`docs/demo-gallery.md`](./docs/demo-gallery.md).

---

## Why DispatchIQ?

Quick-commerce operators promise grocery and essentials delivery in **20–30 minutes** from neighborhood dark stores. Every few seconds, dispatchers and routing systems face the same coupled decisions: *which rider takes which order, in what sequence, and when should orders be batched?*

Poor assignment shows up immediately as late deliveries, idle riders, and wasted kilometers. Generic dispatch demos also skip real-world Greater Cairo constraints:
- **Local demand dynamics:** Lunch peaks, 6–10 PM rushes, Friday shifts, and Hijri/Ramadan evening surges.
- **Urban routing realities:** Scooter/motorbike fleets, congestion, informal addresses, and road-network snapping.
- **Bilingual operations:** Dispatchers communicating in English, Arabic, and Franco-Arabic (`"Rider 4 is out for 30 minutes, re-plan Nasr City"`).

The planned system approaches dispatch as a **dynamic pickup-and-delivery problem with time windows (dynamic VRPTW)**, paired with demand and travel-time forecasting and a strictly guardrailed language-model copilot.

---

## Key Capabilities

### 1. Calibrated Greater Cairo Simulator & Event Store
- Uses a Greater Cairo OpenStreetMap drivable road network script/fixture and H3 hexagonal zones, subject to source and license review in [`docs/licenses.md`](./docs/licenses.md).
- Generates synthetic orders, rider shifts, congestion, weather effects, and holiday patterns from a versioned configuration (`apps/simulator/sim_config.yaml`) and explicit random seed.
- The PostgreSQL/PostGIS event log makes the same simulated day replayable across dispatch strategies.

### 2. Dynamic Dispatch Optimizer (OR-Tools VRPTW)
- Re-optimizes on a rolling horizon or when disruptions occur, such as a rider becoming unavailable, an order being cancelled, or a dispatcher requesting a re-plan.
- Freezes already-picked-up orders, penalizes unnecessary route churn, respects shift and dual capacity constraints (`max_orders` + `max_weight_g`), and surfaces unassigned orders and degraded results.
- Explicit fallback ladder: solver result, timeout incumbent, heuristic fallback, then retention of the previous valid plan with an explicit degraded status.
- Paired benchmark harness (`evals/run_dispatch_benchmark.py`) compares the optimizer against deterministic nearest-available-rider and fixed-zone/FCFS baselines on identical replays.

### 3. Demand, Travel-Time & Late-Risk Forecasting
- 15-minute H3-zone demand forecasts evaluated against a seasonal-naive baseline (LightGBM first model; optional neural models out of initial scope).
- Includes travel-time quantile estimates, calibrated late-risk scores, time-based rolling-origin splits, local model registry with promotion gates, `/api/v1/forecast`, M06 insight report (`docs/insight-report.md`), and M07 forecast-aware ablation (`evals/run_forecast_ablation.py`).

### 4. Guardrailed Operations Copilot
- **Translator and explainer—never the decision maker:** The LLM never runs raw SQL, executes code, or mutates live plans directly.
- Local quantized model gateway (`apps/copilot_gateway`) supports Ollama and llama.cpp behind a secret-authenticated FastAPI boundary with automatic fallback to a permitted remote API or structured command form when offline.
- Allowlisted actions (`set_rider_unavailable`, `block_zone`, `change_capacity`, `prioritize_order`, `replan`, `explain_assignment`, `what_if`) are validated deterministically against entity snapshots, RBAC, and `plan_version`.
- Every state-changing proposal runs an isolated **dry-run comparison** first, requires explicit dispatcher confirmation with `Idempotency-Key`, records before/after audit entries, and supports a 60-second undo for reversible single-entity updates.

### 5. Bilingual Operations Console
- React + Vite + TypeScript dashboard with full **English (LTR) and Arabic (`العربية` RTL)** parity and **Dark / Daylight** WCAG 2 AA accessible themes across Overview, Live Map, Orders, Riders, Forecast, Scenarios, Insights, System Health, Audit Log, Operational Settings, and Copilot.
- Live operational shell features dynamic Cairo store scoping (`All Cairo Stores` + per-hub filtering), live 60-minute H3 demand forecast integration and one-click `Trigger re-plan` on `/overview`, client-side route replay, and a guarded local-demo **RBAC Role Switcher (`Dispatcher` / `Admin` / `Viewer`)** for testing role-gated workflows end-to-end.
- Verified with **103 Vitest unit tests**, **9 Playwright E2E + `@axe-core/playwright` WCAG 2 AA accessibility tests**, and a 300 KB gzipped JS shell budget gate (**`161.96 KB` measured**).

---

## Visual Tour & Product Demo

- **Full HD Walkthrough Video (`1920×1080`, 53.8s):** [`docs/assets/demo/dispatchiq-demo-1080p.mp4`](./docs/assets/demo/dispatchiq-demo-1080p.mp4) · [`WebM`](./docs/assets/demo/dispatchiq-demo-1080p.webm)
- **Complete 12-Screen 4K Retina Gallery (`3840×2160`):** [`docs/demo-gallery.md`](./docs/demo-gallery.md)

| Dark Control Room (`OR-Tools VRPTW`) | Daylight Executive Theme |
| --- | --- |
| ![Overview Dark](./docs/assets/demo/screenshots/01-overview-live-dark.png) | ![Overview Light](./docs/assets/demo/screenshots/02-overview-live-light.png) |

| Bilingual Arabic (`العربية` RTL) | 15-Minute H3 Demand Forecast |
| --- | --- |
| ![Arabic RTL](./docs/assets/demo/screenshots/03-overview-arabic-rtl.png) | ![H3 Demand Forecast](./docs/assets/demo/screenshots/07-demand-forecast-h3.png) |

| Dispatch Insights (Attribution & Sensitivity) | Guardrailed Copilot Dry-Run Diff |
| --- | --- |
| ![Dispatch Insights](./docs/assets/demo/screenshots/09-dispatch-insights.png) | ![Copilot Dry-Run Diff](./docs/assets/demo/screenshots/10-copilot-dryrun-diff.png) |

---

## System Design & Hybrid Free-Stack Pattern

The proposed hybrid design keeps GPU-heavy training and optional local language-model inference on a workstation, while the API, optimization worker, database, and static frontend are intended for lightweight hosting. Exact providers, free-tier limits, licensing, and the routing approach are still decisions to verify; no uptime or free availability is guaranteed. Dispatch functionality is designed not to depend on local language-model availability.

```text
Browser (React + MapLibre/deck.gl, EN/AR RTL)
  ├── HTTPS REST + Resumable SSE ──► FastAPI (apps/api)
  │                                      ├──► packages/core (domain, geo, UTC time)
  │                                      ├──► packages/persistence ──► Postgres + PostGIS
  │                                      └──► Postgres Job Queue (FOR UPDATE SKIP LOCKED)
  │                                                                        │
  │                                  Worker (apps/worker) ◄────────────────┘
  │                                      ├──► Travel-Time Provider (OSRM / H3 matrix)
  │                                      └──► packages/optimizer (OR-Tools VRPTW + baselines)
  │
  └── Copilot Proposals (dry-run + confirm) ──► Copilot Gateway (apps/copilot_gateway on PC via Cloudflare Tunnel)
                                                  └── Fallback: free API tier or structured command form
```

**Core architectural rules:**
- API routes never execute long solver loops inline; re-plans run asynchronously in `apps/worker`.
- Published plans are immutable and monotonically versioned; stale edits fail with HTTP `409 Conflict`.
- All internal timestamps are UTC (`Africa/Cairo` at display boundaries), wire coordinates are GeoJSON `[longitude, latitude]`, and quantities use integer grams, seconds, and meters.

---

## Scope & Evaluation Targets

> **Important Disclosure — Synthetic Data & Unmeasured Targets**
> All initial orders, riders, locations, and customer records are **synthetic**. Simulated performance is not proof of real-world operator performance. The metrics below are **target thresholds defined for validation**—not measured results. Numbers will only be published after reproducible benchmark scripts run against implemented code.

| Outcome | Target | Measurement Method |
| --- | --- | --- |
| Late orders vs greedy baseline | ≥ 20% fewer | 30 simulated days, paired comparison across 5 seeds |
| Total distance vs baseline | ≥ 10% less | Same paired simulated days & orders |
| Re-plan latency (50 riders, 200 open orders) | < 10 s (P95) | API/worker timing |
| Demand forecast error (WAPE) | ≥ 15% better than seasonal naive | Rolling-origin time holdout |
| Copilot action accuracy | ≥ 90% | Automated 150-case EN/AR/Franco-Arabic eval set |
| Dashboard first load | < 3 s | Lighthouse on mid-range laptop profile (< 300 KB gzipped shell) |

**Explicitly out of scope for the initial project:** real payments, live rider mobile apps, real-time GPS hardware integration, multi-tenant billing, and formal uptime SLAs.

The targets are hypotheses to evaluate, not promises. Benchmark methodology, simulator assumptions, and limitations will be published with results. Since generated data comes from a simulator, success on it cannot establish performance for a real operator.

---

## Example Dispatcher Workflow

1. Open `/overview` (`http://127.0.0.1:5173/overview?mode=live`) to review rolling 24h KPIs, rider utilization, late-order risk, 60-minute H3 demand forecast, and plan freshness, or filter to a specific dark store from the topbar store selector.
2. Inspect the Greater Cairo spatial map to review planned `OR-Tools VRPTW` multi-stop routes, click any store/rider/order marker to open its detail drawer, or step through stops with the client-side **Plan Replay** controls.
3. Open **Operations Copilot** (`/copilot` or the topbar Copilot drawer) and submit a plain-language request such as *"Mark Rider 2 unavailable for 30 minutes"* or *"Re-plan Nasr City now"*.
4. Review the allowlisted typed action payload and isolated before/after **dry-run KPI diff**—the copilot never mutates live state directly.
5. Confirm the proposal (checked against RBAC, `Idempotency-Key`, and `expected_plan_version`), or run an isolated surge stress test (`+25%` demand) in **Scenarios** (`/scenarios`).
6. Switch the local-demo role selector between **Dispatcher**, **Admin**, and **Viewer** to inspect **Audit Log** (`/audit`) traceability, modify runtime solver weights in **Operational Settings** (`/settings`), or verify read-only RBAC guards.

---

## How Results Will Be Evaluated

- **Dispatch:** replay the same event logs through the greedy baseline, fixed-zone baseline, and optimizer; report per-day paired differences, confidence intervals, lateness, distance, utilization, and solve time.
- **Forecasting:** compare against seasonal-naive predictions using time-ordered holdouts and report WAPE/MASE and interval metrics.
- **Copilot:** use a labeled 150-case evaluation set covering expected actions, ambiguity, refusals, adversarial input, English, Arabic, and Franco-Arabic.
- **Reliability and UI:** add API/UI contract tests, browser tests, load and failure-mode checks, and measured performance budgets as these components are implemented.

Reports must record the code revision, input/config hashes, seeds, and model or prompt version where relevant. Only measured, reproducible results should be presented as results.

---

## Repository Structure

```text
dispatchiq/
├── apps/
│   ├── api/                 # FastAPI app, REST routers, SSE stream, auth, schemas
│   ├── worker/              # Async solver worker, job queue runner, travel-time adapter
│   ├── simulator/           # Deterministic Cairo order/event generator & sim_config.yaml
│   ├── copilot_gateway/     # Local LLM adapter, prompt builder, schema validator
│   └── web/                 # React + Vite + TypeScript + EN/AR dashboard
├── packages/
│   ├── core/                # Canonical domain models, event envelopes, geo/time utils, ports
│   ├── persistence/         # SQLAlchemy models, unit of work, Postgres/PostGIS repositories
│   ├── optimizer/           # Greedy baselines, OR-Tools VRPTW, rolling horizon, fallback, explain
│   └── forecasting/         # Leakage-safe features, splits, training, calibration, MLflow registry
├── data/                    # Acquisition scripts, provenance manifests, Solomon/golden benchmarks (raw data git-ignored)
├── evals/                   # 150-case copilot eval set, benchmark & evaluation runners
├── infra/                   # Docker Compose/Dockerfiles, Alembic migrations, CI deploy/backup, Prometheus/Grafana
├── docs/                    # Architecture, ADRs, API/domain contracts, licenses, file-by-file contracts
├── tests/                   # Load (Locust) and chaos/degraded-mode tests
├── AGENTS.md                # Mandatory rules and stop conditions for implementation agents
└── CHANGELOG.md             # Verified release history
```

---

## Getting Started

All 50 roadmap work packages (**P00 → P03 → Waves 1–7**) plus post-candidate UI/UX, RTL, WCAG 2 AA accessibility, and Docker Compose runtime hardening are implemented in this repository.

### Can I run the application?

**Yes.** Run `make demo-up` to start the full local Docker Compose stack (PostgreSQL/PostGIS, Alembic migrations, deterministic simulator seed, FastAPI with `dispatchiq-copilot`, async `OR-Tools VRPTW` worker, and Nginx-served web UI). Run `make eval` to execute the unified fixture evaluation harness (`O05` + `M07` + `C05`), and see [`docs/demo-gallery.md`](./docs/demo-gallery.md), [`docs/release-handover.md`](./docs/release-handover.md), and [`docs/runbook.md`](./docs/runbook.md) for visual walkthroughs, deployment, backup/restore, and launch procedures.

### Current Implementation Status

| Wave / Tasks | Status |
| --- | --- |
| Wave 0 (`P00`–`P03`) | Complete — license register, ADRs, `uv`/`pnpm` workspaces, domain/API/schema contracts, CI, local PostGIS Compose. |
| Wave 1 (`D01`–`D06`) | Complete — PostGIS migrations (`0001`–`0002`), Cairo geo fixture/scripts, geo/time utils, deterministic simulator & replay loader. |
| Wave 2 (`T01`–`T09`) | Complete — baseline dispatchers, travel-time provider, orders/dispatch/KPI/SSE APIs, worker queue, thin-slice web UI, local Compose demo, post-deploy smoke check (`infra/ci/smoke_check.py`). |
| Wave 3 (`O01`–`O05`) | Complete — OR-Tools VRPTW solver, invariants & Solomon smoke benchmarks, fallback ladder, rolling-horizon stability, O05 paired benchmark runner. |
| Wave 4 (`M01`–`M07`) | Complete — leakage-safe features/splits, seasonal-naive & LightGBM demand, travel-time & calibrated late-risk models, local registry & promotion gates, `/api/v1/forecast`, M06 insight report, M07 forecast-aware ablation. |
| Wave 5 (`U01`–`U06`, `T10`) | Complete — JWT RBAC & audit (`U05`), operational/scenario/audit/admin APIs (`T10`), full EN/AR RTL dashboard (`U01`–`U04`), Playwright E2E + axe + bundle/Lighthouse budgets (`U06`). |
| Wave 6 (`C01`–`C05`) | Complete — strict allowlist action schemas & 150-case EN/AR/Franco eval set, deterministic validator & Arabic-Indic resolver, Ollama/llama.cpp gateway & structured-form fallback, dry-run/confirm/60s-undo/audit API & web hooks, C05 bilingual eval runner. |
| Wave 6.5 (`E01`) | Complete — unified evaluation harness (`evals/run_all.py`, `make eval`). |
| Wave 7 (`R01`–`R06`) | Complete — redacted structured JSON logging, Prometheus `/metrics`, Grafana dashboard & alert rules, checksummed backup/restore drills, Locust load & chaos tests, pinned-SHA deploy/rollback automation, corner-case matrix (`docs/corner-cases.md`), runbook (`docs/runbook.md`), and handover package (`docs/release-handover.md`). |
| Post-RC Polish | Complete — Docker build hardening (`.dockerignore`, `dispatchiq-copilot` sync in `Dockerfile.api`), default `OR-Tools VRPTW` Compose solver mode (`DISPATCH_SOLVER_MODE=ortools_with_fallback`), live Overview 60-min forecast & one-click `Trigger re-plan`, dynamic Cairo store scoping, guarded local-demo RBAC role switcher (`X-Demo-Role`: `Dispatcher` / `Admin` / `Viewer`), full EN/AR RTL parity on Overview, WCAG 2 AA contrast & `<dl>`/label semantics fixes, and 4K Retina snapshots + 1080p HD demo video (`docs/demo-gallery.md`). |

### Local End-to-End Stack (`make demo-up`)

Start the full local stack (PostgreSQL/PostGIS, Alembic migrations, deterministic simulator seed + initial re-plan jobs, FastAPI, `OR-Tools VRPTW` worker with in-memory travel times, and Nginx-served web UI):

```bash
# Clean start (builds images, runs migrate + seed, waits for healthchecks)
make demo-up
# equivalent to: docker compose -f infra/docker/compose.yaml up --build --wait
```

All published ports bind to `127.0.0.1` only (`db`: `55432`, `api`: `8000`, `web`: `5173`). The API runs with `APP_ENV=local` and `LOCAL_DEMO_AUTH=true` (strictly rejected outside `APP_ENV=local` and disabled by default), enabling the topbar **Role Switcher (`Dispatcher` / `Admin` / `Viewer`)** via `X-Demo-Role` when no `Bearer` token is supplied. The worker defaults to `DISPATCH_SOLVER_MODE=ortools_with_fallback`.

Verify readiness and inspect the live application:

- **Dashboard (Live Mode):** `http://127.0.0.1:5173/overview?mode=live`
- **Dashboard (Interactive Prototype / Scenario Mode):** `http://127.0.0.1:5173/overview?mode=prototype`
- **OpenAPI / Swagger UI:** `http://127.0.0.1:8000/docs`
- **Liveness:** `http://127.0.0.1:8000/health` (`{"status":"ok"}`)
- **Readiness:** `http://127.0.0.1:8000/ready` (`{"status":"ready","database":"ok","worker_queue":"ok"}`)
- **Current Dispatch Plan:** `http://127.0.0.1:8000/api/v1/plan/current`
- **Orders:** `http://127.0.0.1:8000/api/v1/orders`
- **15-Minute H3 Forecast:** `http://127.0.0.1:8000/api/v1/forecast?horizon_minutes=120`
- **KPIs:** `http://127.0.0.1:8000/api/v1/kpis?from_utc=2026-12-13T00:00:00Z&to_utc=2026-12-14T00:00:00Z`

Re-run the deterministic seed idempotently (no duplicate runs, jobs, plans, or events), stop the stack, or reset all local volumes:

```bash
# Idempotent re-seed
make sim-day

# Stop containers (preserves local database volume)
make demo-down

# Destructive reset (stops containers and deletes postgres_data volume)
make demo-reset
```

### Offline Simulator Sample (D04)

From the repository root, generate a deterministic JSON sample without network or database access:

```bash
uv run --package dispatchiq-simulator python -m dispatchiq_simulator.cli --day 2026-12-13 --seed 1234 --scale small
```

The checked-in configuration samples points from the small local synthetic fixture and validates them against explicit bounds; it does not represent the full Cairo Governorate boundary. Travel times are configured estimates, not road routes, and simulator performance does not prove real-world performance. Use `--output <path>` to write the sample to a file, or `make sim-day` to persist a seeded day into the local PostGIS database.

### Workspace Quick-Start (Local Development & Quality Gates)

Prerequisites: Python `3.13` (`>=3.12,<3.14`), `uv`, Node `24`, and pnpm `10.10.0` (available locally through Corepack).

```bash
# Sync all Python workspace packages from uv.lock
uv sync --all-packages --locked

# Python lint, formatting check, strict type check, and tests
uv run ruff check .
uv run ruff format --check .
uv run mypy packages apps
uv run pytest

# Install web workspace dependencies
corepack pnpm install --frozen-lockfile

# Web lint, strict TypeScript check, unit tests, and bundle budget check
corepack pnpm lint
corepack pnpm typecheck
corepack pnpm test
corepack pnpm --filter @dispatchiq/web build
corepack pnpm --filter @dispatchiq/web check:budget
```

### Continuous Integration

The GitHub Actions workflow in [`.github/workflows/ci.yml`](./.github/workflows/ci.yml) runs on pushes and pull requests. It installs the Python version from `.python-version`, pnpm `10.10.0` from the root `package.json`, and Node `24`; then it runs `make setup`, validates the Compose configuration, and runs `make lint`. Before `make test`, CI starts the local PostGIS service and creates the dedicated `dispatchiq_test` database used by persistence integration tests.

### Database-Only Mode (`make db-up`)

If you are running Python/Node services directly on your host instead of the full `make demo-up` container stack, you can start just the local PostGIS database container. It uses local-only trust authentication bound to `127.0.0.1` (`55432` by default, configurable via `POSTGRES_PORT`, URL `postgresql://dispatchiq@127.0.0.1:55432/dispatchiq`); never reuse trust auth outside local development.

```bash
# Start PostGIS only and wait until its health check succeeds
make db-up
# equivalent to: docker compose -f infra/docker/compose.yaml up --wait db

# Stop containers while retaining the local data volume
make db-down

# Remove the database volume to reset local data (destructive)
docker compose -f infra/docker/compose.yaml down --volumes
```

### Persistence Migration Integration Tests

Alembic migrations are verified against a dedicated local `dispatchiq_test` database—never `dispatchiq` or any hosted database. Create it once:

```powershell
docker compose -f infra/docker/compose.yaml exec -T db createdb -U dispatchiq dispatchiq_test
```

Then run the migration checks and persistence integration tests from PowerShell:

```powershell
$env:DATABASE_URL = "postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_test"
uv run alembic -c infra/db/alembic.ini upgrade head
uv run alembic -c infra/db/alembic.ini check

$env:TEST_DATABASE_URL = "postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_test"
uv run pytest packages/persistence/tests -q
```

The persistence test guard rejects any target other than local `dispatchiq_test`. The migration tests exercise upgrade → downgrade → upgrade and leave the test database at the current migration head. Never use `downgrade` against a database containing data you need.

### Reading Order
1. [Visual Demo Gallery & 1080p Walkthrough](./docs/demo-gallery.md) — 12 4K Retina UI snapshots and Full HD product demo video
2. [Agent instructions](./AGENTS.md) — ownership boundaries, stop conditions, and PR rules
3. [Full project blueprint](./Quick-Commerce%20Dispatch%20Copilot%20Full%20Project%20Blueprint%20%28Free%20Stack%29.md) — product scope, corner cases, risk register, and roadmap (§14)
4. [Architecture overview](./docs/architecture.md) — runtime boundaries, invariants, and dependency direction
5. [Implementation contracts and file map](./docs/implementation-contracts.md) — exact file-by-file inputs, outputs, task ownership, and test requirements
6. [Domain and event contracts](./docs/contracts/domain-and-events.md) — canonical units, entities, event envelope, and error types
7. [HTTP API contract](./docs/contracts/api-contract.md) — endpoints, RFC 7807 errors, SSE format, and RBAC matrix
8. [Schema and migration contract](./docs/contracts/schema-and-migrations.md) — persistence tables, constraints, indexes, and retention
9. [Release handover](./docs/release-handover.md) & [Operations runbook](./docs/runbook.md) — launch checks, backup/restore drills, and degraded-mode procedures
10. [License register](./docs/licenses.md) & [ADR index](./docs/adr/README.md) — provider/licensing approvals

### Roadmap at a Glance

The detailed work packages and acceptance criteria are in [section 14 of the blueprint](./Quick-Commerce%20Dispatch%20Copilot%20Full%20Project%20Blueprint%20%28Free%20Stack%29.md#14-step-by-step-implementation-plan).

| Gate | Planned milestone |
| --- | --- |
| G1 | Repository foundations, local data setup, database schema, deterministic simulator |
| G2 | First local and deployed thin slice: simulated orders, baseline dispatch, API, map and KPIs |
| G3 | VRPTW optimizer, correctness tests, fallbacks and paired benchmark |
| G4 | Leakage-safe forecasting, model lifecycle and evidence-based insights |
| G5 | Full dashboard workflows, roles, Arabic/RTL and accessibility |
| G6 | Validated copilot proposals, dry-run confirmation and evaluation |
| G7 | Reliability, observability, backup/restore and security hardening |
| G8 | Release rehearsal, handover and launch review |

Gates are not complete until their acceptance checks have evidence; the table does not imply implementation progress.

### Repository Guide

- [Architecture](./docs/architecture.md) — planned runtime boundaries and dependency direction.
- [Implementation contracts](./docs/implementation-contracts.md) — file map, package ownership, inputs, outputs, and test expectations.
- [Domain and event contracts](./docs/contracts/domain-and-events.md) — shared entities, units, event envelope, and invariants.
- [API contract](./docs/contracts/api-contract.md) — planned HTTP endpoints, errors, authorization, and SSE behavior.
- [License register](./docs/licenses.md) — terms requiring review before using or distributing data, models, or hosted services.
- [Architecture decision records](./docs/adr/README.md) — decisions that must be approved before dependent implementation.
- [Agent instructions](./AGENTS.md) — implementation scope, safety rules, and handoff requirements.

---

## Assumptions and Limitations

- The first evaluation environment is a **simulator**, not a live quick-commerce operator. Calibration sources and assumptions must be documented; simulated outcomes cannot prove real-world savings.
- Address quality, traffic, weather, order mix, rider behavior, and special-event effects are approximations until validated with appropriately licensed, representative data.
- Free hosting and API tiers can sleep, change limits, or prohibit some commercial uses. Confirm current terms before relying on them or using this project for a client.
- Local model availability depends on the workstation and network tunnel. The dispatch product must retain non-LLM workflows when the copilot is unavailable.
- Solver and forecast targets are not guaranteed. Negative or mixed benchmark results should be reported honestly.
- Rider capacity is defined as both `max_orders` and `max_weight_g`; later optimizer work must enforce both limits.

## Licensing

No project license has been selected in the current scaffold. Until a `LICENSE` file is added, do not assume that this repository or its future code is licensed for reuse. Third-party datasets, map tiles, model weights, and hosted services have separate terms; check [the license register](./docs/licenses.md) before use or redistribution.

### Security & Local Data Rules
- Never commit `.env` files, API keys, raw OpenStreetMap extracts, generated travel-time matrices, trained model weights, or real personal data.
- [`.env.example`](./.env.example) lists required variable names only; populate secrets out of band after P00 provider decisions are approved.

## Contributing

The project is being implemented in small, dependency-ordered tasks so contributors can work without creating conflicting schemas or interfaces.

1. Read [AGENTS.md](./AGENTS.md), then the relevant architecture and contract documents.
2. Work only on the task assigned to you. Do not select another roadmap task or change another task's owned files.
3. If an input/output contract, provider decision, or prerequisite is missing, stop and report the exact blocker rather than guessing.
4. Add focused tests for behavior you introduce and run the commands required by the task.
5. Submit a pull request that includes the task ID, changed paths, observable behavior, exact validation results, limitations, and follow-up issues.

Pull requests should not claim a gate is complete based only on code being present; include evidence for the acceptance criteria. The integration owner resolves shared-file conflicts and merges to the protected branch.

## Acknowledgements

The planned project builds on open standards and tools across mapping, optimization, machine learning, web development, and geospatial data. Their use is subject to each project's license and service terms. Attribution requirements will be recorded in [`docs/licenses.md`](./docs/licenses.md) before data or services are used in a public deployment.
