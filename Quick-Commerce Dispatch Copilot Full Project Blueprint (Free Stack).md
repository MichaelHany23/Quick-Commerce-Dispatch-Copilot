Go # Quick-Commerce Dispatch Copilot: Full Project Blueprint (Free Stack)

Dec 8, 2026 · @Michael Hany

## 1. Executive summary

The project is **DispatchIQ**, a web product for a quick-commerce delivery operator in Cairo that forecasts orders per zone, assigns orders to riders with an optimizer, and lets a dispatcher re-plan in plain language ("Rider 4 is out for 30 minutes, re-plan Nasr City"). It is built entirely on free tools, trained on your local RTX 5070, and hosted so a client can open a link and use it.

**What the client gets**

- A live dashboard: map with rider routes, late-order risk, KPIs, and a what-if panel.
- A dispatch engine that beats a greedy nearest-rider baseline on late orders and total distance, with the numbers shown side by side.
- A copilot that turns instructions into validated solver constraints and explains the trade-offs.

**What "production-grade on a free stack" means here**

You cannot offer real uptime guarantees on free tiers, so the standard is: deployed and reachable, reproducible from one command, tested in CI, monitored, documented, with a written plan for every known failure. The risk register in section 13 covers where free tiers will hurt and what you do about it.

**Honest framing for recruiters and the client**

Orders come from a calibrated simulator, not a real operator, unless you secure a pilot partner. State this clearly in the README and demo. It is stronger to say "validated on simulated Cairo demand with a documented calibration method" than to imply real traffic you do not have.

**Outcomes to commit to**

| Outcome | Target | How it is measured |
| --- | --- | --- |
| Late orders vs greedy baseline | at least 20% fewer | 30 simulated days, paired comparison |
| Total distance vs baseline | at least 10% less | same days, same orders |
| Re-plan latency (50 riders, 200 open orders) | under 10 s | API timing, 95th percentile |
| Demand forecast error | beat seasonal-naive baseline by at least 15% in WAPE | time-based holdout |
| Copilot instruction accuracy | at least 90% on a 150-case test set | automated evaluation |
| Dashboard first load | under 3 s on a mid-range laptop | Lighthouse |

These targets are starting points. Set them after your first baseline run, then freeze them so you cannot move the goalposts later.

## 2. Problem, domain and scope

A quick-commerce operator promises delivery in 20 to 30 minutes from dark stores. The core decision, repeated every few seconds, is which rider takes which order and in what sequence. Poor decisions show up as late orders, idle riders, and wasted fuel.

**The problem as an optimization model**

A dynamic pickup-and-delivery problem with time windows (dynamic VRPTW): orders arrive continuously, riders have limited capacity and shift hours, each order has a promised-by time, and the plan must be recomputed as the situation changes.

**In scope**

- 3 to 5 dark stores in Greater Cairo, 20 to 60 riders, 200 to 1,500 orders per day in simulation.
- Demand forecasting per zone in 15-minute buckets.
- Batch re-optimization every 30 to 60 seconds plus an on-demand re-plan.
- Natural-language copilot with validated actions.
- Client dashboard with login, map, KPIs, scenarios, and an audit log.

**Out of scope (say so explicitly)**

- Real payments, real rider apps, live GPS from actual riders.
- Multi-city scaling and multi-tenant billing.
- Guaranteed uptime or a formal SLA.

**Baselines to beat**

1. Nearest-available-rider greedy assignment (what a naive operator does).
2. First-come-first-served with fixed zone ownership per rider.

Both baselines run on exactly the same simulated orders as your optimizer, so the comparison is paired and fair.

**Why Cairo specifically**

Traffic, informal addresses, scooters and motorbikes, heat, and Ramadan or Friday demand shifts are real local factors that make the case study credible and give you honest corner cases that generic Western datasets lack.

## 3. Free resources, APIs and services

Every item below has a free option. Limits are approximate and free-tier terms change often, so open each provider's pricing page and confirm the limit before you depend on it (Week 1 task). The pattern that makes this work: **heavy compute (training, LLM) runs on your own PC, light serving runs on free cloud, and Cloudflare Tunnel connects them.**

| Layer | Tool | Free reality | Watch out for |
| --- | --- | --- | --- |
| Training and local inference | Your RTX 5070 (PyTorch, CUDA) | No limit but your hardware | Design for an 8 GB VRAM budget; PC must be on for the LLM |
| Backup GPU | Kaggle Notebooks, Colab free | Weekly GPU quota, sessions time out | Not for anything scheduled |
| Optimization | OR-Tools, PyVRP, HiGHS | Open source, no limits | PyVRP is strong for VRPTW; OR-Tools routing is the safe default |
| Road network | OpenStreetMap via OSMnx, Geofabrik Egypt extract | Free data | OSM coverage of Cairo addresses is uneven |
| Routing engine | OSRM or Valhalla in Docker, self-hosted | Free software | Public OSRM demo server is not for production use |
| Geocoding | Nominatim self-hosted or cached | Public server allows about 1 request per second | Cache every result; never geocode in a hot loop |
| Map rendering | MapLibre GL JS with free vector tiles (Protomaps PMTiles or OpenFreeMap) | No API key | OSM's own tile servers forbid heavy production use |
| Weather | Open-Meteo | No key needed | Free tier is for non-commercial use; a paying client needs a commercial plan |
| Calendars | Python `holidays`, `hijri-converter` | Open source | Ramadan and Eid dates shift yearly |
| ML | scikit-learn, LightGBM, statsforecast, PyTorch, Optuna, SHAP | Open source | None |
| Experiment tracking | MLflow self-hosted, or DagsHub free MLflow | Free | Back up the artifact store |
| Data and drift checks | Evidently, Great Expectations | Open source | Keep checks light on free CPU |
| Local LLM | Ollama or llama.cpp with Qwen3-8B or Qwen2.5-7B-Instruct, 4-bit | Free weights, about 5 GB VRAM | Check each model's license for client use |
| LLM fallback | Free API tiers (Groq, Google AI Studio, OpenRouter free models) | Rate limited, terms change | Never the only path; keep the local model |
| Database | Neon or Supabase Postgres with PostGIS | Free tier, small storage | Supabase pauses idle projects; Neon scales to zero and has a cold start |
| Cache and queue | Upstash Redis free, or Postgres only | Daily command cap | Start with Postgres to avoid another moving part |
| Backend hosting | Hugging Face Spaces (Docker), Render free, Google Cloud Run, Oracle Cloud Always Free | Varies | Render and Spaces sleep when idle; Oracle capacity can be hard to get |
| Frontend hosting | Cloudflare Pages | Free, allows commercial use | Vercel Hobby is non-commercial only, so avoid it for a client |
| Access control | Cloudflare Access (free for up to 50 users) plus app-level JWT | Free | Configure once, test with a non-admin account |
| Tunnel | Cloudflare Tunnel (`cloudflared`) | Free | Single point of failure if your PC sleeps |
| CI/CD | GitHub Actions, GitHub Container Registry | Free for public repos, limited minutes for private | Cache dependencies to save minutes |
| Scheduling | GitHub Actions cron, or Prefect Cloud free | Free | Cron may be delayed by several minutes |
| Monitoring | Grafana Cloud free, Prometheus, Sentry developer plan | Free tier with series and log caps | Keep metric labels low-cardinality |
| Uptime | UptimeRobot free, or Better Stack free | 5-minute checks | Also keeps sleeping hosts warm |
| Frontend stack | React, Vite, TypeScript, shadcn/ui, MapLibre, deck.gl, ECharts, TanStack Query | Open source | Bundle size on slow connections |
| Testing | pytest, Hypothesis, Playwright, k6 or Locust | Open source | None |

**Public datasets to calibrate and enrich the simulator** (check each license before redistributing): Amazon Last Mile Routing Research Challenge, Kaggle food and grocery delivery time datasets, Instacart market basket data for basket size and hourly patterns, Overture Maps places for store and POI locations, and Open-Meteo history for weather effects.

**Two accounts to open now, because approval can take days:** Hugging Face and Cloudflare. Add Oracle Cloud only if you want an always-on backend and can tolerate signup friction.

## 4. System architecture

&#91;embedded content: system architecture · 5 zones, 14 components\]

Training and the LLM run on your PC; the cloud runs the API, solver, and database. The tunnel and published model files are the only links between them, so the product keeps working when your PC is off.

## 5. Data strategy

You have no real operator data, so the data layer is a **calibrated simulator** plus real geography. Its credibility is the project's biggest risk, so treat it as a product of its own.

**Three data sources**

1. **Real geography:** the Egypt OSM extract, cropped to Greater Cairo, turned into a drivable graph with OSMnx. Pick dark store locations from Overture Maps or OSM supermarkets and malls.
2. **Simulated orders:** a generator with a spatial demand surface (higher near dense residential and office areas), hourly and weekday profiles, basket size, and promised-by times.
3. **Simulated travel times:** graph shortest-path time multiplied by a congestion factor by hour, a weather factor, and random noise, with parking and handover time added per stop.

**Calibrating the simulator without real data**

- Take hourly shape from public delivery and grocery datasets, and state which ones.
- Set demand peaks at lunch, 6 to 10 pm, and a Friday and Ramadan evening shift using the `holidays` and Hijri calendars.
- Keep every assumption in one versioned file (`sim_config.yaml`) so the client can change it.
- Add an honest limitations paragraph: simulated demand cannot prove real-world performance.
- If a real operator ever shares anonymized data, only the config and a loader change.

**Core schema (Postgres with PostGIS)**

| Table | Key columns |
| --- | --- |
| `stores` | id, name, geom, opens\_at, closes\_at, prep\_time\_s |
| `riders` | id, store\_id, vehicle\_type, capacity, shift\_start, shift\_end, status |
| `orders` | id, store\_id, customer\_geom, created\_at, promised\_by, items, weight, status |
| `assignments` | order\_id, rider\_id, sequence, planned\_eta, plan\_version |
| `events` | id, ts, type, entity\_id, payload (JSON) |
| `forecasts` | zone\_id, bucket\_start, horizon, yhat, model\_version |
| `plans` | id, created\_at, trigger, solver\_time\_ms, objective, status |
| `audit_log` | id, ts, actor, action, before, after |

Store everything as events so you can replay any day exactly. Replayability is what makes the benchmark honest and debugging possible.

**Data quality rules (enforced in code, tested in CI)**

- Coordinates must fall inside the Greater Cairo bounding box and snap to a drivable edge within 150 m.
- `promised_by` is later than `created_at` and within 15 to 90 minutes.
- No duplicate order ids; orders are idempotent on retry.
- Timestamps are stored in UTC and shown in Africa/Cairo, which has had daylight saving changes, so never hard-code an offset.
- Weights and quantities are positive and below vehicle capacity, or the order is flagged for splitting.

**Zones**

Use H3 hexagons (open-source `h3` library) at resolution 8 or 9 as forecasting zones. They are stable, joinable, and work well on a map.

## 6. Data science workflow, insights and model training

