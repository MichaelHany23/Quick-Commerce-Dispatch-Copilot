# DispatchIQ — Visual Demo Gallery & Product Walkthrough

All snapshots below were captured from the **live Docker Compose stack** (`FastAPI` + `PostGIS` + `OR-Tools VRPTW Worker` + `React/Vite Nginx UI`) at **4K Retina resolution (`3840 × 2160`, `1920 × 1080 @ 2x DPR`)**, paired with a choreographed **1080p Full HD walkthrough video**.

---

## Product Walkthrough Video (1080p Full HD · 53.8s)

- **Universal MP4 (H.264, `1920×1080`, CRF 16, `6.6 MB`):** [`assets/demo/dispatchiq-demo-1080p.mp4`](./assets/demo/dispatchiq-demo-1080p.mp4)
- **WebM (VP9, `1920×1080`, `14.7 MB`):** [`assets/demo/dispatchiq-demo-1080p.webm`](./assets/demo/dispatchiq-demo-1080p.webm)

<video src="./assets/demo/dispatchiq-demo-1080p.mp4" controls width="100%"></video>

---

## Documentation Snapshots (`3840 × 2160` 4K Retina PNGs)

### 1. Live Dispatch Overview & OR-Tools VRPTW Cairo Routes (Dark Control-Room Theme)
Real-time rolling 24h KPIs (`91.7%` on-time rate, `87%` fleet utilization), schematic Greater Cairo spatial map with multi-stop `OR-Tools VRPTW` planned routes, objective breakdown, and live SSE transport status.

![Live Dispatch Overview — Dark Theme](./assets/demo/screenshots/01-overview-live-dark.png)

---

### 2. Live Dispatch Overview (Daylight Executive Theme)
Accessible WCAG 2 AA high-contrast daylight palette for bright control rooms and projector briefings.

![Live Dispatch Overview — Light Theme](./assets/demo/screenshots/02-overview-live-light.png)

---

### 3. Bilingual Arabic (`العربية` RTL) Operations Console
Full right-to-left layout mirroring, localized Cairo operational terminology, and `dir="ltr"` numeric/ID guards.

![Arabic RTL Operations Console](./assets/demo/screenshots/03-overview-arabic-rtl.png)

---

### 4. Spatial Entity Inspection & Client-Side Route Replay
Interactive entity inspection and route replay controls directly on the Greater Cairo operations map.

![Cairo Map Entity Inspection & Replay](./assets/demo/screenshots/04-map-entity-drawer-replay.png)

---

### 5. Live Orders Intake & SLA Basket Drawer
Searchable, filterable order queue with calibrated late-risk indicators and slide-over basket/SLA detail drawer.

![Live Orders Queue & Order Detail Drawer](./assets/demo/screenshots/05-orders-queue-drawer.png)

---

### 6. Rider Fleet Roster & Dual Capacity Enforcement
Live fleet availability, shift windows, and simultaneous `max_orders` + `max_weight_g` load tracking.

![Rider Fleet Roster & Dual Capacity](./assets/demo/screenshots/06-riders-fleet-capacity.png)

---

### 7. 15-Minute H3 Zone Demand Forecast
LightGBM (`lgbm-cairo-h3-v1.4`) 15-minute H3 resolution-8 demand buckets with lower–upper prediction interval whiskers and model freshness metadata.

![15-Minute H3 Demand Forecast](./assets/demo/screenshots/07-demand-forecast-h3.png)

---

### 8. Isolated What-If Surge Simulator
Sandboxed demand-surge and rider-absence simulation (`Ramadan Evening Surge +25%`) compared against the active base plan without mutating live dispatch state.

![Isolated What-If Scenario Simulator](./assets/demo/screenshots/08-isolated-scenarios-whatif.png)

---

### 9. Dispatch Insights — Attribution & Demand Sensitivity
Traceable M06 LightGBM late-risk feature attributions and `±20%` demand stress-test comparisons (`Greedy` vs `OR-Tools VRPTW`).

![Dispatch Insights](./assets/demo/screenshots/09-dispatch-insights.png)

---

### 10. Guardrailed Operations Copilot — Dry-Run Proposal & KPI Diff
Plain-language dispatcher instructions converted into allowlisted typed JSON proposals with an isolated before/after KPI diff requiring explicit confirmation.

![Operations Copilot Dry-Run Proposal](./assets/demo/screenshots/10-copilot-dryrun-diff.png)

---

### 11. Append-Only Operational Audit Trail
Role-scoped governance log capturing actor, role, action, target resource, and correlation IDs with CSV export.

![Operational Audit Log](./assets/demo/screenshots/11-audit-governance-trail.png)

---

### 12. Admin Operational Settings & RBAC Control Plane
Role-gated runtime solver configuration (`Solver time limit`, `Lateness weight`, `Stability penalty`, `OR-Tools with fallback`) unlocked via `Admin` RBAC role.

![Admin Operational Settings](./assets/demo/screenshots/12-admin-operational-settings.png)
