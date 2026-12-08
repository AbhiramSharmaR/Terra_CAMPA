# Phase 1 — Read-Only Pipeline Inspection

**Status:** read-only inspection. No protected pipeline file was modified, moved,
renamed, reformatted or deleted. All new files live only under the Phase 1
allow-list (`backend/`, `frontend/`, `scripts/geocam/`, `docs/phases/`,
`data/campa_sites/`, `Makefile.geocam`).

**Inspected baseline:** `58a9d035d3883f1511c7757080d1af5929df1d48` (clean working
tree before Phase 1 work). Protected-file baseline and per-file SHA-256 values
are recorded in `docs/phases/PROTECTED_BASELINE.json` (136 tracked files).

**Guard:** `python scripts/geocam/check_pipeline_untouched.py` re-hashes every
tracked file and exits non-zero if any protected file changed. It currently
reports `PASS: protected pipeline is untouched.`

---

## 1. Purpose and method

This document answers, from direct source reading and read-only command runs:

- What the existing audit pipeline is made of and how it is invoked.
- What it writes, in what formats, and how outputs are keyed.
- How a future API/orchestrator can truthfully detect stages from stdout.
- How configuration, caching, bundles and verification relate.
- Why repeated analyses produced identical chart PNGs (the "repeated PNG"
  question), with SHA-256 evidence and **no fix applied**.
- Which behaviours are risks for Phase 2 (run orchestration) and later phases.

Commands were executed using the pre-existing environment
`conda run -n geospectra-app ...`. Only read-only commands were run against
existing `data/audit` trees (`inspect_cache`, `inspect_analysis`,
`verify_bundle`, `verify_report`, and `--dry-run` plans). No `prepare` or
`run_audit` was executed against an existing plot directory.

---

## 2. Environment and versions

### Pipeline environment (`geospectra-app`)

| Component | Version |
|-----------|---------|
| Python | 3.11.18 (conda-forge, MSC v.1944 64-bit) |
| numpy | 2.4.6 |
| rasterio | 1.4.4 |
| shapely | 2.2.0 |
| pyproj | 3.7.2 |
| matplotlib | 3.11.2 |
| reportlab | 5.1.3 |
| pytest | 9.2.0 |

The bundle records its own runtime snapshot in `environment.json`:

```json
{
  "library_versions": {
    "numpy": "2.4.6", "pyproj": "3.7.2",
    "rasterio": "1.4.4", "shapely": "2.2.0"
  },
  "python_version": "3.11.18 | packaged by conda-forge | ..."
}
```

### Phase 1 backend environment (`backend/.venv`)

| Component | Version |
|-----------|---------|
| Python | 3.11.18 |
| FastAPI | 0.165.2 |
| Starlette | 1.10.0 |
| Pydantic | 2.14.4 |
| uvicorn | 0.56.0 |
| shapely | 2.2.0 |
| pyproj | 3.7.2 |
| PyYAML | 6.0.4 |
| numpy | 2.4.6 |
| httpx | 0.29.0 |
| pytest | 9.2.0 |

The backend environment is fully separate from the pipeline environment. The
backend process never imports `src.audit.*`; it only reads registry files.

### Frontend toolchain

| Component | Version |
|-----------|---------|
| Node.js | 24.14.1 |
| npm | 11.11.0 |
| Vite | ^5.4.11 |
| TypeScript | ^5.7.2 |
| React | ^18.3.1 |
| React Router | ^6.30.0 |
| TanStack Query | ^5.62.0 |
| MapLibre GL JS | ^4.7.1 |
| motion | ^11.18.0 |
| openapi-fetch | ^0.13.0 |
| openapi-typescript | ^7.4.4 |
| Vitest | ^2.1.8 |

---

## 3. Entry points and commands

All entry points are `python -m <module>` from the repository root. The
canonical invocation in this environment is
`conda run -n geospectra-app python -m ...`.

