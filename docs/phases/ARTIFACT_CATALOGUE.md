# GeoCAM — Artifact catalogue (Phase 3, Part B1)

Produced from **fresh Phase 3 runs** of the two development sites through the
API (source caches under `data/audit/`, unmodified):

| Site | Run id | Bundle id | Analysis key | Verdict |
|------|--------|-----------|--------------|---------|
| `DEV-EXAMPLE` | `01M9BM4P0MJKCNCESMF86ZM08B` | `ef3a0c8d2868b1b4` | `9afb527323e3c52e` | `needs_field_verification` (confidence `not_applicable`) |
| `DEV-EXAMPLE-LONG` | `01M9BKWP36WW00N2QCY2K0C2TN` | `5b5611bc89bbaeca` | `5981e1752bbcca3c` | `needs_field_verification` (confidence `not_applicable`) |

Reproduce with:

```powershell
backend\.venv\Scripts\python.exe scripts\geocam\build_catalogue.py `
  --plot-dir data/audit/example --analysis 9afb527323e3c52e
backend\.venv\Scripts\python.exe scripts\geocam\build_catalogue.py `
  --plot-dir data/audit/example_long --analysis 5981e1752bbcca3c
```

Raster metadata is read with `rasterio` in the **backend** virtualenv
(`backend/requirements.txt` now includes `rasterio` and `Pillow`). Nothing here
recomputes a pipeline value.

Indexed artifacts = the run workspace files (boundary, plot, config, analysis
tree, provenance bundle, logs). In Phase 3 the copied source-cache rasters are
also indexed, with `role: "input"`, in a **separate section** of the artifact
index (`ArtifactIndex.inputs`); they are labelled `input_raster` in the API and
UI and are never presented as analysis outputs.

---

## 1. Output artifacts (kind → producing step)

| Kind | Path pattern | Producing step |
|------|--------------|----------------|
| `plot` | `plot.json` | workspace copy (from the site pipeline source) |
| `boundary` | `boundary.geojson` | validated input (EPSG:4326) |
| `boundary_report` | `boundary_report.json` | `prepare` boundary report |
| `config` | `config.yaml` | site pipeline config (copied) |
| `raster` | `analysis/<key>/baseline/baseline_features.tif` | `build_series`: baseline |
| `raster` | `analysis/<key>/control/control_pixels.tif` | `build_series`: control matching |
| `geojson` | `analysis/<key>/control/control.geojson` | `build_series`: control region |
| `json` | `analysis/<key>/control/control_report.json` | `build_series`: matching quality |
| `raster` | `analysis/<key>/composites/season_<YYYY>.tif` | `build_series`: seasonal composites |
| `csv` | `analysis/<key>/series/s2_series.csv` | `build_series`: per-scene S2 series |
| `csv` | `analysis/<key>/series/s1_series.csv` | `build_series`: per-scene S1 series |
| `csv` | `analysis/<key>/series/annual_summary.csv` | `build_series`: seasonal aggregates |
| `csv` | `analysis/<key>/series/did_seasons.csv` | `build_series`: DiD per season |
| `csv` | `analysis/<key>/series/placebo_dids.csv` | `build_series`: placebo DiD |
| `csv` | `analysis/<key>/series/cover_fractions.csv` | `build_series`: cover mix |
| `json` | `analysis/<key>/inference/placebo_summary.json` | `build_series`: placebo calibration |
| `json` | `analysis/<key>/persistence/persistence.json` | `build_series`: trend/persistence |
| `raster` | `analysis/<key>/changes/change_class.tif` | `build_series`: spatial change |
| `raster` | `analysis/<key>/changes/change_first_date.tif` | `build_series`: spatial change |
| `raster` | `analysis/<key>/changes/persists.tif` | `build_series`: spatial change |
| `geojson` | `analysis/<key>/changes/changes.geojson` | `build_series`: candidate polygons |
| `json` | `analysis/<key>/changes/changes_summary.json` | `build_series`: change statistics |
| `image` | `analysis/<key>/charts/{trajectory,inference,changes}.png` | `build_series` chart child process |
| `verdict` | `analysis/<key>/verdict/verdict.json` | `run_audit`: verdict engine |
| `bundle` | `bundles/<bundle_id>/…` | `run_audit`: provenance bundle |
| `audit_result` | `audit_result.json` | `build_series` + `run_audit` |
| `audit_log` | `audit_log.jsonl` | `run_audit` append-only log |
| `stdout` / `stderr` | `logs/stdout.log`, `logs/stderr.log` | the run runner (streamed) |

