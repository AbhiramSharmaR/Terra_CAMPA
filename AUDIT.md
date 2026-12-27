# Repository Audit — TerraMind-Sentinel2 (GeoTerra)

- **Audit date:** 2026-12-27 (UTC). The full test matrix was re-run on 2026-12-27 between ~14:15 and ~14:35 UTC (evening IST) against the current tree.
- **Repository audited:** `C:\Users\Abhiram\Desktop\GeoTerra\TerraMind-Sentinel2` (the only git repository; the parent `C:\Users\Abhiram\Desktop\GeoTerra` is not a git repo and contains only an empty `runs/` folder beside the repo).
- **Branch/commit audited:** `cleanup` @ `6880338` (working tree has five uncommitted documentation edits and this untracked `AUDIT.md`). This is a re-audit after six cleanup commits made on top of the earlier audited commit `36c1ab8`: `35f26ef` (offline verdict regression test), `ce0bc92` (guard retired), `4680adc` (`backend/.env` untracked), `221b243` (dead dev components / `t.png` / tracked portfolio output removed), `a431edf` (old phase reports, QA/screenshot scripts and `sample_outputs` removed), `6880338` (README rewritten; TerraMind instructions moved to `terramind/README.md`). Other branch: `main` / `origin/main` @ `896ab64` (`cleanup` is 7 commits ahead; see §7.6).
- **Scope:** whole repo, including git-ignored and untracked content (`data/`, `runs/`, `geocam_cache/`, `frontend/dist/`, `backend/.env`, caches, local envs) and the other branch.
- **Boundaries observed:** the audit is read-only. No tracked file, data file, run, cache or git state was edited, moved, deleted or committed. Tests were run as-is. **The only file written is this `AUDIT.md`.**
- **Secrets:** no secret values are printed. `backend/.env` is no longer tracked (commit `4680adc`; `.gitignore:13-16` now ignores `.env`/`.env.*`); it still exists locally, git-ignored, and contains only a `GEOCAM_PIPELINE_PYTHON` path. A location-only pattern scan of tracked files for key/token/password/private-key shapes found no matches.
- **Unverified items** are explicitly labelled **[Unverified]**. Everything else is backed by file path and line number or by a command whose output is summarised.

---

## One-page summary

**Does TerraMind output affect the final results? No.**

- TerraMind is only used by the standalone inference package at `terramind/inference_sentinel2.py` (model id `terramind_v1_base` at `:32`, loaded at `:75-102`, run at `:222-283`, embeddings saved as `.npy` at `:296-317`). Nothing in the repository reads those `.npy` files. No file under `src/audit/`, `backend/geocam_api/` or `frontend/src/` imports `terramind`, `terratorch`, `torch` or `inference_sentinel2`; the only test touching it is `tests/test_preprocessing.py:22-23`, which imports `preprocess_sentinel2` only. The chain breaks immediately after `save_embeddings()` calls `np.save(...)` at `terramind/inference_sentinel2.py:314-315`.
- Both READMEs now state this explicitly: `README.md:7-9` ("TerraMind is not connected to the audit pipeline yet") and `terramind/README.md:7-12`. `docs/CAMPA_BLUEPRINT.md:38` records "Not established; prior inspection found TerraMind embeddings but no downstream segmentation head or prediction raster."
- The application that actually produces metrics, maps, verdicts and reports is the separate **GeoSpectra audit engine** (`src/audit/`): Sentinel-2 band indices (NDVI, BSI, NDBI) from six bands (`src/audit/config.py:195`), a matched control region, seasonal difference-in-differences, placebo calibration, persistence tests, pixel change detection, a rule-based verdict engine, provenance bundles and PDF reports. It loads no ML model.
- The only TerraMind trace near the operational path is a 12-band ordering convention ("TerraMind S2L2A order") in the separate AOI-composite script `src/data/download_data.py:53,1543,1976`. The audit engine imports helper *functions* from that script (`src/audit/sources/sentinel2.py:23`, `sentinel1.py:15`, `worldcover.py:12`) but never requests embeddings.

**What the repository actually contains.** Two loosely joined codebases share one repo:

1. **GeoSpectra CAMPA audit engine + GeoCAM app** — `src/audit/` (pipeline), `backend/` (FastAPI), `frontend/` (React/Vite), `scripts/geocam/` (developer tasks), `tests/` (586 tests) and `backend/tests/` (95 collected: 94 fast + 1 slow), `configs/`, `plots/`, `docs/`.
2. **TerraMind Sentinel-2 inference package** — `terramind/` (3 scripts + `README.md`; scripts moved from the repo root in `36c1ab8`), `src/data/download_data.py` + `inspect_data.py` (AOI composite acquisition), `outputs/` (empty, git-ignored), and `terramind/README.md` (the package documentation that was split out of the old root README in `6880338`).

**Health at a glance (current tree, tests re-run).**

| Suite | Interpreter | Result |
|---|---|---|
| Root tests (`tests/`, 26 test modules) | `geospectra-app` Python 3.11.18 | **586 passed**, 155 warnings, 11 subtests, 342.06 s |
| Frontend (`npm run test`, Vitest 2.1.9) | Node v24.14.1 / npm 11.11.0 | **14 files / 68 tests passed**, 9.43 s |
| Backend fast (`-m "not slow"`) | `backend/.venv` Python 3.11.18 | **94 passed**, 1 deselected, 16 warnings, 34.27 s |
| Backend slow integration (real pipeline) | `GEOCAM_PIPELINE_PYTHON=geospectra-app` | **1 passed**, 95 warnings, 102.33 s |
| Protected-pipeline guard | — | **retired** in `ce0bc92` (scripts, baseline and `test_guard.py` deleted) |

**Main findings and risks.**

- **TerraMind is disconnected**, now clearly documented. There are no tracked `.npy` sample outputs anymore (`sample_outputs/` deleted in `a431edf`); `outputs/` contains only `.gitkeep`. `sample_data/` contains only `.gitkeep`; no sample GeoTIFF is committed (`terramind/README.md:115-116`, `.gitignore:6-7`).
- **The cleanup commits fixed the previous guard failure by retiring the guard** (`ce0bc92`): `scripts/geocam/check_pipeline_untouched.py`, `scripts/geocam/snapshot_baseline.py`, `docs/phases/PROTECTED_BASELINE.json` and `backend/tests/test_guard.py` are gone, as are the `guard` Makefile/tasks targets and the preflight guard item. Two leftovers remain: the stale doc claims in `docs/phases/INSPECTION.md:10,12,175` and `data/campa_sites/README.md:70`, and the now-unused optional `EnvironmentCapture.protected_clean` field (`backend/geocam_api/jobs/models.py:105`, `frontend/src/api/schema.ts:877`, `frontend/openapi.json:2375`) which is no longer populated by `settings.capture_environment` (`settings.py:300-324`).
- **Cleanup already applied:** `backend/.env` untracked and ignored (`.gitignore:13-16`); `t.png`, `Unbuilt.tsx`, `DevChrome.tsx`, `plots/portfolio/`, `sample_outputs/`, old phase reports, screenshot/polish scripts and the guard scripts removed; README split into `README.md` + `terramind/README.md`; machine paths replaced by placeholders in the working tree (`backend/.env.example:13`, `docs/PIPELINE_GUIDE.md:18`, `docs/phases/DEMO_RUNBOOK.md:17`, `docs/phases/ONBOARDING.md:123`, `src/audit/README.md`).
- **Several ignored "results" on disk are stale or failed:** `data/audit/demo/demo_set.json` records 0 ok / 7 errors with doubled paths (while the seven `inj-*` folders do contain bundles); `data/audit/example/analysis/` and `example_long/analysis/` each hold 5 analysis keys, two/four of which contain conflicting verdicts; `data/audit/portfolio/` is an older ignored portfolio output; `data/audit/real_loss_2023/` is partial (no `audit_result.json`).
- **New regression test is narrow:** `tests/test_verdict_regression.py` adds 8 offline cases backed by ~6.8 MB of tracked binary fixtures, but all 8 expected outcomes are the same G1 gate (`needs_field_verification`, confidence `null`, "only 1 complete post-planting season(s); at least 2 are required"). It pins the data-sufficiency path, not `on_track`/`likely_non_compliant`/confidence branches.
- **Method caveats (unchanged):** all verdict/change thresholds are declared uncalibrated starting values (`src/audit/config.py:311-326`); confidence is a heuristic, not a probability; the canopy-closure cover-gain check passes by default (`verdict.py:914`); the N1a persistence test is a last-season pixel-count proxy (`verdict.py:508-518,548`); missing rainfall data does not block `on_track`; the rain gate covers only the latest season by default.
- **Remaining machine-only setup:** the local git-ignored `backend/.env` sets `GEOCAM_PIPELINE_PYTHON` to a machine path; the conda env name `geospectra-app` is local (`README.md:36-44`); ignored data (`data/audit/example`, `example_long`, `data/campa_sites/DEV-EXAMPLE*`, `data/audit/_external`) is required by the slow test/docs; `data/audit/example/plot.json` and `example_long/plot.json` still embed absolute Windows boundary paths; ignored `data/campa_sites/ONBOARDING.md:118` still has an absolute path.
- **Tests are healthy** and touch only ignored caches: they rewrote `geocam_cache/sites/RUN-TEST/stretch.json` and `geocam_cache/sites/SITE/stretch.json` (details in §7.2). Nothing under `data/audit`, `runs/`, `outputs/` or `sample_data/` changed, and `git status` was unchanged apart from the pre-existing working-tree edits.

---

## 1. Architecture

### 1.1 Top-level folders

| Path | Role | Tracking / size | Key contents and entry points |
|---|---|---|---|
| `src/audit/` | **GeoSpectra audit engine** (Phases 1–5B): acquisition, baseline, control, series, inference, persistence, changes, cover, verdict, provenance, report | Tracked; ~45 modules incl. `report/`, `sources/`, `validation/`; 7,000+ lines | Entry points: `src.audit.prepare`, `src.audit.inspect_cache`, `src.audit.build_series`, `src.audit.run_audit`, `src.audit.inspect_analysis`, `src.audit.verify_bundle`, `src.audit.report.make_report`, `src.audit.report.verify_report`, `src.audit.demo_set`, `src.audit.portfolio`, `src.audit.validation(.run_suite)`; child-process workers `chart_worker.py:17`, `report/figure_worker.py:539`, `validation/_chart_worker_validation.py:15` |
| `src/data/` | AOI composite acquisition + inspection + README | Tracked; `download_data.py` 2,074 lines, `inspect_data.py` 260 lines | `python -m src.data.download_data` (`download_data.py:2036`), `python -m src.data.inspect_data` (`inspect_data.py:254`); helper functions imported by `src/audit/sources/*` |
| `terramind/` | Standalone TerraMind S2L2A feature-embedding package (scripts moved from repo root in `36c1ab8`; docs moved in `6880338`) | Tracked; 4 files (`README.md`, `inference_sentinel2.py`, `test_model.py`, `verify_install.py`) | `inference_sentinel2.py` (`main` 353), `test_model.py` (`main` 21), `verify_install.py` (`main` 26); documented in `terramind/README.md` |
| `backend/` | **GeoCAM FastAPI app**: site registry, run queue, previews, artifact index, report composer, verdict mapping, onboarding, preflight | Tracked; `geocam_api/` + 18 `backend/tests/test_*.py` modules + `backend/scripts/` | `backend/scripts/run_api.py:27`, `python -m geocam_api` (`geocam_api/__main__.py:37`, run from `backend/`), `create_app` (`geocam_api/main.py:1325`), `python -m geocam_api.onboard` (`onboard.py:605`), `reindex.py:38`, `sites/__main__.py` → `sites/cli.py:81`, `backend/scripts/export_openapi.py:19` |
| `frontend/` | React 18 + Vite + TypeScript UI (site registry, live runs, workspace, reports, provenance, preflight) | Tracked; 103 tracked files under `frontend/src` (incl. 14 test files); `node_modules/`, `dist/` ignored | Scripts `dev`, `build`, `test`, `types` (`frontend/package.json`); routes in `frontend/src/App.tsx:41-63`; proxy `/api` → `127.0.0.1:8000` (`frontend/vite.config.ts`) |
| `scripts/geocam/` | Developer task runner and utility scripts | Tracked; 5 scripts | `tasks.py:473` (cross-platform `Makefile.geocam` equivalent), `build_catalogue.py:266`, `extract_reactbits.py:36`, `walkthrough.py:85`, `onboard.py:31` (wrapper) |
| `tests/` | Root pytest/unittest suite for audit engine, data pipeline and TerraMind preprocessing | Tracked; 26 tracked `test_*.py` modules, 586 tests; fixtures incl. `tests/fixtures/verdict_regression/` (~6.8 MB) | 586 tests collected (`tests/test_zz_no_real_data_writes.py` guards `data/audit`; `tests/test_verdict_regression.py` is new) |
| `configs/` | Audit config overrides | Tracked; 2 tiny JSON files | `audit_long.json` (`{"baseline_years": 2}`), `audit_long_spec.json` (adds `change_ndvi_drop: 0.15`, `change_z_min: 3.0`) |
| `docs/` | Blueprint, pipeline guide, remaining phase reference docs, React Bits vendor docs | Tracked; 11 files | `CAMPA_BLUEPRINT.md`, `PIPELINE_GUIDE.md`, `phases/{ARTIFACT_CATALOGUE,DEMO_RUNBOOK,INSPECTION,ONBOARDING,PROPOSED_CHANGES,VERDICT_MAPPING}.md`, `reactbits/*.md` |
| `plots/` | Tracked plot inputs (plot.json + boundary) | Tracked; 9 files | `plots/_example/`, `example_long/`, `real_loss_2023/`, `real_loss_2024/`, `plots/README.md` (the tracked `plots/portfolio/` output was deleted in `221b243`) |
| `sample_data/` | Optional TerraMind sample GeoTIFF location | Only `.gitkeep` tracked; `*.tif` ignored (`.gitignore:6-7`) | Empty; `terramind/README.md:115-116` says no sample is committed |
| `outputs/` | Default TerraMind output directory | Only `.gitkeep` tracked; `outputs/*` ignored (`.gitignore:4-5`) | Empty |
| `data/` | Runtime data: audit caches/results, CAMPA sites, acquisition outputs | **Ignored** except `.gitkeep` placeholders (`.gitignore:18-24`); 2,722 files | `data/audit/{example,example_long,demo,real_loss_2023,portfolio,_validation,_external}`, `data/campa_sites/{DEV-EXAMPLE,DEV-EXAMPLE-LONG}`, `data/raw/{blr_south,blr_test,mysuru_krs}`, `data/patches`, `data/processed` |
| `runs/` | GeoCAM run store (workspaces, jobs, logs, previews, reports, artifact indexes, fallback, consolidated reports) | **Ignored** (`runs/.gitignore`); 9,409 files; 23 run IDs + `_consolidated` + `_fallback.json` | Written by `RunStore`/`RunQueue` |
| `geocam_cache/` | Shared preview caches (per-site stretch, thumbnails) and offline rehearsal result | **Ignored** (`geocam_cache/.gitignore`); 10 files | `sites/DEV-EXAMPLE`, `sites/DEV-EXAMPLE-LONG`, `sites/RUN-TEST`, `sites/SITE`, `rehearsal/latest.json` |
| `.pytest_cache/`, `__pycache__/` | Python caches | Ignored | `.pytest_cache` 2 files; 16 `__pycache__` dirs / 223 `.pyc` outside venv/node_modules (both `cpython-311` and `cpython-314` under `src`) |
| `backend/.venv/`, `frontend/node_modules/`, `frontend/dist/` | Local environments / built UI | Ignored | Python 3.11.18 venv; Vite build output exists (93 files) |
| `backend/.env` | Local API environment overrides | **Ignored** now (`.gitignore:13-16`; untracked in `4680adc`); exists on disk | Contains only `GEOCAM_PIPELINE_PYTHON` (machine path, not printed) |

