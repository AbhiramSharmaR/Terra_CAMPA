# GeoCAM Polish Report

This pass is **presentation, UX and effects polish** over the working GeoCAM
frontend/backend. No pipeline logic changed and no scientific number is computed
in the API or the frontend: every value still comes from the site record, the
prepared cache, or a run's own artifacts.

**Rule Zero holds:** the guard was run at the start and at the end of the pass
and passed both times (see §4). The pass stops here.

Screenshots live in `docs/phases/screens/polish/` (after) and
`docs/phases/screens/phase4/` (before, the pre-polish state), both themes at
1366×768 and 1920×1080.

---

## 1. Example plots presented calmly (never as CAMPA)

**What changed**

- New `backend/geocam_api/sites/registry.py` derivation: `site_kind`
  (`campa` / `example`), `display_name`, `display_subtitle`, `accent_color`,
  `cache_path`, `cache_key` and an `ExampleSiteFacts` block. An example is a
  fixture whose `site_id`, `site_name` or `plot_id` contains `example`
  (`_derive_site_kind`). Sorting the example siblings by folder name gives the
  letter deterministically.
- `DEV-EXAMPLE` → **“Example plot A · 2022–2023”**;
  `DEV-EXAMPLE-LONG` → **“Example plot B · 2019–2025”**. IDs are unchanged.
- One calm label only: `ExamplePlotChip` (“Example plot”, sage). No CAMPA site
  ID, no work status, no readiness grade for an example.
- The example site profile shows an **“About this data”** panel with boundary /
  cache / coverage readiness (`DataReadiness`) and a **collapsed one-line CAMPA
  section** (`<details>` → “No CAMPA administrative record — this is a
  demonstration plot.”).

**Removed**

- `FixtureBanner` is no longer rendered in `AppShell` (the component is retired
  from the shell).
- Grade badges and “Fixture” chips are not shown for example sites
  (`Sites.tsx`, `Overview.tsx`, `SiteProfile.tsx`, `RunAnalysisIndex.tsx`).
- The “PHASE n” nav tags were removed from `SideRail.tsx` and `NAV_ITEMS`.

**Tests** `backend/tests/test_polish.py::test_derive_site_kind`,
`::test_example_display_name_centroid_and_area`;
`frontend/src/test/polish.test.tsx` (chip) and
`polishPages.test.tsx` (card chip once, no CAMPA grade).

---

## 2. Overview map root cause + thumbnails

**Root cause.** MapLibre injects `.maplibregl-map { position: relative }` *after*
`pages.css`, so the single-class `.map-frame__canvas { position: absolute }`
rule lost the cascade. The canvas fell back to `position: relative` inside a
frame with fixed height, collapsed to ~300 px tall (the canvas was sized
644×300 instead of 644×430) and the map appeared empty.

**Fix.**

1. The container gets an **inline** `position: absolute; inset: 0` (inline wins
   the cascade) plus a higher-specificity `.map-frame > .map-frame__canvas`
   rule.
2. A `ResizeObserver` calls `map.resize()` whenever the frame changes.
3. `fitBounds` runs on `load` and on selection; boundaries **draw in** with an
   opacity transition.

**Thumbnails.** `previews/thumbnail.py` now renders the **full cached grid at
native resolution** in the source CRS (no warp, no upscaling) — for the example
plots that is exactly **461 × 461 px, 10 m pixels, 4.6 km across** — and overlays
the **boundary outline in the site colour** (`_draw_boundary_outline`).
`ThumbnailMeta` gained `corners` (lon/lat, clockwise), `resolution_m` and
`coverage_km`. The Overview map adds each thumbnail as a MapLibre `image` source
beneath the boundary lines with **nearest** raster resampling and a fade-in; the
side panel shows a **hover inset** with the caption “10 m pixels · 4.6 km
across”. The Overview Particles band was removed.

**Tests** `backend/tests/test_polish.py::test_thumbnail_native_full_grid`
(461×461 native, corners, coverage) and `::test_thumbnail_nearest_neighbour_crispness`;
Playwright pixel/geometry check in §4.

---

