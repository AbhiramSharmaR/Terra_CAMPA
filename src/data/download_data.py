"""Download and prepare GeoSpectra Sentinel-2 + ESA WorldCover data.

This module implements the acquisition half of the GeoSpectra data pipeline.
It is intentionally split into:

* pure, locally testable helpers (argument validation, UTM selection,
  grid checks, WorldCover remapping, offset selection, class statistics,
  nodata handling, manifest construction), and
* acquisition code that lazily imports the optional network/STAC/xarray
  libraries only when a real (non ``--dry-run``) run is requested.

Stored raster convention
------------------------
``s2_composite.tif`` is ``uint16`` surface reflectance multiplied by 10000.
For example a stored value of 1000 means reflectance 0.10.  Downstream code
must **not** divide by 10000 a second time.

Command line
------------
python -m src.data.download_data --name blr_south \
    --bbox 77.45 12.70 77.75 13.00 \
    --start 2023-01-01 --end 2023-04-30 --label-year 2021
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.transform import from_origin

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SCRIPT_VERSION = "1.0.0"

STAC_API_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
S2_COLLECTION = "sentinel-2-l2a"
WORLDCOVER_COLLECTION = "esa-worldcover"

# TerraMind S2L2A order. B10 does not exist in Sentinel-2 L2A.
FULL_BANDS: tuple[str, ...] = (
    "B01",
    "B02",
    "B03",
    "B04",
    "B05",
    "B06",
    "B07",
    "B08",
    "B8A",
    "B09",
    "B11",
    "B12",
)
UNET_BANDS: tuple[str, ...] = ("B02", "B03", "B04", "B08", "B11", "B12")
UNET_BAND_INDICES_1BASED: tuple[int, ...] = tuple(
    FULL_BANDS.index(band) + 1 for band in UNET_BANDS
)

RESOLUTION_M = 10
REFLECTANCE_SCALE = 10000
STORED_NODATA = 0
MAX_DN_AFTER_OFFSET = 65535

# SCL classes that survive cloud/quality masking. Class 7 (unclassified) is
# deliberately excluded: it is not a confident clear-surface observation.
SCL_VALID_CLASSES: tuple[int, ...] = (4, 5, 6)
SCL_CLASS_NAMES: dict[int, str] = {
    0: "no data",
    1: "saturated / defective",
    2: "dark area pixels",
    3: "cloud shadow",
    4: "vegetation",
    5: "not vegetated",
    6: "water",
    7: "unclassified",
    8: "cloud medium probability",
    9: "cloud high probability",
    10: "thin cirrus",
    11: "snow / ice",
}
SCL_MASKED_CLASSES: tuple[int, ...] = (0, 1, 2, 3, 7, 8, 9, 10, 11)
SCL_MASK_RULE = (
    "Keep only SCL classes 4 (vegetation), 5 (not vegetated) and 6 (water). "
    "Mask classes 0 (no data), 1 (saturated/defective), 2 (dark area pixels), "
    "3 (cloud shadow), 7 (unclassified), 8 (cloud medium probability), "
    "9 (cloud high probability), 10 (thin cirrus) and 11 (snow/ice)."
)

# ESA WorldCover code -> GeoSpectra class id.
WORLDCOVER_TO_GEOSPECTRA: dict[int, int] = {
    80: 0,  # Water
    50: 1,  # Urban
    10: 2,  # Forest
    40: 3,  # Agriculture
    60: 4,  # Bare / Barren (additional GeoSpectra class)
}
IGNORE_CLASS = 255
GEOSPECTRA_CLASSES: dict[int, str] = {
    0: "Water",
    1: "Urban",
    2: "Forest",
    3: "Agriculture",
    4: "Bare/Barren",
}
WORLDCOVER_IGNORED_CODES: dict[int, str] = {
    0: "nodata",
    20: "shrubland",
    30: "grassland",
    70: "snow / ice",
    90: "wetland",
    95: "mangroves",
    100: "moss / lichen",
}

MAX_BBOX_SPAN_DEG = 1.0
CLOUD_COVER_DEFAULT = 30.0
LABEL_YEARS: tuple[int, ...] = (2020, 2021)
DASK_CHUNK_SIZE = 1024
LOW_CLASS_WARNING_PERCENT = 1.0
ZERO_OBSERVATION_WARNING_PERCENT = 5.0

AOI_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")

OUTPUT_FILENAMES: dict[str, str] = {
    "composite": "s2_composite.tif",
    "labels": "worldcover_gs.tif",
    "nobs": "s2_nobs.tif",
    "manifest": "manifest.json",
    "qa": "qa_overview.png",
}


class DataPipelineError(Exception):
    """A user-facing data pipeline error (printed without a stack trace)."""


# ---------------------------------------------------------------------------
# Argument validation
# ---------------------------------------------------------------------------

def validate_aoi_name(name: str) -> str:
    """Validate an AOI identifier used as an output directory name."""
    if not isinstance(name, str) or not AOI_NAME_PATTERN.match(name):
        raise DataPipelineError(
            "Invalid --name %r. Use only letters, digits, underscore and "
            "hyphen (for example: blr_south)." % (name,)
        )
    return name


def validate_bbox(values: Sequence[Any]) -> tuple[float, float, float, float]:
    """Validate ``west south east north`` in EPSG:4326.

    Rejects non-finite values, out-of-range coordinates, inverted bounds and
    bounding boxes larger than about 1 x 1 degree.
    """
    if len(values) != 4:
        raise DataPipelineError(
            "--bbox needs exactly 4 values: west south east north."
        )
    try:
        west, south, east, north = (float(v) for v in values)
    except (TypeError, ValueError) as exc:
        raise DataPipelineError(
            "--bbox values must be numbers: west south east north."
        ) from exc

    if not all(math.isfinite(v) for v in (west, south, east, north)):
        raise DataPipelineError("--bbox values must be finite numbers.")
    if not -180.0 <= west <= 180.0 or not -180.0 <= east <= 180.0:
        raise DataPipelineError(
            "--bbox longitudes must be within [-180, 180] degrees."
        )
    if not -90.0 <= south <= 90.0 or not -90.0 <= north <= 90.0:
        raise DataPipelineError(
            "--bbox latitudes must be within [-90, 90] degrees."
        )
    if west >= east:
        raise DataPipelineError(
            "--bbox west must be smaller than east (got west=%s, east=%s)."
            % (west, east)
        )
    if south >= north:
        raise DataPipelineError(
            "--bbox south must be smaller than north (got south=%s, north=%s)."
            % (south, north)
        )

    span_x = east - west
    span_y = north - south
    if span_x > MAX_BBOX_SPAN_DEG + 1e-9 or span_y > MAX_BBOX_SPAN_DEG + 1e-9:
        raise DataPipelineError(
            "--bbox is too large (%.3f x %.3f degrees). Limit each side to "
            "about %.1f degree; split larger areas into smaller AOIs."
            % (span_x, span_y, MAX_BBOX_SPAN_DEG)
        )
    return west, south, east, north


def parse_iso_date(text: str) -> date:
    """Parse a strict ``YYYY-MM-DD`` date for argparse."""
    if not isinstance(text, str) or not ISO_DATE_PATTERN.match(text):
        raise argparse.ArgumentTypeError(
            "invalid date %r; expected YYYY-MM-DD." % (text,)
        )
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "invalid date %r; expected a real calendar date in YYYY-MM-DD."
            % (text,)
        ) from exc


def validate_date_range(start: date, end: date) -> tuple[date, date]:
    """Require ``start`` to be strictly before ``end``."""
    if not isinstance(start, date) or not isinstance(end, date):
        raise DataPipelineError("--start and --end must be ISO dates.")
    if start >= end:
        raise DataPipelineError(
            "--start (%s) must be before --end (%s)."
            % (start.isoformat(), end.isoformat())
        )
    return start, end


def validate_label_year(year: int) -> int:
    """Validate the ESA WorldCover year."""
    try:
        year_int = int(year)
    except (TypeError, ValueError) as exc:
        raise DataPipelineError("--label-year must be 2020 or 2021.") from exc
    if year_int not in LABEL_YEARS:
        raise DataPipelineError(
            "--label-year must be one of %s (got %s)."
            % (", ".join(str(y) for y in LABEL_YEARS), year_int)
        )
    return year_int


def validate_cloud_cover(value: float) -> float:
    """Validate a maximum scene cloud-cover percentage."""
    try:
        cloud = float(value)
    except (TypeError, ValueError) as exc:
        raise DataPipelineError(
            "--cloud-cover must be a number between 0 and 100."
        ) from exc
    if not math.isfinite(cloud) or not 0.0 <= cloud <= 100.0:
        raise DataPipelineError(
            "--cloud-cover must be between 0 and 100 percent (got %s)."
            % (value,)
        )
    return cloud


def _aoi_name_arg(text: str) -> str:
    try:
        return validate_aoi_name(text)
    except DataPipelineError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


# ---------------------------------------------------------------------------
# UTM and output grid
# ---------------------------------------------------------------------------

def utm_epsg_from_lonlat(lon: float, lat: float) -> int:
    """Return the WGS84 UTM EPSG code for a longitude/latitude pair."""
    lon = float(lon)
    lat = float(lat)
    if not math.isfinite(lon) or not math.isfinite(lat):
        raise DataPipelineError("Longitude/latitude must be finite numbers.")
    if not -180.0 <= lon <= 180.0:
        raise DataPipelineError("Longitude must be within [-180, 180].")
    if not -90.0 <= lat <= 90.0:
        raise DataPipelineError("Latitude must be within [-90, 90].")
    zone = int(math.floor((lon + 180.0) / 6.0)) + 1
    zone = min(max(zone, 1), 60)
    return (32600 if lat >= 0 else 32700) + zone


@dataclass(frozen=True)
class OutputGrid:
    """A single output grid shared by imagery, labels and observation counts."""

    crs: str
    transform: Any
    width: int
    height: int
    resolution: float = RESOLUTION_M

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        left = float(self.transform.c)
        top = float(self.transform.f)
        right = left + self.width * self.resolution
        bottom = top - self.height * self.resolution
        return left, bottom, right, top

    def transform_list(self) -> list[float]:
        return [float(v) for v in tuple(self.transform)[:6]]


def compute_output_grid(
    bbox: Sequence[float],
    dst_crs: str | int,
    resolution: float = RESOLUTION_M,
) -> OutputGrid:
    """Build a north-up, resolution-aligned grid covering ``bbox``.

    The bbox is in EPSG:4326. It is transformed to ``dst_crs`` (normally the
    AOI-centre UTM zone) and expanded to whole multiples of ``resolution``.
    """
    from rasterio.warp import transform_bounds

    west, south, east, north = validate_bbox(bbox)
    if resolution <= 0:
        raise DataPipelineError("Output resolution must be positive.")

    left, bottom, right, top = transform_bounds(
        "EPSG:4326", dst_crs, west, south, east, north, densify_pts=21
    )
    left = math.floor(left / resolution) * resolution
    bottom = math.floor(bottom / resolution) * resolution
    right = math.ceil(right / resolution) * resolution
    top = math.ceil(top / resolution) * resolution

    width = int(round((right - left) / resolution))
    height = int(round((top - bottom) / resolution))
    if width <= 0 or height <= 0:
        raise DataPipelineError(
            "Computed an empty output grid; check the bbox and resolution."
        )

    crs = CRS.from_user_input(dst_crs).to_string()
    transform = from_origin(left, top, resolution, resolution)
    return OutputGrid(
        crs=crs,
        transform=transform,
        width=width,
        height=height,
        resolution=float(resolution),
    )


def _crs_key(crs: Any) -> str | None:
    if crs is None:
        return None
    try:
        return CRS.from_user_input(crs).to_string()
    except Exception:
        return str(crs)


def grid_signature(
    crs: Any,
    transform: Any,
    width: int,
    height: int,
    precision: int = 6,
) -> tuple[str | None, tuple[float, ...] | None, int, int]:
    """Return a comparable signature for a raster grid."""
    if transform is None:
        transform_key = None
    else:
        transform_key = tuple(
            round(float(v), precision) for v in tuple(transform)[:6]
        )
    return (_crs_key(crs), transform_key, int(width), int(height))


def grids_match(signature_a: Any, signature_b: Any) -> bool:
    """Return ``True`` when two :func:`grid_signature` values are identical."""
    return tuple(signature_a) == tuple(signature_b)


def assert_same_grid(
    reference: Any,
    candidate: Any,
    reference_name: str = "reference",
    candidate_name: str = "candidate",
) -> None:
    """Raise :class:`DataPipelineError` when two grid signatures differ."""
    if not grids_match(reference, candidate):
        raise DataPipelineError(
            "Grid mismatch between %s and %s.\n  %s: %s\n  %s: %s"
            % (
                reference_name,
                candidate_name,
                reference_name,
                reference,
                candidate_name,
                candidate,
            )
        )


def dataset_grid_signature(dataset: Any) -> tuple[str | None, tuple[float, ...] | None, int, int]:
    """Extract a grid signature from an odc-stac xarray dataset.

    Requires the ``odc`` xarray accessor registered by ``odc-stac``.
    """
    try:
        geobox = dataset.odc.geobox
    except Exception as exc:  # pragma: no cover - depends on odc-stac
        raise DataPipelineError(
            "Could not read the geobox from the loaded dataset; odc-stac "
            "must be installed for acquisition. (%s)" % (exc,)
        ) from exc
    return grid_signature(
        geobox.crs, geobox.transform, geobox.width, geobox.height
    )


# ---------------------------------------------------------------------------
# BOA offset handling
# ---------------------------------------------------------------------------

def _item_as_dict(item: Any) -> dict[str, Any]:
    if isinstance(item, Mapping):
        return dict(item)
    to_dict = getattr(item, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    raise TypeError("Expected a STAC item mapping or pystac Item.")


def select_boa_offset(item: Any) -> tuple[int, str]:
    """Determine the per-scene BOA offset in DN.

    Preference order:

    1. ``raster:bands`` ``scale``/``offset`` metadata on a reflective asset.
       Reflectance is ``DN * scale + offset``, so the DN offset subtracted by
       GeoSpectra is ``-offset / scale`` (for example scale=0.0001 and
       offset=-0.1 gives 1000 DN).
    2. Processing-baseline fallback: baseline >= 04.00 means 1000 DN,
       otherwise 0 DN.

    Returns ``(offset_dn, method_description)``.
    """
    data = _item_as_dict(item)
    assets = data.get("assets", {}) or {}

    for band in FULL_BANDS:
        asset = assets.get(band)
        if not asset:
            continue
        raster_bands = asset.get("raster:bands") or []
        if not raster_bands:
            continue
        band_info = raster_bands[0] or {}
        offset = band_info.get("offset")
        scale = band_info.get("scale")
        if offset is None or scale is None:
            continue
        try:
            offset_f = float(offset)
            scale_f = float(scale)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(offset_f) or not math.isfinite(scale_f):
            continue
        if scale_f <= 0:
            continue
        offset_dn = int(round(-offset_f / scale_f))
        if offset_dn < 0:
            # A negative correction is not a BOA offset as defined here.
            continue
        return offset_dn, (
            "asset-metadata (raster:bands scale=%s, offset=%s)"
            % (scale_f, offset_f)
        )

    return _offset_from_baseline(data)


def _offset_from_baseline(item: dict[str, Any]) -> tuple[int, str]:
    properties = item.get("properties", {}) or {}
    baseline = properties.get("s2:processing_baseline")
    baseline_text = str(baseline) if baseline is not None else ""
    match = re.match(r"^\s*(\d+)(?:[.](\d+))?", baseline_text)
    if match:
        major = int(match.group(1))
        minor = int(match.group(2) or 0)
        if (major, minor) >= (4, 0):
            return 1000, "fallback (processing baseline %s >= 04.00)" % (
                baseline_text,
            )
    return 0, "fallback (processing baseline %s < 04.00 or unknown)" % (
        baseline_text or "unknown",
    )


def scene_datetime(item: Any) -> str | None:
    """Return the best available acquisition datetime string for an item."""
    properties = _item_as_dict(item).get("properties", {}) or {}
    value = properties.get("datetime") or properties.get("start_datetime")
    return str(value) if value is not None else None


def scene_cloud_cover(item: Any) -> float | None:
    """Return the scene-level cloud cover percentage, if present."""
    properties = _item_as_dict(item).get("properties", {}) or {}
    value = properties.get("eo:cloud_cover")
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def build_scene_record(item: Any) -> dict[str, Any]:
    """Build the manifest record for one Sentinel-2 scene."""
    data = _item_as_dict(item)
    properties = data.get("properties", {}) or {}
    offset_dn, method = select_boa_offset(data)
    return {
        "id": data.get("id"),
        "datetime": scene_datetime(data),
        "eo:cloud_cover": scene_cloud_cover(data),
        "s2:processing_baseline": properties.get("s2:processing_baseline"),
        "platform": properties.get("platform"),
        "s2:mgrs_tile": scene_mgrs_tile(data),
        "boa_offset_dn": int(offset_dn),
        "offset_determination": method,
        "offset_applied_before_compositing": True,
    }


# ---------------------------------------------------------------------------
# Deterministic duplicate-scene handling
# ---------------------------------------------------------------------------

def _scene_id(item: Any) -> str:
    return str(_item_as_dict(item).get("id", ""))


def _scene_fingerprint(item: Any) -> str:
    """Stable representation used only as a final deterministic tie-breaker."""
    data = _item_as_dict(item)
    try:
        return json.dumps(data, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr(data)


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def normalized_sensing_datetime(item: Any) -> str | None:
    """Return a canonical UTC sensing timestamp, or ``None`` if not reliable.

    A date-only value is deliberately rejected: two acquisitions on the same
    calendar date but at different times must never be treated as duplicates.
    """
    raw = scene_datetime(item)
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or ("T" not in text and " " not in text):
        return None
    candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.isoformat(timespec="microseconds")
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")


def scene_platform(item: Any) -> str | None:
    """Return the normalized platform name, if present."""
    properties = _item_as_dict(item).get("properties", {}) or {}
    for key in ("platform", "s2:platform"):
        value = _normalize_text(properties.get(key))
        if value is not None:
            return value.casefold()
    return None


def scene_mgrs_tile(item: Any) -> str | None:
    """Return the normalized MGRS tile, if present."""
    properties = _item_as_dict(item).get("properties", {}) or {}
    for key in (
        "s2:mgrs_tile",
        "s2:mgrs_tile_id",
        "mgrs:tile",
        "mgrs_tile",
    ):
        value = _normalize_text(properties.get(key))
        if value is not None:
            return value.upper()
    return None


def scene_dedup_key(item: Any) -> tuple[str, str, str] | None:
    """Return a confident duplicate key, or ``None`` when metadata is missing.

    A duplicate requires all three of: sensing datetime, platform and MGRS
    tile. If any is missing or the datetime is not a real timestamp, the scene
    is retained rather than guessed to be a duplicate.
    """
    sensing_datetime = normalized_sensing_datetime(item)
    platform = scene_platform(item)
    mgrs_tile = scene_mgrs_tile(item)
    if sensing_datetime is None or platform is None or mgrs_tile is None:
        return None
    return (sensing_datetime, platform, mgrs_tile)


def _numeric_version_tuple(value: Any) -> tuple[int, ...] | None:
    if value is None:
        return None
    numbers = re.findall(r"\d+", str(value))
    if not numbers:
        return None
    return tuple(int(number) for number in numbers)


def processing_version_rank(item: Any) -> tuple[int, ...] | None:
    """Return a comparable processing baseline/version rank, if reliable."""
    properties = _item_as_dict(item).get("properties", {}) or {}
    for key in (
        "s2:processing_baseline",
        "processing:version",
        "s2:processing_version",
    ):
        rank = _numeric_version_tuple(properties.get(key))
        if rank is not None:
            return rank
    # Sentinel-2 product URIs contain the baseline as e.g. ``_N0500_``.
    for key in ("s2:product_uri", "product_uri"):
        uri = _normalize_text(properties.get(key))
        if uri is None:
            continue
        match = re.search(r"_N(\d{2})(\d{2})_", uri)
        if match:
            return (int(match.group(1)), int(match.group(2)))
    return None


def scene_sort_key(item: Any) -> tuple[str, str, str, str]:
    """Deterministic ordering for retained and candidate scenes."""
    return (
        normalized_sensing_datetime(item) or scene_datetime(item) or "",
        scene_platform(item) or "",
        scene_mgrs_tile(item) or "",
        _scene_id(item),
    )


def _select_preferred_index(candidates: Sequence[Any]) -> int:
    """Choose one duplicate deterministically.

    Preference order:
    1. when *every* candidate has a parseable processing baseline/version,
       keep the highest one;
    2. otherwise (including when versions are equal or any value is missing)
       use the lexicographically smallest scene ID, then the full item
       fingerprint as a final tie-breaker.

    Requiring every candidate to expose a version avoids guessing that a
    scene with missing processing metadata is older than one with metadata.
    """
    ranks = [processing_version_rank(item) for item in candidates]
    if all(rank is not None for rank in ranks):
        best_rank = max(rank for rank in ranks if rank is not None)
        finalists = [
            index for index, rank in enumerate(ranks) if rank == best_rank
        ]
    else:
        finalists = list(range(len(candidates)))

    return min(
        finalists,
        key=lambda index: (
            _scene_id(candidates[index]),
            _scene_fingerprint(candidates[index]),
        ),
    )


def deduplicate_scenes(
    items: Iterable[Any],
) -> tuple[list[Any], list[dict[str, Any]]]:
    """Remove confident duplicate acquisitions and return provenance.

    Scenes are grouped only when sensing datetime, platform and MGRS tile all
    match exactly. Scenes with missing/insufficient metadata are always
    retained. Within a group the highest processing baseline/version wins when
    every candidate exposes a parseable value; otherwise ties use the scene ID
    (then a stable item fingerprint) so the result is independent of input
    order.

    Returns ``(retained_items, discarded_records)``. Retained items and
    discarded records are both sorted deterministically.
    """
    item_list = list(items)
    groups: dict[tuple[str, str, str], list[Any]] = {}
    retained: list[Any] = []

    for item in item_list:
        key = scene_dedup_key(item)
        if key is None:
            retained.append(item)
        else:
            groups.setdefault(key, []).append(item)

    discarded: list[dict[str, Any]] = []
    for key in sorted(groups):
        group = groups[key]
        if len(group) == 1:
            retained.append(group[0])
            continue

        best_index = _select_preferred_index(group)
        best = group[best_index]
        best_id = _scene_id(best)
        best_properties = _item_as_dict(best).get("properties", {}) or {}
        retained.append(best)

        for index, item in enumerate(group):
            if index == best_index:
                continue
            properties = _item_as_dict(item).get("properties", {}) or {}
            rank = processing_version_rank(item)
            discarded.append(
                {
                    "id": _scene_id(item),
                    "reason": "duplicate_acquisition",
                    "duplicate_of": best_id,
                    "acquisition_key": {
                        "datetime": key[0],
                        "platform": key[1],
                        "mgrs_tile": key[2],
                    },
                    "processing_baseline": properties.get(
                        "s2:processing_baseline"
                    ),
                    "processing_version_rank": (
                        list(rank) if rank is not None else None
                    ),
                    "retained_processing_baseline": best_properties.get(
                        "s2:processing_baseline"
                    ),
                }
            )

    retained.sort(key=scene_sort_key)
    discarded.sort(
        key=lambda record: (
            str(record.get("id", "")),
            str(record.get("reason", "")),
            str(record.get("duplicate_of", "")),
        )
    )
    return retained, discarded


# ---------------------------------------------------------------------------
# SCL mask, WorldCover remap, nodata and statistics
# ---------------------------------------------------------------------------

def build_scl_valid_mask(scl: Any) -> np.ndarray:
    """Return a boolean mask that is ``True`` only for SCL classes 4, 5 and 6.

    Class 7 (unclassified) and all cloud/quality classes are masked, matching
    the same ``SCL_VALID_CLASSES`` definition used by the composite loader.
    """
    array = np.asarray(scl)
    return np.isin(array, np.asarray(SCL_VALID_CLASSES))


def apply_scene_offset(
    dn: Any,
    offset_dn: int,
    valid_mask: Any | None = None,
) -> np.ndarray:
    """Apply the per-scene offset and convert DN to stored reflectance units.

    Returns float32 values where valid pixels are clipped to ``[1, 65535]``
    and invalid pixels are ``NaN``. The stored raster layer later casts valid
    values to uint16, so 0 remains reserved exclusively for nodata.
    """
    array = np.asarray(dn, dtype=np.float32)
    corrected = array - float(offset_dn)
    corrected = np.clip(corrected, 1.0, float(MAX_DN_AFTER_OFFSET))
    if valid_mask is not None:
        mask = np.asarray(valid_mask, dtype=bool)
        if mask.shape != corrected.shape:
            raise DataPipelineError(
                "SCL mask shape %s does not match scene shape %s."
                % (mask.shape, corrected.shape)
            )
        corrected = np.where(mask, corrected, np.nan)
    return corrected.astype(np.float32)


def finalize_composite(median_values: Any, observation_counts: Any) -> np.ndarray:
    """Convert median reflectance and observation counts into the stored layer.

    ``observation_counts == 0`` always produces nodata 0. Every observed pixel
    is clipped to a minimum of 1 so that 0 only ever means "no data".
    """
    median_array = np.asarray(median_values, dtype=np.float64)
    counts = np.asarray(observation_counts)

    if counts.shape == median_array.shape:
        valid = counts > 0
    elif counts.shape == median_array.shape[-2:]:
        valid = np.broadcast_to(counts > 0, median_array.shape)
    else:
        raise DataPipelineError(
            "Observation-count shape %s is incompatible with reflectance "
            "shape %s." % (counts.shape, median_array.shape)
        )

    cleaned = np.clip(
        np.rint(np.nan_to_num(median_array, nan=0.0, posinf=0.0, neginf=0.0)),
        1.0,
        float(MAX_DN_AFTER_OFFSET),
    )
    output = np.zeros(median_array.shape, dtype=np.uint16)
    output[valid] = cleaned[valid].astype(np.uint16)
    return output


def cap_observation_counts(counts: Any) -> np.ndarray:
    """Clamp observation counts to uint8 ``[0, 255]``."""
    array = np.asarray(counts)
    clipped = np.clip(array, 0, 255)
    return clipped.astype(np.uint8)


def remap_worldcover(worldcover: Any) -> np.ndarray:
    """Remap ESA WorldCover codes to GeoSpectra classes.

    Mapped: 80->0 Water, 50->1 Urban, 10->2 Forest, 40->3 Agriculture,
    60->4 Bare/Barren. Everything else (including nodata 0, shrubland,
    grassland, snow/ice, wetland, mangroves and moss/lichen) becomes 255
    (Ignore). Unmapped classes are deliberately not merged into another class.
    """
    source = np.asarray(worldcover)
    output = np.full(source.shape, IGNORE_CLASS, dtype=np.uint8)
    for worldcover_code, geospectra_code in WORLDCOVER_TO_GEOSPECTRA.items():
        output[source == worldcover_code] = geospectra_code
    return output


def compute_class_statistics(labels: Any) -> dict[str, Any]:
    """Compute per-class pixel counts and percentages over labelled pixels.

    Percentages exclude Ignore (255), i.e. they sum to 100 over pixels that
    carry a real GeoSpectra class.
    """
    array = np.asarray(labels)
    total_pixels = int(array.size)
    ignored = int(np.count_nonzero(array == IGNORE_CLASS))
    labelled = total_pixels - ignored

    counts: dict[int, int] = {}
    percentages: dict[int, float] = {}
    for class_id in sorted(GEOSPECTRA_CLASSES):
        count = int(np.count_nonzero(array == class_id))
        counts[class_id] = count
        percentages[class_id] = (
            (100.0 * count / labelled) if labelled > 0 else 0.0
        )

    return {
        "counts": counts,
        "percentages": percentages,
        "labelled_pixel_count": labelled,
        "ignored_pixel_count": ignored,
        "total_pixel_count": total_pixels,
    }


def classes_below_threshold(
    statistics: Mapping[str, Any],
    threshold_percent: float = LOW_CLASS_WARNING_PERCENT,
) -> list[int]:
    """Return class ids whose percentage of labelled pixels is under a limit."""
    percentages = statistics.get("percentages", {})
    return [
        class_id
        for class_id in sorted(GEOSPECTRA_CLASSES)
        if float(percentages.get(class_id, 0.0)) < float(threshold_percent)
    ]


def compute_nobs_statistics(nobs: Any) -> dict[str, Any]:
    """Summarise an observation-count raster.

    ``nobs == 0`` means the pixel was never validly observed. It must not be
    interpreted as "no change" by downstream code.
    """
    array = np.asarray(nobs)
    total = int(array.size)
    zero_count = int(np.count_nonzero(array == 0))
    return {
        "min": int(array.min()) if total else 0,
        "max": int(array.max()) if total else 0,
        "mean": float(array.mean()) if total else 0.0,
        "zero_count": zero_count,
        "zero_percent": (100.0 * zero_count / total) if total else 0.0,
        "total_pixels": total,
    }


def _extract_year(value: Any) -> int | None:
    if value is None:
        return None
    match = re.search(r"(19|20)\d{2}", str(value))
    return int(match.group(0)) if match else None


def worldcover_item_year(item: Any) -> int | None:
    """Best-effort extraction of the WorldCover year from a STAC item."""
    data = _item_as_dict(item)
    properties = data.get("properties", {}) or {}
    for key in (
        "esa_worldcover:year",
        "esa-worldcover:year",
        "worldcover:year",
    ):
        if key in properties:
            year = _extract_year(properties[key])
            if year is not None:
                return year
    for key in ("datetime", "start_datetime"):
        year = _extract_year(properties.get(key))
        if year is not None:
            return year
    year = _extract_year(data.get("id"))
    if year is not None:
        return year
    # Last resort: some WorldCover items carry the year only in asset URLs.
    for asset in (data.get("assets", {}) or {}).values():
        if isinstance(asset, Mapping):
            year = _extract_year(asset.get("href"))
            if year is not None:
                return year
    return None


def filter_worldcover_items(items: Iterable[Any], year: int) -> list[Any]:
    """Keep WorldCover items that belong to the requested year."""
    year_int = int(year)
    return [item for item in items if worldcover_item_year(item) == year_int]


# ---------------------------------------------------------------------------
# Output paths, manifest and atomic writing
# ---------------------------------------------------------------------------

def output_paths(output_root: str | os.PathLike[str], aoi_name: str) -> dict[str, Path]:
    """Return the five output paths for an AOI."""
    directory = Path(output_root) / aoi_name
    return {
        key: directory / filename for key, filename in OUTPUT_FILENAMES.items()
    }


def check_existing_outputs(
    paths: Mapping[str, Path],
    overwrite: bool = False,
) -> None:
    """Refuse to overwrite existing outputs unless ``overwrite`` is true."""
    existing = [str(path) for path in paths.values() if path.exists()]
    if existing and not overwrite:
        raise DataPipelineError(
            "Refusing to overwrite existing output for this AOI:\n  %s\n"
            "Use --overwrite to replace it." % ("\n  ".join(existing),)
        )


def _atomic_write(path: Path, writer: Any) -> None:
    """Write to ``<name>.tmp`` and rename only after a successful write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    if temporary.exists():
        temporary.unlink()
    try:
        writer(temporary)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    def writer(temporary: Path) -> None:
        temporary.write_text(
            json.dumps(payload, indent=2, ensure_ascii=True, default=str),
            encoding="utf-8",
        )

    _atomic_write(path, writer)