Work like a data scientist: question first, baseline second, model third, insight last. Every model must beat a simple baseline and feed a decision in the product.

**GPU setup warning (RTX 5070)**

The 5070 is a Blackwell card. Older PyTorch builds fail with a "no kernel image" error. Install a PyTorch build for CUDA 12.8 or newer, confirm with `torch.cuda.get_device_capability()`, and pin versions in `requirements.lock`. Do this on day one. Design every training job for an 8 GB VRAM budget: bf16 mixed precision, modest batch sizes, gradient accumulation, and close other GPU apps while the LLM is not running.

**Models to build**

| Model | Target | Baseline to beat | Method | Used for |
| --- | --- | --- | --- | --- |
| Demand forecast | Orders per H3 zone per 15 min, next 1 to 4 hours | Seasonal naive (same time last week) | LightGBM global model, then N-HiTS or TFT via neuralforecast on GPU, quantile outputs | Rider pre-positioning, shift planning |
| Travel-time correction | Actual minus graph-estimated travel time | Graph time alone | LightGBM quantile regression (P50 and P90) | Time matrix fed to the solver |
| Store prep time | Seconds from order to ready | Store average | Gradient boosting with basket size and queue length | Pickup time windows |
| Late-order risk | Probability an order misses promised-by | Rule: slack under 5 min | LightGBM classifier, isotonic calibration | Dashboard alerts, solver priorities |
| Zone clustering | Demand segments | None | HDBSCAN on spatial and temporal profile | Dark store placement insight |

Use CPU LightGBM where it is fast enough and keep the GPU for neural forecasters and the local LLM. A smaller model that is validated well beats a large one that is not.

**Validation rules that avoid the classic mistakes**

- Split by time, never at random. Use rolling-origin cross-validation with at least 4 folds.
- Never use actual weather for the future; use forecasted or lagged weather, as production would.
- Fit encoders and scalers on training folds only.
- Metrics: WAPE and MASE for demand, pinball loss and interval coverage for quantiles, PR-AUC, Brier score and calibration curve for the late-risk classifier.
- Choose the late-risk threshold by cost (a late order costs more than a false alert), not by 0.5.

**The simulator circularity problem**

Models trained on simulated data learn the simulator, so high accuracy proves little. Counter it by: adding structured noise and regime shifts (Ramadan, a heat wave, a road closure) only in the test period; testing across several simulator seeds and configs; reporting accuracy as "on simulated data"; and showing that performance degrades gracefully, not suddenly, when the config shifts.

**Insights to deliver (what makes it read as data science)**

Produce a written insight report with numbers, not just model scores:

1. Which hours and zones drive late orders, and how much of it is rider shortage versus bad assignment.
2. The value of order batching: how many minutes and kilometers it saves, at what lateness risk.
3. Top drivers of lateness using SHAP, with plain-language interpretation.
4. Rider utilization curve: how many riders per 100 orders per hour keeps lateness under a target.
5. Weather and Friday effects on demand and travel time.
6. A dark store placement or rider-shift recommendation with an estimated saving.
7. A sensitivity table: how results change at plus or minus 20% demand.

**Experiment hygiene**

- Log every run in MLflow with data version, config hash, git commit, metrics, and plots.
- Register models with a model card: purpose, data, metrics, limits, retraining trigger.
- Use champion and challenger: a new model is promoted only if it beats the current one on the same holdout and passes data and latency checks.
- Keep a fixed "golden" evaluation set that never changes.

## 7. Optimization engine

Build the optimizer in stages so there is always a working version: greedy, then static VRPTW, then rolling-horizon dynamic dispatch.

**Formulation (stage 2, static)**

- Each rider starts at a dark store (or at their current position when re-planning), may carry up to *k* orders, and must finish within their shift.
- Each order has a ready time at the store and a promised-by time at the customer.
- Objective: minimize a weighted sum of lateness (heavy weight), travel time, number of unassigned orders (very heavy), and workload imbalance between riders.
- Lateness is a **soft** constraint with a penalty. Hard time windows make real instances infeasible and crash the plan.
- Orders may be dropped only with a penalty so the solver always returns something, and every dropped order is surfaced to the dispatcher.

**Dynamic dispatch (stage 3, rolling horizon)**

1. Collect events for 30 to 60 seconds, or trigger immediately on a rider-out, cancellation, or manual re-plan.
2. **Freeze** orders already picked up. A rider cannot unload an order mid-route.
3. Re-optimize the rest, starting each rider from their current location and time.
4. Add a **stability penalty** for changing an assignment already shown to a rider, so the plan does not flip-flop.
5. Publish the new plan version and keep the previous one for diff and rollback.

**Solver settings (OR-Tools routing as the default)**

- Time matrix from OSRM's table service, scaled to integer seconds because OR-Tools needs integer costs.
- First solution: `PATH_CHEAPEST_ARC`. Local search: `GUIDED_LOCAL_SEARCH`. Time limit 5 to 8 seconds per plan.
- Soft time windows through a soft upper bound on the time dimension. Dropped orders through disjunctions with penalties.
- Add PyVRP as a second engine for the benchmark; it is strong on VRPTW and a useful cross-check.

**Correctness testing before any business claims**

Run the solver on Solomon VRPTW benchmark instances and compare with published best-known results. If you are far off, the model is wrong, not the data. Also write property-based tests: no rider exceeds capacity or shift, every order appears at most once, and times are non-decreasing along a route.

**Fallback ladder (never return nothing)**

1. Solver finishes: use its plan.
2. Solver times out with an incumbent: use the best found, mark `degraded=timeout`.
3. No feasible solution: run greedy cheapest insertion, mark `degraded=heuristic`.
4. Everything fails: keep the previous plan and raise an alert.

**Benchmark method (the proof the OR adds value)**

Replay identical event logs through greedy, fixed-zone, and your optimizer. Use 30 simulated days across 5 random seeds. Report per-day paired differences with bootstrap confidence intervals and a Wilcoxon signed-rank test, not just averages. Metrics: late-order rate, average and P95 lateness, distance per order, rider utilization, orders per rider-hour, and plan solve time.

**Explainability**

For every assignment store the reason: marginal cost versus the next-best rider, slack to the promised time, and any constraint that bound. The copilot and dashboard use this to answer "why did Rider 4 get this order?"

## 8. LLM copilot

The copilot is a translator and explainer, **never the decision maker**. The solver decides; the LLM converts words into validated actions and converts results back into words.

**Model choice for an 8 GB budget**

Use Qwen3-8B or Qwen2.5-7B-Instruct at 4-bit quantization (about 5 GB of weights) through Ollama or llama.cpp, which leaves room for a 4k to 8k context. Dispatchers in Cairo will type Arabic and Franco-Arabic, so test both from the first day. Confirm the model license permits client use.

**Architecture**

1. User message arrives at the API, with the current plan summary and entity list injected as data.
2. The LLM returns a **typed action** through schema-constrained decoding (JSON schema in Ollama, or a grammar in llama.cpp), so it cannot return malformed output.
3. A validator checks the action: entities exist, times and ranges are sane, the user has permission, and the action is on the allowlist.
4. Changes run as a **dry run** first. The dashboard shows a before and after comparison of KPIs and a plan diff, and the dispatcher confirms before it is applied.
5. Read-only questions ("why did Rider 4 get order 812?") run directly against stored explanations.

**Action allowlist (starting set)**

| Action | Example instruction | Risk level |
| --- | --- | --- |
| `set_rider_unavailable` | "Rider 4 is out for 30 minutes" | Needs confirmation |
| `block_zone` | "Avoid Ring Road, it is jammed" | Needs confirmation |
| `change_capacity` | "Rider 9 can carry 2 orders only" | Needs confirmation |
| `prioritize_order` | "Order 812 is a VIP" | Needs confirmation |
| `replan` | "Re-plan Nasr City now" | Needs confirmation |
| `explain_assignment` | "Why did Rider 4 get 812?" | Read-only |
| `what_if` | "What if we add two riders at 7 pm?" | Read-only simulation |

**Guardrails**

- No free-form SQL, shell, or code from the model. Only the allowlisted actions.
- Order notes, customer names, and addresses are untrusted text. Never place them in instructions; pass them only as quoted data, and strip them from the prompt unless needed. This blocks prompt injection through an order note.
- When an entity is ambiguous (two riders called Ahmed), the model must ask a clarifying question, not guess.
- Numbers in generated explanations must come from stored data. A post-check rejects any number in the reply that is not in the source facts.
- Rate limit per user, cap message length, and log every prompt, action, and result to the audit table.

**Evaluation set (build it before the agent)**

Write 150 labeled instructions: simple, multi-action, ambiguous (should ask), impossible (should refuse), adversarial (injection, off-topic), and Arabic or Franco-Arabic cases. Metrics: schema validity, exact action match, entity resolution accuracy, correct clarify or refuse rate, and latency. Run it before each release and store the result in MLflow. GitHub runners have no GPU, so CI uses recorded model outputs as fixtures, and the live-model evaluation runs on your PC.

**Optional fine-tuning (a real GPU training task)**

If the base model misses the target, fine-tune a 3B to 4B model with QLoRA using Unsloth or TRL on your 5070. Generate 2,000 to 3,000 synthetic instruction and action pairs from templates plus paraphrases, hold out the 150-case set, and compare against the prompted base model. Keep the fine-tune only if it wins by a clear margin, otherwise prompt engineering is simpler to maintain.

**Availability plan**

- Expose the local model to the cloud backend through Cloudflare Tunnel behind a small gateway with a secret token. Never expose Ollama's port directly.
- If your PC is off, fall back to a free API tier, and if that fails, switch the UI to a structured command form. The product still works without the LLM.

## 9. Backend, APIs and pipelines

**Services**

- **API (FastAPI):** REST and server-sent events, auth, validation, audit log.
- **Solver worker:** a separate process for CPU-bound optimization so a 6-second solve never blocks the API. Use a Postgres job queue (`SELECT ... FOR UPDATE SKIP LOCKED`) to avoid adding Redis.
- **Simulator:** generates events at adjustable speed, so the client can watch a full day in 10 minutes.
- **Forecast job:** batch, writes forecasts to the database every 15 minutes. Do not run neural models inside the request path on free CPU.
- **Copilot gateway:** runs on your PC next to the LLM, reached through Cloudflare Tunnel.

**Routing in production: a memory warning**

Free 512 MB hosts cannot run OSRM and OR-Tools together. Two safe options:

1. **Recommended:** one Docker container on a Hugging Face Space (about 16 GB RAM on the free CPU tier) running API, solver, and a Cairo-only OSRM.
2. **Lean:** precompute an H3-to-H3 travel-time matrix with OSRM on your PC, store it as Parquet, and have production use it with no routing server. Route lines for the map come from a small cached lookup. This removes a whole class of outages and is a good fallback for option 1.

**Endpoints (starting set)**

