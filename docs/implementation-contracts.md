# Implementation Contracts and File-by-File Map

## Purpose and status

This document is the handoff contract for implementation agents. It describes the intended project structure and the input, output, responsibility, and test evidence for each planned runtime/configuration file. The physical directory scaffold exists, but files represented only by `.gitkeep` are not implemented modules. Implement them in the task order from section 14 of the main blueprint; do not generate every placeholder at once.

The main blueprint is the source of product scope. This document and the linked domain/API contracts are the source of implementation behavior. Where a provider, license, or business choice is still marked **P00**, do not assume a value; the project lead must resolve it and record an ADR first.

The target filenames below assume **uv** for the Python workspace and **pnpm** for the web workspace. P00 must confirm those package-manager choices; if either changes, update the tree and file contracts before P01. Python support follows the blueprint's Python 3.11-or-newer requirement; the exact CI/runtime pin is a P00/P01 decision.

## Global interface rules

1. **One owner per responsibility:** core owns domain values/rules; persistence owns SQL; API owns HTTP/auth mapping; worker owns asynchronous execution; optimizer owns plan construction; simulator owns synthetic event generation; web owns presentation; copilot owns interpretation/proposal only.
2. **No hidden conversions:** UTC timestamps, GeoJSON coordinate order, grams, seconds, meters, UUID IDs, and statuses follow [domain-and-events.md](./contracts/domain-and-events.md). Conversion happens once at a named boundary and is tested.
3. **Errors are part of outputs:** each public function documents expected typed failures. API routes map them to [api-contract.md](./contracts/api-contract.md); workers preserve safe failure codes and job IDs. Unexpected errors are logged with correlation IDs and are never reported as success.
4. **Side effects are explicit:** pure domain/optimizer/feature functions take data and return data. Database writes, network calls, model loads, and filesystem access happen only in the named adapters/services.
5. **Every important result is reproducible:** simulator and benchmark input include a config version and seed; model input includes data/config/code hashes; plan output records source plan/version, event watermark, solver/version, and settings.
6. **Application services coordinate, they do not redefine domain rules:** service functions load data through ports/adapters, call core logic, validate results, and persist the outcome. They do not duplicate business rules in routers.
7. **No files outside this map without review:** if an implementation needs a new module, update this map and get the integration owner's approval before adding it. Generated files and external datasets are not source files.

## Target structure

```text
dispatchiq/
  AGENTS.md
  README.md
  .env.example
  .gitignore
  pyproject.toml
  uv.lock
  Makefile
  package.json
  pnpm-workspace.yaml
  pnpm-lock.yaml
  CHANGELOG.md
  .github/workflows/ci.yml
  apps/
    api/pyproject.toml
    api/src/dispatchiq_api/
      __init__.py routers/__init__.py services/__init__.py
      main.py settings.py dependencies.py auth_dependencies.py schemas.py observability.py
      routers/{orders,riders,dispatch,stream,forecasts,scenarios,audit,auth,admin,health,metrics,copilot}.py
      services/{orders,plans,riders,scenarios,audit,auth,admin,forecasts,copilot}.py
      tests/unit/{test_orders,test_dispatch,test_operations,test_forecasts,test_auth,test_copilot}.py
      tests/integration/{test_api_contract,test_sse,test_worker_handoff}.py
    worker/pyproject.toml
    worker/src/dispatchiq_worker/{__init__,main,runner,handlers,plan_handler,travel_time,settings,observability}.py
      tests/unit/{test_runner,test_travel_time}.py
      tests/integration/test_plan_handler.py
    simulator/
      pyproject.toml
      sim_config.yaml
      src/dispatchiq_simulator/{__init__,config,generate,events,persist,seed_demo,cli}.py
      tests/unit/{test_config,test_generate,test_events}.py
      tests/integration/test_persist.py
    copilot_gateway/pyproject.toml
    copilot_gateway/src/dispatchiq_copilot/
      {__init__,main,providers,prompts,parse,validate,actions,service,settings}.py
      tests/unit/{test_parse,test_validate}.py
      tests/integration/{test_providers,test_service}.py
    web/
      package.json index.html vite.config.ts tsconfig.json vitest.config.ts playwright.config.ts eslint.config.js lighthouserc.json
      src/{main.tsx,App.tsx,router.tsx,i18n.ts,styles.css}
      src/api/{client.ts,types.ts,sse.ts}
      src/components/{AppShell,ConnectionStatus,ErrorState,LoadingState,ConfirmDialog}.tsx
      src/features/overview/{OverviewPage.tsx,useOverview.ts}
      src/features/map/{MapPage.tsx,MapCanvas.tsx,useMapData.ts}
      src/features/orders/{OrdersPage.tsx,OrdersTable.tsx,useOrders.ts,exportOrders.ts}
      src/features/riders/{RidersPage.tsx,RidersTable.tsx,useRiders.ts}
      src/features/forecast/{ForecastPage.tsx,ForecastChart.tsx,useForecast.ts}
      src/features/scenarios/{ScenariosPage.tsx,ScenarioForm.tsx,ScenarioComparison.tsx,useScenarios.ts}
      src/features/insights/{InsightsPage.tsx,useInsights.ts}
      src/features/health/{HealthPage.tsx,useHealth.ts}
      src/features/audit/{AuditPage.tsx,AuditTable.tsx,useAudit.ts}
      src/features/settings/{SettingsPage.tsx,useSettings.ts}
      src/features/copilot/{CopilotDrawer.tsx,ProposalCard.tsx,PlanDiff.tsx,useCopilot.ts}
      src/locales/{en,ar}.json
      tests/unit/{api-client,locale,orders,copilot}.test.ts
      tests/e2e/{auth,dispatch,rtl,cold-start}.spec.ts
  packages/
    core/pyproject.toml
    core/src/dispatchiq_core/{__init__,models,events,errors,ports,time,geo,settings}.py
    persistence/pyproject.toml
    persistence/src/dispatchiq_persistence/
      __init__.py {db,models,simulation_runs,unit_of_work}.py
      repositories/__init__.py {orders,riders,plans,events,jobs,audit,forecasts,scenarios}.py
    optimizer/pyproject.toml
    optimizer/src/dispatchiq_optimizer/
      {__init__,contracts,baseline,ortools_solver,rolling_horizon,fallback,validation,explain,benchmark}.py
    forecasting/pyproject.toml
    forecasting/src/dispatchiq_forecasting/
      {__init__,features,dataset,baselines,train_demand,train_travel_time,train_late_risk,calibration,evaluate,registry,inference}.py
    core/tests/{test_models,test_events,test_time_geo}.py
    persistence/tests/{test_migrations,test_repositories}.py
    optimizer/tests/{test_baseline,test_solver_invariants,test_rolling_fallback,test_solomon_smoke}.py
    forecasting/tests/{test_features,test_dataset_splits,test_demand,test_travel_time_risk,test_evaluate,test_registry_inference}.py
  infra/
    deploy/
    docker/{compose.yaml,Dockerfile.api,Dockerfile.worker,Dockerfile.simulator,Dockerfile.web}
    db/{alembic.ini,migrations/env.py,migrations/versions/}
    ci/{deploy,backup,restore}.py
    prometheus/{prometheus.yml,alert-rules.yml}
    grafana/dashboards/
  data/{README.md,manifests/,scripts/{fetch_cairo_osm,build_routing_asset}.py,raw,processed,benchmarks/{solomon,golden}}/
  evals/{copilot_150.jsonl,run_dispatch_benchmark.py,run_forecast_ablation.py,run_copilot_eval.py,run_all.py,reports/{benchmark,copilot,ablation,unified}/,tests/{test_forecast_ablation,test_copilot_eval,test_run_all}.py}
  tests/load/locustfile.py
  notebooks/eda/dispatch_insights.ipynb
  tests/chaos/test_degraded_modes.py
  docs/
    architecture.md implementation-contracts.md runbook.md corner-cases.md
    licenses.md insight-report.md
    contracts/{domain-and-events.md,api-contract.md}
    model-cards/{demand,travel-time,late-risk}.md
    api/openapi.yaml adr/ user-guide/
```

