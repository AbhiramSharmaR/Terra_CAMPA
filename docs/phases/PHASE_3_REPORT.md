# GeoCAM — Phase 3 Report

**Project:** GeoCAM (CAMPA site monitoring · a GeoSpectra application)
**Repository:** Terra_CAMPA (`TerraMind-Sentinel2`)
**Phase:** 3 — pre-flight startup fixes, artifact catalogue, backend map
previews & workspace endpoints, and the run monitoring workspace
**Status:** complete. Phase 3 stops here; no report UI, provenance screen,
replay or offline hardening was implemented.

---

## 1. Executive summary

Phase 3 makes a completed run **inspectable**: it turns the protected pipeline's
own files into a truthful map workspace, without adding any scientific
computation to the API or the frontend.

- **Part A — pre-flight fixes.** Startup is now location-independent: paths are
  resolved from the package location (never the current directory), `backend/.env`
  is read once, the pipeline interpreter is probed and reported, and all three
  launch methods (`python backend/scripts/run_api.py`, `python -m geocam_api`,
  and the packaged `uvicorn` target) serve `/health`. A direct-run of `main.py`
  now prints a friendly error instead of a stack trace, the error screen shows
  the URL plus copy-paste commands for **both** shells, and artifact routes are
  run-scoped so two runs can never see each other's files.
- **Part B — catalogue + verdict mapping.** Every artifact kind the pipeline
  writes is catalogued against its producing step, input rasters are indexed
  separately (`kind: input_raster`, `role: input`) and never shown as outputs,
  and the over-loaded pipeline verdict code is mapped to the blueprint's four
  assessment states with a **reason-aware** proposal (`VERDICT_MAPPING.md`).
- **Part C — previews & workspace API.** A new `geocam_api.previews` package
  renders true/false-colour and index previews from the **copied** source
  rasters with a per-site 2–98 % stretch, reads the series/charts/candidates the
  pipeline already wrote, and exposes run-scoped layers, preview PNGs,
  timeseries, candidates, charts, point-sample and thumbnail endpoints. A
  post-run `build_previews` stage runs after `verify_bundle`; its failure is a
  warning, never a run failure.
- **Part D — workspace.** `/sites/:siteId/runs/:runId` is a monitoring
  workspace (map + before/after swipe, layer panel, trajectory panel, spatial
  evidence, two-track assessment, technical drawer). MapLibre and the workspace
  route are code-split; the workspace uses real per-site thumbnails.

The protected pipeline is byte-for-byte untouched (`PASS`), the pipeline suite
still reports **578 passed / 11 subtests**, and the backend (67 fast + 1 slow)
and frontend (40) suites are green.

### Fix applied during final verification

The end-of-phase `npm run build` initially failed on a TypeScript error in
`frontend/src/test/workspace.test.tsx` (`TimeseriesPoint` required fields a
missing period does not carry). The hand-written type in
`frontend/src/api/workspace.ts` was relaxed to match the backend model and the
generated OpenAPI schema (every field except `missing` is optional), and the
build then passed. No runtime or pipeline behaviour changed.

---

## 2. Protection and scope (RULE ZERO)

| Item | Value |
|------|-------|
| Baseline HEAD | `58a9d035d3883f1511c7757080d1af5929df1d48` |
| Tracked files verified | 136 |
| Guard script | `scripts/geocam/check_pipeline_untouched.py` |
| Allow-list added in Phase 3 | `geocam_cache/`, `runs/` |

No protected or pipeline file was modified, moved or deleted. New and edited
files live only under `backend/`, `frontend/`, `scripts/geocam/`,
`docs/phases/`, `data/campa_sites/`, `runs/`, `geocam_cache/` and
`Makefile.geocam`.

The pipeline is read, never re-implemented:

- Previews render **pixels the pipeline already wrote** (copied source cache and
  analysis rasters). RGB/band composites are rendering, not analysis.
- Indices, change classes, gates and verdicts are **displayed only** if the
  pipeline wrote them; the API never computes an index, a p-value or a verdict.
