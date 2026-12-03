"""Canonical hashing helpers reused by Phase 5 provenance bundles."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

HASH_SPEC = (
    "SHA-256 over UTF-8 compact JSON (sorted keys, no whitespace, ensure_ascii) "
    "of shapely.normalize(repaired_geometry_wgs84) with every coordinate "
    "rounded to 7 decimal degrees. Normalisation removes vertex-start and "
    "ring-orientation effects; 7 decimals makes the hash invariant to "
    "sub-1e-7 degree noise while a 1e-5 degree shift changes it."
)


def canonical_json_bytes(obj: Any) -> bytes:
    """Serialise an object to deterministic compact UTF-8 JSON."""
    text = json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return text.encode("utf-8")


def sha256_hex(payload: bytes) -> str:
    """Return the lowercase hexadecimal SHA-256 of bytes."""
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    """Return the SHA-256 of a file without loading it all into memory."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _rounded_coordinate(value: Any) -> Any:
    if isinstance(value, (int, float)):
        return round(float(value), 7)
    if isinstance(value, (list, tuple)):
        return [_rounded_coordinate(item) for item in value]
    return value


def geometry_canonical_object(geometry: Any) -> dict[str, Any]:
    """Return the canonical GeoJSON-shaped object for a shapely geometry.

    Importing shapely here keeps the rest of the hashing module dependency
    free. ``shapely.normalize`` is the GEOS canonical ordering operation.
    """
    from shapely import normalize
    from shapely.geometry import mapping

    normalised = normalize(geometry)
    payload = mapping(normalised)
    return {
        "type": payload["type"],
        "coordinates": _rounded_coordinate(payload.get("coordinates", [])),
    }


def boundary_geometry_sha256(geometry_wgs84: Any) -> str:
    """Hash the repaired EPSG:4326 boundary geometry (see ``HASH_SPEC``)."""
    return sha256_hex(canonical_json_bytes(geometry_canonical_object(geometry_wgs84)))
