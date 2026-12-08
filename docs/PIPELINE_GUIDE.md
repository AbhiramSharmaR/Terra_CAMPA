# CAMPA Audit Engine — Pipeline Guide

A complete reference for running the pipeline from a fresh plot through to a
verified PDF report, using the **`geospectra-app` conda environment** that
already has all the geospatial dependencies.

---

## Environment

All commands below must be run with the `geospectra-app` conda env active.

```powershell
# Activate the environment (do this once per terminal session)
conda activate geospectra-app

# Always run from the repo root
cd "C:\Users\Abhiram\Desktop\GeoTerra\TerraMind-Sentinel2"
```

Alternatively, prefix every command with `conda run -n geospectra-app` to skip
activation:

```powershell
conda run -n geospectra-app python -m src.audit.inspect_cache data/audit/example
```

---

## 1. What You Start With — a `plot.json`

Every audit begins with a plot definition file. The minimum required fields:

```json
{
  "schema_version": "1.0",
  "plot_id": "my_plot_001",
  "name": "Human-readable name",
  "boundary": {
    "path": "path/to/boundary.geojson"
  },
  "plantation_start_date": "2021-06-15",
  "audit_end_date": "2024-04-30",
  "reported_area_ha": 12.5,
  "synthetic": false,
  "source_note": "CAMPA diversion lot 2021/KA/042"
}
```

**Boundary formats accepted:** GeoJSON (`.geojson`), KML (`.kml`), Shapefile
(`.shp`). The boundary must be in EPSG:4326 (WGS-84 lat/lon).

The example plot already on disk is at `data/audit/example/plot.json` — a
synthetic 200 m × 200 m square near Bengaluru used to smoke-test the pipeline.
All commands below use it as a concrete reference.

---

## 2. Phase 1 — Data Acquisition

Downloads Sentinel-2, WorldCover, Sentinel-1, CHIRPS rainfall, and Hansen GFC
into a content-addressed cache under `data/audit/<plot_id>/cache/`.

```powershell
python -m src.audit.prepare `
    --plot data/audit/example/plot.json `
    --out-root data/audit
```

**Key flags:**

| Flag | Purpose |
|------|---------|
| `--plot` | Path to `plot.json` (required) |
| `--config` | Optional JSON config override (e.g. `configs/audit_long.json`) |
| `--out-root` | Output root directory (default: `data/audit`) |
| `--sources` | Comma-separated subset: `s2,worldcover,hansen,chirps,s1` |
| `--validate-only` | Validate boundary and write `boundary.geojson` only — no downloads |
| `--dry-run` | Print the acquisition plan without downloading anything |
| `--overwrite` | Re-download sources even if cache already exists |

**What gets created:**

```
data/audit/example/
├── plot.json                          ← copy of your input
├── boundary.geojson                   ← reprojected, cleaned boundary
├── boundary_report.json               ← area, UTM EPSG, validity checks
└── cache/
    └── 5e62bd9684316b7f/              ← 16-char content-addressed cache key
        ├── acquisition_manifest.json  ← source statuses, scene IDs, window
        ├── grid.json                  ← raster grid specification
        ├── plot_mask.tif              ← boolean mask of the plot polygon
        ├── s2/                        ← Sentinel-2 scene GeoTIFFs + index.json
        ├── s1/                        ← Sentinel-1 RTC GeoTIFFs + index.json
        ├── worldcover/                ← ESA WorldCover mosaic
        ├── hansen/                    ← Hansen GFC loss year / treecover raster
        └── rainfall/                  ← CHIRPS monthly CSV
```

**To inspect the cache after Phase 1:**

```powershell
python -m src.audit.inspect_cache data/audit/example
```

Expected last line: `Grid consistency: all cached rasters share the manifest grid.`

> **Note — existing example cache:** The example plot already has a complete
> Phase 1 cache on disk. Running `prepare` on it will print `up_to_date` and
> make no changes, unless you pass `--overwrite`.

---

## 3. Phase 2–4 Analysis + Phase 5A Verdict

Runs entirely offline. Reads the Phase 1 cache, computes baseline NDVI/BSI,
matches a control region, builds the DiD time series, runs persistence tests,
detects pixel-level changes, then renders a three-state verdict with confidence
score and provenance bundle.

```powershell
python -m src.audit.run_audit `
    --plot data/audit/example/plot.json `
    --out-root data/audit
```

**What gets created:**

