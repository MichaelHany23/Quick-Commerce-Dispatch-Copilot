"""Build a local OSRM car asset clipped to the approved Cairo Governorate relation.

Requires `osmium-tool <https://osmcode.org/osmium-tool/>`_ and matching local
`OSRM backend <https://github.com/Project-OSRM/osrm-backend>`_ binaries,
including the standard ``profiles/car.lua`` file. Fetch/verify the extract first::

    uv run python data/scripts/fetch_cairo_osm.py `
        --download `
        --output data/raw/cairo/egypt-latest.osm.pbf
    uv run python data/scripts/build_routing_asset.py `
        --input egypt.osm.pbf `
        --extract-timestamp "<source_last_modified from fetch output>" `
        --car-profile C:\\OSRM\\profiles\\car.lua `
        --output-dir cairo-osrm

Replace the timestamp placeholder with the exact ``source_last_modified`` value
printed by the fetch command; the builder accepts HTTP-date or ISO-8601 values.
The source is the Geofabrik Egypt extract; the asset is clipped to OSM relation
4103336 (Cairo Governorate only), verified against the approved relation version.
The output is derived from OSM data: preserve ``© OpenStreetMap contributors``
attribution and review ODbL v1.0 share-alike obligations before redistribution.
This tool creates a local asset; it neither starts a public routing service nor
commits the source extract, graph, or generated manifest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

RELATION_ID = 4_103_336
RELATION_VERSION = 27
RELATION_TIMESTAMP = "2026-10-27T16:02:18Z"
MANIFEST_VERSION = 1
OSM_ATTRIBUTION = "© OpenStreetMap contributors"


class BuildError(Exception):
    """Raised when input provenance or a local routing build step is invalid."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_boundary_relation(xml_content: bytes) -> dict[str, str]:
    try:
        root = ET.fromstring(xml_content)
    except ET.ParseError as exc:
        raise BuildError(f"Could not parse relation metadata from OSM XML: {exc}") from exc
    relations = [item for item in root.findall("relation") if item.get("id") == str(RELATION_ID)]
    if len(relations) != 1:
        raise BuildError(
            f"Expected exactly OSM relation {RELATION_ID} in the extract; found {len(relations)}."
        )
    relation = relations[0]
    tags = {tag.get("k", ""): tag.get("v", "") for tag in relation.findall("tag")}
    if relation.get("version") != str(RELATION_VERSION):
        raise BuildError(
            f"OSM relation {RELATION_ID} has version {relation.get('version')!r}; "
            f"ADR-003 approves version {RELATION_VERSION}. Stop for project-lead review."
        )
    if relation.get("timestamp") != RELATION_TIMESTAMP:
        raise BuildError(
            f"OSM relation {RELATION_ID} timestamp {relation.get('timestamp')!r} "
            f"does not match ADR-003 ({RELATION_TIMESTAMP}). Stop for project-lead review."
        )
    expected_tags = {
        "boundary": "administrative",
        "admin_level": "4",
        "ISO3166-2": "EG-C",
        "name:en": "Cairo",
    }
    mismatches = {
        key: (tags.get(key), expected)
        for key, expected in expected_tags.items()
        if tags.get(key) != expected
    }
    if mismatches:
        raise BuildError(f"OSM relation {RELATION_ID} tags do not match ADR-003: {mismatches}")
    return tags


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise BuildError(
            f"Required local tool is unavailable: {command[0]}. Install the documented "
            "osmium-tool or OSRM backend binary and retry."
        ) from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise BuildError(f"Command failed ({result.returncode}): {' '.join(command)}\n{detail}")
    return result


def _coordinate_pairs(value: Any) -> list[tuple[float, float]]:
    if (
        isinstance(value, list)
        and len(value) >= 2
        and isinstance(value[0], (float, int))
        and isinstance(value[1], (float, int))
    ):
        longitude, latitude = float(value[0]), float(value[1])
        if not math.isfinite(longitude) or not math.isfinite(latitude):
            raise BuildError("GeoJSON coordinates must be finite numbers.")
        if not -180 <= longitude <= 180 or not -90 <= latitude <= 90:
            raise BuildError(f"Invalid GeoJSON [longitude, latitude] coordinate: {value[:2]!r}.")
        return [(longitude, latitude)]
    if isinstance(value, list):
        return [point for item in value for point in _coordinate_pairs(item)]
    raise BuildError("GeoJSON geometry coordinates have an invalid structure.")


