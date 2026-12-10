"""Acquire the approved Geofabrik Egypt OSM PBF without committing source data.

Examples (the download is explicit and is never performed by tests)::

    uv run python data/scripts/fetch_cairo_osm.py `
        --download `
        --output data/raw/cairo/egypt-latest.osm.pbf
    uv run python data/scripts/fetch_cairo_osm.py `
        --input C:\\data\\egypt.osm.pbf `
        --output data/raw/cairo/egypt-local.osm.pbf `
        --expected-sha256 <digest>

The resulting PBF is local-only and OSM-derived data is subject to ODbL v1.0.
Retain ``© OpenStreetMap contributors`` attribution and review share-alike
obligations before redistributing any extract or derived database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

GEOFABRIK_URL = "https://download.geofabrik.de/africa/egypt/egypt-latest.osm.pbf"
USER_AGENT = "DispatchIQ-data-acquisition/1.0 (local developer tool)"


class AcquisitionError(Exception):
    """Raised when an OSM extract cannot be safely acquired or verified."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_pbf(path: Path) -> None:
    if not path.is_file() or path.stat().st_size < 16:
        raise AcquisitionError(f"OSM PBF input is missing or empty: {path}")
    with path.open("rb") as source:
        header = source.read(100)
    if b"OSMHeader" not in header:
        raise AcquisitionError(f"Input does not have an OSM PBF header: {path}")


def acquire(
    *,
    output: Path,
    input_path: Path | None,
    download: bool,
    expected_sha256: str | None,
) -> dict[str, object]:
    if input_path is None and not download:
        raise AcquisitionError("Choose exactly one source: --input FILE or --download.")
    if input_path is not None and download:
        raise AcquisitionError("Use either --input FILE or --download, not both.")
    if output.exists():
        raise AcquisitionError(f"Refusing to overwrite existing output: {output}")

    output.parent.mkdir(parents=True, exist_ok=True)
    if input_path is not None:
        source = input_path.expanduser().resolve()
        validate_pbf(source)
        digest = sha256_file(source)
        if expected_sha256 and digest.lower() != expected_sha256.lower():
            raise AcquisitionError("The local extract SHA-256 does not match --expected-sha256.")
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=output.parent, suffix=".part", delete=False
            ) as temporary:
                temporary_path = Path(temporary.name)
            shutil.copyfile(source, temporary_path)
            os.replace(temporary_path, output)
        except OSError as exc:
            raise AcquisitionError(f"Could not copy local OSM extract: {exc}") from exc
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink()
        source_url = GEOFABRIK_URL
        last_modified = None
    else:
        digest, last_modified = _download(output, expected_sha256)
        source_url = GEOFABRIK_URL

    try:
        validate_pbf(output)
    except OSError as exc:
        raise AcquisitionError(f"Could not verify acquired OSM extract: {exc}") from exc
    return {
        "source_url": source_url,
        "source_last_modified": last_modified,
        "retrieved_at": datetime.now(UTC).isoformat(),
        "sha256": digest,
        "size_bytes": output.stat().st_size,
        "output": str(output.resolve()),
    }


def _download(output: Path, expected_sha256: str | None) -> tuple[str, str | None]:
    request = Request(GEOFABRIK_URL, headers={"User-Agent": USER_AGENT})
    temporary_path: Path | None = None
    last_modified: str | None = None
    try:
        with urlopen(request, timeout=60) as response:
            last_modified = response.headers.get("Last-Modified")
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=output.parent, suffix=".part", delete=False
            ) as temporary:
                temporary_path = Path(temporary.name)
                while chunk := response.read(1024 * 1024):
                    temporary.write(chunk)
        validate_pbf(temporary_path)
        digest = sha256_file(temporary_path)
        if expected_sha256 and digest.lower() != expected_sha256.lower():
            raise AcquisitionError("Downloaded extract SHA-256 does not match --expected-sha256.")
        os.replace(temporary_path, output)
        return digest, last_modified
    except (OSError, URLError) as exc:
        raise AcquisitionError(f"Could not download the Geofabrik Egypt extract: {exc}") from exc
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument(
        "--input",
        type=Path,
        help="Existing approved Geofabrik Egypt .osm.pbf file to copy.",
    )
    source_group.add_argument(
        "--download",
        action="store_true",
        help=f"Download the approved source ({GEOFABRIK_URL}).",
    )
    parser.add_argument("--output", required=True, type=Path, help="New local .osm.pbf output.")
    parser.add_argument(
        "--expected-sha256",
        help="Optional SHA-256 pin; acquisition fails if the input differs.",
    )
    args = parser.parse_args()

    try:
        result = acquire(
            output=args.output,
            input_path=args.input,
            download=args.download,
            expected_sha256=args.expected_sha256,
        )
    except AcquisitionError as exc:
        parser.exit(2, f"error: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
