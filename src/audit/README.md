# GeoSpectra audit engine - Phase 1

Phase 1 turns a legal plot boundary and a plantation date into a cached,
analysis-ready data stack. It does not compute time series, control statistics,
detection, verdicts or PDFs; those are later phases.

The package is deliberately additive. It lives under `src/audit/`, reuses the
proven helpers in `src/data/download_data.py`, and does not modify the existing
inference package or its tests.

## Quick start

Use the project environment that already has rasterio, numpy, shapely and
pyproj. On this machine that is:

```powershell
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.prepare `
    --plot plots/_example/plot.json --validate-only
```

Plan without writes or network:

```powershell
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.prepare `
    --plot plots/_example/plot.json --dry-run
```

Inspect a completed cache offline:

```powershell
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.inspect_cache `
    data/audit/example
```

Run the Phase 1 tests:

```powershell
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m unittest tests.test_audit_phase1 -v
```

## CLI

```text
python -m src.audit.prepare --plot PATH [--config PATH]
    [--sources s2,worldcover,hansen,chirps,s1]
    [--out-root data/audit] [--validate-only] [--dry-run]
    [--overwrite] [--max-scenes N]

python -m src.audit.inspect_cache data/audit/<plot_id>
```

`--validate-only` validates the plot, writes `plot.json`,
`boundary.geojson` and `boundary_report.json`, then stops. `--dry-run` writes
nothing and makes no network requests; it prints the window, grid, cache key
and selected sources. User errors print a one-line `Error: ...` message and
exit nonzero without a traceback.

## Output layout

```text
data/audit/<plot_id>/
  plot.json
  boundary.geojson
  boundary_report.json
  cache/<key16>/
    grid.json
    plot_mask.tif
    s2/index.json + s2/<scene_id>.tif
    worldcover/worldcover_gs.tif
    s1/index.json + s1/<scene_id>.tif
    rainfall/chirps_monthly.csv
    hansen/hansen_gfc.tif
    acquisition_manifest.json
