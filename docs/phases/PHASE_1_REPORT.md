# GeoCAM — Phase 1 Report

**Project:** GeoCAM (CAMPA site monitoring · a GeoSpectra application)
**Repository:** Terra_CAMPA (`TerraMind-Sentinel2`)
**Phase:** 1 — protection harness, read-only inspection, backend skeleton, frontend shell
**Status:** complete. Phase 1 stops here; no job running, previews, charts, reports
or provenance screens were implemented.

---

## 1. Executive summary

Phase 1 added a new, isolated application shell around the existing audit
pipeline without modifying it:

- A **protection harness** records the baseline Git HEAD and SHA-256 of every
  tracked file, and a guard re-hashes them and fails on any drift.
- A **read-only inspection** documents the pipeline's entry points, artifacts,
  configuration, stdout stage markers, verification chain and the repeated-PNG
  investigation.
- A **FastAPI backend** serves a read-only CAMPA site registry under `/api/v1`
  with Pydantic v2 contracts, boundary/checksum validation, readiness grading,
  a CLI validator, CORS for Vite and an exported OpenAPI schema.
- A **React + TypeScript frontend** provides the GeoCAM shell, two themes,
  offline MapLibre maps, React Bits effects with static fallbacks, deep-linkable
  routes, fixture-demo banner and assessment copy.

The protected pipeline is byte-for-byte untouched. The guard passes. The
pipeline test suite result matches the pre-work baseline, and the new backend and
frontend suites are green.

---

## 2. Protection harness

| Item | Value |
|------|-------|
| Baseline HEAD | `58a9d035d3883f1511c7757080d1af5929df1d48` |
| Baseline working tree | clean |
| Tracked files hashed | 136 |
| Baseline file | `docs/phases/PROTECTED_BASELINE.json` |
| Snapshot script | `scripts/geocam/snapshot_baseline.py` |
| Guard script | `scripts/geocam/check_pipeline_untouched.py` |

The guard re-computes `git rev-parse HEAD`, `git status --porcelain` and the
SHA-256 of every tracked file. It exits non-zero and lists differences if any
protected file changed or disappeared. New files are allowed only under the
Phase 1 allow-list (`backend/`, `frontend/`, `scripts/geocam/`,
`docs/phases/`, `data/campa_sites/`, `Makefile.geocam`).

Latest guard result:

```
PASS: protected pipeline is untouched.
  HEAD: 58a9d035d3883f1511c7757080d1af5929df1d48
  tracked files verified: 136
```

---

## 3. Files built

### 3.1 Protection and docs

```
docs/phases/PROTECTED_BASELINE.json
docs/phases/INSPECTION.md
docs/phases/PROPOSED_CHANGES.md
docs/phases/PHASE_1_REPORT.md
scripts/geocam/snapshot_baseline.py
scripts/geocam/check_pipeline_untouched.py
scripts/geocam/extract_reactbits.py
Makefile.geocam
```

### 3.2 Backend (`backend/`)

```
backend/requirements.txt
backend/geocam_api/__init__.py
backend/geocam_api/__main__.py
backend/geocam_api/main.py
backend/geocam_api/models.py
backend/geocam_api/sites/__init__.py
backend/geocam_api/sites/__main__.py
backend/geocam_api/sites/boundary.py
backend/geocam_api/sites/cli.py
backend/geocam_api/sites/readiness.py
backend/geocam_api/sites/registry.py
backend/scripts/export_openapi.py
backend/scripts/run_api.py
backend/tests/conftest.py
backend/tests/test_api.py
backend/tests/test_cli.py
backend/tests/test_validation.py
backend/tests/fixtures/campa_sites/FIXTURE-SITE-1/site.json
backend/tests/fixtures/campa_sites/FIXTURE-SITE-1/cache_manifest.json
backend/tests/fixtures/campa_sites/FIXTURE-SITE-1/config.yaml
backend/tests/fixtures/campa_sites/FIXTURE-SITE-1/boundary/boundary.geojson
backend/tests/fixtures/campa_sites/FIXTURE-SITE-1/.geocam_fixture
```

### 3.3 Frontend (`frontend/`)