- The verdict displayed in the UI is the reason-aware **mapping** of the
  pipeline's own code; the raw code/headline appear only in the technical
  drawer.

`git status --porcelain` lists only the allowed untracked prefixes
(`Makefile.geocam`, `backend/`, `docs/phases/`, `frontend/`, `scripts/`), with
`runs/` and `geocam_cache/` hidden by their own `.gitignore`.

---

## 3. Part A — pre-flight startup fixes

### A1. Location-independent settings

`backend/geocam_api/settings.py` derives every path from `__file__`
(`REPO_ROOT = parents[2]`), so the API behaves identically whether launched from
the repository root, from `backend/`, or elsewhere:

- `sites_dir()` → `GEOCAM_SITES_DIR` or `<repo>/data/campa_sites`
- `runs_dir()` → `GEOCAM_RUNS_DIR` or `<repo>/runs`
- `cache_dir()` → `GEOCAM_CACHE_DIR` or `<repo>/geocam_cache`

`backend/.env` is parsed by a tiny dependency-free loader and only fills keys
that are not already set in the environment.

### A2. Pipeline interpreter probe + startup summary

`GEOCAM_PIPELINE_PYTHON` is probed for existence and `--version`; the lifespan
logs one block (`log_startup_summary`) with API/docs URLs, sites dir + count,
runs dir, the interpreter path/version and whether runs are enabled, plus the
fixture-mode flag. A missing or broken interpreter disables runs with a clear
reason instead of failing a run later.

### A3. Friendly direct-run error

Running `python backend/geocam_api/main.py` (no server) no longer raises a bare
traceback; it prints how to start the API and exits.

### A4. Three launch methods verified

`run_api.py`, `python -m geocam_api` and the packaged uvicorn target all serve
`GET /health → {"status":"ok", ...}`.

### A5. Error screen and API status

`ErrorScreen.tsx` shows the failing URL, the underlying message and copy-paste
start commands for **PowerShell and cmd**, with a single **Retry** action.
`ApiStatus.tsx` shows a coloured dot (ok / down / checking) in the shell.

### A6. Task runner + isolation

`scripts/geocam/tasks.py dev` now starts the **real-data** API by default
(`--fixtures` selects the fixture registry); `Makefile.geocam` gained `dev`,
`dev-fixtures`, `test-slow` and `reindex`. Artifact routes are run-scoped
(`/runs/{run_id}/artifacts/{artifact_id}`); the legacy un-scoped route returns
**410** pointing at the run-scoped URL. `python -m geocam_api.reindex` rebuilds
run-scoped indexes. `DEV-EXAMPLE-LONG` was registered as a second development
site.

---

## 4. Part B — artifact catalogue and verdict mapping

### B1. `docs/phases/ARTIFACT_CATALOGUE.md`

Produced from fresh Phase 3 runs of both development sites. It maps every
artifact kind to its producing step, documents raster bands/dtypes/NoData/value
ranges, CSV columns/date columns, GeoJSON feature counts, JSON top-level keys and
the pipeline PNG hashes, and lists the copied cache rasters now indexed as
**inputs**.

### B2. Input indexing (never outputs)

The copied source-cache rasters are indexed in a **separate** `inputs` section of
`artifact_index.json` as `kind: input_raster`, `role: input`. They are labelled
`input_raster` in the API and UI and are never mixed into analysis outputs.

### B3. `docs/phases/VERDICT_MAPPING.md` (PROPOSED — awaiting approval)

The pipeline's `needs_field_verification` code is overloaded (insufficient data
**and** "method found no qualifying change"). The proposal is **reason-aware**
and maps to the blueprint's four states. Implemented in
`frontend/src/copy/verdictMapping.ts`, marked *PROPOSED*. See §11.

---

## 5. Part C — backend previews & workspace endpoints

New package `backend/geocam_api/previews/`:

