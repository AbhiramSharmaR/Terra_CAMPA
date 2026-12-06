# GeoSpectra audit engine - Phase 1, Phase 2 and Phase 3

Phase 1 turns a legal plot boundary and a plantation date into a cached,
analysis-ready data stack. Phase 2 turns that cache into descriptive zonal time
series, a baseline-matched control, seasonal composites, an annual summary with
rainfall context, and a chart. Phase 3 adds seasonal difference-in-differences
inference with a spatial block bootstrap, a spatial placebo, a pre-trend check,
persistence statistics and a Hansen context summary. It still does not produce a
classification, encroachment metric or legal verdict; those remain later phases.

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
    rainfall/chirps_monthly.csv.meta.json
    hansen/hansen_gfc.tif
    acquisition_manifest.json
data/audit/_external/chirps/           (chc_tif method: global tif.gz downloads)
data/audit/_external/chirps_erddap/    (erddap method: per-dataset per-cell per-month JSON cache)
```

`<key16>` is the first 16 hex characters of the full SHA-256 cache key. The
manifest stores the full key. `acquisition_manifest.json` is written last and
its presence is the completion marker. During a rebuild the old manifest is
kept as `acquisition_manifest.json.prev` and restored if the run fails; a
`.prev`-only cache is recovered automatically by the next acquisition run.
Everything under `data/` is git-ignored.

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
     Default method ``erddap`` tries configured hosts and datasets in order
     (monthly P05 before daily P05 per host). The first complete candidate
     wins; otherwise the candidate with the most valid needed months is used.
     A daily dataset is summed to calendar-month totals only when every day of
     that month is present and valid. One selected dataset supplies the whole
     CSV; datasets are never mixed. Months after the last valid month are
     omitted and warned as unavailable, while interior gaps are errors.
     Cell-level results are cached per dataset under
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
| `chirps_erddap_hosts` | coastwatch, then upwell | ✗ | Hosts tried in order |
| `chirps_erddap_datasets` | monthly P05, daily P05 | ✗ | Per-host candidates; `kind` is monthly/daily |
| `chirps_erddap_url` | monthly P05 URL | ✗ | Legacy single-host fallback URL |
| `chirps_erddap_variable` | `"precip"` | ✗ | Legacy fallback variable; per-dataset `variable` wins |
| `chirps_url_template` | CHC URL with `{year}`/`{month:02d}` | ✓ | Used by `chc_tif` method |
| `chirps_local_dir` | `null` | ✓ | Local `.tif/.tif.gz` directory for `local` method |
| `chirps_climatology_start_year` | `2011` | ✓ | First year of rainfall climatology |
| `chirps_climatology_end_year` | `2020` | ✓ | Last year (inclusive) of rainfall climatology |

The ERDDAP-specific keys (`chirps_method`, `chirps_erddap_hosts`,
`chirps_erddap_datasets`, `chirps_erddap_url`, `chirps_erddap_variable`) are
**not** in the acquisition fingerprint and do not invalidate existing caches.

## Phase 2 analysis

Phase 2 reads an existing Phase 1 cache. `--out-root` is both the cache root
and the analysis output root, so point it at the directory that already
contains `<plot_id>/cache/<key16>/acquisition_manifest.json`.

Plan without writes or network:

```powershell
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.build_series `
    --plot plots/_example/plot.json --out-root data/audit --dry-run
```

Build the analysis:

```powershell
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.build_series `
    --plot plots/_example/plot.json --out-root data/audit
```

Inspect it offline, verify every file hash and series scene reference:

```powershell
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.inspect_analysis `
    data/audit/example
```

Useful flags: `--config PATH` (JSON overrides), `--overwrite`, and
`--exclude-plots-dir PATH` (boundaries of other plots to exclude from the
control ring). A complete analysis manifest makes a later run print
`Analysis is up to date` and write nothing. `--dry-run` writes nothing and
makes no network requests.

### Phase 2 output layout

```text
data/audit/<plot_id>/analysis/<analysis_key>/
  baseline/baseline_features.tif      # ndvi_median, bsi_median, n_obs
  baseline/baseline_summary.json
  control/control_pixels.tif          # control_class codes 0..7
  control/control.geojson
  control/control_report.json
  series/s2_series.csv
  series/s1_series.csv                # omitted if Sentinel-1 is unavailable
  series/annual_summary.csv
  series/did_seasons.csv              # Phase 3: seasonal DiD table
  series/placebo_dids.csv             # Phase 3: spatial placebo draws
  composites/season_<year>.tif        # ndvi, bsi, ndbi, n_obs
  persistence/persistence.json        # Phase 3: trend/decline/changepoint/Hansen
  charts/trajectory.png               # descriptive four-panel chart
  charts/inference.png                # Phase 3: DiD/placebo/trend/rain chart
  analysis_manifest.json              # written last; completion marker
data/audit/<plot_id>/audit_result.json
```