`tests/` may be split into further files when a package grows, but tests must stay beside the package they validate. A test file must test observable behavior and cite its source package; do not add one-line tests that only restate constants or library behavior.

## Task-to-path ownership map

The section 14 task IDs in the blueprint are authoritative. This map reserves paths so agents do not edit the same module. A task may add a focused test under its listed package's `tests/` directory. Any unlisted shared-file change needs integration-owner approval.

| Task IDs | Owned paths |
| --- | --- |
| P00 | `docs/licenses.md`, accepted records under `docs/adr/`; provider/product approval only |
| P01 | root and member `pyproject.toml` files, `uv.lock`, root/web `package.json`, `pnpm-workspace.yaml`, `pnpm-lock.yaml`, `.gitignore`, `.env.example`, Python package `__init__.py` markers |
| P02 | `packages/core/src/dispatchiq_core/{models,events,errors,ports}.py`, `apps/api/src/dispatchiq_api/schemas.py`, `docs/contracts/`, `docs/api/openapi.yaml` |
| P03 | `Makefile`, `.github/workflows/ci.yml`, `infra/docker/`, API/worker settings and DB-only dependency wiring |
| D01 | `packages/persistence/`, `infra/db/` |
| D02 | `data/scripts/`, `data/manifests/`, raw-data fixtures, geo acquisition tests |
| D03 | `packages/core/src/dispatchiq_core/{geo,time}.py` and corresponding tests |
| D04 | `apps/simulator/sim_config.yaml`, simulator `config.py`, `generate.py`, `events.py`, generator CLI path and tests |
| D05 | simulator `persist.py`, persistence CLI integration, data-quality/replay tests |
| D06 | `data/README.md` and simulator/geography attribution and limitations documentation; does not approve provider terms |
| T01 | `packages/optimizer/src/dispatchiq_optimizer/baseline.py` and baseline tests |
| T02 | `apps/worker/src/dispatchiq_worker/travel_time.py` and travel-time adapter tests |
| T03 | API `routers/orders.py`, `services/orders.py`, order route/service tests |
| T04 | API `routers/dispatch.py`, `services/plans.py`; worker `main.py`, `runner.py`, `handlers.py`, `plan_handler.py`; job/plan integration tests |
| T05 | API `routers/stream.py` and SSE integration tests; uses the existing SSE rules in `docs/contracts/api-contract.md` |
| T06 | `apps/web/index.html`, Vite/TypeScript config, `src/main.tsx`, `App.tsx`, initial `router.tsx`, `src/api/`, mock adapter and shell smoke tests |
| T07 | initial `apps/web/src/features/overview/` and `features/map/` thin-slice views |
| T08 | `Makefile` demo targets and local-demo integration/seed verification; coordinate with P03 for Compose edits |
| T09 | provider-specific deployment files under `infra/deploy/` (create only after P00 approval), deployment smoke docs |
| O01 | `packages/optimizer/src/dispatchiq_optimizer/{contracts,ortools_solver,explain}.py` |
| O02 | optimizer invariants/property tests and `test_solomon_smoke.py`; benchmark acquisition documentation only |
| O03 | `packages/optimizer/src/dispatchiq_optimizer/fallback.py`, degraded-result contract tests |
| O04 | `packages/optimizer/src/dispatchiq_optimizer/rolling_horizon.py`, event-replay tests |
| O05 | optimizer `benchmark.py`, `test_benchmark.py`, `evals/run_dispatch_benchmark.py`, benchmark reports |
| M01 | forecasting `features.py`, `dataset.py`, split/feature tests and golden-set metadata |
| M02 | forecasting `baselines.py`, `train_demand.py`, demand tests/reports |
| M03 | forecasting `train_travel_time.py`, `train_late_risk.py`, `calibration.py`, their tests/reports |
| M04 | forecasting `registry.py`, artifact manifest/schema, `docs/model-cards/{demand,travel-time,late-risk}.md`, promotion tests |
| M05 | forecasting `inference.py`; API `routers/forecasts.py`, `services/forecasts.py`, forecast tests |
| M06 | `notebooks/eda/dispatch_insights.ipynb` and `docs/insight-report.md` |
| M07 | `evals/run_forecast_ablation.py`, `evals/tests/test_forecast_ablation.py`, `evals/reports/ablation/` |
| U01 | web `src/app/`, `router.tsx` localization integration, `i18n.ts`, `styles.css`, `components/AppShell.tsx`, locale JSON |
| U02 | web overview/map feature files, `ConnectionStatus.tsx`, map/replay browser tests |
| U03 | web `features/orders/`, `features/riders/`, table/export/action tests |
| U04 | web `features/forecast/`, `scenarios/`, `insights/`, `health/`, `audit/`, `settings/` and their page tests |
| U05 | API `auth_dependencies.py`, `routers/auth.py`, `services/auth.py`, auth/role security tests; deployment Access config coordinated with T09 |
| T10 | API `routers/riders.py`, `scenarios.py`, `audit.py`, `admin.py`, `health.py`; `services/riders.py`, `services/admin.py` and matching tests |
| U06 | `apps/web/tests/e2e/`, `apps/web/lighthouserc.json`, accessibility/Lighthouse/Playwright config; coordinate CI edits with P03 |
| C01 | copilot `actions.py`, `evals/copilot_150.jsonl`, action-schema/dataset tests |
| C02 | copilot `validate.py`, deterministic validator tests |
| C03 | copilot `providers.py`, `settings.py`, gateway health/provider integration tests |
| C04 | API `routers/copilot.py`, `services/copilot.py`; web `features/copilot/`; confirmation/audit integration tests |
| C05 | `evals/run_copilot_eval.py`, `evals/tests/test_copilot_eval.py`, copilot evaluation/adversarial tests, `evals/reports/copilot/` |
| E01 | `evals/run_all.py`, `evals/tests/test_run_all.py`, `evals/reports/unified/`, Makefile `eval` target (coordinate with integration owner) |
| R01 | API/worker `observability.py`, API `routers/metrics.py`, `infra/prometheus/`, `infra/grafana/`, alert tests |
| R02 | `infra/ci/backup.py`, `infra/ci/restore.py`, backup/restore runbook and non-production restore tests |
| R03 | `tests/load/locustfile.py`, `tests/chaos/test_degraded_modes.py`, security test configuration and reports |
| R04 | `infra/ci/deploy.py`, release/rollback automation and smoke tests |
| R05 | `docs/corner-cases.md`, `docs/runbook.md` |
| R06 | release notes, client handover docs, final measured reports and sign-off record |