def build_raster_profile(
    grid: OutputGrid,
    count: int,
    dtype: str,
    nodata: int | None,
    predictor: int = 1,
) -> dict[str, Any]:
    """Build a tiled, compressed GeoTIFF profile for an output raster."""
    profile: dict[str, Any] = {
        "driver": "GTiff",
        "height": grid.height,
        "width": grid.width,
        "count": int(count),
        "dtype": dtype,
        "crs": grid.crs,
        "transform": grid.transform,
        "compress": "deflate",
        "predictor": int(predictor),
        "BIGTIFF": "IF_SAFER",
    }
    if nodata is not None:
        profile["nodata"] = int(nodata)
    # GeoTIFF tile blocks must be multiples of 16 and cannot exceed the image.
    if grid.width >= 256 and grid.height >= 256:
        profile["tiled"] = True
        profile["blockxsize"] = 256
        profile["blockysize"] = 256
    else:
        profile["tiled"] = False
    return profile


def write_raster_atomic(
    path: Path,
    array: Any,
    profile: Mapping[str, Any],
    descriptions: Sequence[str],
) -> None:
    data = np.asarray(array)
    expected = (int(profile["count"]), int(profile["height"]), int(profile["width"]))
    if int(profile["count"]) == 1 and data.shape == expected[1:]:
        data = data[np.newaxis, ...]
    if data.shape != expected:
        raise DataPipelineError(
            "Refusing to write %s: array shape %s does not match profile %s."
            % (path.name, data.shape, expected)
        )

    def writer(temporary: Path) -> None:
        with rasterio.open(temporary, "w", **dict(profile)) as destination:
            destination.write(data)
            destination.descriptions = tuple(descriptions)

    _atomic_write(path, writer)


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_manifest(
    *,
    aoi_name: str,
    bbox: Sequence[float],
    start: date,
    end: date,
    label_year: int,
    cloud_cover: float,
    scene_records: Sequence[Mapping[str, Any]],
    worldcover_item_ids: Sequence[str],
    grid: OutputGrid,
    class_statistics: Mapping[str, Any],
    nobs_statistics: Mapping[str, Any],
    scene_provenance: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the complete manifest dictionary.

    ``scene_provenance`` is optional so existing callers remain valid. When
    supplied it should be the result of
    :func:`search_sentinel2_scenes_with_provenance`.
    """
    provenance = dict(scene_provenance or {})
    retained_ids = provenance.get("retained_scene_ids")
    if retained_ids is None:
        retained_ids = [
            record.get("id")
            for record in scene_records
            if record.get("id") is not None
        ]
    discarded_scenes = list(provenance.get("discarded_scenes") or [])
    duplicate_discarded = provenance.get("duplicate_discarded_count")
    if duplicate_discarded is None:
        duplicate_discarded = sum(
            1
            for record in discarded_scenes
            if record.get("reason") == "duplicate_acquisition"
        )

    class_mapping = {
        str(class_id): {
            "name": name,
            "worldcover_code": next(
                (
                    code
                    for code, mapped in WORLDCOVER_TO_GEOSPECTRA.items()
                    if mapped == class_id
                ),
                None,
            ),
        }
        for class_id, name in GEOSPECTRA_CLASSES.items()
    }
    return {
        "script": {
            "name": "src.data.download_data",
            "version": SCRIPT_VERSION,
        },
        "generated_utc": _utc_timestamp(),
        "aoi": {
            "name": aoi_name,
            "bbox_wgs84": [float(v) for v in bbox],
            "bbox_crs": "EPSG:4326",
        },
        "date_range": {
            "start": start.isoformat(),
            "end": end.isoformat(),
        },
        "worldcover_year": int(label_year),
        "sources": {
            "stac_api": STAC_API_URL,
            "collections": {
                "imagery": S2_COLLECTION,
                "labels": WORLDCOVER_COLLECTION,
            },
            "max_scene_cloud_cover_percent": float(cloud_cover),
            "scene_count": len(scene_records),
            "scenes_discovered": int(
                provenance.get("discovered_count", len(scene_records))
            ),
            "scenes_after_cloud_filter": int(
                provenance.get("after_cloud_filter_count", len(scene_records))
            ),
            "duplicate_scenes_discarded": int(duplicate_discarded),
            "unique_scenes_retained": int(
                provenance.get("retained_count", len(scene_records))
            ),
            "retained_scene_ids": list(retained_ids),
            "discarded_scene_ids": [
                str(record.get("id", "")) for record in discarded_scenes
            ],
            "discarded_scenes": discarded_scenes,
            "deduplication": {
                "method": (
                    "Group by exact sensing datetime, platform and MGRS tile. "
                    "Scenes with missing or insufficient metadata are "
                    "retained. Prefer the highest processing "
                    "baseline/version only when every duplicate candidate "
                    "exposes one; otherwise tie-break on scene ID."
                ),
                "calendar_date_alone_used": False,
            },
            "worldcover_item_ids": list(worldcover_item_ids),
        },
        "scenes": list(scene_records),
        "offset_handling": {
            "applied_per_scene_before_compositing": True,
            "formula": "stored_reflectance_x10000 = DN - boa_offset_dn",
            "metadata_preference": (
                "raster:bands scale/offset on reflective assets, then "
                "s2:processing_baseline fallback (>= 04.00 -> 1000 DN)"
            ),
            "note": (
                "Scenes are loaded and corrected one at a time; solar-day "
                "grouping is never used to combine scenes with different "
                "offsets."
            ),
        },
        "output_grid": {
            "crs": grid.crs,
            "resolution_m": float(grid.resolution),
            "width": int(grid.width),
            "height": int(grid.height),
            "transform": grid.transform_list(),
            "bounds": [float(v) for v in grid.bounds],
        },
        "bands": {
            "order": list(FULL_BANDS),
            "count": len(FULL_BANDS),
            "unet_bands": list(UNET_BANDS),
            "unet_band_indices_1based": list(UNET_BAND_INDICES_1BASED),
            "stored_dtype": "uint16",
            "scaling": "surface_reflectance_x_10000",
            "scaling_note": (
                "Stored values are reflectance x 10000 (1000 = 0.10). "
                "Downstream code must NOT divide by 10000 a second time."
            ),
            "band10_note": "B10 is not present in Sentinel-2 L2A.",
        },
        "resampling": {
            "reflective_bands": "bilinear (20 m and 60 m bands to 10 m)",
            "scl": "nearest",
            "worldcover": "nearest",
        },
        "cloud_mask": {
            "method": "SCL",
            "rule": SCL_MASK_RULE,
            "valid_classes": list(SCL_VALID_CLASSES),
            "valid_class_names": {
                str(code): SCL_CLASS_NAMES[code] for code in SCL_VALID_CLASSES
            },
            "masked_classes": list(SCL_MASKED_CLASSES),
            "masked_class_names": {
                str(code): SCL_CLASS_NAMES[code] for code in SCL_MASKED_CLASSES
            },
        },
        "labels": {
            "stored_dtype": "uint8",
            "nodata": IGNORE_CLASS,
            "class_mapping": class_mapping,
            "legend": {
                str(class_id): name
                for class_id, name in GEOSPECTRA_CLASSES.items()
            },
            "ignore_class": {
                "id": IGNORE_CLASS,
                "name": "Ignore",
            },
            "ignored_worldcover_codes": {
                str(code): name
                for code, name in WORLDCOVER_IGNORED_CODES.items()
            },
            "ignored_classes_note": (
                "WorldCover shrubland, grassland, snow/ice, wetland, "
                "mangroves, moss/lichen and nodata are deliberately ignored "
                "(255) and are not merged into another class."
            ),
            "pixel_counts": {
                str(k): int(v) for k, v in class_statistics["counts"].items()
            },
            "pixel_percentages": {
                str(k): float(v)
                for k, v in class_statistics["percentages"].items()
            },
            "labelled_pixel_count": int(
                class_statistics["labelled_pixel_count"]
            ),
            "ignored_pixel_count": int(
                class_statistics["ignored_pixel_count"]
            ),
            "total_pixel_count": int(class_statistics["total_pixel_count"]),
        },
        "observations": {
            "nodata_semantics": (
                "nobs == 0 means UNOBSERVED. It must never be interpreted "
                "as 'no change' downstream."
            ),
            "file_nodata": None,
            "stats": {
                "min": int(nobs_statistics["min"]),
                "max": int(nobs_statistics["max"]),
                "mean": float(nobs_statistics["mean"]),
                "zero_count": int(nobs_statistics["zero_count"]),
                "zero_percent": float(nobs_statistics["zero_percent"]),
                "total_pixels": int(nobs_statistics["total_pixels"]),
            },
        },
        "nodata": {
            "s2_composite": STORED_NODATA,
            "worldcover_gs": IGNORE_CLASS,
            "s2_nobs": None,
        },
    }


# ---------------------------------------------------------------------------
# QA overview figure
# ---------------------------------------------------------------------------

CLASS_COLORS: tuple[str, ...] = (
    "#1f77b4",  # Water
    "#d62728",  # Urban
    "#2ca02c",  # Forest
    "#ff7f0e",  # Agriculture
    "#8c564b",  # Bare/Barren
)


def create_qa_overview(
    composite: Any,
    labels: Any,
    nobs: Any,
    class_statistics: Mapping[str, Any],
    path: Path,
) -> None:
    """Create one four-panel QA figure. Downsampling is for plotting only."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.colors import BoundaryNorm, ListedColormap
    except ImportError as exc:  # pragma: no cover - matplotlib is installed
        raise DataPipelineError(
            "matplotlib is required for the QA overview figure: %s" % (exc,)
        ) from exc

    composite = np.asarray(composite)
    labels = np.asarray(labels)
    nobs = np.asarray(nobs)
    if composite.ndim != 3 or composite.shape[0] != len(FULL_BANDS):
        raise DataPipelineError(
            "QA overview expected a 12-band composite, got %s."
            % (composite.shape,)
        )

    height, width = labels.shape
    step = max(1, int(math.ceil(max(height, width) / 1200.0)))

    rgb_bands = [
        FULL_BANDS.index("B04"),
        FULL_BANDS.index("B03"),
        FULL_BANDS.index("B02"),
    ]
    rgb = composite[rgb_bands].astype(np.float32)
    valid_rgb = np.any(rgb > 0, axis=0)
    rgb_display = np.zeros((height, width, 3), dtype=np.float32)
    for index in range(3):
        values = rgb[index][valid_rgb]
        if values.size:
            low, high = np.percentile(values, [2.0, 98.0])
        else:
            low, high = 0.0, 1.0
        if high <= low:
            high = low + 1.0
        stretched = np.clip((rgb[index] - low) / (high - low), 0.0, 1.0)
        stretched[~valid_rgb] = 0.0
        rgb_display[:, :, index] = stretched

    class_colormap = ListedColormap(CLASS_COLORS)
    class_norm = BoundaryNorm(
        np.arange(-0.5, len(CLASS_COLORS) + 0.5, 1.0), len(CLASS_COLORS)
    )
    masked_labels = np.ma.masked_where(labels == IGNORE_CLASS, labels)

    fig, axes = plt.subplots(2, 2, figsize=(15, 12))

    axes[0, 0].imshow(
        rgb_display[::step, ::step],
        interpolation="nearest",
    )
    axes[0, 0].set_title("RGB composite (B04, B03, B02; 2-98% stretch)")
    axes[0, 0].set_xlabel("Column (downsampled for display)")
    axes[0, 0].set_ylabel("Row (downsampled for display)")

    class_image = axes[0, 1].imshow(
        masked_labels[::step, ::step],
        cmap=class_colormap,
        norm=class_norm,
        interpolation="nearest",
    )
    axes[0, 1].set_title("GeoSpectra class map (Ignore 255 transparent)")
    axes[0, 1].set_xlabel("Column (downsampled for display)")
    axes[0, 1].set_ylabel("Row (downsampled for display)")
    colorbar = fig.colorbar(
        class_image,
        ax=axes[0, 1],
        ticks=list(GEOSPECTRA_CLASSES),
        fraction=0.046,
        pad=0.04,
    )
    colorbar.ax.set_yticklabels(
        [GEOSPECTRA_CLASSES[i] for i in sorted(GEOSPECTRA_CLASSES)]
    )
    colorbar.set_label("Class id / name")

    nobs_image = axes[1, 0].imshow(
        nobs[::step, ::step],
        cmap="viridis",
        vmin=0,
        vmax=max(1, int(nobs.max())),
        interpolation="nearest",
    )
    axes[1, 0].set_title("Valid observation count (0 = unobserved)")
    axes[1, 0].set_xlabel("Column (downsampled for display)")
    axes[1, 0].set_ylabel("Row (downsampled for display)")
    nobs_bar = fig.colorbar(
        nobs_image, ax=axes[1, 0], fraction=0.046, pad=0.04
    )
    nobs_bar.set_label("Valid observations")

    class_ids = sorted(GEOSPECTRA_CLASSES)
    percentages = [
        float(class_statistics["percentages"].get(class_id, 0.0))
        for class_id in class_ids
    ]
    class_names = [GEOSPECTRA_CLASSES[class_id] for class_id in class_ids]
    bars = axes[1, 1].bar(
        class_names,
        percentages,
        color=[CLASS_COLORS[i] for i in class_ids],
    )
    axes[1, 1].set_title("Class distribution (percent of labelled pixels)")
    axes[1, 1].set_xlabel("GeoSpectra class")
    axes[1, 1].set_ylabel("Percent of labelled pixels")
    axes[1, 1].tick_params(axis="x", rotation=20)
    for bar, class_id in zip(bars, class_ids):
        count = int(class_statistics["counts"].get(class_id, 0))
        axes[1, 1].annotate(
            "%d px" % count,
            xy=(bar.get_x() + bar.get_width() / 2.0, bar.get_height()),
            xytext=(0, 3),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=8,
        )

    fig.suptitle(
        "GeoSpectra data acquisition QA overview\n"
        "Reflectance stored as uint16 x 10000; Ignore class 255 excluded "
        "from percentages",
        fontsize=12,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.96))

    def writer(temporary: Path) -> None:
        fig.savefig(temporary, format="png", dpi=150, bbox_inches="tight")

    try:
        _atomic_write(path, writer)
    finally:
        plt.close(fig)


