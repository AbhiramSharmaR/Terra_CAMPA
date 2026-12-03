"""Boundary ingestion, repair, projection and tamper-evident hashing."""

from __future__ import annotations

import json
import math
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping
from xml.etree import ElementTree as ET

from .cache import write_json_atomic
from .hashing import HASH_SPEC, boundary_geometry_sha256, sha256_file
from .schemas import BoundaryReport


class BoundaryError(ValueError):
    """User-facing boundary ingestion error."""


@dataclass
class LoadedBoundary:
    """Raw polygons and source provenance before union/repair."""

    polygons: list[Any]
    source_format: str
    source_crs: str
    source_sha256: str | None
    n_input_features: int
    n_parts: int


@dataclass
class BoundaryResult:
    geometry_wgs84: Any
    geometry_utm: Any
    report: BoundaryReport


def _cfg_or_default(cfg: Any) -> Any:
    if cfg is not None:
        return cfg
    from .config import AuditConfig

    return AuditConfig()


def _import_geometry():
    try:
        import shapely
        from shapely.geometry import MultiPolygon, Polygon, shape
        from shapely.ops import transform as shapely_transform
        from shapely.ops import unary_union
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise BoundaryError(
            "Boundary processing requires shapely>=2.0 and pyproj>=3.6. "
            "Install the packages from requirements-data.txt. (%s)" % (exc,)
        ) from exc
    return shapely, MultiPolygon, Polygon, shape, shapely_transform, unary_union


def _force_2d(geometry: Any) -> Any:
    try:
        import shapely

        return shapely.force_2d(geometry)
    except Exception:
        return geometry


def _iter_polygons(geometry: Any) -> Iterable[Any]:
    if geometry is None:
        return
    geom_type = getattr(geometry, "geom_type", None)
    if geom_type == "Polygon":
        if not geometry.is_empty:
            yield geometry
    elif geom_type in {"MultiPolygon", "GeometryCollection"}:
        for part in geometry.geoms:
            yield from _iter_polygons(part)


def _normalise_polygon_collection(polygons: list[Any]) -> Any:
    _, MultiPolygon, Polygon, _, _, _ = _import_geometry()
    if not polygons:
        raise BoundaryError("The boundary contains no non-empty polygon geometry.")
    if len(polygons) == 1:
        return polygons[0]
    return MultiPolygon(polygons)