`<analysis_key>` is the first 16 hex characters of
`sha256(canonical_json({cache_key, analysis_fingerprint, phase: 3,
inputs_digest}))`. Analysis thresholds and Phase 3 fields are outside the
acquisition fingerprint, so they never invalidate the Phase 1 cache. The
lightweight input digest is documented in contract 2.22.

### What Phase 2 does

1. Compute per-pixel median NDVI, BSI and NDBI over the baseline seasons, with
   `baseline_min_obs` as the per-pixel validity floor.
2. Build the plot, control-ring and exclusion masks on the Phase 1 grid.
   Water, built-up, other-plot and baseline-invalid ring pixels are excluded.
3. Match plot pixels deterministically to their `control_k` nearest ring
   candidates in standardised `(NDVI, BSI)` space (no randomness), and report
   standardised mean differences before and after matching.
4. Compute per-scene zonal NDVI/BSI/NDBI statistics for the plot and control,
   including scenes outside the seasonal windows.
5. Compute Sentinel-1 VH/VV means in linear gamma0, then convert to dB while
   keeping orbit columns separate.
6. Build per-season median-reflectance composites and derive indices from the
   composite reflectance (not from averaged indices).
7. Build the annual summary with descriptive CHIRPS rainfall context: the
   season-window total and anomaly, plus the previous calendar-year monsoon.
8. Render the four-panel chart in a child process so a hard Matplotlib/NumPy
   crash becomes a `CHART_FAILED` warning instead of killing the run.
9. Write the analysis manifest last and update `audit_result.json` with
   baseline, control and trajectory sections.

### Phase 2 configuration

All Phase 2 keys are validated by `AuditConfig` and may be supplied through
`--config`. Important groups:

| Group | Keys |
|---|---|
| Control | `control_k`, `control_caliper_std`, `control_min_pixels`, `control_min_matched_plot_fraction`, `control_exclude_water`, `control_exclude_built_up`, `control_min_feature_sd` |
| Baseline | `baseline_min_obs`, `baseline_min_scenes` |
| Series | `series_min_valid_pixels` |
| Matching quality | `smd_good`, `smd_acceptable` |
| Rainfall context | `monsoon_months`, `chirps_climatology_start_year`, `chirps_climatology_end_year` |

`analysis_fingerprint` also includes `control_inner_m`, `control_outer_m`,
`seasonal_window`, `baseline_years`, `canopy_closure_year` and
`min_plot_pixels`, so changing any of them selects a new analysis folder.

### Phase 2 limitations

* Phase 2 outputs are descriptive. Confidence intervals, persistence tests,
  breakpoints and the spatial placebo are added only by Phase 3; neither phase
  emits a classification, encroachment metric or verdict.
* The annual summary compares seasons to the mean baseline season; Phase 2 is
  not a formal difference-in-differences estimator (Phase 3 adds one).
* The control is a baseline-matched ring sample, not a randomised counterfactual.
* Rainfall is context only and never changes NDVI values.
* If Matplotlib, NumPy or GDAL crashes inside a C call on a particular Windows
  build, the chart is missing and a `CHART_FAILED` warning is recorded; the
  rest of the analysis is unaffected. The inspector treats that as consistent.
* Sentinel-2 at 10 m cannot resolve individual saplings. Early-year output is a
  greening trajectory relative to baseline and control.

## Phase 3 inference and persistence

Phase 3 runs on top of the same cache and analysis folder. The `build_series`
CLI defaults to `--phase 3`, so one command produces Phase 2 and Phase 3
together. Use `--phase 2` for the historical descriptive-only output.

```powershell
# Plan both phases without writing anything
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.build_series `
    --plot plots/_example/plot.json --out-root data/audit --phase 3 --dry-run

# Build Phase 2 + Phase 3
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.build_series `
    --plot plots/_example/plot.json --out-root data/audit --phase 3
```

`inspect_analysis` prints the new inference and persistence tables and checks
the new output files and input hashes. A complete Phase 3 folder prints
`Phase: 3`, the `inputs_digest`, the per-season DiD table, pre-trend, placebo,
trend, declines, changepoint and Hansen summary. Exit codes are unchanged:
`0` consistent, `1` inconsistency (including a changed input or a tampered
output), `2` no usable analysis.

