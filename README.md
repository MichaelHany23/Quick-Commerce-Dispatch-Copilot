# DispatchIQ

DispatchIQ is a planned quick-commerce dispatch and forecasting product for simulated Greater Cairo operations. The product combines replayable synthetic demand, delivery baselines and optimization, forecast and operations dashboards, and a copilot that proposes—but never directly applies—validated actions.

## Current status

This repository currently contains the product blueprint, implementation contracts, and directory scaffold. The application, database, CI, and deployable services are **not implemented yet**. Do not follow commands from the blueprint as though they already exist.

## Read in this order

1. [Agent instructions](./AGENTS.md)
2. [Full project blueprint](./Quick-Commerce%20Dispatch%20Copilot%20Full%20Project%20Blueprint%20(Free%20Stack).md)
3. [Architecture overview](./docs/architecture.md)
4. [Implementation contracts and file map](./docs/implementation-contracts.md)
5. [Domain and event contracts](./docs/contracts/domain-and-events.md)
6. [API contracts](./docs/contracts/api-contract.md)
7. [Implementation roadmap](./Quick-Commerce%20Dispatch%20Copilot%20Full%20Project%20Blueprint%20(Free%20Stack).md#14-step-by-step-implementation-plan)

## Implementation sequence

The project lead must first complete P00 in section 14 of the blueprint: confirm product scope and provider/license decisions. Then implement P01 (repository/tooling), P02 (shared contracts), and P03 (local development and CI) in order. Only after those are accepted should agents start packages whose dependencies are satisfied.

The implementation-contract document defines intended files, ownership boundaries, inputs, outputs, errors, and required tests. The API and domain contract documents are authoritative for shared types and behavior. If these documents conflict with the blueprint, stop and ask the project lead to resolve the conflict before coding.

## Data and claims

All initial orders, riders, locations, and customer details are synthetic. Simulated results are not evidence of real-operator performance. Do not publish performance claims until the benchmark scripts have generated reproducible reports and a reviewer has approved the methodology.

## Secrets and local data

Never commit `.env`, provider credentials, raw OSM extracts, generated matrices, model artifacts, or real personal data. Use `.env.example` only as a list of variable names; populate local secrets out of band after the relevant provider decisions are approved.