Note on file counts: 403 files are tracked by git, including 158 `.py` files; the outer `GeoTerra/` folder is not a repository. `sample_outputs/` no longer exists (deleted in `a431edf`).

### 1.2 All entry points

**Audit engine module CLIs (`python -m ...` from repo root):**

| Command | Defined at | Purpose |
|---|---|---|
| `src.audit.prepare` | `src/audit/prepare.py:63` | Phase 1: validate plot, acquire/cache sources |
| `src.audit.inspect_cache` | `src/audit/inspect_cache.py:199` | Print cache/manifest summary; emits the grid-consistency marker used by the backend |
| `src.audit.build_series` | `src/audit/build_series.py:839` (CLI default `--phase 4`, `:808`) | Phases 2–4: baseline, control, series, inference, persistence, changes, cover, charts, `audit_result.json` |
| `src.audit.run_audit` | `src/audit/run_audit.py:67` | Phase 5A: analysis + verdict + provenance bundle |
| `src.audit.inspect_analysis` | `src/audit/inspect_analysis.py:807` | Human-readable dump of an analysis result |
| `src.audit.verify_bundle` | `src/audit/verify_bundle.py:48` | Verify bundle hashes, boundary hash, log chain |
| `src.audit.report.make_report` | `src/audit/report/make_report.py:818` | Phase 5B: PDF + `summary.json` + `report.json` + figures |
| `src.audit.report.verify_report` | `src/audit/report/verify_report.py:139` | Verify a generated report package |
| `src.audit.demo_set` | `src/audit/demo_set.py:622` | Fixed 7-entry injected synthetic demo set |
| `src.audit.portfolio` | `src/audit/portfolio.py:475` | Aggregate report packages across plots |
| `src.audit.validation` / `src.audit.validation.run_suite` | `src/audit/validation/__main__.py`; `src/audit/validation/run_suite.py:166` | Synthetic injection validation harness |
| Internal workers (child processes) | `src/audit/chart_worker.py:17`, `src/audit/report/figure_worker.py:539`, `src/audit/validation/_chart_worker_validation.py:15` | Matplotlib rendering isolated from the parent process |

**Data acquisition CLIs:**

| Command | Defined at | Purpose |
|---|---|---|
| `python -m src.data.download_data` | `src/data/download_data.py:2036` | Download S2/WorldCover for a bbox, build 12-band median composite + labels |
| `python -m src.data.inspect_data` | `src/data/inspect_data.py:254` | Inspect an AOI output directory (no network) |

**TerraMind package CLIs (run as scripts; they import `inference_sentinel2` from their own directory):**

| Command | Defined at | Purpose |
|---|---|---|
| `python terramind/inference_sentinel2.py --input <tif>` | `terramind/inference_sentinel2.py:324-383` | Extract patch/pooled embeddings to `.npy` |
| `python terramind/test_model.py` | `terramind/test_model.py:21` | Dummy-tensor smoke test (no embeddings saved) |
| `python terramind/verify_install.py` | `terramind/verify_install.py:26` | Environment/registry checks |

**Backend / API:**

| Command | Defined at | Purpose |
|---|---|---|
| `backend/.venv/Scripts/python.exe backend/scripts/run_api.py [--fixtures] [--reload]` | `backend/scripts/run_api.py:27` | Recommended API launcher |
| `python -m geocam_api` (from `backend/`) | `backend/geocam_api/__main__.py:37` | Same launcher via module |
| `uvicorn geocam_api.main:app` (package form only; `main.py:23-31` guards against top-level import) | `backend/geocam_api/main.py:1325` (`create_app`) | App factory |
| `python -m geocam_api.onboard [init|finalize]` | `backend/geocam_api/onboard.py:605` | Register/finalize a CAMPA site |
| `python -m geocam_api.reindex` | `backend/geocam_api/reindex.py:38` | Rebuild artifact indexes for existing runs |
| `python -m geocam_api.sites` | `backend/geocam_api/sites/__main__.py` → `sites/cli.py:81` | Registry CLI |
| `backend/scripts/export_openapi.py` | `backend/scripts/export_openapi.py:19` | Regenerate `frontend/openapi.json` |

**Frontend:**

| Command | Defined at | Purpose |
|---|---|---|
| `npm run dev` | `frontend/package.json` | Vite dev server on 5173 with `/api` proxy |
| `npm run build` | `frontend/package.json` | `tsc --noEmit -p tsconfig.app.json && vite build` → `frontend/dist/` |
| `npm run test` | `frontend/package.json` | `vitest run` |
| `npm run types` | `frontend/package.json` | Regenerate `frontend/src/api/schema.ts` from `openapi.json` |

**Developer tasks:**

| Command | Defined at | Purpose |
|---|---|---|
| `python scripts/geocam/tasks.py <setup|api|api-fixtures|dev|dev-fixtures|web|types|test|reindex|rehearse|fallback|demo>` | `scripts/geocam/tasks.py:473` (`TASKS` at `:458`); GNU-make mirrors at `Makefile.geocam:18-79` | Setup, run, test, rehearsal, fallback designation, demo (the `guard` command/target was removed in `ce0bc92`) |
| `python scripts/geocam/build_catalogue.py` | `scripts/geocam/build_catalogue.py:266` | Reproduce `ARTIFACT_CATALOGUE.md` summary |
| `python scripts/geocam/extract_reactbits.py` | `scripts/geocam/extract_reactbits.py:36` | Regenerate vendored React Bits files |
| `python scripts/geocam/walkthrough.py` | `scripts/geocam/walkthrough.py:85` | Playwright offline rehearsal walkthrough (called by `tasks.py` `rehearse`) |
| `python scripts/geocam/onboard.py` | `scripts/geocam/onboard.py:31` | Wrapper around `geocam_api.onboard` |

---

## 2. Data flow

The live product path is **download → prepare (cache) → build_series → run_audit → verify_bundle → report / API / UI**. The TerraMind `.npy` path is a separate, dead-end branch (Stage T).

### Stage T (dead end) — legacy TerraMind / AOI composite branch

| Step | Inputs | Code | Outputs / formats |
|---|---|---|---|
| T1 AOI composite (optional, separate dataset) | bbox, date range, label year | `src/data/download_data.py` (`main` 2036) | `data/raw/<AOI>/s2_composite.tif` (12-band uint16, reflectance ×10000), `worldcover_gs.tif`, `s2_nobs.tif`, `manifest.json`, `qa_overview.png` (`src/data/README.md:44-57`). Present locally: `data/raw/blr_test/` (ignored, 8 files incl. `.aux.xml`). **Not read by `src/audit`.** |
| T2 Inspect | AOI dir | `src/data/inspect_data.py` | Console report; no output files |
| T3 TerraMind inference | one 13-band or 12-band S2 GeoTIFF | `terramind/inference_sentinel2.py` (`load_model` 75, `preprocess_sentinel2` 104, `extract_features` 222, `save_embeddings` 296, CLI 324-383) | `outputs/<name>_embeddings.npy` (1,196,768 float32) and `outputs/<name>_pooled_features.npy` (1,768 float32). **No consumer** (see §3). No sample `.npy` files are tracked anymore. |

### Stage 1 — Phase 1 acquisition (`prepare`)

- **Entry:** `python -m src.audit.prepare --plot plots/<id>/plot.json [--config CFG] [--out-root data/audit] [--sources s2,worldcover,hansen,chirps,s1] [--validate-only|--dry-run] [--overwrite] [--max-scenes N]` (`src/audit/prepare.py:34-66`).
- **Code:** `prepare_plot()` in `src/audit/acquisition.py:277`; boundary handling `boundary.py`; source adapters loaded from `SOURCE_MODULES` (`acquisition.py:47-60`): `src/audit/sources/{sentinel2,worldcover,hansen,chirps,sentinel1}.py`.
- **Inputs:** `plot.json` (schema 1.0, `boundary` path or inline geometry, `plantation_start_date`, `audit_end_date`, optional `reported_area_ha`, `synthetic`, `source_note`, `metadata`; `src/audit/CONTRACTS.md:21-62`), boundary (GeoJSON/KML/KMZ/shapefile), optional config JSON.
- **Processing:**
  - Boundary ingest/reproject (UTM EPSG chosen per plot) and SHA-256 canonical geometry hash (`src/audit/boundary.py`, `src/audit/hashing.py`).
  - Grid: 10 m pixels, acquisition margin 200 m (`config.py:194`), baseline window from `baseline_years` and `seasonal_window` Jan 1 – Apr 30 (`config.py:202-203`, `seasons.py`).
  - Cache key = hash of boundary hash + window + grid + acquisition fingerprint + `max_scenes` (`acquisition.py:64-71`, `cache.py:39`).
  - **Sentinel-2** (fatal if it fails, `acquisition.py:476`): Planetary Computer STAC search (`pystac_client`), cloud-cover filter ≤ 40 % (`config.py:196`), dedup, optional `max_scenes`, then `odc.stac.load` + `planetary_computer.sign` onto the grid; bands `B02,B03,B04,B08,B11,B12` (`config.py:195`); SCL valid classes + BOA offset helpers reused from `src/data/download_data.py`; scenes with valid regional fraction < 0.10 are recorded but skipped (`config.py:197`; `sources/sentinel2.py:147-151,299-404`). Stored as uint16 reflectance ×10000, nodata 0 (`sources/sentinel2.py:37-40`).
  - **WorldCover** (`sources/worldcover.py:72`), **Hansen GFC-2025-v1.13** (`config.py` field `hansen_version`; `sources/hansen.py:174`), **Sentinel-1 RTC VH/VV** (`sources/sentinel1.py:103`), **CHIRPS monthly rainfall** via NOAA ERDDAP, trying multiple hosts/datasets with monthly→daily fallback (`src/audit/sources/chirps.py:1-33`, `fetch_chirps_monthly:1821`). These four are **non-fatal**: failures become warnings and the manifest records status `failed`; the engine degrades gracefully (`acquisition.py:230-242, 440-480`; `build_series.py:548-554` region).
  - Reuse: a source is reused only if status `ok`, `n_items > 0`, and its output still exists on disk (`acquisition.py:171-195`).
- **Outputs (per `data/audit/<plot_id>/`):**

```
plot.json                     write of input with absolute boundary path (acquisition.py:341)
boundary.geojson              repaired/normalised boundary (GeoJSON)
boundary_report.json          area_ha, UTM EPSG, repairs, warnings, boundary_sha256 (JSON)
cache/<cache_key>/
  acquisition_manifest.json   schema 1.0: cache_key, window, grid, source statuses/n_items, warnings, code_commit/dirty, config_hash, fingerprints (JSON)
  grid.json                   GridSpec (JSON)
  plot_mask.tif               uint8 mask (GeoTIFF)
  s2/<scene>.tif              uint16 6-band reflectance×10000 + s2/index.json (scene records, skipped flags, search provenance)
  s1/<scene>.tif + s1/index.json
  worldcover/*.tif, hansen/*.tif
  rainfall/chirps_monthly.csv (+ .meta.json)
data/audit/_external/chirps_erddap/<lat>_<lon>/{,chirps20GlobalDailyP05/}<YYYY-MM>.json   (686 files locally)
```