```
frontend/package.json
frontend/package-lock.json
frontend/index.html
frontend/vite.config.ts
frontend/tsconfig.json
frontend/tsconfig.app.json
frontend/tsconfig.fx.json
frontend/tsconfig.node.json
frontend/.env.example
frontend/.gitignore
frontend/openapi.json
frontend/src/main.tsx
frontend/src/App.tsx
frontend/src/vite-env.d.ts
frontend/src/api/client.ts
frontend/src/api/schema.ts
frontend/src/api/types.ts
frontend/src/assets/dev-grid.svg
frontend/src/components/common/{GradeBadge,PageTransition,SourceValue,StatePanel}.tsx
frontend/src/components/fx/{Particles,GridDistortion,FaultyTerminal}.{jsx,css}
frontend/src/components/fx/{ParticlesFX,GridDistortionFX,FaultyTerminalFX}.tsx
frontend/src/components/fx/{BoundaryOutlineFallback,StaticParticles}.tsx
frontend/src/components/fx/{FaultyTerminal,GridDistortion,Particles}.d.ts
frontend/src/components/fx/{fx.css,README.md}
frontend/src/components/layout/{AppShell,SideRail,FixtureBanner,BootSplash,ErrorScreen,NotFoundScreen,DevChrome,SettingsControls}.tsx
frontend/src/components/map/SiteMap.tsx
frontend/src/components/site/{AcquisitionTimeline,ReadinessChecklist}.tsx
frontend/src/context/{ThemeContext,EffectsContext}.tsx
frontend/src/copy/{assessment,fields,index,ui}.ts
frontend/src/hooks/{useCampa,useWebGL2}.ts
frontend/src/lib/{boundary,format}.ts
frontend/src/pages/{Overview,Sites,SiteProfile,Unbuilt,DevFx,DevStates}.tsx
frontend/src/styles/{tokens,global,layout,pages}.css
frontend/src/test/{setup,copy,theme,effects,fxFallback,nulls,fixtureBanner}.{ts,tsx}
```

### 3.4 Registry

```
data/campa_sites/README.md
```

The repository registry is intentionally empty. The only registered record is the
test fixture at `backend/tests/fixtures/campa_sites/FIXTURE-SITE-1/`, served only
when `GEOCAM_SITES_DIR` (or `--sites-dir`) points there. It is marked
`is_fixture: true` and triggers the full-width development-fixture banner.

---

## 4. Verification results

All commands were run from the repository root unless a working directory is
noted. Exact outputs are reproduced from the runs at the end of Phase 1.

### 4.1 Protected pipeline tests — before work

Command:

```powershell
conda run -n geospectra-app python -m pytest tests/ -q
```

Result:

```
578 passed, 147 warnings, 11 subtests passed in 148.18s
```

### 4.2 Protected pipeline tests — after work

Command:

```powershell
conda run -n geospectra-app python -m pytest tests/ -q
```

Result:

```
578 passed, 147 warnings, 11 subtests passed in 141.18s (0:02:21)
```

The after result must match the before result for Phase 1 to be accepted.

### 4.3 Backend tests

Command:

```powershell
backend\.venv\Scripts\python.exe -m pytest backend/tests -q
```

Result:

```
14 passed, 1 warning in 1.70s
```

The single warning is an external Starlette/httpx deprecation from
`fastapi/testclient.py`; it does not come from GeoCAM code.

### 4.4 Backend CLI validation (fixture registry)

Command (from `backend/`):

```powershell
.venv\Scripts\python.exe -m geocam_api.sites validate --sites-dir tests/fixtures/campa_sites
```

Result:

```
Sites directory: ...\backend\tests\fixtures\campa_sites
FIXTURE-SITE-1: PASS (grade A)
```

### 4.5 Backend CLI validation (empty repository registry)

Command (from `backend/`):

```powershell
.venv\Scripts\python.exe -m geocam_api.sites validate
```

Result:

```
Sites directory: ...\data\campa_sites
No registered sites found.
```

### 4.6 API smoke (TestClient, fixtures)

Command (from `backend/`, `GEOCAM_SITES_DIR` set to `tests/fixtures/campa_sites`):

```powershell
.venv\Scripts\python.exe -c "... TestClient ..."
```

Result:

```
health 200 {'status': 'ok', 'service': 'geocam-api', 'version': '0.1.0'}
list 200 ['FIXTURE-SITE-1'] fixture= True
detail 200 FIXTURE-SITE-1 A fixture= True
missing 404
```

### 4.7 Frontend tests

Command:

```powershell
cd frontend
npm run test
```

Result:

```
Test Files  6 passed (6)
     Tests  13 passed (13)
  Duration  4.85s
```

Covered: theme persistence, reduce-effects disabling FX, WebGL2 fallbacks,
banned-word copy scan, null-field labels, fixture banner.

### 4.8 Frontend production build

Command:

```powershell
cd frontend
npm run build
```

Result:

```
✓ 482 modules transformed.
✓ built in 5.88s
```

Only warning: `Some chunks are larger than 500 kB after minification` (MapLibre
GL JS plus the app bundle). Acceptable for Phase 1; code-splitting is deferred.

### 4.9 Guard

Command:

```powershell
backend\.venv\Scripts\python.exe scripts\geocam\check_pipeline_untouched.py
```

Result:

```
PASS: protected pipeline is untouched.
  HEAD: 58a9d035d3883f1511c7757080d1af5929df1d48
  tracked files verified: 136
```

### 4.10 Read-only pipeline checks

| Command | Result |
|---------|--------|
| `inspect_cache data/audit/example` | `Grid consistency: all cached rasters share the manifest grid.` |
| `inspect_analysis data/audit/example` | `All analysis outputs and series references are consistent.` |
| `verify_bundle .../bundles/67a74072fd19563a` | `PASS: bundle 67a74072fd19563a is consistent.` |
| `verify_report .../reports/67a74072fd19563a` | `PASS` |
| `prepare --dry-run` | plan printed; `No files were written and no network requests were made (dry run).` |
| `build_series --dry-run` | plan printed; `No files were written and no network requests were made (dry run).` |

---

## 5. Repeated-PNG investigation (summary)

Full detail is in `docs/phases/INSPECTION.md` §8. Conclusion:

- No evidence of cross-run chart leakage.
- Analyses that share chart-relevant numeric inputs produce identical PNG bytes.
- `example` and `demo/inj-378d6a6f9780` share trajectory/inference/changes hashes
  because their series CSVs differ only in the first column (`plot_id`), which
  is not plotted.
- Different inputs produce different hashes (confirmed across demo injections
  and `example_long`).
- **No fix was applied.** Run-scoped chart isolation remains a Phase 2 proposal
  (`docs/phases/PROPOSED_CHANGES.md`, PC-4).

---

## 6. How to test Phase 1 yourself

### 6.1 Setup

```powershell
# From the repository root
python -m venv backend/.venv
backend\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
cd frontend
npm install
cd ..
```

Or use the make target: `make -f Makefile.geocam setup`.

### 6.2 Guard (do this first)

```powershell
backend\.venv\Scripts\python.exe scripts\geocam\check_pipeline_untouched.py
```

Expected: `PASS: protected pipeline is untouched.`

### 6.3 Fixture walkthrough

```powershell
# Terminal 1 — API with the fixture registry
backend\.venv\Scripts\python.exe backend/scripts/run_api.py --host 127.0.0.1 --port 8000 --fixtures

# Terminal 2 — frontend
cd frontend
npm run dev
```

Open `http://localhost:5173`. Check:

- The persistent full-width **DEVELOPMENT FIXTURE DATA** banner is visible.
- Overview shows the Particles header band and the MapLibre map with the fixture
  boundary in a site colour; clicking the site selects it.
- The fixture site summary shows the official ID/name, official status (exact or
  "Not available in source record"), satellite evidence "No runs yet", and the
  date range from the cache manifest.
- Readiness checklist shows grade **A** with reasons.
- Recent runs table is empty (no fake data).
- CAMPA Sites lists `FIXTURE-SITE-1`; open `/sites/FIXTURE-SITE-1` for the
  profile with all blueprint 3.4 fields, source URL/retrieval date, null labels,
  acquisition timeline and large boundary map with scale bar/CRS/source line.
- Unbuilt screens show "Arrives in Phase N" and one line, with no fake data.

### 6.4 Both themes

Use the theme toggle in the shell:

- **Field** (light): background `#F6F3EC`, text `#16261C`, forest `#1F3D2B`,
  sage panel `#DDE3D4`, sage line `#A9B59B`, muted `#6B6B66`.
- **Canopy** (dark): background `#0E1A13`, surface `#15241B`, text `#E8E6DD`,
  sage `#A9B59B`, forest accent `#4F7A5C`, muted `#8E9A8C`.
- Toggle again after reload; the choice persists. First load with no stored
  choice follows the system preference.