# ---------------------------------------------------------------------------
# Console reporting
# ---------------------------------------------------------------------------

def print_class_report(statistics: Mapping[str, Any]) -> list[int]:
    """Print per-class counts/percentages and return classes under 1%."""
    print("Label class distribution (percentages exclude Ignore 255):")
    for class_id in sorted(GEOSPECTRA_CLASSES):
        count = int(statistics["counts"].get(class_id, 0))
        percentage = float(statistics["percentages"].get(class_id, 0.0))
        print(
            "  %d %-14s %10d px  %6.2f%%"
            % (class_id, GEOSPECTRA_CLASSES[class_id], count, percentage)
        )
    print(
        "  labelled pixels: %d | ignored (255): %d | total: %d"
        % (
            int(statistics["labelled_pixel_count"]),
            int(statistics["ignored_pixel_count"]),
            int(statistics["total_pixel_count"]),
        )
    )
    low_classes = classes_below_threshold(statistics)
    if low_classes:
        names = ", ".join(
            "%s (%d)" % (GEOSPECTRA_CLASSES[c], c) for c in low_classes
        )
        print(
            "WARNING: classes below %.1f%% of labelled pixels: %s"
            % (LOW_CLASS_WARNING_PERCENT, names)
        )
    return low_classes


def print_nobs_report(statistics: Mapping[str, Any]) -> None:
    print(
        "Observation counts: min=%d max=%d mean=%.3f | zero=%d (%.2f%%)"
        % (
            int(statistics["min"]),
            int(statistics["max"]),
            float(statistics["mean"]),
            int(statistics["zero_count"]),
            float(statistics["zero_percent"]),
        )
    )
    if float(statistics["zero_percent"]) > ZERO_OBSERVATION_WARNING_PERCENT:
        print(
            "WARNING: %.2f%% of pixels have zero valid observations. These "
            "pixels are UNOBSERVED and must not be treated as 'no change'."
            % (float(statistics["zero_percent"]),)
        )