| Module | Role | Writes? | Network? |
|--------|------|---------|----------|
| `src.audit.prepare` | Validate plot/boundary, acquire sources, build cache | Yes (cache/boundary) | Yes (unless `--dry-run`/`--validate-only`) |
| `src.audit.build_series` | Phase 2–4 analysis (descriptive, inference, change) | Yes (analysis tree) | No |
| `src.audit.run_audit` | `build_series` + verdict + provenance bundle | Yes (analysis, audit_result, bundle) | No |
| `src.audit.inspect_cache` | Read-only cache inspection | No | No |
| `src.audit.inspect_analysis` | Read-only analysis/verdict inspection | No | No |
| `src.audit.verify_bundle` | Re-hash and verify a provenance bundle | No | No |
| `src.audit.report.make_report` | Build one-page PDF + summary | Yes (reports) | No |
| `src.audit.report.verify_report` | Verify PDF/report against its bundle | No | No |
| `src.audit.validation` | Synthetic injection validation suite | Yes (temporary trees) | No |

### 3.1 `prepare`

```
python -m src.audit.prepare --plot PLOT [--config CFG] [--out-root DIR]
    [--sources s2,worldcover,hansen,chirps,s1] [--validate-only] [--dry-run]
    [--overwrite] [--max-scenes N]
```

- `--validate-only` writes only validated boundary outputs, no downloads.
- `--dry-run` prints the acquisition plan and writes nothing.
- `--overwrite` re-downloads requested sources and replaces the cache manifest.
- `--max-scenes` is a debug cap applied after de-duplication and **is part of the
  cache key**.

### 3.2 `build_series` (Phase 2–4)

```
python -m src.audit.build_series --plot PLOT [--phase {2,3,4}] [--config CFG]
    [--out-root DIR] [--exclude-plots-dir DIR] [--overwrite] [--dry-run]
```

- Requires an existing Phase 1 cache.
- `--phase 2` = descriptive only, `3` = plus inference/persistence,
  `4` = all plus pixel change detection and cover mix.
- `--dry-run` reads JSON/CSV metadata only and writes nothing.

### 3.3 `run_audit` (Phase 5A)

```
python -m src.audit.run_audit --plot PLOT [--config CFG] [--out-root DIR] [--overwrite]
```

Internally calls `build_series.run_analysis(..., phase=4)`, then the verdict
engine, updates `audit_result.json`, appends to `audit_log.jsonl`, and creates a
provenance bundle. It never touches the network.

### 3.4 Report generation and verification

```
python -m src.audit.report.make_report --plot-dir DIR [--bundle ID|latest] [--out-root DIR]
python -m src.audit.report.verify_report REPORTS/<bundle_id>/
```

`make_report` verifies the bundle first; a bundle failure still produces a PDF
but adds a warning banner. `verify_report` prints `PASS` or a precise failure
list and exits non-zero on failure.

### 3.5 Test suite

```
python -m pytest tests/ -q
```

The recorded baseline result for this checkout is **578 passed, 147 warnings,
11 subtests passed in 148.18s** (details in `docs/phases/PHASE_1_REPORT.md`).

---

## 4. Data flow and directory layout

```
data/audit/<plot_id>/
├── plot.json                     # copy of the validated input plot
├── boundary.geojson              # repaired, reprojected EPSG:4326 boundary
├── boundary_report.json          # area, UTM EPSG, validity, discrepancy
├── audit_result.json             # machine-readable result (Phase 5A adds verdict)
├── audit_log.jsonl               # append-only hash-chained log
├── cache/<cache_key>/            # Phase 1 content-addressed cache
│   ├── acquisition_manifest.json
│   ├── grid.json
│   ├── plot_mask.tif
│   ├── s2/  s1/  worldcover/  hansen/  rainfall/
├── analysis/<analysis_key>/      # Phase 2–4 outputs
│   ├── analysis_manifest.json
│   ├── baseline/  control/  composites/  series/
│   ├── inference/  persistence/  changes/  charts/  verdict/
├── bundles/<bundle_id>/          # tamper-evident provenance copy
└── reports/<bundle_id>/          # one-page PDF report + summary + metadata
```

### 4.1 Key derivation

- `cache_key` = content hash of the acquisition fingerprint + plot/boundary
  inputs. Stored in full (64 hex chars); the directory uses the first 16.