- Local example: `data/audit/example/cache/5e62bd9684316b7f/acquisition_manifest.json` shows `sentinel2 ok 46`, `worldcover ok 1`, `hansen ok 1`, `chirps ok 148`, `sentinel1 ok 37`, window `2022-01-01..2023-04-30`, and a warning that the audit end is < 365 days after planting. That cache was produced at code commit `6a6f231`; its `audit_result.json` records code commit `124748a` (§4, §5).

### Stage 2 — Phases 2–4 analysis (`build_series`)

- **Entry:** `python -m src.audit.build_series --plot <plot.json> --out-root <root> [--phase 2|3|4] [--overwrite] [--dry-run] [--exclude-plots-dir] [--config]` (CLI default phase 4, `src/audit/build_series.py:808`; `main` 839). Also called in-process by `run_audit` with `phase=4` (`run_audit.py:86-92`).
- **Code:** `run_analysis()` (`build_series.py:401-795`), with `baseline.py`, `regions.py`, `control.py`, `timeseries.py`, `indices.py`, `inference.py`, `stats.py`, `persistence.py`, `changes.py`, `cover.py`, `placement.py`, `charts.py` + `chart_worker.py`.
- **Inputs:** `data/audit/<plot>/cache/<key>/` rasters + manifests, `plot.json`/`boundary.geojson`; analysis key = f(cache_key, config analysis fingerprint, digest of lightweight inputs `inputs.py`).
- **What is computed:** baseline per-pixel median NDVI/BSI (and NDBI for change), matched control selection in standardised (NDVI, BSI) space from a 500–2000 m ring with water/built-up exclusions (`config.py:199-200,250-261`; `control.py` docstring), per-scene and seasonal series, seasonal DiD with a spatial block bootstrap (5 px = 50 m blocks, 2,000 draws, fixed seed `20260101`; `config.py:265-268`), placebo pseudo-plot calibration (200 pseudo-plots; `config.py:269-271`), persistence statistics (Theil–Sen, Mann–Kendall, changepoint; `persistence.py`), pixel change classes (built-up-like, bare-or-cleared, vegetation-loss-other; thresholds `config.py:288-299`) with patch cleaning, recovery and S1/Hansen support, descriptive cover fractions (`config.py:304-308`), and three charts rendered by child processes.
- **Outputs (per `analysis/<analysis_key>/`):**

```
analysis_manifest.json     phase, inputs_digest, input/scene hashes, counts, file_hashes, warnings, sources_status (JSON)
baseline/baseline_features.tif, baseline_summary.json
control/control_pixels.tif, control.geojson, control_report.json
composites/season_<year>.tif
series/s2_series.csv, s1_series.csv, annual_summary.csv, did_seasons.csv, placebo_dids.csv, cover_fractions.csv
inference/placebo_summary.json
persistence/persistence.json
changes/change_class.tif, change_first_date.tif, persists.tif, changes.geojson, changes_summary.json
charts/trajectory.png, inference.png, changes.png
```

- **Plot-dir side output:** `<plot_dir>/audit_result.json` (schema 1.0; rewritten with `phase_completed = 2/3/4`, `run.code_commit`, `code_dirty`, `config_hash`; `build_series.py:775-789`). Validation via `schemas.validate_audit_result`.
- Note: only the *current* `analysis/<key>` folder is replaced on re-run (`build_series.py:463-464`); folders from other keys are not removed.

### Stage 3 — Phase 5A verdict + provenance (`run_audit`)

- **Entry:** `python -m src.audit.run_audit --plot <plot.json> [--config] [--out-root data/audit] [--overwrite]` (`src/audit/run_audit.py:55-71`).
- **Flow:** runs `run_analysis(..., phase=4)` (`run_audit.py:86`), reloads and validates `audit_result.json`, runs `run_verdict()` (`:123`), writes `analysis/<key>/verdict/verdict.json` (`:129`; `verdict.write_verdict` 1243), embeds the frozen verdict subset and sets `run.phase_completed = 5` (`:134`), rewrites `audit_result.json`, then `create_bundle()` (`:146`; `provenance.py:216`).
- **Outputs:** `verdict/verdict.json` (JSON: `state`, `confidence`, `confidence_label`, `phase_mode`, `headline`, `reasons`, `evidence`, `decision_trace`, `thresholds_used`, `limitations`); `<plot_dir>/bundles/<bundle_id>/` containing `provenance.json`, copies of `audit_result.json`, `verdict.json`, `boundary.geojson`, `changes.geojson`/`encroachment.geojson`, series CSVs, `control_report.json`, `acquisition_manifest.json`, `analysis_manifest.json`, `plot.json`, charts, plus `config.json`, `environment.json`, `reproduce.md` (`provenance.py:50-67,353-400`); append-only hash-chained `<plot_dir>/audit_log.jsonl` (`provenance.py:179,400`).
- **Verification:** `python -m src.audit.verify_bundle <bundle_dir>` (`verify_bundle.py:48`) checks file hashes, `result_core_sha256` (volatile keys `run_id`, `generated_utc`, `created_utc` stripped; `provenance.py:86-98`), boundary hash and the log chain.

### Stage 4 — Phase 5B PDF report (`make_report`)

- **Entry:** `python -m src.audit.report.make_report --plot-dir data/audit/<plot> [--bundle <bundle_id|latest>] [--out-root data/audit]` (`src/audit/report/make_report.py:801-835`).
- **Outputs:** `<plot_dir>/reports/<bundle_id>/report.pdf` (one-page PDF, matplotlib/figure worker), `summary.json`, `report.json`, `figures/{map,did,trajectory,qr}.png`. Verified locally: `data/audit/example/reports/67a74072fd19563a/` exists; its `summary.json` carries `"synthetic": true` and the verdict.
- `python -m src.audit.report.verify_report <report_dir>` (`verify_report.py:139`) re-verifies a package.
- `src/audit/report/summary.py:149-156,350` propagates the `synthetic` flag from `plot.json`; `make_report.py:428-429` handles synthetic-label rendering.

### Stage 5 — GeoCAM backend run pipeline (production app path)

1. **Site registry:** `data/campa_sites/<SITE>/{site.json, config.yaml, boundary/, cache_manifest.json}` is read-only (`backend/geocam_api/sites/registry.py`). `DEV-EXAMPLE` points `source_dir: ../../audit/example` (`data/campa_sites/DEV-EXAMPLE/config.yaml:8`) with `expected_cache_key` (`:10`) and ordered steps `inspect_cache`, `build_series`, `run_audit`, `verify_bundle` (`:12,23,45,64`). `DEV-EXAMPLE-LONG` is analogous (`config.yaml:8-10`).
2. **Run creation:** `POST /api/v1/campa/sites/{site_id}/runs` (`main.py:456-462`) checks pipeline interpreter (`settings.py:133`), `config.yaml`, manifest presence and expected cache key, captures environment (`settings.py:300-324`: git HEAD, API version, pipeline interpreter, environment fingerprint, config SHA-256, cache key), creates a run in `runs/<run_id>/` and enqueues it. Replay mode creates a read-only pointer to a completed, verified run (`main.py:377-462`). The former `protected_clean` environment field is no longer populated; `EnvironmentCapture.protected_clean` remains an optional model field (`jobs/models.py:105`) for API compatibility.
3. **Worker:** `RunQueue` (`backend/geocam_api/jobs/runner.py:80`) executes each step as a subprocess `[GEOCAM_PIPELINE_PYTHON, *argv]` with `cwd=<repo root>`, `PYTHONPATH=<repo root>`, unbuffered UTF-8 (`runner.py:31,47,393-404`; `pipeline_config.py:152`). Steps come from the site `config.yaml` (`pipeline_config.py:70`), with placeholders `{workspace}`, `{run_dir}`, `{source_dir}`, `{plot_id}`, `{bundle_id}` (`pipeline_config.py:29`). `bundle_id` is scraped from `run_audit`'s `Bundle:` stdout marker (`stage_adapter.py:34-44`) and substituted into `verify_bundle`.
4. **Workspace isolation:** `prepare_workspace()` copies `cache/`, `boundary.geojson`, `boundary_report.json`, `plot.json` (never symlinks) into `runs/<run_id>/workspace/` and rewrites `plot.json`'s boundary path and `plot_id` so the pipeline writes only into `{run_dir}` (`workspace.py:16,43-84`). The source cache is fingerprinted before/after; any change fails the run (`runner.py:210-216`).
5. **Post-run GeoCAM stage:** `build_previews` renders map PNGs into `runs/<run_id>/previews/` from the workspace cache and analysis rasters (`runner.py:_run_previews_stage`; `previews/service.py:357`), then the artifact index records outputs and input rasters as run-scoped SHA-256 entries (`artifact_index.py:33,124`).
6. **API read/report endpoints** (`backend/geocam_api/main.py`, prefix `/api/v1`):
   - health/sites: `/health` (:161), `/campa/sites` (:166), site detail (:261), register export (:203), thumbnails (:296,:331), preflight (:1295), fallback (:1302).
   - runs: list/create (:462,:573), job/log/cancel (:642,:660,:681), run detail (:695), verdict (:782), artifacts/:id (:821-863), layers (:881), preview PNG (:889), rebuild previews (:902), timeseries (:927), candidates (:935), charts (:943,:951), sample point (:968).
   - provenance: `/runs/{id}/provenance` (:1079), `/provenance/verify` (:1087, runs `verify_bundle` live through `reports.py:198` and `verify_pipeline_report` `reports.py:217`).
   - reports: pipeline report (:1153 → subprocess `src.audit.report.make_report` and `verify_report`, `reports.py:230-282`), assessment (:1179 → `report_composer/compose.py:452`, Jinja2 templates → HTML → Chromium PDF via Playwright `report_composer/render.py:43`, presentation-only), list/get (:1207,:1221), consolidated (:1241,:1246 → `compose_consolidated`).
   - **Verdict mapping:** raw three-state pipeline verdict (`on_track`, `likely_non_compliant`, `needs_field_verification`) is mapped to four UI states (`positive`, `review`, `insufficient`, `no_clear_change`) in `backend/geocam_api/verdict_mapping.py:146` (`map_verdict`) and mirrored in the authoritative `frontend/src/copy/verdictMapping.ts` (documented in `docs/phases/VERDICT_MAPPING.md`). Tests pin the two real fixture verdicts (`backend/tests/fixtures/verdicts/*.json`, byte-identical copies in `frontend/src/test/fixtures/`).
7. **Frontend:** `frontend/src/App.tsx:41-63` routes `/`, `/sites`, `/sites/:siteId`, `/sites/:siteId/run`, `/sites/:siteId/runs/:runId` (lazy workspace), `/runs/:runId/{detail,live,provenance}`, `/monitoring`, `/run-analysis`, `/reports`, `/provenance`, `/data-provenance`, `/preflight`, `*` not found. Pages/components call the typed API client (`frontend/src/api/client.ts`, `workspace.ts`, `schema.ts`).
8. **Replay/fallback:** `runs/_fallback.json` designates the newest verified run per site (`backend/geocam_api/fallback.py:39`). Current file designates `DEV-EXAMPLE` → run `01M9CDWMXERB5YWCR377TAEAFK`, bundle `17b33c58ebb13afd`; both exist on disk (`runs/01M9CD…/workspace/bundles/17b33c58ebb13afd`).
9. **Offline rehearsal/demo:** `scripts/geocam/tasks.py` (`rehearse`, `demo`) writes `geocam_cache/rehearsal/latest.json`; `walkthrough.py` is the Playwright visitor.

### Stage 6 — Final reports

| Report | Produced by | Inputs | Output |
|---|---|---|---|
| Pipeline PDF report | `src.audit.report.make_report` (subprocess from backend `reports.py:230`) | explicit bundle (`--bundle <id>`, never `latest` via backend; `reports.py:40-66`) | `report.pdf`, `summary.json`, `report.json`, `figures/*.png` |
| GeoCAM Monitoring Assessment | `backend/geocam_api/report_composer/compose.py:452` | the run's own artifacts, previews, verdict mapping, site record, provenance; no scientific computation (`compose.py:8-12`) | HTML (Jinja2 `templates/assessment.html.j2`), PDF when Chromium available (`render.py:43`), registry entry in `runs/<run_id>/reports/registry.json` |
| Consolidated portfolio report | `compose_consolidated` (`report_composer/consolidated.py:101`) | one completed run per site | HTML/PDF in `runs/_consolidated/` |

---

## 3. TerraMind

### 3.1 Where the model is loaded and run

