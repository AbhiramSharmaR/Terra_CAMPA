# Proposed Changes to the Protected Pipeline

**Status:** proposals only. **Nothing in this file has been applied.** These
changes target files that RULE ZERO protects (`src/audit/**`, `tests/**`,
pipeline entry points, configs, docs outside `docs/phases/`). They require
explicit approval before any edit. Phase 1 deliberately stops without touching
them.

Each proposal lists: motivation, exact files, suggested interface, tests,
risk, and whether it is needed for Phase 2 (run/API orchestration), Phase 3
(frontend live workflow) or later.

Priority legend: **P0** = needed before live runs; **P1** = needed before a
judge demo; **P2** = hardening/nice-to-have.

---

## PC-1 (P0) — Run-scoped, immutable output directories

**Motivation.** `analysis_key` is input-addressed
(`{cache_key, analysis_fingerprint, phase, inputs_digest}`), not run-addressed.
Two identical runs share `analysis/<analysis_key>` and overwrite the same files.
Phase 2 needs one immutable directory per user-initiated run so that a UI can
display, poll and archive a specific run without racing a concurrent run.

**Exact files.** `src/audit/build_series.py`, `src/audit/run_audit.py`,
`src/audit/provenance.py`, `src/audit/config.py`.

**Suggested interface (additive).**

- `run_audit --run-id <id> --runs-root <dir>` writes to
  `<runs-root>/<run_id>/` and copies the analysis/bundle artifacts there.
- Keep the existing `analysis/<key>` and `bundles/<id>` layout unchanged for
  backward compatibility; the run directory becomes a thin pointer/manifest, or
  a copy when isolation is required.
- Add `run_manifest.json` with `run_id`, `site_id`, `plot_id`, `cache_key`,
  `analysis_key`, `bundle_id`, `started_utc`, `finished_utc`, `status`,
  `config_hash`, `code_version`, `artifact_root`.

**Tests.** Two runs with identical inputs must produce two distinct run
directories and neither may mutate the other; deleting one must not break the
other.

**Risk.** Duplicates large rasters if copied. Prefer hard links / pointer
manifests where the filesystem supports them, or copy only the report/bundle
artifacts and reference the shared analysis tree read-only.

---

## PC-2 (P0) — Structured progress events instead of stdout parsing

**Motivation.** There is no machine-readable progress channel. `prepare`,
`build_series` and `run_audit` print human text. Phase 2 must show truthful
stages (blueprint 5.2) without inventing percentages.

**Exact files.** `src/audit/prepare.py`, `src/audit/build_series.py`,
`src/audit/run_audit.py`, `src/audit/report/make_report.py`.

**Suggested interface (additive, opt-in).**

- Add `--progress-json <path>` to the CLIs. Emit newline-delimited JSON events:
  `{"event":"stage","stage":"validate_boundary","status":"start|end"}`,
  `{"event":"source","name":"s2","status":"ok","items":46}`,
  `{"event":"chart","name":"trajectory","status":"ok|failed","reason":...}`,
  `{"event":"done","status":"complete","analysis_key":...,"bundle_id":...}`.
- Keep all existing stdout lines unchanged so current tests and docs still pass.
- Never emit a fabricated percentage. Stages are discrete.

**Tests.** A test captures the event stream for a dry run and asserts stage
ordering and that `done` is last.

**Risk.** Low; purely additive. Must not break existing stdout-based tests.

---

## PC-3 (P0) — Require an explicit bundle id in report generation

**Motivation.** `make_report` defaults to `--bundle latest`, resolved by
`provenance.generated_utc` then mtime. Blueprint 5.5 forbids global "latest"
lookups. A wrong report can be generated silently during a demo.

**Exact files.** `src/audit/report/make_report.py`, `src/audit/report/summary.py`,
`tests/test_audit_report_make_report.py`.

**Suggested interface.**

- Keep `latest` working for CLI convenience but print a loud
  `WARNING: implicit latest bundle <id>`.
- Add `--require-explicit-bundle` for service use; exit non-zero if `latest` is
  passed.
- The Phase 2 API must always pass an explicit bundle id (already the plan).

**Tests.** A test asserts the warning, and that the strict flag refuses
`latest`.

**Risk.** Low. Existing CLI behaviour stays; only a warning and an opt-in flag
are added.

---

## PC-4 (P1) — Scope chart payloads to plotted fields and add isolation tests

**Motivation.** Chart payloads serialize full CSV rows (including `plot_id`) but
plot only numeric fields. Identical PNGs across analyses are explained by
identical plotted inputs (see `INSPECTION.md` §8), not leakage. Still, scoping the
payload makes the input contract auditable and future-proof.

**Exact files.** `src/audit/charts.py`, `src/audit/chart_worker.py`,
`tests/test_chart_fix2.py`, plus a new isolation test.

**Suggested interface.**

- Build payloads from explicit keys (`date`, `ndvi_mean`, `bsi_mean`,
  `region`, ...) rather than raw row dicts.
- Add a regression test that creates two deliberately different small series and
  asserts different payload hashes and different chart input digests.
- Optionally record the payload SHA-256 in the analysis manifest next to each
  chart.

**Tests.** The new isolation test plus existing chart tests must pass.

**Risk.** Low to medium: touching chart payloads risks changing chart bytes.
Any change must be reviewed against the current golden images; the existing
`example` charts are the reference.

---

## PC-5 (P0) — Cache immutability guard before analysis

**Motivation.** `analysis_key` includes `inputs_digest`, so mutating a cache
changes the key and creates a new analysis directory. Phase 2 wants to reuse a
prepared per-site cache and prove it was not altered.

**Exact files.** `src/audit/build_series.py`, `src/audit/run_audit.py`,
`src/audit/cache.py`.

**Suggested interface.**

- Add `--expect-cache-key <full_or_short>`; fail with exit 2 if the resolved key
  differs.
- Add `verify_cache` mode that recomputes `inputs_digest` and compares to the
  analysis manifest when one exists.
- Expose the expected key in the site registry (`cache_manifest.json` already
  carries `cache_key`).

**Tests.** A test mutates a temp cache file and asserts the guard fails; an
unmutated cache passes.

**Risk.** Low. Opt-in flag; no default behaviour change.

---

## PC-6 (P1) — Stable machine-readable run/environment manifest

**Motivation.** `environment.json` records library versions (`numpy`, `pyproj`,
`rasterio`, `shapely`) and the Python string, but not the pipeline package
version, config hash or entry-point version in one place. Phase 2 needs a stable
contract to display provenance.

**Exact files.** `src/audit/provenance.py`, `src/audit/versioning.py`.

**Suggested interface.**

- Add `software_version` (the repo commit already exists) and a stable
  `manifest_schema_version`.
- Record the exact command and phase in `run_manifest.json` (see PC-1).

**Tests.** Schema test for required keys.

**Risk.** Low.

---

## PC-7 (P1) — Machine-readable error contract

**Motivation.** Errors are free text on stderr with exit codes `1`/`2`. A
service layer needs structured errors to show safe messages.

**Exact files.** `src/audit/prepare.py`, `src/audit/build_series.py`,
`src/audit/run_audit.py`, `src/audit/report/make_report.py`.

**Suggested interface.**

- Add `--error-json <path>` writing
  `{"error": {"kind": "...", "message": "...", "exit_code": ...}}`.
- Keep text output unchanged.

**Tests.** Assert the JSON matches the exit code for config/schema/analysis
failures.

**Risk.** Low.

---

## PC-8 (P1) — Explicit stage model shared with the frontend

**Motivation.** Blueprint 5.2 lists truthful stages. Today they exist only as
prose. A shared stage enum prevents the API and UI from drifting.

**Exact files.** New `src/audit/stages.py` (proposed), consumed by PC-2.

**Suggested stages (matching current work, no invented metrics).**

1. `validate_site_and_boundary`
2. `verify_cached_source_coverage`
3. `build_seasonal_series`
4. `calculate_vegetation_indicators`
5. `compare_control_if_enabled`
6. `spatial_change_analysis`
7. `evaluate_evidence_gates`
8. `generate_charts`
9. `build_report`
10. `verify_bundle`

**Tests.** A test asserts every emitted stage belongs to the enum and that
`verify_bundle` is last.

**Risk.** Low; new module plus additive events.

---

## PC-9 (P2) — Split the report generator for the CAMPA multi-page report

**Motivation.** The current report is one page. Blueprint §8 requires a
multi-page CAMPA report and a consolidated three-site report. This is a larger
Phase 3+ change.

**Exact files.** `src/audit/report/make_report.py`, new
`src/audit/report/campa_report.py` (proposed), `summary.py`, `figures.py`.

**Suggested interface.**

- Keep the existing one-page report for backward compatibility.
- Add a CAMPA template that consumes the same run-scoped artifacts and separates
  administrative progress from satellite evidence (blueprint §4.1).

**Tests.** Golden-structure tests (sections present, every number traceable to a
run artifact), PDF hash recorded.

**Risk.** High; large surface. Defer until Phase 3/4.

---

## PC-10 (P2) — Consolidate `data/audit` fixture writes in tests

**Motivation.** Some tests and validation suites write under `data/audit/_validation`
and `demo/`. This is fine today but complicates "never write into pipeline
cache/output dirs" for later automation.

**Exact files.** `tests/*`, `src/audit/validation/run_suite.py`.

**Suggested interface.**

- Use `tmp_path` exclusively for new tests.
- Mark any test that touches `data/audit` with `@pytest.mark.integration`.

**Tests.** A meta-test asserts no test writes outside `tmp_path` unless marked.

**Risk.** Medium; broad test churn. Not needed for Phase 2.

---

## PC-11 (P2) — Site registry ingestion tooling

**Motivation.** Phase 1 added a read-only registry (`data/campa_sites/`). Real
CAMPA records will need a controlled ingestion step that records source URL,
retrieval date and boundary checksum.

**Exact files.** New `scripts/geocam/ingest_site.py` (Phase 1 allow-list) and
`data/campa_sites/<site_id>/` records. This does **not** modify the protected
pipeline.

**Suggested interface.**

- `python scripts/geocam/ingest_site.py --site-json ... --boundary ...` validates
  with the same Pydantic models, copies the original KML/KMZ unchanged, computes
  the checksum and writes `site.json`, `boundary/`, `cache_manifest.json`,
  `config.yaml`.
- Never fabricate fields; nulls stay null.

**Tests.** Validate a fixture and a deliberately incomplete record; assert
readiness grade and null handling.

**Risk.** Low; new code outside the pipeline. Requires real source data before
use.

---

## PC-12 (P2) — Remove remaining `latest`-style lookups in report helpers

**Motivation.** Even with PC-3, helper functions may resolve "latest" by mtime.
Centralise bundle resolution in one function that requires an explicit id when
called from the service.

**Exact files.** `src/audit/report/make_report.py`, `src/audit/report/summary.py`,
`src/audit/provenance.py`.

**Suggested interface.** One `resolve_bundle(plot_dir, requested)` helper that
returns `(bundle_dir, bundle_id, resolution)` and records how it was resolved.

**Tests.** Explicit id wins; `latest` resolves deterministically; strict mode
rejects `latest`.

**Risk.** Low.

---

## Summary table

| ID | Priority | Change | Pipeline files touched | Needed by |
|----|----------|--------|------------------------|-----------|
| PC-1 | P0 | Run-scoped immutable output dirs | build_series, run_audit, provenance, config | Phase 2 |
| PC-2 | P0 | `--progress-json` events | prepare, build_series, run_audit, make_report | Phase 2 |
| PC-3 | P0 | Explicit bundle id / warn on `latest` | make_report, summary, tests | Phase 2 |
| PC-4 | P1 | Scope chart payloads + isolation test | charts, chart_worker, tests | Phase 2/3 |
| PC-5 | P0 | Cache immutability guard | build_series, run_audit, cache | Phase 2 |
| PC-6 | P1 | Stable run/environment manifest | provenance, versioning | Phase 2 |
| PC-7 | P1 | Machine-readable errors | CLI modules | Phase 2 |
| PC-8 | P1 | Shared stage enum | new stages.py | Phase 2 |
| PC-9 | P2 | Multi-page CAMPA report | report/* | Phase 3/4 |
| PC-10 | P2 | Test write isolation | tests, validation | Phase 2/3 |
| PC-11 | P2 | Site ingestion tooling | new script (allow-list) | Phase 2 |
| PC-12 | P2 | Central bundle resolver | report/*, provenance | Phase 2 |

**None of the above is implemented in Phase 1.** Approval is required before
any protected file is edited.
