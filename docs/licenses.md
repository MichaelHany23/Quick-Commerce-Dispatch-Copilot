# Data, Model, and Service License Register

**Status:** **P00 approved for non-commercial portfolio and demo use (`2026-12-08`)** by Project Lead. Commercial/client deployment remains **gated**: commercial-restricted items (`Open-Meteo` free API, `Amazon Last Mile`, `Instacart 2017`) must be replaced or upgraded, and primary terms re-verified, before any commercial launch.

Do not use a provider, dataset, tile source, model, or downloaded extract for a commercial client deployment until the project lead verifies the current primary terms directly, upgrades/replaces non-commercial items, and updates the approval scope below. Record the date checked and retain a source URL or archived terms reference.

> **Critical commercial-use findings from 2026-12-08 review:**
> - **Open-Meteo free tier** is **non-commercial only**; commercial use requires a paid subscription (`$29/mo+`) or self-hosting.
> - **Amazon Last Mile Routing Research Challenge dataset** (`CC BY-NC 4.0`) and **Instacart 2017 dataset** (non-commercial terms) **cannot be used in commercial products**; use only for non-commercial research/portfolio calibration or replace before commercial launch.
> - **Google AI Studio free tier** allows human review and model training on prompts/responses; **do not** send sensitive/client data through the free tier.
> - **OpenRouter `:free` endpoints** may route to third-party providers that log or train on prompts unless privacy/training opt-out filters are enabled.
> - **Public OSM tile servers (`tile.openstreetmap.org`) and public Nominatim** forbid heavy/bulk production usage; use OpenFreeMap, self-hosted PMTiles/Protomaps, or cached/self-hosted geocoding.

---

## Summary Register (Master Categories)