- `analysis_fingerprint` = SHA-256 of analysis-relevant config fields.
- `inputs_digest` = digest of the cache files and scene files used.
- `analysis_key = sha256(canonical_json({cache_key, analysis_fingerprint,
  phase: 4, inputs_digest}))[:16]`.
- `bundle_id` = derived from the bundle/entry hashes (first 16 hex chars).

Because `analysis_key` includes `inputs_digest`, a change in cached inputs
produces a new analysis directory; unchanged inputs re-use the same directory
and print `Analysis is up to date`.

### 4.2 Observed example identities

| Item | Value |
|------|-------|
| Plot | `example` (synthetic 200 m × 200 m near Bengaluru) |
| Cache key (full) | `5e62bd9684316b7f113568b457e59950e965a1c9bd4ac094a92cba32cd1aab0f` |
| Cache dir | `cache/5e62bd9684316b7f` |
| Window | 2022-01-01 → 2023-04-30 |
| Grid | 461 × 461 px, 10 m, EPSG:32643 |
| Latest analysis key | `9afb527323e3c52e` |
| Latest bundle | `67a74072fd19563a` |
| Bundle verification | PASS |
| Verdict | `needs_field_verification` (confidence null / `not_applicable`) |

---

## 5. Artifacts and formats

### 5.1 `plot.json` (input contract, schema 1.0)

Required keys: `schema_version`, `plot_id`, `name`, `boundary.path`,
`plantation_start_date`, `audit_end_date`, `reported_area_ha`. Optional keys
include `synthetic` and `source_note`. Unknown keys are rejected. Dates must be
strict ISO `YYYY-MM-DD` and real calendar dates. `boundary` accepts GeoJSON,
KML or Shapefile and must be EPSG:4326.

### 5.2 Boundary outputs

- `boundary.geojson` — repaired geometry in EPSG:4326.
- `boundary_report.json` — geodesic and UTM areas, projected CRS, validity,
  repair notes, reported-vs-mapped discrepancy, `small_plot_flag`.

### 5.3 Cache (`cache/<cache_key>/`)

- `acquisition_manifest.json` — schema version, plot id, full cache key,
  `created_utc`, `code_commit`, `code_dirty`, `config_hash`,
  `acquisition_fingerprint`, `boundary_sha256`, window, grid, `plot_mask`
  summary, per-source status/items, scene inventory.
- `grid.json` — raster grid specification shared by all cached rasters.
- `plot_mask.tif` — boolean plot mask.
- `s2/index.json`, `s1/index.json` — per-source scene indexes.
- scene GeoTIFFs, WorldCover/Hansen rasters, CHIRPS monthly CSV.

`inspect_cache` prints source statuses, scenes by year, median valid fraction,
and ends with
`Grid consistency: all cached rasters share the manifest grid.`

### 5.4 Analysis (`analysis/<analysis_key>/`)

| Path | Format | Meaning |
|------|--------|---------|
| `analysis_manifest.json` | JSON | schema, keys, phase, `inputs_digest`, `input_hashes`, `scene_files`, output hashes, sources status |
| `baseline/baseline_features.tif` | GeoTIFF | median NDVI/BSI/n_obs baseline rasters |
| `baseline/baseline_summary.json` | JSON | baseline statistics/reliability |
| `control/control_pixels.tif` | GeoTIFF | matched control pixel raster |
| `control/control.geojson` | GeoJSON | control region polygons |
| `control/control_report.json` | JSON | matching quality, SMD, exclusion counts |
| `composites/season_<year>.tif` | GeoTIFF | seasonal NDVI/BSI/NDBI composites |
| `series/s2_series.csv` | CSV | per-scene plot vs control NDVI/BSI/NDBI |
| `series/s1_series.csv` | CSV | per-scene SAR VH/VV |
| `series/annual_summary.csv` | CSV | per-season aggregates, rainfall context |
| `series/did_seasons.csv` | CSV | DiD estimate, CI, placebo p, MDE |
| `series/placebo_dids.csv` | CSV | pseudo-plot DiD values |
| `series/cover_fractions.csv` | CSV | vegetation class fractions per season |
| `inference/placebo_summary.json` | JSON | placebo calibration |
| `persistence/persistence.json` | JSON | Theil-Sen slope, Mann-Kendall, changepoint |
| `changes/change_class.tif` | GeoTIFF | pixel change class |
| `changes/change_first_date.tif` | GeoTIFF | first change date |
| `changes/persists.tif` | GeoTIFF | persistence mask |
| `changes/changes.geojson` | GeoJSON | candidate polygons (may be empty) |
| `changes/changes_summary.json` | JSON | change statistics |
| `charts/trajectory.png` | PNG | plot vs control NDVI trajectory |
| `charts/inference.png` | PNG | DiD per season with CI/placebo band |
| `charts/changes.png` | PNG | encroachment timeline |
| `verdict/verdict.json` | JSON | state, confidence, evidence, decision trace |

