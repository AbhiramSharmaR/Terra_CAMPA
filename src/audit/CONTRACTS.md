# Frozen contracts (Phase 1)

Later phases and downstream tools depend on these shapes. Treat them as
versioned interfaces: additive fields are allowed where noted, but existing
names, meanings and enum values must not change without a schema-version bump.

Every example under `src/audit/examples/` is validated by the test suite with
the same validator used by the pipeline.

## 2.1 PlotInput (`plot.json`), `schema_version` `"1.0"`

`plot.json` is the only tracked input. It contains a boundary reference or an
inline geometry, the plantation start date and the audit end date.

```json
{
  "schema_version": "1.0",
  "plot_id": "kolar_demo_01",
  "name": "Human readable name",
  "boundary": {"path": "boundary.geojson"},
  "plantation_start_date": "2021-07-15",
  "audit_end_date": "2025-04-30",
  "reported_area_ha": 4.2,
  "synthetic": false,
  "source_note": "where the planting date and boundary came from",
  "expected_verdict": null,
  "metadata": {}
}
```

`boundary` has exactly one of:

* `path` - GeoJSON, KML, KMZ or shapefile. Relative paths resolve against the
  folder containing `plot.json`.
* `geometry` - an inline GeoJSON `Polygon` or `MultiPolygon` in EPSG:4326.

Rules:

* `plot_id` matches `^[a-z0-9][a-z0-9_-]{2,63}$`.
* Dates are strict ISO `YYYY-MM-DD`; start is strictly before end.
* `reported_area_ha` is optional (`null` allowed) and must be `> 0` when present.
* `synthetic` is a boolean and defaults to `false`.
* `expected_verdict` is `null` or one of `VERDICT_STATES`.
* Unknown top-level keys are an error naming the key. Put free-form content
  under `metadata`.
* A non-synthetic plot with an empty `source_note`, or an audit end less than
  365 days after planting, produces a warning but is accepted.

Code: `schemas.PlotInput`, `schemas.validate_plot_input_dict`.

Example: [`examples/plot_input.example.json`](examples/plot_input.example.json).
The example uses inline geometry so it is self-contained; the tracked smoke-test
plot uses the `path` form at `plots/_example/plot.json`.

## 2.2 Enumerations

```python
VERDICT_STATES = ("on_track", "needs_field_verification", "likely_non_compliant")
PHASE_MODES = ("greening_trajectory", "canopy_closure")
SOURCE_STATUS = ("ok", "failed", "skipped")
```

These constants live in `src/audit/schemas.py` and are re-exported from
`src/audit/__init__.py`.

GeoSpectra class IDs are not redefined by the audit package. They are imported
from `src/data/download_data.py`: 0 water, 1 urban, 2 forest, 3 agriculture,
4 bare, 255 ignore. The audit package uses the existing `WORLDCOVER_TO_GEOSPECTRA`,
`IGNORE_CLASS` and `SCL_VALID_CLASSES` definitions directly.

## 2.3 BoundaryReport (`boundary_report.json`)

Written next to `boundary.geojson` in `data/audit/<plot_id>/`.

Keys, in order:

```text
plot_id, source_format, source_crs, source_sha256, n_input_features, n_parts,
geometry_was_invalid, repairs_applied, utm_epsg, area_ha, area_ha_utm,
area_geodesic_vs_utm_diff_pct, area_pixels_10m, perimeter_m, centroid_lonlat,
bbox_lonlat, bbox_utm, small_plot_flag, small_plot_threshold_pixels,
pixel_statistics_supported, reported_area_ha, area_discrepancy_pct,
boundary_sha256, hash_spec, warnings
```

* `source_format` is one of `geojson`, `kml`, `shapefile`, `inline`.
* `source_crs` is the original file CRS where it can be determined, otherwise
  `EPSG:4326` (inline geometry is always treated as EPSG:4326).
* `source_sha256` is the SHA-256 of the raw file bytes, or `null` for inline
  geometry.
* `area_ha` is geodesic and authoritative. `area_ha_utm` is the projected UTM
  area used for pixel counts. `area_pixels_10m = area_ha_utm * 10000 / 100`.
* `small_plot_flag` is true when `area_pixels_10m < min_plot_pixels`;
  `pixel_statistics_supported` is its inverse.
* `area_discrepancy_pct = (area_ha - reported_area_ha) / reported_area_ha * 100`
  and is `null` when no reported area was supplied.
* `bbox_lonlat` is `[west, south, east, north]`; `bbox_utm` is
  `[left, bottom, right, top]`.
* `hash_spec` records the exact boundary-hash rule from 2.4.

Code: `schemas.BoundaryReport`, `schemas.validate_boundary_report`.

Example: [`examples/boundary_report.example.json`](examples/boundary_report.example.json).

`boundary.geojson` is a single GeoJSON `Feature` in EPSG:4326 with
`properties.plot_id` and `properties.boundary_sha256`.

## 2.4 Boundary hash (tamper-evidence foundation)

`boundary_sha256` is the SHA-256 of the repaired EPSG:4326 geometry after:

1. `shapely.normalize` (canonical vertex order and ring orientation),
2. every coordinate rounded to 7 decimal degrees,
3. compact UTF-8 JSON with sorted keys and ASCII escaping.