DEV-EXAMPLE indexed **54 outputs and 84 input rasters**; DEV-EXAMPLE-LONG
indexed **59 outputs and 379 input rasters**. (Bundles appear once per bundle
id; the catalogue above scanned all bundles on disk.)

---

## 2. Rasters

All rasters share the pipeline grid: **EPSG:32643**, 10 m, **461 × 461 px**,
transform origin `(779900.0, 1424280.0)`; the plot is a 20 × 20 px subset.

| Raster | Bands (descriptions) | dtype | NoData | Value range (DEV-EXAMPLE) |
|--------|----------------------|-------|--------|---------------------------|
| `baseline/baseline_features.tif` | `ndvi_median`, `bsi_median`, `n_obs` | float32 | `nan` | −0.558 … 18.0 |
| `composites/season_2022.tif` | `ndvi`, `bsi`, `ndbi`, `n_obs` | float32 | `nan` | −0.642 … 18.0 |
| `composites/season_2023.tif` | `ndvi`, `bsi`, `ndbi`, `n_obs` | float32 | `nan` | −0.601 … 16.0 |
| `control/control_pixels.tif` | `control_class` | uint8 | 0 | 1 … 7 |
| `changes/change_class.tif` | `change_class` | uint8 | 255 | 0 (no change) |
| `changes/change_first_date.tif` | `change_first_date_yyyymmdd` | uint32 | 0 | (no date pixels) |
| `changes/persists.tif` | `persists_to_end` | uint8 | 255 | 0 |

DEV-EXAMPLE-LONG adds seasonal composites for 2019–2025 (same band layout).

Date tags: the pipeline does not write ISO dates into raster tags; per-scene and
per-season dates come from the filename (`S2*_<YYYYMMDD>…`) and the series
CSVs. `raster_metadata()` extracts any tag value that parses as an ISO date.

## 3. CSVs

| CSV (DEV-EXAMPLE) | Rows | Columns | Date column(s) |
|-------------------|------|---------|----------------|
| `series/s2_series.csv` | 88 | 16 | `datetime_utc`, `date` |
| `series/s1_series.csv` | 74 | 16 | `datetime_utc`, `date` |
| `series/annual_summary.csv` | 4 | 23 | `season_start`, `season_end` |
| `series/did_seasons.csv` | 1 | 23 | (season year) |
| `series/placebo_dids.csv` | 200 | 5 | — |
| `series/cover_fractions.csv` | 4 | 11 | — |

DEV-EXAMPLE-LONG: `s2_series` 366 rows, `s1_series` 386, `annual_summary` 14,
`did_seasons` 5, `placebo_dids` 1000, `cover_fractions` 14.

dtypes: integer/float columns are detected as `int`/`float`; `plot_id`, `region`,
`date`, `phase_mode` are strings. **Missing periods appear as blank CSV fields
(empty string) — never interpolated.** `annual_summary.csv` carries `while`–`season`
rainfall context in `rain_window_mm`, `rain_window_anom_pct`,
`rain_prev_monsoon_mm`, `rain_prev_monsoon_anom_pct`.

## 4. GeoJSON

| File | Features (DEV-EXAMPLE) | Geometry | CRS | Property keys |
|------|------------------------|----------|-----|----------------|
| `boundary.geojson` | 1 (single Feature) | Polygon | EPSG:4326 | `plot_id`, `boundary_sha256` |
| `analysis/<key>/control/control.geojson` | 0 | — | EPSG:4326 | (control region; empty here) |
| `analysis/<key>/changes/changes.geojson` | 0 | — | EPSG:4326 | `change_class`, `change_class_code`, `area_ha`, `n_pixels`, `persists`, `first_date`, `last_date`, `method`, `s1_support`, `hansen_loss_area_ha` |

Candidate polygons are empty for both dev sites (no qualifying persistent
change). The candidate stage reprojects geometry to WGS84 inside the pipeline,
so `GET /runs/{run_id}/candidates` passes it through at EPSG:4326.

## 5. JSON