```
data/audit/example/
├── audit_result.json          ← full machine-readable audit result
├── audit_log.jsonl            ← append-only hash-chained audit log
└── analysis/
    └── 9afb527323e3c52e/      ← analysis key (changes with inputs or config)
        ├── analysis_manifest.json
        ├── baseline/
        │   ├── baseline_features.tif    ← median NDVI, BSI, n_obs rasters
        │   └── baseline_summary.json
        ├── control/
        │   ├── control_pixels.tif       ← matched control region raster
        │   ├── control.geojson          ← control region as polygons
        │   └── control_report.json      ← match quality, SMD, exclusion counts
        ├── composites/
        │   └── season_<year>.tif        ← NDVI/BSI/NDBI median composite per season
        ├── series/
        │   ├── s2_series.csv            ← per-scene plot vs control NDVI
        │   ├── s1_series.csv            ← per-scene SAR VH/VV
        │   ├── annual_summary.csv       ← per-season aggregated statistics
        │   ├── did_seasons.csv          ← DiD estimate + CI per season
        │   ├── placebo_dids.csv         ← pseudo-plot DiD values
        │   └── cover_fractions.csv      ← vegetation class fractions per season
        ├── inference/
        │   └── placebo_summary.json     ← placebo calibration details
        ├── persistence/
        │   └── persistence.json         ← Theil-Sen slope, MK test, changepoint
        ├── changes/
        │   ├── change_class.tif         ← pixel change class raster
        │   ├── changes.geojson          ← encroachment polygons (may be empty)
        │   └── changes_summary.json
        ├── charts/
        │   ├── trajectory.png           ← plot vs control NDVI over time
        │   ├── inference.png            ← DiD per season with CI + placebo band
        │   └── changes.png              ← encroachment timeline
        ├── verdict/
        │   └── verdict.json             ← state, confidence, evidence, trace
        └── ...
```

**Verdict output printed to terminal:**

```
Verdict: needs_field_verification
  confidence: not applicable (not_applicable)
  headline: Field inspection required: no complete post-planting seasons.
Bundle: data\audit\example\bundles\67a74072fd19563a
  entry_sha256: a0de12fe59b108b2f719b2a26e930003b688c37bd5da123caba6851907b1c049
```

The three possible verdict states:

| State | Meaning |
|-------|---------|
| `on_track` | Greening trajectory consistent with plantation, control-adjusted, rainfall-normalised |
| `needs_field_verification` | Insufficient evidence to call either way — send inspector |
| `likely_non_compliant` | Trajectory, persistence, or encroachment evidence raises concern |

---

## 4. Inspect the Analysis Results

```powershell
python -m src.audit.inspect_analysis data/audit/example
```

This prints:
- Plot metadata and analysis key
- Control match quality (SMD before/after, matched pixels)
- Baseline NDVI/BSI statistics
- Sentinel-2 and Sentinel-1 scene counts by year
- Annual summary with DiD, rainfall anomaly
- Persistence test results (trend slope, Mann-Kendall)
- Cover-state fractions per season
- Change detection summary
- Verdict decision trace with pass/fail per check

**Expected output on the example plot (excerpt):**

```
Verdict (Phase 5):
  state=needs_field_verification confidence=null label=not_applicable
  reason: only 1 complete post-planting season(s); at least 2 are required
  decision_trace (6 checks):
    [PASS] G1_pixel_statistics
    [PASS] G1_control_quality
    [PASS] G1_baseline_reliability
    [FAIL] G1_has_post_seasons: n_complete_post_seasons=1, min_required=2
    [PASS] G1_geometry_repairs
    [PASS] G1_area_discrepancy
```

The `audit_end_date` of `2023-04-30` gives only one complete post-planting
season in the Jan–Apr window, so the engine correctly withholds a verdict. Push
the audit_end_date out to 2024 or 2025 for a plot with real plantation history
to see `on_track` or `likely_non_compliant`.

---

## 5. Verify the Provenance Bundle

```powershell
python -m src.audit.verify_bundle data/audit/example/bundles/67a74072fd19563a
```

Expected: `PASS: bundle 67a74072fd19563a is consistent.`

This checks:
- Every file hash in `provenance.json` matches the actual file content
- The `result_core_sha256` matches `audit_result.json` (minus volatile run-id)
- The boundary hash matches `boundary.geojson`
- The `audit_log.jsonl` hash chain is unbroken

If any file was modified after the run, verify prints `FAIL` with the specific
mismatched file.

---

## 6. Phase 5B — PDF Report Generation

```powershell
python -m src.audit.report.make_report `
    --plot-dir data/audit/example `
    --bundle latest `
    --out-root data/audit
```

Outputs to `data/audit/example/reports/<bundle_id>/`:
- `report.pdf` — one-page audit report with map, trajectory chart, DiD chart,
  verdict panel, evidence table, QR code
- `summary.json` — machine-readable summary for dashboard/API consumption
- `report.json` — full report metadata

**Key flags:**

| Flag | Purpose |
|------|---------|
| `--plot-dir` | Path to `data/audit/<plot_id>` |
| `--bundle` | Bundle ID or `latest` (default: latest) |
| `--out-root` | Output root (default: `data/audit`) |

---

## 7. Run the Full Pipeline End to End

The complete sequence for a new plot (replace paths with your own):

```powershell
# Step 1 — Acquire data (network required)
python -m src.audit.prepare `
    --plot data/audit/my_plot/plot.json `
    --out-root data/audit

