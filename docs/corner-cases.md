# DispatchIQ Corner-Case Matrix & Verification Status (R05)

Every launch-critical corner case below maps to its owning package, automated test evidence,
and honest limitations. No item is marked verified without a checked-in test or drill.

| ID | Corner Case | Owner | Status | Automated Test / Evidence | Known Limitations |
| --- | --- | --- | --- | --- | --- |
| CC-01 | Swapped lat/lon or out-of-bounds Cairo coordinates | `packages/core` (D03) | Verified | `packages/core/tests/test_time_geo.py` | Initial bounds cover Cairo Governorate fixture per ADR-003. |
| CC-02 | Road-network snap > 150 m cutoff | `packages/core` (D03) | Verified | `packages/core/tests/test_time_geo.py` | Full live OSRM snap requires local OSM asset build (`D02`). |
| CC-03 | Naive timestamp / Egypt DST boundary | `packages/core` (D03) | Verified | `packages/core/tests/test_time_geo.py` | Internal storage is strictly UTC; display converts via `Africa/Cairo`. |
| CC-04 | Duplicate `Idempotency-Key` vs conflicting payload | `apps/api` (T03, T10, C04) | Verified | `apps/api/tests/unit/test_orders.py`, `test_copilot.py` | Copilot confirm idempotency is in-memory per process; move to DB table before multi-replica API. |
| CC-05 | Stale `expected_plan_version` concurrent edit (`409`) | `apps/api`, `apps/web` (T10, U03, C04, U06) | Verified | `apps/api/tests/unit/test_copilot.py`, `apps/web/tests/e2e/dispatch.spec.ts` | Requires user to reload latest plan before retrying. |
| CC-06 | Lowering rider capacity below picked-up load | `apps/api`, `apps/copilot_gateway` (T10, C02) | Verified | `apps/copilot_gateway/tests/unit/test_validate.py` | Enforces both `max_orders` and `max_weight_g` (P02). |
| CC-07 | Manually setting rider to `offline` | `apps/api`, `apps/copilot_gateway` (T10, C01, C02) | Verified | `apps/copilot_gateway/tests/unit/test_actions.py`, `test_validate.py` | `offline` is strictly telemetry-owned. |
| CC-08 | Picked-up orders frozen during rolling-horizon re-plan | `packages/optimizer` (O04) | Verified | `packages/optimizer/tests/test_rolling_fallback.py` | Re-plan stability penalty is configurable via admin settings. |
| CC-09 | OR-Tools solver timeout or infeasibility | `packages/optimizer` (O03, R03) | Verified | `packages/optimizer/tests/test_rolling_fallback.py`, `tests/chaos/test_degraded_modes.py` | Degraded badge is surfaced explicitly; never silent empty plan. |
| CC-10 | Two workers claiming the same re-plan job | `apps/worker`, `packages/persistence` (T04) | Verified | `packages/persistence/tests/test_repositories.py` | Uses PostgreSQL `FOR UPDATE SKIP LOCKED`. |
| CC-11 | SSE disconnect / expired cursor (`410 Gone`) | `apps/api`, `apps/web` (T05, T07) | Verified | `apps/web/tests/unit/live-updates.test.tsx` | Falls back to 5 s polling per ADR-006. |
| CC-12 | Forecast missing or stale artifact | `packages/forecasting`, `apps/api`, `apps/web` (M04, M05, U04) | Verified | `apps/web/tests/unit/u04-pages.test.tsx` | Surfaces `stale`/`missing`/`baseline_fallback` pill; never zero-fills silently. |
| CC-13 | Ambiguous entity (two riders named "Ahmed") | `apps/copilot_gateway` (C01, C02, C05) | Verified | `apps/copilot_gateway/tests/unit/test_validate.py`, `evals/tests/test_copilot_eval.py` | Always returns `clarify` with candidate list; never guesses. |
| CC-14 | Prompt injection in order notes / raw SQL / skip confirmation | `apps/copilot_gateway` (C02, C03, C05) | Verified | `apps/copilot_gateway/tests/unit/test_validate.py`, `test_parse.py`, `evals/tests/test_copilot_eval.py` | Untrusted text is isolated inside `<UNTRUSTED_ENTITY_DATA>` delimiters. |
| CC-15 | Local workstation / Ollama PC offline | `apps/copilot_gateway`, `apps/api` (C03, C04, R03) | Verified | `apps/copilot_gateway/tests/integration/test_providers.py`, `tests/chaos/test_degraded_modes.py` | Falls back to remote API (if configured) then structured-form fallback. |
| CC-16 | Viewer attempting mutations / audit / admin settings | `apps/api`, `apps/web` (U05, U04, U06) | Verified | `apps/web/tests/e2e/auth.spec.ts`, `apps/api/tests/unit/test_copilot.py` | Server-side RBAC is authoritative; UI guards are convenience only. |
| CC-17 | CSV spreadsheet formula injection in exports | `apps/web` (U03, U04) | Verified | `apps/web/tests/unit/u04-pages.test.tsx` | Leading `=`, `+`, `-`, `@` prefixed with `'`. |
| CC-18 | Corrupted DB backup or accidental restore to prod | `infra/ci` (R02) | Verified | `infra/ci/tests/test_backup_restore.py` | SHA-256 mismatch aborts restore; non-local host blocked without explicit flag. |