CSV headers (example) show that the first column is `plot_id`, followed by
numeric/time fields. Chart payloads pass full row dicts to the worker, but the
chart code does not render `plot_id`.

### 5.5 `audit_result.json`

Aggregated machine-readable result: plot/boundary metadata, acquisition summary,
baseline, control, inference, persistence, changes, cover, run metadata and
(Phase 5A) verdict. It is schema-validated before and after the verdict is
frozen in. A volatile run id is excluded from the core hash.

### 5.6 `audit_log.jsonl`

Append-only hash chain. Each entry records `prev_entry_sha256` and
`entry_sha256 = sha256(canonical_json({bundle_sha256, prev_entry_sha256, ...}))`.
`verify_bundle` checks the chain end-to-end.

### 5.7 Bundle (`bundles/<bundle_id>/`)

Copies: `audit_result.json`, `verdict.json`, `boundary.geojson`,
`changes.geojson`, `encroachment.geojson`, `acquisition_manifest.json`,
`analysis_manifest.json`, `plot.json`, `config.json`, `environment.json`,
per-series CSVs, `control_report.json`, `persistence.json`,
`placebo_summary.json`, `charts/*.png`, `provenance.json`, `reproduce.md`.

`provenance.json` records `bundle_sha256`, `entry_sha256`, file list with
per-file SHA-256 and byte sizes, `config_hash`, `analysis_fingerprint`,
`cache_key`, `boundary_sha256`, `code_commit`, `code_dirty`,
`dirty_warning`, and `result_core_sha256`.

### 5.8 Report (`reports/<bundle_id>/`)

- `report.pdf` — one-page PDF (map, trajectory, DiD, verdict panel, evidence
  table, QR code, provenance box).
- `summary.json` — machine-readable summary (boundary, code, files, verdict,
  key numbers).
- `report.json` — `bundle_id`, `bundle_sha256`, `pdf_sha256`, `qr_payload`
  (`geospectra:v1:<plot_id>:<bundle_id>:<bundle_sha256>`), figure status.
- `figures/{map,trajectory,did}.png`.

`verify_report` checks the PDF hash, bundle hash linkage, QR payload shape and
bundle verification. It returns PASS for the baseline report
(`reports/67a74072fd19563a`).

---

## 6. Configuration and keying

### 6.1 `AuditConfig`

`src/audit/config.py` defines a frozen dataclass with explicit defaults. Unknown
JSON keys are rejected; an override file may contain only the keys to change.
Two field groups matter:

- **Acquisition fields** (`_ACQUISITION_FIELDS`): resolution, bands, cloud
  threshold, region/plot pixel minimums, control rings, window/margin, baseline
  years, seasonal window, earliest reliable date, STAC URL, WorldCover year,
  Sentinel-1 settings, CHIRPS settings, Hansen settings. These change cached
  bytes and therefore `acquisition_fingerprint`.
- **Analysis fields** (`_ANALYSIS_FIELDS`): control matching, baseline/series
  minimums, SMD thresholds, monsoon months, bootstrap/placebo settings,
  persistence/change thresholds, cover-state thresholds, verdict gates. These
  do not change cached bytes but do change `analysis_fingerprint`.