- **Constants:** `terramind/inference_sentinel2.py:32` `MODEL_NAME = "terramind_v1_base"`; modality `S2L2A`; default input size 224; 12 expected bands; `DEFAULT_DROP_BAND_INDEX = 10` (B10, only when the input has 13 bands).
- **Load:** `load_model()` at `terramind/inference_sentinel2.py:75-102` imports `terratorch.registry.BACKBONE_REGISTRY` and calls `BACKBONE_REGISTRY.build(MODEL_NAME, pretrained=True, modalities=[MODALITY])` (`:89`), moves to device, `eval()`, caches per device (`_MODEL_CACHE`).
- **Preprocess:** `preprocess_sentinel2()` (`:104-220`): reads GeoTIFF with rasterio, drops band index 10 if 13 bands, requires 12 bands, float32, rejects NaN/Inf, divides by 10000 if `max > 2.0`, bilinear-resizes to 224×224 (`align_corners=False`).
- **Run:** `extract_features()` (`:222-283`): loads model if needed, `model(...)` forward pass, takes `output[-1]` (final transformer layer), moves to CPU and numpy: `embeddings` shape `(1, 196, 768)`; `pooled_features = embeddings.mean(axis=1)` shape `(1, 768)` (`:269-270`); warns if shape differs from `(196, 768)` (`:272-276`).
- **CLI:** `build_parser()` `:324`, `main()` `:353` accepts `--input`, `--output-dir` (default `outputs`), `--device auto|cpu|cuda`, `--image-size`; calls `extract_features` and `save_embeddings`.
- **Other files:** `terramind/test_model.py` (loads model, runs a random `(1,12,224,224)` tensor; saves nothing; `:21-74`) and `terramind/verify_install.py` (prints PASS/FAIL for Python, torch/CUDA, rasterio, numpy, terratorch, registry entry; `:26-123`).

### 3.2 Where the outputs are saved

- `save_embeddings()` (`terramind/inference_sentinel2.py:296-317`) writes `<image_name>_embeddings.npy` and `<image_name>_pooled_features.npy` into `--output-dir` (default `outputs/`), never overwriting (numeric suffix via `_unique_path`, `:285`). `terramind/README.md:301-314` documents the same.
- `outputs/` contains only `.gitkeep`; `outputs/*` is git-ignored (`.gitignore:4-5`). The tracked example outputs `sample_outputs/River_2_embeddings.npy` and `River_2_pooled_features.npy` that existed at the earlier audit were deleted in `a431edf`; no `.npy` files are tracked now.
- No model output is stored in any cache/analysis/bundle/report directory of the audit pipeline.

### 3.3 Every place the outputs are read afterwards — and where the chain breaks

**Nowhere.** Grep across the repository (`*.py, *.ts, *.tsx, *.j2, *.md, *.yaml, *.json, Makefile*`) for `.npy`, `sample_outputs`, `River_2`, `embeddings`, `pooled_features`, `terramind`, `terratorch`, `inference_sentinel2`:

| Reference | What it does | Reads `.npy`? | Effects on metrics/verdict/report |
|---|---|---|---|
| `terramind/inference_sentinel2.py` | writer | writes only | none |
| `terramind/test_model.py`, `terramind/verify_install.py` | env/smoke checks | no | none |
| `tests/test_preprocessing.py:22-23` | `sys.path.insert(…/terramind)` and `from inference_sentinel2 import preprocess_sentinel2` | no (preprocess only) | none |
| `README.md:7-9,46-48,142,162`, `terramind/README.md:7-12,301-362`, `src/data/README.md:165-192`, `docs/CAMPA_BLUEPRINT.md:38` | documentation | no | none |
| `src/data/download_data.py:53,1543,1976` | "TerraMind S2L2A order" band-order label for a 12-band composite | no | none (it does not even produce TerraMind order in `src/audit`: the audit engine uses 6 bands, `config.py:195`) |

- **Exact break point:** `terramind/inference_sentinel2.py:314-315` (`np.save(...)`) is the last step of the chain. There is no loader for `*_embeddings.npy` / `*_pooled_features.npy` anywhere outside the README example (`terramind/README.md:362`). No classifier, segmentation head, rasterisation or georeferenced tiling step exists; `docs/CAMPA_BLUEPRINT.md:38` states the semantic prediction layer is "Not established; prior inspection found TerraMind embeddings but no downstream segmentation head or prediction raster".
- **Additional notes on the TerraMind path itself:**
  - No sample GeoTIFF is committed (`sample_data/` has only `.gitkeep`; `sample_data/*.tif` is git-ignored, `.gitignore:6-7`); `terramind/README.md:115-116` now says so and uses `path/to/scene.tif` in examples.
  - `terramind/README.md:243,337,400` still show `from inference_sentinel2 import ...`, which only works with `terramind/` on `sys.path`; the troubleshooting row at `:441` explains this. The scripts were moved into `terramind/` in `36c1ab8` (git reports `R100`, byte-identical).
  - `src/data/README.md:172-181` explicitly warns the existing loader is not a georeferenced loader (ignores nodata zeros, resizes whole raster to 224×224, discards georeferencing) and that "a separate tiled, georeference-preserving TerraMind wrapper will be needed later".
- **Trace conclusion:** TerraMind output changes **no metric, no map layer, no verdict, no confidence value and no report text** in the current code. The product is a rule-based remote-sensing audit engine, not a TerraMind-based pipeline.
- **What was not executed:** the TerraMind model was not loaded or run during this audit (would download a ~1.5 GB checkpoint and needs Hugging Face access). `geospectra-app` has `torch 2.14.1+cu126`, `torchvision 0.29.1+cu126`, `terratorch 1.2.11`, `timm 1.0.31` installed; `terramind/README.md:133-150` documents `terratorch 1.2.14` and Python 3.14.7. **[Unverified]** whether `terramind_v1_base` loads under the installed 1.2.11 / Python 3.11.18 stack.

---

## 4. Pipeline logic

### 4.1 Verdict computation (`src/audit/verdict.py`)

**States** (`verdict.py:14-18`): `on_track`, `likely_non_compliant`, `needs_field_verification`.
**Decision order (first match wins)** (`verdict.py:26-31`, executed in `run_verdict` `:1075-1173`):

1. **G1 — data-sufficiency gates** (`_check_g1`, `verdict.py:350-474`). Any failure ⇒ `needs_field_verification` with `confidence = null`, `confidence_label = "not_applicable"` (`run_verdict` ~:1105-1113), and `data_sufficiency.failed_gates` populated.
   - `G1_pixel_statistics`: `boundary.pixel_statistics_supported is True`.
   - `G1_control_quality`: `control.quality` at least `verdict_min_control_quality` (default `"acceptable"`; ordering good < acceptable < poor < insufficient; `verdict.py:58-68`, `config.py:320`).
   - `G1_baseline_reliability`: `baseline.reliability == "ok"`.
   - `G1_has_post_seasons`: number of complete post-planting seasons ≥ `verdict_min_post_seasons` (default 2; `config.py:313`; logic `verdict.py:404-424`). "Complete" is `complete is not False` and not baseline (`_complete_post_seasons`, `verdict.py:133-170`).
   - `G1_geometry_repairs`: fails if any repair string contains "buffer" or "convex".
   - `G1_area_discrepancy`: |reported − computed area %| ≤ `verdict_area_discrepancy_field_pct` (default 25.0; `config.py:317`; `verdict.py:442-466`; skipped if discrepancy is `None`).
2. **N1 — direct loss/encroachment** (`_check_n1`, `verdict.py:476-632`) ⇒ `likely_non_compliant` if any of:
   - **N1a:** `(built_up_like + bare_or_cleared area) ≥ max(verdict_encroach_min_ha=0.05, verdict_encroach_min_fraction=0.02 × plot_area_ha)` **and** `persists_to_end` **and** an independent signal (`verdict.py:493-586`). `persists_to_end` is a **proxy**: the last season's `class_pixels` for the encroachment classes > 0 (`verdict.py:508-518,548-556`). Independent signal = calibration pseudo-plot `p ≤ 0.05` (hard-coded, `verdict.py:525`) OR Sentinel-1 support OR Hansen loss pixels after planting > 0 (`verdict.py:322-327,576`). S1 support prefers per-polygon values and falls back to global S1 availability for older results (`_polygon_s1_support`, `verdict.py:241-287`).
   - **N1b:** any flagged decline in `persistence.declines` **and** latest post-season DiD ≤ 0 **and** (if `verdict_decline_requires_persist`, default True) a flagged decline whose `to_year` equals the latest post-season year (`verdict.py:377-402`).
   - **N1c:** `vegetation_loss_other` area ≥ the same area threshold **and** N1b met (`verdict.py:404-416`).
3. **P1 — `on_track`** (`_check_p1`, `verdict.py:634-922`) requires all of:
   - `P1_min_post_seasons`: ≥ 2 complete post seasons.
   - `P1_latest_did`: latest season's DiD ≥ `verdict_min_effect_ndvi` (0.03; `config.py:314`).
   - `P1_ci_lower_positive`: bootstrap CI lower bound > 0 (90 % CI; `config.py:268`).
   - `P1_placebo_available` and `P1_above_placebo_q95`: latest DiD > placebo p95 for the latest season (`robust.p95` preferred, legacy `q95` fallback in synthetic test shapes; `_placebo_p95_for_season`, `verdict.py:178-197`). Missing placebo **blocks** `on_track`.
   - `P1_recent_positive_share`: among the latest `min(verdict_recent_seasons=3, n_post)` complete seasons, the share with DiD > 0 must be ≥ `verdict_min_recent_positive_share` (0.66; `config.py:325-326`). All-season `positive_share` is context only.
   - `P1_no_rain_confounding`: rain-confounded flag in the configured scope (`verdict_rain_gate_scope="latest"` default, `config.py:324`; `_rain_scope`, `verdict.py:319-348`). With `"latest"`, only the latest complete season blocks; earlier flagged seasons are context and still reduce confidence (`_rain_confounded`, `verdict.py:306-316`). **If rainfall is missing (`confounded is None`), `p1_rain_ok = rain_gate_flag is not True` passes the gate** (`verdict.py:831`), with a limitation note.
   - `P1_no_loss_above_threshold`: total change area of `built_up_like + bare_or_cleared + vegetation_loss_other` < the area threshold (`verdict.py:871-897`).
   - `P1_canopy_cover_gain` (only when `phase_mode == "canopy_closure"`): **passes by default** with reason "cover fraction gain check deferred to cover_fractions.csv" (`verdict.py:899-919`, default True at `:914`).
4. **D1 — default** ⇒ `needs_field_verification` with `confidence = null`, `label = "not_applicable"`; the heuristic score is still stored in `evidence_summary.data_quality_score` (`verdict.py:1132-1145` region).

**Headline/language rules:** headline is generated from state + first reason (`_make_headline`, `verdict.py:1042`); forbidden words `("forest", "saplings", "survival")` are scrubbed from the headline (`verdict.py:50,1148-1151`). Limitations explicitly say thresholds are uncalibrated and the output is decision support, not a legal conclusion (`verdict.py:1199-1233` region).

### 4.2 Confidence computation (`_compute_confidence`, `verdict.py:928-1038`)

- Computed **only** for `on_track` and `likely_non_compliant`; `G1` and `D1` outcomes get `null` / `"not_applicable"`.
- `data_quality = (ctrl_score + base_score + seasons_score) / 3` (`verdict.py:948-952`):
  - control quality weights hard-coded: good 1.0, acceptable 0.7, poor 0.3, insufficient 0.0;
  - baseline reliability: ok 1.0, thin 0.5, unavailable 0.0;
  - seasons score = `min(1, n_post / (2 × verdict_min_post_seasons))`.
- `evidence_agreement = checks_agree / checks_applicable` (`verdict.py:1017`), where checks are bootstrap CI, placebo p95, persistence positive share (thresholds 0.66 and 0.5 are **hard-coded** at `verdict.py:994,996`), and encroachment area (`verdict.py:960-1015`). For `needs_field_verification` every check counts as agreeing (only used for the stored `data_quality_score`).
- `score = min(verdict_conf_cap=0.90, max(0, data_quality × evidence_agreement))`; if any season is rain-confounded the score is multiplied by **0.75** (hard-coded, `verdict.py:1022-1023`).
- Labels: `high` if ≥ 0.70, `medium` if ≥ 0.40, else `low` (`_CONF_HIGH=0.70`, `_CONF_LOW=0.40`, `verdict.py:47-48,1026-1033`). Docstring says it is "NOT a probability" (`verdict.py:20-24`).
- `verdict_for_audit_result()` (`verdict.py:1275`) embeds only `state, confidence, phase_mode, evidence, confidence_label, reasons, decision_trace` into `audit_result.json`.

### 4.3 Hard-coded thresholds and defaults

All are dataclass defaults in `src/audit/config.py` (overridable per run via `--config` JSON; unknown keys rejected, `load_config` `:781`):