def _parse_crs_member(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value
    elif isinstance(value, Mapping):
        properties = value.get("properties")
        if isinstance(properties, Mapping) and properties.get("name"):
            text = str(properties["name"])
        elif value.get("name"):
            text = str(value["name"])
        else:
            raise BoundaryError("GeoJSON crs member does not name a CRS.")
    else:
        raise BoundaryError("GeoJSON crs member is not a string or object.")
    try:
        from pyproj import CRS

        return CRS.from_user_input(text).to_string()
    except Exception as exc:
        raise BoundaryError(
            "Could not parse the GeoJSON crs member %r. Use EPSG:4326 or a "
            "recognised CRS name." % (text,)
        ) from exc


def _reproject_geometries(geometries: list[Any], source_crs: str) -> list[Any]:
    if source_crs.upper() in {"EPSG:4326", "OGC:CRS84", "CRS84"}:
        return geometries
    try:
        from pyproj import Transformer
        from shapely.ops import transform as shapely_transform
    except ImportError as exc:  # pragma: no cover
        raise BoundaryError(
            "Reprojecting this boundary requires pyproj. (%s)" % (exc,)
        ) from exc
    try:
        transformer = Transformer.from_crs(source_crs, "EPSG:4326", always_xy=True)
        return [shapely_transform(transformer.transform, geom) for geom in geometries]
    except Exception as exc:
        raise BoundaryError(
            "Could not reproject boundary from %s to EPSG:4326: %s"
            % (source_crs, exc)
        ) from exc


def _geojson_geometries(payload: Any) -> tuple[list[Any], str, int, int]:
    _, _, _, shape, _, _ = _import_geometry()
    if not isinstance(payload, Mapping):
        raise BoundaryError("GeoJSON root must be an object.")
    root_type = payload.get("type")
    crs_value = payload.get("crs")
    source_crs = _parse_crs_member(crs_value) or "EPSG:4326"

    features: list[Any]
    if root_type == "FeatureCollection":
        raw_features = payload.get("features")
        if not isinstance(raw_features, list) or not raw_features:
            raise BoundaryError("GeoJSON FeatureCollection has no features.")
        n_features = len(raw_features)
        features = raw_features
    elif root_type == "Feature":
        n_features = 1
        features = [payload]
    elif root_type in {"Polygon", "MultiPolygon", "GeometryCollection"}:
        n_features = 1
        features = [{"type": "Feature", "geometry": payload, "properties": {}}]
    else:
        raise BoundaryError(
            "Unsupported GeoJSON type %r; expected Polygon, MultiPolygon, "
            "GeometryCollection, Feature or FeatureCollection." % (root_type,)
        )

    polygons: list[Any] = []
    for index, feature in enumerate(features, start=1):
        if not isinstance(feature, Mapping):
            raise BoundaryError("GeoJSON feature %d is not an object." % index)
        if feature.get("type") == "Feature":
            geometry_payload = feature.get("geometry")
        elif feature.get("type") in {"Polygon", "MultiPolygon", "GeometryCollection"}:
            geometry_payload = feature
        else:
            geometry_payload = feature.get("geometry")
        if geometry_payload is None:
            continue
        try:
            geometry = shape(geometry_payload)
        except Exception as exc:
            raise BoundaryError(
                "GeoJSON feature %d has an unreadable geometry: %s" % (index, exc)
            ) from exc
        geometry = _force_2d(geometry)
        polygons.extend(_iter_polygons(geometry))
    n_parts = len(polygons)
    if not polygons:
        raise BoundaryError(
            "The boundary file contains no polygon geometry. Point, line and "
            "empty geometries cannot define an audit plot."
        )
    return _reproject_geometries(polygons, source_crs), source_crs, n_features, n_parts


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _kml_coordinates(element: Any) -> list[tuple[float, float]]:
    if element is None:
        return []
    text = "".join(element.itertext()).strip()
    points: list[tuple[float, float]] = []
    for token in text.replace("\n", " ").replace("\t", " ").split():
        parts = token.split(",")
        if len(parts) < 2:
            continue
        try:
            lon = float(parts[0])
            lat = float(parts[1])
        except ValueError:
            continue
        points.append((lon, lat))
    if points and points[0] != points[-1]:
        points.append(points[0])
    return points


def _kml_find(parent: Any, name: str) -> Any:
    for child in parent.iter():
        if _local_name(child.tag) == name:
            return child
    return None


def _kml_find_all(parent: Any, name: str) -> list[Any]:
    return [child for child in parent.iter() if _local_name(child.tag) == name]


def _kml_polygon(element: Any) -> Any:
    _, _, Polygon, _, _, _ = _import_geometry()
    outer = _kml_find(element, "outerBoundaryIs")
    if outer is None:
        outer = _kml_find(element, "exterior")
    outer_coords = _kml_coordinates(_kml_find(outer, "coordinates") if outer is not None else None)
    if len(outer_coords) < 4:
        raise BoundaryError("KML polygon has fewer than four outer coordinates.")
    holes: list[list[tuple[float, float]]] = []
    for inner in _kml_find_all(element, "innerBoundaryIs"):
        coords = _kml_coordinates(_kml_find(inner, "coordinates"))
        if len(coords) >= 4:
            holes.append(coords)
    try:
        return Polygon(outer_coords, holes)
    except Exception as exc:
        raise BoundaryError("KML polygon coordinates are invalid: %s" % (exc,)) from exc


def _kml_geometries(payload: bytes, source_name: str) -> tuple[list[Any], str, int, int]:
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise BoundaryError("KML is not valid XML: %s" % (exc,)) from exc
    placemarks = _kml_find_all(root, "Placemark")
    polygons: list[Any] = []
    n_features = 0
    for placemark in placemarks:
        found = _kml_find_all(placemark, "Polygon")
        if found:
            n_features += 1
            polygons.extend(_kml_polygon(polygon) for polygon in found)
    if not polygons:
        raise BoundaryError(
            "KML contains no polygon Placemarks. Point and line placemarks "
            "cannot define an audit plot."
        )
    return polygons, "EPSG:4326", n_features or len(polygons), len(polygons)


def _shapefile_geometries(path: Path) -> tuple[list[Any], str, int, int]:
    prj = path.with_suffix(".prj")
    if not prj.exists():
        raise BoundaryError(
            "Shapefile is missing its .prj file, so its CRS is unknown. "
            "Export it with a CRS or provide a GeoJSON/KML boundary."
        )
    try:
        import geopandas as gpd
    except ImportError as exc:  # pragma: no cover
        raise BoundaryError(
            "Shapefile input requires geopandas and pyogrio (or fiona). "
            "Install requirements-data.txt or export the boundary as GeoJSON/KML. "
            "(%s)" % (exc,)
        ) from exc
    try:
        frame = gpd.read_file(path)
    except Exception as exc:
        raise BoundaryError("Could not read shapefile %s: %s" % (path.name, exc)) from exc
    if frame.crs is None:
        raise BoundaryError(
            "Shapefile has no readable CRS. Reproject it to EPSG:4326 and retry."
        )
    source_crs = frame.crs.to_string()
    try:
        frame = frame.to_crs("EPSG:4326")
    except Exception as exc:
        raise BoundaryError("Could not reproject shapefile to EPSG:4326: %s" % (exc,)) from exc
    polygons: list[Any] = []
    for geometry in frame.geometry:
        if geometry is None:
            continue
        polygons.extend(_iter_polygons(_force_2d(geometry)))
    if not polygons:
        raise BoundaryError("Shapefile contains no polygon geometry.")
    return polygons, source_crs, len(frame), len(polygons)


def load_boundary(source: Any) -> LoadedBoundary:
    """Load raw polygonal geometry from GeoJSON, KML/KMZ, shapefile or dict."""
    if isinstance(source, Mapping):
        polygons, crs, n_features, n_parts = _geojson_geometries(source)
        return LoadedBoundary(
            polygons=polygons,
            source_format="inline",
            source_crs=crs,
            source_sha256=None,
            n_input_features=n_features,
            n_parts=n_parts,
        )
    if getattr(source, "geom_type", None) is not None:
        polygons = list(_iter_polygons(_force_2d(source)))
        if not polygons:
            raise BoundaryError(
                "Inline geometry contains no polygon. Point and line "
                "geometries cannot define an audit plot."
            )
        return LoadedBoundary(
            polygons=polygons,
            source_format="inline",
            source_crs="EPSG:4326",
            source_sha256=None,
            n_input_features=1,
            n_parts=len(polygons),
        )
    if isinstance(source, str) and source.lstrip().startswith("{"):
        try:
            payload = json.loads(source)
        except json.JSONDecodeError as exc:
            raise BoundaryError("Inline GeoJSON string is not valid JSON.") from exc
        polygons, crs, n_features, n_parts = _geojson_geometries(payload)
        return LoadedBoundary(
            polygons=polygons,
            source_format="inline",
            source_crs=crs,
            source_sha256=None,
            n_input_features=n_features,
            n_parts=n_parts,
        )

    path = Path(source)
    if not path.exists():
        raise BoundaryError("Boundary file not found: %s" % path)
    suffix = path.suffix.lower()
    sha = sha256_file(path)
    if suffix in {".geojson", ".json"}:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise BoundaryError("Boundary GeoJSON is not valid JSON: %s" % exc) from exc
        polygons, crs, n_features, n_parts = _geojson_geometries(payload)
        return LoadedBoundary(polygons, "geojson", crs, sha, n_features, n_parts)
    if suffix == ".kml":
        payload = path.read_bytes()
        polygons, crs, n_features, n_parts = _kml_geometries(payload, path.name)
        return LoadedBoundary(polygons, "kml", crs, sha, n_features, n_parts)
    if suffix == ".kmz":
        try:
            with zipfile.ZipFile(path) as archive:
                kml_names = [name for name in archive.namelist() if name.lower().endswith(".kml")]
                if not kml_names:
                    raise BoundaryError("KMZ contains no .kml document.")
                payload = archive.read(sorted(kml_names)[0])
        except zipfile.BadZipFile as exc:
            raise BoundaryError("KMZ is not a valid zip archive.") from exc
        polygons, crs, n_features, n_parts = _kml_geometries(payload, path.name)
        return LoadedBoundary(polygons, "kml", crs, sha, n_features, n_parts)
    if suffix == ".shp":
        polygons, crs, n_features, n_parts = _shapefile_geometries(path)
        return LoadedBoundary(polygons, "shapefile", crs, sha, n_features, n_parts)
    raise BoundaryError(
        "Unsupported boundary file type %r. Use GeoJSON, KML, KMZ or shapefile."
        % suffix
    )


def utm_epsg_for_geometry(geometry_wgs84: Any) -> int:
    """Return the WGS84 UTM EPSG for the geometry centroid."""
    from src.data.download_data import utm_epsg_from_lonlat

    centroid = geometry_wgs84.centroid
    return int(utm_epsg_from_lonlat(float(centroid.x), float(centroid.y)))


def _clean_and_union(
    polygons: list[Any],
) -> tuple[Any, bool, list[str]]:
    shapely, MultiPolygon, Polygon, _, _, unary_union = _import_geometry()
    invalid_seen = False
    repairs: list[str] = []
    cleaned: list[Any] = []
    for index, polygon in enumerate(polygons, start=1):
        polygon = _force_2d(polygon)
        if polygon.is_empty:
            continue
        if not polygon.is_valid:
            invalid_seen = True
            try:
                polygon = shapely.make_valid(polygon)
            except Exception as exc:
                raise BoundaryError(
                    "Could not repair invalid polygon %d: %s" % (index, exc)
                ) from exc
            repairs.append(
                "shapely.make_valid applied to invalid input polygon %d" % index
            )
        parts = [part for part in _iter_polygons(polygon) if not part.is_empty and part.area > 0]
        if not parts:
            repairs.append(
                "removed empty or zero-area input polygon %d" % index
            )
            continue
        cleaned.extend(parts)
    if not cleaned:
        raise BoundaryError(
            "Boundary repair removed every polygon; the geometry has no usable area."
        )
    try:
        merged = unary_union(cleaned)
    except Exception as exc:
        raise BoundaryError("Could not union boundary polygons: %s" % exc) from exc
    if merged is None or merged.is_empty:
        raise BoundaryError("Boundary union produced an empty geometry.")
    if not merged.is_valid:
        invalid_seen = True
        try:
            merged = shapely.make_valid(merged)
        except Exception as exc:
            raise BoundaryError("Could not repair the unioned boundary: %s" % exc) from exc
        repairs.append("shapely.make_valid applied after polygon union")
    parts = [part for part in _iter_polygons(merged) if not part.is_empty and part.area > 0]
    if not parts:
        raise BoundaryError("Boundary has zero polygonal area after repair.")
    if len(parts) == 1:
        merged = parts[0]
    else:
        merged = MultiPolygon(parts)
    if merged.is_empty or merged.area <= 0:
        raise BoundaryError("Boundary has zero area; a valid plot cannot be built.")
    return merged, invalid_seen, repairs


def boundary_sha256(geometry_wgs84: Any) -> str:
    """Return the canonical repaired-geometry SHA-256."""
    return boundary_geometry_sha256(geometry_wgs84)


def ingest_boundary(
    source_or_geojson: Any,
    *,
    plot_id: str,
    reported_area_ha: float | None = None,
    cfg: Any = None,
) -> BoundaryResult:
    """Ingest, repair, project and describe one plot boundary."""
    cfg = _cfg_or_default(cfg)
    loaded = load_boundary(source_or_geojson)
    geometry_wgs84, was_invalid, repairs = _clean_and_union(loaded.polygons)
    if geometry_wgs84.is_empty or geometry_wgs84.area <= 0:
        raise BoundaryError("Boundary has zero area after repair.")

    try:
        from pyproj import Geod, Transformer
        from shapely.ops import transform as shapely_transform
    except ImportError as exc:  # pragma: no cover
        raise BoundaryError(
            "Boundary area and projection calculations require pyproj and "
            "shapely. Install requirements-data.txt. (%s)" % (exc,)
        ) from exc

    epsg = utm_epsg_for_geometry(geometry_wgs84)
    transformer = Transformer.from_crs("EPSG:4326", "EPSG:%d" % epsg, always_xy=True)
    geometry_utm = shapely_transform(transformer.transform, geometry_wgs84)
    geod = Geod(ellps="WGS84")
    geodesic_area_m2, perimeter_m = geod.geometry_area_perimeter(geometry_wgs84)
    area_ha = abs(float(geodesic_area_m2)) / 10000.0
    area_utm_m2 = abs(float(geometry_utm.area))
    area_ha_utm = area_utm_m2 / 10000.0
    if area_ha <= 0:
        raise BoundaryError("Boundary geodesic area is zero.")
    diff_pct = (area_ha_utm - area_ha) / area_ha * 100.0
    pixel_area = float(cfg.resolution_m) ** 2
    area_pixels = area_utm_m2 / pixel_area
    centroid = geometry_wgs84.centroid
    centroid_lonlat = [float(centroid.x), float(centroid.y)]
    bbox_lonlat = [float(v) for v in geometry_wgs84.bounds]
    bbox_utm = [float(v) for v in geometry_utm.bounds]
    warnings: list[str] = []

    if abs(diff_pct) > 1.0:
        warnings.append(
            "Geodesic and UTM areas differ by %.3f%%; the UTM value is used "
            "for pixel counts and the geodesic value is authoritative." % diff_pct
        )
    small = bool(area_pixels < float(cfg.min_plot_pixels))
    if small:
        warnings.append(
            "Plot covers about %.2f pixels at %.0f m (threshold %d); pixel "
            "statistics are not supported and all_touched rasterisation will "
            "be used for the plot mask."
            % (area_pixels, float(cfg.resolution_m), int(cfg.min_plot_pixels))
        )
    discrepancy = None
    if reported_area_ha is not None:
        discrepancy = (area_ha - float(reported_area_ha)) / float(reported_area_ha) * 100.0
        if abs(discrepancy) > float(cfg.area_discrepancy_warn_pct):
            warnings.append(
                "Boundary area %.4f ha differs from reported area %.4f ha by "
                "%.2f%% (warning threshold %.1f%%)."
                % (
                    area_ha,
                    float(reported_area_ha),
                    discrepancy,
                    float(cfg.area_discrepancy_warn_pct),
                )
            )

    west, south, east, north = (float(v) for v in cfg.expected_region_bbox_lonlat)
    lon, lat = centroid_lonlat
    if not (west <= lon <= east and south <= lat <= north):
        warnings.append(
            "Plot centroid (%.6f, %.6f) is outside the configured expected "
            "region bbox %s; verify the boundary CRS and location."
            % (lon, lat, list(cfg.expected_region_bbox_lonlat))
        )
        if west <= lat <= east and south <= lon <= north:
            warnings.append(
                "Swapping the centroid coordinates would put it inside the "
                "expected region; coordinates may be in lat,lon order."
            )

    digest = boundary_sha256(geometry_wgs84)
    report = BoundaryReport(
        plot_id=plot_id,
        source_format=loaded.source_format,
        source_crs=loaded.source_crs,
        source_sha256=loaded.source_sha256,
        n_input_features=int(loaded.n_input_features),
        n_parts=int(loaded.n_parts),
        geometry_was_invalid=bool(was_invalid),
        repairs_applied=list(repairs),
        utm_epsg=int(epsg),
        area_ha=float(area_ha),
        area_ha_utm=float(area_ha_utm),
        area_geodesic_vs_utm_diff_pct=float(diff_pct),
        area_pixels_10m=float(area_pixels),
        perimeter_m=float(abs(perimeter_m)),
        centroid_lonlat=centroid_lonlat,
        bbox_lonlat=bbox_lonlat,
        bbox_utm=bbox_utm,
        small_plot_flag=small,
        small_plot_threshold_pixels=int(cfg.min_plot_pixels),
        pixel_statistics_supported=not small,
        reported_area_ha=float(reported_area_ha) if reported_area_ha is not None else None,
        area_discrepancy_pct=float(discrepancy) if discrepancy is not None else None,
        boundary_sha256=digest,
        hash_spec=HASH_SPEC,
        warnings=warnings,
    )
    return BoundaryResult(geometry_wgs84, geometry_utm, report)


def write_boundary_outputs(result: BoundaryResult, out_dir: str | Path) -> None:
    """Write ``boundary.geojson`` and ``boundary_report.json`` atomically."""
    from shapely.geometry import mapping

    folder = Path(out_dir)
    feature = {
        "type": "Feature",
        "properties": {
            "plot_id": result.report.plot_id,
            "boundary_sha256": result.report.boundary_sha256,
        },
        "geometry": mapping(result.geometry_wgs84),
    }
    write_json_atomic(folder / "boundary.geojson", feature)
    write_json_atomic(folder / "boundary_report.json", result.report.to_dict())