Some tasks deliberately touch different phases of a file (for example P03 creates local infrastructure and T08 later adds the seed/demo target). The task dependency must be complete before the later owner edits it. Never assign those tasks concurrently.

## File contracts

For code files, **input** means the typed data/config/dependency supplied by its caller; **output** means its return value or intentional side effect. Tests are required outputs of implementation, not optional follow-up.

### Repository, contributor, and build files

| File | Input | Output / responsibility | Owner / task |
| --- | --- | --- | --- |
| `AGENTS.md` | task ID, repository state, this contract | Read-first sequence, scope boundaries, stop conditions, and handoff format | Project lead; already scaffolded |
| `README.md` | approved product scope and verified commands | Status, honest data limitations, setup/run/test/deploy links; never claim an unimplemented command works | Platform/docs; already scaffolded, update with P01/P03 |
| `.gitignore` | repository artifact policy | Excludes credentials, local data, generated models, caches, build output; keeps deliberate fixtures/docs | Platform; already scaffolded |
| `.env.example` | P00-approved environment variable names | Names and safe local defaults only; no credential values | Platform; already scaffolded; update when settings are added |
| root `pyproject.toml` | P00 Python/package-manager decision and workspace members | uv workspace, shared dev tools, lint/type/test configuration; application dependencies remain in member manifests | Platform P01; generated tooling must be pinned |
| member `pyproject.toml` files under `apps/{api,worker,simulator,copilot_gateway}` and `packages/{core,persistence,optimizer,forecasting}` | package-owned runtime/development dependencies and entry points | independently installable typed package/app metadata; no provider credentials | P01 creates; task owner changes only its manifest after dependency approval |
| `uv.lock` | all member manifests and selected Python index | reproducible resolved Python graph; generated by uv | integration owner regenerates after approved manifest changes; never hand-edit |
| root `package.json` | selected Node/package manager and workspace scripts | `dev`, `build`, `lint`, `typecheck`, `test` orchestration; no app runtime code | Platform P01 |
| `pnpm-workspace.yaml` | chosen workspace directories | Declares web workspace(s) only | Platform P01 |
| `pnpm-lock.yaml` | package manifests | Reproducible frontend dependency graph; generated | Platform P01; never hand-edit |
| `Makefile` | available local tools and package commands | Stable `setup`, `lint`, `test`, `sim-day`, `bench`, and documented optional targets; failures propagate nonzero | Platform P03 |
| `.github/workflows/ci.yml` | push/PR event, lockfiles, test commands | Installs pinned dependencies and runs lint/type/unit/contract tests; PR fails on any required check | Platform P03; only one owner edits workflow |
| `CHANGELOG.md` | merged user-visible changes and release tags | Chronological release notes with an Unreleased section; no unmeasured performance claims | Project lead/release owner |

### Shared core package

| File | Input | Output / responsibility | Required tests |
| --- | --- | --- | --- |
| Python package `__init__.py` files listed in the tree | no runtime input | package markers; expose only deliberately stable public types, with no I/O/import side effects | import smoke test; package import does not connect to DB/model/network |
| `packages/core/src/dispatchiq_core/models.py` | validated primitive values | Canonical Store, Rider, Order, Assignment, Plan, Forecast, DispatchProblem, DispatchPlan, and ID/value models; immutable where practical; Rider capacity semantics must be frozen by P02 first | Required fields, units, agreed capacity constraint, enum validation, invalid/missing values |
| `.../events.py` | typed event type, actor, aggregate, timestamps, payload | Versioned event envelope and event payload models; validation and serialization | UTC, schema version, required payload, duplicate-key semantics |
| `.../errors.py` | domain failure context | Typed domain exceptions/codes without HTTP or SQL concepts | Stable codes and safe string representation |
| `.../ports.py` | application-level method signatures | Protocols for persistence, clock, travel-time provider, and job/result boundary; no adapter implementation | Static type checks and minimal protocol fakes |
| `.../time.py` | aware datetime, configured timezone | UTC normalization, bucket alignment, and local display conversion | Naive rejection, DST transitions, bucket boundaries |
| `.../geo.py` | named point or GeoJSON, configured bounds/H3 resolution | validated point, bounds result, snap request/result, zone ID; routing remains an adapter | coordinate swap/bounds, 150 m threshold, H3 round trip |
| `.../settings.py` | environment/config values | typed validated common settings; secret values masked from repr/logging | missing/invalid config and secret redaction |
| `packages/core/tests/test_models.py` | good/bad domain fixtures | proves invariants and state transitions | exact errors, no silent coercion |
| `.../test_events.py` | event fixtures and duplicate/out-of-order cases | proves envelope validation and replay identity | duplicate idempotency, invalid payload/version |
| `.../test_time_geo.py` | time/coordinate boundary fixtures | proves timezone and geo behavior | DST, lon/lat order, bounds, snap cutoff |

### Persistence package and migrations