### What Phase 3 does

1. Re-read `baseline/baseline_features.tif`, `control/control_pixels.tif` and
   the seasonal composites.
2. For every complete post-planting season, difference each pixel's composite
   index from its baseline value, then compute the plot-minus-control mean
   difference-in-differences (DiD).
3. Bootstrap whole 50 m spatial blocks independently in the plot and control,
   using one seeded generator. Derive the standard error, percentile confidence
   interval, probability the effect is above zero, and an MDE approximation.
4. Run a spatial placebo by translating the real plot pixel set over usable
   control candidates, rejecting overlaps, out-of-bounds shifts and poorly
   matched baselines.
5. Compare the first and last baseline composites for a pre-trend violation.
6. Build persistence statistics from the same aligned bootstrap draws:
   Theil-Sen slope with interval, Mann-Kendall p-value, sustained/positive
   shares, decline candidates, and a single-changepoint permutation test.
7. Summarise Hansen tree-cover loss inside the plot mask, separated into loss
   after planting and loss in the planting year.
8. Render `charts/inference.png` in the isolated child process and update
   `audit_result.json` with additive `inference` and `persistence` sections.

Phase 3 does **not** fit a rainfall regression: control differencing removes
rainfall shared by plot and control, and the anomaly difference is a
confounding flag only. The changepoint, trend and decline tests are descriptive
evidence, not a verdict.

### Phase 3 outputs

| File | Contents |
|---|---|
| `series/did_seasons.csv` | One row per season: pixel/block counts, plot/control change, DiD, SE, CI, p(>0), BSI DiD, MDE, placebo and rainfall columns |
| `series/placebo_dids.csv` | One row per accepted pseudo-plot and season: offsets, season and placebo DiD |
| `persistence/persistence.json` | Series, Theil-Sen/Mann-Kendall trend, sustained and positive shares, declines, changepoint, Hansen context and notes |
| `charts/inference.png` | DiD with CI/MDE, placebo histogram, trend line and rainfall anomaly bars |
| `audit_result.json` | Additive `inference` and `persistence` sections; `run.phase_completed = 3` |

The manifest also records `phase`, `inputs_digest`, `input_hashes` and
`scene_files`. A changed input selects a new analysis key, and an existing
folder is only reused when every output hash, lightweight input hash and used
scene hash still match.

### Phase 3 configuration

| Key | Default | Purpose |
|---|---|---|
| `bootstrap_n` | `2000` | Bootstrap draws and changepoint permutations |
| `bootstrap_seed` | `20260101` | Single seed for every random step |
| `block_size_px` | `5` | Spatial block edge (5 px = 50 m at 10 m) |
| `ci_level` | `0.90` | Two-sided percentile interval level |
| `placebo_n` | `200` | Target number of accepted pseudo-plots |
| `placebo_inside_fraction` | `0.95` | Minimum usable-control fraction |
| `placebo_baseline_caliper_std` | `1.0` | Baseline-NDVI caliper |
| `min_post_seasons_trend` | `3` | Minimum seasons for a trend |
| `drop_threshold_ndvi` | `0.05` | Decline magnitude threshold |
| `drop_probability` | `0.90` | Decline probability threshold |
| `rain_confound_pp` | `40.0` | Rainfall anomaly-difference flag |
| `mde_multiplier` | `2.8` | MDE = multiplier * bootstrap SE |

All Phase 3 keys are validated, are outside the acquisition fingerprint and
inside `analysis_fingerprint`. The acquisition fingerprint and Phase 1 cache
key are unchanged; existing caches remain reusable.

### Phase 3 limitations

* The block bootstrap is a spatial approximation, not a geostatistical model.
  Residual autocorrelation below the 50 m block scale is not modelled.
* A handful of post-planting seasons gives weak trend tests. Theil-Sen and
  Mann-Kendall are descriptive evidence, not proof of a trajectory.
* The spatial placebo is limited by the available control ring. If fewer than
  20 pseudo-plots survive, the season is marked unavailable and no p-value is
  reported.
* Hansen only flags loss on pixels with tree cover in 2000; it cannot see new
  saplings on bare or agricultural land.
* Rainfall is not adjusted for. With a short series a fitted coefficient would
  be confounded with the treatment trend.
* Identical inputs, configuration and seed produce byte-identical CSV/JSON
  analysis files; chart bytes are not part of that guarantee.