### 6.5 Effects

- Open `/dev/fx`. Tabs mount one effect at a time (so at most two live WebGL
  canvases incl. the header).
- Toggle **Reduce effects**: all FX should fall back to static rendering.
- Verify the `prefers-reduced-motion` path by enabling it in the OS/browser.
- Confirm the WebGL2 fallback: in a browser without WebGL2, or with the test
  harness, each wrapper renders its static fallback instead of a canvas.
- Particles: Overview header only, ~260px, drift up, slow, count ~140, small,
  glow ~0.3, opacity ~0.55, no connections, no click burst.
- GridDistortion: site cards / site-profile header, settings intro, strength
  ~0.08, softness ~0.4, idle 0, no click ripple, chroma 0, activates on
  hover/focus. Phase 1 uses the animated SVG boundary fallback because no real
  site imagery exists yet.
- FaultyTerminal: boot/loading splash and full-page error/404 only,
  `glyphs="characters"`, tint `#A9B59B`, brightness ~0.35, curvature ~0.08,
  vignette ~0.5, no click effect, mouse strength ~0.15; content sits above in a
  solid panel.
- FX are never used on maps, charts, tables or assessment panels.

### 6.6 States

Open `/dev/states` and step through loading, empty, insufficient-data, error,
stale and not-found. Each state has designed copy and layout; no state invents
data.

### 6.7 Empty registry

Stop the fixture API and run the real API:

```powershell
make -f Makefile.geocam api
```

With `data/campa_sites` empty, `/api/v1/campa/sites` returns `[]`; the Overview
shows the empty-registry state with registration instructions; the fixture
banner is absent.

### 6.8 Re-run the suites

```powershell
# Pipeline (unchanged baseline)
conda run -n geospectra-app python -m pytest tests/ -q

# Backend
backend\.venv\Scripts\python.exe -m pytest backend/tests -q

# Frontend
cd frontend
npm run test
npm run build
cd ..

# Guard
backend\.venv\Scripts\python.exe scripts\geocam\check_pipeline_untouched.py
```

Expected: 578 passed / 11 subtests (pipeline), 14 passed (backend), 13 passed
(frontend), build success, guard PASS.

---

## 7. Open questions and risks for Phase 2

### 7.1 Stage detection

The pipeline has no structured progress channel. It prints stable human-readable
markers (`Validated plot`, `Audit cache complete`, `Analysis complete`,
`Verdict:`, `Bundle:`). A Phase 2 orchestrator should prefer the Python entry
points' return statuses and exit codes, and use stdout only for logs. If stdout
parsing is unavoidable, it must be wrapped in a tested adapter. Do not treat
`Verdict:` as completion; wait for `Bundle:` or exit 0. Chart failures are
warnings (`CHART_FAILED`), not run failures.

### 7.2 Run-output isolation

`analysis_key` is input-addressed, not run-addressed. Two identical runs share
`analysis/<analysis_key>` and `bundles/<bundle_id>` semantics. A Phase 2 run
must create an immutable run directory per request (proposal PC-1) and must not
assume a fresh analysis folder per run. Report generation still supports
`--bundle latest`, which must be replaced by explicit bundle ids in the service
layer (PC-3/PC-12).

### 7.3 Other risks

- Cache mutation changes the analysis key; Phase 2 should pin and verify a
  per-site cache (`--expect-cache-key`, PC-5).
- Config drift changes the analysis fingerprint; persist the exact config per
  run.
- Environment drift: pin the pipeline environment and record versions.
- Report generation overwrites `reports/<bundle_id>/`; never regenerate during a
  demo without a run id, and keep a labelled fallback.
- The frontend bundle is large (>500 kB) because of MapLibre; code-split before
  adding heavy charts.
- Real site images are required before GridDistortion can use a real texture;
  Phase 1 uses the boundary SVG fallback.

---

## 8. Deliverable stop point

Phase 1 is complete. The following were intentionally **not** implemented:

- Job creation, queueing, polling or live pipeline execution.
- Raster previews, before/after swipes or layer rendering.
- NDVI/inference/change charts in the frontend.
- PDF report generation from the UI.
- Provenance and data-inventory screens.
- Real CAMPA site records (the registry ships empty; only the fixture exists).

The protected pipeline remains untouched; any change to it is proposed, not
applied, in `docs/phases/PROPOSED_CHANGES.md`.
