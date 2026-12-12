"""Build a local OSRM car asset clipped to the approved Cairo Governorate relation.

Requires `osmium-tool <https://osmcode.org/osmium-tool/>`_ for relation
extraction and clipping. OSRM preprocessing (``osrm-extract``,
``osrm-partition``, ``osrm-customize`` with the standard ``car.lua`` profile)
runs from local binaries by default, or from the official OSRM backend image
inside Docker when ``--use-docker`` is given. Osmium is always required
locally; there is no Docker fallback for Osmium.

Fetch/verify the extract first::

    uv run python data/scripts/fetch_cairo_osm.py `
        --download `
        --output data/raw/cairo/egypt-latest.osm.pbf

Native (local OSRM binaries)::

    uv run python data/scripts/build_routing_asset.py `
        --input egypt.osm.pbf `
        --extract-timestamp "<source_last_modified from fetch output>" `
        --car-profile C:\\OSRM\\profiles\\car.lua `
        --output-dir cairo-osrm

Docker-backed OSRM (opt-in; osmium still required locally)::

    uv run python data/scripts/build_routing_asset.py `
        --input egypt.osm.pbf `
        --extract-timestamp "<source_last_modified from fetch output>" `
        --use-docker `
        --osrm-image ghcr.io/project-osrm/osrm-backend:v5.27.0 `
        --output-dir cairo-osrm

Replace the timestamp placeholder with the exact ``source_last_modified`` value
printed by the fetch command; the builder records this as the Geofabrik file
modification time and reads the actual OSM snapshot timestamp and replication
sequence from the PBF header.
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
import socket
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
APPROVED_RELATION_TAGS = {
    "boundary": "administrative",
    "admin_level": "4",
    "ISO3166-2": "EG-C",
}

# Official OSRM backend image: a specific release tag (never "latest").
# The immutable digest is resolved at runtime via `docker inspect` and may be
# pinned with --osrm-image-digest. The image is never pulled automatically;
# it must be present locally before --use-docker can run.
OSRM_BACKEND_IMAGE = "ghcr.io/project-osrm/osrm-backend:v5.27.0"
OSRM_CONTAINER_WORKDIR = "/osrm-work"
OSRM_IMAGE_PROFILE = "/opt/car.lua"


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
    mismatches = {
        key: (tags.get(key), expected)
        for key, expected in APPROVED_RELATION_TAGS.items()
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
            encoding="utf-8",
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


def _point_on_segment(
    point: tuple[float, float],
    start: tuple[float, float],
    end: tuple[float, float],
) -> bool:
    cross = (point[1] - start[1]) * (end[0] - start[0]) - (
        point[0] - start[0]
    ) * (end[1] - start[1])
    if not math.isclose(cross, 0.0, abs_tol=1e-10):
        return False
    return (
        min(start[0], end[0]) - 1e-10 <= point[0] <= max(start[0], end[0]) + 1e-10
        and min(start[1], end[1]) - 1e-10 <= point[1] <= max(start[1], end[1]) + 1e-10
    )


def _ring_contains(point: tuple[float, float], coordinates: Any) -> bool:
    ring = _coordinate_pairs(coordinates)
    if len(ring) < 4 or ring[0] != ring[-1]:
        raise BuildError("Boundary polygon rings must be closed and contain at least four points.")
    inside = False
    for index, start in enumerate(ring[:-1]):
        end = ring[index + 1]
        if _point_on_segment(point, start, end):
            return True
        if (start[1] > point[1]) != (end[1] > point[1]):
            intersection_x = start[0] + (point[1] - start[1]) * (
                end[0] - start[0]
            ) / (end[1] - start[1])
            if point[0] < intersection_x:
                inside = not inside
    return inside


def _polygon_covers_point(point: tuple[float, float], coordinates: Any) -> bool:
    if not isinstance(coordinates, list) or not coordinates:
        raise BuildError("Boundary polygon must contain at least one ring.")
    if not _ring_contains(point, coordinates[0]):
        return False
    return not any(_ring_contains(point, hole) for hole in coordinates[1:])


def _geometry_covers_point(geometry: dict[str, Any], point: tuple[float, float]) -> bool:
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if geometry_type == "Polygon":
        return _polygon_covers_point(point, coordinates)
    if geometry_type == "MultiPolygon":
        if not isinstance(coordinates, list):
            raise BuildError("Boundary MultiPolygon must contain polygon coordinates.")
        return any(_polygon_covers_point(point, polygon) for polygon in coordinates)
    raise BuildError("Synthetic boundary must be a Polygon or MultiPolygon.")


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
            if not _geometry_covers_point(boundary_geometry, point):
                raise BuildError(f"Network node {node_id} lies outside the boundary polygon.")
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


def _relation_feature(
    collection: dict[str, Any], relation_tags: dict[str, str]
) -> dict[str, object]:
    if collection.get("type") != "FeatureCollection":
        raise BuildError("osmium export did not produce a GeoJSON FeatureCollection.")
    features = collection.get("features", [])
    matches = []
    for feature in features:
        geometry = feature.get("geometry") or {}
        properties = feature.get("properties") or {}
        if (
            geometry.get("type") in {"Polygon", "MultiPolygon"}
            and all(properties.get(key) == value for key, value in APPROVED_RELATION_TAGS.items())
            and all(
                relation_tags.get(key) == value
                for key, value in APPROVED_RELATION_TAGS.items()
            )
        ):
            matches.append(feature)
    if len(matches) == 1:
        return {str(key): value for key, value in matches[0].items()}
    raise BuildError(
        f"Expected one polygon matching the verified relation {RELATION_ID} in osmium export; "
        f"found {len(matches)}."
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


def _extract_pbf_metadata(osmium: str, input_path: Path) -> dict[str, str]:
    result = _run([osmium, "fileinfo", "-e", str(input_path)])
    options: dict[str, str] = {}
    for line in result.stdout.splitlines():
        key, separator, value = line.strip().partition("=")
        if separator:
            options[key] = value
    snapshot_timestamp = options.get("timestamp")
    if not snapshot_timestamp:
        raise BuildError(
            "The OSM PBF header has no snapshot timestamp; cannot record extract provenance."
        )
    metadata = {"snapshot_timestamp": _parse_aware_timestamp(snapshot_timestamp)}
    replication_sequence = options.get("osmosis_replication_sequence_number")
    replication_timestamp = options.get("osmosis_replication_timestamp")
    if replication_sequence:
        metadata["replication_sequence_number"] = replication_sequence
    if replication_timestamp:
        metadata["replication_timestamp"] = _parse_aware_timestamp(replication_timestamp)
    return metadata



def _docker_available(docker: str = "docker") -> bool:
    """Return True if the docker executable exists and answers ``docker version``."""
    try:
        result = subprocess.run(
            [docker, "version"],
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        return False
    return result.returncode == 0


def _windows_to_docker_mount(path: Path) -> str:
    """Convert an absolute Windows path to a Docker Desktop mount source.

    Docker Desktop on Windows runs a Linux daemon, so a Windows path such as
    ``C:\\Users\\micha\\Project\\tmp`` becomes ``/c/Users/micha/Project/tmp``.
    Drive letters are lower-cased and backslashes are converted to slashes;
    spaces are preserved and are safe in this Unix-style form.
    """
    resolved = path.resolve()
    text = str(resolved)
    if len(text) >= 2 and text[1] == ":":
        drive = text[0].lower()
        rest = text[2:].replace("\\", "/")
        return f"/{drive}{rest}"
    return text.replace("\\", "/")


def _docker_image_ref(image: str, digest: str | None) -> str:
    """Return the image reference, appending an immutable digest if pinned."""
    return f"{image}@{digest}" if digest else image


def _resolve_docker_image_digest(
    image: str,
    repo_digests: list[str],
    requested_digest: str | None,
) -> tuple[str, str]:
    image_without_digest = image.split("@", maxsplit=1)[0]
    final_component = image_without_digest.rsplit("/", maxsplit=1)[-1]
    image_name = (
        image_without_digest.rsplit(":", maxsplit=1)[0]
        if ":" in final_component
        else image_without_digest
    )
    matching = [
        reference
        for reference in repo_digests
        if reference.partition("@")[0] == image_name and "@" in reference
    ]
    if not matching:
        raise BuildError(f"Docker image {image} has no matching immutable repository digest.")
    resolved_reference = matching[0]
    digest = resolved_reference.partition("@")[2]
    if requested_digest and digest != requested_digest:
        raise BuildError(
            f"Resolved image digest {digest} does not match pinned digest {requested_digest}."
        )
    return resolved_reference, digest


def _docker_inspect_repo_digests(docker: str, image: str) -> list[str]:
    """Return the RepoDigests for a locally available image.

    Raises BuildError if the image is not present locally or Docker reports an
    error. The image is never pulled automatically; the caller must have pulled
    the verified image first.
    """
    result = _run(
        [
            docker,
            "inspect",
            "--format",
            "{{json .RepoDigests}}",
            image,
        ]
    )
    try:
        parsed = json.loads(result.stdout.strip())
    except (ValueError, json.JSONDecodeError) as exc:
        raise BuildError(f"Could not parse docker inspect output for {image}: {exc}") from exc
    if not isinstance(parsed, list) or not all(isinstance(d, str) for d in parsed):
        raise BuildError(f"Could not parse docker inspect output for {image}: unexpected format.")
    digests = [str(d) for d in parsed]
    if not digests:
        raise BuildError(
            f"Docker image {image} is not available locally and has no RepoDigests. "
            f"Pull the verified image first (e.g. `docker pull {image}`)."
        )
    return digests


def _docker_osrm_version(docker: str, image: str) -> str:
    """Get the OSRM version reported by the image's osrm-extract --version."""
    result = _run(
        [
            docker,
            "run",
            "--rm",
            image,
            "osrm-extract",
            "--version",
        ]
    )
    version = (result.stdout or result.stderr).strip()
    if not version:
        raise BuildError(f"Could not determine OSRM version from image {image}.")
    return version.splitlines()[0]