| File | Input | Output / responsibility | Required tests |
| --- | --- | --- | --- |
| `packages/persistence/src/dispatchiq_persistence/db.py` | validated DB URL and pool settings | engine/session factory, lifecycle, readiness probe | isolated test DB, failed connection surfaced |
| `.../models.py` | core domain definitions | ORM table mapping only; no business policy | metadata constraints and mapping round trips |
| `.../unit_of_work.py` | session factory | transaction begin/commit/rollback boundary shared by services | commit, rollback, nested failure |
| `.../simulation_runs.py` | typed `SimulationRunInput` (run metadata, core stores/riders/orders/events) | transactional simulation-run persistence, exact-retry idempotency, conflict detection, and `run_id` replay queries | first load, identical retry, conflicting metadata/content, rollback, replay |
| `.../repositories/orders.py` | order/event IDs and typed order data | idempotent order/event reads and writes | duplicate retry, conflict, transaction atomicity |
| `.../repositories/riders.py` | rider IDs/store/status updates | rider projections and status/capacity persistence | invalid reference and concurrent update |
| `.../repositories/plans.py` | validated immutable plan and expected version | versioned plan read/write/current pointer | monotonic version, stale compare-and-set |
| `.../repositories/events.py` | event envelope/cursor | append-only event write, replay query, watermark | duplicate key, ordering, cursor |
| `.../repositories/jobs.py` | job request, lease, worker ID | atomic claim/heartbeat/complete/fail and retry state | concurrent workers cannot double-claim |
| `.../repositories/audit.py` | authenticated actor and action record | append-only, role/store-scoped audit query | actor attribution, no secret payloads |
| `.../repositories/forecasts.py` | zone/bucket/model version | forecast upsert/query with freshness | duplicate version, missing/stale records |
| `.../repositories/scenarios.py` | isolated scenario ID, base plan version | scenario input/result persistence; never current-plan writes | prove scenario data cannot mutate live plan |
| `infra/db/alembic.ini` | migration database URL from environment | migration tool configuration without committed secrets | config uses env and errors on missing URL |
| `infra/db/migrations/env.py` | ORM metadata and migration connection | repeatable migration context | offline/online migration checks if supported |
| `infra/db/migrations/versions/0001_initial_schema.py` | empty Postgres/PostGIS database | stores, riders, orders, assignments, events, forecasts, plans, audit, jobs/scenarios and constraints | upgrade, downgrade, upgrade again |
| `infra/db/migrations/versions/0002_simulation_runs.py` | migrated `0001_initial_schema` database | `simulation_runs` metadata table and nullable `simulation_run_id` foreign keys/indexes (`RESTRICT`) on `stores`, `riders`, `orders`, and `events` | upgrade, downgrade, upgrade again |
| `packages/persistence/tests/test_migrations.py`, `test_repositories.py`, `test_simulation_runs.py` | disposable PostGIS test database | migration and repository integration evidence | idempotency, transactions, locks, geometry, timestamps, simulation-run replay |

Migration files are append-only after merge. Never edit an applied migration to fix new behavior; add a new forward/reversible migration and test the full sequence.

### Optimizer package

| File | Input | Output / responsibility | Required tests |
| --- | --- | --- | --- |
| `packages/optimizer/src/dispatchiq_optimizer/contracts.py` | canonical core `DispatchProblem`/`DispatchPlan` and matrix conventions | optimizer-only configuration and solver result/protocol types; must not redeclare core domain models | interface validation and seconds/index semantics |
| `.../baseline.py` | dispatch snapshot and travel costs | deterministic nearest-rider and fixed-zone/FCFS plans | hand-calculated assignments, infeasible capacity, ties |
| `.../ortools_solver.py` | validated problem/config | bounded OR-Tools solution or explicit timeout/failure result | capacity, shift, time windows, dropped orders, timeout |
| `.../rolling_horizon.py` | current plan, event batch, rider positions, decision time | next problem/plan with picked-up stops frozen and stability penalty | freeze, cancellation, stale event, non-flapping |
| `.../fallback.py` | solver result/failure and prior plan | valid incumbent/heuristic/prior plan with degraded status and reason | every fallback branch, no fake success |
| `.../validation.py` | candidate plan and source problem | `valid` or explicit invariant violations; no persistence side effects | property-based uniqueness, P02-approved capacity rule, shift/order |
| `.../explain.py` | selected assignment, alternatives, constraints | explanation with cost delta, slack, and binding constraint IDs | every explanation value derives from source result |
| `.../benchmark.py` | paired results from identical replay inputs | per-day metrics, paired differences, confidence intervals, Wilcoxon result and runtime metadata | fixed seed replay and hand-computed small statistics fixture |
| `packages/optimizer/tests/test_baseline.py` | deterministic scenarios | expected baseline decisions and metric values | unavailable rider, equal cost, unassigned |
| `.../test_solver_invariants.py` | generated small problems and invalid plans | invariant validator/property results | Hypothesis seed reproducibility |
| `.../test_rolling_fallback.py` | event traces and solver failure injections | freeze/stability/fallback behavior | timeout, no solution, all paths fail |
| `packages/optimizer/tests/test_benchmark.py` | fixed metric arrays and tiny replay | verified paired-statistics output | hand-computed paired-statistics fixture |
| `data/benchmarks/solomon/README.md` | chosen benchmark source/license | acquisition steps, attribution, instance subset/format | source/license reviewed; no unlicensed data committed |
| `packages/optimizer/tests/test_solomon_smoke.py` | small licensed test instances | bounded solver-quality regression output | deterministic tolerance, runtime recorded |
| `evals/run_dispatch_benchmark.py` | event log/config hashes, seeds, baseline and optimizer selectors | machine-readable benchmark report plus reproducibility metadata | same seed repeats; no report when an input run fails |
| `evals/reports/benchmark/` | fixed event logs/configs/seeds | generated benchmark reports, paired differences and intervals | generated outputs are not hand-edited |

### Forecasting package