# Step 2 — Analyse + verdict (fully offline)
python -m src.audit.run_audit `
    --plot data/audit/my_plot/plot.json `
    --out-root data/audit

# Step 3 — Inspect results
python -m src.audit.inspect_analysis data/audit/my_plot

# Step 4 — Verify provenance
python -m src.audit.verify_bundle data/audit/my_plot/bundles/latest

# Step 5 — Generate PDF report
python -m src.audit.report.make_report `
    --plot-dir data/audit/my_plot `
    --bundle latest
```

---

## 8. Re-run Analysis on the Example Plot (Offline Demo)

The example plot has a complete Phase 1 cache on disk — no network needed.
You can re-run Phases 2–5 and generate a fresh report right now:

```powershell
# Re-run analysis (uses existing cache, no downloads)
python -m src.audit.run_audit `
    --plot data/audit/example/plot.json `
    --out-root data/audit

# Verify the new bundle (bundle ID will differ — that is expected)
python -m src.audit.verify_bundle `
    data/audit/example/bundles/<new_bundle_id>

# Generate report
python -m src.audit.report.make_report `
    --plot-dir data/audit/example `
    --bundle latest
```

> **Why does the bundle ID change?** Each run generates a new `run_id` and
> timestamp, which produces a new `entry_sha256` and therefore a new bundle
> directory name. The `result_core_sha256` inside the bundle should be
> **identical** between runs with the same inputs and clean code — that is
> the tamper-evidence guarantee.

---

## 9. Config Overrides

The default config (`AuditConfig` in `src/audit/config.py`) uses a Jan–Apr
seasonal window suitable for the Indian dry season. Override it for other
geographies or longer baselines:

```powershell
# 2-year baseline, tighter change threshold (audit_long_spec.json)
python -m src.audit.run_audit `
    --plot data/audit/example/plot.json `
    --config configs/audit_long_spec.json `
    --out-root data/audit
```

**Available config files:**

| File | What it changes |
|------|----------------|
| `configs/audit_long.json` | `baseline_years: 2` |
| `configs/audit_long_spec.json` | `baseline_years: 2`, `change_ndvi_drop: 0.15`, `change_z_min: 3.0` |

Create your own by starting from the defaults in `src/audit/config.py` and
writing a JSON file with only the keys you want to override — all other keys
keep their defaults.

---

## 10. Existing Example Data Summary

The example data at `data/audit/example/` is a fully completed synthetic run:

| Property | Value |
|----------|-------|
| Plot ID | `example` |
| Location | 77.600°E 12.850°N (near Bengaluru, Karnataka) |
| Size | 200 m × 200 m (4.00 ha UTM) |
| Plantation start | 2022-07-01 |
| Audit end | 2023-04-30 |
| Sentinel-2 scenes | 44 written (2 skipped for cloud cover) |
| Sentinel-1 scenes | 37 |
| Cache key | `5e62bd9684316b7f` |
| Latest analysis key | `9afb527323e3c52e` |
| Latest bundle | `67a74072fd19563a` |
| Bundle verification | **PASS** |
| Verdict | `needs_field_verification` |
| Verdict reason | Only 1 complete post-planting season; minimum required is 2 |
| Control quality | **good** (SMD after matching: NDVI = −0.050, BSI = +0.028) |
| Baseline reliability | **ok** (18 scenes, 400/400 valid pixels) |
| Encroachment polygons | 0 detected |

The `needs_field_verification` verdict is correct for this dataset: the
`audit_end_date` of April 2023 means only the Jan–Apr 2023 season falls
post-planting, and the engine requires at least 2 complete post-planting
seasons before it can commit to `on_track` or `likely_non_compliant`.

---

## 11. Running the Test Suite

```powershell
# Run all tests (uses existing example data, no network)
python -m pytest tests/ -v

# Run a specific phase's tests
python -m pytest tests/test_audit_phase1.py -v
python -m pytest tests/test_audit_phase5a.py -v

# Run the validation suite (synthetic injection tests)
python -m src.audit.validation --help
```

---

## 12. Troubleshooting

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| `ModuleNotFoundError: No module named 'numpy'` | Wrong Python environment | `conda activate geospectra-app` |
| `Error: audit_result.json not found` | Phase 1 not yet run | Run `prepare` first |
| `Error: analysis failed` | Missing or corrupt cache | Re-run `prepare --overwrite` |
| `FAIL: bundle ... has N problem(s)` | File modified after run | Re-run `run_audit` to generate a fresh bundle |
| `Cache key changed on re-run` | Input file changed (boundary, plot.json) | Expected — a new cache key means new data |
| Phase 1 produces `up_to_date` and nothing downloads | Cache already complete | Pass `--overwrite` to force re-download |
| `needs_field_verification: only 1 complete season` | `audit_end_date` too early | Extend `audit_end_date` to cover ≥2 post-planting seasons |
| Trajectory chart missing or empty | Matplotlib crash in subprocess | Check `charts/` directory; a `.result.json` sidecar will contain the error message |