data/audit/_external/chirps/           (chc_tif method: global tif.gz downloads)
data/audit/_external/chirps_erddap/    (erddap method: per-cell per-month JSON cache)
```

`<key16>` is the first 16 hex characters of the full SHA-256 cache key. The
manifest stores the full key. `acquisition_manifest.json` is written last and
its presence is the completion marker. Everything under `data/` is git-ignored.

## What Phase 1 does

1. Validate `plot.json` and resolve its boundary path or inline geometry.
2. Load GeoJSON, KML/KMZ or shapefile boundaries; drop Z; keep polygons; union
   parts; repair invalid geometry with `shapely.make_valid`; project to the
   centroid's WGS84 UTM zone.
3. Compute geodesic area/perimeter, UTM area, pixel counts, small-plot and
   reported-area warnings, and the canonical boundary hash.
4. Build a 10 m UTM grid covering the plot plus the control ring and
   acquisition margin, snapped outward to whole pixels.
5. Write `plot_mask.tif` with the rasterized boundary.
6. Acquire the requested sources independently:
   * Sentinel-2 L2A per-scene stacks on the audit grid (fatal on failure).
   * ESA WorldCover remapped to GeoSpectra classes (non-fatal).
   * Sentinel-1 RTC linear gamma0 power (non-fatal).
   * CHIRPS monthly rainfall (non-fatal).
     Default method ``erddap``: fetches from NOAA ERDDAP griddap
     ``chirps20GlobalMonthlyP05``.  One HTTP request per contiguous time range
     per cell; months beyond ``time_coverage_end`` are skipped without failure.
     Cell-level results are cached under
     ``data/audit/_external/chirps_erddap/``.
     Method ``local`` reads pre-downloaded ``.tif/.tif.gz`` from
     ``chirps_local_dir`` (unchanged from Phase 1).
     Method ``chc_tif`` downloads global files from CHC; that host returns
     404/403 for automated access.
   * Hansen tree cover and loss year (non-fatal).
7. Write the acquisition manifest last.

## Configuration

`config.AuditConfig` is a frozen dataclass with the Phase 1 defaults. Pass a
JSON override with `--config`. Unknown keys are errors. `config_hash` covers the
whole configuration; `acquisition_fingerprint` covers only fields that can
change the cached data bytes, so later-phase threshold changes do not
invalidate an otherwise reusable cache.

The cache key is the SHA-256 of canonical JSON over the repaired boundary hash,
acquisition window, grid, acquisition fingerprint and `max_scenes`.

### CHIRPS configuration keys

| Key | Default | In acquisition fingerprint? | Purpose |
|---|---|---|---|
| `chirps_enabled` | `true` | ✓ | Disable CHIRPS entirely |
| `chirps_method` | `"erddap"` | ✗ | Fetch method: `erddap`, `local`, `chc_tif` |
| `chirps_erddap_url` | `"https://coastwatch.pfeg.noaa.gov/erddap/griddap/chirps20GlobalMonthlyP05"` | ✗ | ERDDAP base URL |
| `chirps_erddap_variable` | `"precip"` | ✗ | ERDDAP variable name |
| `chirps_url_template` | CHC URL with `{year}`/`{month:02d}` | ✓ | Used by `chc_tif` method |
| `chirps_local_dir` | `null` | ✓ | Local `.tif/.tif.gz` directory for `local` method |
| `chirps_climatology_start_year` | `2011` | ✓ | First year of rainfall climatology |
| `chirps_climatology_end_year` | `2020` | ✓ | Last year (inclusive) of rainfall climatology |

The three ERDDAP-specific keys (`chirps_method`, `chirps_erddap_url`,
`chirps_erddap_variable`) are **not** in the acquisition fingerprint and do not
invalidate existing caches.

## Contracts

The frozen interfaces are documented in [`CONTRACTS.md`](CONTRACTS.md), with
validated examples in `examples/`:

* `plot_input.example.json`
* `boundary_report.example.json`
* `grid.example.json`
* `s2_index.example.json`
* `series_rows.example.csv`
* `audit_result.example.json`
* `acquisition_manifest.example.json`

## Design notes

* Heavy libraries (`pystac_client`, `planetary_computer`, `odc.stac`,
  `geopandas`, `pyogrio`) are imported lazily inside the functions that need
  them. Config, schemas, hashing, seasons and pure index logic import with only
  the standard library and NumPy.
* `src/data/download_data.py` remains the single source of truth for scene
  search with provenance, deduplication, BOA offset selection, SCL classes,
  uint16 conversion, UTM selection, WorldCover remapping and grid helpers.
* Source adapters are independent modules. Removing the Sentinel-1, CHIRPS or
  Hansen module from the import path does not affect Sentinel-2, boundary or
  seasonal code.
* Writes use a temporary sibling followed by `os.replace`. Console output is
  ASCII and paths use short 16-character cache folders on Windows.
* Seasonal windows must not wrap across the new year (`start_md <= end_md`).
  This is a documented Phase 1 limitation.

## Limitations

* Sentinel-2 at 10 m cannot resolve individual saplings. Early-year output is a
  greening trajectory relative to baseline and control, not a forest
  classification.
* The engine is decision support and triage evidence for auditors, not a
  replacement for field inspection.
* Phase 1 stops at the cached data stack and the AuditResult skeleton.
* Real-data acquisition paths (Planetary Computer STAC assets, CHIRPS URL
  format, Hansen remote windows, odc-stac single-item loads) are implemented
  but were not exercised against the network during this phase.
* **CHIRPS ERDDAP mirror is stale after 2025-02**: the NOAA ERDDAP dataset
  `chirps20GlobalMonthlyP05` has `time_coverage_end = 2025-02-01T00:00:00Z`
  as of the last verified check. Months after that date are automatically
  recorded as beyond-coverage and excluded from the rainfall CSV without
  causing a failure. The warning
  `"CHIRPS rainfall unavailable after <date>; rainfall adjustment cannot cover
  those seasons."` is written to the manifest.
* **CHIRPS v2 production ends after December 2026**: CHIRPS v2.0 is the final
  version; production is scheduled to end after December 2026. CHIRPS v3 is
  not integrated in Phase 1.
* The `chc_tif` method is preserved for completeness but the CHC host
  (`data.chc.ucsb.edu`) has been observed to return HTTP 404 and 403 for
  automated requests. Use `erddap` (default) or `local` instead.
