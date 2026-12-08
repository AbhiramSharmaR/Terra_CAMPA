# GeoCAM — Phase 2 Report

**Project:** GeoCAM (CAMPA site monitoring · a GeoSpectra application)
**Repository:** Terra_CAMPA (`TerraMind-Sentinel2`)
**Phase:** 2 — live pipeline runs, per-run workspaces, job runner, artifact
index, run-analysis/live/detail screens, cross-platform task runner
**Status:** complete. Phase 2 stops here; no previews, maps of outputs, charts,
reports, provenance screens or replay were implemented.

---

## 1. Executive summary

Phase 2 adds a run-scoped job runner around the **unmodified** protected audit
pipeline and a frontend that starts a run, streams the real log, follows the
observable stages and inspects the resulting artifacts.

- **Isolation first.** Each run is a ULID directory under `runs/<run_id>/`
  containing `request.json`, a real copy of the site source under
  `workspace/`, streamed `logs/stdout.log` / `logs/stderr.log`, an atomically
  rewritten `job.json` and an `artifact_index.json`. The source cache under
  `data/audit` is fingerprinted before and after every run and the run fails
  loudly if it changed.
- **One worker, one subprocess per step.** A single daemon worker thread pulls
  run IDs off a queue and executes each configured pipeline step with
  `-u`, `PYTHONUNBUFFERED=1` and `PYTHONIOENCODING=utf-8` through
  `GEOCAM_PIPELINE_PYTHON`, the *existing* CLI only. Cancellation kills the
  process tree via psutil (children first). Startup marks orphaned runs
  `interrupted`.
- **Truthful stages.** A tested stdout adapter parses the stable pipeline
  markers (`Grid consistency:`, `Analysis complete:`, `Verdict:`/`Bundle:`,
  `PASS:`). `CHART_FAILED` is a warning, never a failure. The stage rail is
  driven only by API state.
- **New API surface.** Run creation/list, job status, offset log streaming,
  cancel, run summary passthrough, artifact list and artifact download (with
  path-traversal rejection) under `/api/v1`.
- **Frontend.** `/sites/:siteId/run`, `/runs/:runId/live` and
  `/sites/:siteId/runs/:runId` plus a `/run-analysis` chooser. The live console
  renders real subprocess output over a `FaultyTerminal` background with a
  static fallback when effects are reduced or WebGL2 is unavailable.
- **Cross-platform tasks.** `scripts/geocam/tasks.py` (standard library only)
  mirrors `setup`, `api`, `api-fixtures`, `dev`, `web`, `types`, `test` and
  `guard` without requiring GNU make.

The protected pipeline is byte-for-byte untouched, the guard passes, and the
pipeline test suite still reports **578 passed / 11 subtests passed**.

---

## 2. Protection and isolation

| Item | Value |
|------|-------|
| Baseline HEAD | `58a9d035d3883f1511c7757080d1af5929df1d48` |
| Tracked files verified | 136 |
| Guard script | `scripts/geocam/check_pipeline_untouched.py` |
| Source cache | `data/audit/example/cache/5e62bd9684316b7f` |
| Source cache fingerprint | `ee643a4bab64ff2ece9b45695028222ad041f3ccbdb006895d266109ec6452f5` |

The source cache fingerprint was captured before Phase 2 work and again after
the DEV-EXAMPLE reference run: **unchanged**. The runner additionally records
`source_cache_before`, `source_cache_after` and `source_cache_unchanged` in
`job.json`; a changed source cache forces the run to `failed` with
`source cache changed during the run; refusing to trust outputs`.

### 2.1 Why nothing can leak into `data/audit`

The pipeline writes under `out_root/<plot_id>/`. The workspace rewrite sets:

- `plot.json` `plot_id` → `workspace` (the workspace directory name);
- `plot.json` `boundary.path` → the workspace `boundary.geojson`;

and every `build_series`/`run_audit` step passes
`--out-root <runs>/<run_id>`. Therefore `out_root/plot_id` resolves to
`runs/<run_id>/workspace`, never `data/audit/<plot_id>`. The source tree is
only ever read.

---

## 3. Files built

### 3.1 Backend (`backend/`)