| Method and path | Purpose | Notes |
| --- | --- | --- |
| `POST /orders` | Ingest an order | Requires an `Idempotency-Key` header |
| `GET /plan/current` | Current plan with routes and ETAs | Includes `plan_version` and `degraded` flag |
| `POST /plan/replan` | Trigger a re-plan | Returns a job id, never blocks |
| `GET /stream` | Server-sent events for plan and KPI updates | Falls back to polling every 5 s |
| `GET /kpis` | KPIs for a time range | Cached for a few seconds |
| `GET /forecast` | Zone forecasts with intervals | Read from the database |
| `POST /copilot/message` | Instruction in, proposed action out | Never applies changes itself |
| `POST /copilot/confirm` | Apply a confirmed action | Checks the plan version to avoid stale applies |
| `GET /scenarios`, `POST /scenarios/run` | What-if runs | Executed on a copy, never on live data |
| `GET /health`, `GET /ready`, `GET /metrics` | Health, readiness, Prometheus metrics | `/ready` checks database and solver |

**API rules**

- Errors use one format (RFC 7807 problem details) with a stable error code.
- Plans carry a version number. Applying a change against an old version returns a conflict, so two dispatchers cannot overwrite each other.
- Validate everything at the boundary with Pydantic, including coordinate bounds and time ranges.
- Rate limit by user and by IP, set strict CORS, and set request size limits.
- Auto-generated OpenAPI docs are part of the client handover.

**Auth and roles**

Three roles: viewer (read only), dispatcher (can confirm actions), admin (config and users). Use JWT with short expiry, put Cloudflare Access in front of the whole app for the client's email domain, and keep secrets in environment variables or the host's secret store, never in the repository.

**Pipelines and scheduling**

| Job | Where it runs | Trigger | Gate |
| --- | --- | --- | --- |
| Simulator day generation | Cloud container or PC | On demand or nightly | Data quality checks pass |
| Feature build and forecast retrain | **Your PC** (GPU) | Weekly, via Task Scheduler or cron | Beats champion on golden holdout |
| Model publish | PC to a free model registry (DagsHub or Hugging Face Hub) | After the gate | Model card present |
| Forecast refresh | Cloud | Every 15 minutes | Fresh features exist |
| Drift report | GitHub Actions cron | Daily | Alert only, no auto-retrain |
| Backup | GitHub Actions | Daily | Restore test monthly |

GitHub Actions cannot train GPU models, so training stays local and only small artifacts move to the cloud.

## 10. Client dashboard UI and hosting

The dashboard is what the client judges you on, so it gets a real product treatment, not a Streamlit page. Build a React single-page app that looks like a modern operations console.

**Frontend stack (all free, open source)**

- React, Vite, TypeScript, Tailwind CSS, and shadcn/ui for a consistent, professional look.
- MapLibre GL for the base map and deck.gl layers: moving riders (TripsLayer), order points (ScatterplotLayer), and forecast hexagons (H3HexagonLayer).
- ECharts for KPI and trend charts, TanStack Query for data fetching and caching, TanStack Table with virtual scrolling for large lists.
- react-i18next with English and Arabic, including right-to-left layout. For a Cairo client this is a visible quality signal.

**Pages**

| Page | What it shows | Key interactions |
| --- | --- | --- |
| Overview | KPI cards (on-time rate, late orders, distance per order, rider utilization), trend charts, live map thumbnail, alerts | Date range, store filter |
| Live map | Riders, routes, orders colored by lateness risk, forecast hex heatmap | Click a rider or order for a detail drawer, play and pause replay |
| Orders | Searchable, sortable table with risk score and ETA | Filters, bulk priority change, CSV export |
| Riders | Status, load, route, shift, utilization | Mark unavailable, change capacity |
| Forecast | Zone demand with prediction intervals, next 4 hours | Compare actual and predicted |
| Scenarios | What-if runs: add riders, demand spike, road closure, weather | Side-by-side before and after, save and share |
| Insights | The data science report as interactive charts | Filters, downloadable PDF |
| System health | Solver time, degraded flags, model versions, data drift, uptime | Read only |
| Audit log | Who changed what and when | Search, export |
| Settings (admin) | Users, branding, thresholds, simulator config | Role protected |

The copilot is a persistent side drawer available on every page, with proposed actions shown as a plan diff the dispatcher confirms.

**UX details that separate a demo from a product**

- Every screen has loading skeletons, empty states, and error states with a retry button.
- A "last updated 8 s ago" label and a connection indicator, so stale data is never mistaken for live data.
- A visible **degraded mode** badge when the solver used a fallback or the LLM is offline.
- Confirm dialogs for destructive actions, and a 60-second undo for the last applied plan change.
- Colorblind-safe palette, WCAG AA contrast, keyboard navigation, and dark mode.
- Responsive layout down to tablet width. The map is the hero; avoid cramming it with panels.
- A guided demo mode: a scripted "Friday 8 pm rush" scenario with a 3-step tour, so a client sees the value in two minutes.
- Branding through a theme file (logo, colors, name), so you can re-skin it for another client without code changes.

**Performance targets**

- Initial JavaScript under 300 KB gzipped for the shell, with the map and charts lazy-loaded.
- Map stays at 60 frames per second with 1,500 orders and 60 riders by using WebGL layers, not DOM markers.
- Batch SSE updates into one render per second instead of re-rendering on every event.

**Hosting the client-facing app (free)**

| Piece | Host | Notes |
| --- | --- | --- |
| Static app | Cloudflare Pages | Free, commercial use allowed, preview deploy per pull request |
| API and solver | Hugging Face Space (Docker) or Oracle Cloud Always Free | Put it behind Cloudflare so the client sees one domain |
| Database | Neon or Supabase | Keep within the storage cap by pruning old events |
| Base map tiles | OpenFreeMap style to start, self-hosted PMTiles later | Pages limits single files to about 25 MB, so host large tiles elsewhere |
| Custom domain | Client's own domain pointed at Cloudflare | A `*.pages.dev` address is fine for the first demo |
| Access control | Cloudflare Access with the client's emails | Free for up to 50 users |

**Cold start experience**

Free backends sleep. Show a friendly "waking the server, about 30 to 60 seconds" screen with automatic retry instead of a blank page or a raw error, and add an uptime monitor that pings `/health` every 5 minutes during working hours. Before any client meeting, open the app 10 minutes early.

**UI quality gates in CI**

Playwright end-to-end tests for login, live map load, confirm-action flow, and Arabic layout; Lighthouse CI with budgets; and automated accessibility checks with axe.

## 11. DevOps and quality

**Containers and local setup**

- One `docker compose up` starts Postgres with PostGIS, the API, worker, simulator, OSRM, MLflow, and the frontend dev server. A new person should reach a working demo in under 15 minutes from a fresh clone.
- Pin all dependencies with lock files, pin base image versions, and use multi-stage builds so images stay small (important for free hosts).
- Provide a `Makefile` with `make setup`, `make test`, `make sim-day`, `make train`, `make bench`.

**CI/CD (GitHub Actions)**

| Stage | Checks | Fails the build if |
| --- | --- | --- |
| Lint and types | ruff, mypy, ESLint, TypeScript | Any error |
| Unit tests | pytest, Vitest | Coverage under 80% on core modules |
| Solver tests | Solomon instances, property-based tests with Hypothesis | Cost worse than tolerance, or any invariant broken |
| Data tests | Schema and quality rules on a sample day | A rule fails |
| API tests | Contract tests against the OpenAPI schema | Breaking change |
| End-to-end | Playwright against a compose stack | A user flow fails |
| Security | Dependency audit, secret scan (gitleaks), container scan (Trivy) | High severity finding |
| Build and deploy | Build images, push to GitHub Container Registry, deploy on merge to main | Health check fails after deploy, which triggers automatic rollback |

Use branch protection on `main`, conventional commits, and a pull request template with a checklist. Deploy a preview per pull request for the frontend.

**Testing pyramid for this project**

- **Unit:** travel-time functions, constraint builders, validators, feature code.
- **Property-based:** random small instances must never violate capacity, shifts, or ordering.
- **Simulation regression:** a fixed 1-day replay must keep the optimizer at least as good as the stored result.
- **Load:** k6 or Locust with 50 simultaneous dashboards and a burst of 500 orders in a minute.
- **Chaos:** kill the worker, drop the database connection, turn the LLM off, and confirm graceful degradation.
- **LLM evaluation:** the 150-case set from section 8.

**Observability**

- Structured JSON logs with a request id carried through API, worker, and copilot.
- Prometheus metrics: solve time, queue depth, plan age, degraded rate, forecast error, LLM latency and refusal rate, API errors.
- Grafana Cloud free dashboards with alerts to email or Telegram: plan older than 3 minutes, solve time P95 above 10 s, error rate above 2%, database near its cap.
- Sentry for frontend and backend errors, with source maps uploaded.
- Evidently daily report for data drift on order features and forecast residuals.

**Security basics (cheap and expected)**

- Secrets only in the platform's secret store; rotate anything that ever touched a commit.
- Least-privilege database users, parameterized queries only, and no raw SQL from the LLM.
- HTTPS everywhere, security headers, strict CORS, and dependency updates through Dependabot.
- No real personal data: customer names and phone numbers are synthetic. State this in the README.

**Backups and recovery**

Nightly database dump to a private storage bucket or repository artifact, a documented restore procedure, and a restore test once a month. Free databases can be wiped or paused, so the simulator plus config must be able to rebuild everything from scratch.

## 12. Corner cases catalog

Each row is a test case. Write a failing test first, then the handling, and keep the table in the repository as `docs/corner-cases.md` with a status column.

