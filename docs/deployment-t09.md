# T09 — First Deployment, Smoke Check, and Manual Rollback Procedure

> **Status:** Deployment automation, smoke checks, and rollback runbook are ready in the repository. Live cloud provisioning and secret injection are performed out-of-band by the project lead after reviewing provider terms (ADR-001).

## Target Free-Tier Architecture (ADR-001)

| Component | Target Host | Network Exposure |
|---|---|---|
| **PostGIS Database** | Neon (PostgreSQL 16 + PostGIS) | Private/TLS only; never exposed on `0.0.0.0` |
| **API (`apps/api`)** | Render / Fly.io (`infra/docker/Dockerfile.api`) | Public HTTPS only (behind Cloudflare Access if enabled) |
| **Worker (`apps/worker`)** | Render / Fly.io background worker (`infra/docker/Dockerfile.worker`) | **No public inbound ports** |
| **Web (`apps/web`)** | Cloudflare Pages (`corepack pnpm build` → `apps/web/dist`) | Public HTTPS CDN |

## Required Out-of-Band Secrets & Environment Variables

Configure these ONLY in the provider's secret store (never commit `.env`, tokens, or DB URLs):

- **API:**
  - `APP_ENV=production` (**never** set `LOCAL_DEMO_AUTH=true` in production; startup fails closed with `ValueError`)
  - `DATABASE_URL=postgresql+psycopg://...` (TLS `sslmode=require`)
  - `JWT_SECRET=<32+ char random secret>`
  - `JWT_ISSUER=dispatchiq`, `JWT_AUDIENCE=dispatchiq-api`, `JWT_MAX_TTL_S=3600`
  - `CORS_ALLOWED_ORIGINS=https://<your-cloudflare-pages-domain>`
- **Worker:**
  - `DATABASE_URL=postgresql+psycopg://...`
  - `DISPATCH_BOUNDS_MIN_LATITUDE=30.0`, `DISPATCH_BOUNDS_MIN_LONGITUDE=31.2`, `DISPATCH_BOUNDS_MAX_LATITUDE=30.1`, `DISPATCH_BOUNDS_MAX_LONGITUDE=31.3`
  - `DISPATCH_SOLVER_MODE=ortools_with_fallback` (can be flipped to `greedy_only` for instant solver rollback)
  - `SOLVER_TIMEOUT_MS=6000`
- **Web (Cloudflare Pages build env):**
  - `VITE_API_BASE_URL=https://<your-api-domain>`
  - `VITE_OVERVIEW_MODE=live`

## Deployment & Verification Sequence

1. **Pin release commit:** Record the exact git commit SHA (`git rev-parse HEAD`).
2. **Run database migrations safely (one-shot job before routing traffic):**
   ```bash
   uv run alembic -c infra/db/alembic.ini upgrade head
   ```
3. **Deploy API, Worker, and Web** tied to the pinned commit SHA.
4. **Run the read-only post-deployment smoke check:**
   ```bash
   SMOKE_BEARER_TOKEN="<short-lived-viewer-jwt>" \
     uv run python infra/ci/smoke_check.py \
       --api-url https://<your-api-domain> \
       --web-url https://<your-web-domain>
   ```
   Confirm exit code `0` and that:
   - `/health` and `/ready` return `200` (`database: ok`, `worker_queue: ok`)
   - unauthenticated `/api/v1/orders` returns `401`
   - `/api/v1/auth/me` does NOT echo the bearer token
   - web root returns `200` HTML.
5. **Configure external uptime probe** hitting `GET https://<your-api-domain>/health` every 5 minutes.

## Manual Rollback Procedure

1. **Solver-only degradation (no redeploy required):**
   - Set `DISPATCH_SOLVER_MODE=greedy_only` on the worker service and restart the worker.
2. **Application rollback:**
   - Re-deploy the previous known-good commit SHA / container image tag on API, Worker, and Cloudflare Pages.
   - Re-run `infra/ci/smoke_check.py` to confirm recovery.
3. **Database schema policy:**
   - Migrations are forward-only/expand-contract; never run destructive `alembic downgrade` against a live database with production data without a verified snapshot backup first (see `R02`).