| Area | Field = default | Line |
|---|---|---|
| Acquisition | `resolution_m=10.0`, `bands=(B02,B03,B04,B08,B11,B12)`, `scene_cloud_cover_max=40.0`, `min_region_valid_fraction=0.10`, `baseline_years=1`, `seasonal_window=01-01..04-30`, `max_scenes=None` | `config.py:194-203` |
| Control | `control_inner_m=500`, `control_outer_m=2000`, `control_k=5`, `control_caliper_std=1.0`, `control_min_pixels=100`, `control_min_matched_plot_fraction=0.5`, `smd_good=0.10`, `smd_acceptable=0.25` | `config.py:199-200,250-261` |
| Baseline/series | `baseline_min_obs=2`, `baseline_min_scenes=2`, `series_min_valid_pixels=10` | `config.py:257-259` |
| Inference | `bootstrap_n=2000`, `bootstrap_seed=20260101`, `block_size_px=5`, `ci_level=0.90`, `placebo_n=200`, `placebo_inside_fraction=0.95`, `placebo_baseline_caliper_std=1.0`, `min_post_seasons_trend=3`, `drop_threshold_ndvi=0.05`, `drop_probability=0.90`, `rain_confound_pp=40.0`, `mde_multiplier=2.8` | `config.py:265-276` |
| Change detection | `change_min_consecutive=3`, `change_ndvi_drop=0.10`, `change_builtup_ndvi_drop=0.08`, `change_ndbi_rise=0.05`, `change_bsi_rise=0.05`, `change_z_min=2.0`, `change_sigma_floor=0.02`, `change_min_patch_px=4`, `change_min_baseline_obs=2`, `s1_support_vv_db=1.0`, `change_recovery_consecutive=3`, `change_pseudo_n=200` | `config.py:288-299` |
| Cover | `cover_ndvi_dense=0.60`, `cover_ndvi_moderate=0.40`, `cover_ndvi_sparse=0.20`, `cover_bare_bsi_min=0.15`, `cover_builtup_ndbi_min=0.05` | `config.py:304-308` |
| Verdict | `verdict_min_post_seasons=2`, `verdict_min_effect_ndvi=0.03`, `verdict_encroach_min_ha=0.05`, `verdict_encroach_min_fraction=0.02`, `verdict_area_discrepancy_field_pct=25.0`, `verdict_decline_requires_persist=True`, `verdict_conf_cap=0.90`, `verdict_min_control_quality="acceptable"`, `verdict_rain_gate_scope="latest"`, `verdict_recent_seasons=3`, `verdict_min_recent_positive_share=0.66` | `config.py:313-326` |
| Literals not in config | confidence cut points 0.70 / 0.40 (`verdict.py:47-48`); calibration `p ≤ 0.05` (`:525`); positive-share 0.66 / 0.5 (`:994,996`); rain multiplier 0.75 (`:1023`); control/base weights 1.0/0.7/0.3/0.0 and 1.0/0.5/0.0 (`:948-949`); `area_discrepancy_warn_pct=10.0` (`config.py:206` region — reported in boundary warnings) | as cited |

Config hashing separates acquisition vs analysis fields: `config_hash` (`config.py:806`), `acquisition_fingerprint` (`:811`), `analysis_fingerprint` (`:816`); the cache key uses the acquisition fingerprint (`acquisition.py:64-71`) and the analysis key uses the analysis fingerprint + inputs digest (`build_series.py:434`).

### 4.4 Fallbacks

- Verdict config reads use `getattr(cfg, name, default)` everywhere (`verdict.py:444,493,645,780,872,937,1008,1166-1176`), so a partial cfg object silently takes defaults.
- Placebo p95: prefers `robust.p95`, falls back to legacy `q95` for synthetic/legacy shapes (`verdict.py:178-197`).
- S1 support: per-polygon `s1_support`, else global S1 availability summary (`verdict.py:241-287`, `source="global_fallback"`).
- Backend verdict readers (`_read_verdict`, `main.py:744-782`; `_find_verdict`, `compose.py:58-75`) read the **first** `analysis/*/verdict/verdict.json` in sorted order, then fall back to `audit_result.json["verdict"]`.
- Backend verdict mapping falls back to anchored reason-text templates when structured gate fields are missing (`verdict_mapping.py:146-267`; `frontend/src/copy/verdictMapping.ts`).
- Missing rainfall does not block `on_track` (`verdict.py:831`); canopy cover gain passes by default (`verdict.py:914`); placebo missing *does* block.
- `build_series` degrades when non-S2 sources are not ok (warnings; S1 series skipped if missing, `build_series.py:548-554, 589-604` regions).

### 4.5 Fixture / synthetic data that could appear as real results

| Path | What it is | How it is marked | Risk |
|---|---|---|---|
| `data/audit/example/` | Synthetic 200 m × 200 m smoke-test plot near Bengaluru (`plot.json`: `"synthetic": true`, start 2022-07-01, end 2023-04-30); cache + analysis + bundles + report present | `plot.json`/`audit_result.json` `plot.synthetic=true`; `report/summary.json` `"synthetic": true`; verdict `needs_field_verification` (G1, null confidence) | Ignored local data; served as `DEV-EXAMPLE` fixture site (`.geocam_fixture` present) with UI fixture banner |
| `data/audit/example_long/` | Synthetic long-window null plot (`plot.json`: `"synthetic": true`, start 2020-07-01, end 2025-04-30); 5 analysis keys + bundles | `synthetic: true`; verdict `needs_field_verification` (`latest DiD 0.0325 is not above placebo p95 0.0732` in two keys) | Served as `DEV-EXAMPLE-LONG` fixture site |
| `data/audit/demo/inj-*` (7 folders) | Injected synthetic scenarios from `demo_set.py` (null-control, greening-strong/weak, step-loss-strong/weak, encroach-patch, transient-dip); each has `cache/.../injection_truth.json`, analysis, bundles, report dirs | `demo_set.md`/`injection_truth.json`; `dev` index says "Synthetic injected test cases" | Stale `demo_set.json` says 7/7 errors with doubled paths despite the folders having bundles (generated 2026-12-08T10:49:52Z) |
| `tests/fixtures/verdict_regression/` (tracked, ~6.8 MB) | Trimmed copies of `example` + 7 `inj-*` plots (base cache with 5 S2 scenes, per-plot `plot.json`/boundary/manifest/index, small `delta.npz` pixel deltas, `expected.json`) | Fixture directory; `README.md` explains they are trimmed synthetic copies | Used only by `tests/test_verdict_regression.py`; all 8 expected verdicts are the same G1 gate (`needs_field_verification`, confidence `null`, reason "only 1 complete post-planting season(s); at least 2 are required"), so it does not pin N1/P1/confidence outcomes |
| `plots/_example`, `plots/example_long` | Tracked plot inputs with `"synthetic": true` | `plot.json` | Used as sources for example caches |
| `plots/real_loss_2023`, `plots/real_loss_2024` | Tracked plot inputs with `"synthetic": false`; descriptions call them real satellite-observed loss detection backtests | `plot.json` says synthetic false | **[Unverified]** whether the underlying real imagery/boundaries are as described; no completed result exists locally (`data/audit/real_loss_2023/` has boundary/plot/cache only; no `real_loss_2024/`) |
| `data/campa_sites/DEV-EXAMPLE`, `DEV-EXAMPLE-LONG` | Site registry records marked as fixtures | `.geocam_fixture` marker (`registry.py:47,347`; `main.py:445,568`); `site.json.limitations` "This is fixture data, not an official CAMPA record." | API exposes `is_fixture`; UI shows `FIXTURE_BANNER` (`frontend/src/copy/ui.ts:8-9`, `FixtureBanner.tsx`) |
| `data/audit/_validation/suite_*/` | Injection-harness validation outputs | Under `data/audit/_validation` | Ignored, descriptive |
| `data/audit/portfolio/` | Older ignored portfolio output (3 files, 2026-12-07) | Generated output; the tracked `plots/portfolio/` copy was deleted in `221b243` | Ignored; not served by routes |
| `backend/tests/fixtures/…`, `frontend/src/test/fixtures/…` | Test fixtures: `FIXTURE-SITE-1`, `RUN-TEST`, fake `run_source` cache, fake_step.py, verdict JSONs | Test directories only | Not reachable from production routes (`--fixtures` switches the registry) |

Notes:
- The `synthetic` flag is carried into report summaries and portfolio output, but it **does not change any computation**; a synthetic plot gets a normal verdict (e.g., `example` gets `needs_field_verification`).
- Backend routes do not serve ignored `data/audit/portfolio/`; the deleted tracked `plots/portfolio/` is no longer in the repo.
- `data/audit/example` cache was generated at commit `6a6f231`; `audit_result.json` records `code_commit=124748a`; the current HEAD is `6880338` — existing example outputs are stale relative to current code (manifests record `code_commit`/`code_dirty`).
- `data/audit/demo/demo_set.json` still records `n_entries=7, n_ok=0, n_errors=7` with `no bundle found for plot WindowsPath('data/audit/demo/data/audit/demo/inj-…')` (doubled path); root cause **[Unverified]**.

### 4.6 Weaknesses in the method

1. **Uncalibrated thresholds:** every verdict and change threshold is declared an uncalibrated starting value (`config.py:311-326`, `verdict.py:1199-1233`). No calibration dataset or accuracy figures are produced by the pipeline. **[Unverified]** real-world precision/recall of the verdicts — no labelled CAMPA ground truth exists in the repo.
2. **Heuristic confidence:** `data_quality × evidence_agreement` with hand-set weights, hard-coded cut points and 0.75 rain multiplier (`verdict.py:928-1038`); not a probability and not validated. `needs_field_verification` confidence is `null`, so the UI cannot rank review priorities by confidence.
3. **Canopy-closure path is vacuous:** `P1_canopy_cover_gain` always passes ("deferred to cover_fractions.csv", `verdict.py:914`); the phase mode statement differs only in wording.
4. **N1a persistence is a proxy:** it checks `last_season class_pixels > 0` rather than the persisted-change arrays (`verdict.py:508-518`); "independent signal" can come from a global S1 availability fallback (`verdict.py:241-287`) or Hansen loss anywhere in the grid, not necessarily on the detected polygon.
5. **Rain logic:** no rainfall regression; control differencing is assumed to remove shared rainfall (`inference.py:1-16` docstring). By default only the latest season gates `on_track`; earlier rain-confounded seasons just lower confidence (`verdict.py:319-348`; `config.py:324`). Missing rainfall passes the gate.
6. **Small-sample inference:** with the minimum 2 post-planting seasons, the recent-positive-share gate demands 2/2 positive (0.66 threshold); the example plot has only 1 complete post season and is gated out. Bootstrap (2,000 spatial-block draws, 50 m blocks) and placebo (200 pseudo-plots) are deterministic but limited by plot size (e.g., 20×20 = 400 px example).
7. **Change detection scale:** index-based (NDVI/BSI/NDBI) with fixed thresholds, 3 consecutive seasons, 4-pixel minimum patch; no phenology/terrain/atmospheric correction beyond SCL masking and BOA offset; S1/Hansen are only used as support signals; cover classes are descriptive only (`cover.py:1-12`).
8. **Stale analysis selection risk:** `build_series` leaves older `analysis/<key>` directories; backend `_read_verdict` (`main.py:750`) and `compose._find_verdict` (`compose.py:61`) take the first sorted `verdict.json`. In `data/audit/example/analysis`, key `3c223764c566716a` (confidence 0.6667, "no complete post-planting seasons") sorts before `9afb527323e3c52e` (confidence null, "only 1 complete post-planting season(s)…"). Backend runs copy only `cache/`, `boundary.geojson`, `boundary_report.json`, `plot.json` into a fresh workspace (`workspace.py:16`), so this does not affect normal runs, but any workspace with multiple analysis keys (or CLI use of `data/audit/example`) would read the stale verdict.
9. **Verification scope:** provenance proves bundle/log integrity relative to a held copy, not imagery authenticity; no signing key (`src/audit/provenance.py:10-16`). `result_core_sha256` strips only `run_id`, `generated_utc`, `created_utc` (`provenance.py:86`); `run.code_commit`/`code_dirty` stay in the hash, so results differ across commits and dirty trees (by design, but it means "identical" only on same commit + clean tree).
10. **Report/graphics dependence:** chart failures are warnings (`CHART_FAILED`) and do not fail the step (`stage_adapter.py:15-17`), so a completed run may lack charts; many warnings are swallowed as manifest warnings.
11. **Regression coverage is narrow:** `tests/test_verdict_regression.py` only reproduces the G1 "1 complete post-planting season" outcome for all 8 fixtures (`tests/fixtures/verdict_regression/expected.json`); `on_track` and `likely_non_compliant` verdicts and confidence values are not exercised end-to-end by it.

---

## 5. Clutter

Evidence is from grep references, git tracking, and on-disk counts. Labels: **safe to delete**, **needs checking**, **keep**. Items removed by the cleanup commits (`36c1ab8`, `221b243`, `a431edf`, `ce0bc92`) are noted at the end rather than listed as present.

### 5.1 Safe to delete

| Path | Evidence | Label |
|---|---|---|
| `.pytest_cache/` (2 files) | Git-ignored pytest cache; `v/cache/lastfailed` was last modified 2026-12-27 16:55 IST by an earlier collection; `-p no:cacheprovider` avoids it | **safe to delete** |
| `__pycache__/` (16 dirs, 223 `.pyc` outside venv/node_modules) | Git-ignored; `src/` holds both `cpython-311` and `cpython-314` pyc files (mixed interpreters); regenerated on import | **safe to delete** |
| `frontend/dist/` (93 files) | Git-ignored Vite build output; regenerated by `npm run build`; FastAPI serves it when present (`main.py` spa handler ~:1360-1400) | **safe to delete** |
| `frontend/node_modules/` | Git-ignored; reinstall via `npm install` | **safe to delete** (reinstall needed) |
| `backend/.venv/` | Git-ignored Python 3.11.18 env; rebuild via `tasks.py setup` / `Makefile.geocam setup`; required to run backend/tests | **safe to delete** (rebuild needed) |
| `geocam_cache/sites/RUN-TEST/`, `geocam_cache/sites/SITE/` | Per-site stretch caches named after test fixtures; rewritten by the backend test run on 2026-12-27 19:55 IST; regenerated on demand | **safe to delete** |
| `src/audit/__pycache__/*cpython-314*` (and other `cpython-314` pyc) | Mixed-version stale bytecode from a different interpreter | **safe to delete** |
| `docs/phases/INSPECTION.md` (or its stale sections) | Still claims `docs/phases/PROTECTED_BASELINE.json` exists (`:10`), that `scripts/geocam/check_pipeline_untouched.py` exists and PASSes (`:12`), and cites deleted `PHASE_1_REPORT.md` (`:175`) — all deleted in `ce0bc92`/`a431edf`. If not worth updating, delete | **needs checking** (stale doc; delete or rewrite) |

