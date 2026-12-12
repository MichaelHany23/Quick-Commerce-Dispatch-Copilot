from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from data.scripts.build_routing_asset import (
    BuildError,
    _docker_image_ref,
    _extract_pbf_metadata,
    _parse_aware_timestamp,
    _relation_feature,
    _resolve_docker_image_digest,
    _run,
    _run_docker_osrm,
    _validate_osrm_asset,
    _windows_to_docker_mount,
    build,
    inspect_boundary_relation,
    validate_synthetic_network,
)
from data.scripts.fetch_cairo_osm import AcquisitionError, acquire, sha256_file

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "cairo_boundary_and_roads.geojson"


class AcquisitionTests(unittest.TestCase):
    def test_local_fixture_copy_is_checksummed_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            source = directory / "source.osm.pbf"
            output = directory / "copy.osm.pbf"
            source.write_bytes(b"\x00\x00\x00\x09\x0a\x09OSMHeader\x00")

            result = acquire(
                output=output,
                input_path=source,
                download=False,
                expected_sha256=sha256_file(source),
            )

            self.assertEqual(output.read_bytes(), source.read_bytes())
            self.assertEqual(result["sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(
                result["source_url"],
                "https://download.geofabrik.de/africa/egypt/egypt-latest.osm.pbf",
            )

    def test_missing_source_fails_explicitly(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary_directory,
            self.assertRaisesRegex(AcquisitionError, "--input FILE or --download"),
        ):
            acquire(
                output=Path(temporary_directory) / "missing.osm.pbf",
                input_path=None,
                download=False,
                expected_sha256=None,
            )

    def test_invalid_pbf_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            source = directory / "not-osm.osm.pbf"
            source.write_bytes(b"not an OSM PBF file")
            with self.assertRaisesRegex(AcquisitionError, "OSM PBF header"):
                acquire(
                    output=directory / "copy.osm.pbf",
                    input_path=source,
                    download=False,
                    expected_sha256=None,
                )


class BoundaryAndGraphTests(unittest.TestCase):
    def test_relation_identity_and_tags_are_checked(self) -> None:
        xml = b"""<osm version="0.6">
          <relation id="4103336" version="27" timestamp="2026-10-27T16:02:18Z">
            <tag k="boundary" v="administrative"/>
            <tag k="admin_level" v="4"/>
            <tag k="ISO3166-2" v="EG-C"/>
          </relation>
        </osm>"""

        tags = inspect_boundary_relation(xml)

        self.assertEqual(tags["ISO3166-2"], "EG-C")

    def test_osmium_polygon_without_relation_id_matches_verified_tags(self) -> None:
        relation_tags = {
            "boundary": "administrative",
            "admin_level": "4",
            "ISO3166-2": "EG-C",
        }
        unrelated = {
            "type": "Feature",
            "properties": {"boundary": "administrative"},
            "geometry": {"type": "Polygon", "coordinates": []},
        }
        relation = {
            "type": "Feature",
            "properties": relation_tags,
            "geometry": {"type": "MultiPolygon", "coordinates": []},
        }

        selected = _relation_feature(
            {"type": "FeatureCollection", "features": [unrelated, relation]},
            relation_tags,
        )

        self.assertEqual(selected, relation)

    def test_unapproved_relation_version_is_rejected(self) -> None:
        xml = b"""<osm><relation id="4103336" version="28" timestamp="2026-10-27T16:02:18Z">
          <tag k="boundary" v="administrative"/><tag k="admin_level" v="4"/>
          <tag k="ISO3166-2" v="EG-C"/><tag k="name:en" v="Cairo"/>
        </relation></osm>"""
        with self.assertRaisesRegex(BuildError, "Stop for project-lead review"):
            inspect_boundary_relation(xml)

    def test_extract_timestamps_are_normalized_to_utc(self) -> None:
        self.assertEqual(
            _parse_aware_timestamp("Wed, 09 Dec 2026 12:00:00 GMT"),
            "2026-12-09T12:00:00+00:00",
        )
        self.assertEqual(
            _parse_aware_timestamp("2026-12-09T15:00:00+03:00"),
            "2026-12-09T12:00:00+00:00",
        )
        with self.assertRaisesRegex(BuildError, "must include a timezone"):
            _parse_aware_timestamp("2026-12-09T12:00:00")

    @patch("data.scripts.build_routing_asset._run")
    def test_pbf_snapshot_metadata_comes_from_header_not_http_last_modified(
        self, mock_run: MagicMock
    ) -> None:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["osmium", "fileinfo"],
            returncode=0,
            stdout=(
                "Options:\n"
                "  osmosis_replication_sequence_number=4987\n"
                "  osmosis_replication_timestamp=2026-12-09T21:20:55Z\n"
                "  timestamp=2026-12-09T21:20:55Z\n"
            ),
            stderr="",
        )

        metadata = _extract_pbf_metadata("osmium", Path("egypt.osm.pbf"))

        self.assertEqual(metadata["snapshot_timestamp"], "2026-12-09T21:20:55+00:00")
        self.assertEqual(metadata["replication_sequence_number"], "4987")
        self.assertEqual(metadata["replication_timestamp"], "2026-12-09T21:20:55+00:00")
        mock_run.assert_called_once_with(
            ["osmium", "fileinfo", "-e", "egypt.osm.pbf"]
        )

    @patch("data.scripts.build_routing_asset._run")
    def test_pbf_header_without_snapshot_timestamp_fails(
        self, mock_run: MagicMock
    ) -> None:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["osmium", "fileinfo"],
            returncode=0,
            stdout="Options:\n  generator=osmium/1.19.1\n",
            stderr="",
        )

        with self.assertRaisesRegex(BuildError, "no snapshot timestamp"):
            _extract_pbf_metadata("osmium", Path("egypt.osm.pbf"))

    def test_tiny_fixture_has_lon_lat_bounds_and_connected_roads(self) -> None:
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

        summary = validate_synthetic_network(fixture)

        self.assertEqual(summary["node_count"], 3)
        self.assertEqual(summary["road_count"], 2)
        self.assertEqual(summary["connected_components"], 1)
        self.assertEqual(summary["bounds_lon_lat"], [31.2, 30.0, 31.3, 30.1])

    def test_swapped_coordinates_are_detected_by_boundary_polygon(self) -> None:
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        for feature in fixture["features"]:
            if feature.get("properties", {}).get("node_id") == "west":
                feature["geometry"]["coordinates"] = [30.01, 31.21]

        with self.assertRaisesRegex(BuildError, "outside the boundary polygon"):
            validate_synthetic_network(fixture)

    def test_nodes_outside_polygon_are_rejected_even_inside_its_bounds(self) -> None:
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        fixture["features"].append(
            {
                "type": "Feature",
                "properties": {"role": "node", "node_id": "outside-triangle"},
                "geometry": {"type": "Point", "coordinates": [31.29, 30.09]},
            }
        )

        with self.assertRaisesRegex(BuildError, "outside the boundary polygon"):
            validate_synthetic_network(fixture)

    def test_nodes_on_polygon_boundary_are_included(self) -> None:
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        fixture["features"].append(
            {
                "type": "Feature",
                "properties": {"role": "node", "node_id": "boundary"},
                "geometry": {"type": "Point", "coordinates": [31.2, 30.0]},
            }
        )

        summary = validate_synthetic_network(fixture)

        self.assertEqual(summary["node_count"], 4)

    def test_disconnected_graph_is_reported_in_summary(self) -> None:
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        fixture["features"] = [
            feature
            for feature in fixture["features"]
            if feature.get("properties", {}).get("role") != "road"
        ]

        summary = validate_synthetic_network(fixture)

        self.assertEqual(summary["connected_components"], 3)


