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
data/audit/_external/chirps/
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
