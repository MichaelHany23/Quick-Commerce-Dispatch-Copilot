# Implementation Agent Instructions

This repository is a scaffold for DispatchIQ. The project blueprint is the product brief; the contracts linked below are the implementation source of truth. The runtime has not been implemented yet.

## Read before changing code

1. `README.md` for current status and setup expectations.
2. `docs/architecture.md` for service boundaries and data flow.
3. `docs/implementation-contracts.md` for the canonical file map, ownership, and inputs/outputs.
4. `docs/contracts/domain-and-events.md` and `docs/contracts/api-contract.md` for shared types and wire behavior.
5. The relevant architecture decision records and the exact implementation-plan task in the blueprint's section 14.

## Rules for every task

- Implement one assigned task only. Do not select work from the roadmap unless the project lead assigns it.
- Follow the task's dependencies. If a dependency or contract is missing, stop and report the exact blocker; do not invent a competing schema, endpoint, unit, provider, or package.
- Keep shared domain types in `packages/core`; database access in `packages/persistence`; HTTP transport in `apps/api`; asynchronous job execution in `apps/worker`; and UI-only state in `apps/web`.
- Do not put solver logic in API routes, database queries in domain/optimizer code, LLM-generated SQL/code in the product, or live mutations in the copilot model/gateway.
- Use UTC-aware datetimes internally and on APIs. Use GeoJSON coordinate order `[longitude, latitude]` at wire boundaries. Use integer grams, seconds, and meters for quantities and costs.
- Validate inputs at boundaries. Invalid data must produce an explicit typed error; never silently coerce invalid values, return a fabricated success, or swallow exceptions.
- Keep simulation, model, and benchmark outputs reproducible from explicit config and seed. Never commit downloaded geography, trained model artifacts, credentials, or real personal data.
- Add focused tests for introduced behavior. Do not lower, skip, or weaken existing checks to make a task pass.
- Do not edit another agent's owned paths, shared migrations, dependency manifests, Compose file, or workflow without coordinating with the integration owner.
- If an approved dependency is needed, update only the package manifest owned by your task and report it; the integration owner alone regenerates and commits shared lockfiles.
- Do not deploy, run destructive tests against hosted resources, or expose local model/database ports unless the task explicitly authorizes it.

## Handoff required

Every implementation PR must name the task ID, summarize changed paths and observable behavior, list exact validation commands and results, disclose limitations, and link any follow-up issues. The integration owner—not the implementation agent—resolves cross-package conflicts and merges to the protected branch.

## Scaffold status

`.gitkeep` files only preserve the planned directories. They are not modules, tests, or evidence that a command works. Do not report the product as runnable until P01–P03 and the thin vertical slice have actually been implemented and verified.