| Module | Responsibility |
|--------|----------------|
| `render.py` | Windowed read + RGB/band composite + nodata→transparent PNG |
| `stretch.py` | Per-site 2–98 % stretch, computed once → `geocam_cache/sites/<id>/stretch.json` with source hashes |
| `service.py` | `build_previews()` orchestrator, preview index on disk |
| `layers.py` | Group previews into input/output layer groups + date list |
| `timeseries.py` | Read the pipeline's `annual_summary.csv` (+ rainfall) |
| `candidates.py` | Pass through `changes.geojson` at EPSG:4326 |
| `charts.py` | Serve the pipeline's content-addressed PNG charts |
| `sample.py` | Point-sample a raster at lon/lat |
| `thumbnail.py` | Per-site thumbnail (shared, content-addressed) |
| `models.py` | Pydantic v2 response models |
| `rasters.py` (`geocam_api`) | Raster metadata + windowed reads |

`build_previews` runs as a post-run GeoCAM stage after `verify_bundle`
(`jobs/runner.py`). Its failure becomes a step **warning**, never a run failure.
`openapi.json` and the typed frontend schema were regenerated.

---

## 6. Part D — monitoring workspace (frontend)

`/sites/:siteId/runs/:runId` renders `Workspace.tsx` with:

- `WorkspaceMap` — MapLibre, boundary, preview layers from the API;
- `BeforeAfterSwipe` — input baseline vs latest date;
- `LayerPanel` — input vs output layers, dates, legends, opacity;
- `TrajectoryPanel` — NDVI/control/rainfall/valid-pixel tracks drawn from the
  pipeline's series with **true gaps** (missing seasons are never interpolated),
  and a pipeline-chart comparison;
- `SpatialEvidence` — candidate polygons / "No change detected by the configured
  method";
- `Assessment` — two separate tracks (satellite evidence + administrative
  status), the mapped blueprint sentence, and a confidence note;
- `TechnicalDrawer` — raw pipeline code/headline and JSON, hidden by default.

The workspace route and MapLibre are lazy-loaded; real per-site thumbnails feed
`GridDistortion`; all workspace effects respect the global reduce-effects flag.

---

## 7. Changes by file

### 7.1 Part A — startup / runner

```
backend/geocam_api/settings.py                 # NEW  repo-root paths, .env, probe, startup summary
backend/geocam_api/__main__.py                 # friendly direct-run + uvicorn target
backend/scripts/run_api.py                     # host/port/reload/fixtures + startup summary
backend/geocam_api/main.py                     # lifespan, run-scoped artifacts, 410 legacy
backend/geocam_api/reindex.py                  # NEW  rebuild run-scoped artifact indexes
backend/.env.example                           # documents GEOCAM_PIPELINE_PYTHON etc.
scripts/geocam/tasks.py                        # dev = real data by default; --fixtures
Makefile.geocam                                # + dev, dev-fixtures, test-slow, reindex
scripts/geocam/check_pipeline_untouched.py     # allow-list + geocam_cache/, runs/
frontend/src/components/layout/ErrorScreen.tsx # URL + both-shell commands + retry
frontend/src/components/layout/ApiStatus.tsx   # NEW  API status dot
```

### 7.2 Part B — catalogue + verdict mapping

```
docs/phases/ARTIFACT_CATALOGUE.md              # NEW  catalogue + not-produced list
docs/phases/VERDICT_MAPPING.md                 # NEW  proposal (awaiting approval)
scripts/geocam/build_catalogue.py              # NEW  catalogue reproducer
frontend/src/copy/verdictMapping.ts            # NEW  reason-aware mapping (PROPOSED)
frontend/src/test/verdictMapping.test.ts       # NEW  9 tests
frontend/src/test/copy.test.ts                 # banned-word scan
```

### 7.3 Part C — previews & workspace API