The hash is invariant to the starting vertex, ring orientation and coordinate
noise below `1e-7` degrees. It changes when a vertex moves by `1e-5` degrees.

Public helpers in `hashing.py`:

* `canonical_json_bytes(obj) -> bytes`
* `sha256_hex(bytes) -> str`
* `sha256_file(path) -> str`
* `boundary_geometry_sha256(geometry_wgs84) -> str`

Example from the synthetic plot:

```json
{
  "boundary_sha256": "05c912e067299a78217f3b7ffabf7cf5bed8088ab55a25ff243280e20ff56d2a",
  "hash_spec": "SHA-256 over UTF-8 compact JSON (sorted keys, no whitespace, ensure_ascii) of shapely.normalize(repaired_geometry_wgs84) with every coordinate rounded to 7 decimal degrees. Normalisation removes vertex-start and ring-orientation effects; 7 decimals makes the hash invariant to sub-1e-7 degree noise while a 1e-5 degree shift changes it."
}
```

## 2.5 GridSpec (`grid.json`)

```json
{
  "epsg": 32643,
  "transform": [10.0, 0.0, 779900.0, 0.0, -10.0, 1424280.0],
  "width": 461,
  "height": 461,
  "resolution_m": 10.0,
  "bounds_utm": [779900.0, 1419670.0, 784510.0, 1424280.0]
}
```

Bounds are snapped OUTWARD to multiples of `resolution_m` in UTM, so pixels
align with Sentinel-2's native 10 m grid. The grid covers the plot bbox plus
`control_outer_m + acquisition_margin_m` on every side.

Code: `schemas.GridSpec`, `schemas.validate_grid_spec`,
`cache.build_grid_spec`.

Example: [`examples/grid.example.json`](examples/grid.example.json).

## 2.6 Scene stack (`s2/index.json`)

```json
{
  "schema_version": "1.0",
  "grid_ref": "../grid.json",
  "bands": ["B02", "B03", "B04", "B08", "B11", "B12"],
  "storage": "uint16 surface reflectance x 10000, nodata 0, invalid pixels (SCL-masked) = 0, valid pixels clipped to >= 1",
  "scl_valid_classes": [4, 5, 6],
  "search": {
    "start": "2022-01-01",
    "end": "2023-04-30",
    "cloud_cover_max": 40.0,
    "max_scenes": null,
    "scenes_discovered": 1,
    "scenes_after_cloud_filter": 1,
    "duplicate_scenes_discarded": 0,
    "unique_scenes_retained": 1,
    "discarded_scenes": []
  },
  "scenes": [
    {
      "scene_id": "S2B_43PGM_20230105_0_L2A",
      "datetime_utc": "2023-01-05T05:02:09Z",
      "platform": "sentinel-2b",
      "mgrs_tile": "43PGM",
      "cloud_cover_scene": 8.5,
      "processing_baseline": "04.00",
      "offset_dn": 1000,
      "offset_source": "fallback",
      "file": "S2B_43PGM_20230105_0_L2A.tif",
      "valid_fraction_region": 0.93,
      "valid_fraction_plot": 0.97,
      "skipped": false,
      "skip_reason": null
    }
  ]
}
```

Rules:

* `scenes` is sorted by `(datetime_utc, scene_id)`.
* `offset_source` is `metadata` or `fallback`.
* A scene whose `valid_fraction_region` is below
  `cfg.min_region_valid_fraction` is listed with `skipped: true`, a
  `skip_reason`, and `file: null`; no scene raster is written.
* `search.scenes_after_max_scenes` is an additive field recorded by the
  implementation so a debug-limited run is distinguishable from a full run.
* Each scene GeoTIFF is tiled, deflate-compressed uint16 with band
  descriptions, nodata 0, invalid pixels 0 and valid pixels clipped to `>= 1`.

Code: `schemas.validate_s2_index`, `sources.sentinel2.assemble_index`.

Example: [`examples/s2_index.example.json`](examples/s2_index.example.json).

## 2.7 Series table (defined now, produced in Phase 2)

Long-format CSV columns, constant `SERIES_COLUMNS`:

```text
plot_id, scene_id, datetime_utc, date, platform, mgrs_tile, region,
ndvi_mean, ndvi_p10, ndvi_p50, ndvi_p90, bsi_mean, ndbi_mean,
valid_fraction, n_valid_pixels, n_region_pixels
```

`region` is `plot` or `control`. Numeric fields must be finite. The validator
uses only the standard library and `csv`.

Code: `schemas.SERIES_COLUMNS`, `schemas.validate_series_rows`.

Example: [`examples/series_rows.example.csv`](examples/series_rows.example.csv).

## 2.8 AuditResult skeleton (`audit_result.json`), `schema_version` `"1.0"`

Top-level keys, in order:

```text
schema_version, plot, boundary, run, data, baseline, trajectory, control,
inference, persistence, encroachment, verdict, provenance, limitations
```

* `plot` is the validated PlotInput summary; `boundary` is the BoundaryReport.
* `run` is `{run_id, generated_utc, code_commit, code_dirty, config_hash,
  model_version, phase_completed}`. `model_version` is `null` in Phase 1 and
  `phase_completed` is `1`.
