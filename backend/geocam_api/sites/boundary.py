"""Read-only boundary checks for the CAMPA site registry.

This module never repairs a boundary silently.  Invalid geometry is reported
and is treated as a readiness failure.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Geod, Transformer
from shapely import transform as shapely_transform
from shapely.geometry import mapping, shape
from shapely.ops import unary_union
from shapely.validation import explain_validity

from ..models import BoundaryFileRef, BoundarySummary


@dataclass
class BoundaryResult:
    summary: BoundarySummary | None
    problems: list[str]
    warnings: list[str]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_geometry(payload: Any):
    if not isinstance(payload, dict):
        raise ValueError("GeoJSON root must be an object")
    kind = payload.get("type")
    if kind == "Feature":
        geometry = payload.get("geometry")
        if not isinstance(geometry, dict):
            raise ValueError("GeoJSON Feature has no geometry")
        return shape(geometry)
    if kind == "FeatureCollection":
        features = payload.get("features")
        if not isinstance(features, list) or not features:
            raise ValueError("GeoJSON FeatureCollection is empty")
        geometries = []
        for feature in features:
            if not isinstance(feature, dict) or not isinstance(feature.get("geometry"), dict):
                continue
            geometries.append(shape(feature["geometry"]))
        if not geometries:
            raise ValueError("GeoJSON FeatureCollection has no usable geometry")
        return unary_union(geometries)
    if kind in {"Polygon", "MultiPolygon", "GeometryCollection"}:
        return shape(payload)
    raise ValueError("unsupported GeoJSON geometry type: %r" % kind)


def _utm_epsg(lon: float, lat: float) -> str:
    zone = int(math.floor((lon + 180.0) / 6.0)) + 1
    zone = min(60, max(1, zone))
    return "EPSG:%d" % (32600 + zone if lat >= 0 else 32700 + zone)


def _summarise_geometry(
    geometry,
    *,
    reported_area_ha: float | None,
    path: str,
    checksum: str | None,
    checksum_ok: bool | None,
    source_format: str,
) -> tuple[BoundarySummary, list[str], list[str]]:
    problems: list[str] = []
    warnings: list[str] = []
    valid = bool(geometry.is_valid and not geometry.is_empty)
    validity_reason = None if valid else explain_validity(geometry)
    area_geodesic = None
    area_projected = None
    discrepancy = None
    crs_projected = None
    centroid = None
    bbox = None
    geometry_mapping = mapping(geometry)

    if valid:
        geod = Geod(ellps="WGS84")
        geodesic_area, _ = geod.geometry_area_perimeter(geometry)
        area_geodesic = abs(float(geodesic_area)) / 10000.0
        centroid_point = geometry.centroid
        centroid = (float(centroid_point.x), float(centroid_point.y))
        minx, miny, maxx, maxy = geometry.bounds
        bbox = (float(minx), float(miny), float(maxx), float(maxy))
        crs_projected = _utm_epsg(centroid[0], centroid[1])
        transformer = Transformer.from_crs("EPSG:4326", crs_projected, always_xy=True)

        def _project(coords: "np.ndarray") -> "np.ndarray":
            lon, lat = coords[:, 0], coords[:, 1]
            east, north = transformer.transform(lon, lat)
            return np.column_stack([east, north])

        projected = shapely_transform(geometry, _project)
        area_projected = abs(float(projected.area)) / 10000.0
        if reported_area_ha and reported_area_ha > 0:
            discrepancy = (area_projected - reported_area_ha) / reported_area_ha * 100.0
            if abs(discrepancy) > 10.0:
                warnings.append(
                    "projected area differs from reported area by %.1f%%" % discrepancy
                )
    else:
        problems.append("boundary geometry is invalid: %s" % validity_reason)

    summary = BoundarySummary(
        path=path,
        checksum=checksum,
        checksum_ok=checksum_ok,
        source_format=source_format,
        source_crs="EPSG:4326",
        geometry=geometry_mapping,
        geometry_type=geometry.geom_type,
        geometry_valid=valid,
        validity_reason=validity_reason,
        area_ha_geodesic=area_geodesic,
        area_ha_projected=area_projected,
        reported_area_ha=reported_area_ha,
        area_discrepancy_pct=discrepancy,
        crs_projected=crs_projected,
        centroid_lonlat=centroid,
        bbox_lonlat=bbox,
    )
    return summary, problems, warnings


def check_boundary(
    site_dir: Path,
    reference: BoundaryFileRef,
    *,
    reported_area_ha: float | None,
) -> BoundaryResult:
    site_dir = site_dir.resolve()
    raw_path = Path(reference.path)
    if raw_path.is_absolute():
        return BoundaryResult(
            summary=BoundarySummary(path=reference.path, checksum=reference.checksum, checksum_ok=False),
            problems=["boundary path must be relative to the site directory"],
            warnings=[],
        )
    path = (site_dir / raw_path).resolve()
    try:
        path.relative_to(site_dir)
    except ValueError:
        return BoundaryResult(
            summary=BoundarySummary(path=reference.path, checksum=reference.checksum, checksum_ok=False),
            problems=["boundary path escapes the site directory"],
            warnings=[],
        )

    if not path.is_file():
        return BoundaryResult(
            summary=BoundarySummary(path=reference.path, checksum=reference.checksum, checksum_ok=False),
            problems=["boundary file is missing: %s" % reference.path],
            warnings=[],
        )

    actual = _sha256_file(path)
    checksum_ok = actual == reference.checksum.lower()
    if not checksum_ok:
        return BoundaryResult(
            summary=BoundarySummary(
                path=reference.path,
                checksum=reference.checksum,
                checksum_ok=False,
            ),
            problems=[
                "boundary checksum mismatch: record says %s, file is %s"
                % (reference.checksum, actual)
            ],
            warnings=[],
        )

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        geometry = _extract_geometry(payload)
    except Exception as exc:
        return BoundaryResult(
            summary=BoundarySummary(
                path=reference.path,
                checksum=reference.checksum,
                checksum_ok=True,
            ),
            problems=["boundary file does not parse as usable GeoJSON: %s" % exc],
            warnings=[],
        )

    summary, problems, warnings = _summarise_geometry(
        geometry,
        reported_area_ha=reported_area_ha,
        path=reference.path,
        checksum=reference.checksum,
        checksum_ok=True,
        source_format=path.suffix.lower().lstrip(".") or "geojson",
    )
    return BoundaryResult(summary=summary, problems=problems, warnings=warnings)
