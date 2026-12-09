# Phase 4 Report — Housekeeping, onboarding, reports, provenance and demo hardening

Phase 4 is the final build phase. It adds the guard, the approved verdict
mapping, environment capture, real-site onboarding, reports, provenance and
replay, the Reports / Data & Provenance / Preflight screens, and the offline
demo-hardening commands.

The product rule holds throughout: **the API, the report composer and the
frontend never compute a scientific number.** Every value, map, chart and
verdict comes from the run's own artifacts.

---

## 1. Rules honoured (RULE ZERO)

- No protected or pipeline file was modified, moved or deleted.
- `docs/phases/PROPOSED_CHANGES.md` was **not** applied.
- Every new or edited file lives under an allowed prefix (`backend/`,
  `frontend/`, `scripts/geocam/`, `docs/phases/`, `data/campa_sites/`, `runs/`,
  `geocam_cache/`, `Makefile.geocam`).
- The guard was run at the start and at the end of the phase and passed both
  times (see §4).

> Note: the user committed an intermediate snapshot of the Phase 1–3 work as
> `5edc990 frontend phae 1,2,3`; the Phase 4 work below is uncommitted on top of
> it. The guard's baseline (`58a9d03`) is a strict ancestor of `HEAD`, and the
> baseline→HEAD diff touches only allowed paths.

---

## 2. What was delivered

### A. Housekeeping

**A1 — Guard ancestry and allowed paths.** `scripts/geocam/check_pipeline_untouched.py`
now:

1. requires the baseline commit to be an ancestor of `HEAD`
   (`git merge-base --is-ancestor`);
2. lists `git diff --name-only <baseline>..HEAD` and fails on any path outside
   the allow-list (extended with `geocam_cache/` and `runs/`);
3. re-computes the SHA-256 of every protected pipeline file against the
   baseline manifest;
4. checks the working tree for modified protected files (untracked files are
   ignored).

`backend/tests/test_guard.py` covers: ancestor + allowed additions → pass,
a commit touching a protected file → fail, and a non-descendant `HEAD` → fail.

**A2 — Approved verdict mapping.** The two approved amendments are implemented:

- a field-verification line independent of the mapped state
  (`Field verification recommended by the pipeline` / `Field review prioritised`);
- structured signal matching first, with anchored text templates only as a
  fallback. `docs/phases/VERDICT_MAPPING.md` and
  `frontend/src/copy/verdictMapping.ts` carry an **APPROVED 2026-12-09** header.
  Tests are pinned to the two real verdict JSONs
  (`DEV-EXAMPLE` → `insufficient`, `DEV-EXAMPLE-LONG` → `no_clear_change`).

**A3 — Environment capture.** Each run's `request.json` now records the pipeline
interpreter path and version, an environment fingerprint (computed once per API
process and cached), the repository `HEAD` and a protected-clean flag, the
config hash, the cache key and the GeoCAM API version.

### B. Real-site onboarding

`python -m geocam_api.onboard init|finalize` (blueprint 3.3):

- accepts a KML/KMZ (or GeoJSON) boundary plus `record.json`, or prompts for
  every field;
- **refuses** a colliding `site_id` (site folder or plot folder already exists);
- copies the boundary **unchanged** and records its SHA-256;
- validates the geometry, computes the projected area and compares it with the
  reported area;