| Component/item and version | Intended use | License/terms URL | Date checked | Commercial use/redistribution allowed? | Quota/attribution obligations | Approved by | Fallback/status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Python/Node dependencies (FastAPI, Pydantic, SQLAlchemy, GeoAlchemy2, Alembic, OR-Tools, PyVRP, LightGBM, OSMnx, H3, `holidays`, `hijri-converter`, React, Vite, MapLibre GL JS, deck.gl, ECharts, TanStack Query) | Build and runtime | PyPI / GitHub / npm per-package licenses (MIT, Apache-2.0, BSD-3-Clause) | 2026-12-08 | Yes (permissive OSI licenses on listed core packages; full lockfile audit via `pip-licenses` / `license-checker` required in P01) | Preserve copyright notices, `LICENSE` texts, and Apache-2.0 `NOTICE` files | Project Lead (Portfolio/Demo, 2026-12-08) | `APPROVED_PORTFOLIO_DEMO` — generate full SBOM/license report once `uv.lock` and `pnpm-lock.yaml` exist |
| Cairo OSM extract (Geofabrik Egypt `.osm.pbf`) and routing engine (OSRM / Valhalla) | Simulation and road-network routing | https://www.openstreetmap.org/copyright ; https://www.geofabrik.de/en/legal.html ; https://project-osrm.org/ | 2026-12-08 | Yes (ODbL v1.0 for OSM data; BSD-2-Clause for OSRM; MIT for Valhalla routing) | Mandatory attribution (`© OpenStreetMap contributors`, ODbL); if redistributing a modified/derivative database, ODbL Share-Alike applies; do not commit raw extracts | Project Lead (Portfolio/Demo, 2026-12-08) | `APPROVED_PORTFOLIO_DEMO_ODBL_ATTRIBUTION` — Fallback: precomputed H3/road matrix for thin slice |
| Map style/vector tiles (OpenFreeMap, Protomaps PMTiles & Basemaps) | Client dashboard map | https://openfreemap.org/terms ; https://protomaps.com/ ; https://docs.overturemaps.org/ | 2026-12-08 | Yes (OpenFreeMap allows commercial use; PMTiles spec CC0 / libs BSD-3-Clause; Protomaps styles CC0; OSM-derived tile data ODbL) | Mandatory map attribution (`OpenFreeMap © OpenMapTiles Data from OpenStreetMap` or `© OpenStreetMap contributors`); avoid `tile.openstreetmap.org` in production | Project Lead (Portfolio/Demo, 2026-12-08) | `APPROVED_PORTFOLIO_DEMO` — Fallback: self-hosted Cairo PMTiles archive on Cloudflare R2/Pages or degraded non-map KPI view |
| Weather source (Open-Meteo API / self-hosted) | Simulation and forecast weather features | https://open-meteo.com/en/terms ; https://open-meteo.com/en/features#licence | 2026-12-08 | **Free API: NO (Non-commercial only)**; Paid plans (`$29/mo` Standard, 1M calls/mo) or self-hosted server: Yes | CC-BY 4.0 attribution on free non-commercial tier; no ads/subscriptions/commercial operations on free tier | Project Lead (Portfolio/Demo only, 2026-12-08) | `APPROVED_NON_COMMERCIAL_ONLY` — Fallback: synthetic weather config in `sim_config.yaml`, self-hosted Open-Meteo, or paid plan before client use |
| Forecast/copilot model weights & inference (`Qwen2.5-7B-Instruct`, `Qwen3-8B`, Ollama, `llama.cpp`, Groq, Google AI Studio, OpenRouter) | Local/fallback copilot inference & MLflow tracking | https://huggingface.co/Qwen/Qwen3-32B/raw/main/LICENSE (Apache-2.0); Ollama/llama.cpp MIT; MLflow Apache-2.0 | 2026-12-08 | **Weights & local runtimes: Yes** (Apache-2.0 / MIT). **Cloud free APIs:** Groq/OpenRouter allow dev/commercial subject to provider/model terms; Google AI Studio free tier logs/trains on prompts | Preserve Apache-2.0 / MIT notices; verify each specific HF/OpenRouter model license; enable OpenRouter training-opt-out if used; never send PII/secrets to free cloud LLMs | Project Lead (Portfolio/Demo, 2026-12-08) | `APPROVED_PORTFOLIO_DEMO` — Fallback: structured deterministic command form when local GPU/LLM is offline |
| Public calibration datasets (Overture Maps Places, Amazon Last Mile, Instacart 2017, Kaggle datasets) | Simulator and model calibration | https://docs.overturemaps.org/ ; https://cdla.dev/permissive-2-0/ ; https://registry.opendata.aws/amazon-last-mile-challenges/ ; https://creativecommons.org/licenses/by-nc/4.0/legalcode.txt | 2026-12-08 | **Overture Places: Yes** (CDLA-Permissive-2.0 / Apache-2.0; ODbL for OSM-derived themes). **Amazon Last Mile (`CC BY-NC 4.0`) & Instacart 2017: NO (Non-commercial only)**. Kaggle varies per dataset | Keep CDLA/CC notices; **exclude Amazon Last Mile and Instacart from any commercial pipeline or paid client deliverable**; never commit raw datasets | Project Lead (Portfolio/Demo only, 2026-12-08) | `APPROVED_NON_COMMERCIAL_CALIBRATION_ONLY` — For commercial use, calibrate solely from Overture Places (CDLA-2.0), OSM (ODbL), or synthetic/client-owned data |
| Hosting/database/auth/monitoring providers (Cloudflare Pages/Access/Tunnel, Neon, Supabase, Render, HF Spaces, Cloud Run, Oracle Always Free, Grafana Cloud, Sentry, UptimeRobot) | Client-facing deployment and observability | https://www.cloudflare.com/terms/ ; https://neon.tech/terms ; https://sentry.io/terms/ | 2026-12-08 | Yes on free tiers for Cloudflare, Neon, Supabase, OCI Always Free, Cloud Run, HF Spaces (platform level), Render (discouraged for prod), Grafana Cloud, Sentry Dev, UptimeRobot (Fair Use) — **no SLAs** | Strict limits: Neon scales to zero (5 min, 1 GB, 100 CU-h/mo); Supabase pauses (7 days idle, 500 MB); Render free Postgres expires in 30 days; CF Access 50-user cap & 24h logs; Cloud Run billing account required + egress billed; Sentry 50k errors/mo | Project Lead (Portfolio/Demo, 2026-12-08) | `APPROVED_PORTFOLIO_DEMO_NO_SLA` — Local Docker Compose is primary dev/test target; choose single hosted stack in P00 ADR-004 |

---

## Detailed Component Breakdown (`2026-12-08`)

### 1. Core Software Libraries (Python & Frontend)