def print_plan(
    args: argparse.Namespace,
    bbox: Sequence[float],
    grid: OutputGrid,
    epsg: int,
    paths: Mapping[str, Path],
) -> None:
    west, south, east, north = bbox
    print("GeoSpectra data acquisition plan (dry run)")
    print("  AOI name: %s" % (args.name,))
    print(
        "  BBox EPSG:4326: west=%s south=%s east=%s north=%s"
        % (west, south, east, north)
    )
    print(
        "  Date range: %s to %s"
        % (args.start.isoformat(), args.end.isoformat())
    )
    print("  WorldCover year: %d" % (args.label_year,))
    print("  STAC API: %s" % (STAC_API_URL,))
    print(
        "  Search collections: %s, %s"
        % (S2_COLLECTION, WORLDCOVER_COLLECTION)
    )
    print(
        "  Scene filter: eo:cloud_cover <= %.1f%%"
        % (float(args.cloud_cover),)
    )
    print(
        "  Output CRS: %s (UTM zone from AOI centre); resolution: %d m"
        % (grid.crs, RESOLUTION_M)
    )
    print("  Output grid: %d x %d pixels" % (grid.width, grid.height))
    print("  Bands (%d, TerraMind S2L2A order): %s" % (len(FULL_BANDS), ", ".join(FULL_BANDS)))
    print(
        "  Resampling: reflective bands bilinear; SCL nearest; "
        "WorldCover nearest"
    )
    print("  U-Net subset: %s (1-based indices %s)"
          % (", ".join(UNET_BANDS), list(UNET_BAND_INDICES_1BASED)))
    print("  Planned outputs:")
    for key in ("composite", "labels", "nobs", "manifest", "qa"):
        print("    %s: %s" % (key, paths[key]))
    print("  No network requests were made (dry run).")


# ---------------------------------------------------------------------------
# Acquisition (heavy dependencies imported lazily)
# ---------------------------------------------------------------------------

def _single_time(data: Any) -> Any:
    if "time" in data.dims:
        return data.isel(time=0, drop=True)
    return data


def search_sentinel2_scenes_with_provenance(
    catalog: Any,
    bbox: Sequence[float],
    start: date,
    end: date,
    cloud_cover: float,
) -> dict[str, Any]:
    """Search, cloud-filter and deduplicate scenes, returning provenance.

    The returned ``items`` are the unique retained scenes. Counts and the
    discarded-scene records are suitable for direct inclusion in the manifest.
    """
    search = catalog.search(
        collections=[S2_COLLECTION],
        bbox=[float(v) for v in bbox],
        datetime="%sT00:00:00Z/%sT23:59:59Z"
        % (start.isoformat(), end.isoformat()),
        query={"eo:cloud_cover": {"lte": float(cloud_cover)}},
    )
    discovered = list(search.items())

    after_cloud: list[Any] = []
    discarded: list[dict[str, Any]] = []
    for item in discovered:
        cover = scene_cloud_cover(item)
        if cover is None or cover <= float(cloud_cover):
            after_cloud.append(item)
        else:
            discarded.append(
                {
                    "id": _scene_id(item),
                    "reason": "cloud_cover_exceeded",
                    "eo:cloud_cover": cover,
                    "max_scene_cloud_cover_percent": float(cloud_cover),
                }
            )

    if not after_cloud:
        raise DataPipelineError(
            "No Sentinel-2 scenes passed the filters (bbox=%s, dates=%s..%s, "
            "cloud_cover<=%.1f%%). Discovered %d scene(s)."
            % (
                list(bbox),
                start.isoformat(),
                end.isoformat(),
                float(cloud_cover),
                len(discovered),
            )
        )

    retained, duplicate_discards = deduplicate_scenes(after_cloud)
    discarded.extend(duplicate_discards)
    discarded.sort(
        key=lambda record: (
            str(record.get("id", "")),
            str(record.get("reason", "")),
            str(record.get("duplicate_of", "")),
        )
    )
    retained_ids = [_scene_id(item) for item in retained]
    return {
        "items": retained,
        "discovered_count": len(discovered),
        "after_cloud_filter_count": len(after_cloud),
        "duplicate_discarded_count": len(duplicate_discards),
        "retained_count": len(retained),
        "retained_scene_ids": retained_ids,
        "discarded_scenes": discarded,
    }


