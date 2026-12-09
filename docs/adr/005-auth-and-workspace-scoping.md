# ADR-005: Authentication, Session Model, and Workspace Scoping

- **Status:** accepted
- **Date:** 2026-12-08
- **Owner:** Project Lead / Technical Lead
- **Review trigger:** Multi-tenant client onboarding, store-level dispatcher isolation changes, or external IdP migration.

## Context

`docs/contracts/api-contract.md` defines three roles (`viewer`, `dispatcher`, `admin`) and requires server-side authentication and authorization on every mutation endpoint, plus optional Cloudflare Access in front of hosted deployments.

## Decision

1. **Token / auth model:** Use **short-lived signed JWT bearer tokens** verified at the FastAPI boundary (`Authorization: Bearer <token>`), carrying `sub` (actor UUID/ID), `roles` (`viewer`, `dispatcher`, `admin`), optional `store_ids`, `exp`, and `iat`.
2. **Deployment edge:** In hosted deployments (`T09`/`U05`), Cloudflare Access may sit in front of the web/API domain as an edge layer, while the API always enforces JWT/claims and RBAC independently.
3. **Scoping:** Initial deployment uses a **single-workspace scoping policy** (authorized workspace roles across configured stores; dispatchers may only act on stores in their permitted scope when `store_ids` is set).
4. **No secret leakage:** Tokens are never echoed by `/api/v1/auth/me`, stored in audit payloads, or logged.

## Alternatives Considered

- **Cookie-backed opaque server sessions:** Requires server-side session storage/cleanup and CSRF handling across decoupled static frontend origins (Cloudflare Pages -> API host).

## Consequences

- `P02` defines typed `Principal` and `UserRole` models in `packages/core` and `AuthorizationError` / `401` / `403` Problem Details shapes in `openapi.yaml`.
- `U05` implements JWT verification, expiry rejection, and RBAC dependencies in `apps/api`.