```
backend/.env.example
backend/requirements.txt                      # + psutil
backend/geocam_api/main.py                    # Phase 2 routes + lifespan
backend/geocam_api/models.py                  # PipelineSummary/StepInfo
backend/geocam_api/sites/registry.py          # pipeline readiness + site_dir()
backend/geocam_api/jobs/__init__.py
backend/geocam_api/jobs/ulid.py               # 26-char Crockford ULID
backend/geocam_api/jobs/models.py             # Job/Run/Artifact/API contracts
backend/geocam_api/jobs/store.py              # per-run store + recovery
backend/geocam_api/jobs/workspace.py          # real copy + plot rewrite + fingerprint
backend/geocam_api/jobs/pipeline_config.py    # pipeline block + command building
backend/geocam_api/jobs/stage_adapter.py      # tested stdout marker adapter
backend/geocam_api/jobs/runner.py             # single worker + subprocess + cancel
backend/geocam_api/jobs/artifact_index.py     # SHA-256 artifact index
backend/tests/conftest.py                     # slow marker + fixtures
backend/tests/fake_step.py                    # fast runner test double
backend/tests/test_stage_adapter.py
backend/tests/test_pipeline_config.py
backend/tests/test_workspace.py
backend/tests/test_run_store.py
backend/tests/test_run_api.py
backend/tests/test_runner.py
backend/tests/test_run_integration_slow.py
backend/tests/fixtures/run_source/...
backend/tests/fixtures/run_sites/RUN-TEST/...
```

### 3.2 Frontend (`frontend/`)

```
frontend/openapi.json                          # regenerated (11 paths)
frontend/src/api/schema.ts                     # regenerated types
frontend/src/api/types.ts                      # run/job/artifact exports
frontend/src/hooks/useCampa.ts                 # run hooks + log polling
frontend/src/App.tsx                           # new routes
frontend/src/copy/ui.ts                        # run copy + status labels
frontend/src/lib/format.ts                     # formatDateTime
frontend/src/components/run/StageRail.tsx
frontend/src/components/run/RunTerminal.tsx
frontend/src/pages/RunAnalysis.tsx             # /sites/:siteId/run
frontend/src/pages/LiveRun.tsx                 # /runs/:runId/live
frontend/src/pages/RunDetail.tsx               # /sites/:siteId/runs/:runId
frontend/src/pages/RunAnalysisIndex.tsx        # /run-analysis
frontend/src/pages/Overview.tsx                # real recent runs
frontend/src/pages/Sites.tsx                   # run action
frontend/src/pages/SiteProfile.tsx             # run action + runs table
frontend/src/styles/pages.css                  # run/console/stage styles
frontend/src/test/runConsole.test.tsx
```

### 3.3 Tasks, docs, registry, runs

```
scripts/geocam/tasks.py
Makefile.geocam                                # + dev, test-slow
data/campa_sites/DEV-EXAMPLE/site.json
data/campa_sites/DEV-EXAMPLE/cache_manifest.json
data/campa_sites/DEV-EXAMPLE/config.yaml       # pipeline block
data/campa_sites/DEV-EXAMPLE/boundary/boundary.geojson
data/campa_sites/DEV-EXAMPLE/.geocam_fixture
data/campa_sites/README.md                     # updated for Phase 2
runs/.gitignore                                # "*" (runtime artifacts ignored)
docs/phases/PHASE_2_REPORT.md
```

The repository `.gitignore` ignores `data/**` (its generated-data policy), so
the DEV-EXAMPLE registry files live on disk and are not committed; the guard's
allow-list still lists `data/campa_sites/` for any tracked additions.

---

## 4. API surface