| Area | Corner case | Handling |
| --- | --- | --- |
| Optimization | No feasible plan (more orders than capacity allows) | Soft lateness and drop penalties; list dropped orders for the dispatcher; suggest extra riders |
| Optimization | Order promised-by time is already in the past | Clamp the window to now, flag as overdue, keep it in the plan with top priority |
| Optimization | Order heavier than any vehicle capacity | Reject at ingestion with a clear reason, or split if the business allows |
| Optimization | Rider goes offline mid-route with orders on board | Mark orders as orphaned, reassign nearest compatible rider, raise an alert |
| Optimization | Order cancelled after pickup | Keep the rider's route valid, route the parcel back or to the next order, log cost |
| Optimization | Two orders at the same coordinates | Merge stops, keep both order ids, avoid zero-distance numeric issues |
| Optimization | Customer location off the road network | Snap to the nearest drivable edge within 150 m, otherwise ask for a corrected address |
| Optimization | Plan flips between near-equal solutions every cycle | Stability penalty and a minimum improvement threshold before replacing a plan |
| Optimization | Solver exceeds its time limit | Return incumbent or greedy fallback, mark degraded |
| Optimization | Rider shift ends before the last delivery is possible | Hard shift constraint; the order goes to another rider |
| Optimization | Burst of 500 orders in one minute | Queue and coalesce events, solve in clusters per store, cap solve frequency |
| Optimization | Integer overflow or scaling errors in the time matrix | Scale to seconds, assert maximums, test on large synthetic instances |
| Forecast | New zone or new store with no history | Fall back to the parent hexagon or city-wide profile, widen intervals |
| Forecast | Ramadan, Eid, or a holiday shifts demand | Hijri calendar features and a holiday flag; evaluate on those periods separately |
| Forecast | Zero-heavy series (many empty 15-minute buckets) | Use count-aware losses or aggregate to 30 minutes; report WAPE on aggregates |
| Forecast | Data gap or late-arriving events | Do not forward-fill silently; mark missing, use the last good forecast, alert |
| Forecast | Concept drift (new store opens, promotion) | Drift report and champion and challenger comparison before promotion |
| ML | Training and serving feature mismatch | One shared feature module; contract test comparing offline and online features |
| ML | Data leakage from future weather or later events | Time-based split and a leakage test that shifts features and expects worse scores |
| ML | Model file missing or corrupt on the server | Load the last known good version; refuse to start with none and alert |
| LLM | Ambiguous reference (two riders with the same first name) | Ask a clarifying question listing candidates |
| LLM | Arabic, Franco-Arabic, or mixed-language input | Include in the evaluation set; normalize digits (Arabic-Indic numerals) and spacing |
| LLM | Prompt injection in an order note | Treat notes as untrusted data, never as instructions; allowlist actions |
| LLM | Model returns an action for a rider that does not exist | Validator rejects; the user sees a plain explanation |
| LLM | Model unreachable (PC asleep) | Free API fallback, then the structured command form |
| LLM | Hallucinated numbers in an explanation | Post-check that every number exists in the source facts |
| Data | Daylight saving changes in Egypt | Store UTC, convert with `zoneinfo`, test the transition days |
| Data | Duplicate events from retries | Idempotency keys and unique constraints |
| Data | Out-of-order events | Event time versus arrival time; reject stale plan applies by version |
| Data | Arabic text in addresses and names | UTF-8 end to end, right-to-left rendering tests, normalization before matching |
| Geo | Coordinates swapped (latitude and longitude) | Bounding-box validation catches it on ingestion |
| Geo | One-way streets, closed bridges, U-turn restrictions | Use a routing engine, not straight-line distance; apply block-zone overrides |
| Geo | Map extract is outdated | Version the extract; refresh quarterly; document the date in the UI footer |
| API | Double-click on confirm applies an action twice | Idempotent confirm with the plan version check |
| API | Two dispatchers edit at once | Optimistic locking with a conflict message and a refresh prompt |
| API | SSE connection drops | Auto-reconnect with the last event id; fall back to polling |
| API | Client clock is wrong | Always display server time; compute ages on the server |
| Infra | Free database hits its storage cap | Prune old events to summaries; alert at 80% |
| Infra | Host sleeps and the first request times out | Warming screen with retry, uptime pings, longer first-request timeout |
| Infra | Out-of-memory kill in the container | Memory limits, a smaller OSRM extract, matrix size caps, and an alert on restarts |
| Infra | Cloudflare Tunnel down | Health check from the cloud side, mark the copilot offline, degrade gracefully |
| Infra | Provider changes free-tier terms | Keep deployment in Docker plus a documented migration path to another host |
| UI | Map with thousands of points becomes slow | WebGL layers, viewport filtering, clustering at low zoom |
| UI | Very long rider or customer names | Truncate with tooltips; test with 60-character names in both languages |
| UI | Empty day with no orders | Designed empty states and KPIs that show "no data" instead of zero or NaN |
| Security | Stolen or shared dispatcher login | Short token expiry, audit log, Cloudflare Access email check |

## 13. Launch issues and risk register

The most likely launch failures come from free-tier limits and from demo-day surprises, not from the algorithms. Review this table weekly and rehearse the top five.

| Risk | Likelihood | Impact | Mitigation | Early warning |
| --- | --- | --- | --- | --- |
| Backend asleep or slow on first load during the client demo | High | High | Warming screen, uptime pings, open the app 10 minutes before, a recorded video backup | First request over 20 s |
| Out-of-memory crash with OSRM plus solver on a small host | High | High | Use a 16 GB host or the precomputed H3 matrix; memory limits; test with the largest scenario | Container restarts |
| Your PC is off or asleep, so the copilot is offline | Medium | Medium | Disable sleep during demos, fallback API, structured form, visible "copilot offline" state | Tunnel health check fails |
| PyTorch or CUDA mismatch on the RTX 5070 | High (setup) | Medium | CUDA 12.8 or newer build, pinned lock file, a `make gpu-check` script | "No kernel image" error |
| Free database paused or storage full | Medium | High | Pruning, alerts at 80%, nightly backup, rebuild from simulator | Connection errors |
| Free-tier terms change or an account is flagged | Medium | High | Docker-based deployment, second host documented, no single-provider lock-in | Provider emails, failed deploys |
| Weather API or tile service limits | Medium | Low | Cache aggressively, fall back to stored weather and an alternate tile style | HTTP 429 responses |
| Optimizer worse than baseline on some scenarios | Medium | High | Report honestly with confidence intervals, tune weights, show where greedy wins | Benchmark regression in CI |
| Simulator criticized as unrealistic | High | Medium | Calibration notes, sensitivity analysis, config the client can edit, clear limitation statement | Client questions on realism |
| Local LLM misreads an instruction and the plan changes | Low | High | Dry run, confirmation, plan diff, undo, audit log | Rising rejection rate |
| Licensing problem (model, data, map tiles, weather) | Medium | High | License table in the repository; avoid non-commercial services for a paying client | Review in Week 1 and before launch |
| Secrets leaked in git history | Low | High | Secret scanning in CI and pre-commit; rotate on any doubt | gitleaks alert |
| Scope creep delays launch | High | High | Freeze scope at Week 4; keep a "later" list; ship a thin end-to-end version first | Milestone slips two weeks in a row |
| Time zone or Arabic rendering bugs found by the client | Medium | Medium | Dedicated tests, native-speaker review of the Arabic UI | Test failures on RTL pages |
| Demo data looks too perfect or too chaotic | Medium | Medium | Prepare three curated scenarios (normal day, rush, disruption) with fixed seeds | Rehearsal feedback |

**Pre-launch checklist (go or no-go)**

- [ ] All CI stages green on `main`, and the deployed commit matches.
- [ ] Unified evaluation report regenerated from the deployed version; numbers match the README.
- [ ] Load test passed: 50 dashboards, 500 orders in a minute.
- [ ] Chaos drill passed: worker killed, database dropped, LLM off, each with a graceful result.
- [ ] Restore from backup tested within the last 30 days.
- [ ] Roles tested with a viewer and a dispatcher account on a clean browser.
- [ ] Arabic and English reviewed on desktop and tablet.
- [ ] Free-tier limits rechecked, and a note of remaining headroom written down.
- [ ] Alerts firing to your phone, tested by triggering one on purpose.
- [ ] License table reviewed for every model, dataset, and service.
- [ ] Demo script rehearsed twice, with a recorded fallback video.
- [ ] Rollback command documented and tried once.

**Rollback plan**

Keep the previous container image tag and the previous frontend deployment (Cloudflare Pages keeps every deployment). Rolling back is one redeploy of the last good tag. Database migrations are written as reversible, and each one is tested up and down in CI. If the optimizer misbehaves in production, a feature flag switches dispatch to the greedy baseline within seconds, which is why the baseline stays in the codebase permanently.

**First 72 hours after launch**

Check dashboards every few hours: error rate, plan age, solve time, database size, and memory. Collect client feedback in a single list, label each item bug, usability, or new feature, and fix bugs first. Do not ship new features during this window.

## 14. Step-by-step implementation plan

&#91;embedded content: roadmap · 8 phases, 8 gates, 12 weeks\]

The plan assumes about 25 to 30 focused hours a week. Never more than two streams overlap, and the thin slice goes live by Week 4 so every later phase improves something already deployed.

| Gate | Phase and weeks | What you build | Definition of done |
| --- | --- | --- | --- |
| G1 | Foundations, weeks 1 to 2 | Accounts (GitHub, Hugging Face, Cloudflare, Neon). Monorepo, Docker Compose, CI skeleton. `make gpu-check` for PyTorch and CUDA on the 5070. License table. OSM Cairo extract and OSMnx graph. PostGIS schema. Simulator v1 with `sim_config.yaml`. Data quality tests. | `docker compose up` runs one simulated day and CI is green |
| G2 | Thin slice live, weeks 3 to 4 | Greedy and fixed-zone baselines. FastAPI endpoints for orders, plan, and KPIs. SSE stream. Minimal dashboard with map and KPI cards. Deploy API to the free host and the app to Cloudflare Pages. Uptime monitor. | A stranger opens the URL and sees simulated orders and the baseline plan |
| G3 | Optimizer, weeks 5 to 6 | VRPTW model in OR-Tools. Solomon tests and property tests. Rolling-horizon loop with freeze and stability penalty. Fallback ladder. Paired benchmark harness (30 days, 5 seeds). | Beats greedy on late orders with a confidence interval, verified in CI, solve time within target |
| G4 | Data science, weeks 6 to 8 | EDA notebooks. Baselines. LightGBM and N-HiTS forecasts. Travel-time correction. Late-risk model with calibration. MLflow tracking and registry. Model cards. Insight report. Wire forecasts and travel-time corrections into the optimizer and run the forecast-aware dispatch ablation. | Models beat baselines on the golden holdout, the insight report is written, and the predict-then-optimize ablation is reported honestly whether it helps or not |
| G5 | Dashboard and UX, weeks 7 to 10 | All pages. Arabic and right-to-left layout. Scenarios, audit log, roles, Cloudflare Access. Degraded-mode badges. Demo mode and guided tour. Playwright and Lighthouse in CI. | End-to-end tests pass, performance budget met, Arabic reviewed by a native speaker |
| G6 | LLM copilot, weeks 9 to 10 | Action schema. Gateway on your PC. Ollama model. Validators and dry-run diff. 150-case bilingual evaluation set with adversarial/safety metrics and CI fixture mode. Injection tests. Optional QLoRA fine-tune. Tunnel and fallback paths. | At least 90% action accuracy on the evaluation set, measured guardrail/bilingual metrics, and the PC-off fallback works |
| G7 | Hardening, week 11 | Load tests, chaos drills, Grafana alerts, Sentry, backups with a restore test, secret scan, runbook, rollback rehearsal, free-tier headroom check. | The pre-launch checklist in section 13 is fully green |
| G8 | Launch and handover, week 12 | Two demo rehearsals, recorded fallback video, unified evaluation report from the release commit, handover package, client demo, 72-hour watch. | Client sign-off and no open severity-1 bug |

### 14.1 How to delegate implementation safely

This section turns the gates above into bounded work packages suitable for coding agents. Treat each package as a separate issue or agent task. The package list is deliberately ordered by prerequisites: agents may work in parallel only when their dependencies are complete and their file ownership does not overlap.

**Before sending the first coding task (project lead, not an implementation agent)**

