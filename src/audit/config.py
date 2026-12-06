"""Frozen configuration for the GeoSpectra audit engine.

The configuration is deliberately explicit: every field is part of the
Phase 1 contract, unknown JSON keys are rejected, and two hashes are exposed:

* ``config_hash`` covers the whole configuration and is provenance evidence.
* ``acquisition_fingerprint`` covers only fields that can change the bytes of
  the cached data stack. Changing a later-phase threshold therefore does not
  invalidate an otherwise reusable cache.

Heavy third-party libraries are never imported here.
"""

from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from .hashing import canonical_json_bytes, sha256_hex


class ConfigError(ValueError):
    """User-facing configuration error."""


_MD_RE = re.compile(r"^(\d{2})-(\d{2})$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# These fields define the data cache. Keep this list explicit and documented.
_ACQUISITION_FIELDS = (
    "resolution_m",
    "bands",
    "scene_cloud_cover_max",
    "min_region_valid_fraction",
    "min_plot_pixels",
    "control_inner_m",
    "control_outer_m",
    "acquisition_margin_m",
    "baseline_years",
    "seasonal_window",
    "s2_earliest_reliable_date",
    "planetary_computer_stac_url",
    "worldcover_year",
    "sentinel1_enabled",
    "sentinel1_collection",
    "sentinel1_polarizations",
    "chirps_enabled",
    "chirps_url_template",
    "chirps_local_dir",
    "chirps_climatology_start_year",
    "chirps_climatology_end_year",
    "hansen_enabled",
    "hansen_version",
    "hansen_base_url",
)

# Phase 2 analysis fields. They are deliberately outside the acquisition
# fingerprint (they cannot change the bytes of the cached stack) but they do
# change the analysis fingerprint and therefore the analysis output folder.
_ANALYSIS_FIELDS = (
    "control_k",
    "control_caliper_std",
    "control_min_pixels",
    "control_min_matched_plot_fraction",
    "control_exclude_water",
    "control_exclude_built_up",
    "control_min_feature_sd",
    "baseline_min_obs",
    "baseline_min_scenes",
    "series_min_valid_pixels",
    "smd_good",
    "smd_acceptable",
    "monsoon_months",
    # Shared with acquisition, repeated here so a ring/window change also
    # changes the analysis fingerprint.
    "control_inner_m",
    "control_outer_m",
    "seasonal_window",
    "baseline_years",
    "canopy_closure_year",
    "min_plot_pixels",
    # Phase 3 inference/persistence fields.  They are outside the acquisition
    # fingerprint but inside the analysis fingerprint.
    "bootstrap_n",
    "bootstrap_seed",
    "block_size_px",
    "ci_level",
    "placebo_n",
    "placebo_inside_fraction",
    "placebo_baseline_caliper_std",
    "min_post_seasons_trend",
    "drop_threshold_ndvi",
    "drop_probability",
    "rain_confound_pp",
    "mde_multiplier",
    # Addendum A: robust placebo calibration (analysis-only).
    "placebo_tight_ndvi_abs",
    "placebo_tight_bsi_abs",
    # Phase 4: pixel-level change detection and cover-state mix (analysis-only).
    "change_min_consecutive",
    "change_ndvi_drop",
    "change_builtup_ndvi_drop",
    "change_ndbi_rise",
    "change_bsi_rise",
    "change_z_min",
    "change_sigma_floor",
    "change_min_patch_px",
    "change_min_baseline_obs",
    "s1_support_vv_db",
    "change_recovery_consecutive",
    "cover_ndvi_dense",
    "cover_ndvi_moderate",
    "cover_ndvi_sparse",
    "cover_bare_bsi_min",
    "cover_builtup_ndbi_min",
    "change_pseudo_n",
    # Phase 5A: verdict engine fields (analysis-only, uncalibrated starting values).
    "verdict_min_post_seasons",
    "verdict_min_effect_ndvi",
    "verdict_encroach_min_ha",
    "verdict_encroach_min_fraction",
    "verdict_area_discrepancy_field_pct",
    "verdict_decline_requires_persist",
    "verdict_conf_cap",
    "verdict_min_control_quality",
    "verdict_rain_gate_scope",
    "verdict_recent_seasons",
    "verdict_min_recent_positive_share",
)


def _check_iso_date(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not _ISO_DATE_RE.match(value):
        raise ConfigError("%s must be an ISO date YYYY-MM-DD." % field_name)
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ConfigError("%s is not a real calendar date." % field_name) from exc
    return value


def _check_md(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not _MD_RE.match(value):
        raise ConfigError("%s must have the form MM-DD." % field_name)
    month, day = (int(part) for part in value.split("-"))
    if not 1 <= month <= 12:
        raise ConfigError("%s has an invalid month." % field_name)
    # Use a leap year so 02-29 is accepted as a possible seasonal boundary.
    try:
        date(2000, month, day)
    except ValueError as exc:
        raise ConfigError("%s has an invalid day." % field_name) from exc
    return value


def _as_positive_float(value: Any, field_name: str, allow_zero: bool = False) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError("%s must be a number." % field_name) from exc
    if allow_zero:
        if number < 0:
            raise ConfigError("%s must be >= 0." % field_name)
    elif number <= 0:
        raise ConfigError("%s must be > 0." % field_name)
    return number


def _as_positive_int(value: Any, field_name: str, allow_zero: bool = False) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError("%s must be an integer." % field_name) from exc
    if isinstance(value, bool) or float(value) != float(number):
        raise ConfigError("%s must be an integer." % field_name)
    if allow_zero:
        if number < 0:
            raise ConfigError("%s must be >= 0." % field_name)
    elif number <= 0:
        raise ConfigError("%s must be > 0." % field_name)
    return number


@dataclass(frozen=True)
class AuditConfig:
    """Frozen audit configuration with the Phase 1 defaults."""

    resolution_m: float = 10.0
    bands: tuple[str, ...] = ("B02", "B03", "B04", "B08", "B11", "B12")
    scene_cloud_cover_max: float = 40.0
    min_region_valid_fraction: float = 0.10
    min_plot_pixels: int = 20
    control_inner_m: float = 500.0
    control_outer_m: float = 2000.0
    acquisition_margin_m: float = 200.0
    baseline_years: int = 1
    seasonal_window: dict[str, str] = None  # type: ignore[assignment]
    canopy_closure_year: float = 4.0
    area_discrepancy_warn_pct: float = 10.0
    expected_region_bbox_lonlat: tuple[float, float, float, float] = (
        68.0,
        6.0,
        98.0,
        38.0,
    )
    s2_earliest_reliable_date: str = "2018-01-01"
    planetary_computer_stac_url: str = (
        "https://planetarycomputer.microsoft.com/api/stac/v1"
    )
    worldcover_year: int = 2021
    sentinel1_enabled: bool = True
    sentinel1_collection: str = "sentinel-1-rtc"
    sentinel1_polarizations: tuple[str, ...] = ("vh", "vv")
    chirps_enabled: bool = True
    chirps_method: str = "erddap"
    chirps_url_template: str = (
        "https://data.chc.ucsb.edu/products/CHIRPS-2.0/global_monthly/tifs/"
        "chirps-v2.0.{year}.{month:02d}.tif.gz"
    )
    chirps_local_dir: str | None = None
    chirps_climatology_start_year: int = 2011
    chirps_climatology_end_year: int = 2020
    chirps_erddap_url: str = (
        "https://coastwatch.pfeg.noaa.gov/erddap/griddap/chirps20GlobalMonthlyP05"
    )
    chirps_erddap_variable: str = "precip"
    # Additive Fix 4: multi-host/dataset CHIRPS configuration.
    # These fields are NOT in the acquisition fingerprint — they don't change
    # the bytes of the cached data stack.
    chirps_erddap_hosts: tuple[str, ...] = (
        "https://coastwatch.pfeg.noaa.gov/erddap",
        "https://upwell.pfeg.noaa.gov/erddap",
    )
    chirps_erddap_datasets: tuple[dict, ...] = None  # type: ignore[assignment]
    hansen_enabled: bool = True
    hansen_version: str = "GFC-2025-v1.13"
    hansen_base_url: str = (
        "https://storage.googleapis.com/earthenginepartners-hansen/{version}/"
    )
    max_workers: int = 4
    http_timeout_s: float = 60.0

    # --- Phase 2 analysis-only fields (not in the acquisition fingerprint) ---
    control_k: int = 5
    control_caliper_std: float = 1.0
    control_min_pixels: int = 100
    control_min_matched_plot_fraction: float = 0.5
    control_exclude_water: bool = True
    control_exclude_built_up: bool = True
    control_min_feature_sd: float = 0.03
    baseline_min_obs: int = 2
    baseline_min_scenes: int = 2
    series_min_valid_pixels: int = 10
    smd_good: float = 0.10
    smd_acceptable: float = 0.25
    monsoon_months: tuple[int, ...] = (6, 7, 8, 9, 10, 11)

    # --- Phase 3 inference/persistence fields (analysis-only) ---
    bootstrap_n: int = 2000
    bootstrap_seed: int = 20260101
    block_size_px: int = 5
    ci_level: float = 0.90
    placebo_n: int = 200
    placebo_inside_fraction: float = 0.95
    placebo_baseline_caliper_std: float = 1.0
    min_post_seasons_trend: int = 3
    drop_threshold_ndvi: float = 0.05
    drop_probability: float = 0.90
    rain_confound_pp: float = 40.0
    mde_multiplier: float = 2.8

    # --- Addendum A: robust placebo calibration (analysis-only) ---
    # These are absolute baseline-index calipers used only to describe the
    # tight subset of already accepted pseudo-plots.  They are uncalibrated
    # starting values, not a classification threshold.
    placebo_tight_ndvi_abs: float = 0.05
    placebo_tight_bsi_abs: float = 0.03

    # --- Phase 4: pixel-level change detection (analysis-only) ---
    # All values are deliberately labelled uncalibrated starting points.  The
    # detector is descriptive evidence, not a legal or compliance verdict.
    change_min_consecutive: int = 3
    change_ndvi_drop: float = 0.10
    change_builtup_ndvi_drop: float = 0.08
    change_ndbi_rise: float = 0.05
    change_bsi_rise: float = 0.05
    change_z_min: float = 2.0
    change_sigma_floor: float = 0.02
    change_min_patch_px: int = 4
    change_min_baseline_obs: int = 2
    s1_support_vv_db: float = 1.0
    change_recovery_consecutive: int = 3
    change_pseudo_n: int = 200

    # --- Phase 4: descriptive cover-state mix (analysis-only) ---
    # Ordered NDVI thresholds: dense > moderate > sparse.  Bare soil and
    # built-up are checked by BSI and NDBI respectively.
    cover_ndvi_dense: float = 0.60
    cover_ndvi_moderate: float = 0.40
    cover_ndvi_sparse: float = 0.20
    cover_bare_bsi_min: float = 0.15
    cover_builtup_ndbi_min: float = 0.05

    # --- Phase 5A: verdict engine (analysis-only) ---
    # ALL verdict thresholds are uncalibrated starting values and are labelled
    # as such in every output that uses them.
    verdict_min_post_seasons: int = 2
    verdict_min_effect_ndvi: float = 0.03
    verdict_encroach_min_ha: float = 0.05
    verdict_encroach_min_fraction: float = 0.02
    verdict_area_discrepancy_field_pct: float = 25.0
    verdict_decline_requires_persist: bool = True
    verdict_conf_cap: float = 0.90
    verdict_min_control_quality: str = "acceptable"
    # Policy decisions (uncalibrated): only the latest complete season's rain
    # flag blocks on_track by default; P1 uses a recent-window positive share
    # rather than the all-season share.
    verdict_rain_gate_scope: str = "latest"
    verdict_recent_seasons: int = 3
    verdict_min_recent_positive_share: float = 0.66

    def __post_init__(self) -> None:
        if self.seasonal_window is None:
            object.__setattr__(
                self, "seasonal_window", {"start_md": "01-01", "end_md": "04-30"}
            )
        if not isinstance(self.seasonal_window, Mapping):
            raise ConfigError("seasonal_window must be an object.")
        unknown = set(self.seasonal_window) - {"start_md", "end_md"}
        if unknown:
            raise ConfigError(
                "Unknown seasonal_window key: %s" % sorted(unknown)[0]
            )
        start_md = _check_md(self.seasonal_window.get("start_md"), "seasonal_window.start_md")
        end_md = _check_md(self.seasonal_window.get("end_md"), "seasonal_window.end_md")
        if (int(start_md[:2]), int(start_md[3:])) > (
            int(end_md[:2]),
            int(end_md[3:]),
        ):
            raise ConfigError(
                "seasonal_window.start_md must be <= end_md; year-wrapping "
                "windows are not supported in Phase 1."
            )
        object.__setattr__(
            self, "seasonal_window", {"start_md": start_md, "end_md": end_md}
        )

        object.__setattr__(self, "resolution_m", _as_positive_float(self.resolution_m, "resolution_m"))
        if not self.bands:
            raise ConfigError("bands must not be empty.")
        bands = tuple(str(band).upper() for band in self.bands)
        allowed = {"B01", "B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B09", "B11", "B12"}
        bad = [band for band in bands if band not in allowed]
        if bad:
            raise ConfigError("Unknown Sentinel-2 band: %s" % bad[0])
        object.__setattr__(self, "bands", bands)
        object.__setattr__(
            self,
            "scene_cloud_cover_max",
            _as_positive_float(self.scene_cloud_cover_max, "scene_cloud_cover_max", allow_zero=True),
        )
        if not 0.0 <= float(self.scene_cloud_cover_max) <= 100.0:
            raise ConfigError("scene_cloud_cover_max must be between 0 and 100.")
        fraction = _as_positive_float(
            self.min_region_valid_fraction, "min_region_valid_fraction", allow_zero=True
        )
        if fraction > 1.0:
            raise ConfigError("min_region_valid_fraction must be between 0 and 1.")
        object.__setattr__(self, "min_region_valid_fraction", fraction)
        object.__setattr__(
            self, "min_plot_pixels", _as_positive_int(self.min_plot_pixels, "min_plot_pixels")
        )
        object.__setattr__(self, "control_inner_m", _as_positive_float(self.control_inner_m, "control_inner_m", allow_zero=True))
        object.__setattr__(self, "control_outer_m", _as_positive_float(self.control_outer_m, "control_outer_m"))
        if self.control_outer_m < self.control_inner_m:
            raise ConfigError("control_outer_m must be >= control_inner_m.")
        object.__setattr__(
            self,
            "acquisition_margin_m",
            _as_positive_float(self.acquisition_margin_m, "acquisition_margin_m", allow_zero=True),
        )
        object.__setattr__(self, "baseline_years", _as_positive_int(self.baseline_years, "baseline_years"))
        object.__setattr__(
            self, "canopy_closure_year", _as_positive_float(self.canopy_closure_year, "canopy_closure_year")
        )
        object.__setattr__(
            self,
            "area_discrepancy_warn_pct",
            _as_positive_float(self.area_discrepancy_warn_pct, "area_discrepancy_warn_pct", allow_zero=True),
        )
        if len(tuple(self.expected_region_bbox_lonlat)) != 4:
            raise ConfigError("expected_region_bbox_lonlat must have four values.")
        bbox = tuple(float(v) for v in self.expected_region_bbox_lonlat)
        west, south, east, north = bbox
        if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            raise ConfigError("expected_region_bbox_lonlat is not a valid bbox.")
        object.__setattr__(self, "expected_region_bbox_lonlat", bbox)
        object.__setattr__(
            self,
            "s2_earliest_reliable_date",
            _check_iso_date(self.s2_earliest_reliable_date, "s2_earliest_reliable_date"),
        )
        for field_name in (
            "planetary_computer_stac_url",
            "sentinel1_collection",
            "chirps_url_template",
            "hansen_version",
            "hansen_base_url",
        ):
            if not isinstance(getattr(self, field_name), str) or not getattr(self, field_name):
                raise ConfigError("%s must be a non-empty string." % field_name)
        object.__setattr__(
            self, "worldcover_year", _as_positive_int(self.worldcover_year, "worldcover_year")
        )
        if not isinstance(self.sentinel1_enabled, bool):
            raise ConfigError("sentinel1_enabled must be a boolean.")
        if not self.sentinel1_polarizations:
            raise ConfigError("sentinel1_polarizations must not be empty.")
        pols = tuple(str(p).lower() for p in self.sentinel1_polarizations)
        bad_pols = [p for p in pols if p not in {"vv", "vh"}]
        if bad_pols:
            raise ConfigError("Unsupported Sentinel-1 polarization: %s" % bad_pols[0])
        object.__setattr__(self, "sentinel1_polarizations", pols)
        if not isinstance(self.chirps_enabled, bool):
            raise ConfigError("chirps_enabled must be a boolean.")
        _CHIRPS_METHODS = ("erddap", "local", "chc_tif")
        if self.chirps_method not in _CHIRPS_METHODS:
            raise ConfigError(
                "chirps_method must be one of: %s." % ", ".join(_CHIRPS_METHODS)
            )
        if self.chirps_local_dir is not None and not isinstance(self.chirps_local_dir, str):
            raise ConfigError("chirps_local_dir must be null or a path string.")
        if not isinstance(self.chirps_erddap_url, str) or not self.chirps_erddap_url:
            raise ConfigError("chirps_erddap_url must be a non-empty string.")
        if not isinstance(self.chirps_erddap_variable, str) or not self.chirps_erddap_variable:
            raise ConfigError("chirps_erddap_variable must be a non-empty string.")
        # Fix 4: validate new multi-host/dataset config fields.
        if self.chirps_erddap_datasets is None:
            object.__setattr__(
                self,
                "chirps_erddap_datasets",
                (
                    {"id": "chirps20GlobalMonthlyP05", "kind": "monthly", "variable": "precip"},
                    {"id": "chirps20GlobalDailyP05", "kind": "daily", "variable": "precip"},
                ),
            )
        if not isinstance(self.chirps_erddap_hosts, (tuple, list)) or not self.chirps_erddap_hosts:
            raise ConfigError("chirps_erddap_hosts must be a non-empty list.")
        hosts = tuple(str(h) for h in self.chirps_erddap_hosts)
        if any(not h for h in hosts):
            raise ConfigError("chirps_erddap_hosts must contain non-empty strings.")
        object.__setattr__(self, "chirps_erddap_hosts", hosts)
        if not isinstance(self.chirps_erddap_datasets, (tuple, list)) or not self.chirps_erddap_datasets:
            raise ConfigError("chirps_erddap_datasets must be a non-empty list.")
        datasets = tuple(dict(d) for d in self.chirps_erddap_datasets)
        for ds in datasets:
            if not isinstance(ds.get("id"), str) or not ds["id"]:
                raise ConfigError("chirps_erddap_datasets entries must have a non-empty 'id'.")
            if ds.get("kind") not in ("monthly", "daily"):
                raise ConfigError(
                    "chirps_erddap_datasets[%s].kind must be 'monthly' or 'daily'." % ds.get("id")
                )
        object.__setattr__(self, "chirps_erddap_datasets", datasets)
        start_year = _as_positive_int(self.chirps_climatology_start_year, "chirps_climatology_start_year")
        end_year = _as_positive_int(self.chirps_climatology_end_year, "chirps_climatology_end_year")
        if start_year > end_year:
            raise ConfigError("chirps_climatology_start_year must be <= end year.")
        object.__setattr__(self, "chirps_climatology_start_year", start_year)
        object.__setattr__(self, "chirps_climatology_end_year", end_year)
        if not isinstance(self.hansen_enabled, bool):
            raise ConfigError("hansen_enabled must be a boolean.")
        object.__setattr__(self, "max_workers", _as_positive_int(self.max_workers, "max_workers"))
        object.__setattr__(
            self, "http_timeout_s", _as_positive_float(self.http_timeout_s, "http_timeout_s")
        )

        # --- Phase 2 analysis-only field validation ---
        object.__setattr__(self, "control_k", _as_positive_int(self.control_k, "control_k"))
        object.__setattr__(
            self,
            "control_caliper_std",
            _as_positive_float(self.control_caliper_std, "control_caliper_std"),
        )
        object.__setattr__(
            self,
            "control_min_pixels",
            _as_positive_int(self.control_min_pixels, "control_min_pixels"),
        )
        matched = _as_positive_float(
            self.control_min_matched_plot_fraction,
            "control_min_matched_plot_fraction",
            allow_zero=True,
        )
        if matched > 1.0:
            raise ConfigError("control_min_matched_plot_fraction must be between 0 and 1.")
        object.__setattr__(self, "control_min_matched_plot_fraction", matched)
        for field_name in ("control_exclude_water", "control_exclude_built_up"):
            if not isinstance(getattr(self, field_name), bool):
                raise ConfigError("%s must be a boolean." % field_name)
        object.__setattr__(
            self,
            "control_min_feature_sd",
            _as_positive_float(self.control_min_feature_sd, "control_min_feature_sd"),
        )
        object.__setattr__(
            self, "baseline_min_obs", _as_positive_int(self.baseline_min_obs, "baseline_min_obs")
        )
        object.__setattr__(
            self,
            "baseline_min_scenes",
            _as_positive_int(self.baseline_min_scenes, "baseline_min_scenes"),
        )
        object.__setattr__(
            self,
            "series_min_valid_pixels",
            _as_positive_int(self.series_min_valid_pixels, "series_min_valid_pixels"),
        )
        good = _as_positive_float(self.smd_good, "smd_good", allow_zero=True)
        acceptable = _as_positive_float(self.smd_acceptable, "smd_acceptable", allow_zero=True)
        if good > acceptable:
            raise ConfigError("smd_good must be <= smd_acceptable.")
        object.__setattr__(self, "smd_good", good)
        object.__setattr__(self, "smd_acceptable", acceptable)
        if not isinstance(self.monsoon_months, (tuple, list)):
            raise ConfigError("monsoon_months must be a list of month numbers.")
        months = tuple(int(month) for month in self.monsoon_months)
        if not months:
            raise ConfigError("monsoon_months must not be empty.")
        if any(month < 1 or month > 12 for month in months):
            raise ConfigError("monsoon_months must contain month numbers 1..12.")
        if len(set(months)) != len(months):
            raise ConfigError("monsoon_months must not contain duplicates.")
        object.__setattr__(self, "monsoon_months", months)

        # --- Phase 3 analysis-only field validation ---
        object.__setattr__(
            self, "bootstrap_n", _as_positive_int(self.bootstrap_n, "bootstrap_n")
        )
        if self.bootstrap_n < 2:
            raise ConfigError("bootstrap_n must be at least 2.")
        seed = _as_positive_int(self.bootstrap_seed, "bootstrap_seed", allow_zero=True)
        object.__setattr__(self, "bootstrap_seed", seed)
        object.__setattr__(
            self, "block_size_px", _as_positive_int(self.block_size_px, "block_size_px")
        )
        ci_level = _as_positive_float(self.ci_level, "ci_level")
        if not 0.0 < ci_level < 1.0:
            raise ConfigError("ci_level must be strictly between 0 and 1.")
        object.__setattr__(self, "ci_level", ci_level)
        object.__setattr__(
            self, "placebo_n", _as_positive_int(self.placebo_n, "placebo_n")
        )
        inside = _as_positive_float(
            self.placebo_inside_fraction,
            "placebo_inside_fraction",
        )
        if inside > 1.0:
            raise ConfigError("placebo_inside_fraction must be between 0 and 1.")
        object.__setattr__(self, "placebo_inside_fraction", inside)
        object.__setattr__(
            self,
            "placebo_baseline_caliper_std",
            _as_positive_float(
                self.placebo_baseline_caliper_std, "placebo_baseline_caliper_std"
            ),
        )
        minimum = _as_positive_int(
            self.min_post_seasons_trend, "min_post_seasons_trend"
        )
        if minimum < 2:
            raise ConfigError("min_post_seasons_trend must be at least 2.")
        object.__setattr__(self, "min_post_seasons_trend", minimum)
        object.__setattr__(
            self,
            "drop_threshold_ndvi",
            _as_positive_float(self.drop_threshold_ndvi, "drop_threshold_ndvi"),
        )
        probability = _as_positive_float(
            self.drop_probability, "drop_probability", allow_zero=True
        )
        if probability > 1.0:
            raise ConfigError("drop_probability must be between 0 and 1.")
        object.__setattr__(self, "drop_probability", probability)
        object.__setattr__(
            self,
            "rain_confound_pp",
            _as_positive_float(self.rain_confound_pp, "rain_confound_pp", allow_zero=True),
        )
        object.__setattr__(
            self,
            "mde_multiplier",
            _as_positive_float(self.mde_multiplier, "mde_multiplier"),
        )

        # --- Addendum A: robust placebo calibration ---
        object.__setattr__(
            self,
            "placebo_tight_ndvi_abs",
            _as_positive_float(
                self.placebo_tight_ndvi_abs,
                "placebo_tight_ndvi_abs",
                allow_zero=True,
            ),
        )
        object.__setattr__(
            self,
            "placebo_tight_bsi_abs",
            _as_positive_float(
                self.placebo_tight_bsi_abs,
                "placebo_tight_bsi_abs",
                allow_zero=True,
            ),
        )

        # --- Phase 4: pixel-level change detection ---
        consecutive = _as_positive_int(
            self.change_min_consecutive, "change_min_consecutive"
        )
        if consecutive < 1:
            raise ConfigError("change_min_consecutive must be at least 1.")
        object.__setattr__(self, "change_min_consecutive", consecutive)
        for field_name in (
            "change_ndvi_drop",
            "change_builtup_ndvi_drop",
            "change_ndbi_rise",
            "change_bsi_rise",
            "change_z_min",
            "change_sigma_floor",
        ):
            object.__setattr__(
                self,
                field_name,
                _as_positive_float(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self,
            "change_min_patch_px",
            _as_positive_int(self.change_min_patch_px, "change_min_patch_px"),
        )
        object.__setattr__(
            self,
            "change_min_baseline_obs",
            _as_positive_int(
                self.change_min_baseline_obs, "change_min_baseline_obs"
            ),
        )
        object.__setattr__(
            self,
            "s1_support_vv_db",
            _as_positive_float(
                self.s1_support_vv_db, "s1_support_vv_db", allow_zero=True
            ),
        )
        recovery = _as_positive_int(
            self.change_recovery_consecutive, "change_recovery_consecutive"
        )
        if recovery < 1:
            raise ConfigError("change_recovery_consecutive must be at least 1.")
        object.__setattr__(self, "change_recovery_consecutive", recovery)
        object.__setattr__(
            self,
            "change_pseudo_n",
            _as_positive_int(self.change_pseudo_n, "change_pseudo_n"),
        )

        # --- Phase 4: cover-state thresholds ---
        cover_values: dict[str, float] = {}
        for field_name in (
            "cover_ndvi_dense",
            "cover_ndvi_moderate",
            "cover_ndvi_sparse",
            "cover_bare_bsi_min",
            "cover_builtup_ndbi_min",
        ):
            value = float(getattr(self, field_name))
            if not math.isfinite(value) or not -1.0 <= value <= 1.0:
                raise ConfigError("%s must be in [-1, 1]." % field_name)
            cover_values[field_name] = value
            object.__setattr__(self, field_name, value)
        if not (
            cover_values["cover_ndvi_dense"]
            > cover_values["cover_ndvi_moderate"]
            > cover_values["cover_ndvi_sparse"]
        ):
            raise ConfigError(
                "cover_ndvi_dense must be > cover_ndvi_moderate > "
                "cover_ndvi_sparse."
            )

        # --- Phase 5A: verdict engine validation ---
        object.__setattr__(
            self,
            "verdict_min_post_seasons",
            _as_positive_int(self.verdict_min_post_seasons, "verdict_min_post_seasons"),
        )
        if self.verdict_min_post_seasons < 1:
            raise ConfigError("verdict_min_post_seasons must be at least 1.")
        object.__setattr__(
            self,
            "verdict_min_effect_ndvi",
            _as_positive_float(self.verdict_min_effect_ndvi, "verdict_min_effect_ndvi", allow_zero=True),
        )
        object.__setattr__(
            self,
            "verdict_encroach_min_ha",
            _as_positive_float(self.verdict_encroach_min_ha, "verdict_encroach_min_ha", allow_zero=True),
        )
        f = _as_positive_float(
            self.verdict_encroach_min_fraction, "verdict_encroach_min_fraction", allow_zero=True
        )
        if f > 1.0:
            raise ConfigError("verdict_encroach_min_fraction must be in [0, 1].")
        object.__setattr__(self, "verdict_encroach_min_fraction", f)
        object.__setattr__(
            self,
            "verdict_area_discrepancy_field_pct",
            _as_positive_float(
                self.verdict_area_discrepancy_field_pct,
                "verdict_area_discrepancy_field_pct",
                allow_zero=True,
            ),
        )
        if not isinstance(self.verdict_decline_requires_persist, bool):
            raise ConfigError("verdict_decline_requires_persist must be a boolean.")
        cap = _as_positive_float(self.verdict_conf_cap, "verdict_conf_cap")
        if not 0.0 < cap <= 1.0:
            raise ConfigError("verdict_conf_cap must be in (0, 1].")
        object.__setattr__(self, "verdict_conf_cap", cap)
        _CONTROL_QUALITY_LEVELS = ("good", "acceptable", "poor", "insufficient")
        if self.verdict_min_control_quality not in _CONTROL_QUALITY_LEVELS:
            raise ConfigError(
                "verdict_min_control_quality must be one of: %s."
                % ", ".join(_CONTROL_QUALITY_LEVELS)
            )
        rain_scope = str(self.verdict_rain_gate_scope)
        if rain_scope not in ("latest", "any"):
            raise ConfigError(
                "verdict_rain_gate_scope must be 'latest' or 'any'."
            )
        object.__setattr__(self, "verdict_rain_gate_scope", rain_scope)
        object.__setattr__(
            self,
            "verdict_recent_seasons",
            _as_positive_int(self.verdict_recent_seasons, "verdict_recent_seasons"),
        )
        recent_share = _as_positive_float(
            self.verdict_min_recent_positive_share,
            "verdict_min_recent_positive_share",
            allow_zero=True,
        )
        if recent_share > 1.0:
            raise ConfigError(
                "verdict_min_recent_positive_share must be in [0, 1]."
            )
        object.__setattr__(self, "verdict_min_recent_positive_share", recent_share)


    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready deep copy of the configuration."""
        payload = asdict(self)
        # asdict already turns tuples into tuples; JSON needs lists.
        return json.loads(json.dumps(payload, ensure_ascii=True))

    def acquisition_dict(self) -> dict[str, Any]:
        """Return only the acquisition-relevant fields, JSON-ready."""
        full = self.to_dict()
        return {name: copy.deepcopy(full[name]) for name in _ACQUISITION_FIELDS}

    def analysis_dict(self) -> dict[str, Any]:
        """Return only the Phase 2 analysis-relevant fields, JSON-ready."""
        full = self.to_dict()
        return {name: copy.deepcopy(full[name]) for name in _ANALYSIS_FIELDS}


def load_config(path: str | Path | None = None) -> AuditConfig:
    """Load defaults, optionally overridden by a JSON object.

    Unknown keys are errors. The override file may contain only the keys the
    caller wants to change; nested ``seasonal_window`` replaces the whole
    object rather than merging silently.
    """
    if path is None:
        return AuditConfig()
    source = Path(path)
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError("Config file not found: %s" % source) from exc
    except json.JSONDecodeError as exc:
        raise ConfigError("Config file is not valid JSON: %s (%s)" % (source, exc)) from exc
    if not isinstance(raw, dict):
        raise ConfigError("Config file must contain one JSON object.")
    allowed = {field.name for field in fields(AuditConfig)}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ConfigError("Unknown config key: %s" % unknown[0])
    return AuditConfig(**raw)


def config_hash(cfg: AuditConfig) -> str:
    """SHA-256 of the canonical full configuration."""
    return sha256_hex(canonical_json_bytes(cfg.to_dict()))


def acquisition_fingerprint(cfg: AuditConfig) -> str:
    """SHA-256 of only acquisition-relevant configuration fields."""
    return sha256_hex(canonical_json_bytes(cfg.acquisition_dict()))


def analysis_fingerprint(cfg: AuditConfig) -> str:
    """SHA-256 of only Phase 2 analysis-relevant configuration fields."""
    return sha256_hex(canonical_json_bytes(cfg.analysis_dict()))


# Process-local memo of the most recently computed inputs digest per
# (cache_key, analysis_fingerprint).  ``run_analysis`` registers the digest it
# computed so that the historical two-argument ``analysis_key`` call still
# resolves to the exact key that was written to disk.  Callers that need a
# pure, history-independent result should pass ``inputs_digest`` explicitly.
_INPUTS_DIGEST_MEMO: dict[tuple[str, str], str] = {}


def register_inputs_digest(cache_key: str, cfg: AuditConfig, inputs_digest: str) -> None:
    """Remember the inputs digest computed by an analysis run."""
    _INPUTS_DIGEST_MEMO[(str(cache_key), analysis_fingerprint(cfg))] = str(inputs_digest)


def analysis_key(
    cache_key: str,
    cfg: AuditConfig,
    inputs_digest: str | None = None,
) -> str:
    """First 16 hex characters of the Phase 4 analysis output key.

    The canonical payload is ``{cache_key, analysis_fingerprint, phase: 4,
    inputs_digest}``.  When ``inputs_digest`` is omitted, the value registered
    by the most recent in-process analysis run is used; if no run has happened,
    the digest key is omitted.  This keeps the historical two-argument helper
    working while making the on-disk key depend on the input files.
    """
    if inputs_digest is None:
        inputs_digest = _INPUTS_DIGEST_MEMO.get(
            (str(cache_key), analysis_fingerprint(cfg))
        )
    payload: dict[str, Any] = {
        "cache_key": str(cache_key),
        "analysis_fingerprint": analysis_fingerprint(cfg),
        "phase": 4,
    }
    if inputs_digest is not None:
        payload["inputs_digest"] = str(inputs_digest)
    return sha256_hex(canonical_json_bytes(payload))[:16]