def search_sentinel2_scenes(
    catalog: Any,
    bbox: Sequence[float],
    start: date,
    end: date,
    cloud_cover: float,
) -> list[Any]:
    """Search Sentinel-2 L2A, filter cloud cover and remove duplicates."""
    result = search_sentinel2_scenes_with_provenance(
        catalog, bbox, start, end, cloud_cover
    )
    return list(result["items"])


def load_sentinel2_composite(
    items: Sequence[Any],
    grid: OutputGrid,
    planetary_computer_module: Any,
) -> tuple[np.ndarray, np.ndarray]:
    """Load, offset-correct, cloud-mask and median-composite Sentinel-2.

    Scenes are loaded one at a time so a solar-day grouping can never mix
    scenes that need different BOA offsets.
    """
    try:
        import odc.stac
        import xarray as xr
        from odc.geo.geobox import GeoBox
    except ImportError as exc:
        raise DataPipelineError(
            "Acquisition requires odc-stac and xarray. Install "
            "requirements-data.txt first. (%s)" % (exc,)
        ) from exc

    geobox = GeoBox(
        (grid.height, grid.width), grid.transform, grid.crs
    )
    resampling = {band: "bilinear" for band in FULL_BANDS}
    resampling["SCL"] = "nearest"
    chunks = {"x": DASK_CHUNK_SIZE, "y": DASK_CHUNK_SIZE}

    scene_datasets = []
    valid_masks = []
    expected_grid = grid_signature(
        grid.crs, grid.transform, grid.width, grid.height
    )

    for position, item in enumerate(items, start=1):
        item_id = str(getattr(item, "id", "scene_%d" % position))
        offset_dn, offset_method = select_boa_offset(item)
        signed = planetary_computer_module.sign(item)
        dataset = odc.stac.load(
            [signed],
            bands=list(FULL_BANDS) + ["SCL"],
            geobox=geobox,
            resampling=resampling,
            chunks=chunks,
            fail_on_error=True,
        )
        if position == 1:
            assert_same_grid(
                expected_grid,
                dataset_grid_signature(dataset),
                "planned output grid",
                "loaded Sentinel-2 grid",
            )

        scl = _single_time(dataset["SCL"])
        valid = scl.isin(list(SCL_VALID_CLASSES))
        variables = {}
        for band in FULL_BANDS:
            band_data = _single_time(dataset[band]).astype("float32")
            corrected = (band_data - float(offset_dn)).clip(
                min=1.0, max=float(MAX_DN_AFTER_OFFSET)
            )
            variables[band] = corrected.where(valid)

        scene_datasets.append(xr.Dataset(variables))
        valid_masks.append(valid.astype("uint8"))
        print(
            "  Loaded scene %d/%d %s (offset %d DN; %s)"
            % (position, len(items), item_id, offset_dn, offset_method)
        )

    if not scene_datasets:
        raise DataPipelineError("No scenes were available for compositing.")

    stack = xr.concat(scene_datasets, dim="time")
    median = stack[list(FULL_BANDS)].median(dim="time", skipna=True)
    median_array = (
        median.to_array(dim="band").transpose("band", "y", "x").values
    )

    valid_stack = (
        xr.concat(valid_masks, dim="time")
        .astype("uint16")
        .sum(dim="time")
        .clip(min=0, max=255)
        .astype("uint8")
    )
    nobs_array = valid_stack.values

    composite = finalize_composite(median_array, nobs_array)
    if int(np.max(nobs_array)) == 0:
        raise DataPipelineError(
            "No valid observations remained after SCL cloud masking. "
            "Refusing to produce an all-nodata composite."
        )
    return composite, nobs_array