1. Create the GitHub repository and confirm the default branch, license, visibility, and issue/PR workflow.
2. Make and record the decisions that affect every other task: Python and Node versions; package manager and lockfile strategy; database provider for deployment; deployment host; routing source (live OSRM or a precomputed matrix); map style/tiles; authentication provider; and which services may be commercial. Verify current provider terms instead of relying on the estimates in this blueprint.
3. Use local Docker Compose as the required development and test environment regardless of the initial cloud provider. Keep provider-specific deployment files isolated under `infra/`.
4. Create `docs/architecture.md`, `docs/adr/`, `docs/api/`, and `docs/agent-contracts/`. Record the decisions above as short ADRs. An agent must not silently choose a competing library, provider, schema, endpoint, or shared type.
5. Give every package below an issue ID, one owner, one branch, explicit dependency IDs, and a reviewer. Set its status to blocked if a dependency is incomplete; do not ask an agent to invent missing contracts.

**Required instructions to include in every agent task**

> Implement only the named package and its acceptance criteria. Read the current architecture and contracts first. Do not change unrelated files, redesign shared interfaces, add a new provider or dependency without approval, or claim a metric that has not been measured. Add focused tests for introduced behavior, run the listed checks, and report exact commands/results. Keep generated data, credentials, and machine-specific files out of git. If a contract is missing or conflicts with the code, stop and report the specific decision needed instead of guessing. Return a summary of changed files, behavior, tests, known limitations, and any follow-up issue.

**Definition of done for every package**

- Its acceptance criteria are demonstrated by tests or a reproducible manual check; "code written" is not completion.
- The task is limited to its owned paths, uses existing conventions, and has no unexplained TODOs, skipped tests, secrets, or generated data committed.
- It includes any necessary documentation/config examples and does not break the agreed API/schema.
- It opens a PR with a concise description, linked task ID, test output, and known limitations. The integration owner reviews and merges; agents do not merge to `main`.
- If an agent discovers a broader requirement, it files a follow-up issue and leaves that out of the PR unless it is required to meet the package's acceptance criteria.

**Parallelism rule:** first establish contracts, then split work by package boundaries. Frontend scaffolding can proceed against a mocked, versioned OpenAPI contract while backend work proceeds; frontend integration cannot be declared done until tested against the real API. Keep to the roadmap's limit of at most two active implementation streams at once; queue otherwise-independent packages rather than overloading integration. Never have two agents edit the same shared schema, migration chain, package manifest, Compose file, or workflow at once. The integration owner alone resolves cross-package conflicts.

### 14.2 Work packages and dependency order

IDs are stable references for issues, dependency tracking, and handoffs. Each package should be a small PR. The owner roles below describe the capability needed, not a required human-versus-agent distinction. A specialist or project lead must make the explicitly marked product, licensing, deployment, and security decisions.

#### Wave 0 — decisions and repository contract (must finish before parallel implementation)

**P00 — Confirm product and provider decisions**  
**Owner:** project lead. **Dependencies:** none.  
List the intended demo user, initial store/zone count, simulation scale, deployment target, data retention, and supported browsers. Verify the current licenses/terms for the hosting, tiles, weather, model, and datasets under consideration; record source URLs, dates checked, permitted use, limits, and fallback in `docs/licenses.md`. Choose one initial provider per deployment component and record alternatives in ADRs.  
**Acceptance:** no core requirement depends on an undecided provider; remaining uncertainty is recorded as a blocker or explicit non-goal. Do not place account credentials in the repository or agent prompts.

**P01 — Establish monorepo and contributor contract**  
**Owner:** platform agent. **Dependencies:** P00.  
Create the directories in section 15 and `docs/implementation-contracts.md`; add `.gitignore`, root and per-package Python project manifests with the P00-approved workspace/package manager and one generated lockfile, root/web package manifests and lockfile, formatting/type-check configuration, environment-variable example files containing placeholders only, and the `README.md` quick-start skeleton. Add a minimal test in each language so the runners are proven. Keep runtime dependencies in their owning package manifest; route shared lockfile changes through the integration owner.  
**Acceptance:** a fresh clone can install all workspace packages using documented commands; lint/type-check/test commands are deterministic; no secrets or large data are tracked; the scaffold and file-level input/output contracts agree with section 15. Submit the file map and commands for later agents.

**P02 — Define domain, event, and API contracts**  
**Owner:** technical lead / backend agent. **Dependencies:** P01.  
Specify canonical IDs, enums, units, UTC timestamp rules, coordinate order/CRS, plan-version semantics, event envelope, idempotency behavior, and error format. Define Pydantic domain/API schemas and an initial versioned OpenAPI contract for orders, riders/stores, current plan, KPIs, re-plan jobs, health, and SSE event types. Write the core schema/migration plan including constraints, indexes, and retention. Keep shared contracts in `packages/core/` and `docs/api/`; do not implement every endpoint in this task.  
**Acceptance:** sample request/response fixtures validate; OpenAPI is generated and checked into or reproducibly emitted to the agreed location; a reviewer confirms units and state transitions are unambiguous. All dependent work uses these definitions.

**P03 — Local development, CI skeleton, and quality commands**  
**Owner:** platform agent. **Dependencies:** P01; P02 for service health checks.  
Add Compose with the selected local Postgres/PostGIS version and health checks, service placeholders that do not require credentials, CI for formatting/lint/type checks and unit tests, and Make targets `setup`, `test`, and `lint`. Document startup, shutdown, migrations, and test-data reset. Add services incrementally in their owning packages rather than prebuilding the entire stack.  
**Acceptance:** `docker compose up --wait` (or its documented equivalent) reaches healthy database state; `make test` and CI pass from a clean checkout; startup failure is visible and actionable.

#### Wave 1 — geography, schema, and repeatable synthetic data (G1)

**D01 — PostGIS migrations and persistence models**  
**Owner:** data/backend agent. **Dependencies:** P02, P03.  
Implement migrations for stores, riders, orders, assignments, events, forecasts, plans, and audit log as specified in section 5. Add foreign keys, useful uniqueness/idempotency constraints, geometry SRID/indexes, UTC-aware timestamps, and migration up/down tests. Avoid storing secrets or real personal data.  
**Acceptance:** migrations build an empty database; rollback/forward migration test passes; invalid duplicate IDs and invalid references are rejected; a sample row can be read back with its geometry and timestamp intact.

**D02 — Cairo geography and routing data acquisition**  
**Owner:** geo/data agent. **Dependencies:** P00; P01.  
Add a documented, repeatable script to download or accept the chosen licensed Cairo OSM extract, crop it to the agreed area, build/validate the drivable graph, and record source, extract date, profile, CRS, and checksum. Keep raw extracts and generated graphs out of git. Add a tiny synthetic fixture for tests so CI does not download the full extract.  
**Acceptance:** the script fails with a useful message on missing input, produces a versioned manifest and graph summary, and a deterministic fixture test confirms coordinate order, bounds, and graph connectivity assumptions.

**D03 — Shared geo/time/validation utilities**  
**Owner:** core agent. **Dependencies:** P02, D01.  
Implement coordinate and initial Cairo Governorate bounds validation (per ADR-003; not full Greater Cairo), snapping interface with an explicit 150 m maximum, UTC parsing/display through `zoneinfo` and `Africa/Cairo`, H3 zone conversion at the selected resolution, and positive capacity/weight/time-window checks. Bounds must be explicitly configured; do not hard-code an approximate extent. Keep routing-engine calls behind a typed interface.

**Acceptance:** unit and boundary tests cover swapped/out-of-bounds coordinates, failed snap, positive and invalid values, and Egypt timezone conversion; no fixed UTC offset is used.

**D04 — Versioned simulator configuration and deterministic generator**  
**Owner:** simulator agent. **Dependencies:** P02, D01, D03.  
Create `apps/simulator/sim_config.yaml` with documented demand, stores, riders, shifts, basket, promised-time, travel-time, noise, weather/holiday, and seed parameters. Generate reproducible stores/riders/orders/events for a selected day and scale; assign stable IDs from seed and input; support a fast demonstration replay. Keep the generator separate from persistence.  
**Acceptance:** same config and seed produce identical logical event data; different seeds vary it; generated data passes D03 checks; the documented command emits a small sample without requiring network access.

**D05 — Simulator persistence and data-quality gate**  
**Owner:** data/simulator agent. **Dependencies:** D01, D04.  
Add a loader that writes a simulation run and event stream transactionally/idempotently, validates data before insert, reports rejected records with reasons, and tags every run with config/version/seed. Add quality tests for duplicate retry, invalid promise times, invalid quantities/coordinates, and event replay.  
**Acceptance:** loading the same run twice does not duplicate records; one invalid record is reported without silently corrupting the run; an accepted run can be replayed and compared by stable IDs.

**D06 — Geography/configuration documentation and licenses**  
**Owner:** documentation agent. **Dependencies:** P00, D02, D04.  
Document data acquisition, required disk/RAM, extraction date, license and attribution, simulator assumptions, calibration sources, how to regenerate assets, and the explicit limitation that simulated performance is not proof of real-world performance.  
**Acceptance:** a new contributor can obtain or generate the small test fixture and understand what may and may not be redistributed.

#### Wave 2 — thin vertical slice (G2; deploy only after local end-to-end works)

**T01 — Baseline dispatch algorithms**  
**Owner:** optimization agent. **Dependencies:** P02, D03, D04.  
Implement deterministic nearest-available-rider and fixed-zone/FCFS baselines behind the agreed optimizer interface. Handle capacity, rider status, shift availability, unreachable travel cost, and unassigned orders. Return explicit reasons and metrics; do not implement OR-Tools in this package.  
**Acceptance:** hand-calculated fixtures verify assignments and unassigned behavior; repeated runs are deterministic; invariants assert every order is assigned at most once and rider capacity is respected.

**T02 — Travel-time provider and test matrix**  
**Owner:** routing agent. **Dependencies:** P02, D03; D02 for real-graph integration.  
Implement the agreed `TravelTimeProvider` interface, a deterministic in-memory test provider, and an adapter to the chosen local routing source (OSRM or precomputed matrix). Normalize inputs/outputs to integer seconds, define unreachable pairs, cap matrix size, and attach source/version metadata.  
**Acceptance:** route costs use seconds consistently; tests cover same-point, unreachable, out-of-bounds, and maximum-size inputs; unit tests do not depend on a public routing endpoint.

**T03 — Order ingestion and read API**  
**Owner:** backend agent. **Dependencies:** P02, D01, D03, D05.  
Implement `POST /orders` with Pydantic boundary validation and `Idempotency-Key`, plus read endpoints needed for orders, stores, and riders. Persist events and current entity state consistently; return documented RFC 7807 errors and stable error codes.  
**Acceptance:** contract tests cover valid ingest, repeated idempotency key, conflicting payload, invalid geometry/time/weight, and database failure; OpenAPI matches the contract.