`config_hash` covers the whole configuration; it is provenance evidence.
`acquisition_fingerprint` covers acquisition fields only, so changing a
later-phase threshold does not invalidate a reusable cache.

### 6.2 Config files present

| File | Effect |
|------|--------|
| `configs/audit_long.json` | `baseline_years: 2` |
| `configs/audit_long_spec.json` | `baseline_years: 2`, `change_ndvi_drop: 0.15`, `change_z_min: 3.0` |

### 6.3 Keying implications

- Re-running with the same config and same inputs re-uses the same
  `analysis_key` and prints `Analysis is up to date`.
- Changing an analysis threshold creates a new `analysis_key` and a new
  analysis directory.
- Changing an acquisition field changes the cache key and requires a new cache.
- `inputs_digest` includes scene file hashes, so any cache mutation changes the
  analysis key.

---

## 7. stdout and stage detection

The pipeline has **no structured progress channel** (no JSON-lines events, no
percentage fields). A future orchestrator must either parse these stable text
markers or wrap the Python entry points directly. The markers below are the
contract observed in source and in read-only runs.

### 7.1 `prepare`

| Stage | Marker |
|-------|--------|
| Plan | `GeoSpectra audit acquisition plan (dry run)` |
| Validated | `Validated plot <plot_id>.` |
| Recovered | `Recovered interrupted audit manifest: <path>` |
| Cache current | `Audit cache is up to date: <cache_dir>` |
| Source ran | `  <source>: ran (<stale>)` |
| Cache complete | `Audit cache complete: <cache_dir>` |

Exit codes: `0` complete/up_to_date/validated/dry_run; `2` config/schema/
boundary/acquisition/cache/season error; `1` other failure.

### 7.2 `build_series`

| Stage | Marker |
|-------|--------|
| Plan | `GeoSpectra Phase <n> analysis plan (dry run)` |
| Current | `Analysis is up to date: <analysis_dir>` |
| Complete | `Analysis complete: <analysis_dir>` |

Exit codes: `0` complete/up_to_date/dry_run; `2` config/schema/analysis error;
`1` other failure.

### 7.3 `run_audit`

| Stage | Marker |
|-------|--------|
| Verdict | `Verdict: <state>` |
| Confidence | `  confidence: <value or "not applicable (label)">` |
| Headline | `  headline: <text>` |
| Bundle | `Bundle: <bundle_dir>` |
| Entry hash | `  entry_sha256: <hex>` |
| Dirty warning | `  <dirty_warning>` (only when code is dirty) |

Exit codes: `0` success; `2` schema/config error; `1` analysis/verdict/bundle
error.

### 7.4 Report

`make_report` prints:

```
Report: <report_dir>/report.pdf
Summary: <report_dir>/summary.json
Report meta: <report_dir>/report.json
WARNING: bundle failed verification (...); ... (only on failure)
```

### 7.5 Stage-detection caveats

- Chart rendering happens in isolated child processes. A chart failure becomes a
  `CHART_FAILED` warning recorded in the analysis manifest; the parent analysis
  still succeeds. `inspect_analysis` reports `Chart (...): missing (CHART_FAILED
  recorded in manifest)`.
- `run_audit` prints the verdict before the bundle path, so a UI must not treat
  "Verdict:" as completion; wait for `Bundle:` (or process exit 0).
- There is no per-source progress. Long acquisition phases print only the final
  source statuses.
- Because `analysis_key` depends on `inputs_digest`, the same plot/config can
  point at different analysis directories across runs if cache files change.

---

## 8. Identical-PNG investigation (read-only, no fix)

### 8.1 Question

Repeated analyses appeared to produce identical chart PNGs across different
analysis directories. The concern was cross-run chart leakage (charts reading a
global "latest" directory).

### 8.2 Method

- Enumerated every `charts/*.png` under `data/audit/example/analysis/*`,
  `data/audit/example_long/analysis/*` and `data/audit/demo/*/analysis/*`.
- Computed SHA-256 (first 16 hex chars shown).
- Compared the underlying series CSVs between analyses that shared a PNG hash.
- Compared the chart payload shape in `src/audit/charts.py` and
  `src/audit/chart_worker.py`.