| File | Top-level keys |
|------|----------------|
| `verdict/verdict.json` | `schema_version`, `state`, `confidence`, `confidence_label`, `phase_mode`, `headline`, `reasons`, `evidence`, `decision_trace`, `data_quality`, `data_sufficiency`, `evidence_summary`, `thresholds_used`, `limitations` |
| `analysis_manifest.json` | `schema_version`, `plot_id`, `cache_key`, `analysis_fingerprint`, `analysis_key`, `phase`, `inputs_digest`, `input_hashes`, `scene_files`, `outputs`, `sources` |
| `changes_summary.json` | `available`, `reason`, `method`, `classes`, `class_codes`, `seasons`, `totals`, `polygons`, `persistence`, `cleaning`, `calibration`, `s1`, `hansen`, `config`, `warnings`, `notes` |
| `provenance.json` | `bundle_sha256`, `entry_sha256`, file list with per-file SHA-256, `config_hash`, `analysis_fingerprint`, `cache_key`, `boundary_sha256`, `code_commit`, `code_dirty`, `result_core_sha256` |

**Verdict structure.** `state ∈ {on_track, likely_non_compliant,
needs_field_verification}`. `confidence` is a heuristic evidence-strength score
in `[0, 0.90]` with `confidence_label ∈ {low, medium, high}`; when the verdict
was decided by an evidence-sufficiency gate or the default path, `confidence =
null` and `confidence_label = "not_applicable"`. `data_sufficiency` =
`{passed, failed_gates[]}`. `decision_trace[]` = `{check, passed, reason, value,
source_file, source_key}`. `headline` is the pipeline's own sentence.

Both fresh runs: `needs_field_verification`, `confidence: null`,
`confidence_label: "not_applicable"`.
- DEV-EXAMPLE `failed_gates: ["only 1 complete post-planting season(s); at least
  2 are required"]`.
- DEV-EXAMPLE-LONG `failed_gates: []` (data sufficiency passed; the default path
  produced the null result).

## 6. Pipeline PNG charts

Charts are content-addressed: identical plotted inputs yield identical bytes
(the Phase 1 finding). The API deduplicates them by `sha256`.

| Chart | What it plots | DEV-EXAMPLE sha256 | DEV-EXAMPLE-LONG sha256 |
|-------|---------------|--------------------|-------------------------|
| `trajectory.png` | NDVI trajectory, plot-minus-control difference, Sentinel-1 VH (one orbit), CHIRPS monthly rainfall | `cdc4bf88846f46d0dd8e15a75407b91fd5d81521cac0a73264320b9c9e7eaefb` | `a90bceede3dc909db87ed5dccb3e132690c07ffc0180295f435ec05a9d7fe55b` |
| `inference.png` | Per-season difference-in-differences with bootstrap CI and placebo band | `a51a94bf840f282f989c2111b9939f419551b13c086c620d05d4632768b65860` | `ff29009c38e1409cea97d3e02cf3ac310bc4304a5a0da31a15a987c417fe05e0` |
| `changes.png` | Encroachment/change timeline | `5bc7d4794a99603310909a868e7b9df5b01c4e989b1c7b4adcd26f3e7313b6a9` | `39534e53253a7ac0b0ec8d5ff9195b31023b9c82e9f4893feb36d244aaa60eca` |

The DEV-EXAMPLE charts match older analyses byte-for-byte (`cdc4bf…`, `a51a94…`,
`5bc7d4…`), confirming they are reproducible from identical inputs.

## 7. Copied cache rasters (now indexed as inputs)

These were **not** indexed in Phase 2. They are now `kind: input_raster`,
`role: input`, held in a separate `inputs` section, and are **not** analysis
outputs. Usable for true/false colour (reflectance):

| Cache raster | Bands (order) | dtype | NoData | Notes |
|--------------|---------------|-------|--------|-------|
| `cache/<key>/s2/S2*_MSIL2A_*.tif` | `B02` blue, `B03` green, `B04` red, `B08` NIR, `B11` SWIR1, `B12` SWIR2 | uint16 | 0 | surface reflectance × 10 000 |
| `cache/<key>/s1/S1*_rtc.tif` | `vh`, `vv` | float32 | −9999 | backscatter (dB) |
| `cache/<key>/plot_mask.tif` | `plot_mask` | uint8 | 0 | boolean plot mask |
| `cache/<key>/worldcover/worldcover_gs.tif` | `geospectra_class` | uint8 | 255 | **external reference** (WorldCover remap), label as external, never a model prediction |
| `cache/<key>/hansen/hansen_gfc.tif` | `treecover2000_percent`, `lossyear_2000_plus_value` | uint8 | 255 | external reference (Hansen GFC) |
| `cache/<key>/rainfall/chirps_monthly.csv` | monthly CHIRPS | — | — | rainfall series |

**Band mapping for previews.** True colour = `B04,B03,B02`; false colour =
`B08,B04,B03`. The per-site 2–98 % stretch is computed once from the source
cache and stored in `geocam_cache/sites/<site_id>/stretch.json` with the source
hashes, so every date and run of a site share the same stretch.