**T04 — Plan, KPI, and asynchronous re-plan API**  
**Owner:** backend/worker agent. **Dependencies:** T01, T02, T03, P03.  
Implement current-plan and KPI reads, `POST /plan/replan` returning a job ID, worker claim/lease/retry behavior using Postgres `FOR UPDATE SKIP LOCKED`, plan-version creation, and solver metadata. The request thread must not run a long solve. Define job failure visibility and idempotent trigger semantics.  
**Acceptance:** API returns promptly while a worker executes; two workers do not process one job concurrently; status transitions and failure are visible; plan response includes version, trigger, solve time, and degraded flag.

**T05 — SSE updates and reconnect semantics**  
**Owner:** backend agent. **Dependencies:** T04.  
Implement `/stream` for plan/KPI/job updates with event IDs and heartbeat. Document client reconnect using `Last-Event-ID` and polling fallback. Do not publish private data to unauthorized users.  
**Acceptance:** integration test receives an event after a plan change, reconnect resumes without duplicate application, and disconnected clients do not block workers or API requests.

**T06 — Minimal web shell and API client**  
**Owner:** frontend agent. **Dependencies:** P01, P02.  
Build the React/Vite/TypeScript shell, route/layout skeleton, typed API client generated from or checked against OpenAPI, environment-based API URL, reusable loading/error/empty states, and a mock-data adapter for independent UI work. No live map or invented API schema in this task.  
**Acceptance:** web app starts from documented command; API types are checked; mocked overview demonstrates loading, empty, error, and populated states; no secrets are embedded in the bundle.

**T07 — Thin-slice overview, map, and live updates**  
**Owner:** frontend/map agent. **Dependencies:** T05, T06, T02.  
Render KPI cards and a simple map with store, rider, order, and route layers from the current plan; subscribe to SSE and expose connection/staleness state. Include attribution and an alternate state when map tiles are unavailable. Keep rendering data-driven and avoid one DOM marker per order/rider.  
**Acceptance:** browser test loads a seeded demo, updates after a plan event, shows stale/disconnected state, and renders a zero-order day without NaN or broken layout.

**T08 — Local end-to-end demo and seed command**  
**Owner:** integration owner. **Dependencies:** P03, D05, T03, T04, T07.  
Wire Compose and Make targets to migrate, seed one deterministic simulated day, start API/worker/web, and expose readiness checks. Document exact clean-start and reset commands.  
**Acceptance:** a fresh clone reaches an interactive local dashboard using one documented startup sequence; the dashboard shows simulated data and a baseline plan; CI runs a small version of the same flow.

**T09 — First deployment and smoke check**  
**Owner:** deployment specialist/project lead. **Dependencies:** P00, T08.  
Deploy the thin slice using the provider selected in P00, configure secrets out-of-band, HTTPS, CORS, health/readiness checks, frontend environment, and uptime check. Add a manual rollback procedure and avoid exposing internal worker/database ports.  
**Acceptance:** a clean browser can open the URL and view the demo; health checks pass after deploy; deployment is tied to a commit; no secrets appear in logs or source. Provider setup and terms are reviewed by the project lead.

#### Wave 3 — optimization and evidence (G3)

**O01 — Static VRPTW solver**  
**Owner:** operations-research agent. **Dependencies:** T01, T02, P02.  
Implement the agreed OR-Tools model behind the optimizer interface: rider starts/current node, order pickup-ready and delivery, capacity, shift limits, soft lateness, unassigned-order penalty, stable integer seconds, bounded solver time, and explainability fields. Put weights/settings in validated config.  
**Acceptance:** hand-built feasible/infeasible cases verify route/order assignments and penalties; solver respects all hard invariants; timeout is bounded and status is explicit; tests do not rely on a specific optimum when multiple equal solutions exist.

**O02 — Solver invariants and Solomon benchmark tests**  
**Owner:** optimization test agent. **Dependencies:** O01.  
Add property-based small-instance tests for capacity, shift, uniqueness, pickup-before-delivery, and non-decreasing route time. Add a licensed/redistributable benchmark acquisition note and a small CI subset of Solomon cases; keep larger runs opt-in. Compare using a documented cost convention and tolerance.  
**Acceptance:** deliberately malformed routes fail the invariant validator; CI subset is deterministic and fast; benchmark output records instance, configuration, objective, runtime, and known comparison source.

**O03 — Fallback ladder and degraded plan contract**  
**Owner:** worker/optimization agent. **Dependencies:** O01, T04.  
Implement solver success, timeout-with-incumbent, heuristic fallback, and previous-plan retention paths. Surface dropped orders, degraded reason, alert/event, and traceable plan version. Keep fallback available behind a feature flag.  
**Acceptance:** injected solver timeout/failure tests exercise every branch; no branch returns an unlabelled empty/success-shaped plan; previous plan is preserved if all new planning paths fail.

**O04 — Rolling-horizon event handling**  
**Owner:** dispatch/worker agent. **Dependencies:** O03, D05.  
Consume rider status, cancellation, new order, and manual-replan events; coalesce bursts; freeze picked-up orders; start riders at current position/time; apply configurable stability penalty; reject stale plan applies. Record the input event watermark and plan diff.  
**Acceptance:** replay tests show picked-up orders are not dropped/reassigned, duplicate events are idempotent, stale confirms conflict, and near-equal cycles do not churn without the configured improvement threshold.

**O05 — Paired benchmark runner and report**  
**Owner:** benchmark/data-science agent. **Dependencies:** T01, O01, O04, D04.  
Replay identical event logs/configs through both baselines and optimizer for the agreed 30 days/5 seeds; compute all metrics in section 7, paired differences, bootstrap confidence intervals, and Wilcoxon signed-rank test. Store raw run metadata, scripts, and generated reports separately; do not commit large datasets.  
**Acceptance:** rerunning a seed is reproducible; output includes per-day results and methodology; report states negative or inconclusive outcomes honestly and does not claim a target without evidence.

#### Wave 4 — forecasting, model lifecycle, and insights (G4; run only after data is reproducible)

**M01 — Leakage-safe dataset and feature contracts**  
**Owner:** ML/data agent. **Dependencies:** D04, D05, P02.  
Build reproducible time-indexed datasets by H3 zone and 15-minute bucket, define feature/label timestamps and missingness, create rolling-origin folds (at least four), fixed golden holdout, and shared offline/serving feature functions. Keep the split and simulator config versioned.  
**Acceptance:** leakage tests prove future events/weather are excluded; offline/serving feature contract tests agree; a new zone and missing bucket have explicit behavior.

**M02 — Seasonal-naive baseline and LightGBM forecast**  
**Owner:** forecasting agent. **Dependencies:** M01.  
Implement seasonal-naive benchmark and a CPU-capable LightGBM global model for 1–4 hour forecasts. Evaluate WAPE/MASE and interval metrics as applicable by time fold and simulator seed/config; record dependencies and random seeds. Keep N-HiTS optional.  
**Acceptance:** benchmark report compares model against seasonal naive on the same golden holdout and measures the target of at least 15% lower WAPE; artifacts include feature/config/data hashes; if the model fails to beat baseline, pipeline still completes and reports failure rather than promoting it.

**M03 — Travel-time correction and late-risk models**  
**Owner:** ML agent. **Dependencies:** M01, T02, O01.  
Train/evaluate travel-time quantile correction and late-risk model using only available-at-decision-time features. Calibrate late-risk scores, choose threshold using documented costs, and define safe missing-model behavior.  
**Acceptance:** time-based evaluation, calibration plots/metrics, feature leakage tests, and a model card exist; absent/corrupt model is reported and uses the explicitly agreed safe fallback.

**M04 — MLflow experiments, model artifact, and promotion gate**  
**Owner:** ML platform agent. **Dependencies:** M02, M03.  
Track run parameters, data/config/git hashes, metrics, and plots; define model artifact format, versioning, model card, champion/challenger comparison, latency/data checks, and promotion/rollback procedure. Keep training local as specified; serving loads a pinned artifact.  
**Acceptance:** a small local training run can be reproduced and logged; a candidate that fails a gate is not promoted; serving identifies the exact loaded version.

**M05 — Forecast endpoint and optimizer integration**  
**Owner:** backend/ML integration agent. **Dependencies:** M03, M04, T04, O01.  
Persist/retrieve forecast intervals by zone/bucket and expose `/forecast`; add optional forecast/travel-time signals to planning only behind a feature flag, with baseline behavior unchanged when artifacts are unavailable.  
**Acceptance:** API contract tests cover stale/missing forecast; A/B replay compares with and without model signal on identical runs; no claimed improvement without benchmark evidence.

**M06 — Insight analysis and limitations report**  
**Owner:** data-science/documentation agent. **Dependencies:** O05, M02, M03.  
Create rerunnable EDA/analysis for lateness drivers, batching, SHAP, rider utilization, weather/Friday effects, placement/shift recommendation, and ±20% demand sensitivity. Write `docs/insight-report.md` with assumptions, sample sizes, uncertainty, limitations, and commands to reproduce.  
**Acceptance:** every number is generated by a checked-in script/notebook and traceable to a run; simulated-data limitations are prominent; no unsupported causal claims.

**M07 — Forecast-aware dispatch ablation**  
**Owner:** evaluation/data-science agent. **Dependencies:** M05, O05.  
Add `evals/run_forecast_ablation.py` to replay identical event logs, configs, and seeds through greedy and optimizer variants with forecast/travel-time/late-risk signals disabled and enabled. Use only predictions available at decision time, record model/artifact/feature hashes with config and seed metadata, and reuse the O05 paired-statistics machinery. Compare late-order rate, average/P95 lateness, total distance, rider utilization, orders per rider-hour, batching, unassigned orders, and solve latency.  
**Acceptance:** fixed seed/config replays reproducibly; reports include per-day paired differences, confidence intervals, methodology, and explicit negative or inconclusive outcomes under `evals/reports/ablation/`; forecast-aware dispatch is not claimed to help unless the ablation supports it; generated reports are not hand-edited and large raw runs stay out of git.

#### Wave 5 — product UI, roles, and accessibility (G5)

**U01 — Design system, navigation, responsive behavior, and localization foundation**  
**Owner:** frontend agent. **Dependencies:** T06.  
Set up shared components/theme, responsive shell, route guards, English/Arabic message catalogs, language switch, RTL direction/layout behavior, and accessible focus/keyboard patterns. Build from translated strings, not hard-coded UI copy.  
**Acceptance:** automated tests switch language and direction; core shell is usable at desktop/tablet widths and with keyboard navigation; missing translation keys fail a check or are detected.

**U02 — Overview and live map product experience**  
**Owner:** frontend/map agent. **Dependencies:** U01, T07, T04.  
Implement map layers, filters, selected entity detail drawer, legend, route/replay controls, viewport filtering, clustering, loading/empty/error states, staleness and degraded badges.  
**Acceptance:** browser test works with 1,500 orders/60 riders fixture and measures the 60 FPS target on the recorded test device; no one-DOM-node-per-point rendering; map/tiles failure leaves usable KPIs and clear error/attribution.