| File | Input | Output / responsibility | Required tests |
| --- | --- | --- | --- |
| `packages/forecasting/src/dispatchiq_forecasting/features.py` | as-of event history, zone/time/calendar/weather features | leakage-safe feature rows and feature version | offline/serving agreement, no future columns |
| `.../dataset.py` | event records, simulator config, split cutoffs | time-ordered training/validation/golden folds with data hash | at least four rolling folds, no future leakage |
| `.../baselines.py` | zone/bucket history | seasonal-naive prediction and metrics | missing/new zone, zero-heavy values |
| `.../train_demand.py` | demand feature folds and model config | demand model artifact plus run metadata; no promotion decision | seed reproducibility and seasonal-naive comparison |
| `.../train_travel_time.py` | route/time features and time-ordered labels | travel-time quantile model artifact and run metadata | no future features; quantile outputs ordered |
| `.../train_late_risk.py` | order slack, route, rider and as-of features | calibrated late-risk model artifact and run metadata | time split and calibration checks |
| `.../calibration.py` | held-out predictions and labels | calibration transform/threshold plus reliability report | fit only on validation data, never golden test |
| `.../evaluate.py` | predictions, labels, fold metadata | WAPE/MASE/coverage/calibration report with denominators | zero denominator, time aggregation, calibration |
| `.../registry.py` | artifact, model card, gate results | immutable version/pointer; promotion only after all gates pass | rejected candidate cannot replace champion |
| `.../inference.py` | versioned feature row and pinned artifact | typed prediction plus model/version/freshness metadata | missing/corrupt artifact reported, no silent zeros |
| `packages/forecasting/tests/test_features.py`, `test_dataset_splits.py`, `test_demand.py`, `test_travel_time_risk.py`, `test_evaluate.py`, `test_registry_inference.py` | fixed synthetic event fixture and shifted leakage fixtures | feature, split, model, evaluation, promotion, serving evidence | offline/online contract and no promotion on regression |
| `notebooks/eda/` | versioned synthetic dataset reference | exploratory analysis only, re-runnable; production calculations live in package scripts | notebook clean-run check; no hidden local paths |
| `docs/insight-report.md` | generated evaluation/EDA outputs with run IDs | honest written findings, uncertainty, limitations, reproduction commands | every displayed number traces to a report artifact |
| `evals/run_forecast_ablation.py` | identical event logs/configs/seeds, forecast/travel-time/late-risk artifact versions, greedy and no-signal/signal-enabled optimizer selectors | per-day paired differences, confidence intervals, methodology, negative/inconclusive status, and reproducibility metadata | fixed-seed repeatability; no report when a variant fails; predictions only as-of decision time |
| `evals/tests/test_forecast_ablation.py` | tiny fixed replay fixtures and fake forecast artifacts | ablation selector, as-of alignment, paired-difference and failed-run behavior evidence | deterministic values and no live model/network dependency |
| `evals/reports/ablation/` | generated variant results and fixed configs/seeds | generated forecast-ablation reports | generated outputs are not hand-edited |

N-HiTS/QLoRA are optional follow-ups. They must not block seasonal-naive/LightGBM, baseline copilot, or the working thin slice.

### Simulator package

| File | Input | Output / responsibility | Required tests |
| --- | --- | --- | --- |
| `apps/simulator/sim_config.yaml` | approved simulator parameters | versioned assumptions: geography, store/rider counts, demand profiles, baskets, promises, travel noise, calendar, seed | schema validation and parameter bounds |
| `apps/simulator/src/dispatchiq_simulator/config.py` | YAML path and environment overrides | typed config with explicit config hash | missing/unknown keys and invalid values |
| `.../generate.py` | config, date, seed, geography fixture | deterministic stores/riders/orders and schedule inputs | same seed identical, distinct seed changes data |
| `.../events.py` | generated entities and simulated timeline | ordered typed event envelopes with stable IDs | event sequence, UTC, idempotency |
| `.../persist.py` | event batches and persistence port | transactional load result with accepted/rejected counts and reason codes | duplicate replay, partial invalid batch policy |
| `.../cli.py` | CLI args (`day`, seed, scale, output/load mode) | machine-readable run summary and exit code; no hidden database default | help, validation, deterministic tiny run |
| `.../seed_demo.py` | CLI args (`day`, seed, scale) + `DATABASE_URL` | idempotently persists one deterministic demo day and enqueues initial `trigger="simulator"` re-plan jobs + `plan.replan_requested` events | idempotent retry, event/job linkage, missing `DATABASE_URL` |
| `apps/simulator/tests/unit/test_config.py`, `test_generate.py`, `test_events.py`; `tests/integration/test_persist.py` | tiny fixture config | generator/persistence/CLI verification without downloading data | CI never needs network or full Cairo extract |

### FastAPI application

| File | Input | Output / responsibility | Required tests |
| --- | --- | --- | --- |
| `apps/api/src/dispatchiq_api/main.py` | validated settings and dependency providers | app factory, lifespan, router/middleware registration | app starts with fakes; lifespan closes resources |
| `.../settings.py` | environment | validated API settings and safe redacted representation | missing/invalid settings fail early |
| `.../dependencies.py` | request/app state | typed DB unit of work, request ID, and service dependencies | overrides work in tests; no global session leak |
| `.../auth_dependencies.py` | verified identity claims and route policy | typed principal/role authorization dependency | missing/invalid identity denied; role scope tested |
| `.../schemas.py` | JSON request bodies and core results | API-specific DTO conversion; never duplicate domain rules | serialization examples match OpenAPI |
| `.../routers/orders.py` | HTTP request/auth headers | validates and calls order service; maps typed outcomes to status/problem details | contract tests for ingest/list/detail |
| `.../routers/riders.py` | HTTP request/principal | list/read rider endpoints and validated operational mutation calls | viewer/dispatcher/admin permissions |
| `.../routers/dispatch.py` | re-plan/current plan/job requests | enqueue/read plan operations; no solver import or long solve | returns promptly, version conflict |
| `.../routers/stream.py` | store, event cursor, auth | resumable SSE stream and heartbeats | reconnect, expiry, authorization |
| `.../routers/forecasts.py` | zone/time/horizon query | forecast response with freshness/model version | empty/stale/invalid range |
| `.../routers/scenarios.py` | scenario create/run/read request | isolated scenario job/status/results | scenario never writes current plan |
| `.../routers/audit.py` | filters/cursor/principal | role-scoped audit records | forbidden/redacted behavior |
| `.../routers/auth.py` | trusted identity/token adapter | current user/role info; no token echo | expired/invalid principal |
| `.../routers/admin.py` | allowlisted setting patch/principal | admin-only config update and version | forbidden role, audit, invalid config |
| `.../routers/health.py` | process and dependency probes | liveness/readiness only; liveness does not depend on database | DB down means readiness fails |
| `.../routers/metrics.py` | internal scrape request and registered metrics | low-cardinality Prometheus exposition; no user/entity IDs | unavailable in public context unless deployment ADR permits |
| `.../observability.py` | request/job context and approved measurements | structured redacted logs, request correlation, metrics registration | secrets/prompt/customer text never emitted |
| `.../routers/copilot.py` | typed user instruction/proposal confirmation | proposal/dry-run/confirm path; never direct model mutation | idempotency, stale version, forbidden role |
| `.../services/orders.py` | validated order DTO, idempotency key, unit of work | domain event/projection result | boundary error propagation, atomicity |
| `.../services/plans.py` | re-plan trigger/current version | job creation, plan read, event publication | idempotent enqueue and conflict |
| `.../services/riders.py` | rider ID, permitted change, principal, expected plan version | validated state change and audit/event result | capacity with picked-up load, role and stale-version checks |
| `.../services/scenarios.py` | base plan plus scenario parameters | isolated job/result | no writes to live-plan repository |
| `.../services/audit.py` | actor/action/before-after refs | safe audit append/query coordination | redact secrets/free-text |
| `.../services/auth.py` | verified identity claims | application principal/roles | deny unknown roles |
| `.../services/admin.py` | allowlisted setting patch and admin principal | versioned config update and audit result | reject unknown keys and invalid values |
| `.../services/forecasts.py` | zone/time range | query and freshness status | missing model/data explicit |
| `.../services/copilot.py` | prompt, principal, version | proposal -> validator -> dry-run; confirmation invokes permitted application command | model output cannot bypass validator |
| `apps/api/tests/unit/test_orders.py`, `test_dispatch.py`, `test_operations.py`, `test_forecasts.py`, `test_auth.py`, `test_copilot.py` | service/router fakes | isolated API behavior evidence | typed errors, auth mapping, previews and idempotent application |
| `apps/api/tests/integration/test_api_contract.py`, `test_sse.py`, `test_worker_handoff.py` | Compose test DB and app | migration, API, worker handoff, SSE and role contracts | run as part of CI where feasible |
| `docs/api/openapi.yaml` | approved DTO schemas and routes | versioned public contract used by frontend generation/verification | CI detects drift from app |

