# DispatchIQ Operational Runbook (R05)

Maps every Prometheus alert (`infra/prometheus/alert-rules.yml`) and runtime failure mode to
diagnosis, immediate mitigation, recovery, and escalation steps.

---

## 1. High API Error Rate (`DispatchIQHighAPIErrorRate`)

- **Trigger:** 5xx error rate > 5% for 3 minutes.
- **Diagnosis:**
  1. Probe `GET /health` (process liveness) and `GET /ready` (DB + worker queue).
  2. Inspect structured JSON logs filtered by `level=ERROR` and `request_id` (no secrets/prompts are logged).
- **Mitigation:**
  - If `/ready` shows `database="unavailable"`: verify PostgreSQL/PostGIS host reachability, connection pool exhaustion, or free-tier sleep/quota limits.
  - If regression followed a recent deploy: run `infra/ci/deploy.py` rollback to `previous_good_sha`.
- **Recovery:** Confirm `/ready` returns HTTP `200` (`status="ready"`) and 5xx rate returns below 1%.

## 2. Frequent Solver Fallback (`DispatchIQFrequentSolverFallback`)

- **Trigger:** `dispatchiq_solver_fallback_total` increases > 5 times in 15 minutes.
- **Diagnosis:**
  1. Check `reason` label (`timeout_incumbent`, `heuristic_fallback`, `prior_plan_retained`, `travel_time_fallback`).
  2. Inspect open order count and `solver_time_limit_ms` via `GET /api/v1/admin/settings` (admin role).
- **Mitigation:**
  - If OR-Tools is consistently timing out under burst load, temporarily switch `solver_mode` to `greedy_only` via `PATCH /api/v1/admin/settings` (audited) or redeploy with `--force-greedy-fallback`.
- **Recovery:** Verify worker solve durations stabilize and restore `ortools_with_fallback`.

## 3. Re-Plan Job Failures (`DispatchIQReplanJobFailures`)

- **Trigger:** `dispatchiq_replan_jobs_total{status="failed"}` > 3 in 10 minutes.
- **Diagnosis:**
  1. Inspect worker structured logs by `job_id` and `correlation_id`.
  2. Check `/ready` for `worker_queue` status and verify worker container/process is running.
- **Mitigation:**
  - Restart the worker process; atomic `FOR UPDATE SKIP LOCKED` leases prevent double-processing.
  - Previous valid published plans remain active until a new valid plan succeeds.

## 4. Copilot Gateway Unavailable (`DispatchIQCopilotStructuredFallbackSpike`)

- **Trigger:** `fallback_mode="structured_form"` > 10 times in 15 minutes.
- **Diagnosis:**
  1. Probe gateway `GET /health` — check whether local Ollama/llama.cpp on the GPU workstation or Cloudflare Tunnel is offline.
- **Mitigation:**
  - **No dispatch outage occurs:** Dispatchers continue using the Orders, Riders, and Scenarios screens or the structured command form.
  - Restart Ollama (`127.0.0.1:11434`) and Cloudflare Tunnel on the workstation, or enable a permitted remote fallback API in gateway env vars.

## 5. Database Backup & Restore Drill (R02)

- **Create verified backup:**
  ```bash
  export DATABASE_URL="postgresql://..."
  uv run python infra/ci/backup.py --backup-dir ./backups --retain-days 14
  ```
- **Run non-production restore drill:**
  ```bash
  export TARGET_DATABASE_URL="postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_restore_test"
  uv run python infra/ci/restore.py --backup-file ./backups/dispatchiq_<timestamp>.dump
  ```
- **Guardrail:** `restore.py` verifies the SHA-256 manifest before running `pg_restore` and refuses non-local hosts unless `--allow-non-local` is explicitly passed.

## 6. Emergency Rollback (R04)

- Deploy a known-good pinned commit SHA and verify readiness:
  ```bash
  uv run python infra/ci/deploy.py --environment production \
    --target-sha <previous_good_sha> --previous-good-sha <previous_good_sha>
  ```
- Never run destructive `alembic downgrade` against a database containing data you need; prefer forward-compatible rollback or restore from a verified `R02` backup.
