"""Frozen Phase 1 schemas and validators.

Only the standard library, numpy-free pure logic, and the lightweight
configuration/hashing helpers are used at import time. Geometry libraries are
imported only by the modules that actually operate on geometries.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from .hashing import HASH_SPEC

VERDICT_STATES = ("on_track", "needs_field_verification", "likely_non_compliant")
PHASE_MODES = ("greening_trajectory", "canopy_closure")
SOURCE_STATUS = ("ok", "failed", "skipped")

PLOT_SCHEMA_VERSION = "1.0"
BOUNDARY_SCHEMA_VERSION = "1.0"
GRID_SCHEMA_VERSION = "1.0"
S2_INDEX_SCHEMA_VERSION = "1.0"
AUDIT_SCHEMA_VERSION = "1.0"
MANIFEST_SCHEMA_VERSION = "1.0"

PLOT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,63}$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SERIES_COLUMNS = (
    "plot_id",
    "scene_id",
    "datetime_utc",
    "date",
    "platform",
    "mgrs_tile",
    "region",
    "ndvi_mean",
    "ndvi_p10",
    "ndvi_p50",
    "ndvi_p90",
    "bsi_mean",
    "ndbi_mean",
    "valid_fraction",
    "n_valid_pixels",
    "n_region_pixels",
)

# Phase 2 Sentinel-1 series (additive; one row per scene and region). Orbit
# columns prevent mixing acquisitions from different geometries.
S1_SERIES_COLUMNS = (
    "plot_id",
    "scene_id",
    "datetime_utc",
    "date",
    "platform",
    "orbit_state",
    "relative_orbit",
    "region",
    "vh_mean_db",
    "vh_p50_db",
    "vv_mean_db",
    "vv_p50_db",
    "vhvv_mean_db",
    "valid_fraction",
    "n_valid_pixels",
    "n_region_pixels",
)

# Phase 2 per-season summary (additive; one row per season and region).
ANNUAL_SUMMARY_COLUMNS = (
    "plot_id",
    "season_year",
    "season_start",
    "season_end",
    "is_baseline",
    "complete",
    "phase_mode",
    "years_since_planting",
    "region",
    "ndvi_mean",
    "ndvi_p10",
    "ndvi_p50",
    "ndvi_p90",
    "bsi_mean",
    "ndbi_mean",
    "n_scenes_used",
    "median_nobs",
    "n_valid_pixels",
    "n_region_pixels",
    "rain_window_mm",
    "rain_window_anom_pct",
    "rain_prev_monsoon_mm",
    "rain_prev_monsoon_anom_pct",
)

# Phase 3 per-season inference table.  One row per complete post-planting
# season; ``rain_confounded`` is blank when the rainfall comparison is
# unavailable.
DID_COLUMNS = (
    "plot_id",
    "season_year",
    "years_since_planting",
    "phase_mode",
    "n_plot_pixels",
    "n_control_pixels",
    "n_plot_blocks",
    "n_control_blocks",
    "plot_change",
    "control_change",
    "did",
    "se",
    "ci_low",
    "ci_high",
    "p_boot_gt0",
    "bsi_did",
    "bsi_ci_low",
    "bsi_ci_high",
    "mde_80",
    "placebo_n_used",
    "placebo_p",
    "rain_anom_diff_pp",
    "rain_confounded",
)

# Phase 3 spatial placebo draws.  One row per accepted pseudo-plot and season.
PLACEBO_COLUMNS = (
    "pseudo_plot_id",
    "offset_row",
    "offset_col",
    "season_year",
    "did",
)

# Phase 4 descriptive cover-state mix.  The order is part of the CSV
# contract: dense, moderate, sparse, bare soil, built-up, other.
COVER_STATES = (
    "dense_vegetation",
    "moderate_vegetation",
    "sparse_vegetation",
    "bare_soil",
    "built_up",
    "other",
)
COVER_COLUMNS = (
    "plot_id",
    "season_year",
    "region",
    "n_pixels",
    "n_valid_pixels",
) + tuple("%s_fraction" % state for state in COVER_STATES)

BOUNDARY_REPORT_KEYS = (
    "plot_id",
    "source_format",
    "source_crs",
    "source_sha256",
    "n_input_features",
    "n_parts",
    "geometry_was_invalid",
    "repairs_applied",
    "utm_epsg",
    "area_ha",
    "area_ha_utm",
    "area_geodesic_vs_utm_diff_pct",
    "area_pixels_10m",
    "perimeter_m",
    "centroid_lonlat",
    "bbox_lonlat",
    "bbox_utm",
    "small_plot_flag",
    "small_plot_threshold_pixels",
    "pixel_statistics_supported",
    "reported_area_ha",
    "area_discrepancy_pct",
    "boundary_sha256",
    "hash_spec",
    "warnings",
)

AUDIT_RESULT_KEYS = (
    "schema_version",
    "plot",
    "boundary",
    "run",
    "data",
    "baseline",
    "trajectory",
    "control",
    "inference",
    "persistence",
    "encroachment",
    "verdict",
    "provenance",
    "limitations",
)

AUDIT_LIMITATIONS = [
    "Sentinel-2 at 10 m cannot resolve individual saplings; early-year output "
    "is a greening trajectory relative to baseline and control, not a forest "
    "classification.",
    "Decision support and triage evidence for auditors, not a replacement for "
    "field inspection.",
]


class SchemaError(ValueError):
    """User-facing schema validation error."""


def _strict_date(value: Any, name: str) -> date:
    if not isinstance(value, str) or not ISO_DATE_RE.match(value):
        raise SchemaError("%s must be a strict ISO date YYYY-MM-DD." % name)
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise SchemaError("%s is not a real calendar date." % name) from exc


@dataclass
class PlotInput:
    """Validated contents of a tracked ``plot.json`` input file."""

    schema_version: str
    plot_id: str
    name: str
    plantation_start_date: date
    audit_end_date: date
    boundary_path: Path | None = None
    boundary_path_raw: str | None = None
    boundary_geometry: dict[str, Any] | None = None
    reported_area_ha: float | None = None
    synthetic: bool = False
    source_note: str = ""
    expected_verdict: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    source_file: Path | None = None
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(
        cls,
        payload: Mapping[str, Any],
        *,
        base_dir: str | Path | None = None,
        source_file: str | Path | None = None,
    ) -> "PlotInput":
        if not isinstance(payload, Mapping):
            raise SchemaError("plot.json must contain one JSON object.")
        allowed = {
            "schema_version",
            "plot_id",
            "name",
            "boundary",
            "plantation_start_date",
            "audit_end_date",
            "reported_area_ha",
            "synthetic",
            "source_note",
            "expected_verdict",
            "metadata",
        }
        unknown = sorted(set(payload) - allowed)
        if unknown:
            raise SchemaError(
                "Unknown top-level key in plot.json: %s (put free-form content "
                "under metadata)." % unknown[0]
            )
        missing = [
            key
            for key in (
                "schema_version",
                "plot_id",
                "name",
                "boundary",
                "plantation_start_date",
                "audit_end_date",
            )
            if key not in payload
        ]
        if missing:
            raise SchemaError("Missing required plot.json key: %s" % missing[0])
        if payload.get("schema_version") != PLOT_SCHEMA_VERSION:
            raise SchemaError(
                "plot.json schema_version must be %r." % PLOT_SCHEMA_VERSION
            )
        plot_id = payload.get("plot_id")
        if not isinstance(plot_id, str) or not PLOT_ID_RE.match(plot_id):
            raise SchemaError(
                "plot_id must match ^[a-z0-9][a-z0-9_-]{2,63}$ (lowercase "
                "letters, digits, underscore or hyphen)."
            )
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            raise SchemaError("name must be a non-empty string.")
        plantation_start = _strict_date(
            payload.get("plantation_start_date"), "plantation_start_date"
        )
        audit_end = _strict_date(payload.get("audit_end_date"), "audit_end_date")
        if plantation_start >= audit_end:
            raise SchemaError(
                "plantation_start_date must be strictly before audit_end_date."
            )

        boundary = payload.get("boundary")
        if not isinstance(boundary, Mapping):
            raise SchemaError("boundary must be an object with path or geometry.")
        boundary_keys = set(boundary)
        if boundary_keys - {"path", "geometry"}:
            raise SchemaError(
                "boundary contains an unknown key: %s"
                % sorted(boundary_keys - {"path", "geometry"})[0]
            )
        has_path = "path" in boundary
        has_geometry = "geometry" in boundary
        if has_path == has_geometry:
            raise SchemaError(
                "boundary must contain exactly one of path or geometry."
            )
        boundary_path = None
        boundary_path_raw = None
        boundary_geometry = None
        if has_path:
            raw_path = boundary.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise SchemaError("boundary.path must be a non-empty string.")
            boundary_path_raw = raw_path
            candidate = Path(raw_path)
            if not candidate.is_absolute():
                folder = Path(base_dir) if base_dir is not None else (
                    Path(source_file).resolve().parent if source_file is not None else Path.cwd()
                )
                candidate = folder / candidate
            boundary_path = candidate.resolve()
        else:
            geometry = boundary.get("geometry")
            if not isinstance(geometry, Mapping):
                raise SchemaError("boundary.geometry must be a GeoJSON object.")
            if geometry.get("type") not in {"Polygon", "MultiPolygon"}:
                raise SchemaError(
                    "boundary.geometry must be a GeoJSON Polygon or MultiPolygon."
                )
            boundary_geometry = dict(geometry)

        reported = payload.get("reported_area_ha")
        if reported is not None:
            if isinstance(reported, bool):
                raise SchemaError("reported_area_ha must be a number or null.")
            try:
                reported = float(reported)
            except (TypeError, ValueError) as exc:
                raise SchemaError("reported_area_ha must be a number or null.") from exc
            if not math.isfinite(reported) or reported <= 0:
                raise SchemaError("reported_area_ha must be > 0 when present.")

        synthetic = payload.get("synthetic", False)
        if not isinstance(synthetic, bool):
            raise SchemaError("synthetic must be a boolean.")
        source_note = payload.get("source_note", "")
        if source_note is None:
            source_note = ""
        if not isinstance(source_note, str):
            raise SchemaError("source_note must be a string.")
        expected_verdict = payload.get("expected_verdict")
        if expected_verdict is not None and expected_verdict not in VERDICT_STATES:
            raise SchemaError(
                "expected_verdict must be null or one of: %s."
                % ", ".join(VERDICT_STATES)
            )
        metadata = payload.get("metadata", {})
        if not isinstance(metadata, Mapping):
            raise SchemaError("metadata must be an object.")

        warnings: list[str] = []
        if not synthetic and not source_note.strip():
            warnings.append(
                "source_note is empty for a non-synthetic plot; record the "
                "planting-date and boundary source for auditability."
            )
        if (audit_end - plantation_start).days < 365:
            warnings.append(
                "audit_end_date is less than 365 days after "
                "plantation_start_date; early-year conclusions will be weak."
            )
        return cls(
            schema_version=PLOT_SCHEMA_VERSION,
            plot_id=plot_id,
            name=name.strip(),
            plantation_start_date=plantation_start,
            audit_end_date=audit_end,
            boundary_path=boundary_path,
            boundary_path_raw=boundary_path_raw,
            boundary_geometry=boundary_geometry,
            reported_area_ha=reported,
            synthetic=synthetic,
            source_note=source_note,
            expected_verdict=expected_verdict,
            metadata=dict(metadata),
            source_file=Path(source_file).resolve() if source_file is not None else None,
            warnings=warnings,
        )

    @classmethod
    def from_file(cls, path: str | Path) -> "PlotInput":
        source = Path(path)
        try:
            raw = json.loads(source.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise SchemaError("plot.json not found: %s" % source) from exc
        except json.JSONDecodeError as exc:
            raise SchemaError(
                "plot.json is not valid JSON: %s (%s)" % (source, exc)
            ) from exc
        return cls.from_dict(raw, base_dir=source.resolve().parent, source_file=source)

    @property
    def boundary_source(self) -> Path | dict[str, Any]:
        if self.boundary_path is not None:
            return self.boundary_path
        if self.boundary_geometry is not None:
            return self.boundary_geometry
        raise SchemaError("PlotInput has no boundary source.")

    def to_dict(self) -> dict[str, Any]:
        boundary: dict[str, Any]
        if self.boundary_path is not None:
            boundary = {"path": self.boundary_path_raw or str(self.boundary_path)}
        else:
            boundary = {"geometry": self.boundary_geometry}
        return {
            "schema_version": self.schema_version,
            "plot_id": self.plot_id,
            "name": self.name,
            "boundary": boundary,
            "plantation_start_date": self.plantation_start_date.isoformat(),
            "audit_end_date": self.audit_end_date.isoformat(),
            "reported_area_ha": self.reported_area_ha,
            "synthetic": self.synthetic,
            "source_note": self.source_note,
            "expected_verdict": self.expected_verdict,
            "metadata": self.metadata,
        }

    def to_absolute_dict(self) -> dict[str, Any]:
        """Copy suitable for writing into the audit cache without losing paths."""
        payload = self.to_dict()
        if self.boundary_path is not None:
            payload["boundary"] = {"path": str(self.boundary_path)}
        return payload


@dataclass
class BoundaryReport:
    """Frozen boundary report contract (``boundary_report.json``)."""

    plot_id: str
    source_format: str
    source_crs: str
    source_sha256: str | None
    n_input_features: int
    n_parts: int
    geometry_was_invalid: bool
    repairs_applied: list[str]
    utm_epsg: int
    area_ha: float
    area_ha_utm: float
    area_geodesic_vs_utm_diff_pct: float
    area_pixels_10m: float
    perimeter_m: float
    centroid_lonlat: list[float]
    bbox_lonlat: list[float]
    bbox_utm: list[float]
    small_plot_flag: bool
    small_plot_threshold_pixels: int
    pixel_statistics_supported: bool
    reported_area_ha: float | None
    area_discrepancy_pct: float | None
    boundary_sha256: str
    hash_spec: str = HASH_SPEC
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        return {key: payload[key] for key in BOUNDARY_REPORT_KEYS}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "BoundaryReport":
        missing = [key for key in BOUNDARY_REPORT_KEYS if key not in payload]
        if missing:
            raise SchemaError("Boundary report is missing key: %s" % missing[0])
        if payload["source_format"] not in {"geojson", "kml", "shapefile", "inline"}:
            raise SchemaError("Boundary report source_format is invalid.")
        return cls(**{key: payload[key] for key in BOUNDARY_REPORT_KEYS})


@dataclass(frozen=True)
class GridSpec:
    """Analysis grid contract (``grid.json``)."""

    epsg: int
    transform: tuple[float, float, float, float, float, float]
    width: int
    height: int
    resolution_m: float
    bounds_utm: tuple[float, float, float, float]

    def __post_init__(self) -> None:
        if int(self.width) <= 0 or int(self.height) <= 0:
            raise SchemaError("Grid width and height must be positive.")
        if float(self.resolution_m) <= 0:
            raise SchemaError("Grid resolution_m must be positive.")
        if len(tuple(self.transform)) != 6:
            raise SchemaError("Grid transform must have six values.")
        if len(tuple(self.bounds_utm)) != 4:
            raise SchemaError("Grid bounds_utm must have four values.")

    @property
    def crs(self) -> str:
        return "EPSG:%d" % int(self.epsg)

    @property
    def resolution(self) -> float:
        return float(self.resolution_m)

    @property
    def affine(self) -> Any:
        from rasterio.transform import Affine

        return Affine(*[float(v) for v in self.transform])

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        return tuple(float(v) for v in self.bounds_utm)

    def transform_list(self) -> list[float]:
        return [float(v) for v in self.transform]

    def to_dict(self) -> dict[str, Any]:
        return {
            "epsg": int(self.epsg),
            "transform": self.transform_list(),
            "width": int(self.width),
            "height": int(self.height),
            "resolution_m": float(self.resolution_m),
            "bounds_utm": [float(v) for v in self.bounds_utm],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "GridSpec":
        required = {"epsg", "transform", "width", "height", "resolution_m", "bounds_utm"}
        missing = required - set(payload)
        if missing:
            raise SchemaError("Grid is missing key: %s" % sorted(missing)[0])
        return cls(
            epsg=int(payload["epsg"]),
            transform=tuple(float(v) for v in payload["transform"]),
            width=int(payload["width"]),
            height=int(payload["height"]),
            resolution_m=float(payload["resolution_m"]),
            bounds_utm=tuple(float(v) for v in payload["bounds_utm"]),
        )


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_audit_result_skeleton(
    plot_input: PlotInput,
    boundary_report: BoundaryReport | Mapping[str, Any],
    cfg: Any,
    cache_key: str | None = None,
) -> dict[str, Any]:
    """Build the Phase 1 skeleton of the final AuditResult contract."""
    from .config import config_hash
    from .versioning import get_code_version

    if isinstance(boundary_report, BoundaryReport):
        boundary_payload = boundary_report.to_dict()
    else:
        boundary_payload = dict(boundary_report)
    version = get_code_version()
    stamp = _utc_now()
    run_id = hashlib.sha256(
        ("%s|%s|%s|%s|%s" % (
            plot_input.plot_id,
            boundary_payload.get("boundary_sha256", ""),
            config_hash(cfg),
            cache_key or "",
            uuid.uuid4().hex,
        )).encode("utf-8")
    ).hexdigest()[:24]
    manifest_ref = None
    if cache_key:
        manifest_ref = "cache/%s/acquisition_manifest.json" % cache_key[:16]
    return {
        "schema_version": AUDIT_SCHEMA_VERSION,
        "plot": plot_input.to_dict(),
        "boundary": boundary_payload,
        "run": {
            "run_id": run_id,
            "generated_utc": stamp,
            "code_commit": version["commit"],
            "code_dirty": version["dirty"],
            "config_hash": config_hash(cfg),
            "model_version": None,
            "phase_completed": 1,
        },
        "data": {
            "cache_key": cache_key,
            "acquisition_manifest_ref": manifest_ref,
            "scene_ids": [],
            "sources_status": {},
        },
        "baseline": None,
        "trajectory": None,
        "control": None,
        "inference": None,
        "persistence": None,
        "encroachment": None,
        "verdict": None,
        "provenance": None,
        "limitations": list(AUDIT_LIMITATIONS),
    }


def validate_audit_result(payload: Mapping[str, Any]) -> list[str]:
    """Return structural/enum problems; an empty list means valid."""
    problems: list[str] = []
    if not isinstance(payload, Mapping):
        return ["AuditResult must be an object."]
    keys = tuple(payload.keys())
    if keys != AUDIT_RESULT_KEYS:
        missing = [key for key in AUDIT_RESULT_KEYS if key not in payload]
        extra = [key for key in keys if key not in AUDIT_RESULT_KEYS]
        if missing:
            problems.append("AuditResult is missing key: %s" % missing[0])
        if extra:
            problems.append("AuditResult has unknown top-level key: %s" % extra[0])
        if not missing and not extra and keys != AUDIT_RESULT_KEYS:
            problems.append("AuditResult top-level keys are in the wrong order.")
    if payload.get("schema_version") != AUDIT_SCHEMA_VERSION:
        problems.append("AuditResult schema_version must be '1.0'.")
    for key in ("plot", "boundary", "run", "data"):
        if not isinstance(payload.get(key), Mapping):
            problems.append("AuditResult.%s must be an object." % key)
    if isinstance(payload.get("boundary"), Mapping):
        missing = [key for key in BOUNDARY_REPORT_KEYS if key not in payload["boundary"]]
        if missing:
            problems.append("AuditResult.boundary is missing key: %s" % missing[0])
    if isinstance(payload.get("run"), Mapping):
        run = payload["run"]
        for key in (
            "run_id",
            "generated_utc",
            "code_commit",
            "code_dirty",
            "config_hash",
            "model_version",
            "phase_completed",
        ):
            if key not in run:
                problems.append("AuditResult.run is missing key: %s" % key)
        if "phase_completed" in run and not isinstance(run["phase_completed"], int):
            problems.append("AuditResult.run.phase_completed must be an integer.")
    if isinstance(payload.get("data"), Mapping):
        data = payload["data"]
        for key in (
            "cache_key",
            "acquisition_manifest_ref",
            "scene_ids",
            "sources_status",
        ):
            if key not in data:
                problems.append("AuditResult.data is missing key: %s" % key)
        if "scene_ids" in data and not isinstance(data["scene_ids"], list):
            problems.append("AuditResult.data.scene_ids must be a list.")
        if "sources_status" in data:
            statuses = data["sources_status"]
            if not isinstance(statuses, Mapping):
                problems.append("AuditResult.data.sources_status must be an object.")
            else:
                for source, status in statuses.items():
                    if status not in SOURCE_STATUS:
                        problems.append(
                            "AuditResult.data.sources_status[%s] must be one of %s."
                            % (source, ", ".join(SOURCE_STATUS))
                        )
    for key in (
        "baseline",
        "trajectory",
        "control",
        "inference",
        "persistence",
        "encroachment",
        "provenance",
    ):
        if payload.get(key) is not None and not isinstance(payload.get(key), Mapping):
            problems.append("AuditResult.%s must be null or an object." % key)

    # Phase 3 additive validation: accept the new sections without changing the
    # meaning of any Phase 1/2 key.
    inference = payload.get("inference")
    if isinstance(inference, Mapping):
        for key in (
            "method",
            "metric",
            "ci_level",
            "n_boot",
            "seed",
            "block_size_px",
            "seasons",
            "pretrend",
            "placebo",
            "rainfall_adjustment",
            "warnings",
        ):
            if key not in inference:
                problems.append("AuditResult.inference is missing key: %s" % key)
        if inference.get("metric") not in (None, "ndvi"):
            problems.append("AuditResult.inference.metric must be 'ndvi'.")
        if inference.get("method") not in (
            None,
            "seasonal_composite_did_spatial_block_bootstrap",
        ):
            problems.append("AuditResult.inference.method is not recognised.")
        seasons = inference.get("seasons")
        if seasons is not None and not isinstance(seasons, list):
            problems.append("AuditResult.inference.seasons must be a list.")
        elif isinstance(seasons, list):
            for index, row in enumerate(seasons):
                if not isinstance(row, Mapping):
                    problems.append(
                        "AuditResult.inference.seasons[%d] must be an object." % index
                    )
                    break
                missing = [column for column in DID_COLUMNS if column not in row]
                if missing:
                    problems.append(
                        "AuditResult.inference.seasons[%d] is missing key: %s"
                        % (index, missing[0])
                    )
                    break
        if "pretrend" in inference and not isinstance(inference["pretrend"], Mapping):
            problems.append("AuditResult.inference.pretrend must be an object.")
        if "placebo" in inference and not isinstance(inference["placebo"], Mapping):
            problems.append("AuditResult.inference.placebo must be an object.")
        if "warnings" in inference and not isinstance(inference["warnings"], list):
            problems.append("AuditResult.inference.warnings must be a list.")
    persistence = payload.get("persistence")
    if isinstance(persistence, Mapping):
        for key in ("available", "trend", "series", "declines", "changepoint", "hansen"):
            if key not in persistence:
                problems.append("AuditResult.persistence is missing key: %s" % key)
        if "series" in persistence and not isinstance(persistence["series"], list):
            problems.append("AuditResult.persistence.series must be a list.")

    # Phase 4 additive validation: the baseline may now carry a descriptive
    # class mix, and encroachment becomes an object.
    baseline = payload.get("baseline")
    if isinstance(baseline, Mapping) and baseline.get("class_mix") is not None:
        class_mix = baseline["class_mix"]
        if not isinstance(class_mix, Mapping):
            problems.append("AuditResult.baseline.class_mix must be null or an object.")
        else:
            if "fractions" in class_mix and not isinstance(
                class_mix["fractions"], Mapping
            ):
                problems.append(
                    "AuditResult.baseline.class_mix.fractions must be an object."
                )
            if "states" in class_mix and not isinstance(class_mix["states"], list):
                problems.append(
                    "AuditResult.baseline.class_mix.states must be a list."
                )
    encroachment = payload.get("encroachment")
    if isinstance(encroachment, Mapping):
        for key in (
            "available",
            "method",
            "classes",
            "summary",
            "calibration",
            "files",
            "config",
            "warnings",
        ):
            if key not in encroachment:
                problems.append("AuditResult.encroachment is missing key: %s" % key)
        if encroachment.get("method") not in (
            None,
            "control_adjusted_pixel_change",
        ):
            problems.append("AuditResult.encroachment.method is not recognised.")
        if "summary" in encroachment and not isinstance(
            encroachment["summary"], Mapping
        ):
            problems.append("AuditResult.encroachment.summary must be an object.")
        if "calibration" in encroachment and not isinstance(
            encroachment["calibration"], Mapping
        ):
            problems.append("AuditResult.encroachment.calibration must be an object.")
        if "classes" in encroachment and not isinstance(
            encroachment["classes"], list
        ):
            problems.append("AuditResult.encroachment.classes must be a list.")
        if "warnings" in encroachment and not isinstance(
            encroachment["warnings"], list
        ):
            problems.append("AuditResult.encroachment.warnings must be a list.")

    verdict = payload.get("verdict")
    if verdict is not None:
        if not isinstance(verdict, Mapping):
            problems.append("AuditResult.verdict must be null or an object.")
        else:
            if verdict.get("state") not in VERDICT_STATES:
                problems.append(
                    "AuditResult.verdict.state must be one of %s."
                    % ", ".join(VERDICT_STATES)
                )
            confidence = verdict.get("confidence")
            # confidence is null (None) when the verdict is decided by G1 gates
            # (data-sufficiency failure); numeric otherwise.
            if confidence is not None:
                if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
                    problems.append("AuditResult.verdict.confidence must be numeric or null.")
                elif not 0.0 <= float(confidence) <= 1.0:
                    problems.append("AuditResult.verdict.confidence must be in [0, 1].")
            if verdict.get("phase_mode") not in PHASE_MODES:
                problems.append(
                    "AuditResult.verdict.phase_mode must be one of %s."
                    % ", ".join(PHASE_MODES)
                )
            evidence = verdict.get("evidence")
            if not isinstance(evidence, list):
                problems.append("AuditResult.verdict.evidence must be a list.")
            else:
                for item in evidence:
                    if not isinstance(item, Mapping):
                        problems.append("AuditResult.verdict.evidence items must be objects.")
                        continue
                    for key in ("type", "statement", "value", "refs"):
                        if key not in item:
                            problems.append(
                                "AuditResult.verdict.evidence item is missing key: %s" % key
                            )
            # Phase 5A additive verdict keys
            if "confidence_label" in verdict:
                if verdict["confidence_label"] not in ("low", "medium", "high", "not_applicable"):
                    problems.append(
                        "AuditResult.verdict.confidence_label must be 'low', 'medium', 'high' or 'not_applicable'."
                    )
            if "reasons" in verdict and not isinstance(verdict["reasons"], list):
                problems.append("AuditResult.verdict.reasons must be a list.")
            if "decision_trace" in verdict and not isinstance(verdict["decision_trace"], list):
                problems.append("AuditResult.verdict.decision_trace must be a list.")
    limitations = payload.get("limitations")
    if not isinstance(limitations, list) or not all(
        isinstance(item, str) for item in limitations
    ):
        problems.append("AuditResult.limitations must be a list of strings.")
    return problems


def _series_rows(rows: Any) -> tuple[list[dict[str, Any]], list[str]]:
    problems: list[str] = []
    if isinstance(rows, str):
        reader = csv.DictReader(io.StringIO(rows))
        if reader.fieldnames is None:
            return [], ["Series CSV has no header."]
        data = [dict(row) for row in reader]
        if tuple(reader.fieldnames) != SERIES_COLUMNS:
            missing = [col for col in SERIES_COLUMNS if col not in reader.fieldnames]
            extra = [col for col in reader.fieldnames if col not in SERIES_COLUMNS]
            if missing:
                problems.append("Series CSV is missing column: %s" % missing[0])
            if extra:
                problems.append("Series CSV has unknown column: %s" % extra[0])
        return data, problems
    if rows is None:
        return [], ["Series rows are missing."]
    data = []
    for row in rows:
        if not isinstance(row, Mapping):
            problems.append("Series row must be an object.")
            continue
        data.append(dict(row))
    if data:
        missing = [col for col in SERIES_COLUMNS if col not in data[0]]
        if missing:
            problems.append("Series rows are missing column: %s" % missing[0])
    return data, problems


def validate_series_rows(rows: Iterable[Mapping[str, Any]] | str) -> list[str]:
    """Validate long-format Phase 2 series rows using only stdlib/csv."""
    data, problems = _series_rows(rows)
    numeric_columns = (
        "ndvi_mean",
        "ndvi_p10",
        "ndvi_p50",
        "ndvi_p90",
        "bsi_mean",
        "ndbi_mean",
        "valid_fraction",
        "n_valid_pixels",
        "n_region_pixels",
    )
    # Phase 2: a scene with fewer than series_min_valid_pixels valid pixels
    # keeps its row but leaves the statistics empty. This is backward
    # compatible: non-empty values are still required to be finite numbers.
    optional_statistics = (
        "ndvi_mean",
        "ndvi_p10",
        "ndvi_p50",
        "ndvi_p90",
        "bsi_mean",
        "ndbi_mean",
    )
    for index, row in enumerate(data, start=1):
        missing = [col for col in SERIES_COLUMNS if col not in row]
        if missing:
            if "Series rows are missing column: %s" % missing[0] not in problems:
                problems.append("Series rows are missing column: %s" % missing[0])
            continue
        if row.get("region") not in {"plot", "control"}:
            problems.append("Series row %d region must be 'plot' or 'control'." % index)
        for column in numeric_columns:
            value = row.get(column)
            if column in optional_statistics and (
                value is None or (isinstance(value, str) and not value.strip())
            ):
                continue
            try:
                number = float(value)
            except (TypeError, ValueError):
                problems.append("Series row %d %s is not numeric." % (index, column))
                continue
            if not math.isfinite(number):
                problems.append("Series row %d %s is not finite." % (index, column))
        for column in ("plot_id", "scene_id", "datetime_utc", "date", "platform", "mgrs_tile"):
            if not str(row.get(column, "")).strip():
                problems.append("Series row %d %s is empty." % (index, column))
    return problems


def validate_plot_input_dict(payload: Mapping[str, Any]) -> list[str]:
    """Convenience validator used by tests and documentation examples."""
    try:
        PlotInput.from_dict(payload)
    except SchemaError as exc:
        return [str(exc)]
    return []


def validate_boundary_report(payload: Mapping[str, Any]) -> list[str]:
    """Validate the contract 2.3 boundary report structure."""
    if not isinstance(payload, Mapping):
        return ["Boundary report must be an object."]
    try:
        BoundaryReport.from_dict(payload)
    except Exception as exc:
        return [str(exc)]
    return []


def validate_grid_spec(payload: Mapping[str, Any]) -> list[str]:
    """Validate the contract 2.5 analysis grid structure."""
    if not isinstance(payload, Mapping):
        return ["Grid must be an object."]
    try:
        GridSpec.from_dict(payload)
    except Exception as exc:
        return [str(exc)]
    return []


def validate_s2_index(payload: Mapping[str, Any]) -> list[str]:
    """Validate the contract 2.6 Sentinel-2 index structure."""
    problems: list[str] = []
    required = (
        "schema_version",
        "grid_ref",
        "bands",
        "storage",
        "scl_valid_classes",
        "search",
        "scenes",
    )
    if not isinstance(payload, Mapping):
        return ["S2 index must be an object."]
    for key in required:
        if key not in payload:
            problems.append("S2 index is missing key: %s" % key)
    if payload.get("schema_version") != S2_INDEX_SCHEMA_VERSION:
        problems.append("S2 index schema_version must be '1.0'.")
    if "grid_ref" in payload and not isinstance(payload["grid_ref"], str):
        problems.append("S2 index grid_ref must be a string.")
    if "bands" in payload:
        bands = payload["bands"]
        if not isinstance(bands, list) or not bands or not all(
            isinstance(band, str) and band for band in bands
        ):
            problems.append("S2 index bands must be a non-empty list of strings.")
    if "storage" in payload and not isinstance(payload["storage"], str):
        problems.append("S2 index storage must be a string.")
    if "scl_valid_classes" in payload:
        classes = payload["scl_valid_classes"]
        if not isinstance(classes, list) or not all(
            isinstance(value, int) and not isinstance(value, bool) for value in classes
        ):
            problems.append("S2 index scl_valid_classes must be a list of integers.")
    scenes = payload.get("scenes")
    if not isinstance(scenes, list):
        problems.append("S2 index scenes must be a list.")
    else:
        scene_required = (
            "scene_id",
            "datetime_utc",
            "platform",
            "mgrs_tile",
            "cloud_cover_scene",
            "processing_baseline",
            "offset_dn",
            "offset_source",
            "file",
            "valid_fraction_region",
            "valid_fraction_plot",
            "skipped",
            "skip_reason",
        )
        for index, scene in enumerate(scenes):
            if not isinstance(scene, Mapping):
                problems.append("S2 index scene %d is not an object." % index)
                continue
            for key in scene_required:
                if key not in scene:
                    problems.append("S2 index scene %d is missing key: %s" % (index, key))
            if scene.get("offset_source") not in {"metadata", "fallback"}:
                problems.append("S2 index scene %d offset_source is invalid." % index)
            if "offset_dn" in scene and (
                not isinstance(scene["offset_dn"], int)
                or isinstance(scene["offset_dn"], bool)
            ):
                problems.append("S2 index scene %d offset_dn must be an integer." % index)
            if "skipped" in scene and not isinstance(scene["skipped"], bool):
                problems.append("S2 index scene %d skipped must be a boolean." % index)
            for key in ("valid_fraction_region", "valid_fraction_plot"):
                if key in scene:
                    value = scene[key]
                    if (
                        not isinstance(value, (int, float))
                        or isinstance(value, bool)
                        or not math.isfinite(float(value))
                    ):
                        problems.append(
                            "S2 index scene %d %s must be numeric." % (index, key)
                        )
            if scene.get("file") is not None and not isinstance(scene.get("file"), str):
                problems.append("S2 index scene %d file must be a string or null." % index)
            if scene.get("skip_reason") is not None and not isinstance(
                scene.get("skip_reason"), str
            ):
                problems.append(
                    "S2 index scene %d skip_reason must be a string or null." % index
                )
        order = [
            (str(scene.get("datetime_utc", "")), str(scene.get("scene_id", "")))
            for scene in scenes
            if isinstance(scene, Mapping)
        ]
        if order != sorted(order):
            problems.append("S2 index scenes must be sorted by (datetime_utc, scene_id).")
    search = payload.get("search")
    if not isinstance(search, Mapping):
        problems.append("S2 index search must be an object.")
    else:
        for key in (
            "start",
            "end",
            "cloud_cover_max",
            "max_scenes",
            "scenes_discovered",
            "scenes_after_cloud_filter",
            "duplicate_scenes_discarded",
            "unique_scenes_retained",
            "discarded_scenes",
        ):
            if key not in search:
                problems.append("S2 index search is missing key: %s" % key)
    return problems


def validate_acquisition_manifest(payload: Mapping[str, Any]) -> list[str]:
    """Validate the contract 2.9 completion-manifest structure."""
    problems: list[str] = []
    if not isinstance(payload, Mapping):
        return ["Acquisition manifest must be an object."]
    required = (
        "schema_version",
        "plot_id",
        "cache_key",
        "created_utc",
        "code_commit",
        "code_dirty",
        "config_hash",
        "acquisition_fingerprint",
        "boundary_sha256",
        "window",
        "grid",
        "max_scenes",
        "sources",
        "warnings",
    )
    for key in required:
        if key not in payload:
            problems.append("Acquisition manifest is missing key: %s" % key)
    if payload.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        problems.append("Acquisition manifest schema_version must be '1.0'.")
    window = payload.get("window")
    if not isinstance(window, Mapping) or not {"start", "end"} <= set(window):
        problems.append("Acquisition manifest window needs start and end.")
    grid = payload.get("grid")
    if not isinstance(grid, Mapping):
        problems.append("Acquisition manifest grid must be an object.")
    else:
        try:
            GridSpec.from_dict(grid)
        except Exception as exc:
            problems.append("Acquisition manifest grid is invalid: %s" % exc)
    sources = payload.get("sources")
    if not isinstance(sources, Mapping):
        problems.append("Acquisition manifest sources must be an object.")
    else:
        for name in ("sentinel2", "worldcover", "sentinel1", "chirps", "hansen"):
            entry = sources.get(name)
            if not isinstance(entry, Mapping):
                problems.append("Acquisition manifest sources.%s is missing." % name)
                continue
            if entry.get("status") not in SOURCE_STATUS:
                problems.append(
                    "Acquisition manifest sources.%s.status is invalid." % name
                )
            for key in ("error", "n_items", "dir", "details"):
                if key not in entry:
                    problems.append(
                        "Acquisition manifest sources.%s is missing key: %s"
                        % (name, key)
                    )
            if "n_items" in entry and (
                not isinstance(entry["n_items"], int)
                or isinstance(entry["n_items"], bool)
                or int(entry["n_items"]) < 0
            ):
                problems.append(
                    "Acquisition manifest sources.%s.n_items must be a non-negative integer."
                    % name
                )
    max_scenes = payload.get("max_scenes")
    if max_scenes is not None and (
        not isinstance(max_scenes, int)
        or isinstance(max_scenes, bool)
        or int(max_scenes) <= 0
    ):
        problems.append("Acquisition manifest max_scenes must be null or a positive integer.")
    if not isinstance(payload.get("warnings"), list):
        problems.append("Acquisition manifest warnings must be a list.")
    return problems


def dump_json(payload: Any, path: str | Path) -> None:
    """Write UTF-8 ASCII JSON with stable formatting (not atomic; cache owns that)."""
    Path(path).write_text(
        json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )
