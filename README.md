# GeoTerra — GeoCAM / GeoSpectra

Satellite monitoring for CAMPA plantation sites. The repository contains the
GeoSpectra audit engine, the GeoCAM web application (FastAPI + React), and a
standalone TerraMind feature-extraction package.

> **TerraMind is not connected to the audit pipeline yet.** `terramind/` only
> produces `.npy` embeddings; no code in `src/audit/`, `backend/` or `frontend/`
> loads the model or reads those files. See [`terramind/README.md`](terramind/README.md).

## What is in the repository

| Path | Purpose |
|---|---|
| `src/audit/` | Offline audit engine: data acquisition (`prepare`), analysis (`build_series`), verdict + provenance (`run_audit`), report (`make_report`). Uses Sentinel-2 band indices (NDVI, BSI, NDBI), matched controls, seasonal difference-in-differences, placebo calibration, persistence tests, pixel change detection and a rule-based verdict. |
| `src/data/` | AOI composite acquisition and inspection scripts; helper functions reused by `src/audit/sources/`. |
| `backend/` | GeoCAM FastAPI API: site registry, run queue, previews, artifacts, reports, provenance, preflight. |
| `frontend/` | React + Vite + TypeScript UI. |
| `scripts/geocam/` | Developer task runner and utility scripts. |
| `tests/`, `backend/tests/`, `frontend/src/test/` | Test suites. |
| `terramind/` | Standalone TerraMind Sentinel-2 embedding package (not wired into the pipeline). |
| `configs/`, `plots/` | Audit config overrides and tracked plot inputs. |
| `docs/` | `PIPELINE_GUIDE.md`, `CAMPA_BLUEPRINT.md`, `phases/` reference docs and React Bits vendor docs. |
| `data/`, `runs/`, `geocam_cache/`, `outputs/` | Local generated data (git-ignored). |

The example plot under `plots/_example/` is a synthetic 200 m × 200 m smoke-test
plot, not a real plantation.

## Setup

The project uses two Python environments: a pipeline environment with the
geospatial dependencies, and a backend virtualenv. The frontend uses Node.js.

### 1. Pipeline environment

Create a Python 3.11 environment (the development environment is a conda env
named `geospectra-app`) and install the pipeline/test dependencies:

```bash
conda create -n geospectra-app python=3.11
conda activate geospectra-app
pip install numpy rasterio reportlab pytest
pip install -r requirements-data.txt
```

The root test suite also runs `tests/test_preprocessing.py`, which imports
`torch`; install `requirements.txt` as well if you will run it (see
`terramind/README.md` for the TerraMind package).

### 2. Backend environment

```bash
python -m venv backend/.venv
# Windows:
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
backend/.venv/Scripts/python.exe -m playwright install chromium
# Linux/macOS: use backend/.venv/bin/python instead
```

Copy `backend/.env.example` to `backend/.env` and set
`GEOCAM_PIPELINE_PYTHON` to the pipeline interpreter created above (the backend
runs the pipeline as a subprocess with that interpreter). `backend/.env` is
git-ignored.

### 3. Frontend

```bash
cd frontend
npm install
```

## Run

### API + UI (development)

```bash
python scripts/geocam/tasks.py dev
# or: make -f Makefile.geocam dev
```

This starts the API on `http://127.0.0.1:8000` and Vite on
`http://localhost:5173`. Add `--fixtures` (or use `dev-fixtures`) to serve the
development fixture registry.

Other useful commands:

```bash
python scripts/geocam/tasks.py api            # API only
cd frontend && npm run dev                    # frontend only (proxies /api to :8000)
python scripts/geocam/tasks.py rehearse       # offline end-to-end rehearsal
python scripts/geocam/tasks.py demo           # build UI, serve from FastAPI, open /preflight
```

On Windows the Makefile targets mirror the `tasks.py` commands; see
`Makefile.geocam`.

### Audit pipeline from the command line

Run with the pipeline environment active, from the repository root:

```bash
# 1. Acquire and cache sources (network required on first run)
python -m src.audit.prepare --plot plots/_example/plot.json --out-root data/audit

# 2. Run analysis + verdict + provenance bundle (offline once cached)
python -m src.audit.run_audit --plot data/audit/example/plot.json --out-root data/audit

# 3. Verify the bundle and generate the PDF report
python -m src.audit.verify_bundle data/audit/example/bundles/<bundle_id>
python -m src.audit.report.make_report --plot-dir data/audit/example --bundle <bundle_id>
```

The full pipeline reference, output layout and inspection commands are in
`docs/PIPELINE_GUIDE.md`.

### Tests

```bash
# Root audit/data tests (pipeline environment)
python -m pytest tests -q

# Frontend
cd frontend && npm run test

# Backend fast tests
backend/.venv/Scripts/python.exe -m pytest backend/tests -q -m "not slow"

# Backend slow integration test (runs the real pipeline)
GEOCAM_PIPELINE_PYTHON=<path-to-pipeline-python> backend/.venv/Scripts/python.exe -m pytest backend/tests -q -m slow
```

On Linux/macOS use `backend/.venv/bin/python`. The slow test requires the
`data/campa_sites/DEV-EXAMPLE` and `data/audit/example` caches, which are
git-ignored local data.

## Data and generated files

- `data/` (git-ignored): audit caches/results under `data/audit/`, site registry
  under `data/campa_sites/`, and raw AOI outputs.
- `runs/` (git-ignored): GeoCAM run workspaces, logs, previews and reports.
- `geocam_cache/` (git-ignored): per-site preview caches and rehearsal output.
- `outputs/` (git-ignored): default TerraMind `.npy` output directory.
- `plots/`: tracked plot definitions (`plot.json` + boundary files).

## Rainfall data

The audit engine fetches monthly CHIRPS v2 rainfall from NOAA ERDDAP. It tries
multiple hosts and datasets in order (monthly `chirps20GlobalMonthlyP05`, then
daily `chirps20GlobalDailyP05` summed to monthly totals). The first complete
candidate wins; rows in the CSV always come from a single dataset, and a failed
or worse refetch never replaces an existing valid CSV. CHIRPS v2 production
ends after December 2026 (CHIRPS v3 is not integrated); months beyond the last
valid observation are omitted and warned, not treated as source failures. See
`src/audit/sources/chirps.py` and `docs/PIPELINE_GUIDE.md`.

## Documentation

- `docs/PIPELINE_GUIDE.md` — end-to-end pipeline reference.
- `docs/CAMPA_BLUEPRINT.md` — product blueprint.
- `docs/phases/` — remaining reference docs (artifact catalogue, demo runbook,
  onboarding, verdict mapping, inspection notes, proposed changes).
- `terramind/README.md` — TerraMind package instructions.