### 8.3 Observed hashes (`data/audit/example/analysis/*`)

| Analysis key | trajectory.png | inference.png | changes.png |
|--------------|----------------|---------------|-------------|
| `3c223764c566716a` | `CDC4BF88846F46D0` | `A51A94BF840F282F` | `5BC7D4794A996033` |
| `7efcb19636492e38` | `CDC4BF88846F46D0` | — | — |
| `8b35cadcf81bd2de` | `CDC4BF88846F46D0` | `A51A94BF840F282F` | — |
| `95778151e262630b` | `CDC4BF88846F46D0` | `A51A94BF840F282F` | `84EF18FFC82557DC` |
| `9afb527323e3c52e` | `CDC4BF88846F46D0` | `A51A94BF840F282F` | `5BC7D4794A996033` |

`data/audit/demo/inj-378d6a6f9780/analysis/57fa9e1c7b448bc9` also produces
`CDC4BF88846F46D0` / `A51A94BF840F282F` / `5BC7D4794A996033` — identical to
the `example` analyses.

Other demo injections produce distinct hashes (for example `95A3B3D108AACFB5`,
`C20B4B43256ABC47`, `95484A59DE0C4BC1`, `0FF03E1B8831D587`,
`56DC3F739613E01B`), showing the charts do respond to changed inputs.

`example_long` trajectory hashes split into two groups:
`745E5CCAF18F1177` and `A90BCEEDE3DC909D`; within each group the charts are
identical. The split corresponds to rainfall-field differences.

### 8.4 Root cause

Comparing `example/analysis/9afb527323e3c52e/series/*.csv` with
`demo/inj-378d6a6f9780/analysis/57fa9e1c7b448bc9/series/*.csv`:

- `s2_series.csv` and `annual_summary.csv` differ **only** in the first column
  (`plot_id`: `example` vs `inj-378d6a6f9780`).
- `did_seasons.csv` differs only in the same way.
- Every numeric/time value used for plotting is byte-for-byte identical.

The chart payload (`src/audit/charts.py` → `chart_worker.py`) includes the full
row dictionaries, but the plotting code does not render `plot_id`. Matplotlib
therefore receives identical plotted data and emits identical PNG bytes
(deterministic `savefig` at fixed dpi, no timestamps embedded).

### 8.5 Conclusion

**There is no evidence of cross-run chart leakage.** Identical PNGs occur because
the chart-relevant numeric inputs are identical; the only CSV difference
(`plot_id`) is not plotted. Different inputs produce different hashes. The
"repeated PNG" observation is explained by shared inputs, not by a global
"latest" read.

**No fix was applied.** Run-scoped chart input isolation is still recommended for
Phase 2; see §10 and `docs/phases/PROPOSED_CHANGES.md`.

---

## 9. Verification chain

### 9.1 `verify_bundle`

Checks, in order:

1. Every file hash in `provenance.json` matches the file.
2. The bundle hash matches the canonical file list.
3. The entry hash matches `{bundle_sha256, prev_entry_sha256, ...}`.
4. The `result_core_sha256` matches `audit_result.json` minus the volatile run id.
5. The boundary hash matches `boundary.geojson` and `plot.json`.
6. The `audit_log.jsonl` hash chain is unbroken.

Observed: `PASS: bundle 67a74072fd19563a is consistent.`

What it does **not** prove: imagery authenticity, legal compliance, or that a
signing key exists. It is tamper-evidence relative to a held copy of the log, not
a blockchain.

### 9.2 `verify_report`

Checks the PDF SHA-256 against `report.json`, the bundle hash linkage, the QR
payload shape (`geospectra:v1:<plot_id>:<bundle_id>:<bundle_sha256>`), and runs
`verify_bundle`. Observed: `PASS`.

### 9.3 Implication for the API

A Phase 2 API must preserve the invariant that charts, maps and reports are
built from **one explicit run/analysis directory**, never a global latest
lookup. The pipeline's own report path still accepts `--bundle latest`, which
is an ambiguity to remove at the orchestration layer.

---

## 10. Risks for Phases 2–4

