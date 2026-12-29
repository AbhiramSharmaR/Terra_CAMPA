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
* `source`: provenance label. For an ERDDAP monthly candidate it is the fixed
  label `"CHIRPS-2.0 monthly via NOAA ERDDAP chirps20GlobalMonthlyP05"`. For an
  ERDDAP daily candidate it is `"<dataset_id> daily summed to monthly"`. For
  `local` it is `"local:<filename>"`. For `chc_tif` it is
  `"download:<filename>"`.

Rows are sorted by `(year, month)`. Written with `lineterminator="\n"`.

Each CSV has a sidecar `rainfall/chirps_monthly.csv.meta.json` recording
`beyond` plus the selected `dataset_id`, `host` and `kind`. The sidecar is used
to reuse a CSV only when its dataset is still configured; datasets are never
mixed in one CSV.

Phase 2 additionally requests the 12 calendar months immediately before the
acquisition-window start. They make the previous calendar-year monsoon
available for `rain_prev_monsoon_mm` in the annual summary. A Phase 1 CSV that
lacks those months is therefore considered incomplete and is refetched; the
sidecar and coverage rules are unchanged.

### CHIRPS configuration keys (additive — not cache-breaking)

The ERDDAP-specific config keys are **outside** `_ACQUISITION_FIELDS` and
therefore do **not** change the acquisition fingerprint or the cache key:

| Key | Default | In fingerprint? | Notes |
|---|---|---|---|
| `chirps_method` | `"erddap"` | no | `"erddap"`, `"local"`, or `"chc_tif"` |
| `chirps_erddap_hosts` | `("https://coastwatch.pfeg.noaa.gov/erddap", "https://upwell.pfeg.noaa.gov/erddap")` | no | Hosts tried in order |
| `chirps_erddap_datasets` | monthly P05 and daily P05 | no | Per-host candidates; `kind` is `"monthly"` or `"daily"` |
| `chirps_erddap_url` | `"https://coastwatch.pfeg.noaa.gov/erddap/griddap/chirps20GlobalMonthlyP05"` | no | Legacy single-host fallback URL |
| `chirps_erddap_variable` | `"precip"` | no | Legacy fallback variable; per-dataset `variable` wins |

The default dataset entries are
`{"id": "chirps20GlobalMonthlyP05", "kind": "monthly", "variable": "precip"}`
and
`{"id": "chirps20GlobalDailyP05", "kind": "daily", "variable": "precip"}`.
The default candidate order is host-major, monthly before daily within each
host:

1. `coastwatch.pfeg.noaa.gov` + `chirps20GlobalMonthlyP05`
2. `coastwatch.pfeg.noaa.gov` + `chirps20GlobalDailyP05`
3. `upwell.pfeg.noaa.gov` + `chirps20GlobalMonthlyP05`
4. `upwell.pfeg.noaa.gov` + `chirps20GlobalDailyP05`

The existing keys (`chirps_enabled`, `chirps_url_template`, `chirps_local_dir`,
`chirps_climatology_start_year`, `chirps_climatology_end_year`) remain in the
acquisition fingerprint and are unchanged.

### ERDDAP method details dict (erddap method only)

When `chirps_method == "erddap"`, the `sources.chirps.details` dict in the
manifest includes:

```json
{
  "attempts": [
    {"host": "https://coastwatch.pfeg.noaa.gov/erddap",
     "dataset": "chirps20GlobalMonthlyP05", "kind": "monthly",
     "outcome_class": "complete", "n_valid_months": 16,
     "last_valid_month": "2025-02"}
  ],
  "selected": {"host": "https://coastwatch.pfeg.noaa.gov/erddap",
               "dataset": "chirps20GlobalMonthlyP05", "kind": "monthly"},
  "das_coverage_end": "2025-02-01T00:00:00Z",
  "months_requested": 16,
  "months_retrieved": 16,
  "months_unavailable_tail": 0,
  "incomplete_months": [],
  "last_valid_month": "2025-02",
  "reused": false,
  "n_rows": 16,
  "first_month": "2023-11",
  "last_month": "2025-02",
  "csv": "…/rainfall/chirps_monthly.csv"
}
```

`months_unavailable_tail` counts required months after the selected
candidate's last valid month. Those months are not errors and do not affect
`status`. `incomplete_months` lists gaps at or before the last valid month;
each becomes an `internal_hole` error and makes the source status `"failed"`.
`attempts` records every candidate tried, including its outcome class.

### Limitations and known constraints

* **Coverage metadata is not proof of data**: a `.das` `time_coverage_end` may
  be stale or may not match the values actually available. The adapter validates
  fetched values and selects the candidate with the most valid needed months.