def _docker_profile_sha256(docker: str, image: str) -> str:
    """Return the SHA-256 of the standard car.lua profile inside the image."""
    result = _run(
        [
            docker,
            "run",
            "--rm",
            image,
            "cat",
            OSRM_IMAGE_PROFILE,
        ]
    )
    content = result.stdout.encode("utf-8")
    if not content:
        raise BuildError(
            f"Could not read the standard car.lua profile from image {image} "
            f"at {OSRM_IMAGE_PROFILE}."
        )
    return hashlib.sha256(content).hexdigest()


def _run_docker_osrm(
    docker: str,
    image: str,
    work_dir: Path,
    command: list[str],
) -> subprocess.CompletedProcess[str]:
    """Run an OSRM binary inside the official image with the work dir mounted.

    The host temp build directory is mounted read-write at
    OSRM_CONTAINER_WORKDIR so the container can read the clipped PBF and write
    the OSRM graph artifacts back to the host.
    """
    mount_source = _windows_to_docker_mount(work_dir)
    docker_command = [
        docker,
        "run",
        "--rm",
        "-v",
        f"{mount_source}:{OSRM_CONTAINER_WORKDIR}",
        "-w",
        OSRM_CONTAINER_WORKDIR,
        image,
    ]
    docker_command.extend(command)
    return _run(docker_command)