- writes `site.json`, a draft `config.yaml` and a draft `plot.json`;
- **prints, never runs,** the pipeline prepare commands (they target the new
  plot folder `data/audit/campa_{site_id}/` and use the record's dates);
- `finalize` runs the pipeline's own `inspect_cache`, writes
  `cache_manifest.json`, fills the config's pipeline block and prints a
  readiness grade **A / B / C** with what is missing;
- never touches existing plot folders.

`data/campa_sites/ONBOARDING.md` is the plain-language Windows guide, including a
`record.json` template. Because `data/` is git-ignored, a tracked mirror lives at
`docs/phases/ONBOARDING.md`.

`GET /campa/sites/register.csv` lists every non-fixture site with an explicit
`Not available in source record` marker for missing fields (no blanks).

### C. Reports

- `POST /runs/{run_id}/reports/pipeline` runs the pipeline's own `make_report`
  and `verify_report` inside the run workspace with an **explicit bundle id**
  (never `latest`), writing to
  `runs/{run_id}/workspace/reports/{bundle_id}/`. Reports are keyed on
  `(run_id, bundle_id)`; the pipeline interpreter is used because it has
  `reportlab`.
- `POST /runs/{run_id}/reports/assessment` composes the multi-page **GeoCAM
  Monitoring Assessment** (12 sections per blueprint 8) from Jinja2 HTML +
  print CSS and renders it with Playwright Chromium. If Chromium is missing it
  writes the HTML and returns a clear reason. The PDF is written to
  `runs/{run_id}/reports/geocam_assessment.pdf` with its SHA-256 in the artifact
  index. Editorial style: warm white, deep-green titles, sage panels, amber only
  for review; every page carries the run id, page number and
  “Monitoring assessment — not an official CAMPA audit or certificate”.
- `POST /reports/consolidated` compares one run per site with a comparison
  table, locator maps and cross-site limitations; it never ranks sites and
  states when periods or methods differ.
- `GET /runs/{run_id}/reports` and
  `GET /runs/{run_id}/reports/{report_id}` list and stream the stored files.

A Python mirror of the approved mapping (`backend/geocam_api/verdict_mapping.py`)
keeps the PDF wording identical to the frontend.

### D. Provenance and replay

- `GET /runs/{run_id}/provenance` returns the hash chain
  (Boundary → Source cache → Config → Analysis → Bundle → Report(s)), the
  environment capture, the provenance JSON, the input inventory and the raster
  metadata sources.
- `POST /runs/{run_id}/provenance/verify` runs the live `verify_bundle` CLI
  (and `verify_report` when a pipeline report exists), timestamping each result.
- **Replay** (`{"mode":"replay","replay_of":"<run_id>"}`) creates a new record
  with `is_replay: true` that serves the source run's artifacts **read-only**;
  nothing is copied, the source is never written to, and replay is allowed only
  from a completed, verified run. The workspace, artifact index **and the report
  registry** (list and file download) all resolve to the source run, and report
  generation is refused with 409. All run screens and report pages show a
  persistent replay banner.

### E. Frontend

- **Reports** (`/reports`): per-site sections, report cards (type, timestamp,
  short hash with copy, verification state), a generate button with live status,
  an in-app PDF iframe with download, a consolidated builder, and a gentle
  stagger/land animation that respects Reduce effects.
- **Data & Provenance** (`/provenance`, `/runs/:runId/provenance`): the hash-chain
  hero with “Verify now” (nodes light only as real results return, a failure
  stops the chain), the environment panel, a collapsible provenance JSON, a
  virtualised input-raster list, a raster metadata table and the source
  documents. Copy: “Tamper-evident: any change to inputs or results changes
  these hashes.”
- **Preflight** (`/preflight`, linked from the top bar): live checklist for API
  version, pipeline interpreter, each site's cache (`inspect_cache`) and grade,
  disk free, Chromium, previews for the latest verified run, the last rehearsal,
  and the guard. Each item is green/amber/red with a reason and a fix command;
  the overall state is “Ready for demo” only when everything is green.
- Workspace additions: a ~600 ms scan wipe (off under Reduce effects), “Generate
  report” and “View provenance” actions, and the replay banner.
- Design QA at 1366×768 and 1920×1080 in both themes (see §4 and
  `docs/phases/screens/phase4/`).

### F. Demo hardening

- `python scripts/geocam/tasks.py rehearse` starts the API with an unreachable
  `HTTP(S)_PROXY`, runs a live run per site, builds previews, generates the
  GeoCAM and pipeline reports, verifies provenance, then drives the UI through
  Playwright with **every non-localhost request blocked and recorded**. Any
  blocked request fails the rehearsal. Results go to
  `geocam_cache/rehearsal/latest.json`.
- `python scripts/geocam/tasks.py fallback --site <SITE>` designates the newest
  completed, verified run as the replay fallback; the live-run failure screen
  offers “Open replay of verified run {id}”, clearly labelled.
- `python scripts/geocam/tasks.py demo` builds the frontend, serves it from the
  single FastAPI process at `http://127.0.0.1:8000`, opens `/preflight` and
  prints the walkthrough.

---

## 3. Files

**Added**

- `backend/geocam_api/onboard.py`, `preflight.py`, `fallback.py`, `netguard.py`
- `backend/geocam_api/report_composer/` (`compose.py`, `figures.py`, `render.py`,
  `consolidated.py`, `templates/assessment.html.j2`,
  `templates/consolidated.html.j2`)
- `backend/geocam_api/verdict_mapping.py` (Python mirror)
- `backend/tests/test_guard.py`, `test_onboard.py`, `test_verdict_mapping.py`,
  `test_report_composer.py`, `test_phase4_api.py`, `phase4_helpers.py`,
  `fixtures/verdicts/*.json`
- `frontend/src/pages/Reports.tsx`, `Provenance.tsx`, `Preflight.tsx`
- `frontend/src/components/provenance/HashChain.tsx`,
  `components/run/ReplayBanner.tsx`, `components/workspace/ScanWipe.tsx`
- `frontend/src/hooks/useManagement.ts`, `copy/phase4.ts`,
  `test/phase4.test.tsx`
- `scripts/geocam/walkthrough.py`, `scripts/geocam/screenshots.py`,
  `scripts/geocam/onboard.py` (runs the onboarding CLI from the repo root)
- `data/campa_sites/ONBOARDING.md` (working copy) and
  `docs/phases/ONBOARDING.md` (tracked mirror)
- `docs/phases/DEMO_RUNBOOK.md`, `docs/phases/screens/phase4/*.png`

**Changed**

- `backend/geocam_api/main.py`, `models.py`, `settings.py`, `reports.py`,
  `jobs/store.py`, `sites/registry.py`, `previews/candidates.py`,
  `requirements.txt`
- `frontend/src/App.tsx`, `api/workspace.ts`, `api/schema.ts`,
  `openapi.json`, `components/layout/AppShell.tsx`, `copy/index.ts`,
  `copy/ui.ts`, `copy/verdictMapping.ts`, `pages/LiveRun.tsx`,
  `pages/RunDetail.tsx`, `pages/Workspace.tsx`, `pages/Assessment.tsx`,
  `styles/pages.css`, `styles/tokens.css`
- `scripts/geocam/tasks.py`, `Makefile.geocam`

---

## 4. Verification

All commands were run from the repository root unless noted.

### Pipeline regression (start and end of phase)

```
& "C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe" -m pytest tests/ -q
```

Result (end of phase): **578 passed, 11 subtests passed** in 221.53s. The
pipeline was never modified, so this is unchanged from the Phase 3 baseline
(578 passed / 11 subtests).

### Backend

```
backend\.venv\Scripts\python.exe -m pytest backend/tests -q -m "not slow"
```

Result: **95 passed, 1 deselected**.

```
$env:GEOCAM_PIPELINE_PYTHON = "C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe"
backend\.venv\Scripts\python.exe -m pytest backend/tests -q -m slow
```

Result: **1 passed, 95 deselected** in 61.57s. This runs the real protected pipeline, then
generates the pipeline report (verification `pass`), the GeoCAM assessment PDF
(via Chromium), lists the reports, and runs `verify_bundle` / `verify_report`
live.

### Frontend

```
cd frontend
npm run test
npm run build
```

- Tests: **12 files / 58 tests passed** (includes the Phase 4 hash chain, replay
  banner, scan wipe, preflight and report-state tests).
- Build: `tsc -p tsconfig.app.json` + `vite build` succeed. Largest chunks:
  `maplibre` 801.6 KB (lazy vendor chunk, under the configured 900 KB limit),
  `index` 463.6 KB, `visx` 78.7 KB, with a smaller `Workspace` chunk. No build
  warning and no chunk above the configured limit.

### Guard

```
backend\.venv\Scripts\python.exe scripts\geocam\check_pipeline_untouched.py
```

Result: **PASS** — HEAD `5edc9905e2653b171ee52a227a8c99d00fc676ed`,
136 tracked protected files verified, no protected working-tree changes.

### Rehearsal (offline, network blocked)

```
$env:GEOCAM_PIPELINE_PYTHON = "C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe"
backend\.venv\Scripts\python.exe scripts\geocam\tasks.py rehearse --sites DEV-EXAMPLE,DEV-EXAMPLE-LONG --port 8123
```

Recorded in `geocam_cache/rehearsal/latest.json` (`ok: true`, finished
`2026-12-09T03:37:56Z`):

| Site | Run ID | Result | Run time | Verification |
|------|--------|--------|----------|--------------|
| DEV-EXAMPLE | `01M9CDWMXERB5YWCR377TAEAFK` | completed | 35.3 s | `pass`, `pass` |
| DEV-EXAMPLE-LONG | `01M9CDXZHTPN6G9ZW25BW424AJ` | completed | 102.8 s | `pass`, `pass` |

The Playwright walkthrough visited `/`, `/preflight`, `/reports`, `/provenance`,
`/sites/DEV-EXAMPLE`, `/sites/DEV-EXAMPLE/run`, the workspace, run detail and
run provenance. **0 requests left localhost**, **0 page errors**, so the
rehearsal passed.

> The two sites are clearly-labelled development fixtures (`.geocam_fixture`),
> so `rehearse` refuses to pick them implicitly. They were supplied explicitly
> with `--sites`. With genuine sites onboarded, run `rehearse` with no `--sites`.

### Fallback and replay

```
backend\.venv\Scripts\python.exe scripts\geocam\tasks.py fallback --site DEV-EXAMPLE
```

Result: `DEV-EXAMPLE -> run 01M9CDWMXERB5YWCR377TAEAFK (bundle 17b33c58ebb13afd)`,
recorded in `runs/_fallback.json`; the API's
`/campa/sites/DEV-EXAMPLE/fallback` returns `available: true` with the same run.

```
POST /api/v1/campa/sites/DEV-EXAMPLE/runs  {"mode":"replay","replay_of":"01M9CDWMXERB5YWCR377TAEAFK"}
```

Result: a new run `01M9CE7K9W0XX00JKAWG48ZVJE` with `is_replay: true`,
`replay_of` set, and a workspace that resolves to the **source** run's workspace
(read-only, nothing copied).

### Design QA

```
backend\.venv\Scripts\python.exe scripts\geocam\screenshots.py --run 01M9CDWMXERB5YWCR377TAEAFK --site DEV-EXAMPLE
```

**PASS: no horizontal scroll at 1366×768 or 1920×1080.** 16 screenshots were
written to `docs/phases/screens/phase4/` (8 screens × Field and Canopy themes):
overview, sites, site profile, run detail, workspace, reports, provenance and
preflight. The dark theme gained explicit WCAG-AA `--review` / `--error` values
and ghost-button contrast. Loading, empty and error states are designed; live
WebGL canvases stay at one on the workspace screen.

---

## 5. Blueprint §12 — definition of done

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Three genuine CAMPA sites with official references and validated boundaries | **blocked-on-data** | The onboarding tooling and guide are complete. Onboarding a genuine site needs the e-Green Watch record/KML, which is not present in this environment. The two DEV sites are clearly-labelled development fixtures. |
| 2 | Each site: source cache, config, run ID, outputs, charts and verified provenance | **done** | Demonstrated end-to-end by the slow integration test and the rehearsal; replay serves the same artifacts read-only. |
| 3 | Repeated-PNG issue resolved and covered by regression tests | **done** | `test_previews.py::test_preview_hash_regression` remains green. |
| 4 | Frontend: select a site, initiate analysis on pre-acquired data, observe real stages, inspect outputs | **done** | Run creation, stage rail, live log, workspace (layers, swipe, trajectory, evidence, assessment). |
| 5 | Assessment separates official progress records from satellite evidence | **done** | Two-track assessment; administrative status and satellite evidence are visually and textually separate. |
| 6 | QGIS opens exported GeoTIFFs/vectors with correct CRS, extent, band meaning and legends | **done** | Unchanged from Phase 3; raster metadata is surfaced in the workspace and the provenance screen. |
| 7 | Site-specific CAMPA PDF generated during the demo from the selected run and matching the frontend | **done** | `POST /reports/assessment` composes the 12-section PDF from the run's artifacts; verified in the slow test and shown in-app. |
| 8 | Consolidated three-site report compares evidence without misleading rankings | **partial / blocked-on-data** | The consolidated builder and no-ranking composer are done and tested with two sites; a three-site genuine report needs a third onboarded site. |
| 9 | Entire demonstration rehearsable without network access, with a transparently labelled fallback replay | **partial** | `rehearse` and `fallback` are implemented and the network guard is tested. The rehearsal was executed against the labelled fixture sites; it must be re-run against genuine sites once they are onboarded. |

---

## 6. Remaining gaps

1. **Genuine sites (blocked-on-data).** No real e-Green Watch record or boundary
   exists in this environment, so the three genuine sites cannot be onboarded
   here. The onboarding CLI, the `record.json` template and the guide are ready;
   the runbook describes the one-time online preparation.
2. **Three-site consolidated report (blocked-on-data).** Only two sites (both
   fixtures) are present. The builder supports any number of sites.
3. **Rehearsal scope.** The mechanism is complete and the offline network guard
   is tested. The recorded rehearsal used the fixture sites because no genuine
   sites exist here; repeat it after onboarding.
4. **PDF rendering** requires Chromium in the backend venv (one-time
   `playwright install chromium`). If it is missing, the composer writes the
   HTML and returns a clear reason instead of failing silently.

---

## 7. How to run the demo

See `docs/phases/DEMO_RUNBOOK.md`. In short:

```bat
python scripts\geocam\tasks.py demo
```

Open `http://127.0.0.1:8000/preflight` and confirm “Ready for demo”.