* `data` is `{cache_key, acquisition_manifest_ref, scene_ids, sources_status}`.
  `sources_status` maps source names to `SOURCE_STATUS`.
* `baseline`, `trajectory`, `control`, `inference`, `persistence`,
  `encroachment`, `provenance` are `null` until their phases fill them.
* `verdict` is `null` or
  `{state, confidence, phase_mode, evidence: [{type, statement, value, refs}]}`.
* `limitations` is a list of strings, pre-filled with the two Phase 1
  statements about 10 m resolution and field verification.

Code: `schemas.new_audit_result_skeleton`, `schemas.validate_audit_result`.

Example: [`examples/audit_result.example.json`](examples/audit_result.example.json).

## 2.8b Rainfall CSV (`rainfall/chirps_monthly.csv`)

Columns (frozen contract — do not add, rename or reorder without a schema-version bump):

```
year,month,precip_mm,n_pixels,source
```

* `year`: integer calendar year.
* `month`: integer 1–12.
* `precip_mm`: float, 4 decimal places; mean over the CHIRPS cells selected for
  the plot (see below). NaN / −9999 values are excluded before averaging.
* `n_pixels`: integer; number of valid CHIRPS cells used in the mean.
* `source`: string; for the `erddap` method this is always
  `"CHIRPS-2.0 monthly via NOAA ERDDAP chirps20GlobalMonthlyP05"`.
  For `local` it is `"local:<filename>"`. For `chc_tif` it is
  `"download:<filename>"`.

Rows are sorted by `(year, month)`. Written with `lineterminator="\n"`.

Phase 2 additionally requests the 12 calendar months immediately before the
acquisition-window start. They make the previous calendar-year monsoon
available for `rain_prev_monsoon_mm` in the annual summary. A Phase 1 CSV that
lacks those months is therefore considered incomplete and is refetched; the
sidecar and within-coverage rules are unchanged.

### CHIRPS configuration keys (additive — not cache-breaking)

The three ERDDAP-specific config keys are **outside** `_ACQUISITION_FIELDS` and
therefore do **not** change the acquisition fingerprint or the cache key:

| Key | Default | In fingerprint? | Notes |
|---|---|---|---|
| `chirps_method` | `"erddap"` | ✗ | `"erddap"`, `"local"`, or `"chc_tif"` |
| `chirps_erddap_url` | `"https://coastwatch.pfeg.noaa.gov/erddap/griddap/chirps20GlobalMonthlyP05"` | ✗ | griddap base URL |
| `chirps_erddap_variable` | `"precip"` | ✗ | griddap variable name |

The existing keys (`chirps_enabled`, `chirps_url_template`, `chirps_local_dir`,
`chirps_climatology_start_year`, `chirps_climatology_end_year`) remain in the
acquisition fingerprint and are unchanged.

### ERDDAP method details dict (erddap method only)

When `chirps_method == "erddap"`, the `sources.chirps.details` dict in the
manifest includes:

```json
{
  "method": "erddap",
  "erddap_url": "https://coastwatch.pfeg.noaa.gov/erddap/griddap/chirps20GlobalMonthlyP05",
  "variable": "precip",
  "coverage_end": "2025-02-01T00:00:00Z",
  "months_requested": 16,
  "months_retrieved": 16,
  "months_beyond_coverage": [],
  "cells_used": [{"lat": 12.875, "lon": 77.625}],
  "nearest_cell_fallback": false,
  "retrieved_utc": "2026-01-01T00:00:00Z",
  "missing_months": [],
  "csv": "…/rainfall/chirps_monthly.csv"
}
```

`months_beyond_coverage` lists `{year, month}` objects for months that fall
after `coverage_end`; these are **not** errors and do not affect `status`.

### Limitations and known constraints

* **ERDDAP mirror stale after 2025-02**: `time_coverage_end = 2025-02-01T00:00:00Z`
  as of last verified check. Months after that are silently excluded; a warning
  is written to `manifest.warnings`:
  `"CHIRPS rainfall unavailable after <date>; rainfall adjustment cannot cover those seasons."`
* **CHIRPS v2 production ends after December 2026**. CHIRPS v3 is not
  integrated in Phase 1.
* The `chc_tif` method downloads from `data.chc.ucsb.edu`, which has been
  observed to return HTTP 404 (older months) and HTTP 403 (recent months) for
  automated requests. It aborts after 3 consecutive 4xx responses. Use
  `erddap` (default) or `local` instead.

## 2.9 Acquisition manifest (`acquisition_manifest.json`)

The manifest is written LAST in a cache directory. Its presence means the
cache is complete.