```
backend/geocam_api/previews/__init__.py        # NEW
backend/geocam_api/previews/render.py          # NEW
backend/geocam_api/previews/stretch.py         # NEW
backend/geocam_api/previews/service.py         # NEW
backend/geocam_api/previews/layers.py          # NEW
backend/geocam_api/previews/timeseries.py      # NEW
backend/geocam_api/previews/candidates.py      # NEW
backend/geocam_api/previews/charts.py          # NEW
backend/geocam_api/previews/sample.py          # NEW
backend/geocam_api/previews/thumbnail.py       # NEW
backend/geocam_api/previews/models.py          # NEW
backend/geocam_api/rasters.py                  # NEW  raster metadata/window reads
backend/geocam_api/main.py                     # layers/previews/timeseries/candidates/charts/sample/thumbnail/verdict
backend/geocam_api/jobs/runner.py              # build_previews post-run stage (warning-not-failure)
backend/geocam_api/jobs/artifact_index.py      # inputs section + hashes
backend/geocam_api/jobs/models.py              # input raster role/kind
backend/geocam_api/reports.py                  # NEW bundle keyed on (run_id, bundle_id)
backend/tests/test_previews.py                 # NEW  rendering/stretch/sample/hash tests
backend/tests/test_reports_scope.py            # NEW  run-scoped report isolation
backend/requirements.txt                       # + rasterio, Pillow
frontend/openapi.json                          # regenerated (23 paths)
frontend/src/api/schema.ts                     # regenerated types
frontend/src/api/workspace.ts                  # NEW  workspace API client + types
frontend/src/hooks/useWorkspace.ts             # NEW  workspace hooks
```

### 7.4 Part D — workspace UI

```
frontend/src/pages/Workspace.tsx                          # NEW
frontend/src/components/workspace/WorkspaceMap.tsx        # NEW
frontend/src/components/workspace/BeforeAfterSwipe.tsx    # NEW
frontend/src/components/workspace/LayerPanel.tsx          # NEW
frontend/src/components/workspace/TrajectoryPanel.tsx     # NEW
frontend/src/components/workspace/SpatialEvidence.tsx     # NEW
frontend/src/components/workspace/Assessment.tsx          # NEW
frontend/src/components/workspace/TechnicalDrawer.tsx     # NEW
frontend/src/components/workspace/workspace.css           # NEW
frontend/src/components/map/SiteMapLazy.tsx               # code-split MapLibre
frontend/src/components/fx/GridDistortionFX.tsx           # real site thumbnails
frontend/src/App.tsx                                      # lazy workspace route
frontend/src/copy/ui.ts                                   # workspace copy/status labels
frontend/src/hooks/useCampa.ts                            # run/workspace calls
frontend/src/styles/pages.css                             # workspace styles
frontend/vite.config.ts                                   # /api proxy + manualChunks + limit
frontend/src/test/workspace.test.tsx                      # NEW  8 tests
frontend/src/test/layerPanel.test.tsx                     # NEW  2 tests
frontend/src/test/startupUx.test.tsx                      # NEW  5 tests
```

### 7.5 Tests, data, cache

```
backend/tests/test_startup.py                  # NEW  launch methods, settings, friendly error
backend/tests/test_run_api.py                  # build_previews stage assertion
backend/tests/test_run_integration_slow.py     # real-pipeline previews stage
data/campa_sites/DEV-EXAMPLE-LONG/site.json            # NEW fixture site
data/campa_sites/DEV-EXAMPLE-LONG/config.yaml          # pipeline block (audit_long baseline)
data/campa_sites/DEV-EXAMPLE-LONG/cache_manifest.json
data/campa_sites/DEV-EXAMPLE-LONG/boundary/boundary.geojson
data/campa_sites/DEV-EXAMPLE-LONG/.geocam_fixture
geocam_cache/.gitignore                        # NEW shared preview cache (ignored)
docs/phases/screens/*.png                      # NEW 8 screenshots (both themes)
docs/phases/PHASE_3_REPORT.md                  # this report
```

---

## 8. API surface (Phase 3 additions)