def _worldcover_asset_key(item: Any) -> str:
    assets = _item_as_dict(item).get("assets", {}) or {}
    for key in ("map", "classification", "data"):
        if key in assets:
            return key
    raise DataPipelineError(
        "Could not find a WorldCover class-map asset (expected one of "
        "'map', 'classification', 'data')."
    )


def load_worldcover_labels(
    items: Sequence[Any],
    grid: OutputGrid,
    planetary_computer_module: Any,
) -> tuple[np.ndarray, list[str]]:
    """Load WorldCover onto the exact Sentinel-2 grid and remap classes."""
    try:
        import odc.stac
    except ImportError as exc:
        raise DataPipelineError(
            "WorldCover loading requires odc-stac. Install "
            "requirements-data.txt first. (%s)" % (exc,)
        ) from exc

    if not items:
        raise DataPipelineError("No WorldCover items were selected.")
    asset_key = _worldcover_asset_key(items[0])
    signed = [planetary_computer_module.sign(item) for item in items]
    try:
        from odc.geo.geobox import GeoBox
    except ImportError as exc:
        raise DataPipelineError(
            "WorldCover loading requires odc-geo (installed with odc-stac). "
            "(%s)" % (exc,)
        ) from exc

    geobox = GeoBox((grid.height, grid.width), grid.transform, grid.crs)
    dataset = odc.stac.load(
        signed,
        bands=[asset_key],
        geobox=geobox,
        resampling="nearest",
        chunks={"x": DASK_CHUNK_SIZE, "y": DASK_CHUNK_SIZE},
        fail_on_error=False,
    )
    assert_same_grid(
        grid_signature(grid.crs, grid.transform, grid.width, grid.height),
        dataset_grid_signature(dataset),
        "planned output grid",
        "loaded WorldCover grid",
    )

    if asset_key not in dataset:
        raise DataPipelineError(
            "WorldCover load did not return the expected '%s' variable."
            % (asset_key,)
        )
    worldcover = dataset[asset_key]
    if "time" in worldcover.dims:
        if int(worldcover.sizes["time"]) > 1:
            worldcover = worldcover.max(dim="time", skipna=True)
        else:
            worldcover = worldcover.isel(time=0, drop=True)

    array = np.asarray(worldcover.values)
    if array.shape != (grid.height, grid.width):
        raise DataPipelineError(
            "WorldCover array shape %s does not match the output grid "
            "(%d, %d)." % (array.shape, grid.height, grid.width)
        )
    labels = remap_worldcover(array)
    item_ids = [str(getattr(item, "id", "")) for item in items]
    return labels, item_ids