* No sapling-level, canopy-cover, classification, encroachment or legal verdict
  is produced.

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
* **CHIRPS coverage metadata is not proof of data**: `.das` time coverage end
  dates can be stale and may not match the values actually available. The
  adapter validates fetched values and selects the candidate with the most
  valid needed months. Months after the last valid month are omitted from the
  CSV and warned as unavailable without causing a failure; interior gaps are
  errors. The warning is
  `"CHIRPS rainfall unavailable after <YYYY-MM> from <dataset_id>; rainfall
  columns for later seasons are blank."`
* **CHIRPS v2 production ends after December 2026**: CHIRPS v2.0 is the final
  version; production is scheduled to end after December 2026. CHIRPS v3 is
  not integrated in Phase 1.
* The `chc_tif` method is preserved for completeness but the CHC host
  (`data.chc.ucsb.edu`) has been observed to return HTTP 404 and 403 for
  automated requests. Use `erddap` (default) or `local` instead.

## Phase 4 pixel-level change detection

Phase 4 runs on top of Phase 3 and adds pixel-level change detection, a
descriptive cover-state mix, an encroachment GeoJSON, a changes chart and a
pseudo-plot calibration. All outputs are descriptive evidence for field triage.
Every threshold is an **uncalibrated starting value**.

```powershell
# Build Phases 2–4 (default)
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.build_series `
    --plot plots/_example/plot.json --out-root data/audit --phase 4
```

### Phase 4 output layout

```text
data/audit/<plot_id>/analysis/<analysis_key>/
  changes/change_class.tif          # uint8: 0 none, 1 built_up_like, 2 bare_or_cleared, 3 vegetation_loss_other, 255 not evaluated
  changes/change_first_date.tif     # uint32: YYYYMMDD of first qualifying season, 0 = never
  changes/persists.tif              # uint8: 1 = persists to end, 0 = recovered, 255 = not evaluated
  changes/changes.geojson           # WGS-84 FeatureCollection with polygon properties
  changes/changes_summary.json      # full per-season counts, persistence config, calibration, S1, Hansen
  series/cover_fractions.csv        # per-season cover-state mix (plot and control)
  charts/changes.png                # cover-state bars, change area by class, calibration histogram
```

### What Phase 4 does

1. Recomputes a pixel-level baseline (NDVI/BSI/NDBI median) using
   `change_min_baseline_obs` per-pixel observations from baseline scenes.
2. For every complete post-planting composite, computes control-adjusted
   deviations and assigns one of three mutually exclusive change classes
   (built_up_like, bare_or_cleared, vegetation_loss_other) or none.
3. Applies consecutive-persistence (`change_min_consecutive` = 3 seasons) and
   recovery rules (`change_recovery_consecutive` = 3 clear seasons).
4. Removes small patches below `change_min_patch_px` with 8-connected labelling.
5. Polygonises the persistent-change map inside the plot mask and annotates
   each polygon with Hansen and Sentinel-1 support.
6. Runs a pseudo-plot calibration: translates the real plot footprint over
   control ring candidates and measures how often the same detector flags
   unchanged land.
7. Builds descriptive cover-state fractions from each composite using NDVI
   and index thresholds.
8. Renders `charts/changes.png` in the isolated child process.
9. Updates `audit_result.json` with additive `encroachment` and
   `baseline.class_mix` sections; sets `run.phase_completed = 4`.

### Phase 4 configuration

All Phase 4 keys are analysis-only (outside acquisition fingerprint):

| Key | Default | Notes |
|---|---|---|
| `change_min_consecutive` | `3` | Uncalibrated starting value |
| `change_recovery_consecutive` | `3` | Uncalibrated starting value |
| `change_pseudo_n` | `200` | Target pseudo-plots (actual may be lower) |
| `change_ndvi_drop` | `0.10` | Control-adjusted drop threshold |
| `change_z_min` | `2.0` | Z-score gate on NDVI deviation |
| `cover_ndvi_dense` | `0.60` | Dense vegetation NDVI floor |

### Phase 4 limitations

* **Cropland not separated from forest.** Seasonal crop rotations may flag bare
  soil every year without any tree loss.
* **Thresholds are uncalibrated starting values.** No calibration against
  labelled examples has been done.
* **Pseudo-plot rate is an upper bound on false alarms.** It measures the
  detector on baseline-matched control land; real false-alarm rates may differ.
* **Date windows bounded by revisit gaps.** `first_change_date` is the season
  observation date, not the actual event date.
* **No legal verdict.** Phase 4 produces descriptive evidence. The three-state
  verdict is added by Phase 5.

## Phase 5A: verdict engine, injection harness, provenance bundle

Phase 5A adds:

1. **Injection validation harness** (`src/audit/validation/`): injects known
   spectral effects into copies of real cached imagery and measures detection
   sensitivity, without touching the original cache. Every scenario accepts an
   explicit `parameters.injection_date`; greening ramps start at plantation
   start, loss defaults to the first scene at least 270 days after planting,
   and encroachment patches prefer the least-built-up in-mask WorldCover
   window. Suite outputs distinguish **expected-verdict agreement** from
   **effect detection** and include pixel IoU, class correctness and injection
   date error.
2. **Three-state verdict engine** (`src/audit/verdict.py`): pure functions over
   result dicts, producing `on_track`, `likely_non_compliant` or
   `needs_field_verification`.
3. **Tamper-evident provenance bundle** (`src/audit/provenance.py`): a
   self-contained bundle of every key output file with SHA-256 hashes and a
   hash-chained append-only audit log.

```powershell
# Full run (Phases 2-4 + verdict + bundle)
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.run_audit `
    --plot plots/_example/plot.json --out-root data/audit

# Verify a bundle
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.verify_bundle `
    data/audit/example/bundles/<bundle_id>