All routes are under `/api/v1`. New/changed Phase 3 routes:

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/campa/sites/{site_id}/thumbnail` | PNG thumbnail (real date) |
| `GET` | `/campa/sites/{site_id}/thumbnail/meta` | Thumbnail provenance/status |
| `GET` | `/runs/{run_id}/verdict` | Verdict passthrough for the workspace |
| `GET` | `/runs/{run_id}/artifacts` | Run-scoped artifact index (outputs + inputs) |
| `GET` | `/runs/{run_id}/artifacts/{artifact_id}` | Run-scoped artifact bytes |
| `GET` | `/artifacts/{artifact_id}` | **410** — legacy, points at run-scoped URL |
| `GET` | `/runs/{run_id}/layers` | Layer groups (input/output) + dates |
| `GET` | `/runs/{run_id}/previews/{preview_id}.png` | Rendered preview PNG |
| `POST` | `/runs/{run_id}/previews/rebuild` | Rebuild previews for a run |
| `GET` | `/runs/{run_id}/timeseries` | Series from the pipeline CSV |
| `GET` | `/runs/{run_id}/candidates` | `changes.geojson` (EPSG:4326) |
| `GET` | `/runs/{run_id}/charts` | Pipeline PNG chart index |
| `GET` | `/runs/{run_id}/charts/{chart_id}.png` | Pipeline PNG chart bytes |
| `GET` | `/runs/{run_id}/layers/{artifact_id}/sample?lon=&lat=` | Point sample |

Artifact ids are `sha256(run_id + "\n" + relative_path)[:16]`; every artifact
route is run-scoped. CORS allows `GET, POST, OPTIONS, DELETE`.

---

## 9. Verification results

All commands were run from the repository root unless a working directory is
noted. The pipeline interpreter is
`C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe`.

### 9.1 Protected pipeline — start of phase

```powershell
conda run -n geospectra-app python -m pytest tests/ -q
```

```
578 passed, 147 warnings, 11 subtests passed in 186.39s
```

### 9.2 Protected pipeline — end of phase

```powershell
conda run -n geospectra-app python -m pytest tests/ -q
```

```
578 passed, 147 warnings, 11 subtests passed in 207.48s
```

The after result matches the before result: **578 passed / 11 subtests**. The
only later change was a frontend TypeScript type declaration (not a pipeline
file), so it cannot affect this result; the guard is re-run below.

### 9.3 Backend fast tests

```powershell
backend\.venv\Scripts\python.exe -m pytest backend/tests -q -m "not slow"
```

```
67 passed, 1 deselected, 14 warnings in 13.55s
```

Warnings are Starlette/httpx deprecations and rasterio's `Affine` matmul
`PendingDeprecationWarning`; none originate in GeoCAM logic.

### 9.4 Backend slow integration test

```powershell
$env:GEOCAM_PIPELINE_PYTHON = "C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe"
backend\.venv\Scripts\python.exe -m pytest backend/tests -q -m slow
```

```
1 passed, 67 deselected, 95 warnings in 59.68s
```

This runs the **real** pipeline through the API and asserts stage completion
(including `build_previews`), the source-cache check, bundle verification, and
the verdict.

### 9.5 Frontend tests

```powershell
cd frontend
npm run test
```

```
 Test Files  11 passed (11)
      Tests  40 passed (40)
   Duration  7.02s
```

### 9.6 Frontend production build (after code-splitting)

```powershell
cd frontend
npm run build
```

```
✓ 951 modules transformed.
dist/assets/index-1UCnRFdR.js        443.03 kB │ gzip: 141.00 kB
dist/assets/maplibre-Cz3JqRSw.js     801.64 kB │ gzip: 217.60 kB
dist/assets/visx-Do0uloGI.js          78.73 kB │ gzip:  27.63 kB
dist/assets/Workspace-Ct_YOoeF.js     36.72 kB │ gzip:  11.17 kB
dist/assets/SiteMap-QVWR_kZp.js        3.68 kB │ gzip:   1.59 kB
dist/assets/index-B9EmUu_s.css        43.86 kB │ gzip:   7.14 kB
dist/assets/Workspace-RhhcXjJl.css    10.70 kB │ gzip:   2.53 kB
dist/assets/maplibre-gl-CuCRB34y.css  65.48 kB │ gzip:   9.22 kB
✓ built in 7.14s
```

MapLibre is isolated in its own lazy vendor chunk and the workspace route is a
separate chunk, so the app shell (`443 kB`, `gzip 141 kB`) is below the 500 kB
threshold; `chunkSizeWarningLimit` is set to 900 to keep the MapLibre vendor
chunk from raising a false warning. **No >500 kB warning.**

### 9.7 Guard

```powershell
backend\.venv\Scripts\python.exe scripts\geocam\check_pipeline_untouched.py
```

```
PASS: protected pipeline is untouched.
  HEAD: 58a9d035d3883f1511c7757080d1af5929df1d48
  tracked files verified: 136