```json
{
  "schema_version": "1.0",
  "plot_id": "example",
  "cache_key": "<full sha256>",
  "created_utc": "2026-01-01T00:00:00Z",
  "code_commit": "unknown",
  "code_dirty": null,
  "config_hash": "<sha256>",
  "acquisition_fingerprint": "<sha256>",
  "boundary_sha256": "<sha256>",
  "window": {"start": "2022-01-01", "end": "2023-04-30"},
  "grid": {"epsg": 32643, "transform": [10.0, 0.0, 779900.0, 0.0, -10.0, 1424280.0], "width": 461, "height": 461, "resolution_m": 10.0, "bounds_utm": [779900.0, 1419670.0, 784510.0, 1424280.0]},
  "max_scenes": null,
  "sources": {
    "sentinel2": {"status": "ok", "error": null, "n_items": 1, "dir": "cache/<key16>/s2", "details": {}},
    "worldcover": {"status": "ok", "error": null, "n_items": 1, "dir": "cache/<key16>/worldcover", "details": {}},
    "sentinel1": {"status": "skipped", "error": null, "n_items": 0, "dir": null, "details": {"reason": "not requested"}},
    "chirps": {"status": "ok", "error": null, "n_items": 16, "dir": "cache/<key16>/rainfall", "details": {}},
    "hansen": {"status": "ok", "error": null, "n_items": 1, "dir": "cache/<key16>/hansen", "details": {}}
  },
  "warnings": []
}
```

`plot_mask` is an additive implementation field:

```json
"plot_mask": {"all_touched": false, "n_pixels": 400}
```

It records whether the tiny-plot `all_touched=True` fallback was used and how
many pixels the mask contains. `dir` values are informational; paths are
relative to the cache directory in the example.

Code: `schemas.validate_acquisition_manifest`,
`acquisition.prepare_plot`.

Example: [`examples/acquisition_manifest.example.json`](examples/acquisition_manifest.example.json).

## 2.10 Failure policy

* Sentinel-2 failure is FATAL: `prepare_plot` raises, the CLI exits nonzero, and
  no `acquisition_manifest.json` is left behind. The manifest is deleted before
  a new run starts so an old completion marker can never survive a fatal
  failure.
* WorldCover, Sentinel-1, CHIRPS and Hansen failures are NON-FATAL. Each adapter
  returns `{"status": "failed", "error": "<Type>: <message>", ...}`, the
  orchestration continues, and a warning is appended to the manifest. A partial
  CHIRPS month failure therefore records `status: "failed"` while keeping the
  months that did succeed in `rainfall/chirps_monthly.csv`.
* **CHIRPS beyond-coverage months are not failures.** When `chirps_method ==
  "erddap"`, months after `time_coverage_end` are skipped without a request.
  They are recorded in `details.months_beyond_coverage` and a warning is added
  to `manifest.warnings`. The source status remains `"ok"` as long as no
  within-coverage month fails. Only within-coverage failures set
  `status: "failed"`.
* HTTP 4xx responses from ERDDAP trigger immediate failure (no retry). HTTP
  5xx and network errors are retried up to 3 times with exponential backoff.
  The `chc_tif` method aborts after 3 consecutive 4xx responses.
* Requested sources that succeed are reused on a later run unless `overwrite`
  is set. Requested sources that failed are retried; successful sources are
  reused.
* Sources not requested are recorded as `status: "skipped"` with
  `details.reason = "not requested"`.

# Phase 2 analysis contracts (additive)

Phase 2 consumes a completed Phase 1 cache and writes descriptive (not
inferential) time series, a baseline-matched control, seasonal composites, an
annual summary with rainfall context, a chart, and an analysis manifest. It
does not compute confidence intervals, rainfall adjustment, persistence,
breakpoints, classification, encroachment or verdicts.

## 2.11 Analysis fingerprint, key and output folder

Phase 2 fields are outside the acquisition fingerprint, so changing them never
invalidates a Phase 1 cache. They are inside `analysis_fingerprint` and
therefore change the analysis folder.

Fields in `analysis_fingerprint`:

```
control_k, control_caliper_std, control_min_pixels,
control_min_matched_plot_fraction, control_exclude_water,
control_exclude_built_up, control_min_feature_sd, baseline_min_obs,
baseline_min_scenes, series_min_valid_pixels, smd_good, smd_acceptable,
monsoon_months, control_inner_m, control_outer_m, seasonal_window,
baseline_years, canopy_closure_year, min_plot_pixels
```

```
analysis_key = sha256(canonical_json({
  "cache_key": "<full phase-1 cache key>",
  "analysis_fingerprint": "<sha256>",
  "phase": 3,
  "inputs_digest": "<sha256 of the lightweight inputs>"
}))[:16]
```

`phase` is `3` even when `run_analysis(..., phase=2)` is used, so an existing
folder can be upgraded in place. `inputs_digest` is omitted only by the pure
two-argument `analysis_key(cache_key, cfg)` helper before any run has registered
its digest. See contract 2.22 for the digest definition and for the historical
two-argument compatibility rule.

Outputs are written under:

```
data/audit/<plot_id>/analysis/<analysis_key>/
```

`data/audit/<plot_id>/audit_result.json` is rewritten in place.

Code: `config.analysis_dict`, `config.analysis_fingerprint`,
`config.analysis_key`.

## 2.12 Baseline features

`baseline/baseline_features.tif` is float32 on the Phase 1 grid with three
bands whose descriptions are exactly:

```
ndvi_median, bsi_median, n_obs
```

Each pixel is the median over valid observations inside the baseline seasons.
A pixel needs `baseline_min_obs` valid observations; otherwise all three values
are NaN. The file uses `nodata = NaN`.

`baseline/baseline_summary.json`:

```json
{
  "seasons": [{"year": 2021, "start": "2021-01-01", "end": "2021-04-30"}],
  "n_scenes": 2,
  "ndvi_mean": 0.31,
  "ndvi_p10": 0.30,
  "ndvi_p50": 0.31,
  "ndvi_p90": 0.32,
  "bsi_mean": 0.12,
  "ndbi_mean": -0.05,
  "valid_plot_pixels": 400,
  "reliability": "ok"
}
```

`reliability` is `"unavailable"` with no scenes or no valid plot pixels,
`"thin"` below `baseline_min_scenes`, and `"ok"` otherwise.

Code: `baseline.build_baseline`, `baseline.read_baseline_features`.

## 2.13 Control pixels and report

Selection is deterministic: plot pixels are matched to their
`control_k` nearest ring candidates in standardised `(NDVI, BSI)` space, with
a caliper of `control_caliper_std` and a deterministic lowest-flat-index
tie-break. No randomness is used. Water, built-up, other-plot and
baseline-invalid ring pixels are excluded.

`control/control_pixels.tif` is uint8 with description `control_class`:

| Code | Meaning |
|---|---|
| 0 | outside / unused |
| 1 | selected control |
| 2 | candidate (not selected) |
| 3 | water exclusion |
| 4 | built-up exclusion |
| 5 | other plot exclusion |
| 6 | baseline-invalid exclusion |
| 7 | plot |

`control/control_report.json`:

```json
{
  "plot_id": "example",
  "method": "knn_baseline_matched",
  "ring_inner_m": 500.0,
  "ring_outer_m": 2000.0,
  "k": 5,
  "caliper_std": 1.0,
  "n_ring_pixels": 0,
  "exclusions": {
    "water": 0,
    "built_up": 0,
    "other_plot": 0,
    "invalid_baseline": 0
  },
  "n_candidates": 0,
  "n_selected": 0,
  "n_plot_pixels_valid": 0,
  "matched_plot_fraction": 0.0,
  "smd_before": {"ndvi": null, "bsi": null},
  "smd_after": {"ndvi": null, "bsi": null},
  "quality": "acceptable",
  "warnings": []
}
```

`quality` is one of `good`, `acceptable`, `poor`, `insufficient`.
`control/control.geojson` is a WGS84 Feature (or an empty FeatureCollection)
for visual reference only.

Code: `control.select_control`, `control.match_candidates`.

## 2.14 Sentinel-2 series (`series/s2_series.csv`)

One row per written scene and region (`plot`, `control`), sorted by
`(datetime_utc, scene_id, region)`. Columns are exactly
`schemas.SERIES_COLUMNS` (contract 2.7). A scene with fewer than
`series_min_valid_pixels` valid pixels keeps its row with empty optional
statistics; `n_valid_pixels`, `n_region_pixels` and `valid_fraction` remain
numeric. The validator therefore allows empty `ndvi_*`, `bsi_mean` and
`ndbi_mean` but still requires other numeric columns to be finite.

Series cover every written scene in the acquisition window, including scenes
outside any seasonal window. Skipped scenes never appear.

Code: `timeseries.build_s2_series`, `timeseries.write_s2_series`.

## 2.15 Sentinel-1 series (`series/s1_series.csv`)

One row per Sentinel-1 scene and region, sorted the same way. Columns:

```
plot_id, scene_id, datetime_utc, date, platform, orbit_state,
relative_orbit, region, vh_mean_db, vh_p50_db, vv_mean_db, vv_p50_db,
vhvv_mean_db, valid_fraction, n_valid_pixels, n_region_pixels
```

Mean power is computed in linear gamma0 and then converted with
`10 * log10`; dB values are `NaN` when no valid pixels exist. Orbit columns
prevent mixing geometries from different relative orbits. If the Sentinel-1
source is not `ok`, the file is omitted and a warning is recorded.

Code: `timeseries.build_s1_series`, `timeseries.write_s1_series`.

## 2.16 Seasonal composites (`composites/season_<year>.tif`)

One float32 GeoTIFF per baseline and audit season with bands whose
descriptions are exactly `ndvi, bsi, ndbi, n_obs`. Each index is computed from
the per-pixel median reflectance of valid scenes in that season, not by
averaging indices. `nodata = NaN`; `n_obs` is the number of valid scenes per
pixel. Seasons with no scenes are listed in the run warnings and produce no
file.

Code: `timeseries.build_composites`, `timeseries.median_composite_indices`.

## 2.17 Annual summary (`series/annual_summary.csv`)

One row per season and region (`plot`, `control`), sorted by
`(season_start, region)`. Columns are exactly
`schemas.ANNUAL_SUMMARY_COLUMNS`:

```
plot_id, season_year, season_start, season_end, is_baseline, complete,
phase_mode, years_since_planting, region, ndvi_mean, ndvi_p10, ndvi_p50,
ndvi_p90, bsi_mean, ndbi_mean, n_scenes_used, median_nobs,
n_valid_pixels, n_region_pixels, rain_window_mm, rain_window_anom_pct,
rain_prev_monsoon_mm, rain_prev_monsoon_anom_pct
```

Rainfall is descriptive context only; it is not used to adjust NDVI. A
climatology value of exactly zero is treated as unavailable to avoid division
by zero. `window_anom_pct` is `100 * (window_mm - climatology) / climatology`
for the same calendar months over the climatology years. The previous monsoon
sums `monsoon_months` in the calendar year before the season start.