Counts: DEV-EXAMPLE 84 input rasters (46 S2 + 37 S1 + mask + WorldCover +
Hansen); DEV-EXAMPLE-LONG 379.

---

## 8. Blueprint UI elements → backing artifact (per dev site)

"NOT PRODUCED" renders as an explicit unavailable state; it is never faked.

| Blueprint UI element (6.2–6.5) | Backing artifact / field | DEV-EXAMPLE | DEV-EXAMPLE-LONG |
|--------------------------------|--------------------------|-------------|-------------------|
| Site identity, official id, area (§6.2 header) | `site.json`, `boundary_report.json` | produced | produced |
| True-colour composite | `cache/<key>/s2/*.tif` band 4/3/2 (input) | produced (46 dates) | produced (183 dates) |
| False-colour composite | `cache/<key>/s2/*.tif` band 8/4/3 (input) | produced | produced |
| NDVI raster | `composites/season_<YYYY>.tif` band `ndvi`; `baseline/baseline_features.tif` band `ndvi_median` | produced | produced |
| NDVI difference/change raster | — (no difference raster is written; `change_class.tif` is categorical) | **NOT PRODUCED** — the pipeline writes a categorical change class, not a zero-centred difference raster | **NOT PRODUCED** (same) |
| Candidate change polygons | `changes/changes.geojson` | produced but **empty** (no qualifying change) → "No change detected by the configured method" | produced but empty (same) |
| Cloud / valid-observation mask | per-scene `valid_fraction` in `s2_series.csv`; `n_obs` band in composites | partial — no standalone mask raster; valid coverage shown as a chart track | partial (same) |
| Reference land-cover raster | `worldcover/worldcover_gs.tif` | produced as **external reference** (not a GeoSpectra prediction) | produced (same) |
| NDVI plot vs control (§6.3) | `series/s2_series.csv`, `series/annual_summary.csv` | produced | produced |
| Rainfall aligned chart | `annual_summary.csv` `rain_window_mm` (from `rainfall/chirps_monthly.csv`) | produced | produced |
| Plantation/work date marker | `site.json.plantation_date` | **NOT PRODUCED** — DEV sites have no official date (`null`) | **NOT PRODUCED** (null) |
| Missing seasons / valid counts / cloud coverage | `annual_summary.csv`, `s2_series.csv` | produced | produced |
| DiD estimate and matching diagnostics | `series/did_seasons.csv`, `control/control_report.json`, `inference/placebo_summary.json` | present in artifacts, **but the DiD gate fails** → UI shows the gate and reason, not an estimate | present, DiD gate is the source of the null verdict → UI shows the gate and reason |
| Declines / disturbance polygons (§6.4) | `changes/changes.geojson`, `changes_summary.json` | no qualifying polygons | no qualifying polygons |
| Area / first-last / persistence / method per polygon | `changes.geojson.properties`, `changes_summary.json` | **NOT PRODUCED** (empty) | **NOT PRODUCED** (empty) |
| QGIS downloads (GeoTIFF/GeoJSON) | run-scoped artifact route for each indexed artifact | produced | produced |
| Administrative progress (§6.5) | `site.json.progress_status` | **NOT PRODUCED** — "Not available in source record" | **NOT PRODUCED** (same) |
| Satellite evidence state | mapped from `verdict/verdict.json` (see `VERDICT_MAPPING.md`) | Insufficient evidence | No clear change detected |
| Confidence | `verdict.confidence` / `confidence_label` | `not_applicable` | `not_applicable` |
| Gates passed/failed + reasons | `verdict.decision_trace[]` | 1 failed gate | 0 failed gates (default path) |
| Provenance / bundle verification | `provenance.json`, `verify_bundle` step | produced (PASS) | produced (PASS) |

### Not-produced summary

- **NDVI difference/change raster** — the pipeline produces a categorical
  `change_class.tif` and a `persists.tif` mask; there is no zero-centred
  difference raster, so no diverging change preview is generated.
- **Standalone cloud/valid-observation mask raster** — valid coverage exists as
  per-scene `valid_fraction` and the `n_obs` band only.
- **Official plantation date marker** — `null` in both dev site records.
- **Administrative progress** — `null` in both dev site records.
- **Candidate polygons / per-polygon attributes** — empty for both dev sites
  (no qualifying persistent change), shown as "No change detected by the
  configured method".
- **Difference-in-differences estimate in the UI** — hidden because its gate did
  not pass; the failing gate and reason are shown instead.