def run_acquisition(
    args: argparse.Namespace,
    bbox: Sequence[float],
    grid: OutputGrid,
    paths: Mapping[str, Path],
    cloud_cover: float,
) -> None:
    """Run the real acquisition pipeline (network access required)."""
    try:
        import planetary_computer
        import pystac_client
    except ImportError as exc:
        raise DataPipelineError(
            "Acquisition requires pystac-client and planetary-computer. "
            "Install requirements-data.txt first. (%s)" % (exc,)
        ) from exc

    print("Opening STAC API: %s" % (STAC_API_URL,))
    catalog = pystac_client.Client.open(STAC_API_URL)

    search_result = search_sentinel2_scenes_with_provenance(
        catalog, bbox, args.start, args.end, cloud_cover
    )
    items = search_result["items"]
    print(
        "Scene selection: discovered=%d, after cloud filter=%d, "
        "duplicates discarded=%d, retained=%d"
        % (
            search_result["discovered_count"],
            search_result["after_cloud_filter_count"],
            search_result["duplicate_discarded_count"],
            search_result["retained_count"],
        )
    )
    print("Selected %d Sentinel-2 scene(s):" % (len(items),))
    scene_records = [build_scene_record(item) for item in items]
    for record in scene_records:
        print(
            "  %s | %s | cloud=%s | baseline=%s | offset=%d DN (%s)"
            % (
                record["id"],
                record["datetime"],
                record["eo:cloud_cover"],
                record["s2:processing_baseline"],
                record["boa_offset_dn"],
                record["offset_determination"],
            )
        )

    print("Building Sentinel-2 12-band median composite on %s ..." % (grid.crs,))
    composite, nobs = load_sentinel2_composite(items, grid, planetary_computer)

    print("Searching WorldCover %d ..." % (int(args.label_year),))
    worldcover_search = catalog.search(
        collections=[WORLDCOVER_COLLECTION],
        bbox=[float(v) for v in bbox],
    )
    worldcover_all = list(worldcover_search.items())
    worldcover_items = filter_worldcover_items(worldcover_all, args.label_year)
    worldcover_items.sort(
        key=lambda item: str(_item_as_dict(item).get("id", ""))
    )
    if not worldcover_items:
        years = sorted(
            {
                str(worldcover_item_year(item))
                for item in worldcover_all
            }
        )
        raise DataPipelineError(
            "No ESA WorldCover items found for year %d in this bbox. "
            "Available year tags: %s."
            % (int(args.label_year), ", ".join(years) or "none")
        )

    labels, worldcover_ids = load_worldcover_labels(
        worldcover_items, grid, planetary_computer
    )

    class_statistics = compute_class_statistics(labels)
    if int(class_statistics["labelled_pixel_count"]) == 0:
        raise DataPipelineError(
            "WorldCover produced no labelled pixels (all 255 / Ignore). "
            "Refusing to write a misleading label raster."
        )
    nobs_statistics = compute_nobs_statistics(nobs)

    print("Writing outputs atomically ...")
    write_raster_atomic(
        paths["composite"],
        composite,
        build_raster_profile(
            grid, len(FULL_BANDS), "uint16", STORED_NODATA, predictor=2
        ),
        FULL_BANDS,
    )
    write_raster_atomic(
        paths["labels"],
        labels,
        build_raster_profile(
            grid, 1, "uint8", IGNORE_CLASS, predictor=1
        ),
        ("geospectra_class",),
    )
    write_raster_atomic(
        paths["nobs"],
        nobs,
        build_raster_profile(grid, 1, "uint8", None, predictor=1),
        ("n_observations",),
    )

    create_qa_overview(
        composite, labels, nobs, class_statistics, paths["qa"]
    )

    manifest = build_manifest(
        aoi_name=args.name,
        bbox=bbox,
        start=args.start,
        end=args.end,
        label_year=args.label_year,
        cloud_cover=cloud_cover,
        scene_records=scene_records,
        worldcover_item_ids=worldcover_ids,
        grid=grid,
        class_statistics=class_statistics,
        nobs_statistics=nobs_statistics,
        scene_provenance={
            key: value
            for key, value in search_result.items()
            if key != "items"
        },
    )
    write_json_atomic(paths["manifest"], manifest)

    print("")
    print_class_report(class_statistics)
    print_nobs_report(nobs_statistics)
    print("Outputs written:")
    for key in ("composite", "labels", "nobs", "manifest", "qa"):
        print("  %s: %s" % (key, paths[key]))


# ---------------------------------------------------------------------------
# Command line interface
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.data.download_data",
        description=(
            "Download Sentinel-2 L2A and ESA WorldCover for one AOI and build "
            "a TerraMind-compatible 12-band uint16 composite plus labels."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--name",
        required=True,
        type=_aoi_name_arg,
        help="AOI identifier (letters, digits, underscore, hyphen only).",
    )
    parser.add_argument(
        "--bbox",
        required=True,
        nargs=4,
        type=float,
        metavar=("WEST", "SOUTH", "EAST", "NORTH"),
        help="Bounding box in EPSG:4326.",
    )
    parser.add_argument(
        "--start",
        required=True,
        type=parse_iso_date,
        help="Start date (YYYY-MM-DD, inclusive).",
    )
    parser.add_argument(
        "--end",
        required=True,
        type=parse_iso_date,
        help="End date (YYYY-MM-DD, inclusive).",
    )
    parser.add_argument(
        "--label-year",
        type=int,
        default=2021,
        help="ESA WorldCover year (2020 or 2021).",
    )
    parser.add_argument(
        "--output-root",
        default=str(Path("data") / "raw"),
        help="Root directory for AOI outputs.",
    )
    parser.add_argument(
        "--cloud-cover",
        type=float,
        default=CLOUD_COVER_DEFAULT,
        help="Maximum scene-level cloud cover in percent.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace existing outputs for this AOI.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate arguments and print the plan without network access.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        bbox = validate_bbox(args.bbox)
        validate_date_range(args.start, args.end)
        validate_label_year(args.label_year)
        cloud_cover = validate_cloud_cover(args.cloud_cover)
        name = validate_aoi_name(args.name)

        paths = output_paths(args.output_root, name)
        check_existing_outputs(paths, overwrite=bool(args.overwrite))

        centre_lon = (bbox[0] + bbox[2]) / 2.0
        centre_lat = (bbox[1] + bbox[3]) / 2.0
        epsg = utm_epsg_from_lonlat(centre_lon, centre_lat)
        grid = compute_output_grid(bbox, epsg)
    except DataPipelineError as exc:
        print("Error: %s" % (exc,), file=sys.stderr)
        return 2

    if args.dry_run:
        print_plan(args, bbox, grid, epsg, paths)
        return 0

    try:
        run_acquisition(args, bbox, grid, paths, cloud_cover)
    except DataPipelineError as exc:
        print("Error: %s" % (exc,), file=sys.stderr)
        return 2
    except Exception as exc:  # network/GDAL/dask failures
        print("Error: acquisition failed: %s" % (exc,), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