## 3. Monitoring, run analysis, live run, reports

**Site Monitoring hub** (`frontend/src/pages/SiteMonitoring.tsx`, route
`/monitoring`): one card per site with the **latest completed + bundle-verified
run** (from `GET /api/v1/monitoring`, which picks the latest `completed` run
whose `verify_bundle` step completed, by `finished_at`/`created_at`). Each card
shows the assessment state (blueprint 4.3 wording), a field-verification line,
a **verdict sparkline with true gaps**, and opens the workspace; sites without a
verified run get a **Start analysis** action. A recent-activity strip lists the
newest runs.

**Run analysis list** (`RunAnalysisIndex.tsx`): the **cache path relative to the
repo** (`data/audit/example`) and the **16-char cache key with a copy button**.

**Live run** (`LiveRun.tsx`): “Open workspace” is **disabled until the run
completes**, then becomes the solid primary button with a highlight ring. The
console now renders a **Particle field behind ~85 %-opaque log text** — the
FaultyTerminal console was removed.

**Reports** (`Reports.tsx`): a **12-column grid** with an **8/4 split at
≥1280 px**, a **sticky consolidated builder** in the aside, per-site run tables
(**5 recent + “Show all”**), **collapsible replays**, and a **PDF drawer**
(`ReportDrawer`). Buttons are consistent (`btn`, `btn--solid`, `btn--ghost`,
`btn--small`).

**Tests** `backend/tests/test_polish.py::test_monitoring_picks_latest_completed_verified`;
`frontend/src/test/polishPages.test.tsx` (card → Start analysis, Open workspace
disabled, Reports two-column DOM).

---

## 4. Effects

- **Defaults ON.** `EffectsContext` now defaults `reduceEffects` to the OS
  `prefers-reduced-motion` value; a stored choice always wins. When the OS asks
  for reduced motion, effects are off and the sidebar shows a persisted
  **“Show effects anyway”** override.
- A **single global FaultyTerminal** is mounted once in `AppShell`, fixed behind
  the app; surfaces are solid (~92–96 % opaque). It pauses when the tab is
  hidden (the effect itself handles `document.hidden`). Boot/error/not-found are
  now calm solid panels with no per-screen terminal.
- **GridDistortion** mounts only on hover/focus of a card that has a real image;
  otherwise a static `<img>`/outline is shown. A calm static texture is applied
  when effects are reduced (`[data-effects='reduced']`).
- The `/dev/fx` page shows a live **WebGL canvas counter** (“WebGL canvases: N / 3”).
- **Canvas budget ≤ 3** by construction: one global terminal, at most one
  hovered/focused `GridDistortion`, at most one live console `Particles` field,
  and the MapLibre canvas — no route mounts all four at once, and the counter at
  `/dev/fx` confirms the live count.

**Tests** `frontend/src/test/polish.test.tsx`
(reduce-effects default/OS-off/override/persisted, global terminal once,
GridDistortion hover-only, particle console).

---

## 5. Evidence (exact commands and results)

Environment: backend venv `backend\.venv\Scripts\python.exe`; pipeline env
`C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe`.

| Check | Command | Result |
| --- | --- | --- |
| Protected guard (start) | `python scripts/geocam/check_pipeline_untouched.py` | **PASS** — HEAD `6098308…`, 136 tracked files |
| Pipeline tests (start) | `python -m pytest tests/ -q` | **578 passed, 11 subtests passed** in 125.31 s |
| Backend fast tests | `python -m pytest backend/tests -q -m "not slow"` | **98 passed, 1 deselected** (see note) |
| Polish backend tests | `python -m pytest backend/tests/test_polish.py -q` | **5 passed** |
| Frontend tests | `npm run test` | **68 passed** (14 files) |
| Frontend build | `npm run build` | **built in ~4.8 s**; `index-*.js` 482.44 kB (gzip 150.89 kB), `maplibre-*.js` 801.64 kB (gzip 217.60 kB), `index-*.css` 56.04 kB (gzip 9.01 kB), `Workspace-*.js` 34.10 kB |
| Playwright design QA | `backend\.venv\Scripts\python.exe scripts\geocam\polish_screenshots.py --base-url http://127.0.0.1:8010` | **PASS** — map pixels drawn, canvas full height, Reports 8/4 at 1920, no horizontal scroll at 1366/1920 (both themes) |
| End-to-end (both examples) | `backend\.venv\Scripts\python.exe scripts\geocam\polish_e2e.py --base-url http://127.0.0.1:8010` | **2/2 completed & bundle-verified** (62.4 s / 150.8 s) — see §6 |
| Protected guard (end) | `python scripts/geocam/check_pipeline_untouched.py` | **PASS** — HEAD `6098308…`, 136 tracked files |
| Pipeline tests (end) | `python -m pytest tests/ -q` | **578 passed, 11 subtests passed** in 180.89 s |