**U03 — Orders and riders workflows**  
**Owner:** frontend agent. **Dependencies:** U01, T03, T04, T10.  
Add searchable/sortable orders and riders tables with virtual scrolling where needed, filters, risk/ETA/status display, entity details, CSV export, and dispatcher actions for rider availability/capacity and order priority through the confirmed-action flow (not direct local mutation).  
**Acceptance:** viewer cannot see enabled mutation controls; dispatcher changes show pending/confirmed/error states and use the API's plan-version/idempotency behavior; large fixture remains responsive; Arabic and long-name cases are covered.

**U04 — Forecast, scenarios, insights, health, audit, and settings pages**  
**Owner:** frontend agent. **Dependencies:** U01, M05, M06, T10.  
Implement the remaining pages in priority order: forecast intervals and actual-vs-predicted; one scripted what-if if full scenario engine is not ready; insight report visualizations; system health; audit search/export; and admin-only settings. Hide or clearly label unavailable capabilities instead of showing fabricated metrics.  
**Acceptance:** each page has loading/empty/error states; charts have accessible text summaries; health, audit, scenario, and settings data come from authorized APIs; scripted what-if cannot mutate live state; viewer/dispatcher cannot access admin settings.

**U05 — Authentication, authorization, and audit enforcement**  
**Owner:** security/backend specialist. **Dependencies:** P00, P02, T03.  
Implement viewer/dispatcher/admin authorization at the API boundary, short-lived tokens/session handling per ADR, permission checks for every mutation, actor attribution, audit events, and Cloudflare Access integration only at the chosen deployment layer. Frontend hiding is not authorization.  
**Acceptance:** API tests prove viewer is denied mutations, dispatcher cannot change admin settings, admin actions are audited, expired/invalid tokens are rejected, and deployment configuration is documented. Specialist review required before launch.

**T10 — Operations, scenario, audit, and health APIs**  
**Owner:** backend agent. **Dependencies:** T03, T04, U05; M05 for forecast-backed scenario outputs.  
Implement the remaining agreed API contracts: rider availability/capacity and order-priority changes; scenario list/run/save with runs isolated from live state; role-filtered audit-log reads; admin-only settings reads/updates; and health/readiness endpoints. Enforce authorization, idempotency, plan-version conflicts, and audit logging on every mutation. Coordinate `/metrics` implementation with R01 rather than exposing sensitive operational data.  
**Acceptance:** API contract tests cover each role, duplicate/stale mutations, audit contents, scenario isolation, invalid settings, and unhealthy dependencies; read-only scenarios cannot mutate production plans; OpenAPI matches the agreed contract.

**U06 — Frontend quality gates and user flows**  
**Owner:** web test agent. **Dependencies:** U02, U03, U04, U05, T08.  
Add Playwright flows for login/role behavior, map load, confirmed action and conflict, Arabic/RTL layout, and cold-start/retry states. Add axe checks and Lighthouse budgets; set justified initial budgets and capture the measurement environment.  
**Acceptance:** tests run in CI against Compose; failures include screenshots/traces; accessibility has no unresolved critical violations; the initial JavaScript shell is below 300 KB gzipped and first load is below 3 seconds on the agreed mid-range test profile, with thresholds measured rather than assumed.

#### Wave 6 — copilot (G6; must never bypass the API permission/confirmation path)

**C01 — Action schema and labeled evaluation set**  
**Owner:** LLM/evaluation agent. **Dependencies:** P02, U05.  
Define versioned typed allowlist schemas for every action in section 8, including required arguments, units, entity identifiers, risk/confirmation policy, clarification/refusal outcomes, and examples. Build `evals/copilot_150.jsonl` with labels and language/adversarial categories; ensure it contains no real personal data.  
**Acceptance:** schema validates all fixtures; dataset has exactly 150 quality-reviewed labeled cases with documented category counts and scoring rules; none can apply actions directly.

**C02 — Deterministic action validator and entity resolver**  
**Owner:** backend/LLM safety agent. **Dependencies:** C01, P02, U05.  
Validate schema, entity existence/ambiguity, ranges, user permission, plan version, and allowlist. Resolve Arabic-Indic digits and safe text normalization without using untrusted order/address text as instructions. Return structured clarify/refuse errors.  
**Acceptance:** unit tests cover unknown/ambiguous entities, out-of-range values, wrong role, stale plan, injection text, and Arabic numerals; invalid actions have no side effects.

**C03 — Local model gateway and provider fallback**  
**Owner:** local inference agent. **Dependencies:** P00, C01.  
Implement the local Ollama/llama.cpp adapter behind a narrow provider interface, secret-authenticated gateway, request timeout/size/rate caps, health status, and approved fallback order (local model, permitted API if configured, structured form). Do not expose the model port directly.  
**Acceptance:** tests use a fake provider and cover offline, timeout, malformed response, and rate limit; local setup and model/license requirements are documented; credentials are never logged.

**C04 — Dry-run, confirmation, undo, and audit workflow**  
**Owner:** backend/frontend integration agent. **Dependencies:** C02, C03, O03, U03, U05.  
Wire instruction → proposed typed action → validation → simulation/dry-run → before/after plan diff → explicit confirmation with plan version and idempotency → audit. Add the agreed 60-second undo only if the underlying operation can be safely reversed; otherwise document the limitation and do not claim undo.  
**Acceptance:** duplicate confirms do not apply twice; stale plan conflicts; cancel has no effect; successful action has before/after audit record; LLM never calls the solver or mutates data directly.

**C05 — Bilingual guardrailed copilot evaluation and adversarial report**  
**Owner:** evaluation/security agent. **Dependencies:** C01, C02, C04.  
Implement `evals/run_copilot_eval.py` to run deterministic fixture evaluation in CI and live-model evaluation locally. Report schema validity, exact action match, entity resolution accuracy, correct clarification/refusal, unsafe-action refusal rate, clarification rate on ambiguous cases, fallback rate, latency, and cost per proposal, broken down by locale (English, Arabic, Franco-Arabic, and mixed) and category. Cover prompt injection through order notes, names, and addresses; hallucinated numbers; requests for SQL, code, or direct mutation; infeasible or out-of-scope actions; stale plan versions; malformed model output; and model outage. Exercise dry-run proposal generation, explicit confirmation, audit entry, and the deterministic parser/structured-form fallback without allowing the model to mutate state.  
**Acceptance:** reports are versioned with model/prompt/schema/eval-set hashes and clearly label fixture versus live results; the 90% action-accuracy target is measured, not hard-coded as passed; unsafe-action refusal and clarification/refusal correctness are measured; regressions fail the appropriate gate; safe fallback works with the PC and model unavailable and never reports fabricated success.

#### Wave 6.5 — unified evaluation evidence (cross-cutting; after O05, M07, and C05)

**E01 — Unified evaluation harness and reproducible benchmark report**  
**Owner:** evaluation/data-science agent. **Dependencies:** O05, M07, C05.  
Implement `evals/run_all.py` (plus a `make eval` target coordinated with the integration owner) to run the dispatch benchmark, forecast-aware ablation, and copilot evaluation from explicit config and seed inputs and generate `evals/reports/unified/<report-id>/report.json` and `report.md`. Record the git commit SHA, config and input-data hashes, seeds, component report hashes, dispatch and forecasting metrics with paired differences/confidence intervals where applicable, copilot safety and accuracy metrics, explicit negative/inconclusive outcomes, synthetic-data disclosure, limitations, and the exact reproduction command. Keep a deterministic fixture mode for CI; live model runs remain local/opt-in and must be labeled as such.  
**Acceptance:** one command reproduces a fixed-seed fixture report with identical metrics and hashes; any missing input or failed sub-run exits nonzero and leaves no success-shaped report; no hand-edited or hard-coded metrics; fixture and live evidence are separated; every displayed claim traces to a generated artifact; the Make target is verified if added.

#### Wave 7 — reliability, release, and handover (G7–G8)

**R01 — Structured logs, metrics, alerts, and error reporting**  
**Owner:** observability agent. **Dependencies:** P03, T04, O03, C03.  
Add request/correlation IDs through API and worker, structured redacted logs, Prometheus metrics from section 11, dashboards, alert rules, and Sentry configuration. Keep labels low-cardinality; do not log prompts or synthetic/customer text unless explicitly necessary and redacted.  
**Acceptance:** a test request is traceable across API/worker; key alerts can be triggered in staging; no credentials or sensitive payloads appear in captured logs.

**R02 — Backup, retention, restore, and recovery runbook**  
**Owner:** platform/data agent. **Dependencies:** D01, T08, P00.  
Implement database backup and retention/pruning scripts compatible with selected provider, document secrets/permissions and restore procedure, and test restore to a clean database. Define event retention and storage-cap alert thresholds.  
**Acceptance:** a dated restore drill rebuilds a working demo and verifies row counts/integrity; backup is not public; failures alert and do not report false success.

**R03 — Load, resilience, and security checks**  
**Owner:** QA/platform/security specialists. **Dependencies:** T08, O03, U06, R01, R02.  
Run target load (50 dashboards, 500 orders/minute), bounded solver pressure tests, and chaos drills (worker stopped, DB unavailable, LLM unavailable, SSE disconnect). Add dependency/secret/container scans and resolve findings or record accepted risk with owner and deadline. Do not run destructive tests against production.  
**Acceptance:** results include hardware/host, workload, latency/error percentiles, resource use, and pass/fail; all fallbacks are observed; no unresolved high-severity issue is waived without explicit project-lead sign-off.

**R04 — Deployment automation, smoke checks, and rollback**  
**Owner:** deployment specialist. **Dependencies:** T09, U06, R01, R02.  
Automate build/deploy for the selected provider, pin image/artifact versions, run migrations safely, gate traffic on readiness and smoke tests, retain previous good release, and document rollback/feature flag to greedy. Keep provider secrets in secret stores.  
**Acceptance:** staging deploy from a known commit succeeds; injected health failure prevents promotion or triggers rollback; migration and rollback behavior are rehearsed; deployed SHA is visible.

**R05 — Corner-case status and operational runbook**  
**Owner:** QA/documentation agent. **Dependencies:** relevant implementation packages, R01.  
Create `docs/corner-cases.md` from section 12 with owner, test reference, implementation status, and known limitations; create `docs/runbook.md` mapping each alert/failure to diagnosis, mitigation, escalation, and recovery.  
**Acceptance:** every launch-critical corner case maps to an automated test or a recorded manual check; no item is marked complete without evidence; on-call steps do not require undocumented local knowledge.

**R06 — Release candidate and client handover**  
**Owner:** project lead, with documentation agent. **Dependencies:** all G1–G7 acceptance criteria.  
Freeze scope; run the entire pre-launch checklist; generate the unified benchmark/forecast-ablation/copilot evaluation report from the release commit; verify demo accounts/roles; rehearse demo twice; prepare recorded fallback, limitations page, architecture/API docs, restore/rollback notes, and cost/provider migration note.  
**Acceptance:** checklist is signed with links to evidence; release commit matches deployed version; no open severity-1 issue; measured CV/client claims match reports; first 72-hour watch has named owner and schedule.