* **CHIRPS v2 production ends after December 2026**. CHIRPS v3 is not
  integrated in Phase 1. Months after the last valid observation are omitted
  from the CSV and reported as unavailable, not as failures.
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
  no `acquisition_manifest.json` is left behind. Before rebuilding, the old
  manifest is moved atomically to `acquisition_manifest.json.prev`; on any
  failure it is restored, and on success the backup is removed. If the process
  dies between those steps, the next acquisition run promotes `.prev` back
  before checking cache completeness. `inspect_cache` reports a `.prev`-only
  cache explicitly.
* WorldCover, Sentinel-1, CHIRPS and Hansen failures are NON-FATAL. Each adapter
  returns `{"status": "failed", "error": "<Type>: <message>", ...}`, the
  orchestration continues, and a warning is appended to the manifest. For
  CHIRPS, the rows that did succeed remain in `rainfall/chirps_monthly.csv`;
  interior gaps are reported as `internal_hole` errors.
* **CHIRPS months after the last valid month are not failures.** They are
  counted in `details.months_unavailable_tail`, omitted from the CSV, and
  produce a warning in `manifest.warnings`:
  `"CHIRPS rainfall unavailable after <YYYY-MM> from <dataset_id>; rainfall
  columns for later seasons are blank."` The source status remains `"ok"` when
  only tail months are unavailable. A gap at or before the last valid month is
  an `internal_hole` error and makes the selected result fail.
* Candidate selection does not mix datasets. A failed candidate can be
  superseded by a later complete or better candidate; only the selected
  candidate's errors affect the source status.
* HTTP 4xx responses from an ERDDAP candidate trigger immediate failure of that
  candidate (no retry); a missing dataset advances to the next candidate. HTTP
  5xx and network errors are retried up to 3 times with exponential backoff.
  The `chc_tif` method aborts after 3 consecutive 4xx responses.
* Requested sources that succeed are reused on a later run unless `overwrite`
  is set. CHIRPS reuse additionally requires a sidecar whose `dataset_id` is
  still configured and a CSV complete for the requested months minus the
  sidecar's beyond months. A failed or worse refetch never replaces an existing
  valid CSV/sidecar. Requested sources that failed are retried.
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

Selects the newest analysis manifest by `generated_utc` via the shared
`select_newest_analysis` helper (the same helper used by the GeoCAM API, job
store, report composer and previews), verifies all file hashes, checks series
sort order and scene references, and prints baseline, control and annual
tables. Fallback for a missing timestamp: a missing/unreadable manifest or a
missing, blank or non-string `generated_utc` is treated as untimestamped and
sorts before every timestamped analysis; among untimestamped analyses the
lexicographically greatest directory name wins. Exit codes: `0` consistent,
`1` inconsistency, `2` no usable analysis. It never uses the network.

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

# Phase 4 pixel-level change detection and cover-state mix (additive)

Phase 4 consumes the Phase 3 analysis and adds pixel-level change detection,
descriptive cover-state fractions, an encroachment GeoJSON and a changes chart.
All Phase 4 outputs are descriptive evidence for field triage. Every threshold
is an **uncalibrated starting value** and must not be treated as a legally
binding classification criterion.

## 2.30 Phase 4 configuration

All Phase 4 keys are **analysis-only** (outside the acquisition fingerprint,
inside `analysis_fingerprint`). Changing them never invalidates a Phase 1 cache.
Every threshold is an uncalibrated starting value.

| Key | Default | Purpose |
|---|---|---|
| `change_min_consecutive` | `3` | Seasons a class must persist before it qualifies |
| `change_ndvi_drop` | `0.10` | Minimum control-adjusted NDVI drop for bare/loss class |
| `change_builtup_ndvi_drop` | `0.08` | Minimum NDVI drop component for built-up-like class |
| `change_ndbi_rise` | `0.05` | Minimum control-adjusted NDBI rise for built-up-like |
| `change_bsi_rise` | `0.05` | Minimum control-adjusted BSI rise for bare-or-cleared |
| `change_z_min` | `2.0` | Z-score gate on control-adjusted NDVI deviation |
| `change_sigma_floor` | `0.02` | Floor on the robust NDVI scale estimate |
| `change_min_patch_px` | `4` | Minimum 8-connected patch size (smaller patches removed) |
| `change_min_baseline_obs` | `2` | Per-pixel baseline minimum observations |
| `s1_support_vv_db` | `1.0` | Sentinel-1 VV baseline-minus-season drop (dB) for support |
| `change_recovery_consecutive` | `3` | Clear seasons needed to end persistence |
| `change_pseudo_n` | `200` | Target pseudo-plots for the change calibration |
| `cover_ndvi_dense` | `0.60` | NDVI threshold for dense vegetation |
| `cover_ndvi_moderate` | `0.40` | NDVI threshold for moderate vegetation |
| `cover_ndvi_sparse` | `0.20` | NDVI threshold for sparse vegetation |
| `cover_bare_bsi_min` | `0.15` | BSI floor for bare soil |
| `cover_builtup_ndbi_min` | `0.05` | NDBI floor for built-up |

