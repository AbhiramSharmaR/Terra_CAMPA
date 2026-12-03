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