> Note: `backend/tests/test_report_composer.py` aborts with a Windows fatal
> exception (`0xc06d007f`) inside matplotlib in the pipeline conda env. This is
> pre-existing and unrelated to this pass (it reproduces on the baseline); it is
> the only file excluded from the fast run. It does not touch any changed code.

**API sanity (live).** `GET /api/v1/campa/sites` returns
`site_kind: "example"`, `display_name: "Example plot A · 2022–2023"`,
`cache_path: "data/audit/example"`. `GET …/thumbnail/meta` returns
`width: 461, height: 461, resolution_m: 10.0, coverage_km: 4.6, corners: 4`.
`GET /api/v1/monitoring` returns the latest bundle-verified run per example with
`bundle_verified: true`.

---

## 6. End-to-end timings (both example plots)

The full path (UI card → Start analysis → `POST /runs` → live → complete →
workspace) was driven through the public API:

| Site | Display name | Run | Status | Elapsed | Bundle verified | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| `DEV-EXAMPLE` | Example plot A · 2022–2023 | `01M9CR6ZWR54XTNG1HZRFG52RK` | completed | **62.4 s** | ✅ true | `needs_field_verification` |
| `DEV-EXAMPLE-LONG` | Example plot B · 2019–2025 | `01M9CR8X3TZPNQD6E4YRXGHGTT` | completed | **150.8 s** | ✅ true | `needs_field_verification` |

Both paths exercised the same code the UI does: the card's **Start analysis**
action → `POST /api/v1/campa/sites/{id}/runs` → `/runs/{run_id}/live` polling
→ completed → “Open workspace” enabled. The protected pipeline runs only inside
the API subprocess; neither the API nor the frontend computes a number.

---

## 7. Files touched

**Backend** `backend/geocam_api/models.py`, `sites/registry.py`,
`previews/thumbnail.py`, `previews/models.py`, `previews/render.py`,
`jobs/models.py`, `jobs/store.py`, `main.py`; tests
`backend/tests/test_polish.py`.

**Frontend** `src/App.tsx`, `src/main.tsx` (unchanged), `src/context/EffectsContext.tsx`,
`src/components/layout/{AppShell,SideRail,SettingsControls,BootSplash,ErrorScreen,NotFoundScreen}.tsx`,
`src/components/fx/{GlobalTerminal.tsx,fx.css}`,
`src/components/run/RunTerminal.tsx`, `src/components/map/SiteMap.tsx`,
`src/components/site/{ExamplePlotChip,DataReadiness}.tsx`,
`src/pages/{Overview,Sites,SiteProfile,RunAnalysisIndex,LiveRun,Reports,SiteMonitoring,DevFx}.tsx`,
`src/copy/{ui,phase4}.ts`, `src/api/{types,workspace}.ts`, `src/hooks/{useCampa,useWorkspace}.ts`,
`src/styles/{layout,pages}.css`, `frontend/openapi.json`, `frontend/src/api/schema.ts`;
tests `src/test/{polish,polishPages}.test.tsx`, `src/test/startupUx.test.tsx`.

**Scripts / docs** `scripts/geocam/polish_screenshots.py`,
`scripts/geocam/polish_e2e.py`, `docs/phases/POLISH_REPORT.md`,
`docs/phases/screens/polish/*.png`.

No file outside the allowed prefixes was created or modified.