### 14.3 Dependency graph and safe parallel batches

Use the IDs above in issue dependencies. A package not listed as a prerequisite may be parallelized only if it does not edit the same owned paths or shared contracts.

```text
P00 -> P01 -> P02 -> P03
P02 + P03 -> D01 -> D03 -> D04 -> D05
P00 + P01 -> D02
P02 + D01 + D03 + D05 -> T03 -> T04 -> T05
P02 + D03 + D04 -> T01
P02 + D03 (+ D02 for real-graph integration) -> T02
P01 + P02 -> T06
T05 + T06 + T02 -> T07
P03 + D05 + T03 + T04 + T07 -> T08 -> T09
T01 + T02 -> O01 -> O02
O01 + T04 -> O03 -> O04
T01 + O01 + O04 + D04 -> O05
D04 + D05 + P02 -> M01 -> (M02, M03) -> M04
M03 + M04 + T04 + O01 -> M05
M05 + O05 -> M07
O05 + M02 + M03 -> M06
T06 -> U01
U01 + T07 + T04 -> U02
U01 + T03 + T04 + U05 + T10 -> U03
U01 + M05 + M06 + T10 -> U04
P00 + P02 + T03 -> U05
T03 + T04 + U05 -> T10
P02 + U05 -> C01 -> C02
P00 + C01 -> C03
C02 + C03 + O03 + U03 + U05 -> C04 -> C05
U02 + U03 + U04 + U05 + T08 -> U06
P03 + T04 + O03 + C03 -> R01
P00 + D01 + T08 -> R02
T08 + O03 + U06 + R01 + R02 -> R03
T09 + U06 + R01 + R02 -> R04
R01 -> R05
O05 + M07 + C05 -> E01 -> R06
G1-G7 acceptance -> R06
```

**Good parallel batches after their prerequisites** (choose no more than two active streams at a time)

- After P02/P03: run the data foundation stream (D01, then D03/D04/D05) alongside frontend scaffolding (T06); keep D02 queued or pair it with the geo stream when capacity permits.
- After D03/D04: run the simulator/data stream (D05 and data-quality checks) alongside the dispatch stream (T01/T02); frontend can continue using T06's mocked fixtures.
- After T04/T05: run backend/optimizer work (O01/O02/O03) alongside frontend/API integration (T07/U01), respecting each package's exact dependencies.
- After M01: M02 and M03 can run as one forecasting stream with separate owners if they share the feature contract and do not edit the same manifest/artifacts; keep UI work as the second stream.
- During G5/G6: run a UI stream and a copilot/evaluation stream separately; C04 waits for API permissions, solver dry-run, and UI confirmation contracts.
- After O05/M05/C05: run M07 forecast-aware ablation, then E01 unified evidence report as one evidence stream; do not start E01 while any input runner is incomplete or missing.
- During hardening: pair operational reliability work with documentation or release preparation; non-production load tests must not compete with the same constrained staging environment.

**Do not parallelize:** shared schema or migration edits; simultaneous dependency-manifest changes; multiple agents modifying Compose/CI; model-serving changes before artifact format is agreed; confirmation UI before API authorization/version semantics exist; deployment changes before a provider decision; any two tasks that both claim ownership of the same files.

### 14.4 Agent handoff template

Copy this template into each issue or agent prompt and fill every bracket. Link the parent blueprint and relevant ADR/API contract. Keep one package per agent assignment.

```text
Task ID and title: [for example T03 — Order ingestion and read API]
Goal: [one observable outcome]
Dependencies and evidence complete: [IDs plus links]
Read first: [architecture, ADRs, API contract, relevant code]
Owned paths: [explicit files/directories]
Do not edit: [shared or other-agent-owned paths]
Implementation steps:
1. [specific behavior]
2. [specific behavior]
3. [error/edge behavior]
Tests and exact commands: [focused tests, lint/type checks]
Acceptance criteria: [observable pass/fail statements]
Out of scope: [adjacent features not included]
Stop and ask the project lead if: [missing contract/provider/security decision]
Return: changed files, behavior, commands/results, limitations, follow-up issues
```

**Agent-sized first batch:** the project lead completes P00 first. Then assign P01; once it is merged, assign P02; once P02 is accepted, P03 and eligible data/UI packages can start according to their listed dependencies. Do not mark draft contracts or provider research complete until the project lead has approved the relevant decisions.

### 14.5 Integration owner checklist

The project lead remains responsible for product decisions and integration; delegation does not transfer release accountability.

- Before assignment: dependency issues are done; API/schema/units are linked; file ownership is non-overlapping; agent has only the required repository access.
- At PR review: compare changed paths against package scope; inspect tests and error paths; verify no secrets, downloaded datasets, or machine-specific settings; run checks against the target branch.
- At integration: merge only after required dependencies land; run migration, Compose, API contract, and relevant browser tests; resolve duplicate/conflicting implementations at the contract owner.
- At each gate: record evidence links, known failures, measured targets, and explicit go/no-go decision. Do not advance a gate based only on an agent's summary.
- Before launch: use section 13's checklist and section 16's handover; update this plan's package status in the issue tracker, not by treating this blueprint as a live task board.

**Weekly rhythm**

- Monday: pick the one outcome for the week and update the risk register.
- Daily: commit small, keep `main` deployable, and write one corner-case test for whatever you touched.
- Friday: demo the live URL to yourself, run the benchmark, update the CHANGELOG, and write down what slipped and why.

**If you fall behind, cut in this order**

1. The QLoRA fine-tune (prompted base model is enough).
2. N-HiTS (keep LightGBM and the seasonal baseline).
3. The Scenarios page (keep a single scripted what-if).
4. Second routing option (keep one of OSRM or the H3 matrix).

Never cut tests, the baseline comparison, the fallback ladder, monitoring, or the honest limitations page. Those are what make it production-grade.

## 15. Repository structure and conventions

Use one monorepo so a single clone and a single CI pipeline cover everything. The detailed scaffold, exact file map, and input/output contracts for implementation agents are in [`docs/implementation-contracts.md`](./docs/implementation-contracts.md); shared domain/event and API contracts are in `docs/contracts/`. Treat those files as the implementation-level expansion of this summary.

```
dispatchiq/
  apps/
    api/                 FastAPI app, routers, schemas, auth
    worker/              solver worker, job queue, fallback heuristics
    simulator/           order and event generator, sim_config.yaml
    copilot_gateway/     LLM gateway, action schema, validators (runs on PC)
    web/                 React + Vite + TypeScript dashboard
  packages/
    core/                domain models, time and geo utils, shared feature code
    persistence/         shared Postgres/PostGIS models and repositories; migrations live in infra/db
    optimizer/           VRPTW models (OR-Tools, PyVRP), greedy baselines
    forecasting/         features, training, evaluation, model cards
  data/
    raw/ processed/      git-ignored, versioned with DVC or documented scripts
    benchmarks/          Solomon instances, golden evaluation sets
  notebooks/             EDA and insight notebooks (clean, re-runnable)
  evals/
    copilot_150.jsonl    labeled instructions
    reports/             stored benchmark and model results
  infra/
    docker/ compose.yaml Dockerfiles
    ci/                  workflows, deploy scripts
    grafana/ prometheus/ dashboards and alert rules
  docs/
    architecture.md  adr/  runbook.md  corner-cases.md  licenses.md
    contracts/  api/  user-guide/  insight-report.md
  AGENTS.md              implementation-agent instructions and stop conditions
  Makefile  pyproject.toml  README.md  CHANGELOG.md
```

**Conventions**

- Python 3.11 or newer, type hints everywhere, ruff and mypy in CI.
- Conventional commits and semantic version tags (`v0.1.0` for the first deploy).
- One architecture decision record per major choice (why OR-Tools, why SSE over WebSockets, why H3). Short ADRs show engineering judgment.
- Every config value lives in a file or environment variable, never inline.
- A `docs/runbook.md` listing each alert and what to do when it fires.
- Use DVC (free) or a documented download script for datasets; never commit large data files.

## 16. Client delivery, handover and portfolio framing

**Handover package**

- Live URL with demo accounts (viewer, dispatcher) and a short "read this first" page.
- A 10-minute screen-recorded walkthrough, and a 2-page executive summary with the benchmark table.
- The insight report (section 6) as a PDF and as the Insights page.
- Architecture diagram, runbook, API docs, and the license table.
- A written limitations and assumptions page: simulated data, free-tier availability, what a paid production deployment would change.
- A migration note: how the same containers run on a paid host, plus the cost estimate for it.

**Demo script (12 minutes)**

1. The problem in one minute: late orders cost money; here is the baseline day.
2. Run the same day with the optimizer. Show the paired KPI comparison.
3. Open the live map and replay the Friday 8 pm rush.
4. Use the copilot: "Rider 4 is out for 30 minutes." Show the dry-run diff, confirm, watch re-planning.
5. Open the Forecast page and show next-hour demand with intervals.
6. Open System health and show a degraded-mode example and the fallback.
7. Close with the honest limits and what a pilot with real data would measure.

**What this proves to a recruiter**

| Skill area | Evidence in the project |
| --- | --- |
| Operations research | Dynamic VRPTW, benchmark against Solomon instances, paired statistical comparison |
| Data science | Forecasting, quantile models, calibration, leakage-safe validation, insight report |
| ML engineering | MLflow registry, champion and challenger promotion, drift monitoring |
| LLM engineering | Schema-constrained actions, guardrails, 150-case evaluation, optional QLoRA fine-tune |
| Data engineering | Event store, PostGIS schema, pipelines, backups, replayable simulation |
| Software engineering | CI/CD, tests, observability, security, runbook, rollback |
| Product sense | Client dashboard, Arabic and English UI, demo mode, honest limitations |

**CV bullets (fill in your real numbers after the benchmark)**

- Built DispatchIQ, a dynamic delivery dispatch system (OR-Tools VRPTW, rolling-horizon re-optimization) that cut late orders by X% and distance per order by Y% versus a greedy baseline across 30 simulated days.
- Trained and validated demand and ETA models (LightGBM, N-HiTS) on an RTX 5070 with MLflow tracking; improved WAPE by Z% over a seasonal baseline using leakage-safe rolling-origin validation.
- Designed a schema-constrained LLM copilot with confirmation workflows and a 150-case evaluation set reaching N% action accuracy in English and Arabic.
- Shipped a free-tier production deployment with CI/CD, monitoring, load and chaos tests, and a documented rollback and runbook.

Only write numbers you measured. If the optimizer loses in some scenarios, say so; an honest result with confidence intervals reads as more senior than a perfect-looking one.

**Terms to check before calling it a client product**

A few free services restrict commercial use (for example some weather and hosting plans). For a portfolio demo you are likely fine, but if a paying client will run it, review each license and switch the restricted pieces to commercial or self-hosted options. I have not verified current terms for every provider, so confirm them on each provider's site in Week 1.