### 5.2 Needs checking

| Path | Evidence | Label |
|---|---|---|
| `data/audit/demo/demo_set.json`, `demo_set.md` | Stale failed index: `n_entries=7, n_ok=0, n_errors=7`, generated 2026-12-08T10:49:52Z; each error is `no bundle found for plot WindowsPath('data/audit/demo/data/audit/demo/inj-…') (bundle '…')` (path doubled). The seven `inj-*` directories do contain `analysis/`, `audit_result.json`, `bundles/<id>`, reports. Ignored. Cause of the doubled path **[Unverified]**. | **needs checking** — re-run `python -m src.audit.demo_set` from repo root or delete the stale index |
| Old analysis keys in `data/audit/example/analysis/` (5 keys: `3c223764c566716a`, `7efcb19636492e38`, `8b35cadcf81bd2de`, `95778151e262630b`, `9afb527323e3c52e`) | Only `3c22…` and `9afb…` contain `verdict/verdict.json`; `3c22…` has `confidence 0.6667 medium` ("no complete post-planting seasons"); `9afb…` has `confidence null` ("only 1 complete post-planting season(s); at least 2 are required") and matches `docs/PIPELINE_GUIDE.md`. Other keys look like earlier phase/config runs. Ignored. | **needs checking** — keep `9afb…` + bundle/report if docs/tests depend; stale keys can be deleted |
| Old analysis keys in `data/audit/example_long/analysis/` (5 keys: `243e0975027e688f`, `3191f3fe9962b693`, `3947090fc6cfe4c8`, `5981e1752bbcca3c`, `ecad5db52180f2dc`) | Four contain verdicts: `3191…` and `5981…` say `latest DiD 0.0325 is not above placebo p95 0.0732`; `243e…` and `ecad…` say `no complete post-planting seasons` (confidence 0.6667). Ignored. | **needs checking** |
| `data/audit/real_loss_2023/` | Partial: `boundary.geojson`, `boundary_report.json`, `plot.json`, `cache/` only — no `audit_result.json`, analysis, or verdict. Ignored. `data/audit/real_loss_2024/` does not exist. | **needs checking** — finish or delete |
| `data/audit/portfolio/` | Older ignored portfolio output (3 files, 2026-12-07) for the same concepts as the now-deleted tracked `plots/portfolio/`; not referenced by routes/tests | **needs checking** — regenerate or delete |
| `data/raw/blr_test/` (ignored, 8 files) | AOI output of `download_data` (composite, WorldCover labels, QA PNG, manifest, `.aux.xml`); not referenced by tests or code; `src/data/README.md` uses `blr_south` in examples. | **needs checking** — sample/test acquisition; keep only if useful as an example |
| `runs/` — 23 run IDs, `_consolidated/`, `_fallback.json` (9,409 files) | Runtime store; `_fallback.json` points at valid run `01M9CDWMXERB5YWCR377TAEAFK` / bundle `17b33c58ebb13afd` (both exist); older runs likely superseded. Ignored. | **needs checking** — keep fallback run + demo runs; prune older runs with a retention rule |
| `geocam_cache/rehearsal/latest.json` | Offline rehearsal record referencing a Dec-9 walkthrough with run `01M9CDWMXERB5YWCR377TAEAFK`; ignored | **needs checking** (regenerate via `rehearse` if stale) |
| `data/audit/_external/` (686 files), `_validation/` (15), `demo/` (1,010), `example/` (281), `example_long/` (641), `real_loss_2023/` (58), `portfolio/` (3) | Git-ignored generated data. Needed for offline tests/docs (`example`, `example_long` cache used by slow test via `data/campa_sites/DEV-EXAMPLE`), reproducible only with network for acquisition. | **needs checking** — treat as local caches with documented regeneration |
| `data/audit/example/plot.json`, `example_long/plot.json` | Contain absolute boundary paths `C:\Users\Abhiram\Desktop\GeoTerra\TerraMind-Sentinel2\plots\...\boundary.geojson` (written by `prepare` via `to_absolute_dict()`, `acquisition.py:341`); ignored | **needs checking** — portability issue; workspace rewrite fixes paths for runs (`workspace.py:80-109`) |
| `data/campa_sites/ONBOARDING.md:118`, `data/campa_sites/README.md:70` | Ignored local docs: absolute `C:\Users\Abhiram\...` interpreter path at `ONBOARDING.md:118`; stale claim that the deleted guard allow-list covers `geocam_cache/`/`runs/` at `README.md:70` | **needs checking** (ignored docs; update or regenerate) |
| `backend/.env` (local, ignored, untracked) | Still on disk with `GEOCAM_PIPELINE_PYTHON` pointing at this machine's conda env; required for real runs; `.gitignore:13-16` now ignores `.env`/`.env.*` | **needs checking** — keep locally, never commit |
| `backend/geocam_api/jobs/models.py:105`, `frontend/src/api/schema.ts:877`, `frontend/openapi.json:2375` (`protected_clean`) | Field left over after guard retirement (`ce0bc92` commit message says it stays for API compatibility); `settings.capture_environment` (`settings.py:300-324`) no longer sets it, so it is always null | **needs checking** — remove and regenerate OpenAPI/types, or document as deprecated |
| `terramind/` package as a whole | Not wired to product; scripts moved in cleanup; README now accurate | **needs checking** — decide wire-in vs archive before restructuring |
| `tests/fixtures/verdict_regression/` (~6.8 MB tracked binaries) | Used by `tests/test_verdict_regression.py`; ~60 files incl. 5 S2 GeoTIFFs and 7 delta `.npz` files; pins only the G1 gate outcome | **needs checking** — keep for the test, but consider slimming or broadening coverage |
| `docs/phases/PROPOSED_CHANGES.md`, `ARTIFACT_CATALOGUE.md`, `DEMO_RUNBOOK.md`, `ONBOARDING.md`, `VERDICT_MAPPING.md`, `INSPECTION.md` | Historical/reference phase documentation; `INSPECTION.md` is stale (see above) | **keep** (records decisions), except stale `INSPECTION.md` |

### 5.3 Keep

- `src/audit/**` (active pipeline; every module is imported or is a documented CLI/worker).
- `src/data/download_data.py` — **not** dead: imported as `dd` by `src/audit/sources/sentinel2.py:23`, `sentinel1.py:15`, `worldcover.py:12`; its functions (SCL mask, BOA offset, grid signatures, STAC search) are used by the audit engine. `src/data/inspect_data.py` is a documented companion (`src/data/README.md:8,34`).
- `backend/geocam_api/**`, `backend/tests/**`, `frontend/src/**`, `tests/**`, `scripts/geocam/{tasks,build_catalogue,extract_reactbits,walkthrough,onboard}.py`, `Makefile.geocam`, `configs/*`, `docs/{CAMPA_BLUEPRINT,PIPELINE_GUIDE,reactbits/*}`, `docs/phases/{ARTIFACT_CATALOGUE,DEMO_RUNBOOK,ONBOARDING,PROPOSED_CHANGES,VERDICT_MAPPING}.md`, `plots/README.md`, plot inputs, `terramind/{inference_sentinel2,test_model,verify_install}.py` + `terramind/README.md` (if TerraMind is retained), `frontend/src/components/fx/*` (vendored React Bits actually used: `ParticlesFX`, `GridDistortionFX`, `FaultyTerminalFX`, `StaticParticles`, `BoundaryOutlineFallback`, `GlobalTerminal` per `AppShell.tsx:26`/`RunTerminal.tsx`/etc.; source docs in `docs/reactbits/` are used by `extract_reactbits.py`).
- Test fixtures under `backend/tests/fixtures/`, `frontend/src/test/fixtures/`, `tests/fixtures/`.

### 5.4 Duplicated / obsolete code notes

- **Verdict mapping exists twice:** authoritative TypeScript `frontend/src/copy/verdictMapping.ts` and Python mirror `backend/geocam_api/verdict_mapping.py:1-8` ("Keep the two in step"). Both pin identical fixture files (`backend/tests/fixtures/verdicts/verdict-DEV-EXAMPLE*.json` are byte-identical to `frontend/src/test/fixtures/` versions — `cmp` confirms).
- **Three dependency files with three conventions:** `requirements.txt` (unpinned `torch`, `terratorch`, `rasterio`, `numpy`; `:5-8`), `requirements-data.txt` (lower bounds; `:21-34`), `backend/requirements.txt` (ranges; `:4-14`) — no unified environment spec; tested versions are only comments (`requirements.txt:12-18`, `terramind/README.md:133-150`).
- **`src/audit/demo_set.py` vs `src/audit/portfolio.py`:** overlapping orchestration logic; `demo_set` produced the stale broken index above.
- **`scripts/geocam/onboard.py`** is a thin wrapper around `python -m geocam_api.onboard` (intentional, documented at `docs/phases/ONBOARDING.md:103`, `data/campa_sites/ONBOARDING.md:98`).
- **Stale documentation after cleanup:** `docs/phases/INSPECTION.md:10,12,175` and `data/campa_sites/README.md:70` still describe the retired guard/baseline and deleted phase reports.
- **Removed by cleanup commits (no longer present):** `t.png`, `frontend/src/pages/Unbuilt.tsx`, `frontend/src/components/layout/DevChrome.tsx`, `frontend/src/pages/DevFx.tsx`, `frontend/src/pages/DevStates.tsx` (deleted in `36c1ab8`/`221b243`), tracked `plots/portfolio/` (`221b243`), `sample_outputs/` + old phase reports + screenshot/polish scripts (`a431edf`), and the guard trio `scripts/geocam/check_pipeline_untouched.py` / `snapshot_baseline.py` / `docs/phases/PROTECTED_BASELINE.json` + `backend/tests/test_guard.py` (`ce0bc92`).

---

## 6. Restructuring

### 6.1 Constraints that shape the proposal

1. **No path-based guard anymore.** Commit `ce0bc92` deleted `scripts/geocam/check_pipeline_untouched.py`, `scripts/geocam/snapshot_baseline.py`, `docs/phases/PROTECTED_BASELINE.json` and `backend/tests/test_guard.py`, and removed the `guard` Makefile/tasks targets and the preflight guard item. Path moves no longer fail a hash guard, but old docs (`docs/phases/INSPECTION.md`) and the optional `protected_clean` field still reference it. Replacing it with a content-addressed manifest or tests (optional) is a policy decision.
2. **Module names are baked into commands outside Python imports:** site `config.yaml` files run `-m src.audit.inspect_cache|build_series|run_audit|verify_bundle`; `onboard.py:_PIPELINE_STEPS` generates the same; `reports.py` runs `-m src.audit.verify_bundle`, `-m src.audit.report.verify_report`, `-m src.audit.report.make_report`; the runner sets `cwd=<repo root>` and `PYTHONPATH=<repo root>` so `src` must stay importable from the repo root.
3. **Internal absolute imports:** `src/audit/sources/sentinel2.py:23`, `sentinel1.py:15`, `worldcover.py:12` do `import src.data.download_data as dd`; root tests import `src.audit.*`/`src.data.*`; `tests/test_preprocessing.py:22-23` inserts `<repo>/terramind` on `sys.path` and imports `inference_sentinel2`.
4. **Relative path anchors:** `backend/geocam_api/settings.py:21-24` (`REPO_ROOT`, `BACKEND_DIR`, `FRONTEND_DIR`, `ENV_FILE`), `backend/geocam_api/jobs/runner.py:31,47,404` (`parents[3]`, PYTHONPATH, cwd), `backend/geocam_api/reports.py:25,175,187`, `scripts/geocam/tasks.py:36-38` (`ROOT`, `BACKEND`, `FRONTEND`), `backend/tests/conftest.py` (`BACKEND = parents[1]`), `backend/scripts/run_api.py:17` and `geocam_api/__main__.py:16` (`BACKEND = parents[1]`).
5. **Hash/provenance sensitivity:** cache/analysis keys do not include module paths (they hash config fields + data), so pure code moves don't change cache keys; but `audit_result.json` embeds `run.code_commit`/`code_dirty`, `reproduce.md` embeds `python -m src.audit.verify_bundle …` (`provenance.py:353-370`), bundle `provenance.json` hashes the bundled files including `analysis_manifest.json` and paths; existing bundles stay verifiable only if untouched; new bundles will differ.
6. **Docs and local setup** still assume `backend/.venv/Scripts/python.exe` on Windows (`Makefile.geocam:12`, `README.md:55-57,126-129`, `tasks.py:47-50`) and the local conda env name `geospectra-app` (`README.md:36-44`); `backend/.env` is now ignored (good).

### 6.2 Proposed folder tree

Target layout (keep the repo root `src` import root during the transition; package renames happen last, behind shims):