Code: `timeseries.build_annual_summary`,
`timeseries.write_annual_summary`, `timeseries.rainfall_for_season`.

## 2.18 Analysis manifest (`analysis_manifest.json`)

Written LAST in an analysis folder and is the completion marker.

```json
{
  "schema_version": "1.0",
  "plot_id": "example",
  "cache_key": "<full phase-1 cache key>",
  "analysis_fingerprint": "<sha256>",
  "analysis_key": "<16 hex>",
  "code_commit": "unknown",
  "code_dirty": null,
  "config_hash": "<sha256>",
  "generated_utc": "2026-01-01T00:00:00Z",
  "counts": {
    "scenes_used": {"sentinel2": 2, "sentinel1": 1},
    "rows": {"s2_series": 4, "s1_series": 2, "annual_summary": 2}
  },
  "file_hashes": {"baseline/baseline_features.tif": "<sha256>"},
  "sources_status": {"sentinel2": "ok", "worldcover": "ok", "sentinel1": "ok", "chirps": "ok", "hansen": "skipped"},
  "warnings": []
}
```

`file_hashes` covers every output file except the manifest itself, keyed by a
forward-slash relative path. The inspector verifies every hash, the series
sort order and every scene id against the Phase 1 index.

Code: `build_series.run_analysis`, `build_series.verify_analysis_manifest`,
`inspect_analysis.inspect_analysis`.

## 2.19 Chart and failure isolation (`charts/trajectory.png`)

Four descriptive panels: Sentinel-2 NDVI (with baseline-season context),
plot-minus-control NDVI, one Sentinel-1 orbit's VH, and CHIRPS monthly
rainfall. Matplotlib is imported lazily with the `Agg` backend. Rendering runs
in a child process so a hard C-level crash in Matplotlib/NumPy/GDAL becomes a
`CHART_FAILED: ...` warning instead of terminating the analysis. The file is
written to a temporary sibling and `os.replace`d on success. A missing chart
with a recorded `CHART_FAILED` warning is not an inconsistency.

Code: `charts.render_trajectory_chart`, `charts.make_trajectory_chart`,
`chart_worker`.

## 2.20 Inspector

```
python -m src.audit.inspect_analysis data/audit/<plot_id>
```

Selects the newest analysis manifest by `generated_utc`, verifies all file
hashes, checks series sort order and scene references, and prints baseline,
control and annual tables. Exit codes: `0` consistent, `1` inconsistency, `2`
no usable analysis. It never uses the network.

## 2.21 Phase 2 failure policy and limitations

* A missing or non-`ok` Sentinel-2 acquisition manifest is FATAL for Phase 2.
* WorldCover, Sentinel-1 and CHIRPS degradation is non-fatal; affected outputs
  are omitted or written with empty statistics and a warning is recorded.
* A chart crash is isolated in a subprocess and recorded as a warning.
* Analysis is recomputed when the manifest is absent, invalid, has a hash
  mismatch, or `--overwrite` is passed. A complete manifest returns
  `up_to_date` without rewriting files.
* `--dry-run` reads JSON/CSV metadata only, prints the plan and writes nothing.
* All writes are atomic (temporary sibling then `os.replace`). Row-block
  processing keeps composite memory bounded.
* No confidence intervals, rainfall adjustment, persistence, breakpoints,
  classification, encroachment or verdicts are produced in Phase 2.

# Phase 3 inference and persistence contracts (additive)

Phase 3 consumes the Phase 2 baseline, control pixels and seasonal composites
and adds a seasonal difference-in-differences (DiD) estimator with a spatial
block bootstrap, a spatial placebo, a pre-trend check, persistence statistics,
a Hansen context summary, two CSV tables, one JSON file and an inference chart.
It is deliberately descriptive and decision-support only: it does not produce a
classification, encroachment metric or legal verdict.

All Phase 3 configuration fields are outside the acquisition fingerprint and
inside `analysis_fingerprint`. Changing them never invalidates a Phase 1 cache.

## 2.22 Input digests, staleness and the analysis key

Every analysis records the exact lightweight inputs it read. The lightweight
set is:

```
cache/<key16>/acquisition_manifest.json
cache/<key16>/s2/index.json
cache/<key16>/s1/index.json
cache/<key16>/rainfall/chirps_monthly.csv
cache/<key16>/plot_mask.tif
cache/<key16>/worldcover/worldcover_gs.tif
cache/<key16>/hansen/hansen_gfc.tif
boundary.geojson
```

Paths are forward-slash relative to the plot directory, so a moved analysis
folder still verifies. A missing file is recorded with a `null` hash; a later
appearance therefore changes the digest.

```
inputs_digest = sha256(canonical_json(sorted([[relative_path, sha256|null]])))
```

The unscene SHA-256 values live in the analysis manifest under
`input_hashes`, and the individual scene files used by the phase live under
`scene_files`:

```json
{
  "cache/<key16>/s2/<scene>.tif": {
    "sha256": "<sha256>",
    "size": 1528,
    "mtime_ns": 1796462374139400800
  }
}
```

A sidecar `analysis/_input_hash_cache.json` caches `(size, mtime_ns)` to
SHA-256 so repeated runs do not re-hash large scenes. A cache error is ignored;
it only costs time. `analysis_manifest.json` gains:

```json
{
  "phase": 3,
  "inputs_digest": "<sha256>",
  "input_hashes": {"<relative path>": "<sha256 or null>"},
  "scene_files": {"<relative path>": {"sha256": "...", "size": 0, "mtime_ns": 0}}
}
```

A run is `up_to_date` only when all output hashes verify, the manifest phase is
at least the requested phase, the lightweight digest still matches, and every
recorded scene still has the same size, mtime and SHA-256. Any change selects a
new analysis folder because the digest is part of `analysis_key`.

`analysis_key(cache_key, cfg)` remains callable with two arguments for
backward compatibility. The most recent in-process run registers its digest in
a process-local memo, so the two-argument helper resolves to the same key that
was written to disk. A caller that needs a history-independent answer must pass
`inputs_digest` explicitly.

Code: `inputs.collect_lightweight_hashes`, `inputs.verify_lightweight_inputs`,
`inputs.verify_scene_inputs`, `config.register_inputs_digest`,
`build_series._analysis_is_current`.

## 2.23 Seasonal DiD (`series/did_seasons.csv`)

One row per complete post-planting season with a composite. Columns are exactly
`schemas.DID_COLUMNS`:

```
plot_id, season_year, years_since_planting, phase_mode,
n_plot_pixels, n_control_pixels, n_plot_blocks, n_control_blocks,
plot_change, control_change, did, se, ci_low, ci_high, p_boot_gt0,
bsi_did, bsi_ci_low, bsi_ci_high, mde_80, placebo_n_used, placebo_p,
rain_anom_diff_pp, rain_confounded
```

Definitions:

* `change = composite_index - baseline_index` per pixel, only where both are
  finite and `n_obs >= 1`.
* `did = mean(plot change) - mean(control change)`.
* Blocks are grid-aligned `block_size_px` squares (5 px = 50 m at 10 m).
  Plot and control blocks are resampled independently with replacement.
  Group means use `sum(block sums) / sum(block counts)`, so unequal block sizes
  remain weighted correctly.
* `se` is the sample standard deviation of the bootstrap draws.
  `ci_low`/`ci_high` are the percentile interval at `ci_level`.
  `p_boot_gt0` is the share of finite draws strictly above zero.
* Fewer than three blocks in either group makes `se`, `ci_low`, `ci_high` and
  `p_boot_gt0` null and records a warning. `did` itself is still reported.
* `mde_80 = mde_multiplier * se` (a normal-approximation minimum detectable
  effect, not a power calculation).
* `bsi_did` and its interval use the same estimator on BSI.
* Rainfall is not regressed. `rain_anom_diff_pp` is the season anomaly minus
  the most recent baseline-season anomaly, preferring the previous-monsoon
  anomaly and falling back to the season-window anomaly. `rain_confounded` is
  true when `abs(difference) > rain_confound_pp`. A missing comparison is
  blank in CSV and null in JSON.

Draws are generated from one seeded `numpy.random.Generator` created from
`bootstrap_seed`. Identical inputs and configuration therefore create
byte-identical CSVs.

Code: `inference.run_inference`, `inference.write_did_seasons`,
`stats.block_bootstrap_mean_diff`, `stats.percentile_ci`.

## 2.24 Spatial placebo (`series/placebo_dids.csv`)

The real plot pixel set is translated by integer offsets. A pseudo-plot is
accepted only when:

* every pixel stays inside the raster;
* it does not overlap the real plot;
* at least `placebo_inside_fraction` of its pixels land on usable control
  candidates (codes 1/2) with finite baseline NDVI;
* its baseline-NDVI mean is within
  `placebo_baseline_caliper_std * max(plot_sd, control_min_feature_sd)` of the
  real plot mean.

Any pseudo-plot pixel is removed from the control set for that pseudo-plot.
`placebo_p` is the two-sided empirical p-value
`(1 + #{|placebo DiD| >= |observed DiD|}) / (1 + n_used)`. If fewer than
`PLACEBO_MIN_USED` (20) pseudo-plots survive, the season is marked unavailable
and `placebo_p` is null.

`series/placebo_dids.csv` columns are exactly
`schemas.PLACEBO_COLUMNS`: `pseudo_plot_id, offset_row, offset_col,
season_year, did`.

Code: `inference._build_placebo_pool`, `inference._placebo_search`.

## 2.25 Pre-trend check

The first and last baseline-season composites are differenced inside the plot
and control masks. The DiD is bootstrapped with the same block scheme. A
violation is flagged when the interval excludes zero. The section is
unavailable with fewer than two baseline seasons, a missing composite, or too
few blocks.

## 2.26 Persistence (`persistence/persistence.json`)

Built from the finite seasonal DiD rows and the aligned bootstrap draws.