All routes are under `/api/v1`; CORS now allows `GET`, `POST`, `OPTIONS`,
`DELETE`.

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/campa/sites/{site_id}/runs` | Create + queue a run (201); 409 with reasons when the pipeline block is missing or cache verification fails |
| `GET` | `/campa/sites/{site_id}/runs` | List runs for a site |
| `GET` | `/runs` | List all runs (newest first) |
| `GET` | `/runs/{run_id}` | Run detail passthrough (request, job, verdict, bundle, artifacts) |
| `GET` | `/jobs/{run_id}` | Job status, steps and source-cache check |
| `GET` | `/jobs/{run_id}/log?stream=stdout&offset=N` | Offset log window |
| `POST` | `/jobs/{run_id}/cancel` | Kill the process tree and mark cancelled |
| `GET` | `/runs/{run_id}/artifacts` | Artifact index |
| `GET` | `/artifacts/{artifact_id}` | Artifact bytes; traversal rejected (404) |

Unknown sites/runs/artifacts return 404. The 409 body is
`{"message": ..., "reasons": [...]}`.

---

## 5. Verification results

All commands were run from the repository root unless a working directory is
noted.

### 5.1 Protected pipeline tests — before Phase 2 work

```powershell
conda run -n geospectra-app python -m pytest tests/ -q
```

```
578 passed, 147 warnings, 11 subtests passed in 130.56s (0:02:10)
```

### 5.2 Protected pipeline tests — after Phase 2 work

```powershell
conda run -n geospectra-app python -m pytest tests/ -q
```

```
578 passed, 147 warnings, 11 subtests passed in 138.46s (0:02:18)
```

The after result matches the before result: same 578 passed / 11 subtests.

### 5.3 Backend fast tests

```powershell
backend\.venv\Scripts\python.exe -m pytest backend/tests -q -m "not slow"
```

```
44 passed, 1 deselected, 53 warnings in 7.01s
```

The warnings are Starlette/httpx deprecations and FastAPI's `on_event`
deprecation; none originate in GeoCAM logic.

### 5.4 Backend slow integration test

```powershell
$env:GEOCAM_PIPELINE_PYTHON = "C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe"
backend\.venv\Scripts\python.exe -m pytest backend/tests -q -m slow
```

```
1 passed, 44 deselected, 9 warnings in 30.82s
```

This test runs the **real** pipeline on `data/audit/example` through the API,
copies the cache into a temp workspace, and asserts stage completion, the
source-cache check, bundle verification and the verdict.

### 5.5 Frontend tests

```powershell
cd frontend
npm run test
```

```
Test Files  7 passed (7)
     Tests  16 passed (16)
  Duration  7.97s
```

### 5.6 Frontend production build

```powershell
cd frontend
npm run build
```

```
✓ built in 5.60s
(!) Some chunks are larger than 500 kB after minification.
```

The warning is the pre-existing MapLibre bundle size, unchanged in kind from
Phase 1.

### 5.7 Guard — before and after

Both before Phase 2 work and after the final changes:

```powershell
backend\.venv\Scripts\python.exe scripts\geocam\check_pipeline_untouched.py
```

```
PASS: protected pipeline is untouched.
  HEAD: 58a9d035d3883f1511c7757080d1af5929df1d48
  tracked files verified: 136
```

`git status --porcelain` lists only the allowed untracked prefixes
(`Makefile.geocam`, `backend/`, `docs/phases/`, `frontend/`, `scripts/`);
`runs/` is hidden by its own `.gitignore` (`*`).

---

## 6. Real DEV-EXAMPLE run (observed)

Started from the API against the `DEV-EXAMPLE` fixture, which points at
`data/audit/example`. The pipeline ran as four subprocesses.

| Step | Stage | Exit | Duration |
|------|-------|------|----------|
| 1 | `inspect_cache` | 0 | 1.741 s |
| 2 | `build_series --phase 4` | 0 | 24.211 s |
| 3 | `run_audit` | 0 | 1.334 s |
| 4 | `verify_bundle` | 0 | 0.543 s |

Total wall time: **28.90 s**. Run id `01M9BG9NYKQVFAN9DA1JHCD03Z`,
bundle `76b8eb8d74fc9d45`. Artifact download returned HTTP 200 (24,698 bytes).

Observed stdout (abridged, verbatim):

```
Cache key: 5e62bd9684316b7f113568b457e59950e965a1c9bd4ac094a92cba32cd1aab0f
Window: 2022-01-01 to 2023-04-30
Grid consistency: all cached rasters share the manifest grid.
Analysis complete: ...\runs\<run_id>\workspace\analysis\9afb527323e3c52e
Analysis is up to date: ...\runs\<run_id>\workspace\analysis\9afb527323e3c52e
Verdict: needs_field_verification
  confidence: not applicable (not_applicable)
  headline: Field inspection required: only 1 complete post-planting season(s); at least 2 are required.