```

### 9.8 Catalogue reproducer

```powershell
backend\.venv\Scripts\python.exe scripts\geocam\build_catalogue.py --plot-dir data/audit/example --analysis 9afb527323e3c52e
backend\.venv\Scripts\python.exe scripts\geocam\build_catalogue.py --plot-dir data/audit/example_long --analysis 5981e1752bbcca3c
```

Both commands emit the full JSON catalogue (artifact kinds, raster/CSV/GeoJSON
metadata, and `cache_raster_count` of 84 and 379 respectively) and recompute no
pipeline value.

---

## 10. Artifact catalogue summary + not-produced list

Fresh Phase 3 runs (both `needs_field_verification`):

| Site | Run id | Bundle id | Verdict | Outputs | Input rasters | Failed gates |
|------|--------|-----------|---------|---------|---------------|--------------|
| `DEV-EXAMPLE` | `01M9BM4P0MJKCNCESMF86ZM08B` | `ef3a0c8d2868b1b4` | `needs_field_verification` (confidence `not_applicable`) | 54 | 84 | `["only 1 complete post-planting season(s); at least 2 are required"]` |
| `DEV-EXAMPLE-LONG` | `01M9BKWP36WW00N2QCY2K0C2TN` | `5b5611bc89bbaeca` | `needs_field_verification` (confidence `not_applicable`) | 59 | 379 | `[]` (sufficiency passed; default path null result) |

Observations that shape the UI:

- All rasters share the grid **EPSG:32643 / 10 m / 461 × 461**; the plot is a
  20 × 20 px subset.
- Charts are content-addressed and deduplicated by `sha256` (Phase 1 finding
  unchanged); they are never presented as independent evidence.
- Missing periods appear as blank CSV fields; the UI draws a **true gap**.

### Not produced (per dev site, never faked)

| Blueprint element | DEV-EXAMPLE | DEV-EXAMPLE-LONG | Reason |
|-------------------|-------------|------------------|--------|
| NDVI difference / change raster | **NOT PRODUCED** | **NOT PRODUCED** | The pipeline writes a categorical `change_class.tif`, not a zero-centred difference raster |
| Standalone cloud / valid-observation mask | partial | partial | Only per-scene `valid_fraction` and the `n_obs` band exist |
| Official plantation date marker | **NOT PRODUCED** | **NOT PRODUCED** | `null` in both site records |
| Administrative progress | **NOT PRODUCED** | **NOT PRODUCED** | `null` in both site records |
| Candidate change polygons | empty | empty | No qualifying persistent change → "No change detected by the configured method" |
| Per-polygon attributes | **NOT PRODUCED** | **NOT PRODUCED** | No polygons |
| DiD estimate in the UI | hidden (gate failed) | hidden (gate failed) | The failing gate and reason are shown instead |

All of these render as an explicit **unavailable** state.

---

## 11. Verdict mapping — PROPOSED (awaiting approval)

`docs/phases/VERDICT_MAPPING.md` and `frontend/src/copy/verdictMapping.ts` are
marked **PROPOSED — awaiting approval**. No final decision should be read from
the implementation.

The pipeline code `needs_field_verification` is overloaded, so the mapping is
reason-aware (first match wins):

1. `on_track` → **Positive evidence**
2. `likely_non_compliant` → **Review required** (field-review priority, never a
   legal conclusion)
3. `needs_field_verification`:
   - `data_sufficiency.passed == false`, or an evidence-sufficiency reason →
     **Insufficient evidence**
   - a decline/disturbance reason → **Review required**
   - a "no qualifying change" reason → **No clear change detected**
   - otherwise → **Insufficient evidence** (and log a warning)
4. Unknown code → **Insufficient evidence** (never a guess)

Real-run worked examples:

| Pipeline code | Reason | Mapped state |
|---------------|--------|--------------|
| `needs_field_verification` | `only 1 complete post-planting season(s); at least 2 are required` (DEV-EXAMPLE) | **Insufficient evidence** |
| `needs_field_verification` | `latest DiD 0.0325 is not above placebo p95 0.0732` (DEV-EXAMPLE-LONG) | **No clear change detected** |

Raw codes/headlines appear only in the technical drawer; gate reasons pass the
banned-word sanitiser; `confidence == null` displays as
**"Confidence not applicable for this result"**.

---

## 12. Screenshots (both themes)

Captured under `docs/phases/screens/` and reviewed for correct rendering.

| Screenshot | View | Theme |
|------------|------|-------|
| `overview-field.png` | Overview | Field (light) |
| `sites-field.png` | CAMPA sites | Field (light) |
| `site-DEV-EXAMPLE-field.png` | Site profile | Field (light) |
| `site-DEV-EXAMPLE-LONG-field.png` | Site profile | Field (light) |
| `workspace-DEV-EXAMPLE-field.png` | Run workspace | Field (light) |
| `workspace-DEV-EXAMPLE-canopy.png` | Run workspace | Canopy (dark) |
| `workspace-DEV-EXAMPLE-LONG-field.png` | Run workspace | Field (light) |
| `workspace-DEV-EXAMPLE-LONG-canopy.png` | Run workspace | Canopy (dark) |

![Overview (Field)](screens/overview-field.png)
![Run workspace (Field)](screens/workspace-DEV-EXAMPLE-field.png)
![Run workspace (Canopy)](screens/workspace-DEV-EXAMPLE-canopy.png)

---

## 13. How to test Phase 3 yourself

### PowerShell

```powershell
# 1. Setup (once)
python -m venv backend/.venv
backend\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
cd frontend; npm install; cd ..