## 2.31 Change detection output (`changes/`)

Five files are written inside the analysis folder:

| File | Contents |
|---|---|
| `changes/change_class.tif` | uint8, one band `change_class`; values 0 (none), 1 (built_up_like), 2 (bare_or_cleared), 3 (vegetation_loss_other), 255 (not evaluated); nodata 255 |
| `changes/change_first_date.tif` | uint32, one band `change_first_date_yyyymmdd`; 0 = never detected; nodata 0 |
| `changes/persists.tif` | uint8, one band `persists_to_end`; 1 = still active, 0 = recovered; 255 = not evaluated |
| `changes/changes.geojson` | WGS-84 FeatureCollection; one polygon per persistent change cluster with properties listed below |
| `changes/changes_summary.json` | Full summary including per-season counts, persistence config, calibration, S1 and Hansen metadata |

Change classes are mutually exclusive and assigned in priority order:
built_up_like → bare_or_cleared → vegetation_loss_other.

GeoJSON polygon properties:

```
plot_id, change_class, change_class_code, first_change_date,
persists, area_ha, n_pixels, seasons_detected,
s1_vv_drop_db, s1_support,
hansen_loss_pixels_after_planting, hansen_planting_year_pixels,
hansen_loss_area_ha, hansen_mean_treecover2000
```

## 2.32 `CHANGE_CLASSES` enumeration

```python
CHANGE_CLASSES = ("none", "built_up_like", "bare_or_cleared", "vegetation_loss_other")
CHANGE_CLASS_CODES = {"none": 0, "built_up_like": 1, "bare_or_cleared": 2, "vegetation_loss_other": 3}
CHANGE_NOT_EVALUATED = 255
```

Code: `changes.CHANGE_CLASSES`, `changes.CHANGE_CLASS_CODES`,
`changes.CHANGE_NOT_EVALUATED`.

## 2.33 Cover-state mix (`series/cover_fractions.csv`)

One row per season and region. Columns are exactly `schemas.COVER_COLUMNS`:

```
plot_id, season_year, region, n_pixels, n_valid_pixels,
dense_vegetation_fraction, moderate_vegetation_fraction,
sparse_vegetation_fraction, bare_soil_fraction,
built_up_fraction, other_fraction
```

Cover states are assigned by precedence: built_up (NDBI >= cover_builtup_ndbi_min)
→ bare_soil (BSI >= cover_bare_bsi_min) → dense/moderate/sparse/other by NDVI tier.
One pixel has exactly one cover state.

Code: `cover.classify_cover`, `cover.build_cover_rows`,
`cover.write_cover_fractions`.

## 2.34 Change calibration

The pseudo-plot calibration translates the real plot footprint over the
control ring and counts how often the same detector flags a translated
footprint. It measures the **detector's false-alarm tendency on unchanged
land** under real noise. `change_pseudo_n` is the target number of accepted
pseudo-plots; the actual count may be lower. `observed_percentile_in_placebo`
is `100 * share of placebo fractions <= observed fraction`; a high percentile
means the observed change fraction is unusual among unchanged control land.

**Key calibration limitations:**

* The pseudo-plot rate is an **upper bound on false-alarm rate** because control
  land is already filtered by baseline matching; real false alarms on arbitrary
  land may differ.
* The calibration uses the same change thresholds as the detector; it does not
  cross-validate them.

Code: `changes.calibrate_changes`.

## 2.35 AuditResult Phase 4 additions

Phase 4 adds the following **additive** fields to `audit_result.json`:

* `baseline.class_mix`: descriptive cover-state mix over the baseline seasons
  (`{states, counts, fractions, n_valid_pixels, n_plot_pixels}`).
* `encroachment`: the full change-detection result section (see `validate_audit_result`).
  Required keys: `available, method, classes, summary, calibration, files, config, warnings`.
* `run.phase_completed = 4`.

The `encroachment.method` is always `"control_adjusted_pixel_change"`.

## 2.36 Changes chart (`charts/changes.png`)

Three panels: cover-state stacked bars by season; per-class change area by
season; calibration histogram. Same isolated child-process isolation policy as
the trajectory and inference charts.

Code: `charts.render_changes_chart`, `chart_worker`.

## 2.37 Phase 4 limitations

* **Cropland not separated from forest**: the detector treats all vegetation
  loss equally. A seasonal crop rotation may produce bare-soil flags every year
  even when no tree loss has occurred.
* **Thresholds are uncalibrated starting values**: `change_min_consecutive`,
  `change_ndvi_drop`, `change_z_min` and all other Phase 4 thresholds were set
  heuristically and have not been calibrated against labelled examples.
* **Pseudo-plot rate is an upper bound**: the pseudo-plot false-alarm fraction
  measures the detector on baseline-matched control land, not on arbitrary
  land; real false-alarm rates may differ.