```text
TerraMind-Sentinel2/
├── README.md                       # done: project overview + audit engine + GeoCAM
├── AUDIT.md                        # this file
├── Makefile.geocam
├── requirements/
│   ├── terramind.txt               # <- requirements.txt (pinned/locked per env)
│   ├── acquisition.txt             # <- requirements-data.txt
│   └── api.txt                     # <- backend/requirements.txt
├── apps/
│   ├── api/                        # <- backend/ (geocam_api, scripts, tests, .env.example)
│   └── web/                        # <- frontend/ (src, public assets, configs; node_modules/dist stay ignored)
├── pipelines/
│   ├── audit/                      # <- src/audit/ (import path stays `src.audit` in migration; optionally `geospectra.audit` later)
│   │   ├── report/ sources/ validation/ examples/ ...
│   │   └── CONTRACTS.md README.md
│   ├── acquisition/                # <- src/data/ (import path `src.data` in migration)
│   └── terramind/                  # <- terramind/ (only if reused; otherwise archive/terramind/)
├── scripts/geocam/                 # unchanged (5 scripts)
├── tests/                          # unchanged root audit tests (+ fixtures)
├── docs/
│   ├── CAMPA_BLUEPRINT.md PIPELINE_GUIDE.md
│   ├── phases/ ...
│   ├── reactbits/
│   └── terramind/                  # optional: move terramind/README.md here
├── configs/
├── plots/                          # plot inputs only (tracked portfolio output already removed)
├── data/                           # git-ignored runtime (unchanged)
├── runs/                           # git-ignored runtime (unchanged)
├── geocam_cache/                   # git-ignored runtime (unchanged)
├── sample_data/ outputs/
└── tools/                          # optional: one-off QA scripts separated from scripts/geocam
```

(If you prefer a classic `src/` layout, the alternative is `src/geospectra/{audit,acquisition}` + `src/terramind`; either way the package rename is the risky step and should come last.)

### 6.3 Old-to-new path mapping

| Old path | New path | Status / Phase |
|---|---|---|
| `backend/.env` | local ignored `backend/.env` (never tracked) | **done** (`4680adc`) |
| `t.png`, `Unbuilt.tsx`, `DevChrome.tsx`, `plots/portfolio/**`, `sample_outputs/**`, old phase reports, screenshot/polish scripts, guard scripts/baseline | deleted | **done** (`221b243`, `a431edf`, `ce0bc92`) |
| `README.md` (old split) | `README.md` overview + `terramind/README.md` | **done** (`6880338`) |
| `requirements.txt` / `requirements-data.txt` / `backend/requirements.txt` | `requirements/terramind.txt` / `requirements/acquisition.txt` / `requirements/api.txt` | 3 |
| `frontend/**` | `apps/web/**` | 4 |
| `backend/geocam_api/**` | `apps/api/geocam_api/**` | 5 |
| `backend/scripts/**`, `backend/tests/**`, `backend/requirements.txt`, `backend/.env.example` | `apps/api/scripts/**`, `apps/api/tests/**`, `requirements/api.txt`, `apps/api/.env.example` | 5 |
| `terramind/**` | `pipelines/terramind/**` (or archive) | 6 |
| `src/audit/**` | `pipelines/audit/**` (import path renamed in Phase 7 via shim) | 7 |
| `src/data/**` | `pipelines/acquisition/**` (import path renamed in Phase 7 via shim) | 7 |
| `terramind/README.md` | `docs/terramind/README.md` (optional) | 6 |
| `docs/phases/INSPECTION.md` | delete or rewrite for post-guard state | 2 |

### 6.4 What would break

**Imports / Python paths**
- `src.audit.sources.sentinel2:23`, `sentinel1:15`, `worldcover:12` → `import src.data.download_data as dd`.
- All 586 root tests import `src.audit.*` / `src.data.*` / `inference_sentinel2`; `tests/test_preprocessing.py:22-23` hard-codes `parents[1] / "terramind"`; `tests/test_verdict_regression.py` uses `ROOT / "tests" / "fixtures" / "verdict_regression"`.
- `backend/geocam_api/settings.py:21-24` (`REPO_ROOT`, `BACKEND_DIR`, `FRONTEND_DIR`, `ENV_FILE`), `runner.py:31,47,404`, `reports.py:25,175,187`, `backend/scripts/run_api.py:17`, `backend/geocam_api/__main__.py:16`, `scripts/geocam/tasks.py:36-38`, `backend/tests/conftest.py` (`BACKEND`, `REPO_ROOT`).
- Frontend alias `@ -> ./src` (`frontend/vite.config.ts`), tsconfig paths; `package.json` scripts unaffected if moved as a directory.

**Subprocess module names / commands**
- Site pipeline steps: `data/campa_sites/DEV-EXAMPLE/config.yaml:12,23,45,64` and `DEV-EXAMPLE-LONG/config.yaml:12,23,47,68` contain `-m src.audit.inspect_cache`, `-m src.audit.build_series --phase 4`, `-m src.audit.run_audit`, `-m src.audit.verify_bundle`; `backend/geocam_api/onboard.py:42-94` (`_PIPELINE_STEPS`) generates the same for new sites; `backend/tests/fixtures/run_sites/RUN-TEST/config.yaml` uses `backend/tests/fake_step.py`.
- `backend/geocam_api/reports.py:202,213,245` invokes `-m src.audit.verify_bundle`, `-m src.audit.report.verify_report`, `-m src.audit.report.make_report`.
- `Makefile.geocam:62-63` uses `cd backend && $(PY_BACKEND) -m geocam_api.reindex`; `PY_BACKEND` paths (`:12,15`) and `tasks.py` venv paths (`:47-50`).
- `stage_adapter.py:34-44` parses stdout markers; renaming stage/marker strings breaks progress/completion detection (`"Bundle:"`, `"Analysis complete:"`, `"PASS:"`, `"Grid consistency…"`). Keep markers or update both sides.
- `pipeline_config.py:29` placeholders `{workspace}`, `{run_dir}`, `{source_dir}`, `{plot_id}`, `{bundle_id}`; `workspace.py` rewrites `plot_id` to the workspace directory name.

**Hashes / provenance / API schema**
- Cache key `compute_cache_key` (`cache.py:39`, `acquisition.py:64-71`) is unaffected by code paths; analysis key `analysis_key` (`build_series.py:434`) unaffected by code paths.
- Bundle integrity: `provenance.py:50-67` fixed bundle file list, `_bundle_sha256` over paths+SHA (`:116-128`), `reproduce.md` command text (`:353-370`), `audit_log.jsonl` chain (`:179-210`), `result_core_sha256` (`:98-113`) — existing bundles remain on disk but new code paths/commands change recorded provenance and any moved bundle files invalidate old bundle verification.
- `audit_result.json` `run.code_commit`/`code_dirty` change per commit/dirty tree (`build_series.py:775-789`), affecting `result_core_sha256`.
- `frontend/openapi.json` + `frontend/src/api/schema.ts` are generated from the backend; regenerate after any route/description change (`npm run types`, `backend/scripts/export_openapi.py`). Removing the orphan `protected_clean` field requires regenerating both.

**Configs / docs / frontend types**
- Site `config.yaml` `source_dir: ../../audit/example` (`DEV-EXAMPLE/config.yaml:8`) is relative to `data/campa_sites/DEV-EXAMPLE/`; moving `data/` would break it (keep `data/`).
- Docs now mostly use placeholders (working-tree edits in `backend/.env.example:13`, `docs/PIPELINE_GUIDE.md:18`, `docs/phases/DEMO_RUNBOOK.md:17`, `docs/phases/ONBOARDING.md:123`, `src/audit/README.md`); remaining stale refs are `docs/phases/INSPECTION.md:10,12,175`, `data/campa_sites/README.md:70`, `data/campa_sites/ONBOARDING.md:118`.
- `Makefile.geocam`, `scripts/geocam/tasks.py`, `backend/scripts/run_api.py`, `docs/phases/DEMO_RUNBOOK.md` paths for dist/venv.

**Tests**
- Root test paths/fixtures: `tests/test_audit_phase*.py`, `tests/test_chirps_*.py`, `tests/test_verdict_fix1.py`, `tests/test_verdict_regression.py` + `tests/fixtures/verdict_regression/`, `tests/test_zz_no_real_data_writes.py` (snapshots `data/audit`), plus on-disk ignored data (`data/audit/example`, `example_long`) used by docs and partially by tests.
- Backend tests: `backend/tests/conftest.py` (paths), `test_run_integration_slow.py` (needs `GEOCAM_PIPELINE_PYTHON` + `data/campa_sites/DEV-EXAMPLE` + `data/audit/example`), `test_pipeline_config.py`, `test_runner.py`, `test_stage_adapter.py`, `test_reports_scope.py`, `test_report_composer.py`, `test_previews.py` (`test_guard.py` no longer exists).
- Frontend tests: 14 files under `frontend/src/test` import via `@/`; fixtures in `frontend/src/test/fixtures/`.

### 6.5 Migration in small, testable steps

Each step ends with a concrete check; commit between steps; do not combine a rename with behavioural changes. Steps 0–3 are partly or fully done in the cleanup commits; the rest remain.

0. **Baseline policy.** Guard retired in `ce0bc92`; decide whether to add a replacement content-hash manifest (not path-based) or rely on tests + provenance. *Test:* full suite matrix below stays green.
1. **Hygiene (done).** `backend/.env` untracked (`4680adc`), `.gitignore:13-16` ignores `.env`/`.env.*`; `backend/.env.example:13` placeholder. *Remaining check:* confirm `git check-ignore backend/.env` and that no tracked file matches `Abhiram` (`git grep -nI Abhiram` returns none).
2. **Dead clutter (mostly done).** Deleted `Unbuilt.tsx`, `DevChrome.tsx`, `t.png`, `plots/portfolio/`, `sample_outputs/`, old phase reports, screenshot/polish scripts, guard scripts/baseline/test_guard. *Remaining:* fix/delete stale `docs/phases/INSPECTION.md`, `data/campa_sites/README.md:70`, `data/campa_sites/ONBOARDING.md:118`; decide on stale ignored `data/audit/demo/demo_set.*`, old analysis keys, `data/audit/portfolio/`, `data/raw/blr_test/`; remove or document `protected_clean`. *Test:* `cd frontend && npm run test && npm run build`; root/backend tests pass; `git grep` shows no deleted-path references.
3. **Docs + requirements split (docs done, requirements not).** README split into `README.md` + `terramind/README.md` (`6880338`); placeholders applied in working tree (uncommitted). Move `requirements*.txt` into `requirements/` and update `README.md:39-48` and `backend/requirements.txt` references. *Test:* grep for `C:\Users\Abhiram` in tracked files returns none; no test reads requirements files.
4. **Move frontend → `apps/web`.** Update `Makefile.geocam` (`:24,44-45,49-50,54-55` etc.), `tasks.py:36-38` (`FRONTEND`), `settings.py:21-24` (`FRONTEND_DIR`), `.gitignore` (`frontend/` patterns → `apps/web/`), docs, `backend/geocam_api/main.py` dist path usage (`settings.FRONTEND_DIR / "dist"`). *Test:* `cd apps/web && npm run test && npm run build`; backend fast tests (`test_startup.py`, `test_polish.py` serve dist) pass; `POST /api/v1/health` still starts (`run_api.py`).
5. **Move backend → `apps/api` (keep package name `geocam_api`).** Update `settings.py:21-24` (`parents[2]` → new depth), `runner.py:31` (`parents[3]` → new depth), `reports.py:25`, `run_api.py:17`, `__main__.py:16`, `conftest.py`, `Makefile.geocam:12-15,24,29,33,49,54,59,63`, `tasks.py:36-38,47-50`, `backend/scripts/export_openapi.py` path to `frontend/openapi.json`, docs. *Test:* backend fast tests (94), slow test (1) with `GEOCAM_PIPELINE_PYTHON`; `python -m pytest apps/api/tests`; `run_api.py --fixtures` startup.
6. **Move TerraMind → `pipelines/terramind` (or archive).** Update `tests/test_preprocessing.py:22` path and `terramind/README.md:100-116`; keep `inference_sentinel2` import via a small `__init__.py` or sys.path rule. *Test:* `python -m pytest tests/test_preprocessing.py`; `python pipelines/terramind/verify_install.py` (no model download required); root suite count still 586.
7. **Move/rename audit + acquisition packages (last, with shims).** Preferred low-risk variant: keep `src/` at repo root and only move `terramind` out; if a full `pipelines/` layout is required, move `src/audit` → `pipelines/audit` and `src/data` → `pipelines/acquisition` while adding thin compatibility packages `src/audit/__init__.py` and `src/data/__init__.py` (or `src/__init__.py` path aliases) that re-export and forward `-m` execution; switch internal import in the three `sources/*.py` files to the new module name; update site configs (`data/campa_sites/DEV-EXAMPLE*/config.yaml`), `onboard.py:42-94`, `reports.py:202,213,245`, docs, test imports. *Test after each sub-step:* (a) import smoke: `python -c "import src.audit.run_audit, src.audit.sources.sentinel2"`; (b) root suite 586 passed; (c) `run_audit` on a copy of `data/audit/example` in a temp dir produces a bundle and `verify_bundle` returns PASS; (d) slow test passes; (e) `make_report` + `verify_report` pass.
8. **Final verification.** Full matrix: root 586, frontend 68, backend fast 94 + slow 1, `python -m src.audit.prepare --dry-run` on `plots/_example/plot.json` (no network), `python -m src.audit.demo_set --dry-run`, `python scripts/geocam/tasks.py rehearse` if desired.

---

## 7. Health

