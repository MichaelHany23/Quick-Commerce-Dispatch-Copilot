# Changelog

User-visible changes are recorded here. Entries describe behavior that is implemented and verified; do not write future roadmap items as shipped changes or include unmeasured performance claims.

## Unreleased

- Implemented Waves 0–7 across all 50 planned roadmap packages (`P00`–`P03`, `D01`–`D06`, `T01`–`T10`, `O01`–`O05`, `M01`–`M07`, `U01`–`U06`, `C01`–`C05`, `E01`, `R01`–`R06`):
  - PostGIS persistence schema, Alembic migrations (`0001`–`0002`), and deterministic Greater Cairo simulator & replay loader.
  - FastAPI runtime, PostgreSQL `FOR UPDATE SKIP LOCKED` async worker, SSE event stream with reconnect/polling fallback, and JWT RBAC (`viewer`, `dispatcher`, `admin`) with append-only audit logging.
  - OR-Tools VRPTW optimizer, rolling-horizon stability & freeze controls, degraded fallback ladder, Solomon smoke benchmarks, and O05 paired benchmark harness.
  - Leakage-safe forecasting pipelines (seasonal-naive, LightGBM demand, travel-time quantile correction, calibrated late-risk), local model registry, `/api/v1/forecast`, M06 insight report, and M07 forecast-aware ablation.
  - Bilingual English/Arabic (RTL) React + Vite operations console (Overview, Live Map, Orders, Riders, Forecast, Scenarios, Insights, System Health, Audit Log, Admin Settings, Copilot) with Playwright E2E, axe accessibility checks, and 300 KB gzipped JS shell budget gate.
  - Guardrailed Operations Copilot (strict allowlist action schemas, 150-case EN/AR/Franco/Mixed eval set, deterministic validator & Arabic-Indic entity resolver, Ollama/llama.cpp gateway with structured-form fallback, dry-run/confirm/60s-undo/audit API & web hooks, and C05/E01 evaluation harnesses).
  - Production reliability & launch package: redacted structured JSON logging, low-cardinality Prometheus `/metrics`, Grafana dashboard & alert rules, checksummed backup/restore drills, Locust load & chaos resilience tests, pinned-SHA deploy/rollback automation, corner-case matrix, operational runbook, and client handover guide.
