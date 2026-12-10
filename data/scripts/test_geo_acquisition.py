from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from data.scripts.build_routing_asset import (
    BuildError,
    _parse_aware_timestamp,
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
            <tag k="name:en" v="Cairo"/>
          </relation>
        </osm>"""

        tags = inspect_boundary_relation(xml)

        self.assertEqual(tags["ISO3166-2"], "EG-C")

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

    def test_tiny_fixture_has_lon_lat_bounds_and_connected_roads(self) -> None:
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

        summary = validate_synthetic_network(fixture)

        self.assertEqual(summary["node_count"], 3)
        self.assertEqual(summary["road_count"], 2)
        self.assertEqual(summary["connected_components"], 1)
        self.assertEqual(summary["bounds_lon_lat"], [31.2, 30.0, 31.3, 30.1])

    def test_swapped_coordinates_are_detected_by_boundary_extent(self) -> None:
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        for feature in fixture["features"]:
            if feature.get("properties", {}).get("node_id") == "west":
                feature["geometry"]["coordinates"] = [30.01, 31.21]

        with self.assertRaisesRegex(BuildError, "outside the boundary bounds"):
            validate_synthetic_network(fixture)

    def test_disconnected_graph_is_reported_in_summary(self) -> None:
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        fixture["features"] = [
            feature
            for feature in fixture["features"]
            if feature.get("properties", {}).get("role") != "road"
        ]

        summary = validate_synthetic_network(fixture)

        self.assertEqual(summary["connected_components"], 3)


if __name__ == "__main__":
    unittest.main()