Bundle: ...\runs\<run_id>\workspace\bundles\76b8eb8d74fc9d45
PASS: bundle 76b8eb8d74fc9d45 is consistent.
```

Result:

- verdict `needs_field_verification`, confidence `null` (`not_applicable`);
- bundle verified (`PASS`);
- `source_cache_unchanged: true`;
- 54 indexed artifacts (analysis and bundle outputs; the copied cache is
  intentionally **not** indexed).

### 6.1 Observed stages ↔ blueprint mapping

The four observable stages map truthfully to the blueprint sequence; no
percentage progress is invented.

| Observable stage | Blueprint stages it covers |
|------------------|----------------------------|
| `inspect_cache` | Verify cached source coverage |
| `build_series --phase 4` | Build seasonal series · Calculate vegetation indicators · Compare control · Spatial change analysis · Generate charts |
| `run_audit` | Evaluate evidence gates · Build provenance bundle |
| `verify_bundle` | Verify bundle |

Site/boundary validation happens inside the pipeline entry points
(`ingest_boundary`) before the first analysis step; it is not a separate
observable subprocess. `generate charts` is grouped with `build_series`
because charts are produced by the analysis child processes; `CHART_FAILED`
is recorded as a warning and does not fail the step.

### 6.2 Stage adapter truthfulness

- `Verdict:` alone does **not** mark completion; `Bundle:` (or exit 0 with the
  bundle marker) does.
- `Analysis is up to date:` is treated as completion for `build_series`.
- `CHART_FAILED` sets a warning flag but `exit_code == 0` still completes the
  step (covered by `test_chart_failed_is_a_warning_not_a_failure`).
- The bundle id is taken from the directory name of the `Bundle:` path, so
  `verify_bundle` receives an explicit id, never `latest`.

---

## 7. Manual PowerShell walkthrough

### 7.1 Setup

```powershell
# From the repository root
python -m venv backend/.venv
backend\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
cd frontend
npm install
cd ..
```

Or: `python scripts/geocam/tasks.py setup`.

### 7.2 Set the pipeline interpreter (required for real runs)

```powershell
$env:GEOCAM_PIPELINE_PYTHON = "C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe"
```

`backend\.env.example` documents this. The backend virtualenv does not contain
the pipeline dependencies; do not point this at `backend/.venv`.

### 7.3 Guard

```powershell
backend\.venv\Scripts\python.exe scripts/geocam/check_pipeline_untouched.py
```

Expected: `PASS: protected pipeline is untouched.`

### 7.4 Start API + web

```powershell
# Terminal 1
backend\.venv\Scripts\python.exe backend/scripts/run_api.py --host 127.0.0.1 --port 8000

# Terminal 2
cd frontend
npm run dev
```

Or both at once: `python scripts/geocam/tasks.py dev` (fixture API + Vite).

Open `http://localhost:5173`. The **DEVELOPMENT FIXTURE DATA** banner is shown
because `DEV-EXAMPLE` is a fixture.

### 7.5 Run the pipeline from the UI

1. Open `/sites/DEV-EXAMPLE` and click **Run analysis** (or open
   `/sites/DEV-EXAMPLE/run`).
2. The cache panel shows the source directory, plot id and expected cache key.
   The stage preview lists the four observable stages and their blueprint
   mapping.
3. Click **Start analysis**. The app creates the run and navigates to
   `/runs/<run_id>/live`.
4. Watch the stage rail advance and the console stream real stdout. Toggle
   `stdout`/`stderr`; toggle **Reduce effects** to confirm the static console
   fallback. The console pauses when the run finishes.
5. Open **run detail** to see the verdict, stage timeline, bundle id and
   verification, the source-cache check, and the artifact table (each row
   links to the artifact endpoint).
6. Overview's **Recent runs** table and the site profile's runs table now show
   the run; both link to the detail page.

### 7.6 Try the refusal path

Open `/sites/FIXTURE-SITE-1/run` (the pure-interface fixture has no pipeline
block). The page shows the blocked reasons, and
`POST /api/v1/campa/sites/FIXTURE-SITE-1/runs` returns **409** with
`reasons: ["pipeline block is missing or invalid: config.yaml has no pipeline block"]`.

