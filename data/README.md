# Data and Geography Contributor Guide

This directory holds DispatchIQ's data-acquisition scripts, provenance manifests, local-only data areas, and tiny synthetic fixtures. It is a contributor guide to what is approved, how to obtain or regenerate local assets, and what may or may not be redistributed. Legal approval records remain in [`docs/licenses.md`](../docs/licenses.md) and [`docs/adr/003-routing-mode-and-cairo-boundary.md`](../docs/adr/003-routing-mode-and-cairo-boundary.md); this document does not re-verify current terms or approve provider terms.

## 1. Data locations and safety

- `data/raw/` and `data/processed/` are local/generated and git-ignored (only their `.gitkeep` markers are tracked).
- Never commit source OSM extracts, generated routing graphs or matrices, large simulator outputs, customer or personal data, model artifacts, or credentials.
- `data/manifests/` contains small tracked provenance metadata (`*.json`). A manifest records a particular acquired/built asset: source, license/attribution, retrieval date, version/checksum, transform command, CRS/timezone, and intended use.
- CI and tests use the checked-in tiny synthetic fixture, not a full OSM download or routing-graph build.
- `data/benchmarks/solomon/` may contain only licensed small benchmark fixtures or acquisition instructions. `data/benchmarks/golden/` is the fixed deterministic synthetic evaluation set; changing it requires a reviewed rationale and regenerated report.

## 2. Approved geography and provenance

The current approved operating scope is **Cairo Governorate only**, not Greater Cairo and not Giza or Qalyubia. Any expansion requires a separate project-lead decision and ADR update (see [`ADR-003`](../docs/adr/003-routing-mode-and-cairo-boundary.md)).

The approved boundary is OpenStreetMap relation **4103336**, verified at version **27** with timestamp `2026-10-27T16:02:18Z`. ADR-003 requires the relation tags `boundary=administrative`, `admin_level=4`, and `ISO3166-2=EG-C`.

The approved source is Geofabrik Egypt `egypt-latest.osm.pbf`. Its snapshot changes over time, so distinguish three different timestamps:

- **Approved boundary relation timestamp:** `2026-10-27T16:02:18Z` from the OSM relation itself.
- **PBF snapshot/replication timestamp:** the OSM snapshot recorded in the PBF header (and `--extract-timestamp` records the separate Geofabrik HTTP `Last-Modified` value as `geofabrik_last_modified`).
- **Retrieval time:** when the local acquisition command ran.

The checked-in manifest [`cairo_governorate_86b8022726df-pbf-meta.json`](./manifests/cairo_governorate_86b8022726df-pbf-meta.json) is one concrete completed build. It records:

- Source: Geofabrik Egypt OSM extract, CRS `EPSG:4326`, GeoJSON coordinate order `[longitude, latitude]`.
- Extract SHA-256: `86b8022726df5b34675e8760156adb5638bc5a9d7d0632843f0473a61d8adcf9`.
- Snapshot/replication timestamp: `2026-12-09T21:20:55+00:00`.
- Geofabrik `Last-Modified`: `2026-12-09T23:57:36+00:00`.
- Retrieval time: `2026-12-12T11:01:30.184175+00:00`.
- Routing build: OSRM v5.27.0, algorithm **MLD**, standard `car.lua` profile.

These values identify that manifest's build only. They are not a promise that `egypt-latest.osm.pbf` remains at the same snapshot, checksum, or modification time on a later download. See the link above for the complete per-file artifact checksums and tool metadata rather than duplicating the manifest here.

## 3. License and attribution

The recorded terms in [`docs/licenses.md`](../docs/licenses.md) (checked `2026-12-08`) and [`ADR-003`](../docs/adr/003-routing-mode-and-cairo-boundary.md) apply:

- **OpenStreetMap data:** ODbL v1.0. Retain the attribution `© OpenStreetMap contributors`. Modified or derivative databases may carry ODbL share-alike obligations.
- **Redistribution:** do not redistribute raw extracts or derived graph artifacts without checking applicable ODbL requirements.
- **OSRM:** BSD-2-Clause; preserve the required notices.
- **Approval scope:** the current P00 approval is for **non-commercial portfolio and demo use** only. Commercial/client deployment remains **gated** pending direct project-lead re-verification of current primary terms and replacement or upgrade of restricted items; do not treat this repository or these records as commercial approval.