# 2. Set the pipeline interpreter (once)
$env:GEOCAM_PIPELINE_PYTHON = "C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe"

# 3. Guard
backend\.venv\Scripts\python.exe scripts/geocam/check_pipeline_untouched.py

# 4. Start API + web together (real data)
backend\.venv\Scripts\python.exe scripts/geocam/tasks.py dev
#    (fixture registry instead: scripts\geocam\tasks.py dev --fixtures)

# 5. Suites
backend\.venv\Scripts\python.exe -m pytest backend/tests -q -m "not slow"
backend\.venv\Scripts\python.exe -m pytest backend/tests -q -m slow
cd frontend; npm run test; npm run build; cd ..
conda run -n geospectra-app python -m pytest tests/ -q
```

### cmd

```bat
REM 1. Setup (once)
python -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
cd frontend && npm install && cd ..

REM 2. Set the pipeline interpreter (once, this window)
set GEOCAM_PIPELINE_PYTHON=C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe

REM 3. Guard
backend\.venv\Scripts\python.exe scripts\geocam\check_pipeline_untouched.py

REM 4. Start API + web together (real data)
backend\.venv\Scripts\python.exe scripts\geocam\tasks.py dev
REM    (fixture registry instead: scripts\geocam\tasks.py dev --fixtures)

REM 5. Suites
backend\.venv\Scripts\python.exe -m pytest backend\tests -q -m "not slow"
backend\.venv\Scripts\python.exe -m pytest backend\tests -q -m slow
cd frontend && npm run test && npm run build && cd ..
conda run -n geospectra-app python -m pytest tests\ -q
```

Expected: guard **PASS**; frontend shell at `http://localhost:5173` (API
proxied to `http://127.0.0.1:8000`); backend fast **67 passed**, slow
**1 passed**, frontend **40 passed**, build success, pipeline **578 passed**.

### Walkthrough in the UI