def _validate_osrm_asset(
    *,
    prefix: Path,
    work_dir: Path,
    use_docker: bool,
    docker: str,
    image: str,
    osrm_routed: str,
) -> None:
    if use_docker:
        routed_input = f"{OSRM_CONTAINER_WORKDIR}/osrm/{prefix.name}.osrm"
        _run_docker_osrm(
            docker,
            image,
            work_dir,
            [
                "osrm-routed",
                "--algorithm",
                "MLD",
                "--ip",
                "127.0.0.1",
                "--port",
                "0",
                "--trial=1",
                routed_input.replace(str(work_dir), OSRM_CONTAINER_WORKDIR),
            ],
        )
        return

    routed_input = f"{prefix}.osrm"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    _run(
        [
            osrm_routed,
            "--algorithm",
            "MLD",
            "--ip",
            "127.0.0.1",
            "--port",
            str(port),
            "--trial=1",
            routed_input,
        ]
    )


def build(
    *,
    input_path: Path,
    output_dir: Path,
    car_profile: Path | None = None,
    extract_timestamp: str,
    osmium: str = "osmium",
    osrm_extract: str = "osrm-extract",
    osrm_partition: str = "osrm-partition",
    osrm_customize: str = "osrm-customize",
    osrm_routed: str = "osrm-routed",
    use_docker: bool = False,
    osrm_image: str = OSRM_BACKEND_IMAGE,
    osrm_image_digest: str | None = None,
    docker: str = "docker",
    manifest_path: Path | None = None,
) -> dict[str, object]:
    source = input_path.expanduser().resolve()
    if not source.is_file():
        raise BuildError(f"OSM input extract does not exist: {source}")
    if output_dir.exists():
        raise BuildError(f"Refusing to overwrite existing output directory: {output_dir}")
    geofabrik_last_modified = _parse_aware_timestamp(extract_timestamp)
    extract_hash = sha256_file(source)
    osmium_version = _version(osmium)
    pbf_metadata = _extract_pbf_metadata(osmium, source)

    # OSRM + profile resolution depends on execution mode. In Docker mode the
    # standard car.lua profile is taken from the official image; in native mode
    # a local car.lua file is required.
    docker_digest: str | None = None
    image_ref = ""
    if use_docker:
        if not _docker_available(docker):
            raise BuildError(
                f"Docker executable '{docker}' is unavailable. Install Docker Desktop "
                "or run without --use-docker using local OSRM binaries."
            )
        requested_image_ref = _docker_image_ref(osrm_image, osrm_image_digest)
        repo_digests = _docker_inspect_repo_digests(docker, requested_image_ref)
        image_ref, docker_digest = _resolve_docker_image_digest(
            osrm_image,
            repo_digests,
            osrm_image_digest,
        )
        osrm_version = _docker_osrm_version(docker, image_ref)
        profile_sha256 = _docker_profile_sha256(docker, image_ref)
        profile = None
        profile_path_for_manifest = OSRM_IMAGE_PROFILE
    else:
        profile = car_profile.expanduser().resolve() if car_profile else None
        if not profile or not profile.is_file() or profile.name != "car.lua":
            raise BuildError("--car-profile must point to the standard OSRM car.lua profile.")
        osrm_version = _version(osrm_extract)
        profile_sha256 = sha256_file(profile)
        profile_path_for_manifest = str(profile)

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dispatchiq-osrm-", dir=output_dir.parent) as temp:
        work = Path(temp)
        relation_pbf = work / "cairo_relation.osm.pbf"
        boundary_path = work / "cairo_boundary.geojson"
        osrm_dir = work / "osrm"
        osrm_dir.mkdir()
        clipped_pbf = osrm_dir / "cairo.osm.pbf"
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
        boundary_feature = _relation_feature(boundary_collection, relation_tags)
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
        # OSRM preprocessing: native local binaries or Docker-backed official image.
        container_prefix = f"{OSRM_CONTAINER_WORKDIR}/osrm/cairo"
        container_clipped = f"{OSRM_CONTAINER_WORKDIR}/osrm/cairo.osm.pbf"
        if use_docker:
            _run_docker_osrm(
                docker,
                image_ref,
                work,
                [
                    "osrm-extract",
                    "--profile",
                    OSRM_IMAGE_PROFILE,
                    container_clipped,
                ],
            )
            _run_docker_osrm(docker, image_ref, work, ["osrm-partition", container_prefix])
            _run_docker_osrm(docker, image_ref, work, ["osrm-customize", container_prefix])
        else:
            _run(
                [
                    osrm_extract,
                    "--profile",
                    str(profile),
                    str(clipped_pbf),
                ]
            )
            _run([osrm_partition, str(prefix)])
            _run([osrm_customize, str(prefix)])
        clipped_pbf.unlink()
        required_mld_files = [
            Path(f"{prefix}.osrm.properties"),
            Path(f"{prefix}.osrm.ebg"),
            Path(f"{prefix}.osrm.partition"),
            Path(f"{prefix}.osrm.cells"),
            Path(f"{prefix}.osrm.cell_metrics"),
            Path(f"{prefix}.osrm.mldgr"),
        ]
        missing_files = [
            str(path)
            for path in required_mld_files
            if not path.is_file() or path.stat().st_size == 0
        ]
        if missing_files:
            raise BuildError(
                f"OSRM preprocessing produced missing or empty MLD files: {missing_files}"
            )
        _validate_osrm_asset(
            prefix=prefix,
            work_dir=work,
            use_docker=use_docker,
            docker=docker,
            image=image_ref,
            osrm_routed=osrm_routed,
        )
        artifacts, total_bytes = _artifact_manifest(osrm_dir)
        osrm_metadata = {
            "algorithm": "MLD",
            "profile": "car",
            "profile_sha256": profile_sha256,
            "version": osrm_version,
            "artifact_count": len(artifacts),
            "artifact_bytes": total_bytes,
            "graph_summary": {
                "required_mld_files_present": True,
                "partitioned_customized": True,
                "routed_load_check": "osrm-routed --algorithm MLD --trial passed",
                "artifact_count": len(artifacts),
                "artifact_bytes": total_bytes,
            },
            "artifacts": artifacts,
        }
        osrm_metadata["docker"] = {
            "enabled": use_docker,
            "image": osrm_image if use_docker else None,
            "image_ref": image_ref if use_docker else None,
            "digest": docker_digest,
            "profile_path": profile_path_for_manifest,
        }
        staged_manifest: dict[str, object] = {
            "manifest_schema_version": MANIFEST_VERSION,
            "source": {
                "name": "Geofabrik Egypt OSM extract",
                "url": "https://download.geofabrik.de/africa/egypt/egypt-latest.osm.pbf",
                **pbf_metadata,
                "geofabrik_last_modified": geofabrik_last_modified,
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
        help="Geofabrik HTTP Last-Modified value printed by the fetch command.",
    )
    parser.add_argument(
        "--car-profile",
        type=Path,
        help="Standard OSRM car.lua (required for native mode; not needed with --use-docker).",
    )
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
    parser.add_argument("--osrm-routed", default="osrm-routed")
    parser.add_argument(
        "--use-docker",
        action="store_true",
        help="Run OSRM preprocessing (extract/partition/customize) through the official OSRM "
        "backend Docker image instead of local binaries. Osmium is still required locally.",
    )
    parser.add_argument(
        "--osrm-image",
        default=OSRM_BACKEND_IMAGE,
        help=f"Official OSRM backend image (default: {OSRM_BACKEND_IMAGE}).",
    )
    parser.add_argument(
        "--osrm-image-digest",
        default=None,
        help="Immutable digest (e.g. sha256:...) to pin the OSRM backend image.",
    )
    parser.add_argument("--docker", default="docker", help="Docker executable.")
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
            osrm_routed=args.osrm_routed,
            use_docker=args.use_docker,
            osrm_image=args.osrm_image,
            osrm_image_digest=args.osrm_image_digest,
            docker=args.docker,
            manifest_path=args.manifest,
        )
    except (BuildError, json.JSONDecodeError) as exc:
        parser.exit(2, f"error: {exc}\n")
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