Primary sources recorded in those documents (not re-checked for this guide):

- OpenStreetMap copyright and terms: <https://www.openstreetmap.org/copyright>
- Geofabrik legal information: <https://www.geofabrik.de/en/legal.html>
- Geofabrik Egypt extract page: <https://download.geofabrik.de/africa/egypt/index.html>
- OSRM project: <https://project-osrm.org/>
- OSM relation 4103336: <https://www.openstreetmap.org/relation/4103336> and <https://api.openstreetmap.org/api/0.6/relation/4103336>

## 4. Obtain or regenerate local assets

Prerequisites evidenced by the scripts:

- `uv`, run from the repository root.
- Either a valid approved Geofabrik Egypt `.osm.pbf` supplied with `--input` or an explicit download choice (`--download`). Tests and CI never download.
- `osmium-tool` on `PATH` (the scripts call `osmium`). It is always required locally, including Docker mode; there is no Docker fallback for Osmium.
- Either native OSRM executables (`osrm-extract`, `osrm-partition`, `osrm-customize`, `osrm-routed`) plus a path to the standard OSRM `car.lua` profile, or Docker with the configured official OSRM backend image available locally. The builder does not pull the image automatically.

Fetch the approved extract locally (the download is explicit):

```powershell
uv run python data/scripts/fetch_cairo_osm.py --download --output data/raw/cairo/egypt-latest.osm.pbf
```

To use an already-obtained approved local extract instead, pass `--input`, `--output`, and optionally `--expected-sha256`:

```powershell
uv run python data/scripts/fetch_cairo_osm.py --input C:\data\egypt.osm.pbf --output data/raw/cairo/egypt-local.osm.pbf --expected-sha256 <digest>
```

The fetch command prints a JSON summary including `source_last_modified` (the Geofabrik HTTP `Last-Modified` header), `sha256`, and `size_bytes`. For a Docker-backed OSRM build, make the verified official image available locally, then run:

```powershell
uv run python data/scripts/build_routing_asset.py --input data/raw/cairo/egypt-latest.osm.pbf --extract-timestamp "<source_last_modified from fetch output>" --use-docker --osrm-image ghcr.io/project-osrm/osrm-backend:v5.27.0 --output-dir data/processed/cairo-osrm
```

Replace the entire quoted `<source_last_modified from fetch output>` placeholder with the exact `source_last_modified` value printed by that fetch run. The builder stores it as `geofabrik_last_modified` and reads the actual snapshot timestamp and replication metadata from the PBF header. Do not reuse the checked-in manifest's timestamp unless it matches the fetch output for your actual PBF.

Native OSRM binaries are an alternative (this requires `--car-profile` and local OSRM executables):

```powershell
uv run python data/scripts/build_routing_asset.py --input data/raw/cairo/egypt-latest.osm.pbf --extract-timestamp "<source_last_modified from fetch output>" --car-profile "<path-to-standard-car.lua>" --output-dir data/processed/cairo-osrm
```

Builder behavior and safety notes:

- The builder verifies OSM relation 4103336, its approved version 27, timestamp, and required tags in the exact downloaded PBF. If the relation is absent or differs, it must stop for project-lead review rather than silently using a new boundary/version.
- On success it writes a versioned provenance manifest (default `data/manifests/cairo_governorate_<first-12-hex-of-extract-sha256>.json`) and refuses to overwrite an existing output directory or manifest. It does not start a public routing service.
- The output is derived from OSM data; preserve `© OpenStreetMap contributors` attribution and review ODbL share-alike obligations before redistribution.
- Do not run full acquisition or routing builds as part of tests or CI. Use the checked-in synthetic fixture instead.

## 5. Resource requirements

The checked-in manifest reports **208,240,148 bytes** of OSRM artifacts across **26 files** (about **199 MiB**) for that build. This is output size only.

- Total disk space must additionally fit the full Egypt source PBF, temporary relation extraction/clipping and OSRM preprocessing files, and the final output. The repository does not record a verified peak-disk measurement or the source PBF's size in the checked-in manifest; treat them as unknown/not measured until you measure them locally.
- **RAM requirements are unknown/not benchmarked**: the checked-in manifest contains no RAM measurement, and no minimum is documented here. Check available memory and the Docker/native tool requirements before running a full build.