### Worker application

| File | Input | Output / responsibility | Required tests |
| --- | --- | --- | --- |
| `apps/worker/src/dispatchiq_worker/settings.py` | environment | validated worker limits, lease, polling, solver timeout | invalid timeout/concurrency rejected |
| `.../main.py` | settings, dependencies | process entry point and graceful shutdown | starts/stops with fake adapters |
| `.../runner.py` | worker ID, job-store port | claim/lease/heartbeat/dispatch loop | lease loss, shutdown, no double processing |
| `.../handlers.py` | typed job and consistent DB snapshot | route to re-plan/scenario handler; typed success/failure result | unknown job fails explicitly |
| `.../plan_handler.py` | plan job, snapshot, matrix provider, optimizer | validated immutable versioned plan and emitted events | timeout, stale snapshot, invalid plan |
| `.../travel_time.py` | named locations, graph/matrix version, provider config | bounded integer-seconds matrix plus source/version metadata; unreachable pairs are explicit | offline fake provider tests for bounds, unreachable and max size |
| `.../observability.py` | worker/job/solver context and approved measurements | structured logs and low-cardinality worker/solver metrics | request/job correlation; no high-cardinality labels |
| `apps/worker/tests/unit/test_runner.py`, `test_travel_time.py`, `tests/integration/test_plan_handler.py` | test DB or deterministic ports | claim/rerun/handler integration evidence | retries idempotent and prior plan retained |

### Copilot gateway

| File | Input | Output / responsibility | Required tests |
| --- | --- | --- | --- |
| `apps/copilot_gateway/src/dispatchiq_copilot/settings.py` | environment | model endpoint, model name, request limits/timeouts; secret fields masked | missing/unsafe configuration |
| `.../main.py` | authenticated request and provider wiring | gateway health and typed proposal endpoint | auth, request limits, offline health |
| `.../providers.py` | normalized prompt/schema | provider response or typed timeout/unavailable error | fake provider for timeout/malformed/offline |
| `.../prompts.py` | untrusted user text plus separately delimited trusted facts | bounded prompt; untrusted entity text cannot become instructions | injection fixtures remain quoted/untrusted |
| `.../parse.py` | raw model output | typed action/clarification/refusal or parse error | malformed JSON, extra keys, wrong schema |
| `.../actions.py` | discriminator and validated arguments | allowlisted versioned action types; no execution functions | disallowed action rejected |
| `.../validate.py` | parsed action, current entity snapshot, principal/plan version | validated proposal or explicit clarify/refuse response | unknown/ambiguous entity, role, range, stale version |
| `.../service.py` | user request and read-only context | proposal/read-only explanation; calls API only for permitted preview reads | never calls mutation endpoint before confirmation |
| `apps/copilot_gateway/tests/unit/test_parse.py`, `test_validate.py`, `tests/integration/test_providers.py`, `test_service.py` | fake providers, labeled cases, injection strings | safety/availability evidence | PC-off fallback and no side effects |
| `evals/copilot_150.jsonl` | authored, reviewed synthetic examples across English, Arabic, Franco-Arabic, and mixed input | exactly 150 labeled records with category/locale/expected intent, expected typed result, and adversarial/injection/direct-mutation cases | schema validator, category/locale counts, no personal data |
| `evals/run_copilot_eval.py` | labeled cases, model/provider, prompt/schema versions, mode (`fixture` or `live`) | per-category and per-locale scores for schema validity, exact action match, entity resolution, clarification/refusal correctness, unsafe-action refusal, ambiguous clarification, fallback rate, latency, and cost per proposal; hashes; fixture CI mode and local live mode | fixture mode is deterministic; live mode labels model-unavailable failures instead of reporting success; no state mutation |
| `evals/tests/test_copilot_eval.py` | fixture cases/outputs, malformed outputs, ambiguous/adversarial/injection inputs, failing provider fake | guardrail metric, locale breakdown, fallback, stale-version, and report-hash tests | deterministic and no live LLM dependency |
| `evals/reports/copilot/` | model/prompt/schema/eval-set hashes and fixture/live mode label | generated evaluation reports | output generated by command, not manually edited |

### Evaluation and evidence harness

| File | Input | Output / responsibility | Required tests |
| --- | --- | --- | --- |
| `evals/run_all.py` | explicit config/seed inputs, selected component runners (`run_dispatch_benchmark.py`, `run_forecast_ablation.py`, `run_copilot_eval.py`), mode (`fixture` or opt-in `live` where applicable), and output directory | generated `report.json` plus `report.md` containing git commit SHA, config/input hashes, seeds, component report hashes, dispatch and forecasting metrics with paired differences/intervals where applicable, copilot safety/accuracy metrics, explicit negative/inconclusive outcomes, synthetic-data disclosure, limitations, and reproduction command; exits nonzero without a success-shaped report when any input/component fails | fixed-seed fixture report reproduces identical metrics/hashes; missing or failing component exits nonzero with no success report; fixture and live evidence are labeled separately; no hard-coded metrics |
| `evals/tests/test_run_all.py` | tiny component runners, fixed fixture reports, and a failing runner | unified report schema, hashing, aggregation, failure-propagation, and mode-labeling evidence | deterministic; no live model, DB, or network dependency |
| `evals/reports/unified/` | generated report ID with component report hashes | versioned unified reports in JSON and Markdown | generated by command; never hand-edited |
| `Makefile` (`eval` target only) | fixed fixture invocation of `uv run python evals/run_all.py` with documented arguments | convenience target that never defaults to live model calls or network requirements | exits nonzero when the harness fails; edit coordinated with integration owner/P03 |