| Risk | Evidence | Phase 2 mitigation |
|------|----------|--------------------|
| `--bundle latest` ambiguity | `make_report` defaults to `latest`, resolved by `provenance.generated_utc` then mtime | Always pass an explicit bundle id; add run-scoped artifact lookup |
| Stage detection by text | No structured progress; markers are printed lines | Wrap entry points or parse markers with a tested adapter; don't infer completion from "Verdict:" |
| Chart failures are warnings | `CHART_FAILED` recorded in manifest, analysis still succeeds | Surface chart status per run; don't claim charts exist unless files exist |
| Cache mutation changes analysis key | `inputs_digest` includes scene hashes | Treat cache as immutable; pin per-site cache; record expected key |
| Config drift | `analysis_fingerprint` changes with thresholds | Persist the exact config per run; expose it in run metadata |
| Environment drift | `environment.json` records library versions only | Pin Python/packages; record backend version separately from pipeline version |
| Report regeneration overwrites | `reports/<bundle_id>/` is keyed by bundle | Never regenerate during demo without a run id; keep fallback report labelled |
| Path safety | Registry validates site ids; report paths are CLI-driven | Keep run-scoped dirs, reject traversal, resolve under root |
| Concurrent runs | Analysis dirs are keyed by inputs; two runs with same inputs collide | Use unique run ids and immutable run dirs for orchestration |
| Offline requirement | Pipeline is offline after `prepare`; report is offline | Pre-acquire caches; disable network in rehearsal |
| Chart payload includes unused columns | Full row dicts serialized (including `plot_id`) | Chart output is correct today, but scope payloads to plotted fields for auditability |

### 10.1 Specific Phase 2 questions

- **Stage detection:** Which markers are stable enough to parse? Recommendation:
  treat `prepare`/`build_series` return values and exit codes as authoritative,
  and use stdout markers only for human-readable logs. The Python entry points
  return status dicts (`complete`, `up_to_date`, `dry_run`, etc.) that a
  service layer can consume without text parsing.
- **Run-output isolation:** The pipeline writes `analysis/<key>` and
  `bundles/<id>` under the plot directory. Phase 2 should create an immutable
  run directory per request and copy/reference only that run's artifacts. The
  existing `analysis_key` is input-addressed, not run-addressed, so two identical
  runs share an analysis directory. The orchestrator must not assume a new
  directory per run.

---

## 11. Commands used during inspection (read-only)

```powershell
conda run -n geospectra-app python -m src.audit.inspect_cache data/audit/example
conda run -n geospectra-app python -m src.audit.inspect_analysis data/audit/example
conda run -n geospectra-app python -m src.audit.verify_bundle data/audit/example/bundles/67a74072fd19563a
conda run -n geospectra-app python -m src.audit.report.verify_report data/audit/example/reports/67a74072fd19563a
conda run -n geospectra-app python -m src.audit.prepare --plot data/audit/example/plot.json --out-root data/audit --dry-run
conda run -n geospectra-app python -m src.audit.build_series --plot data/audit/example/plot.json --out-root data/audit --dry-run
```

Observed tails:

```
Grid consistency: all cached rasters share the manifest grid.
All analysis outputs and series references are consistent.
PASS: bundle 67a74072fd19563a is consistent.
PASS
```

No pipeline file was written by these commands. `--dry-run` explicitly prints
`No files were written and no network requests were made (dry run).`

---

## 12. Summary

- The pipeline is a set of `python -m` CLIs with content-addressed caches,
  input-addressed analysis directories, hash-chained logs, tamper-evident
  bundles and verifiable one-page reports.
- Configuration is explicit and split into acquisition vs analysis fingerprints.
- Stage detection currently relies on stable stdout markers and exit codes;
  there is no structured progress channel.
- The repeated-PNG concern is explained: identical plotted inputs produce
  identical PNGs; `plot_id` differences are not plotted. No leakage was found.
- The main Phase 2 risks are `latest`-bundle ambiguity, text-based stage
  detection, chart-failure handling, cache immutability and run/output
  isolation. Proposals (not edits) are recorded in
  `docs/phases/PROPOSED_CHANGES.md`.
