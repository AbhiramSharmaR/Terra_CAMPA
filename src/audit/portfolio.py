"""Phase 5B item 5: portfolio runner.

Usage:
    python -m src.audit.portfolio --plots-dir data/audit/demo [--reuse]

Scans a directory of plot directories, makes sure each plot has a verified
report package (reusing valid ones when ``--reuse`` is set), aggregates the
frozen ``summary.json`` contracts, and renders a single overview figure.

Audit and report construction run in-process; the overview figure is rendered
by the same child-process worker used by ``make_report`` so matplotlib is
never imported in the parent.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from .cache import read_json, write_json_atomic
from .config import AuditConfig, load_config
from .report import make_report
from .report.figures import render_overview_figure
from .report.verify_report import verify_report
from .schemas import PlotInput

PORTFOLIO_SCHEMA_VERSION = "1.0"


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def _write_text_atomic(path: str | Path, text: str) -> None:
    import os
    import tempfile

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


def _relative(path: str | Path | None, root: Path) -> str | None:
    if not path:
        return None
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return Path(path).as_posix()


def discover_plots(plots_dir: str | Path) -> list[Path]:
    """Return plot directories under *plots_dir* (sorted by name).

    A directory is a plot when it contains ``plot.json``.  Passing a single
    plot directory is also supported.
    """
    root = Path(plots_dir)
    if not root.is_dir():
        raise FileNotFoundError("plots directory not found: %s" % root)
    if (root / "plot.json").is_file():
        return [root]
    plots = [
        candidate
        for candidate in root.iterdir()
        if candidate.is_dir() and (candidate / "plot.json").is_file()
    ]
    return sorted(plots, key=lambda path: path.name)


def _plot_identity(plot_dir: Path) -> dict[str, Any]:
    try:
        plot = PlotInput.from_file(plot_dir / "plot.json")
        return {
            "plot_id": plot.plot_id,
            "name": plot.name,
            "synthetic": bool(plot.synthetic),
        }
    except Exception:
        return {
            "plot_id": plot_dir.name,
            "name": plot_dir.name,
            "synthetic": None,
        }


def _latest_report(plot_dir: Path) -> tuple[Path, dict[str, Any]] | None:
    """Return the newest complete report package for a plot, if any."""
    reports_dir = plot_dir / "reports"
    if not reports_dir.is_dir():
        return None
    candidates: list[tuple[tuple[str, float], Path, dict[str, Any]]] = []
    for candidate in reports_dir.iterdir():
        if not candidate.is_dir():
            continue
        report_json = candidate / "report.json"
        summary_json = candidate / "summary.json"
        if not report_json.is_file() or not summary_json.is_file():
            continue
        try:
            info = read_json(report_json) or {}
            if not isinstance(info, dict):
                continue
            mtime = candidate.stat().st_mtime
        except Exception:
            continue
        key = (str(info.get("generated_utc") or ""), float(mtime))
        candidates.append((key, candidate, info))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    _key, report_dir, report_info = candidates[-1]
    return report_dir, report_info


def _ensure_report(
    plot_dir: Path,
    plots_root: Path,
    cfg: AuditConfig,
    reuse: bool,
) -> dict[str, Any]:
    """Return a verified report package, reusing or rebuilding as needed."""
    if reuse:
        latest = _latest_report(plot_dir)
        if latest is not None:
            report_dir, report_info = latest
            try:
                problems = verify_report(str(report_dir))
            except Exception as exc:
                problems = ["verify_report error: %s" % exc]
            if not problems:
                summary_path = report_dir / "summary.json"
                summary = read_json(summary_path) if summary_path.is_file() else None
                if isinstance(summary, dict):
                    provenance = summary.get("provenance") or {}
                    return {
                        "report_dir": str(report_dir),
                        "report_info": report_info,
                        "summary": summary,
                        "bundle_id": report_info.get("bundle_id")
                        or provenance.get("bundle_id"),
                        "bundle_sha256": report_info.get("bundle_sha256")
                        or provenance.get("bundle_sha256"),
                        "reused": True,
                        "audit_exit_code": None,
                        "report_exit_code": None,
                    }

    from .run_audit import main as run_audit_main

    audit_output = io.StringIO()
    with contextlib.redirect_stdout(audit_output), contextlib.redirect_stderr(
        audit_output
    ):
        audit_code = run_audit_main(
            [
                "--plot",
                str(plot_dir / "plot.json"),
                "--out-root",
                str(plots_root),
            ]
        )
    if audit_code != 0:
        tail = "\n".join(audit_output.getvalue().strip().splitlines()[-6:])
        raise RuntimeError(
            "run_audit exited %d%s"
            % (audit_code, (": " + tail) if tail else "")
        )

    report = make_report.build_report(
        str(plot_dir), "latest", out_root=str(plots_root)
    )
    if report.get("exit_code") == 1:
        raise RuntimeError(report.get("error") or "report failed")
    report_dir = Path(str(report.get("report_dir")))
    report_info = report.get("report_info") or {}
    summary = report.get("summary")
    if not isinstance(summary, dict):
        summary_path = report_dir / "summary.json"
        summary = read_json(summary_path) if summary_path.is_file() else None
    if not isinstance(summary, dict):
        raise RuntimeError("report did not produce summary.json")
    provenance = summary.get("provenance") or {}
    return {
        "report_dir": str(report_dir),
        "report_info": report_info,
        "summary": summary,
        "bundle_id": report_info.get("bundle_id") or provenance.get("bundle_id"),
        "bundle_sha256": report_info.get("bundle_sha256")
        or provenance.get("bundle_sha256"),
        "reused": False,
        "audit_exit_code": audit_code,
        "report_exit_code": report.get("exit_code"),
    }


def _empty_entry(identity: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "plot_id": identity.get("plot_id"),
        "name": identity.get("name"),
        "synthetic": identity.get("synthetic"),
        "verdict_state": None,
        "confidence": None,
        "confidence_label": None,
        "headline": None,
        "bundle_id": None,
        "bundle_sha256": None,
        "report_dir": None,
        "pdf": None,
        "summary_json": None,
        "report_json": None,
        "figures_status": None,
        "reused": False,
        "error": None,
    }


def _entry_from_package(
    identity: Mapping[str, Any],
    ensured: Mapping[str, Any],
) -> dict[str, Any]:
    summary = ensured.get("summary") or {}
    plot_section = summary.get("plot") or {}
    verdict = summary.get("verdict") or {}
    report_dir = ensured.get("report_dir")
    entry = _empty_entry(identity)
    entry.update(
        {
            "plot_id": plot_section.get("id") or identity.get("plot_id"),
            "name": plot_section.get("name") or identity.get("name"),
            "synthetic": plot_section.get(
                "synthetic", identity.get("synthetic")
            ),
            "verdict_state": verdict.get("state"),
            "confidence": verdict.get("confidence"),
            "confidence_label": verdict.get("confidence_label"),
            "headline": verdict.get("headline"),
            "bundle_id": ensured.get("bundle_id"),
            "bundle_sha256": ensured.get("bundle_sha256"),
            "report_dir": report_dir,
            "figures_status": (ensured.get("report_info") or {}).get(
                "figures_status"
            ),
            "reused": bool(ensured.get("reused")),
        }
    )
    if report_dir:
        entry["pdf"] = str(Path(report_dir) / "report.pdf")
        entry["summary_json"] = str(Path(report_dir) / "summary.json")
        entry["report_json"] = str(Path(report_dir) / "report.json")
    return entry


def _render_markdown(index: Mapping[str, Any]) -> str:
    root = Path(str(index["plots_dir"]))
    lines = [
        "# GeoSpectra portfolio overview",
        "",
        "Synthetic injected entries may be included.  These are demonstrations,",
        "not real-world evidence.",
        "",
        "- Plots: %d (ok %d, errors %d)"
        % (index["n_plots"], index["n_ok"], index["n_errors"]),
        "- Synthetic entries: %d" % index["n_synthetic"],
        "- Reused report packages: %d" % index["n_reused"],
        "- Overview figure: %s" % index["overview_status"],
        "",
    ]
    if index.get("overview_png"):
        lines.append(
            "[Portfolio overview figure](%s)"
            % _relative(index["overview_png"], Path(str(index["out_dir"])))
        )
        lines.append("")
    if index.get("state_counts"):
        lines.append("## Verdict states")
        lines.append("")
        for state in sorted(index["state_counts"]):
            lines.append("- `%s`: %d" % (state, index["state_counts"][state]))
        lines.append("")
    lines.extend(
        [
            "| Plot | Name | Synthetic | Verdict | Confidence | Source | Report |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for entry in index["entries"]:
        confidence = entry.get("confidence")
        confidence_text = (
            "n/a" if confidence is None else "%.2f" % float(confidence)
        )
        source = "ERROR" if entry.get("error") else (
            "reused" if entry.get("reused") else "rebuilt"
        )
        report = _relative(entry.get("pdf"), root) or "-"
        lines.append(
            "| %s | %s | %s | %s | %s | %s | %s |"
            % (
                entry.get("plot_id") or "-",
                entry.get("name") or "-",
                "yes" if entry.get("synthetic") else "no",
                entry.get("verdict_state") or "n/a",
                confidence_text,
                source,
                report,
            )
        )
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- Valid report packages were reused when `--reuse` was set; missing",
            "  or invalid packages were rebuilt with `run_audit` and `make_report`.",
            "- The overview figure is a standalone PNG; each row links to its",
            "  per-plot PDF report in the table above.",
            "- Synthetic entries are injected demonstrations; real-world",
            "  detection performance will be lower.",
            "",
        ]
    )
    return "\n".join(lines)


def run_portfolio(
    plots_dir: str | Path,
    out_dir: str | Path | None = None,
    cfg: AuditConfig | None = None,
    reuse: bool = False,
    make_figures: bool = True,
    max_plots: int | None = None,
) -> dict[str, Any]:
    """Build the portfolio index and overview for *plots_dir*."""
    if cfg is None:
        cfg = AuditConfig()
    plots_root = Path(plots_dir).resolve()
    out_root = Path(out_dir).resolve() if out_dir else plots_root / "portfolio"
    plots = discover_plots(plots_root)
    if max_plots is not None:
        plots = plots[: max(0, int(max_plots))]
    out_root.mkdir(parents=True, exist_ok=True)

    entries: list[dict[str, Any]] = []
    for number, plot_dir in enumerate(plots, start=1):
        identity = _plot_identity(plot_dir)
        print("[%d/%d] %s" % (number, len(plots), plot_dir.name))
        try:
            ensured = _ensure_report(plot_dir, plots_root, cfg, reuse)
            entry = _entry_from_package(identity, ensured)
        except Exception as exc:
            entry = _empty_entry(identity)
            entry["error"] = "%s: %s" % (type(exc).__name__, exc)
            print("  ERROR: %s" % entry["error"], file=sys.stderr)
        entries.append(entry)
        if entry["error"] is None:
            print(
                "  verdict=%s confidence=%s source=%s"
                % (
                    entry["verdict_state"] or "n/a",
                    "n/a"
                    if entry["confidence"] is None
                    else "%.2f" % float(entry["confidence"]),
                    "reused" if entry["reused"] else "rebuilt",
                )
            )

    state_counts: dict[str, int] = {}
    for entry in entries:
        if entry["error"]:
            continue
        state = str(entry["verdict_state"] or "unknown")
        state_counts[state] = state_counts.get(state, 0) + 1

    overview_png = None
    overview_status = "skipped"
    if make_figures:
        rows = [
            {
                "plot_id": entry["plot_id"],
                "name": entry["name"],
                "state": entry["verdict_state"] or "unknown",
                "confidence": entry["confidence"],
                "synthetic": bool(entry["synthetic"]),
            }
            for entry in entries
            if entry["error"] is None
        ]
        png_path, warnings = render_overview_figure(
            out_root / "portfolio_overview.png", rows=rows
        )
        if png_path is not None:
            overview_png = str(png_path)
            overview_status = "ok"
        else:
            detail = warnings[-1] if warnings else "CHART_FAILED"
            overview_status = "failed: %s" % detail
            print("Warning: %s" % overview_status, file=sys.stderr)

    n_errors = sum(1 for entry in entries if entry["error"])
    index = {
        "schema_version": PORTFOLIO_SCHEMA_VERSION,
        "generated_utc": _utc_now(),
        "plots_dir": str(plots_root),
        "out_dir": str(out_root),
        "n_plots": len(entries),
        "n_ok": len(entries) - n_errors,
        "n_errors": n_errors,
        "n_synthetic": sum(1 for entry in entries if entry["synthetic"]),
        "n_reused": sum(1 for entry in entries if entry["reused"]),
        "state_counts": state_counts,
        "overview_png": overview_png,
        "overview_status": overview_status,
        "entries": entries,
        "notes": [
            "Valid report packages are reused when --reuse is set.",
            "Missing or invalid packages are rebuilt with run_audit and make_report.",
            "The overview figure is a standalone PNG; per-plot reports are PDFs.",
            "Synthetic entries are injected demonstrations, not real-world evidence.",
        ],
    }
    write_json_atomic(out_root / "portfolio.json", index)
    _write_text_atomic(out_root / "portfolio.md", _render_markdown(index))

    print(
        "Portfolio: %d plots, %d ok, %d errors, %d synthetic, %d reused"
        % (
            index["n_plots"],
            index["n_ok"],
            index["n_errors"],
            index["n_synthetic"],
            index["n_reused"],
        )
    )
    print("Index: %s" % (out_root / "portfolio.json"))
    print("Summary: %s" % (out_root / "portfolio.md"))
    if overview_png:
        print("Overview: %s" % overview_png)
    return index


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.audit.portfolio",
        description=(
            "Build a portfolio index and overview figure from a directory of "
            "plot reports.  Reuses valid reports with --reuse.  Fully offline."
        ),
    )
    parser.add_argument(
        "--plots-dir",
        required=True,
        help="Directory containing plot directories (each with plot.json).",
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help="Output directory (default: <plots-dir>/portfolio).",
    )
    parser.add_argument("--config", default=None, help="Optional JSON config override.")
    parser.add_argument(
        "--reuse",
        action="store_true",
        help="Reuse valid report packages; rebuild only missing or invalid ones.",
    )
    parser.add_argument(
        "--no-figures",
        action="store_true",
        help="Skip the overview figure.",
    )
    parser.add_argument(
        "--max-plots", type=int, default=None, help="Maximum plots to include."
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config) if args.config else AuditConfig()
    except Exception as exc:
        print("Error loading config: %s" % exc, file=sys.stderr)
        return 2
    try:
        index = run_portfolio(
            args.plots_dir,
            args.out_dir,
            cfg=cfg,
            reuse=args.reuse,
            make_figures=not args.no_figures,
            max_plots=args.max_plots,
        )
    except Exception as exc:
        print("Error building portfolio: %s" % exc, file=sys.stderr)
        return 2
    return 0 if index["n_errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
