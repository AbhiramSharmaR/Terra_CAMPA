"""Phase 5B item 4: run a fixed synthetic demo set and build reports.

Usage:
    python -m src.audit.demo_set --source-plot PLOT [--dry-run] ...

The demo set is a small, fixed collection of injected scenarios derived from
one real (or synthetic) source plot.  Each entry is injected with the Phase 5A
harness, audited with the normal ``run_audit`` pipeline, and rendered with
``make_report``.  Everything stays offline and the source cache is never
modified.

The orchestration (audit + report) runs in-process; figures are still rendered
by the child-process worker used by ``make_report``.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from .cache import read_json, write_json_atomic
from .config import AuditConfig, load_config
from .report import make_report
from .schemas import PlotInput
from .validation.inject import (
    InjectionScenario,
    _first_scene_at_least_days_after,
    _validate_explicit_injection_date,
    make_injected_cache,
)
from .validation.run_suite import _resolve_cache_dir

DEMO_SCHEMA_VERSION = "1.0"

# Rules accepted in ``injection_date``.  ``auto``, ``plantation_start`` and
# ``seeded_random`` mean "let the injection harness apply its scenario
# default"; they are kept as explicit names so a plan is readable and so the
# defaults keep working against arbitrary source plots.  ``first_scene_270d``
# is resolved to a concrete ISO date before injection.
INJECTION_DATE_RULES = (
    "auto",
    "plantation_start",
    "first_scene_270d",
    "seeded_random",
)

# Exactly seven entries: one null control, two greening strengths, two
# step-loss strengths, one encroachment patch, one transient dip.
_DEMO_ENTRIES: tuple[dict[str, Any], ...] = (
    {
        "id": "01-null-control",
        "label": "Null control (no injection)",
        "scenario": "null",
        "parameters": {},
        "injection_date": "plantation_start",
    },
    {
        "id": "02-greening-strong",
        "label": "Strong greening (delta_final 0.08)",
        "scenario": "greening",
        "parameters": {"delta_final": 0.08},
        "injection_date": "plantation_start",
    },
    {
        "id": "03-greening-weak",
        "label": "Weak greening (delta_final 0.03)",
        "scenario": "greening",
        "parameters": {"delta_final": 0.03},
        "injection_date": "plantation_start",
    },
    {
        "id": "04-step-loss-strong",
        "label": "Strong step loss (m 0.20)",
        "scenario": "step_loss",
        "parameters": {"m": 0.20, "f": 0.5, "bsi_rise": 0.08},
        "injection_date": "first_scene_270d",
    },
    {
        "id": "05-step-loss-weak",
        "label": "Weak step loss (m 0.10)",
        "scenario": "step_loss",
        "parameters": {"m": 0.10, "f": 0.5, "bsi_rise": 0.08},
        "injection_date": "first_scene_270d",
    },
    {
        "id": "06-encroach-patch",
        "label": "Encroachment patch (k 10)",
        "scenario": "encroach_patch",
        "parameters": {"k": 10},
        "injection_date": "first_scene_270d",
    },
    {
        "id": "07-transient-dip",
        "label": "Transient dip (2 scenes)",
        "scenario": "transient_dip",
        "parameters": {"n_transient": 2},
        "injection_date": "seeded_random",
    },
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def _write_text_atomic(path: str | Path, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp_", suffix=target.suffix)
    os.close(fd)
    try:
        Path(tmp).write_text(text, encoding="utf-8")
        os.replace(tmp, target)
    finally:
        if Path(tmp).exists():
            try:
                Path(tmp).unlink()
            except OSError:
                pass


def _scene_dates(source_cache_dir: str | Path) -> list[str]:
    """Return the sorted scene dates from a Phase 1 cache."""
    index_path = Path(source_cache_dir) / "s2" / "index.json"
    if not index_path.is_file():
        raise FileNotFoundError("s2/index.json not found: %s" % index_path)
    index = read_json(index_path) or {}
    scenes = [
        scene
        for scene in (index.get("scenes") or [])
        if not scene.get("skipped") and scene.get("file")
    ]
    return sorted(str(scene.get("datetime_utc", ""))[:10] for scene in scenes)


def resolve_injection_date(
    rule: Any,
    plot: PlotInput,
    scene_dates: Sequence[str],
) -> str | None:
    """Resolve a plan ``injection_date`` rule to an optional ISO date.

    Rule names (``auto``, ``plantation_start``, ``first_scene_270d``,
    ``seeded_random``) mean "let the injection harness apply its scenario
    default"; they return ``None`` so the default keeps working against
    arbitrary source plots (which may not have six scenes after a fixed
    date).  Only an explicit ISO date is passed through, and it is validated
    strictly here before injection.
    """
    if rule is None or rule in INJECTION_DATE_RULES:
        return None
    if not isinstance(rule, str):
        raise ValueError(
            "injection_date must be an ISO date string or one of %s"
            % (", ".join(INJECTION_DATE_RULES),)
        )
    _validate_explicit_injection_date(
        rule, list(scene_dates), plot.plantation_start_date, min_post_scenes=6
    )
    return rule


def preview_injection_date(
    rule: Any,
    plot: PlotInput,
    scene_dates: Sequence[str],
) -> str:
    """Return a human-readable injection-date preview for a dry run.

    This is display only; it never changes what the harness receives.
    """
    if rule is None or rule == "auto":
        return "harness default"
    if rule == "plantation_start":
        return "%s (harness default)" % plot.plantation_start_date.isoformat()
    if rule == "seeded_random":
        return "seeded random (harness default)"
    if rule == "first_scene_270d":
        chosen = _first_scene_at_least_days_after(
            list(scene_dates), plot.plantation_start_date, 270
        )
        if chosen is None:
            return "ERROR: no scene >= 270 days after plantation start"
        return "%s (harness default)" % chosen
    try:
        _validate_explicit_injection_date(
            rule, list(scene_dates), plot.plantation_start_date, min_post_scenes=6
        )
    except ValueError as exc:
        return "ERROR: %s" % exc
    return str(rule)


def build_plan(only: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """Return the fixed demo plan, optionally filtered by id or scenario."""
    if not only:
        return [dict(entry) for entry in _DEMO_ENTRIES]
    selected = []
    for entry in _DEMO_ENTRIES:
        if entry["id"] in only or entry["scenario"] in only:
            selected.append(dict(entry))
    if not selected:
        raise ValueError("no demo entries matched: %s" % (", ".join(only),))
    return selected


def _entry_seed(entry: Mapping[str, Any], source_plot_id: str) -> int:
    payload = json.dumps(
        {
            "entry": entry["id"],
            "source": source_plot_id,
            "parameters": entry["parameters"],
        },
        sort_keys=True,
    )
    return int(hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8], 16)


def _read_bundle_verdict(bundle_dir: Path) -> str | None:
    verdict_path = bundle_dir / "verdict.json"
    if verdict_path.is_file():
        verdict = read_json(verdict_path) or {}
        state = verdict.get("state")
        if isinstance(state, str):
            return state
    audit_path = bundle_dir / "audit_result.json"
    if audit_path.is_file():
        audit_result = read_json(audit_path) or {}
        verdict = audit_result.get("verdict") or {}
        state = verdict.get("state")
        if isinstance(state, str):
            return state
    return None


def _relative(path: str | Path | None, root: Path) -> str | None:
    if not path:
        return None
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return Path(path).as_posix()


def _run_entry(
    entry: Mapping[str, Any],
    source_plot_json: str | Path,
    source_cache_dir: str | Path,
    out_root: Path,
    plot: PlotInput,
    scene_dates: Sequence[str],
    cfg: AuditConfig,
    index: int,
    total: int,
) -> dict[str, Any]:
    """Inject, audit and report one demo entry.  Never raises."""
    from .run_audit import main as run_audit_main

    started = time.monotonic()
    seed = _entry_seed(entry, plot.plot_id)
    result: dict[str, Any] = {
        "id": entry["id"],
        "label": entry["label"],
        "scenario": entry["scenario"],
        "parameters": dict(entry["parameters"]),
        "seed": seed,
        "injection_date_rule": entry["injection_date"],
        "injection_date": None,
        "injection_date_rationale": None,
        "expected_verdict": None,
        "actual_verdict": None,
        "verdict_match": None,
        "plot_id": None,
        "plot_dir": None,
        "bundle_id": None,
        "bundle_sha256": None,
        "report_dir": None,
        "pdf": None,
        "summary_json": None,
        "report_json": None,
        "figures_status": None,
        "audit_exit_code": None,
        "report_exit_code": None,
        "error": None,
        "runtime_s": None,
    }
    try:
        resolved = resolve_injection_date(
            entry["injection_date"], plot, scene_dates
        )
        parameters = dict(entry["parameters"])
        if resolved is not None:
            parameters["injection_date"] = resolved
        scenario = InjectionScenario(
            name=entry["scenario"], seed=seed, parameters=parameters
        )

        print("[%d/%d] %s" % (index, total, entry["id"]))
        injected = make_injected_cache(
            source_plot_json,
            source_cache_dir,
            out_root,
            scenario=scenario,
            rng_seed=seed,
            cfg=cfg,
            rep=0,
        )
        plot_dir = out_root / str(injected["plot_id"])
        result.update(
            {
                "injection_date": injected.get("injection_date"),
                "injection_date_rationale": injected.get(
                    "injection_date_rationale"
                ),
                "expected_verdict": injected.get("expected_verdict"),
                "plot_id": injected.get("plot_id"),
                "plot_dir": str(plot_dir),
            }
        )

        audit_output = io.StringIO()
        with contextlib.redirect_stdout(audit_output), contextlib.redirect_stderr(
            audit_output
        ):
            audit_code = run_audit_main(
                [
                    "--plot",
                    str(injected["plot_json"]),
                    "--out-root",
                    str(out_root),
                ]
            )
        result["audit_exit_code"] = audit_code
        if audit_code != 0:
            tail = "\n".join(audit_output.getvalue().strip().splitlines()[-6:])
            raise RuntimeError(
                "run_audit exited %d%s"
                % (audit_code, (": " + tail) if tail else "")
            )

        bundle_dir = make_report._locate_bundle(plot_dir, "latest")
        if bundle_dir is None:
            raise RuntimeError("no provenance bundle was created")
        result["bundle_id"] = bundle_dir.name
        result["actual_verdict"] = _read_bundle_verdict(bundle_dir)

        report = make_report.build_report(
            str(plot_dir), bundle_dir.name, out_root=str(out_root)
        )
        result["report_exit_code"] = report.get("exit_code")
        if report.get("exit_code") == 1:
            raise RuntimeError(report.get("error") or "report failed")

        report_info = report.get("report_info") or {}
        report_dir = report.get("report_dir")
        result["bundle_sha256"] = report_info.get("bundle_sha256")
        result["report_dir"] = report_dir
        result["figures_status"] = report_info.get("figures_status")
        if report_dir:
            result["pdf"] = str(Path(report_dir) / "report.pdf")
            result["summary_json"] = str(Path(report_dir) / "summary.json")
            result["report_json"] = str(Path(report_dir) / "report.json")

        expected = result["expected_verdict"]
        actual = result["actual_verdict"]
        result["verdict_match"] = (
            None if expected is None else (expected == actual)
        )
    except Exception as exc:  # keep going: one bad entry must not stop the set
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
        print("  ERROR: %s" % result["error"], file=sys.stderr)
    finally:
        result["runtime_s"] = round(time.monotonic() - started, 2)

    if result["error"] is None:
        print(
            "  expected=%s actual=%s match=%s"
            % (
                result["expected_verdict"] or "n/a",
                result["actual_verdict"] or "n/a",
                (
                    "n/a"
                    if result["verdict_match"] is None
                    else ("yes" if result["verdict_match"] else "NO")
                ),
            )
        )
        if result["pdf"]:
            print("  report: %s" % result["pdf"])
    return result


def _render_markdown(index: Mapping[str, Any]) -> str:
    root = Path(str(index["out_root"]))
    lines = [
        "# GeoSpectra synthetic demo set",
        "",
        "Synthetic injected test cases.  These are idealised demonstrations, not",
        "real-world evidence and not a field determination.",
        "",
        "- Source plot: `%s`" % index["source_plot_id"],
        "- Source cache: `%s`" % index["source_cache_dir"],
        "- Generated: %s" % index["generated_utc"],
        "- Entries: %d (ok %d, errors %d, matches %d, mismatches %d, no-penalty %d)"
        % (
            index["n_entries"],
            index["n_ok"],
            index["n_errors"],
            index["n_matches"],
            index["n_mismatches"],
            index["n_no_penalty"],
        ),
        "",
        "| # | Entry | Scenario | Parameters | Injection date | Expected | Actual | Match | PDF |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for number, entry in enumerate(index["entries"], start=1):
        expected = entry.get("expected_verdict") or "n/a"
        actual = entry.get("actual_verdict") or "n/a"
        match = entry.get("verdict_match")
        match_text = "n/a" if match is None else ("yes" if match else "NO")
        if entry.get("error"):
            match_text = "ERROR"
        params = json.dumps(entry.get("parameters") or {}, sort_keys=True)
        params = params.replace("|", "\\|")
        pdf = _relative(entry.get("pdf"), root) or "-"
        lines.append(
            "| %d | %s | %s | `%s` | %s | %s | %s | %s | %s |"
            % (
                number,
                entry["id"],
                entry["scenario"],
                params,
                entry.get("injection_date") or "n/a",
                expected,
                actual,
                match_text,
                pdf,
            )
        )
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- Expected verdicts come from the injection harness truth file.",
            "- `n/a` means the harness has no guaranteed verdict for that",
            "  sensitivity-range entry, so no mismatch penalty is applied.",
            "- Report packages are written outside the provenance bundles so",
            "  `verify_bundle` remains valid.",
            "- Injected effects are spatially idealised; real-world detection",
            "  performance will be lower.",
            "",
        ]
    )
    return "\n".join(lines)


def run_demo_set(
    source_plot_json: str | Path,
    source_cache_dir: str | Path,
    out_root: str | Path,
    cfg: AuditConfig | None = None,
    dry_run: bool = False,
    max_runs: int | None = None,
    only: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Run (or plan) the demo set.  Returns the index dictionary."""
    if cfg is None:
        cfg = AuditConfig()
    source_plot_path = Path(source_plot_json)
    source_cache_path = Path(source_cache_dir)
    out_root_path = Path(out_root)
    plot = PlotInput.from_file(source_plot_path)
    scene_dates = _scene_dates(source_cache_path)
    plan = build_plan(only)
    if max_runs is not None:
        plan = plan[: max(0, int(max_runs))]

    if dry_run:
        print("GeoSpectra demo set (dry run)")
        print("  Source plot: %s" % plot.plot_id)
        print("  Source cache: %s" % source_cache_path)
        print("  Out root: %s" % out_root_path)
        print("  Entries: %d" % len(plan))
        preview = []
        for entry in plan:
            date_text = preview_injection_date(
                entry["injection_date"], plot, scene_dates
            )
            error = date_text if date_text.startswith("ERROR:") else None
            print(
                "  %-22s %-14s %-52s %s"
                % (
                    entry["id"],
                    entry["scenario"],
                    json.dumps(entry["parameters"], sort_keys=True),
                    date_text,
                )
            )
            preview.append(
                {
                    "id": entry["id"],
                    "scenario": entry["scenario"],
                    "parameters": dict(entry["parameters"]),
                    "injection_date_rule": entry["injection_date"],
                    "resolved_injection_date": None,
                    "preview": date_text,
                    "error": error,
                }
            )
        print("No files were written.")
        return {
            "schema_version": DEMO_SCHEMA_VERSION,
            "dry_run": True,
            "n_entries": len(plan),
            "entries": preview,
        }

    out_root_path.mkdir(parents=True, exist_ok=True)
    results = []
    for number, entry in enumerate(plan, start=1):
        results.append(
            _run_entry(
                entry,
                source_plot_path,
                source_cache_path,
                out_root_path,
                plot,
                scene_dates,
                cfg,
                number,
                len(plan),
            )
        )

    n_errors = sum(1 for entry in results if entry["error"])
    n_matches = sum(1 for entry in results if entry["verdict_match"] is True)
    n_mismatches = sum(1 for entry in results if entry["verdict_match"] is False)
    n_no_penalty = sum(
        1
        for entry in results
        if entry["error"] is None and entry["verdict_match"] is None
    )
    index = {
        "schema_version": DEMO_SCHEMA_VERSION,
        "generated_utc": _utc_now(),
        "source_plot_id": plot.plot_id,
        "source_plot": str(source_plot_path),
        "source_cache_dir": str(source_cache_path),
        "out_root": str(out_root_path),
        "n_entries": len(results),
        "n_ok": len(results) - n_errors,
        "n_errors": n_errors,
        "n_matches": n_matches,
        "n_mismatches": n_mismatches,
        "n_no_penalty": n_no_penalty,
        "entries": results,
        "notes": [
            "Synthetic injected test cases; idealised effects.",
            "Expected verdicts come from the injection harness truth file.",
            "No mismatch penalty when the harness expected verdict is null.",
            "Report packages are outside bundles so bundle verification stays valid.",
        ],
    }
    write_json_atomic(out_root_path / "demo_set.json", index)
    _write_text_atomic(out_root_path / "demo_set.md", _render_markdown(index))

    print(
        "Demo set: %d entries, %d ok, %d errors, %d matches, %d mismatches, "
        "%d no-penalty"
        % (
            index["n_entries"],
            index["n_ok"],
            index["n_errors"],
            index["n_matches"],
            index["n_mismatches"],
            index["n_no_penalty"],
        )
    )
    print("Index: %s" % (out_root_path / "demo_set.json"))
    print("Summary: %s" % (out_root_path / "demo_set.md"))
    return index


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.audit.demo_set",
        description=(
            "Run the fixed seven-entry synthetic demo set: inject, audit, "
            "bundle and build one PDF report per entry.  Fully offline."
        ),
    )
    parser.add_argument("--source-plot", required=True, help="Path to plot.json.")
    parser.add_argument(
        "--source-cache-dir",
        default=None,
        help="Phase 1 cache directory (default: resolve from the plot/config).",
    )
    parser.add_argument(
        "--cache-root",
        default=None,
        help="Cache root used when resolving --source-cache-dir (default: data/audit).",
    )
    parser.add_argument("--config", default=None, help="Optional JSON config override.")
    parser.add_argument(
        "--out-root",
        default=str(Path("data") / "audit" / "demo"),
        help="Demo root for injected plots and the index (default: data/audit/demo).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the plan without writing anything.",
    )
    parser.add_argument(
        "--max-runs", type=int, default=None, help="Maximum entries to run."
    )
    parser.add_argument(
        "--only",
        nargs="*",
        default=None,
        help="Only run entries whose id or scenario matches one of these values.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    source_cache_dir = args.source_cache_dir
    if source_cache_dir is None:
        source_cache_dir = _resolve_cache_dir(
            args.source_plot, args.cache_root, args.config
        )
    if not source_cache_dir:
        print(
            "Error: source cache not found; pass --source-cache-dir.",
            file=sys.stderr,
        )
        return 2

    try:
        cfg = load_config(args.config) if args.config else AuditConfig()
    except Exception as exc:
        print("Error loading config: %s" % exc, file=sys.stderr)
        return 2

    try:
        index = run_demo_set(
            args.source_plot,
            source_cache_dir,
            args.out_root,
            cfg=cfg,
            dry_run=args.dry_run,
            max_runs=args.max_runs,
            only=args.only,
        )
    except Exception as exc:
        print("Error running demo set: %s" % exc, file=sys.stderr)
        return 2

    if index.get("dry_run"):
        return 0
    return 0 if index.get("n_errors", 1) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