| Library / Tool | Ecosystem | License | Commercial Use | Key Obligation / Note |
| --- | --- | --- | --- | --- |
| FastAPI, Pydantic, SQLAlchemy, GeoAlchemy2, Alembic | Python | MIT | Yes | Retain license notices; verify transitive dependencies via lockfile check in P01. |
| OR-Tools, H3 (`h3-py`), Apache ECharts, MLflow | Python / JS | Apache-2.0 | Yes | Retain copyright, `LICENSE`, and `NOTICE` files; state modifications if altered. |
| PyVRP, LightGBM, OSMnx, `holidays`, `hijri-converter`, React, Vite, deck.gl, TanStack Query | Python / JS | MIT | Yes | Retain copyright and license notices. OSMnx outputs derived from OSM remain subject to ODbL. |
| MapLibre GL JS | JS | BSD-3-Clause | Yes | Retain copyright notice and disclaimer. |
| Ollama, `llama.cpp` | Local LLM runtime | MIT | Yes | Runtime is MIT; downloaded model weights carry separate licenses (verify per model tag). |
| OSRM / Valhalla (routing engine) | Docker / C++ | BSD-2-Clause (OSRM) / MIT (Valhalla routing) | Yes | OSM road data processed by the router remains governed by ODbL. |

### 2. Cloud, Database, Auth & Observability Free-Tier Constraints

| Provider & Tier | Commercial Use Permitted? | Hard Caps & Operational Risks | Primary URL |
| --- | --- | --- | --- |
| **Cloudflare Pages / Tunnel / Zero Trust Access (Free)** | Yes (no reselling as MSSP) | Up to 50 Access users (hard stop, not auto-billed); 24h Access audit-log retention; no SLA; Tunnel depends on host availability. | https://www.cloudflare.com/legal/terms/ |
| **Neon (Free)** | Yes | Up to 100 projects, 1 GB storage/project, 100 CU-h/mo, 5 GB egress; scales to zero after 5 min idle (cold-start latency). | https://neon.tech/terms |
| **Supabase (Free)** | Yes | 2 active free projects, 500 MB DB, 50k MAU, 5 GB egress; **pauses after 7 days inactivity**; no automated daily backups. | https://supabase.com/terms |
| **Render (Free)** | Technically not prohibited, **advised against for prod** | Spins down after 15 min idle (~1 min wake); 750 instance hrs/mo; stateless disk; **free Postgres expires 30 days after creation** (+14-day grace before deletion). | https://render.com/terms |
| **Google Cloud Run (Always Free)** | Yes (requires billing account) | 2M requests, 180k vCPU-s, 360k GiB-s/mo (request-based) in eligible US regions; **outbound network egress is billed**; `--min-instances>=1` incurs charges. | https://cloud.google.com/terms |
| **Oracle Cloud Always Free** | Yes | Up to 4 Ampere A1 OCPUs / 24 GB RAM; no SLA; idle resources (30 days) may be reclaimed; frequent host capacity limits. | https://www.oracle.com/legal/terms.html |
| **Hugging Face Spaces (CPU Basic / ZeroGPU)** | Platform allows; governed by model/data license | Public by default on free tier; inactivity sleep; 2 vCPU / 16 GB RAM; shared queues. | https://huggingface.co/terms-of-service |
| **Grafana Cloud (Free)** | Yes | 10k active metric series, 50 GB logs/traces/profiles/mo, 14-day retention, 3 users; keep labels low-cardinality. | https://grafana.com/legal/terms/ |
| **Sentry (Developer Plan)** | Yes | 50k errors/mo, 5 GB logs/metrics, 5M spans, 50 replays; no spend-cap flexibility beyond hard quota. | https://sentry.io/terms/ |
| **UptimeRobot (Free)** | Yes (under Fair Use Policy) | 50 monitors, 5-min check interval, 1 status page, basic alert channels; verify Fair Use terms before client launch. | https://uptimerobot.com/terms/ |
| **Groq / Google AI Studio / OpenRouter (Free Tiers)** | Varies (check per provider/model) | Groq: strict RPM/RPD/TPM caps, errors on exceed. Google AI Studio Free: **prompts/responses may be reviewed and trained on**. OpenRouter `:free`: **third-party providers may train on prompts unless opted out in account settings**. | https://console.groq.com/terms-of-use ; https://ai.google.dev/gemini-api/terms ; https://openrouter.ai/terms |

---

## Re-verification Rule

Never mark an entry approved based only on a search summary or this blueprint. Before any client deployment or commercial redistribution, the project lead must open the current primary terms URL directly, verify the selected product/tier and pricing page, record the exact archive/date, and update **Approved by** and **Fallback/status** above.