1. Open `http://localhost:5173`. The **DEVELOPMENT FIXTURE DATA** banner appears
   for the dev sites.
2. Open `/sites/DEV-EXAMPLE` → **Run analysis**, or use an existing run and open
   `/sites/DEV-EXAMPLE/runs/01M9BM4P0MJKCNCESMF86ZM08B`.
3. In the workspace: toggle input/output layers and dates; drag the
   before/after swipe; check the trajectory gaps (2022 missing in DEV-EXAMPLE);
   confirm candidate polygons show "No change detected by the configured
   method"; open the **technical details** drawer to see the raw pipeline code.
4. Confirm the assessment shows **Insufficient evidence** (DEV-EXAMPLE) and
   **No clear change detected** (DEV-EXAMPLE-LONG), with the administrative
   track reading "Not available in source record".
5. Toggle **Field/Canopy** and **Reduce effects**; reload to confirm the theme
   persists.

---

## 14. Design notes and edge cases

- **No computation in the API/UI.** Rendering is band maths on pipeline pixels;
  everything numeric is read from pipeline files.
- **Per-site stretch** is computed once from the source cache and reused across
  dates and runs; the stored file records the source hashes.
- **Preview failure is a warning.** `build_previews` never fails a run; a
  completed run stays completed and the workspace shows the unavailable state.
- **Content-addressed charts** are deduplicated by `sha256`; duplicates are not
  shown as separate evidence.
- **True gaps.** The trajectory skips missing seasons; nothing is interpolated.
- **Run-scoped everything.** Artifact and preview routes are keyed on `run_id`;
  bundle/report work keys on `(run_id, bundle_id)`, never `latest`.
- **Legacy route removed safely.** `/artifacts/{id}` returns **410** with the
  run-scoped URL so old bookmarks cannot cross runs.
- **Location independence.** Settings resolve from `__file__`; `.env` only fills
  unset keys, so an explicit environment always wins.

---

## 15. Risks for Phase 4

1. **Report generation from the UI.** Reports overwrite `reports/<bundle_id>/`;
   Phase 4 must key on `(run_id, bundle_id)` and never regenerate `--bundle
   latest`. HTML/PDF rendering must remain presentation-only.
2. **Provenance screen.** `provenance.json` already carries per-file SHA-256,
   config/cache/boundary hashes and `code_commit`/`code_dirty`; a provenance
   screen must display these verbatim and must not imply certification.
3. **Replay.** Deterministic replay needs pinned interpreter version, config
   hash, cache key and commit; the current environment records interpreter
   version at startup but not per run. Add per-run environment capture.
4. **Offline hardening.** With no network, the pipeline cannot fetch CHIRPS /
   Hansen / new scenes; the UI must degrade to the prepared cache and label
   external references (WorldCover, Hansen) as external, never as model output.
5. **Chart duplication.** Repeated identical charts remain byte-identical; keep
   deduplicating and avoid presenting them as independent evidence.
6. **Log volume / single worker.** One run at a time by design; long
   acquisitions will need a bounded pool and a virtualised console.
7. **Input-raster volume.** DEV-EXAMPLE-LONG indexes 379 input rasters; the
   layer panel must stay performant (thumbnails/lazy preview PNGs, not full
   rasters).
8. **`data/**` is gitignored.** The `DEV-EXAMPLE` / `DEV-EXAMPLE-LONG` fixtures
   live on disk but are not committed; document the copy step or add a tracked
   fixture if a clone must reproduce the demo.
9. **Verdict mapping approval.** Until `VERDICT_MAPPING.md` is approved, the UI
   surfaces a proposed mapping; do not treat it as a final decision.

---

## 16. Deliverable stop point

Phase 3 is complete. The following were intentionally **not** implemented:

- Report generation/download from the UI.
- A provenance / data-inventory screen.
- Run replay.
- Offline hardening and per-run environment capture.
- Multi-worker execution.

The protected pipeline remains untouched; any change to it is proposed, not
applied, in `docs/phases/PROPOSED_CHANGES.md`.