### 7.7 Re-run the suites

```powershell
# Pipeline (unchanged baseline)
conda run -n geospectra-app python -m pytest tests/ -q

# Backend fast
backend\.venv\Scripts\python.exe -m pytest backend/tests -q -m "not slow"

# Backend slow (real pipeline)
$env:GEOCAM_PIPELINE_PYTHON = "C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe"
backend\.venv\Scripts\python.exe -m pytest backend/tests -q -m slow

# Frontend
cd frontend
npm run test
npm run build
cd ..

# Guard
backend\.venv\Scripts\python.exe scripts/geocam/check_pipeline_untouched.py
```

Expected: 578 passed / 11 subtests (pipeline), 44 passed (backend fast),
1 passed (backend slow), 16 passed (frontend), build success, guard PASS.

---

## 8. Design notes and edge cases

- **ULID run ids** are 26-character Crockford base-32 (48-bit millisecond
  timestamp + 80 random bits), lexicographically sortable and path-safe.
- **Atomic state.** `request.json`, `job.json` and `artifact_index.json` are
  written to a temp sibling and `os.replace`d, so a crash never leaves a
  half-written state file. On Windows, `os.replace` can transiently fail with
  `PermissionError` while the API reads the same file; the store retries with a
  short backoff (and the reader retries too), so the last write always wins.
- **Live logs** are appended line-by-line as the reader threads drain stdout
  and stderr; the log endpoint returns an offset window so the frontend polls
  without re-reading the whole file.
- **Cancellation** marks the run `cancelled` after the current step returns and
  kills the process tree (children first via psutil, then the parent).
- **Timeouts** are per step (`GEOCAM_STEP_TIMEOUT_S`, default 900 s) and mark
  the step `failed` with a timeout error.
- **Startup recovery** flips any `running`/`pending` run to `interrupted` with
  a clear error so a crashed worker cannot leave a job stuck.
- **Failure is still inspectable.** The artifact index is rebuilt in a
  `finally` block, so artifacts from completed steps are available even when a
  later step fails.
- **Terminal status is written only after the source-cache check**, so callers
  never observe `completed` with an unknown cache result.

---

## 9. Risks and open questions for Phase 3

1. **Bundle id is content-addressed, not run-addressed.** Two identical runs
   can produce the same bundle id inside different workspaces. Reports must key
   on `(run_id, bundle_id)`, not `bundle_id` alone, and must never use
   `--bundle latest`.
2. **Analysis key is input-addressed.** The workspace copy yields a fresh
   `analysis/9afb527323e3c52e` per run, but identical inputs still share the key
   across runs. Phase 3 must keep report generation inside the run workspace.
3. **Chart PNGs remain content-addressed.** The repeated-PNG behaviour found in
   Phase 1 is unchanged. Do not present identical charts as independent
   evidence.
4. **Log volume.** A real run currently emits ~27 stdout lines; long
   acquisitions or verbose chart workers could produce far more. The log
   endpoint caps windows at 10,000 lines, but a production UI should page or
   virtualise.
5. **Single worker.** One run executes at a time by design. Phase 3 should
   decide whether to add a bounded pool; the store and runner are already
   isolated per run.
6. **`data/**` is gitignored.** The DEV-EXAMPLE fixture is present on disk but
   not committed. If the demo must be reproducible from a clone, either add a
   tracked fixture under an allowed prefix or document the copy step.
7. **Frontend bundle size.** MapLibre keeps the bundle above 500 kB; adding
   charts/reports in Phase 3 should code-split the heavy routes.
8. **Pipeline environment drift.** `GEOCAM_PIPELINE_PYTHON` must point at an
   environment with the pipeline dependencies. Record its version alongside
   the run for reproducibility.

---

## 10. Deliverable stop point

Phase 2 is complete. The following were intentionally **not** implemented:

- Raster previews, before/after swipes, layer rendering or maps of outputs.
- NDVI/inference/change charts in the frontend.
- PDF report generation from the UI.
- Provenance, data-inventory or replay screens.
- Run-suite or acquisition orchestration (beyond the prepared-cache pipeline).
- Multi-worker execution.

The protected pipeline remains untouched; any change to it is proposed, not
applied, in `docs/phases/PROPOSED_CHANGES.md`.