### Web application

| File or directory | Input | Output / responsibility | Required tests |
| --- | --- | --- | --- |
| `apps/web/package.json` | chosen frontend stack | scripts/dependencies for this app | lockfile and scripts verified |
| `apps/web/index.html` | Vite entry | accessible root element and metadata | build smoke |
| `apps/web/vite.config.ts` | env and build config | dev server/build configuration without secrets | production build |
| `apps/web/tsconfig.json` | source files | strict type-check configuration | `typecheck` passes |
| `apps/web/vitest.config.ts` | unit test source and environment | deterministic component/unit test runner | test discovery and coverage settings verified |
| `apps/web/playwright.config.ts` | local/CI base URL and browser settings | bounded end-to-end browser runs with traces on failure | no production URL default |
| `apps/web/eslint.config.js` | TS/React source | frontend lint rules aligned with CI | lint fails on type-unsafe/unused patterns |
| `apps/web/lighthouserc.json` | built app URL and agreed Lighthouse profile | machine-checkable load/performance budgets | same recorded mid-range profile; fails when budget is exceeded |
| `apps/web/src/main.tsx` | HTML root | mounts app/providers once | render smoke |
| `.../App.tsx` | router and global providers | application root, error boundary | error boundary/route smoke |
| `.../router.tsx` | auth state and route definitions | role-aware pages and not-found handling | role/navigation behavior |
| `.../i18n.ts` | locale catalogs and saved language preference | translation lookup, document `lang`/`dir`, Arabic RTL setup | key parity and direction switch |
| `.../styles.css` | approved theme tokens, design breakpoints, Tailwind entry | global accessible base styles, theme variables and RTL-safe defaults | contrast/focus styles and build check |
| `.../api/client.ts` | typed request, auth/session, API base URL | typed response or surfaced problem-details error; abort support | timeout, 401, 409, 422, offline |
| `.../api/types.ts` | OpenAPI contract | generated/checkable TypeScript DTO types; no manually divergent duplicate interfaces | CI regenerates or checks for drift |
| `.../api/sse.ts` | event cursor and API client | reconnecting event subscription with deduplication/polling fallback | disconnect/replay/dedupe |
| `.../components/AppShell.tsx` | navigation, locale, principal | responsive shell, route outlet, keyboard flow | desktop/tablet keyboard test |
| `.../components/ConnectionStatus.tsx` | server timestamp, last event, API status | explicit live/stale/disconnected/waking state | stale state not shown as live |
| `.../components/ErrorState.tsx` | typed safe error/retry | user-facing error and retry action | retry and accessible label |
| `.../components/LoadingState.tsx` | expected page shape | skeleton matching layout | accessibility snapshot |
| `.../components/ConfirmDialog.tsx` | action summary and consequences | cancel/confirm result; no mutation itself | keyboard and cancel behavior |
| `.../features/overview/OverviewPage.tsx`, `useOverview.ts` | KPI/plan DTOs and API client | overview cards/trends/alerts plus query/loading/error state | empty/no-data and stale states |
| `.../features/map/MapPage.tsx`, `MapCanvas.tsx`, `useMapData.ts` | map style, viewport, plan/rider/order/forecast DTOs | WebGL map layers, selection/replay, legend, and bounded viewport query | 1,500 orders/60 riders performance target |
| `.../features/orders/OrdersPage.tsx`, `OrdersTable.tsx`, `useOrders.ts`, `exportOrders.ts` | cursor-paginated orders and mutation APIs | searchable table, filters, risk/ETA, safe CSV export | cursor, RTL, long names, viewer restrictions, CSV escaping |
| `.../features/riders/RidersPage.tsx`, `RidersTable.tsx`, `useRiders.ts` | rider DTOs and mutation proposal flow | status/load/routes/shift and confirmation path | permission/conflict cases |
| `.../features/forecast/ForecastPage.tsx`, `ForecastChart.tsx`, `useForecast.ts` | zone forecast intervals | charts and actual-vs-predicted | missing buckets and accessible summary |
| `.../features/scenarios/ScenariosPage.tsx`, `ScenarioForm.tsx`, `ScenarioComparison.tsx`, `useScenarios.ts` | isolated scenario API | run/save/compare without live mutation | scenario isolation |
| `.../features/insights/InsightsPage.tsx`, `useInsights.ts` | generated report API/static report | measured charts and traceable report links | no fabricated/default metrics |
| `.../features/health/HealthPage.tsx`, `useHealth.ts` | health/metrics status | system health and degraded badges | missing telemetry |
| `.../features/audit/AuditPage.tsx`, `AuditTable.tsx`, `useAudit.ts` | role-scoped audit API | searchable audit table/export | permissions and redaction |
| `.../features/settings/SettingsPage.tsx`, `useSettings.ts` | admin settings DTOs | validated admin-only settings UI | viewer/dispatcher denied |
| `.../features/copilot/CopilotDrawer.tsx`, `ProposalCard.tsx`, `PlanDiff.tsx`, `useCopilot.ts` | instruction/proposal/dry-run/confirm APIs | persistent drawer, typed proposal, diff, confirmation | cancel, stale version, duplicate confirm |
| `.../locales/en.json`, `.../locales/ar.json` | UI translation keys | English/Arabic strings and direction metadata | key parity and RTL tests |
| `apps/web/tests/unit/api-client.test.ts`, `locale.test.ts`, `orders.test.ts`, `copilot.test.ts` | API fakes, translation fixtures, component props | typed error/auth/retry, locale parity, table states, proposal confirmation evidence | Vitest; no live service required |
| `apps/web/tests/e2e/auth.spec.ts`, `dispatch.spec.ts`, `rtl.spec.ts`, `cold-start.spec.ts` | Compose URL, synthetic fixture, test principals | login, map, confirm, conflict, RTL, and wake/retry journeys | Playwright in CI |

### Infrastructure, data, and operational documentation