def validate_synthetic_network(collection: dict[str, Any]) -> dict[str, object]:
    """Validate the checked-in miniature network's coordinate and connectivity assumptions."""
    if collection.get("type") != "FeatureCollection":
        raise BuildError("Synthetic network must be a GeoJSON FeatureCollection.")
    features = collection.get("features")
    if not isinstance(features, list):
        raise BuildError("Synthetic network FeatureCollection must include features.")
    boundaries = [
        feature
        for feature in features
        if (feature.get("properties") or {}).get("role") == "boundary"
    ]
    if len(boundaries) != 1:
        raise BuildError("Synthetic network must have exactly one boundary feature.")
    boundary_geometry = boundaries[0].get("geometry") or {}
    if boundary_geometry.get("type") not in {"Polygon", "MultiPolygon"}:
        raise BuildError("Synthetic boundary must be a Polygon or MultiPolygon.")
    boundary_points = _coordinate_pairs(boundary_geometry.get("coordinates"))
    if not boundary_points:
        raise BuildError("Synthetic boundary has no coordinates.")
    west = min(point[0] for point in boundary_points)
    east = max(point[0] for point in boundary_points)
    south = min(point[1] for point in boundary_points)
    north = max(point[1] for point in boundary_points)

    nodes: dict[str, tuple[float, float]] = {}
    roads: list[tuple[str, str]] = []
    for feature in features:
        properties = feature.get("properties") or {}
        geometry = feature.get("geometry") or {}
        if properties.get("role") == "node":
            node_id = properties.get("node_id")
            points = _coordinate_pairs(geometry.get("coordinates"))
            if geometry.get("type") != "Point" or len(points) != 1 or not node_id:
                raise BuildError("Each network node must have an ID and one GeoJSON Point.")
            point = points[0]
            if not west <= point[0] <= east or not south <= point[1] <= north:
                raise BuildError(f"Network node {node_id} lies outside the boundary bounds.")
            if node_id in nodes:
                raise BuildError(f"Duplicate synthetic network node ID: {node_id}.")
            nodes[str(node_id)] = point
        elif properties.get("role") == "road":
            source_id, target_id = properties.get("from"), properties.get("to")
            if not source_id or not target_id:
                raise BuildError("Each synthetic road must reference `from` and `to` node IDs.")
            points = _coordinate_pairs(geometry.get("coordinates"))
            if geometry.get("type") != "LineString" or len(points) < 2:
                raise BuildError("Each synthetic road must be a GeoJSON LineString.")
            roads.append((str(source_id), str(target_id)))

    if not nodes:
        raise BuildError("Synthetic network has no nodes.")
    adjacency: dict[str, set[str]] = {node_id: set() for node_id in nodes}
    for source_id, target_id in roads:
        if source_id not in nodes or target_id not in nodes:
            raise BuildError(
                f"Synthetic road references an unknown node: {source_id}, {target_id}."
            )
        adjacency[source_id].add(target_id)
        adjacency[target_id].add(source_id)
    remaining = set(nodes)
    components = 0
    while remaining:
        components += 1
        stack = [remaining.pop()]
        while stack:
            for neighbour in adjacency[stack.pop()] & remaining:
                remaining.remove(neighbour)
                stack.append(neighbour)
    return {
        "node_count": len(nodes),
        "road_count": len(roads),
        "connected_components": components,
        "bounds_lon_lat": [west, south, east, north],
    }


def _version(command: str) -> str:
    result = _run([command, "--version"])
    version = (result.stdout or result.stderr).strip()
    if not version:
        raise BuildError(f"Could not determine tool version from {command} --version.")
    return version.splitlines()[0]