class DockerModeTests(unittest.TestCase):
    @patch("data.scripts.build_routing_asset.subprocess.run")
    def test_external_tool_output_uses_utf8(self, mock_run: MagicMock) -> None:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["osmium", "cat"], returncode=0, stdout="© Cairo", stderr=""
        )

        result = _run(["osmium", "cat"])

        self.assertEqual(result.stdout, "© Cairo")
        mock_run.assert_called_once_with(
            ["osmium", "cat"],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_windows_to_docker_mount_converts_drive_and_spaces(self) -> None:
        result = _windows_to_docker_mount(
            Path(r"C:\Users\micha\Desktop\Quick-Commerce Dispatch Copilot\tmp build")
        )
        self.assertEqual(
            result,
            "/c/Users/micha/Desktop/Quick-Commerce Dispatch Copilot/tmp build",
        )

    def test_docker_image_ref_appends_digest_when_pinned(self) -> None:
        self.assertEqual(
            _docker_image_ref("ghcr.io/project-osrm/osrm-backend:v5.27.0", None),
            "ghcr.io/project-osrm/osrm-backend:v5.27.0",
        )
        self.assertEqual(
            _docker_image_ref("ghcr.io/project-osrm/osrm-backend:v5.27.0", "sha256:abc123"),
            "ghcr.io/project-osrm/osrm-backend:v5.27.0@sha256:abc123",
        )

    def test_docker_image_resolution_returns_matching_immutable_reference(self) -> None:
        image_ref, digest = _resolve_docker_image_digest(
            "ghcr.io/project-osrm/osrm-backend:v5.27.0",
            [
                "other/image@sha256:other",
                "ghcr.io/project-osrm/osrm-backend@sha256:abc123",
            ],
            None,
        )

        self.assertEqual(image_ref, "ghcr.io/project-osrm/osrm-backend@sha256:abc123")
        self.assertEqual(digest, "sha256:abc123")

    def test_docker_osrm_extract_command_includes_mount_and_profile(self) -> None:
        command_holder: list[list[str]] = []

        def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
            command_holder.append(list(command))
            return subprocess.CompletedProcess(
                args=command, returncode=0, stdout="", stderr=""
            )

        with patch("data.scripts.build_routing_asset._run", side_effect=fake_run):
            _run_docker_osrm(
                "docker",
                "ghcr.io/project-osrm/osrm-backend:v5.27.0",
                Path(r"C:\Users\micha\Project With Spaces\tmp"),
                [
                    "osrm-extract",
                    "--profile",
                    "/opt/car.lua",
                    "/osrm-work/osrm/cairo.osm.pbf",
                ],
            )

        command = command_holder[-1]
        self.assertEqual(command[0], "docker")
        self.assertIn("--rm", command)
        dash_v = command.index("-v")
        self.assertEqual(
            command[dash_v + 1],
            "/c/Users/micha/Project With Spaces/tmp:/osrm-work",
        )
        dash_w = command.index("-w")
        self.assertEqual(command[dash_w + 1], "/osrm-work")
        self.assertIn("osrm-extract", command)
        self.assertIn("/opt/car.lua", command)
        self.assertIn("/osrm-work/osrm/cairo.osm.pbf", command)

    def test_docker_asset_validation_uses_trial_load_without_publishing_a_port(self) -> None:
        with patch("data.scripts.build_routing_asset._run_docker_osrm") as run_docker:
            _validate_osrm_asset(
                prefix=Path(r"C:\work\osrm\cairo"),
                work_dir=Path(r"C:\work"),
                use_docker=True,
                docker="docker",
                image="ghcr.io/project-osrm/osrm-backend@sha256:abc123",
                osrm_routed="osrm-routed",
            )

        run_docker.assert_called_once_with(
            "docker",
            "ghcr.io/project-osrm/osrm-backend@sha256:abc123",
            Path(r"C:\work"),
            [
                "osrm-routed",
                "--algorithm",
                "MLD",
                "--ip",
                "127.0.0.1",
                "--port",
                "0",
                "--trial=1",
                "/osrm-work/osrm/cairo.osrm",
            ],
        )

    @patch("data.scripts.build_routing_asset._docker_available", return_value=False)
    @patch(
        "data.scripts.build_routing_asset._extract_pbf_metadata",
        return_value={"snapshot_timestamp": "2026-10-27T16:02:18+00:00"},
    )
    @patch("data.scripts.build_routing_asset._version", return_value="osmium 1.15.0")
    def test_build_docker_mode_requires_docker_available(
        self, mock_version: object, _mock_metadata: object, mock_docker: object
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)
            source = directory / "egypt.osm.pbf"
            source.write_bytes(b"\x00\x00\x00\x09\x0a\x09OSMHeader\x00")
            output = directory / "out"
            with self.assertRaisesRegex(BuildError, "Docker executable"):
                build(
                    input_path=source,
                    output_dir=output,
                    extract_timestamp="2026-10-27T16:02:18Z",
                    use_docker=True,
                )

    @patch(
        "data.scripts.build_routing_asset._extract_pbf_metadata",
        return_value={"snapshot_timestamp": "2026-10-27T16:02:18+00:00"},
    )
    @patch("data.scripts.build_routing_asset._version", return_value="osmium 1.15.0")
    def test_build_native_mode_requires_car_profile(
        self, _mock_version: object, _mock_metadata: object
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)
            source = directory / "egypt.osm.pbf"
            source.write_bytes(b"\x00\x00\x00\x09\x0a\x09OSMHeader\x00")
            output = directory / "out"
            with self.assertRaisesRegex(BuildError, "car.lua"):
                build(
                    input_path=source,
                    output_dir=output,
                    extract_timestamp="2026-10-27T16:02:18Z",
                    use_docker=False,
                )

    @patch("data.scripts.build_routing_asset._docker_available", return_value=True)
    @patch(
        "data.scripts.build_routing_asset._extract_pbf_metadata",
        return_value={"snapshot_timestamp": "2026-10-27T16:02:18+00:00"},
    )
    @patch("data.scripts.build_routing_asset._version", return_value="osmium 1.15.0")
    @patch(
        "data.scripts.build_routing_asset._docker_inspect_repo_digests",
        return_value=["ghcr.io/project-osrm/osrm-backend@sha256:digest123"],
    )
    def test_build_docker_mode_rejects_mismatched_pinned_digest(
        self,
        _mock_inspect_digests: object,
        _mock_version: object,
        _mock_metadata: object,
        _mock_docker_available: object,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)
            source = directory / "egypt.osm.pbf"
            source.write_bytes(b"\x00\x00\x00\x09\x0a\x09OSMHeader\x00")
            output = directory / "out"
            with self.assertRaisesRegex(BuildError, "does not match pinned"):
                build(
                    input_path=source,
                    output_dir=output,
                    extract_timestamp="2026-10-27T16:02:18Z",
                    use_docker=True,
                    osrm_image_digest="sha256:different",
                )


if __name__ == "__main__":
    unittest.main()