| File or directory | Input | Output / responsibility | Owner / acceptance |
| --- | --- | --- | --- |
| `infra/docker/compose.yaml` | local env, pinned images, health checks | local Postgres/PostGIS, API, worker, simulator, web; optional routing/MLflow profiles only by ADR | P03; one documented local startup and readiness |
| `infra/docker/Dockerfile.api` | API source/lockfile | minimal non-root API image | reproducible build and health probe |
| `infra/docker/Dockerfile.worker` | worker/optimizer source/lockfile | minimal non-root worker image | no API request process in solver image |
| `infra/docker/Dockerfile.simulator` | simulator/core source | one-shot/stream simulator image | deterministic command/exit code |
| `infra/docker/Dockerfile.web` | web source/lockfile | static frontend build/runtime | no secrets in bundle |
| `infra/prometheus/prometheus.yml` | service scrape targets | low-cardinality scrape config | target health verified |
| `infra/prometheus/alert-rules.yml` | metrics and approved thresholds | plan age/solver/error/storage alerts | test alert firing in staging |
| `infra/grafana/dashboards/` | metrics | versioned operational dashboards | imported dashboard shows required signals |
| `infra/ci/` | deploy/backup/test scripts | bounded scripts with explicit inputs and nonzero failure | no destructive production defaults |
| `infra/ci/deploy.py` | selected provider config, commit/image digest, environment | staged deploy result and health-check evidence; no embedded credential | P00 provider ADR, simulated health-failure/rollback test |
| `infra/ci/backup.py` | approved DB target, destination and retention config | backup plus checksum/manifest; failure exits nonzero | restore-compatible backup and secret-free logs |
| `infra/ci/restore.py` | backup manifest and explicitly named non-production DB target | restored DB and integrity report | must refuse production target unless a separately approved runbook process |
| `infra/deploy/` | P00-approved provider choice and credentials injected by host | provider-specific deployment configuration only; never imported by domain code | no provider-specific file before P00 approval |
| `data/scripts/fetch_cairo_osm.py` | approved source URL, extract version, destination | local extract plus provenance manifest/checksum; never downloads in CI | missing/invalid input fails clearly; license/source is recorded |
| `data/scripts/build_routing_asset.py` | local extract, approved routing profile, bounds and output format | graph or precomputed matrix plus metadata manifest, chosen by P00 ADR | deterministic small fixture, CRS/matrix units and unreachable pairs |
| `data/README.md` | approved sources/licenses/config | acquisition, generated-data, retention, and git-ignore instructions | reproducible small fixture |
| `data/manifests/` | source terms and deterministic asset checksums | small tracked provenance manifests, no credentials or private URLs | license and retrieval/transform metadata present |
| `data/raw/` | externally sourced extracts | local-only source inputs; never git-tracked | matching tracked provenance manifest exists |
| `data/processed/` | raw source plus transformation version | local/cache derived assets; provenance lives in `data/manifests/` | deterministic checksum; assets not committed |
| `data/benchmarks/` | licensed benchmark sources | small test fixtures or download instructions | license, attribution, version recorded |
| `data/benchmarks/golden/` | fixed generated evaluation seed/config | immutable golden replay metadata and event fixture | tests verify hash; changes require review |
| `docs/licenses.md` | source URLs, licenses, date checked, usage context | verified license/terms register and restrictions | P00 and pre-launch reviews |
| `docs/architecture.md` | accepted ADRs and service boundaries | current runtime/dependency diagram and invariants | remains consistent with dependency direction and code |
| `docs/adr/README.md` and numbered ADRs | specific decision request and evidence | accepted/rejected decision with consequences, alternatives and owner | P00 decisions accepted before dependent implementation |
| `docs/corner-cases.md` | section 12 and implemented tests | status, owner, test link, handling/limitation | no complete status without evidence |
| `docs/runbook.md` | alerts/failure modes/restore steps | diagnosis, mitigation, escalation, rollback | rehearsal evidence |
| `docs/insight-report.md` | generated analysis artifacts | measured conclusions and limits | every number traces to a run |
| `docs/model-cards/{demand,travel-time,late-risk}.md` | training/evaluation run IDs, data scope, intended use and limitations | versioned model cards with metrics, risks, owner and retraining trigger | values match logged run; no unsupported generalization |
| `docs/user-guide/` | tested UI flows | dispatcher/admin walkthroughs | screenshots match current release |
| `notebooks/eda/dispatch_insights.ipynb` | versioned synthetic data reference and package functions | exploratory, re-runnable analysis notebook; production calculations remain in packages | clean-run check; no hidden local paths or production logic |
| `evals/reports/{benchmark,copilot,ablation,unified}/` | versioned benchmark/model/coprocessor run metadata | generated reports with hashes | no hand-edited values |
| `tests/load/locustfile.py` | staging URL, test principal, workload profile | load results for 50 dashboard clients and 500 orders/minute target | no production default; report resource/latency/error percentiles |
| `tests/chaos/test_degraded_modes.py` | isolated Compose services and failure-injection switches | verified worker/DB/LLM/SSE fallback behavior and evidence | must reject production endpoints and clean up injected faults |

## Public function and module I/O checklist

Before an agent marks a module done, its code review must answer:

- What exact typed input does each public function accept? Are units, timezone, optionality, bounds, and ownership explicit?
- What exact return type/result state is produced for normal, empty, degraded, and failure cases?
- Which side effects occur, at what transaction boundary, and what idempotency/version key prevents duplicates?
- Which errors are expected and typed? Which unexpected failures are logged and surfaced?
- What proves output correctness: unit, property, contract, integration, or browser test?
- Can a fixed fixture/config/seed reproduce the result?
- Does the file depend only on the allowed lower-level packages in `architecture.md`?

## First implementation sequence

1. Project lead resolves P00 and records provider/tool/license decisions.
2. P01 creates the package/workspace manifests and formatter/type/test commands.
3. P02 implements core models and the versioned domain/API contracts. Review and freeze these before parallel coding.
4. P03 creates local Compose and CI from actual service health behavior.
5. Implement persistence migrations and repositories; then simulator and data-quality gate.
6. Implement baselines and travel-time port, then API/worker thin slice.
7. Implement mocked frontend shell in parallel with backend only after OpenAPI fixtures are frozen.
8. Complete local end-to-end before cloud deployment. Follow the remaining gates and acceptance criteria in section 14 of the blueprint.

## Scaffold note

The directory markers do not imply that manifests, endpoints, migrations, tests, Compose, model files, evaluation records, or workflows are ready. Each implementation task must create the files it owns, meet the contract above, and provide test evidence before dependent tasks begin.