### 7.1 Test results (run 2026-12-27 ~14:15–14:35 UTC, current tree)

| Suite | Command / interpreter | Result |
|---|---|---|
| Root audit/data/TerraMind-preprocessing tests | `C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m pytest tests -q -p no:cacheprovider` | **586 passed**, 155 warnings, 11 subtests passed, 342.06 s |
| Frontend unit tests | `cd frontend && npm run test` (Vitest 2.1.9, Node v24.14.1) | **14 files / 68 tests passed**, 9.43 s |
| Backend fast tests | `backend/.venv/Scripts/python.exe -m pytest backend/tests -q -m "not slow" -p no:cacheprovider` | **94 passed**, 1 deselected, 16 warnings, 34.27 s |
| Backend slow integration | same with `GEOCAM_PIPELINE_PYTHON='C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe' -m slow` | **1 passed**, 95 warnings, 102.33 s |
| Protected-pipeline guard | — | **not applicable** — retired in `ce0bc92` |

Test collection: root `586 tests collected`; backend `95 tests collected` (94 fast + 1 slow). The 8 new root cases are `tests/test_verdict_regression.py` parametrized over `tests/fixtures/verdict_regression/expected.json` (all expect `needs_field_verification`, confidence `None`, reason "only 1 complete post-planting season(s); at least 2 are required").

Warnings observed (not failures): `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead`; `shapely.ops.transform` deprecation (19 hits in `tests/test_audit_phase1.py:154`); rasterio `PendingDeprecationWarning` for `Affine *` vs `@`; GDAL `Memory` driver deprecation; `NotGeoreferencedWarning`; frontend React Router v7 future-flag warnings.

### 7.2 Files created or changed by the test runs

| Path | Change | Ignored by git? |
|---|---|---|
| `geocam_cache/sites/RUN-TEST/stretch.json` | rewritten by backend tests (mtime 2026-12-27 19:55:24 IST) | yes (`geocam_cache/.gitignore`) |
| `geocam_cache/sites/SITE/stretch.json` | rewritten by backend tests (mtime 2026-12-27 19:55:27 IST) | yes |
| `.pytest_cache/v/cache/lastfailed` | **not** modified by this run because `-p no:cacheprovider` was used; mtime remains 2026-12-27 16:55 IST from an earlier collection | yes — `.pytest_cache/.gitignore` is written by pytest, so `git status` stays clean |

No changes were found under `data/audit`, `runs/`, `outputs/`, `sample_data/`, or tracked files; `git status --porcelain` before and after the runs was identical (the five pre-existing doc edits + untracked `AUDIT.md`). The root test `tests/test_zz_no_real_data_writes.py` passed (it snapshots `data/audit` at import and asserts no add/remove/modify). The slow test used pytest `tmp_path` for runs/cache; the `data/audit/example` tree was only read. Note: running pytest without `-p no:cacheprovider` would also touch `.pytest_cache/`.

### 7.3 Dependency problems

- **Three environments, three stories.** Root/system `python` is 3.14.3 (`/c/Python314/python`), `backend/.venv` is 3.11.18, `geospectra-app` conda env is 3.11.18. Root `src` files carry `.pyc` for both 3.11 and 3.14. `terramind/README.md:133-150` documents Python 3.14.7, `torch 2.14.1+cu126`, `terratorch 1.2.14`, `rasterio 1.5.2`, `numpy 2.5.4`; the working env has Python 3.11.18, `torch 2.14.1+cu126`, `terratorch 1.2.11`, `rasterio 1.4.4`, `numpy 2.4.6`, `shapely 2.2.0`, `geopandas 1.2.0`, `odc-stac 0.5.3`, `pystac-client 0.9.1`, `planetary-computer 1.0.0`.
- **Unpinned root requirements.** `requirements.txt:5-8` lists `torch`, `terratorch`, `rasterio`, `numpy` with no versions; the "tested together" versions are comments (`:12-18`). `requirements-data.txt` uses lower bounds only (`:21-34`); `backend/requirements.txt` uses ranges (`:4-14`). Reproducibility depends on the existing conda env.
- **README setup vs actual env.** `README.md:39-44` says `pip install numpy rasterio reportlab pytest` + `requirements-data.txt`; `reportlab` (used by `src/audit/report/make_report.py:34-36`) is not listed in any requirements file but is installed in `geospectra-app`, and `requirements.txt` is needed for `tests/test_preprocessing.py` (`README.md:46-48`). The backend `.env.example:9-10` says the backend venv "does NOT contain those dependencies", but `backend/.venv` currently has `rasterio 1.4.4`, `numpy 2.4.6`, `shapely 2.2.0`, `pyproj 3.7.2` (plus FastAPI 0.165.2, uvicorn 0.56.0, pytest 9.2.0, Playwright 1.65.3, matplotlib 3.11.2, Jinja2 3.1.6, httpx 0.29.0, psutil 7.2.2, PyYAML 6.0.4, Pillow 11.3.0). It lacks `torch`/`terratorch` (not needed for the API).
- **Root tests need the conda env**, not the backend venv and not system Python: `src/audit/__init__.py:106-125` patches PATH/GDAL_DATA when run from raw `python.exe`; `docs/PIPELINE_GUIDE.md:15-20` documents `conda activate geospectra-app`; `README.md:34-44` now documents creating it.
- **Terramind env drift:** installed `terratorch 1.2.11` vs documented `1.2.14`; `torch`/`torchvision` CUDA build `+cu126` present. **[Unverified]** model load under this combination.
- **Warnings that will become errors:** `httpx`/`starlette.testclient` deprecation, `shapely.ops.transform` deprecation, rasterio `Affine *` pending deprecation, GDAL `Memory` driver deprecation.
- **New fixture size:** `tests/fixtures/verdict_regression/` adds ~6.8 MB of tracked binary data (5 S2 GeoTIFFs + 7 delta `.npz` + JSON); acceptable for an offline regression but worth monitoring.

### 7.4 Security issues

| Issue | Evidence | Severity/notes |
|---|---|---|
| `backend/.env` no longer tracked | `git ls-files` no longer includes `backend/.env` (removed in `4680adc`); `.gitignore:13-16` ignores `.env`/`.env.*` and keeps `.env.example` | **Fixed.** Local file remains ignored; contains only `GEOCAM_PIPELINE_PYTHON` (no secret printed). |
| Machine-specific absolute paths in tracked files | Working tree now has placeholders (`backend/.env.example:13`, `docs/PIPELINE_GUIDE.md:18`, `docs/phases/DEMO_RUNBOOK.md:17`, `docs/phases/ONBOARDING.md:123`, `src/audit/README.md`); `git grep -nI Abhiram` returns no tracked match. Still present in ignored `data/campa_sites/ONBOARDING.md:118`, `geocam_cache/sites/*/stretch.json`, `data/audit/example*/plot.json` | **Low–medium** (local-only data; the working-tree doc edits are uncommitted). |
| API has no authentication/authorization | `backend/geocam_api/main.py` routes have no dependency/auth; CORS restricted to localhost origins (`_cors_origins` `:124-140`), default bind `127.0.0.1` (`run_api.py`, `__main__.py`) | Acceptable for local demo; do not expose beyond localhost without auth. |
| Path handling in API | `reports.py:40-66` (`bundle_dir` resolves and `relative_to` workspace, rejects `latest`), `resolve_record_path` `:298-320`, artifact/download routes resolve inside workspace (`main.py:841-860`), preview/chart id checks (`main.py:889-900,951-966`), FastAPI SPA handler resolves and checks `relative_to(dist)` (`main.py` ~:1360-1400) | Mitigations present. |
| Provenance is tamper-evident, not signed | `provenance.py:10-16` ("no signing key; NOT a blockchain") | Documented limitation; fine for demo. |
| Subprocess execution | Pipeline commands come from local site `config.yaml` and are run as argv lists with no shell (`runner.py:393-404`; `reports.py:186-202`) | Low risk as long as registry dirs are trusted local files. |
| Secret-pattern scan | location-only `git grep` for AWS keys, `sk-…`, `ghp_…`, private-key headers, `password/api_key/secret/token = "…"` across tracked files → **no matches** | No secrets found in tracked files. |
| npm dependency audit | not run | **[Unverified]** |

### 7.5 Setup steps that only work on this machine

1. The local, git-ignored `backend/.env` sets `GEOCAM_PIPELINE_PYTHON` to `C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe`; the API disables runs if this is missing/invalid (`settings.py:133-190`; `main.py:315-320`). The slow test also skips unless `GEOCAM_PIPELINE_PYTHON` is set (`backend/tests/test_run_integration_slow.py:42-46`).
2. Docs still assume the conda env name `geospectra-app` (`README.md:36-44`, `docs/PIPELINE_GUIDE.md:15-20`) and Windows venv paths (`Makefile.geocam:12-15`, `README.md:55-57,126-129`; POSIX branches exist, but the env name is local).
3. Ignored on-disk data is required for the documented workflows and tests: `data/campa_sites/DEV-EXAMPLE` + `DEV-EXAMPLE-LONG` (fixture registry), `data/audit/example` / `example_long` caches (slow test source; docs examples; offline runs), `data/audit/_external` CHIRPS cache. Recreating them on another machine needs network access to Planetary Computer, NOAA ERDDAP, Google Cloud Hansen and WorldCover.
4. `data/audit/example/plot.json` and `example_long/plot.json` embed absolute Windows boundary paths; generated `audit_result.json` records `code_commit=124748a` while caches record `6a6f231` and HEAD is `6880338` — results are tied to this machine's history, not reproducible from a fresh clone without re-running `prepare`.
5. `backend/.venv` and `frontend/node_modules` + `frontend/dist` are local only; `tasks.py setup` recreates them (and downloads Playwright Chromium online; `Makefile.geocam setup` does not install Chromium — `tasks.py:144-152` does).
6. Branch `cleanup` has no upstream tracking (`git branch -vv`: `cleanup 6880338` with no `[origin/...]`); `main` tracks `origin/main` at `896ab64`, remote `https://github.com/AbhiramSharmaR/Terra_CAMPA.git`. The cleanup commits exist only on the local `cleanup` branch. **[Unverified]** whether `cleanup` was pushed.
7. `tests/fixtures/verdict_regression/` (tracked) is a new local-only dependency of the root tests, so root tests no longer rely solely on ignored `data/` for those 8 cases.

### 7.6 Other branch (`main`)

`main` / `origin/main` is at `896ab64`; `cleanup` is 7 commits ahead (`36c1ab8`, `35f26ef`, `ce0bc92`, `4680adc`, `221b243`, `a431edf`, `6880338`). `git diff --name-status main..HEAD` (146 entries) shows, excluding `tests/fixtures/verdict_regression/**` additions:

```
M  .gitignore, Makefile.geocam, README.md
D  backend/.env
M  backend/geocam_api/preflight.py, backend/geocam_api/settings.py
D  backend/tests/test_guard.py
M  backend/tests/test_phase4_api.py
D  docs/phases/PHASE_1_REPORT.md … PHASE_4_REPORT.md, POLISH_REPORT.md, PROTECTED_BASELINE.json
M  frontend/src/App.tsx
D  frontend/src/components/layout/DevChrome.tsx, frontend/src/pages/{DevFx,DevStates,Unbuilt}.tsx
D  plots/portfolio/portfolio.json, portfolio.md, portfolio_overview.png
D  sample_outputs/{.gitkeep,README.md,River_2_embeddings.npy,River_2_pooled_features.npy}
D  scripts/geocam/{check_pipeline_untouched,snapshot_baseline,polish_e2e,polish_screenshots,screenshots}.py
M  scripts/geocam/tasks.py
D  t.png
A  terramind/README.md
R100 inference_sentinel2.py -> terramind/inference_sentinel2.py
R100 test_model.py -> terramind/test_model.py
R100 verify_install.py -> terramind/verify_install.py
A  tests/test_verdict_regression.py
```

Plus deletions of `docs/phases/screens/**` (already in `36c1ab8`). `main` therefore still has the TerraMind scripts at the repo root, tracks `backend/.env`, has the guard scripts/baseline and `test_guard.py`, the old phase reports/screenshot scripts/sample outputs/`t.png`/`plots/portfolio/`, the dev pages and no verdict-regression fixtures. No other branches exist locally or on `origin` (only `main` and `cleanup`; `origin/HEAD -> origin/main`).

### 7.7 Assumptions and unverified claims (summary)

- **[Unverified]** TerraMind model load/inference on this machine (`terratorch 1.2.11` / Python 3.11.18 vs `terramind/README.md`'s 1.2.14 / 3.14.7); no checkpoint download was attempted.
- **[Unverified]** live network acquisition (`prepare` / `download_data`) was not re-run; only cached example manifests and code paths were inspected. Required packages are installed in `geospectra-app`.
- **[Unverified]** whether `plots/real_loss_2023` / `real_loss_2024` boundaries/imagery are genuinely real (their `plot.json` says `"synthetic": false`; no completed audit result exists for them).
- **[Unverified]** root cause of the doubled path in `data/audit/demo/demo_set.json` (observed symptom only).
- **[Unverified]** whether the local `cleanup` branch has been pushed (`git branch -vv` shows no upstream).
- **Verified:** `reportlab` is installed in `geospectra-app` (import check returned `True`), matching `README.md:42`.
- **Verified by execution:** all test suites above (586 / 68 / 94 / 1), package listings, git status/branch/diff, tracked-file scan, ignored-data inventory, and all file/line citations.
