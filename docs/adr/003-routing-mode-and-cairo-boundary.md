# ADR-003: Local OSRM Routing and Cairo Geography

- **Status:** accepted
- **Date:** 2026-12-10
- **Owner:** Project Lead
- **Review trigger:** Changing the routing engine/profile, expanding beyond Cairo Governorate, or changing the approved OSM boundary relation/version.

## Context

The first thin slice needs reproducible local road-network routing data and an explicit geographic boundary. The project is intended for Greater Cairo, but the approved initial operating scope is narrower: Cairo Governorate only. The D02 data-acquisition task must be able to identify the exact source extract and boundary used without committing the large source or generated graph.

## Decision

1. Use a locally run OSRM routing asset built with the standard OSRM `car` profile. Do not call a public OSRM demo service in the product or tests.
2. Use the Geofabrik Egypt `egypt-latest.osm.pbf` extract as the source. For each acquisition/build, record the extract's source timestamp/version and SHA-256 checksum in the provenance manifest so the actual input snapshot is reproducible. Do not commit the extract or generated routing asset.
3. Limit the initial asset to the Cairo Governorate administrative boundary: OSM relation **4103336**, `boundary=administrative`, `admin_level=4`, ISO 3166-2 `EG-C`. The relation was verified at OSM version **27**, timestamped `2026-10-27T16:02:18Z`. D02 must verify the relation and its approved version in the exact downloaded extract; if it is absent or differs, stop for project-lead review rather than silently using another boundary/version.
4. Treat the D02 routing asset and D03's initial geo-validation scope as Cairo Governorate only, not the full Greater Cairo metropolitan area. D03 bounds are supplied explicitly through the core `Bounds` configuration; this ADR does not define a numeric bounding box. Do not include Giza or Qalyubia under this decision. Any expansion beyond Cairo Governorate requires a separate project-lead decision and ADR update. This D03 scope clarification was approved by the project lead on 2026-12-12.
5. Preserve OpenStreetMap attribution and ODbL obligations. Do not redistribute raw extracts or derived graph artifacts without checking applicable ODbL share-alike requirements.
6. Route-matrix size limits and worker/API integration are not decided here; they remain with the relevant routing integration task and must not be inferred from this data-acquisition decision.

## Alternatives Considered

- **Precomputed travel-time matrix:** Smaller operational surface, but rejected for the first routing asset because the approved first mode is local OSRM.
- **Greater Cairo metropolitan scope:** Includes urban areas across multiple governorates and requires a separately agreed multi-boundary or other geographic definition; not selected for this initial slice.
- **A manually drawn bounding box:** Rejected because the initial scope is to follow the selected administrative relation, not an arbitrary rectangle.

## Consequences

- D02 may implement the acquisition/build workflow using the source, profile, relation ID, and scope above, while recording the precise downloaded extract timestamp and checksum.
- Tests must use a tiny synthetic fixture and must not download or process the full Egypt extract.
- A later change to the relation version, geographic coverage, or routing profile requires review and an ADR update before dependent assets are regenerated.

## Sources checked

- [OSM relation 4103336](https://www.openstreetmap.org/relation/4103336) and [OSM API relation metadata](https://api.openstreetmap.org/api/0.6/relation/4103336): Cairo Governorate relation tags, relation version, and timestamp checked 2026-12-10.
- [Geofabrik Egypt extract](https://download.geofabrik.de/africa/egypt/index.html): approved source and its regularly updated extract policy checked 2026-12-10.
- `docs/licenses.md`: portfolio/demo approval and ODbL attribution obligations for the Cairo OSM extract and routing engine.