```json
{
  "available": true,
  "reason": null,
  "series": [{"season_year": 2022, "years_since_planting": 0.66, "did": 0.01,
              "ci_low": -0.02, "ci_high": 0.04, "stationary_positive": false,
              "has_draws": true}],
  "trend": {
    "available": true, "reason": null, "n_seasons": 5,
    "min_post_seasons_trend": 3, "slope_per_year": 0.01, "intercept": 0.0,
    "slope_ci_low": 0.0, "slope_ci_high": 0.02,
    "mk_S": 10.0, "mk_tau": 1.0, "mk_p": 0.01, "mk_method": "normal_approximation"
  },
  "sustained_share": 0.6,
  "positive_share": 0.8,
  "declines": [{"from_year": 2024, "to_year": 2025, "drop": 0.06,
                "p_drop": 0.99, "flagged": true}],
  "changepoint": {"available": true, "index": 3, "split_year": 2025,
                  "shift": -0.05, "p": 0.02,
                  "method": "single_changepoint_sse_permutation"},
  "hansen": {"available": false, "reason": "hansen_gfc.tif is not present in the cache"},
  "config": {"min_post_seasons_trend": 3, "drop_threshold_ndvi": 0.05,
             "drop_probability": 0.9},
  "notes": ["..."]
}
```

* `trend` needs at least `min_post_seasons_trend` seasons. The slope is
  Theil-Sen. `mk_S`, `mk_tau` and `mk_p` are Mann-Kendall (exact permutation for
  `n <= 8`, tie-corrected normal approximation above). The slope interval is
  the percentile interval of per-draw Theil-Sen slopes over the *same* aligned
  bootstrap draws as the seasonal inference; it is null if any trend season
  lacks draws.
* `sustained_share` is the share of seasons whose DiD interval lies entirely
  above zero. `positive_share` is the share with a positive point estimate.
* A decline candidate compares each season with the best earlier finite DiD.
  It is flagged when `drop >= drop_threshold_ndvi` and
  `p_drop >= drop_probability`, where `p_drop` is the probability that the best
  earlier draw exceeds the current draw.
* The changepoint minimises the summed squared error of two means with at least
  two observations per side. Its p-value is an exact permutation test for
  `n <= 8` and otherwise uses `bootstrap_n` shuffles. Fewer than five seasons
  makes it unavailable.
* Hansen reports tree-cover loss inside the plot mask by loss year, split into
  loss after planting and loss in the planting year. Hansen only sees pixels
  with tree cover in 2000, so it cannot detect new saplings on bare or
  agricultural land.

Code: `persistence.build_persistence`, `stats.theil_sen`,
`stats.mann_kendall`, `stats.single_changepoint`.

## 2.27 Inference chart (`charts/inference.png`)

Four panels: seasonal DiD with bootstrap CI and MDE band; spatial-placebo
histogram for the latest season; DiD series with the Theil-Sen line; rainfall
anomaly difference bars with confounded seasons in red. Rendering uses the same
isolated child process and temporary-then-`os.replace` policy as the Phase 2
chart. A crash is a `CHART_FAILED` warning, not a failed run.

Code: `charts.render_inference_chart`, `charts.make_inference_chart`,
`chart_worker`.

## 2.28 Phase 3 configuration

| Key | Default | Purpose |
|---|---|---|
| `bootstrap_n` | `2000` | Block-bootstrap draws and changepoint permutations |
| `bootstrap_seed` | `20260101` | Single seed for all Phase 3 randomness |
| `block_size_px` | `5` | Spatial block edge in pixels (50 m at 10 m) |
| `ci_level` | `0.90` | Two-sided percentile interval level |
| `placebo_n` | `200` | Target accepted pseudo-plots |
| `placebo_inside_fraction` | `0.95` | Minimum usable-control fraction |
| `placebo_baseline_caliper_std` | `1.0` | Baseline-NDVI matching caliper |
| `min_post_seasons_trend` | `3` | Minimum seasons for a trend |
| `drop_threshold_ndvi` | `0.05` | Decline magnitude threshold |
| `drop_probability` | `0.90` | Decline probability threshold |
| `rain_confound_pp` | `40.0` | Rainfall anomaly-difference flag |
| `mde_multiplier` | `2.8` | MDE = multiplier * bootstrap SE |

Validation rejects non-positive integers, `ci_level` outside `(0, 1)`,
`placebo_inside_fraction` above 1, `min_post_seasons_trend` below 2, and
`drop_probability` above 1.

## 2.29 Phase 3 failure policy and limitations

* Missing lightweight or scene inputs never fail the run; they change
  `inputs_digest`, and a later `inspect_analysis` reports the exact mismatch.
* A source that is not `ok` still degrades gracefully, exactly as in Phase 2.
* A Phase 3 run with fewer than two post-planting seasons still completes:
  trend, changepoint and placebo sections record `available: false` with a
  reason.
* All randomness comes from one seeded generator. The analysis is
  deterministic for identical inputs, configuration and seed.
* Block bootstrap is a spatial approximation, not a geostatistical model.
  Residual spatial autocorrelation below the 50 m block scale is not modelled.
* A handful of post-planting seasons gives weak trend tests. Theil-Sen and
  Mann-Kendall results are descriptive evidence, not a verdict.
* No rainfall regression is fitted. Control differencing removes shared
  rainfall; the anomaly difference is only a confounding flag.
* No sapling-level, canopy-cover or forest-classification claim is made.
* `audit_result.json` gains additive `inference` and `persistence` sections and
  `run.phase_completed = 3`. `validate_audit_result` checks their required keys
  and every `DID_COLUMNS` entry but leaves Phase 1/2 keys unchanged.
