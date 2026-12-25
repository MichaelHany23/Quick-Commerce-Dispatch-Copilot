# DispatchIQ Release Candidate & Client Handover Package (R06)

## 1. Gate Completion & Pre-Launch Checklist

| Gate | Milestone | Status | Evidence / Verification |
| --- | --- | --- | --- |
| **G1** | Foundations, PostGIS schema, Cairo geo fixture, deterministic simulator | Complete | `P00`–`P03`, `D01`–`D06`, Alembic migrations `0001`–`0002`, CI green |
| **G2** | Thin vertical slice (baselines, API, worker, SSE, map, local Compose, T09 deploy smoke) | Complete | `T01`–`T09`, `make demo-up`, `infra/ci/smoke_check.py` |
| **G3** | OR-Tools VRPTW solver, invariants, Solomon smoke, fallback ladder, rolling horizon, O05 benchmark | Complete | `O01`–`O05`, `evals/run_dispatch_benchmark.py` |
| **G4** | Leakage-safe forecasting, LightGBM/travel-time/late-risk, registry, `/forecast`, M06 insights, M07 ablation | Complete | `M01`–`M07`, `docs/insight-report.md`, `evals/run_forecast_ablation.py` |
| **G5** | Full EN/AR RTL dashboard, RBAC (U05), T10 APIs, Playwright E2E, axe a11y, 300 KB bundle budget | Complete | `U01`–`U06`, `T10`, 101 Vitest + 9 Playwright/axe tests, 158.35 KB gzip JS shell |
| **G6** | Guardrailed Copilot (allowlist, 150-case EN/AR/Franco set, validator, gateway/fallback, dry-run/confirm/60s undo, C05 eval) | Complete | `C01`–`C05`, `evals/copilot_150.jsonl`, `evals/run_copilot_eval.py` |
| **Wave 6.5** | Unified evaluation harness (`evals/run_all.py`, `make eval`) | Complete | `E01`, `evals/tests/test_run_all.py` |
| **G7** | Observability (`/metrics`, Grafana, alerts), backup/restore, Locust load + chaos drills, deploy/rollback, runbook & corner cases | Complete | `R01`–`R05`, `docs/corner-cases.md`, `docs/runbook.md` |
| **G8** | Release candidate checklist, demo rehearsal script, 72-hour watch plan, handover | Ready for Sign-off | This document (`R06`) |

---

## 2. Important Scope, Synthetic-Data & Licensing Disclosures

- **Synthetic Data Only:** All orders, riders, dark stores, demand histories, and benchmark/insight numbers in this release are generated from the deterministic Greater Cairo simulator (`apps/simulator/sim_config.yaml`). Simulated improvements do **not** prove real-world operational savings.
- **Commercial Hosting & Model Review:** Before commercial or client-production use, the project lead must verify current terms in [`docs/licenses.md`](./licenses.md) for hosting providers, map tiles, OpenStreetMap ODbL attribution, and chosen LLM weights (Qwen / Ollama / llama.cpp).
- **Explicitly Out of Scope:** Real payment processing, live rider mobile apps, real-time GPS hardware ingestion, multi-tenant billing, and formal uptime SLAs.

---

## 3. Demo Rehearsal Checklist (Run Twice Before Client Demo)

1. Start local or staging stack (`make demo-up` or pinned staging URL) and verify `GET /health` (`200 ok`) and `GET /ready` (`200 ready`).
2. Verify all three RBAC roles (`viewer`, `dispatcher`, `admin`):
   - Viewer: read-only Overview, Map, Forecast, Scenarios; denied Audit Log and Admin Settings.
   - Dispatcher: can confirm order priority / rider availability / Copilot proposals with `Idempotency-Key` and plan-version checks; denied Admin Settings.
   - Admin: can read and update allowlisted solver settings via `/settings` with audit logging.
3. Demonstrate **English LTR ↔ Arabic RTL** live switch across Overview, Orders, Scenarios, and System Health.
4. Demonstrate **Guardrailed Copilot**:
   - Dry-run preview → explicit confirmation → before/after audit record → 60-second undo (and offline PC structured-form fallback).
5. Generate release-commit unified report:
   ```bash
   make eval
   ```
6. Record a 5-minute fallback demo video in case free-tier hosting sleeps or workstation tunnel drops during the live presentation.

---

## 4. Cost & Provider Migration Note

- **Initial Free/Hybrid Stack:** Static frontend on Cloudflare Pages, FastAPI/worker on lightweight container host, PostgreSQL/PostGIS on Neon/Supabase/self-hosted Postgres, local GPU workstation behind Cloudflare Tunnel for optional LLM inference.
- **Production Upgrade Path:** Move to managed PostgreSQL/PostGIS with automated PITR backups, always-on API + worker replicas (with shared Redis/Postgres-backed copilot proposal store), dedicated OSRM routing instance, and managed Prometheus/Grafana/Sentry.

---

## 5. First 72-Hour Post-Launch Watch Schedule

- **Named Owner:** Project Lead / Integration Owner (fill name before sign-off)
- **Checkpoints (T+1h, T+6h, T+24h, T+48h, T+72h):**
  - Verify `/health`, `/ready`, and Grafana dashboard (`infra/grafana/dashboards/dispatchiq-overview.json`).
  - Confirm zero unresolved Severity-1 issues and zero unhandled 5xx spikes.
  - Run one `R02` backup + non-production restore drill (`infra/ci/backup.py` & `infra/ci/restore.py`).
  - Archive the release-commit unified evaluation report (`evals/reports/unified/`).