* **Date windows bounded by revisit gaps**: `first_change_date` is the first
  scene date in the season that qualified the consecutive count, not the actual
  event date. The true event could have occurred at any point since the previous
  valid observation.
* **No legal verdict in Phase 4**: the encroachment section is evidence for
  field triage. The three-state verdict is produced in Phase 5.

# Phase 5A contracts (additive)

Phase 5A adds the injection validation harness, the three-state verdict engine,
and the tamper-evident provenance bundle with a hash-chained audit log.

## 2.38 Verdict (`audit_result.json verdict` section), `schema_version` `"1.0"`

The verdict is a decision-support output for field inspection triage. It is
**not** a legal conclusion and must never be used as a substitute for field
verification. All confidence scores are uncalibrated evidence-strength
heuristics, not probabilities.

Three states (from `schemas.VERDICT_STATES`):

| State | Meaning |
|---|---|
| `on_track` | Evidence supports greening trajectory or canopy closure; no direct loss evidence |
| `likely_non_compliant` | Direct evidence of persistent vegetation loss or built-up encroachment |
| `needs_field_verification` | Insufficient data, conflicting evidence, or missing required checks |

`verdict.json` schema:

```json
{
  "schema_version": "1.0",
  "state": "needs_field_verification",
  "confidence": 0.45,
  "confidence_label": "low",
  "phase_mode": "greening_trajectory",
  "headline": "Insufficient post-planting seasons for a verdict.",
  "reasons": ["fewer than 2 complete post-planting seasons"],
  "evidence": [
    {
      "id": "did_latest",
      "type": "did",
      "supports": "uncertain",
      "statement": "latest DiD = +0.03 (CI -0.01..+0.07)",
      "value": 0.03,
      "interval": [-0.01, 0.07],
      "source_file": "series/did_seasons.csv",
      "source_key": "did"
    }
  ],
  "decision_trace": [
    {
      "check": "G1_data_sufficiency",
      "passed": false,
      "reason": "fewer than 2 complete post-planting seasons",
      "value": 1,
      "source_file": "audit_result.json",
      "source_key": "inference.seasons"
    }
  ],
  "data_quality": {
    "control_quality": "acceptable",
    "baseline_reliability": "ok",
    "observation_coverage": 0.85,
    "n_post_seasons": 1
  },
  "thresholds_used": {
    "verdict_min_post_seasons": 2,
    "verdict_min_effect_ndvi": 0.03
  },
  "limitations": [
    "All verdict thresholds are uncalibrated starting values.",
    "Confidence score is a heuristic, not a probability."
  ]
}
```

Written under `analysis/<key>/verdict/verdict.json`.

**Headline and statement language rules:**

* No "forest", "saplings", "survival" or legal conclusion claims.
* The phrase "decision support for field inspection triage" is required in the
  `limitations`.
* Confidence label cut points: `low` < 0.40, `medium` < 0.70, `high` >= 0.70
  (capped at `verdict_conf_cap` = 0.90).

## 2.39 Verdict config fields (analysis-only, uncalibrated starting values)

All verdict fields are outside the acquisition fingerprint and inside
`analysis_fingerprint`. All are labelled "uncalibrated starting values" in
docs and in `verdict.json`.

| Key | Default | Purpose |
|---|---|---|
| `verdict_min_post_seasons` | `2` | Minimum complete post-planting seasons for G1 gate |
| `verdict_min_effect_ndvi` | `0.03` | Minimum DiD for P1 on-track |
| `verdict_encroach_min_ha` | `0.05` | Minimum encroachment area for N1 |
| `verdict_encroach_min_fraction` | `0.02` | Minimum encroachment fraction of plot for N1 |
| `verdict_area_discrepancy_field_pct` | `25.0` | Area mismatch threshold for G1 field-verification flag |
| `verdict_decline_requires_persist` | `true` | Whether N1(b) decline must also persist |
| `verdict_conf_cap` | `0.90` | Maximum confidence score |
| `verdict_min_control_quality` | `"acceptable"` | Minimum control quality for G1 |
| `verdict_rain_gate_scope` | `"latest"` | Rain gate scope: `"latest"` blocks only on the latest complete season; `"any"` restores the old any-season gate |
| `verdict_recent_seasons` | `3` | Number of latest complete seasons in the P1 positive-share window |
| `verdict_min_recent_positive_share` | `0.66` | Minimum positive DiD share in that recent window |

The rain-scope and recent-window values are **policy decisions based on
reasoning, not tuning against the validation suite**. The all-season
`positive_share` remains in `persistence` and in the decision trace as context,
but it no longer gates `on_track`. Earlier rain-confounded seasons are listed as
context evidence and still reduce confidence; with `"latest"` they do not by
themselves block `on_track`. All three fields are uncalibrated.

## 2.40 Provenance bundle

The bundle is a directory `<out-root>/<plot_id>/bundles/<bundle_id>/`
containing a copy of every key analysis output plus `provenance.json`.