# Dry-run the validation suite
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.validation.run_suite `
    --source-plot plots/_example/plot.json `
    --config configs/audit_long.json `
    --out-root /tmp/suite_out `
    --dry-run

# Quick suite run
& C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.validation.run_suite `
    --source-plot plots/_example/plot.json `
    --config configs/audit_long.json `
    --out-root /tmp/suite_out `
    --quick
```

### Phase 5A output layout

```text
data/audit/<plot_id>/
  analysis/<analysis_key>/
    verdict/verdict.json              # three-state verdict with decision trace
  bundles/<bundle_id>/
    audit_result.json                 # copy
    verdict.json                      # copy
    boundary.geojson                  # copy
    changes.geojson                   # encroachment polygons with area and date window
    encroachment.geojson              # alias: change classes only
    did_seasons.csv                   # copy
    placebo_summary.json              # copy
    persistence.json                  # copy
    s2_series.csv                     # copy
    s1_series.csv                     # copy (if present)
    annual_summary.csv                # copy
    cover_fractions.csv               # copy
    control_report.json               # copy
    acquisition_manifest.json         # copy (with INJECTED warning if applicable)
    analysis_manifest.json            # copy
    plot.json                         # copy
    config.json                       # full config actually used
    environment.json                  # platform, python, library versions
    reproduce.md                      # exact commands to reproduce
    provenance.json                   # hashes, chain link, model_version: null
    charts/*.png                      # charts that exist
  audit_log.jsonl                     # append-only hash-chained log
```

### Verdict decision order

1. **G1 data-sufficiency gates** → `needs_field_verification` with reasons when
   data is insufficient (small plot, poor control, no post-seasons, etc.)
2. **N1 likely_non_compliant** → requires direct evidence: persistent change
   polygons of the right class and area, supported by at least one independent
   signal (calibration p, S1, Hansen); or a persistent flagged decline.
3. **P1 on_track** → requires all: minimum post-seasons, latest DiD >=
   `verdict_min_effect_ndvi`, CI lower bound > 0, DiD above placebo q95,
   recent positive share >= `verdict_min_recent_positive_share` in the latest
   `verdict_recent_seasons` complete seasons, rain not confounding in the
   configured `verdict_rain_gate_scope` (`latest` by default), and no loss
   polygons above threshold. The old all-season positive share is reported as
   context only, and earlier rain-confounded seasons reduce confidence but do
   not block under the default scope. These are uncalibrated policy choices
   based on reasoning, not tuning against the validation suite.
4. **D1** → otherwise `needs_field_verification` with a reason.

**Confidence** is a heuristic score in `[0, verdict_conf_cap]`. It is an
evidence-strength score, **not a probability**. Cut points: `low` < 0.40,
`medium` < 0.70, `high` >= 0.70.

### Phase 5A limitations

* No PDF/QR reports, batch/portfolio runner, UI or deep-learning component.
* Verdict thresholds are uncalibrated starting values.
* Hard-link support depends on the target filesystem.
* Suite runtime on a real cache is not bounded offline.
* There is no signing key; `verify_bundle` proves tamper-evidence of the bundle
  relative to a copy of the log, not imagery authenticity.