def _relation_feature(collection: dict[str, Any]) -> dict[str, object]:
    if collection.get("type") != "FeatureCollection":
        raise BuildError("osmium export did not produce a GeoJSON FeatureCollection.")
    for feature in collection.get("features", []):
        geometry = feature.get("geometry") or {}
        properties = feature.get("properties") or {}
        identifier = feature.get("id") or properties.get("@id") or properties.get("osm_id")
        if str(identifier) in {
            str(RELATION_ID),
            f"relation/{RELATION_ID}",
            f"r{RELATION_ID}",
        } and geometry.get("type") in {"Polygon", "MultiPolygon"}:
            return {str(key): value for key, value in feature.items()}
    raise BuildError(
        f"Could not identify polygon geometry for relation {RELATION_ID} in osmium export."
    )


def _artifact_manifest(directory: Path) -> tuple[list[dict[str, object]], int]:
    files = sorted(path for path in directory.rglob("*") if path.is_file())
    if not files:
        raise BuildError("OSRM build produced no output files.")
    artifacts = [
        {
            "path": str(path.relative_to(directory)),
            "size_bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        }
        for path in files
    ]
    return artifacts, sum(path.stat().st_size for path in files)


def _parse_aware_timestamp(value: str) -> str:
    try:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            parsed = parsedate_to_datetime(value)
    except ValueError as exc:
        raise BuildError("--extract-timestamp must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise BuildError("--extract-timestamp must include a timezone.")
    return parsed.astimezone(UTC).isoformat()


def build(
    *,
    input_path: Path,
    output_dir: Path,
    car_profile: Path,
    extract_timestamp: str,
    osmium: str = "osmium",
    osrm_extract: str = "osrm-extract",
    osrm_partition: str = "osrm-partition",
    osrm_customize: str = "osrm-customize",
    manifest_path: Path | None = None,
) -> dict[str, object]:
    source = input_path.expanduser().resolve()
    profile = car_profile.expanduser().resolve()
    if not source.is_file():
        raise BuildError(f"OSM input extract does not exist: {source}")
    if not profile.is_file() or profile.name != "car.lua":
        raise BuildError("--car-profile must point to the standard OSRM car.lua profile.")
    if output_dir.exists():
        raise BuildError(f"Refusing to overwrite existing output directory: {output_dir}")
    timestamp = _parse_aware_timestamp(extract_timestamp)
    extract_hash = sha256_file(source)
    osmium_version = _version(osmium)
    osrm_version = _version(osrm_extract)

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dispatchiq-osrm-", dir=output_dir.parent) as temp:
        work = Path(temp)
        relation_pbf = work / "cairo_relation.osm.pbf"
        boundary_path = work / "cairo_boundary.geojson"
        clipped_pbf = work / "cairo_governorate.osm.pbf"
        osrm_dir = work / "osrm"
        osrm_dir.mkdir()
        prefix = osrm_dir / "cairo"

        _run(
            [
                osmium,
                "getid",
                "--add-referenced",
                str(source),
                f"r{RELATION_ID}",
                "-o",
                str(relation_pbf),
            ]
        )
        xml_result = _run([osmium, "cat", str(relation_pbf), "-f", "osm"])
        relation_tags = inspect_boundary_relation(xml_result.stdout.encode("utf-8"))
        _run(
            [
                osmium,
                "export",
                str(relation_pbf),
                "-o",
                str(boundary_path),
                "--geometry-types=polygon",
            ]
        )
        boundary_collection = json.loads(boundary_path.read_text(encoding="utf-8"))
        boundary_feature = _relation_feature(boundary_collection)
        boundary_path.write_text(
            json.dumps(
                {"type": "FeatureCollection", "features": [boundary_feature]},
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        _run(
            [
                osmium,
                "extract",
                "--polygon",
                str(boundary_path),
                "--strategy=smart",
                "--output",
                str(clipped_pbf),
                str(source),
            ]
        )
        if not clipped_pbf.is_file() or clipped_pbf.stat().st_size == 0:
            raise BuildError("osmium extract produced an empty Cairo PBF.")
        _run(
            [
                osrm_extract,
                "--profile",
                str(profile),
                "--output",
                str(prefix),
                str(clipped_pbf),
            ]
        )
        _run([osrm_partition, str(prefix)])
        _run([osrm_customize, str(prefix)])
        if not Path(f"{prefix}.osrm").is_file():
            raise BuildError("OSRM preprocessing completed without producing cairo.osrm.")
        artifacts, total_bytes = _artifact_manifest(osrm_dir)
        osrm_metadata = {
            "algorithm": "MLD",
            "profile": "car",
            "profile_sha256": sha256_file(profile),
            "version": osrm_version,
            "artifact_count": len(artifacts),
            "artifact_bytes": total_bytes,
            "graph_summary": {
                "base_graph_present": True,
                "partitioned_customized": True,
                "artifact_count": len(artifacts),
                "artifact_bytes": total_bytes,
            },
            "artifacts": artifacts,
        }
        staged_manifest: dict[str, object] = {
            "manifest_schema_version": MANIFEST_VERSION,
            "source": {
                "name": "Geofabrik Egypt OSM extract",
                "url": "https://download.geofabrik.de/africa/egypt/egypt-latest.osm.pbf",
                "snapshot_timestamp": timestamp,
                "retrieved_at": datetime.now(UTC).isoformat(),
                "extract_sha256": extract_hash,
                "attribution": OSM_ATTRIBUTION,
                "license": "Open Database License (ODbL) v1.0",
            },
            "boundary": {
                "scope": "Cairo Governorate only",
                "relation_id": RELATION_ID,
                "relation_version": RELATION_VERSION,
                "relation_timestamp": RELATION_TIMESTAMP,
                "tags": relation_tags,
                "crs": "EPSG:4326",
                "coordinate_order": "[longitude, latitude]",
            },
            "build": {
                "osmium_version": osmium_version,
                "osrm": osrm_metadata,
                "command_profile": "standard OSRM car.lua",
                "clipping_strategy": "osmium extract --strategy=smart",
            },
        }
        destination_manifest = (
            manifest_path or Path("data/manifests") / f"cairo_governorate_{extract_hash[:12]}.json"
        )
        if destination_manifest.exists():
            raise BuildError(f"Refusing to overwrite existing manifest: {destination_manifest}")
        if output_dir.exists():
            raise BuildError(f"Refusing to overwrite existing output directory: {output_dir}")
        output_dir.parent.mkdir(parents=True, exist_ok=True)
        destination_manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest_temporary = destination_manifest.with_name(f".{destination_manifest.name}.tmp")
        try:
            manifest_temporary.write_text(
                json.dumps(staged_manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            shutil.copytree(osrm_dir, output_dir)
            os.replace(manifest_temporary, destination_manifest)
        except OSError as exc:
            raise BuildError(f"Could not write routing output or manifest: {exc}") from exc
        finally:
            if manifest_temporary.exists():
                manifest_temporary.unlink()

    return staged_manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="Geofabrik Egypt .osm.pbf.")
    parser.add_argument(
        "--extract-timestamp",
        required=True,
        help="Timezone-aware source snapshot timestamp, e.g. HTTP Last-Modified from Geofabrik.",
    )
    parser.add_argument("--car-profile", required=True, type=Path, help="Standard OSRM car.lua.")
    parser.add_argument("--output-dir", required=True, type=Path, help="New output directory.")
    parser.add_argument(
        "--manifest",
        type=Path,
        help="Manifest output path (default: data/manifests/cairo_governorate_<hash>.json).",
    )
    parser.add_argument("--osmium", default="osmium", help="osmium-tool executable.")
    parser.add_argument("--osrm-extract", default="osrm-extract")
    parser.add_argument("--osrm-partition", default="osrm-partition")
    parser.add_argument("--osrm-customize", default="osrm-customize")
    args = parser.parse_args()
    try:
        manifest = build(
            input_path=args.input,
            output_dir=args.output_dir,
            car_profile=args.car_profile,
            extract_timestamp=args.extract_timestamp,
            osmium=args.osmium,
            osrm_extract=args.osrm_extract,
            osrm_partition=args.osrm_partition,
            osrm_customize=args.osrm_customize,
            manifest_path=args.manifest,
        )
    except (BuildError, json.JSONDecodeError) as exc:
        parser.exit(2, f"error: {exc}\n")
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