## 6. Simulator assumptions and calibration limits

The checked-in [`apps/simulator/sim_config.yaml`](../apps/simulator/sim_config.yaml) (config version 1) defines synthetic defaults:

- **Geography:** explicit validation bounds latitude `30.0`–`30.1`, longitude `31.2`–`31.3`; timezone `Africa/Cairo`; H3 resolution `8`; points sampled from `data/scripts/fixtures/cairo_boundary_and_roads.geojson`.
- **Stores:** 3 stores, name prefix `"Synthetic Cairo Store"`, open `08:00`–`23:00`, prep time `180` s.
- **Riders:** 4 riders per store (12 riders at small scale), vehicle types `scooter` and `motorbike`, configured capacity `max_orders: 3` and `max_weight_g: 12000`, shift `10:00`–`20:00`, status mix 0.8 available / 0.2 unavailable.
- **Demand and baskets:** 60 orders/day at small scale, a 24-hour relative demand profile, 1–5 items per order, and 200–1500 g per item.
- **Promises:** promise windows 1500–2700 s (25–45 minutes) and ready delays 300–900 s (5–15 minutes).
- **Travel-time assumptions:** base travel time 600 s, 24 hourly congestion multipliers (0.7–1.8), noise sigma 60 s, and weather factor 1.15. `weather_holiday` is enabled with Friday multiplier 1.3 and Ramadan multiplier 1.5; no Ramadan date window is configured (`null`/`null`).
- **Scales and seed:** default scale `small` (1x stores/riders/orders), configured explicit seed `1234`. `medium` and `large` scale rider and order counts; the CLI can override day, seed, and scale.

These are configurable synthetic assumptions used to generate deterministic test/demo data, not measured Cairo delivery behavior. No approved Cairo operator calibration data (or external calibration dataset) is used or cited by the current simulator config/generator; the demand profile, congestion, weather, and holiday multipliers are hand-configured assumptions. The repository does not provide evidence that this dataset/fixture validates operational demand, travel speeds, holidays, or real-world performance. Calibration would require documented, authorized, appropriately licensed real validation data and a reproducible fitting/evaluation record; none is present here.

Identical config, day, seed, scale, and fixture inputs reproduce stable logical IDs and events. `config_hash` (canonical config SHA-256) and `geography_fixture_sha256` are recorded as provenance in generated scenario output along with the deterministic `run_id`; changing any of those inputs changes the generated run identity.

## 7. Tiny fixture and simulator command

[`data/scripts/fixtures/cairo_boundary_and_roads.geojson`](./scripts/fixtures/cairo_boundary_and_roads.geojson) is a tiny synthetic test fixture: a simple triangular boundary polygon, three node points (`west`, `center`, `east`), and two road LineStrings. It is not the full Cairo Governorate boundary, not an OSM extract or road graph, and not a redistributable source dataset. It exists so tests and CI can validate coordinate order, bounds, and connectivity assumptions offline.

From the repository root, generate a deterministic offline JSON sample (no network or database access):

```powershell
uv run --package dispatchiq-simulator python -m dispatchiq_simulator.cli --day 2026-12-13 --seed 1234 --scale small --mode output --output data/processed/sample-scenario.json
```

The existing CLI's parser program name is `dispatchiq-sim`; the checked-in workspace runs it via the Python module because the simulator package manifest does not currently declare a console-script entry point. Do not commit the generated sample output (it lives under git-ignored `data/processed/`).

`--mode load` is a separate, explicit database-backed operation for D05 persistence. It requires a PostgreSQL `DATABASE_URL` (see the local database section of [`README.md`](../README.md)) and is not necessary for generating the offline sample. Never put credentials in committed files or documentation.

## 8. Performance limitation

Simulated or benchmarked performance is not proof of real-world delivery performance. Performance targets in the root README are planned hypotheses, not measured results. Any future performance claim requires documented, real, authorized, appropriately licensed validation data and a reproducible evaluation; until then, label simulated metrics as synthetic and do not present them as operational savings or guarantees.
