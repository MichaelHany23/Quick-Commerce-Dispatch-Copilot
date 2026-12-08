# Architecture Decision Records

Record a consequential decision before implementation depends on it. Use one short numbered Markdown file per decision, with: status (`proposed`, `accepted`, `superseded`), date, context, decision, alternatives, consequences, owner, and review trigger.

Create and accept these decisions during P00/P02:

1. Python/Node versions, Python and JavaScript package managers, monorepo workspace layout.
2. Postgres/PostGIS schema ownership, migration tool, event/idempotency and retention rules.
3. Routing mode for the first thin slice (local OSRM or precomputed matrix) and route-matrix limits.
4. Deployment/database/auth/map/weather/model providers after license and free-tier verification.
5. Authentication/session model and store/tenant scoping.
6. SSE cursor retention and polling fallback behavior.
7. Model artifact format, location, and champion-promotion rules.

Do not treat an unaccepted ADR as permission to implement its proposed choice. Keep cloud account IDs, tokens, private URLs, and other secrets out of ADRs.