**What the hashes prove:** tamper-evidence of the bundle and log chain
*relative to a copy of the log someone else holds*. They do **not** prove
the imagery is authentic, and there is no signing key (signing is future work).
This is **not** a blockchain.

**Hash chain:** each log entry contains `prev_entry_sha256` (the previous
entry's `entry_sha256`, or 64 zeros for the first entry). The chain can be
verified end-to-end by `verify_bundle`. Appending to the log is atomic
(`write temp, os.replace`). A new append is refused if the existing chain
fails verification.

`provenance.json` fields:

```
schema_version, plot_id, run_id, generated_utc, code_commit, code_dirty,
config_hash, analysis_fingerprint, cache_key, inputs_digest,
boundary_sha256, scene_ids_sha256, model_version (always null),
files [{path, sha256, bytes}],
result_core_sha256, bundle_sha256, prev_entry_sha256, entry_sha256
```

`result_core_sha256` = SHA-256 of canonical JSON of `audit_result.json` with
`run_id`, `generated_utc` and any timestamps stripped (so identical inputs and
code produce the same hash on re-runs). It is computed **before** `provenance.json`
is written; `provenance.json` holds the hash of the result, not the reverse.
This avoids circularity.

`bundle_sha256` = SHA-256 of canonical JSON of the sorted (path, sha256)
list plus `result_core_sha256`.

`entry_sha256` = SHA-256 of canonical JSON of
`{bundle_sha256, prev_entry_sha256, run_id, generated_utc}`.

**Audit log** (`<out-root>/<plot_id>/audit_log.jsonl`): append-only,
one JSON entry per bundle, fields:
`{run_id, generated_utc, bundle_id, bundle_sha256, result_core_sha256,
prev_entry_sha256, entry_sha256, verdict_state}`.

Code: `provenance.create_bundle`, `provenance.verify_bundle`.
CLI: `python -m src.audit.run_audit`, `python -m src.audit.verify_bundle`.

## 2.41 `run_audit` CLI

```
python -m src.audit.run_audit --plot PLOT [--config CFG] [--out-root DIR] [--overwrite]
```

Runs Phase 2–4 analysis (calling the existing `run_analysis`), then runs the
verdict engine, then creates the provenance bundle. The bundle is written even
if the verdict is `needs_field_verification`. Exit codes: `0` success,
`1` analysis error, `2` schema/config error.

## 2.42 `verify_bundle` CLI

```
python -m src.audit.verify_bundle <bundle_dir> [--log LOG]
```

Recomputes every file hash, the core hash, the bundle hash and entry hash.
Verifies the log chain end-to-end. Recomputes the boundary hash from
`boundary.geojson` with the Phase 1 `boundary_geometry_sha256` function and
compares it with `provenance.json` AND `plot.json`'s `boundary.geometry` or
boundary file. Reports `PASS` or a precise list of failures. Exits nonzero on
any failure.

## 2.43 Validation harness (`src/audit/validation/`)

Injects known spectral effects into a **copy** of an existing Phase 1 cache.
The pipeline under test runs unmodified on the copy.

Scenarios: `null` (identity), `greening`, `step_loss`, `encroach_patch`,
`transient_dip`, `greening_then_loss`.

Spectral rules:

* **NDVI-change with S held constant**: `S = B08 + B04`;
  `B08' = S * (1 + NDVI') / 2`, `B04' = S * (1 - NDVI') / 2`.
  Exact target NDVI, preserves brightness.
* **BSI rise for bare/cleared**: additionally raises B11 by
  `delta_B11 = 0.5 * |delta_bsi| * (B11 + B03)` and lowers B03 by the same
  amount; B08 is lowered to track the NDVI change already applied.
  BSI = (B11 + B04 - B08 - B03) / (B11 + B04 + B08 + B03).
* **Built-up paste**: assigns real built-up reference spectra (WorldCover
  class 1 pixels inside the control ring, same scene, valid) to the patch.
* **Injection dates**: every scenario accepts `parameters.injection_date`
  (ISO `YYYY-MM-DD`). It must be after the plantation start and leave at least
  six valid scenes afterwards. Defaults: greening ramps start at the
  plantation start; step-loss and encroachment start at the first valid S2
  scene at least 270 days after planting; transient dips use a seeded eligible
  scene; null has no injection.
* **Patch placement**: encroachment patches prefer the in-mask `k x k` window
  with the fewest WorldCover built-up pixels, breaking ties with the seeded
  RNG. If WorldCover is unavailable or no window fits, the legacy
  seeded-centre placement is used and recorded as a warning.
* All modified values are clipped to `[1, 10000]`. Masks and S1/other sources
  are never touched. Only valid pixels (all six bands > 0) are modified.
  Nothing is injected before the plantation start date.

CLI: `python -m src.audit.validation.run_suite` (`--injection-date` applies one
explicit date to every scenario).

**Suite outputs:** `scenarios.csv` (including `effect_detected`, `iou`,
`class_correct`, `first_change_date_error_days`, and failure notes),
`detection_curves.json` (expected-verdict agreement),
`effect_detection_curves.json`, `confusion_matrix.json`, `report.md`, and
`charts/validation.png`. Report tables are **Expected-Verdict Agreement** and,
for injected-effect scenarios, **Effect Detection**. The old `detected` /
`detection_rate` names described verdict-state agreement and have been renamed
to `expected_match` / `expected_match_rate`.

**Injected-effect limitations** (stated in every `report.md`):

* Injected effects are idealised, spatially uniform or compact; real-world
  performance will be lower.
* All runs use one polygon, so reps vary only injection placement, date and
  noise.
* Thresholds are uncalibrated starting values.


## CHIRPS Rainfall Sources (Fix 4)

### Source Catalogue

The adapter queries these candidates in order (host-major, monthly before
daily within each host):

1. `https://coastwatch.pfeg.noaa.gov/erddap` — `chirps20GlobalMonthlyP05`
   (monthly, `precip` mm/month)
2. `https://coastwatch.pfeg.noaa.gov/erddap` — `chirps20GlobalDailyP05`
   (daily, `precip` mm/day, summed to calendar-month totals)
3. `https://upwell.pfeg.noaa.gov/erddap` — `chirps20GlobalMonthlyP05`
4. `https://upwell.pfeg.noaa.gov/erddap` — `chirps20GlobalDailyP05`

**Daily aggregation.** Daily mm/day values are summed to calendar-month totals
only when every day from the calendar day-count table (`calendar.monthrange`)
is present and finite. A full-year request is attempted first. If it fails, or
if any month is incomplete, that calendar month is re-requested explicitly and
the complete monthly response replaces the incomplete year result. Incomplete
caches record `incomplete_days: true` and the missing day-of-month list. This
fallback prevents a truncated or malformed full-year response from poisoning
months that a complete month request can supply.

Configured via `chirps_erddap_hosts` and `chirps_erddap_datasets` in
`AuditConfig`. These fields are **not** part of the acquisition fingerprint.

### Error Classes

| Class | Trigger |
|---|---|
| `host_unreachable` | connection refused, DNS, timeout, TLS (retried 3x) |
| `dataset_unavailable` | HTTP 404 body contains `unknown datasetID` (never retried) |
| `no_results` | other HTTP 404 or empty response |
| `no_valid_values` | rows returned but all values are -9999 or missing |
| `http_5xx` | HTTP 5xx (retried 3x) |
| `http_4xx_other` | HTTP 4xx that is not 404 |

### Candidate Selection

A candidate is **complete** only when every needed month up to the audit end
month has a valid value. The adapter stops at the first complete candidate.
If none is complete, the candidate with the most valid needed months is used.
Ties go to the earlier candidate.

### Daily-to-Monthly Aggregation

For daily datasets, monthly totals are computed by summing all valid
mm/day values within a calendar month. A month is accepted only when every
day of that month is present and finite. An incomplete month is unavailable;
if it falls before the last valid month it is recorded as an `internal_hole`
and fails the selected result.

**No dataset mixing**: all CSV months must come from the selected dataset.

### Coverage-Metadata Caveat

`.das` coverage metadata cannot be trusted as proof that valid observations
exist. The adapter validates actual values after fetching.

### Cache Keys

The cell cache key includes the dataset ID, not the host. Old sidecars
without a `dataset_id` field are treated as `chirps20GlobalMonthlyP05`.

### Production End Dates

- CHIRPS v2 production ends after December 2026.
- CHIRPS v3 is not integrated into this adapter.

### IPv4 connectivity fallback

Each ERDDAP HTTPS request first uses normal system address resolution. After a
retryable network failure, remaining attempts use IPv4-only resolution for
that CHIRPS request. The fallback is request-scoped and retains TLS certificate
and hostname verification. At most three total attempts are made per request,
using the existing exponential backoff; HTTP 4xx responses are never retried.
`details.attempts` records `ipv4_fallback` only after an IPv4 request succeeds.
The address resolver is injectable for offline tests.


# Phase 5B contracts (additive)

Phase 5B adds a frozen report summary, a one-page PDF report package, a report
verifier, a synthetic demo-set runner and a portfolio runner.  Nothing here
changes Phase 5A hashes, bundle contents or the acquisition fingerprint.

## 5B.1 `summary.json` (frozen, schema `1.0`)

Code: `src.audit.report.summary` (`SCHEMA_VERSION`, `build_summary`,
`validate_summary`).  Example:
[`examples/summary.example.json`](examples/summary.example.json).

`build_summary(bundle_dir)` reads **only** `provenance.json`,
`audit_result.json`, `verdict.json` and `plot.json` from the bundle root.  It
is read-only and does not verify hashes (the report/verify CLIs do).  Missing
source fields become `null`; values are never invented.

Top-level keys (all required):

| Key | Type | Source |
|---|---|---|
| `schema_version` | string | always `"1.0"` |
| `plot_id` | string or null | `provenance.plot_id`, then `plot.json` |
| `name` | string or null | `plot.json.name` |
| `synthetic` | boolean or null | `plot.json.synthetic` |
| `injection` | object or null | `plot.json.metadata.injection` when synthetic |
| `source_note` | string or null | `plot.json.source_note` |
| `verdict` | object | `verdict.json` |
| `phase_mode` | string or null | `verdict.json.phase_mode` |
| `boundary` | object | `audit_result.boundary` |
| `key_metrics` | object | `audit_result` inference/control/changes/persistence |
| `seasons` | array | complete post-planting `audit_result.inference.seasons` |
| `hashes` | object | `provenance.json` |
| `code` | object | `provenance.code_commit` / `code_dirty` |
| `files` | array of strings | `provenance.files[].path` |
| `warnings` | array of strings | provenance dirty warning + section warnings |
| `limitations` | array of strings or null | `audit_result.limitations` |
| `generated_utc` | string | build time, `YYYY-MM-DDTHH:MM:SSZ` |

Nested required keys:

* `verdict`: `state`, `confidence`, `confidence_label`, `headline`, `reasons`,
  `data_sufficiency`, `evidence_summary`, `evidence`.
* `boundary`: `area_ha`, `centroid_lonlat`, `bbox_lonlat`, `reported_area_ha`,
  `area_discrepancy_pct`, `small_plot_flag`.
* `key_metrics`: `latest_season`, `years_since_planting`, `did`, `ci_low`,
  `ci_high`, `placebo_p95`, `observed_percentile_in_placebo`, `positive_share`,
  `recent_positive_share`, `n_post_seasons`, `control_quality`,
  `matched_plot_fraction`, `change_area_ha_by_class`,
  `hansen_loss_after_planting_ha`, `baseline_reliability`.
* `seasons[]`: `year`, `did`, `ci_low`, `ci_high`, `plot_ndvi`,
  `control_ndvi`, `rain_confounded`.
* `hashes`: `bundle_sha256`, `result_core_sha256`, `boundary_sha256`,
  `entry_sha256`, `config_hash`.
* `code`: `commit`, `dirty`.

`injection` is `{name, seed, parameters}` copied from
`plot.json.metadata.injection`; it is `null` for non-synthetic plots or when
the metadata is absent.  The bundle does not contain `injection_truth.json`.

`seasons` mirrors the Phase 5A verdict gate exactly: a row is included when
`complete` is not `false`, `is_baseline` is not `true`, and
`years_since_planting` is not `<= 0`.  `plot_ndvi` / `control_ndvi` are matched
from `audit_result.trajectory.seasons` by year.  `placebo_p95` comes from
`inference.placebo.seasons[<latest year>].robust.p95`.

`validate_summary(summary)` returns a list of structural problems (empty =
valid); it checks key presence, types, verdict state membership, confidence
range `[0, 1]`, and 64-character lowercase hex hashes.  The example file and
every built summary must validate.

## 5B.2 Report package and `make_report`

Code: `src.audit.report.make_report` (`build_report`, `main`).

```
python -m src.audit.report.make_report --plot-dir data/audit/<plot_id> \
    [--bundle <bundle_id>|latest] [--out-root data/audit]
```

The report is written **outside** the hashed bundle so `verify_bundle` stays
valid:

```
<plot-dir>/reports/<bundle_id>/report.pdf
<plot-dir>/reports/<bundle_id>/summary.json
<plot-dir>/reports/<bundle_id>/report.json
<plot-dir>/reports/<bundle_id>/figures/{map,trajectory,did,qr}.png
```

The PDF is exactly one A4 page.  It contains the plot name/id, a synthetic
banner when `plot.json.synthetic` is true, the verdict badge and headline,
the map/trajectory/DiD figures, an evidence table, a key-numbers strip, a
provenance box with a QR code, and the two fixed limitation sentences.

**Figures are always rendered in a child process** (`figure_worker.py`,
following the Phase 2-4 `charts.py` / `chart_worker.py` pattern).  A failed or
crashed figure becomes a labelled placeholder box plus a `CHART_FAILED`
warning in `report.json`; it never aborts the report.  The child environment
prepends the conda env's `Library/bin` and sets `GDAL_DATA` so direct
`python.exe` invocations load the matching BLAS/GDAL DLLs.

`report.json` is additive and contains:

| Key | Meaning |
|---|---|
| `schema_version` | `"1.0"` |
| `pdf_sha256` | SHA-256 of `report.pdf` |
| `bytes` | PDF size |
| `bundle_id` | bundle directory name |
| `bundle_sha256` | `provenance.bundle_sha256` |
| `qr_payload` | `geospectra:v1:<plot_id>:<bundle_id>:<bundle_sha256>` |
| `generated_utc` | report build time |
| `figures_status` | per-figure `ok` or `failed: CHART_FAILED ...` |
| `figure_files` | per-figure relative path or `null` |

The QR payload is offline-verifiable: it names the plot, bundle and bundle
hash.  Mapping a payload to a hosted URL is future work and is intentionally
not encoded in v1.

Exit codes: `0` report produced and bundle verified; `1` usage or no bundle;
`2` report still produced but the bundle failed verification.  A failed
verification also draws a prominent red banner ("BUNDLE VERIFICATION FAILED")
on the PDF.

Generated text must not contain `forest`, `survival` or legal-claim wording,
except the fixed second limitation sentence and the fixed footer disclaimer.
`make_report` defensively filters verdict headlines, source notes and evidence
statements through `_claims_safe`.

## 5B.3 `verify_report`

Code: `src.audit.report.verify_report`.

```
python -m src.audit.report.verify_report data/audit/<plot_id>/reports/<bundle_id>
```

Checks, in order:

1. `report.pdf` SHA-256 equals `report.json.pdf_sha256`.
2. `report.json.bundle_sha256` equals the bundle's `provenance.json`
   `bundle_sha256`.
3. `report.json.qr_payload` matches
   `geospectra:v1:<plot_id>:<bundle_id>:<bundle_sha256>` and agrees with the
   bundle.
4. `verify_bundle` passes on `<plot-dir>/bundles/<bundle_id>`.

It prints `PASS` or a precise failure list and exits `0` / `1`.  It never
writes to the bundle or the report package.

## 5B.4 `demo_set`

Code: `src.audit.demo_set`.

```
python -m src.audit.demo_set --source-plot data/audit/example/plot.json \
    --out-root data/audit/demo [--dry-run] [--only ID ...] [--max-runs N]
```

The demo set is a fixed seven-entry collection derived from one source plot:

| Entry | Scenario | Parameters |
|---|---|---|
| `01-null-control` | `null` | none |
| `02-greening-strong` | `greening` | `delta_final=0.08` |
| `03-greening-weak` | `greening` | `delta_final=0.03` |
| `04-step-loss-strong` | `step_loss` | `m=0.20, f=0.5, bsi_rise=0.08` |
| `05-step-loss-weak` | `step_loss` | `m=0.10, f=0.5, bsi_rise=0.08` |
| `06-encroach-patch` | `encroach_patch` | `k=10` |
| `07-transient-dip` | `transient_dip` | `n_transient=2` |

Each entry is injected with the Phase 5A harness into
`<out-root>/<injected-plot-id>/`, audited with `run_audit.main([...])` and
reported with `make_report.build_report(...)`, both in-process.  Figures stay
in child processes.  The source cache is only read.

`injection_date` in a plan entry is either an explicit ISO date (validated
strictly) or one of the rule names `auto`, `plantation_start`,
`first_scene_270d`, `seeded_random`.  Rule names mean "use the scenario
default computed by the injection harness"; this keeps the plan valid for
source plots with different scene calendars.  The dry run previews the
resolved date but does not pass it.

The run writes:

```
<out-root>/demo_set.json   machine-readable index
<out-root>/demo_set.md     human summary table
```

Each entry records the injection date, the harness `expected_verdict`
(`null` means no mismatch penalty), the actual verdict state, a match flag,
bundle id/hash, report paths and figure status.  One failed entry is recorded
and does not stop the rest.  Exit codes: `0` all entries succeeded, `1` at
least one entry failed, `2` usage/source-cache error.  The dry run always
exits `0` and writes nothing.

## 5B.5 `portfolio`

Code: `src.audit.portfolio`.

```
python -m src.audit.portfolio --plots-dir data/audit/demo [--reuse] \
    [--out-dir DIR] [--no-figures] [--max-plots N]
```

Scans immediate subdirectories of `--plots-dir` that contain `plot.json`
(passing a single plot directory also works).  For each plot:

- With `--reuse`, the newest complete report package is checked with
  `verify_report`; a valid package is reused unchanged.
- A missing or invalid package is rebuilt in-process with
  `run_audit.main([...])` and `make_report.build_report(...)`.

Outputs, defaulting to `<plots-dir>/portfolio/`:

```
portfolio.json            index: per-plot verdict, confidence, bundle, report paths
portfolio.md              human summary table
portfolio_overview.png    verdict-state matrix (unless --no-figures)
```

The overview figure is rendered by `figure_worker.py` with
`kind="overview"`; matplotlib stays in the child process.  A failed overview
sets `overview_status` to `failed: CHART_FAILED ...` but the index is still
written.  Exit codes: `0` all plots ok, `1` at least one plot errored, `2`
usage or scan error.




