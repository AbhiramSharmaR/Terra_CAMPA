"""Phase 5B one-page PDF audit report CLI.

Usage:
    python -m src.audit.report.make_report --plot-dir data/audit/<plot_id>
        [--bundle <bundle_id>|latest] [--out-root DIR]

The report is written OUTSIDE the hashed bundle so that ``verify_bundle``
stays valid:

    <plot-dir>/reports/<bundle_id>/report.pdf
    <plot-dir>/reports/<bundle_id>/summary.json
    <plot-dir>/reports/<bundle_id>/report.json

Exit codes: 0 OK, 1 usage/error, 2 the bundle failed verification (the report
is still produced with a prominent red banner).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas as canvas_module
from reportlab.pdfbase.pdfmetrics import stringWidth

from . import summary as summary_module
from .figures import (
    render_did_figure,
    render_map_figure,
    render_trajectory_figure,
)
from ..cache import read_json
from ..provenance import verify_bundle

PAGE_WIDTH, PAGE_HEIGHT = A4  # 595.27 x 841.89 points
MARGIN = 28.0
BOTTOM_LIMIT = 40.0

_STATE_COLOURS = {
    "on_track": "#2e7d32",
    "needs_field_verification": "#b26a00",
    "likely_non_compliant": "#c62828",
}

_FOOTER_LINE_1 = (
    "Decision support for inspector triage, not a legal determination or a "
    "replacement for field inspection."
)
_FOOTER_LINE_2 = (
    "Sentinel-2 at 10 m cannot resolve individual saplings, so early-year "
    "results are a greening trajectory against matched control, not a forest "
    "classification."
)

_FORBIDDEN_WORDS = ("forest", "survival")
_LEGAL_TERMS = ("legal determination", "court", "liable", "non-compliance",
                "compliant", "compliance", "guilty", "verdict", "illegal")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".rep_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    data = json.dumps(
        payload, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False
    ).encode("utf-8")
    _write_bytes_atomic(path, data)


def _resolve_plot_dir(plot_dir: str, out_root: str) -> Path:
    path = Path(plot_dir)
    if not path.is_absolute():
        path = Path(out_root) / path
    return path


def _locate_bundle(plot_dir: Path, bundle_id: str) -> Path | None:
    bundles_dir = plot_dir / "bundles"
    if not bundles_dir.is_dir():
        return None
    if bundle_id != "latest":
        candidate = bundles_dir / bundle_id
        return candidate if candidate.is_dir() else None
    # Newest bundle by provenance generated_utc, then mtime.
    best: Path | None = None
    best_key: tuple[Any, ...] | None = None
    for candidate in sorted(bundles_dir.iterdir()):
        if not candidate.is_dir():
            continue
        provenance = candidate / "provenance.json"
        key: tuple[Any, ...] = (0, 0.0)
        if provenance.is_file():
            try:
                prov = read_json(provenance) or {}
                key = (1, str(prov.get("generated_utc") or ""))
            except Exception:
                pass
        try:
            mtime = candidate.stat().st_mtime_ns
        except OSError:
            mtime = 0.0
        key = (key[0], key[1], float(mtime))
        if best_key is None or key > best_key:
            best, best_key = candidate, key
    return best


def _read_csv_rows(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.is_file():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _figure_data(plot_dir: Path, bundle_dir: Path, summary: dict[str, Any]) -> dict[str, Any]:
    """Collect the data needed to render the three figures."""
    analysis_manifest = read_json(bundle_dir / "analysis_manifest.json") if (
        bundle_dir / "analysis_manifest.json"
    ).is_file() else None
    analysis_dir: Path | None = None
    if analysis_manifest and analysis_manifest.get("analysis_key"):
        analysis_dir = plot_dir / "analysis" / str(analysis_manifest["analysis_key"])

    key_metrics = summary.get("key_metrics") or {}
    latest_season = key_metrics.get("latest_season")

    # Map figure inputs.
    composite_tif = None
    if analysis_dir and latest_season is not None:
        candidate = analysis_dir / "composites" / ("season_%d.tif" % int(latest_season))
        if candidate.is_file():
            composite_tif = candidate
    boundary_geojson = bundle_dir / "boundary.geojson"
    if not boundary_geojson.is_file():
        boundary_geojson = None
    control_tif = None
    if analysis_dir:
        candidate = analysis_dir / "control" / "control_pixels.tif"
        if candidate.is_file():
            control_tif = candidate
    changes_geojson = None
    for candidate in (bundle_dir / "changes.geojson", analysis_dir / "changes" / "changes.geojson" if analysis_dir else None):
        if candidate and candidate.is_file():
            changes_geojson = candidate
            break

    # Trajectory figure inputs from the bundled annual summary.
    trajectory_rows: list[dict[str, Any]] = []
    for row in _read_csv_rows(bundle_dir / "annual_summary.csv"):
        region = (row.get("region") or "").strip()
        if region not in ("plot", "control"):
            continue
        try:
            ndvi = float(row.get("ndvi_mean") or "")
        except (TypeError, ValueError):
            ndvi = None
        trajectory_rows.append({
            "season_year": row.get("season_year"),
            "season_start": row.get("season_start") or None,
            "season_end": row.get("season_end") or None,
            "is_baseline": str(row.get("is_baseline") or "").strip() == "True",
            "region": region,
            "ndvi_mean": ndvi,
        })

    planting_start_date = None
    plot_json = read_json(bundle_dir / "plot.json") if (bundle_dir / "plot.json").is_file() else None
    if isinstance(plot_json, Mapping):
        planting_start_date = plot_json.get("plantation_start_date")

    # DiD figure inputs.
    did_rows: list[dict[str, Any]] = []
    for row in _read_csv_rows(bundle_dir / "did_seasons.csv"):
        try:
            did_rows.append({
                "season_year": row.get("season_year"),
                "did": float(row["did"]) if row.get("did") not in (None, "") else None,
                "ci_low": float(row["ci_low"]) if row.get("ci_low") not in (None, "") else None,
                "ci_high": float(row["ci_high"]) if row.get("ci_high") not in (None, "") else None,
            })
        except (TypeError, ValueError):
            continue

    placebo_rows: list[dict[str, Any]] = []
    placebo_summary = read_json(bundle_dir / "placebo_summary.json") if (
        bundle_dir / "placebo_summary.json"
    ).is_file() else None
    if isinstance(placebo_summary, Mapping):
        p_seasons = placebo_summary.get("seasons") or {}
        if isinstance(p_seasons, Mapping):
            for year, stats in p_seasons.items():
                if not isinstance(stats, Mapping) or not stats.get("available"):
                    continue
                robust = stats.get("robust") or {}
                if not isinstance(robust, Mapping):
                    continue
                try:
                    placebo_rows.append({
                        "season_year": year,
                        "p05": float(robust.get("p05")),
                        "p95": float(robust.get("p95")),
                    })
                except (TypeError, ValueError):
                    continue

    return {
        "analysis_dir": str(analysis_dir) if analysis_dir else None,
        "map": {
            "composite_tif": str(composite_tif) if composite_tif else None,
            "boundary_geojson": str(boundary_geojson) if boundary_geojson else None,
            "control_tif": str(control_tif) if control_tif else None,
            "changes_geojson": str(changes_geojson) if changes_geojson else None,
            "season_year": latest_season,
        },
        "trajectory": {
            "rows": trajectory_rows,
            "plantation_start_date": planting_start_date,
        },
        "did": {
            "rows": did_rows,
            "placebo": placebo_rows,
        },
    }


# ---------------------------------------------------------------------------
# PDF text model
# ---------------------------------------------------------------------------

def _wrap(text: str, font: str, size: float, max_width: float) -> list[str]:
    """Wrap *text* to *max_width*; oversized words are clipped."""
    words = str(text).split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = (current + " " + word).strip()
        if stringWidth(trial, font, size) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
        if stringWidth(current, font, size) > max_width:
            # Single word too wide: clip it greedily.
            clipped = current
            while clipped and stringWidth(clipped + "...", font, size) > max_width:
                clipped = clipped[:-1]
            lines.append(clipped + "..." if clipped else "...")
            current = ""
    if current:
        lines.append(current)
    return lines or [""]


def _draw_block(
    c: canvas_module.Canvas,
    x: float,
    y_top: float,
    text: str,
    font: str,
    size: float,
    max_width: float,
    line_height: float,
    texts: list[str],
    colour: str | None = None,
) -> float:
    """Draw wrapped text; return the y-top of the next free slot."""
    if colour:
        c.setFillColor(colour)
    else:
        c.setFillColorRGB(0, 0, 0)
    c.setFont(font, size)
    y = y_top
    for line in _wrap(text, font, size, max_width):
        c.drawString(x, y, line)
        texts.append(line)
        y -= line_height
    c.setFillColorRGB(0, 0, 0)
    return y


# ---------------------------------------------------------------------------
# Report composition
# ---------------------------------------------------------------------------

def _claims_safe(text: str) -> str:
    """Strip forbidden/legal wording from generated text (defensive)."""
    cleaned = text
    for word in _FORBIDDEN_WORDS + _LEGAL_TERMS:
        cleaned = cleaned.replace(word, "[term removed]")
    return cleaned


def build_report(
    plot_dir: str,
    bundle_id: str = "latest",
    out_root: str = str(Path("data") / "audit"),
    texts: list[str] | None = None,
) -> dict[str, Any]:
    """Build the one-page report package for one bundle.

    Returns a dict with ``exit_code``, ``bundle_failed``, ``bundle_dir``,
    ``report_dir``, ``summary`` and ``report_info``.
    """
    if texts is None:
        texts = []
    plot_dir_path = _resolve_plot_dir(plot_dir, out_root)
    reports_root = plot_dir_path / "reports"

    bundle_dir = _locate_bundle(plot_dir_path, bundle_id)
    bundle_failed = False
    verification_problems: list[str] = []
    report_dir: Path | None = None
    summary: dict[str, Any] | None = None
    bundle_sha256 = None

    if bundle_dir is None:
        return {
            "exit_code": 1,
            "bundle_failed": False,
            "error": "no bundle found for plot %r (bundle %r)"
            % (plot_dir_path, bundle_id),
        }

    # --- 1. Verify the bundle first.  A failure still produces a report. ---
    verification_problems = verify_bundle(bundle_dir)
    bundle_failed = bool(verification_problems)

    provenance = read_json(bundle_dir / "provenance.json") if (
        bundle_dir / "provenance.json"
    ).is_file() else {}
    if isinstance(provenance, Mapping):
        bundle_sha256 = provenance.get("bundle_sha256")

    summary = summary_module.build_summary(bundle_dir)

    # --- 2. Render figures (isolated child processes). ------------------
    figure_data = _figure_data(plot_dir_path, bundle_dir, summary or {})
    report_dir = reports_root / str(bundle_dir.name)
    figures_dir = report_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    figure_results: dict[str, dict[str, Any]] = {}
    for kind, spec in (("map", figure_data["map"]),
                       ("trajectory", figure_data["trajectory"]),
                       ("did", figure_data["did"])):
        out_png = figures_dir / ("%s.png" % kind)
        if kind == "map":
            png_path, warnings = render_map_figure(
                out_png,
                composite_tif=spec.get("composite_tif"),
                boundary_geojson=spec.get("boundary_geojson"),
                control_tif=spec.get("control_tif"),
                changes_geojson=spec.get("changes_geojson"),
                season_year=spec.get("season_year"),
            )
        elif kind == "trajectory":
            png_path, warnings = render_trajectory_figure(
                out_png, rows=spec.get("rows") or [],
                plantation_start_date=spec.get("plantation_start_date"),
            )
        else:
            png_path, warnings = render_did_figure(
                out_png, rows=spec.get("rows") or [],
                placebo=spec.get("placebo") or [],
            )
        figure_results[kind] = {
            "path": "figures/%s.png" % kind if png_path else None,
            "warnings": warnings,
        }

    # --- 3. Compose the one-page PDF ------------------------------------
    pdf_path = report_dir / "report.pdf"
    c = canvas_module.Canvas(str(pdf_path), pagesize=(PAGE_WIDTH, PAGE_HEIGHT))
    c.setTitle("GeoSpectra audit report: %s" % (summary.get("plot_id") or ""))
    c.setAuthor("GeoSpectra audit")

    def page_text(text: str) -> None:
        texts.append(text)

    cursor = PAGE_HEIGHT - MARGIN

    # Top bar: plot name + id and date.
    plot_id = summary.get("plot_id") or ""
    name = summary.get("name") or plot_id
    generated = summary.get("generated_utc") or _utc_now()
    cursor = _draw_block(
        c, MARGIN, cursor, str(name), "Helvetica-Bold", 12.5,
        PAGE_WIDTH - 2 * MARGIN, 15.0, texts,
    )
    cursor -= 2.0
    id_line = "%s | report generated %s UTC" % (plot_id, generated[:10])
    cursor = _draw_block(
        c, MARGIN, cursor, id_line, "Helvetica", 7.5,
        PAGE_WIDTH - 2 * MARGIN, 9.5, texts,
    )
    cursor -= 6.0

    # Synthetic banner or source note.
    synthetic = bool(summary.get("synthetic"))
    if synthetic:
        banner_text = "SYNTHETIC / INJECTED TEST CASE"
        injection = summary.get("injection") or {}
        detail_parts: list[str] = []
        if injection.get("name"):
            detail_parts.append("scenario: %s" % injection.get("name"))
        if isinstance(injection.get("parameters"), Mapping) and injection.get("parameters"):
            params = ", ".join(
                "%s=%s" % (k, v) for k, v in sorted(injection["parameters"].items())
            )
            detail_parts.append("parameters: {%s}" % params)
        banner_text = banner_text + (" - " + "; ".join(detail_parts) if detail_parts else "")
        banner_text = _claims_safe(banner_text)
        c.setFillColorRGB(1.0, 0.94, 0.94)
        c.rect(MARGIN, cursor - 20.0, PAGE_WIDTH - 2 * MARGIN, 20.0, stroke=0, fill=1)
        c.setStrokeColorRGB(0.8, 0.2, 0.2)
        c.rect(MARGIN, cursor - 20.0, PAGE_WIDTH - 2 * MARGIN, 20.0, stroke=1, fill=0)
        c.setFillColorRGB(0.8, 0.2, 0.2)
        c.setFont("Helvetica-Bold", 8.5)
        c.drawString(MARGIN + 6.0, cursor - 15.0, _wrap(banner_text, "Helvetica-Bold", 8.5,
                           PAGE_WIDTH - 2 * MARGIN - 12.0)[0])
        texts.append(banner_text)
        cursor -= 28.0
    else:
        source_note = summary.get("source_note") or ""
        if source_note:
            cursor = _draw_block(c, MARGIN, cursor, "Source: %s" % _claims_safe(str(source_note)),
                                 "Helvetica-Oblique", 7.5, PAGE_WIDTH - 2 * MARGIN, 9.5, texts)
            cursor -= 4.0
        plot_json = read_json(bundle_dir / "plot.json") if (
            bundle_dir / "plot.json"
        ).is_file() else None
        planting = None
        if isinstance(plot_json, Mapping):
            planting = plot_json.get("plantation_start_date")
        if planting:
            cursor = _draw_block(c, MARGIN, cursor,
                                 "Planting date: %s (as recorded in plot.json)" % str(planting),
                                 "Helvetica", 7.5, PAGE_WIDTH - 2 * MARGIN, 9.5, texts)
            cursor -= 4.0
        cursor -= 4.0

    # --- Bundle verification banner -------------------------------------
    if bundle_failed:
        failure_h = 28.0
        c.setFillColorRGB(1.0, 0.90, 0.90)
        c.rect(MARGIN, cursor - failure_h, PAGE_WIDTH - 2 * MARGIN,
               failure_h, stroke=0, fill=1)
        c.setStrokeColorRGB(0.8, 0.1, 0.1)
        c.setLineWidth(1.2)
        c.rect(MARGIN, cursor - failure_h, PAGE_WIDTH - 2 * MARGIN,
               failure_h, stroke=1, fill=0)
        c.setFillColorRGB(0.7, 0.0, 0.0)
        c.setFont("Helvetica-Bold", 8.5)
        c.drawString(MARGIN + 6.0, cursor - 11.0,
                     "BUNDLE VERIFICATION FAILED - DO NOT USE FOR DECISIONS")
        texts.append("BUNDLE VERIFICATION FAILED - DO NOT USE FOR DECISIONS")
        detail = "; ".join(str(p) for p in verification_problems[:2])
        if detail:
            c.setFont("Helvetica", 6.5)
            c.drawString(MARGIN + 6.0, cursor - 21.0,
                         _wrap(detail, "Helvetica", 6.5,
                               PAGE_WIDTH - 2 * MARGIN - 12.0)[0])
        c.setFillColorRGB(0, 0, 0)
        cursor -= failure_h + 6.0

    # --- Verdict block --------------------------------------------------
    verdict = summary.get("verdict") or {}
    state = verdict.get("state") or "needs_field_verification"
    confidence = verdict.get("confidence")
    confidence_label = verdict.get("confidence_label") or "not_applicable"
    headline = _claims_safe(str(verdict.get("headline") or ""))
    badge_colour = _STATE_COLOURS.get(state, "#666666")

    badge_x = MARGIN
    badge_w = 118.0
    badge_h = 52.0
    c.setFillColorRGB(0.93, 0.93, 0.93)
    c.roundRect(badge_x, cursor - badge_h, badge_w, badge_h, 5.0, stroke=1, fill=1)
    c.setFillColorRGB(0, 0, 0)
    c.setStrokeColorRGB(0.4, 0.4, 0.4)
    c.roundRect(badge_x, cursor - badge_h, badge_w, badge_h, 5.0, stroke=1, fill=0)
    # Coloured state chip: colour plus text (never colour alone).
    chip_h = 18.0
    c.setFillColor(_parse_colour(badge_colour))
    c.roundRect(badge_x + 8.0, cursor - 12.0 - chip_h, badge_w - 16.0, chip_h, 4.0,
                stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-Bold", 9.0)
    state_text = str(state).replace("_", " ").title()
    c.drawCentredString(badge_x + badge_w / 2.0, cursor - 12.0 - chip_h / 2.0 - 2.5,
                        state_text)
    texts.append(state_text)
    c.setFillColorRGB(0, 0, 0)

    info_x = badge_x + badge_w + 14.0
    info_max_w = PAGE_WIDTH - MARGIN - info_x
    cursor = _draw_block(c, info_x, cursor, headline, "Helvetica-Bold", 8.5,
                         info_max_w, 10.5, texts)
    if verdict.get("state") in ("on_track", "likely_non_compliant"):
        strength_line = "evidence strength: %s (not a probability)" % (
            str(confidence_label).lower() if confidence_label else "unknown")
    else:
        strength_line = "confidence not applicable"
    cursor = _draw_block(c, info_x, cursor - 2.0, strength_line, "Helvetica", 7.5,
                         info_max_w, 9.5, texts)
    cursor -= 10.0

    # --- Figures row ----------------------------------------------------
    figure_slot_h = 168.0
    map_y = cursor - figure_slot_h
    map_result = figure_results["map"]
    if map_result.get("path"):
        c.drawImage(str(report_dir / map_result["path"]), MARGIN, map_y,
                    262.0, figure_slot_h, preserveAspectRatio=True, anchor="nw")
    else:
        _placeholder_box(c, MARGIN, map_y, 262.0, figure_slot_h,
                         "MAP CHART_FAILED", map_result.get("warnings") or [])
        texts.append("MAP FIGURE CHART_FAILED")
    traj_result = figure_results["trajectory"]
    traj_x = MARGIN + 274.0
    if traj_result.get("path"):
        c.drawImage(str(report_dir / traj_result["path"]), traj_x, map_y,
                    262.0, figure_slot_h, preserveAspectRatio=True, anchor="nw")
    else:
        _placeholder_box(c, traj_x, map_y, 262.0, figure_slot_h,
                         "TRAJECTORY CHART_FAILED", traj_result.get("warnings") or [])
        texts.append("TRAJECTORY FIGURE CHART_FAILED")
    cursor = map_y - 8.0

    # --- DiD figure -----------------------------------------------------
    did_y = cursor - 112.0
    did_result = figure_results["did"]
    if did_result.get("path"):
        c.drawImage(str(report_dir / did_result["path"]), MARGIN, did_y,
                    PAGE_WIDTH - 2 * MARGIN, 112.0, preserveAspectRatio=True, anchor="nw")
    else:
        _placeholder_box(c, MARGIN, did_y, PAGE_WIDTH - 2 * MARGIN, 112.0,
                         "DiD CHART_FAILED", did_result.get("warnings") or [])
        texts.append("DiD FIGURE CHART_FAILED")
    cursor = did_y - 10.0

    # --- Evidence table -------------------------------------------------
    evidence = verdict.get("evidence") or []
    if not isinstance(evidence, list):
        evidence = []
    cursor = _draw_block(c, MARGIN, cursor, "Evidence", "Helvetica-Bold", 8.0,
                         PAGE_WIDTH - 2 * MARGIN, 10.0, texts)
    cursor -= 3.0
    col_statement = 300.0
    col_value = 130.0
    col_supports = PAGE_WIDTH - 2 * MARGIN - col_statement - col_value
    row_h = 12.5
    max_rows = 6
    table_top = cursor
    for index, item in enumerate(evidence[:max_rows]):
        if not isinstance(item, Mapping):
            continue
        statement = _claims_safe(str(item.get("statement") or ""))
        value = item.get("value")
        value_text = "" if value is None else _claims_safe(_format_value(value))
        supports = str(item.get("supports") or "context")
        row_y = table_top - index * row_h
        if row_y - row_h < BOTTOM_LIMIT:
            cursor = _draw_block(c, MARGIN, cursor - index * row_h,
                                 "... %d more evidence items ..." % (len(evidence) - index),
                                 "Helvetica-Oblique", 7.0, PAGE_WIDTH - 2 * MARGIN, 9.0, texts)
            break
        c.setStrokeColorRGB(0.7, 0.7, 0.7)
        c.rect(MARGIN, row_y - row_h, col_statement, row_h, stroke=1, fill=0)
        c.rect(MARGIN + col_statement, row_y - row_h, col_value, row_h, stroke=1, fill=0)
        c.rect(MARGIN + col_statement + col_value, row_y - row_h, col_supports, row_h,
               stroke=1, fill=0)
        c.setFont("Helvetica", 6.8)
        c.drawString(MARGIN + 3.0, row_y - row_h + 3.0, _wrap(statement, "Helvetica", 6.8,
                           col_statement - 6.0)[0])
        texts.append(statement)
        c.drawString(MARGIN + col_statement + 3.0, row_y - row_h + 3.0,
                     _wrap(value_text, "Helvetica", 6.8, col_value - 6.0)[0])
        texts.append(value_text)
        supports_colour = _STATE_COLOURS.get(supports, "#666666") if supports in (
            "on_track", "non_compliant") else None
        c.setFillColor(_parse_colour(supports_colour) if supports_colour else RGB(0, 0, 0))
        c.drawString(MARGIN + col_statement + col_value + 3.0, row_y - row_h + 3.0,
                     supports.replace("_", " ").title())
        texts.append(supports)
        c.setFillColorRGB(0, 0, 0)
    cursor = table_top - min(len(evidence), max_rows) * row_h - 4.0

    # --- Key-numbers strip ----------------------------------------------
    boundary = summary.get("boundary") or {}
    key_metrics = summary.get("key_metrics") or {}
    area = boundary.get("area_ha")
    change_area = key_metrics.get("change_area_ha_by_class") or {}
    change_total = 0.0
    if isinstance(change_area, Mapping):
        for v in change_area.values():
            try:
                change_total += float(v)
            except (TypeError, ValueError):
                pass
    strip_parts = [
        "area: %s ha" % _format_number(area, 2),
        "seasons: %s" % key_metrics.get("n_post_seasons"),
        "control: %s" % (key_metrics.get("control_quality") or "-"),
        "change: %.3f ha by class" % change_total,
    ]
    cursor = _draw_block(c, MARGIN, cursor, " | ".join(strip_parts),
                         "Helvetica-Bold", 7.5, PAGE_WIDTH - 2 * MARGIN, 9.5, texts)
    cursor -= 10.0

    # --- Provenance box -------------------------------------------------
    box_h = 78.0
    c.setStrokeColorRGB(0.5, 0.5, 0.5)
    c.roundRect(MARGIN, cursor - box_h, PAGE_WIDTH - 2 * MARGIN, box_h, 5.0,
                stroke=1, fill=0)
    qr_size = 50.0
    qr_x = PAGE_WIDTH - MARGIN - qr_size - 8.0
    qr_y = cursor - box_h + (box_h - qr_size) / 2.0
    # Draw QR code into a temp PNG via segno (imported lazily here).
    qr_payload = "geospectra:v1:%s:%s:%s" % (
        plot_id, str(bundle_dir.name), str(bundle_sha256 or ""),
    )
    texts.append(qr_payload)
    try:
        import segno  # type: ignore
        qr_png = figures_dir / "qr.png"
        qrcode = segno.make(qr_payload)
        qrcode.save(str(qr_png), scale=4)
        c.drawImage(str(qr_png), qr_x, qr_y, qr_size, qr_size)
        texts.append("QR CODE geospectra:v1:...")
    except Exception as exc:  # pragma: no cover - segno always present
        c.setFillColorRGB(0.8, 0.2, 0.2)
        c.drawString(qr_x, qr_y + qr_size / 2.0, "QR unavailable")
        texts.append("QR CODE unavailable")
    info_x2 = MARGIN + 6.0
    info_w = qr_x - MARGIN - 14.0
    y = cursor - box_h + box_h - 14.0
    short_hashes = {
        "bundle": str(bundle_sha256 or "")[:12],
        "boundary": str((provenance.get("boundary_sha256") if isinstance(provenance, Mapping) else None) or "")[:12],
        "result_core": str((provenance.get("result_core_sha256") if isinstance(provenance, Mapping) else None) or "")[:12],
    }
    y = _draw_block(c, info_x2, y, "Bundle: %s" % short_hashes["bundle"], "Helvetica", 7.0,
                    info_w, 9.0, texts)
    y = _draw_block(c, info_x2, y, "Boundary: %s" % short_hashes["boundary"], "Helvetica", 7.0,
                    info_w, 9.0, texts)
    y = _draw_block(c, info_x2, y, "Result core: %s" % short_hashes["result_core"], "Helvetica", 7.0,
                    info_w, 9.0, texts)
    code_block = summary.get("code") or {}
    commit = code_block.get("commit") or "unknown"
    dirty = bool(code_block.get("dirty"))
    commit_line = "commit: %s%s" % (commit[:10], "  UNCOMMITTED CODE" if dirty else "")
    y = _draw_block(c, info_x2, y, commit_line, "Helvetica-Bold", 7.0,
                    info_w, 9.0, texts)
    cursor = cursor - box_h - 8.0

    # --- Footer ---------------------------------------------------------
    c.setStrokeColorRGB(0.7, 0.7, 0.7)
    c.setLineWidth(0.5)
    c.line(MARGIN, BOTTOM_LIMIT - 6.0, PAGE_WIDTH - MARGIN, BOTTOM_LIMIT - 6.0)
    cursor = _draw_block(c, MARGIN, BOTTOM_LIMIT - 6.0 - 10.0,
                         _FOOTER_LINE_1, "Helvetica", 5.8,
                         PAGE_WIDTH - 2 * MARGIN, 7.5, texts)
    texts.append(_FOOTER_LINE_1)
    cursor = _draw_block(c, MARGIN, cursor,
                         _FOOTER_LINE_2, "Helvetica", 5.8,
                         PAGE_WIDTH - 2 * MARGIN, 7.5, texts)
    texts.append(_FOOTER_LINE_2)

    c.showPage()
    c.save()

    # --- 4. Write summary.json and report.json (atomic) -----------------
    report_pdf_bytes = pdf_path.read_bytes()
    pdf_sha256 = hashlib.sha256(report_pdf_bytes).hexdigest()

    figures_status: dict[str, str] = {}
    figure_files: dict[str, str | None] = {}
    for kind, result in figure_results.items():
        if result.get("path"):
            figures_status[kind] = "ok"
            figure_files[kind] = result["path"]
        else:
            reason = (result.get("warnings") or ["failed"])[-1]
            figures_status[kind] = "failed: %s" % reason[:160]
            figure_files[kind] = None

    report_info = {
        "schema_version": summary_module.SCHEMA_VERSION,
        "pdf_sha256": pdf_sha256,
        "bytes": len(report_pdf_bytes),
        "bundle_id": str(bundle_dir.name),
        "bundle_sha256": bundle_sha256,
        "qr_payload": qr_payload,
        "generated_utc": _utc_now(),
        "figures_status": figures_status,
        "figure_files": figure_files,
    }
    _write_json_atomic(report_dir / "summary.json", summary or {})
    _write_json_atomic(report_dir / "report.json", report_info)

    exit_code = 2 if bundle_failed else 0
    return {
        "exit_code": exit_code,
        "bundle_failed": bundle_failed,
        "verification_problems": verification_problems,
        "bundle_dir": str(bundle_dir),
        "report_dir": str(report_dir),
        "summary": summary,
        "report_info": report_info,
    }


def _placeholder_box(
    c: canvas_module.Canvas,
    x: float,
    y_top: float,
    width: float,
    height: float,
    label: str,
    warnings_list: list[str],
) -> None:
    c.setStrokeColorRGB(0.8, 0.2, 0.2)
    c.setLineWidth(1.0)
    c.rect(x, y_top - height, width, height, stroke=1, fill=0)
    c.setFillColorRGB(0.95, 0.9, 0.9)
    c.rect(x + 2.0, y_top - height + 2.0, width - 4.0, height - 4.0, stroke=0, fill=1)
    c.setFillColorRGB(0.8, 0.2, 0.2)
    c.setFont("Helvetica-Bold", 7.5)
    c.drawCentredString(x + width / 2.0, y_top - height / 2.0, label)
    c.setFillColorRGB(0, 0, 0)
    detail = "; ".join(str(w) for w in (warnings_list or [])[:2])
    if detail:
        c.setFont("Helvetica", 6.0)
        c.drawCentredString(x + width / 2.0, y_top - height / 2.0 - 9.0,
                            _wrap(detail, "Helvetica", 6.0, width - 10.0)[0])


def _parse_colour(hex_colour: str):
    from reportlab.lib.colors import HexColor

    return HexColor(hex_colour)


def RGB(red: float, green: float, blue: float):
    from reportlab.lib.colors import Color

    return Color(red, green, blue)


def _format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        text = "%.4g" % value
        return text
    if isinstance(value, int):
        return str(value)
    return str(value)


def _format_number(value: Any, decimals: int) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "-"
    if number != number or number in (float("inf"), float("-inf")):
        return "-"
    return "%.*f" % (decimals, number)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.audit.report.make_report",
        description=(
            "Render a one-page PDF audit report (plus summary.json and "
            "report.json) for one provenance bundle.  The report is written "
            "outside the bundle so verify_bundle stays valid."
        ),
    )
    parser.add_argument("--plot-dir", required=True, help="Plot directory (data/audit/<plot_id>).")
    parser.add_argument("--bundle", default="latest",
                        help="Bundle id, or 'latest' (default: latest).")
    parser.add_argument("--out-root", default=str(Path("data") / "audit"),
                        help="Analysis output root (default: data/audit).")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result = build_report(args.plot_dir, args.bundle, args.out_root)
    if "error" in result:
        print("Error: %s" % result["error"], file=sys.stderr)
        return result["exit_code"]
    print("Report: %s/report.pdf" % result["report_dir"])
    print("Summary: %s/summary.json" % result["report_dir"])
    print("Report meta: %s/report.json" % result["report_dir"])
    if result["bundle_failed"]:
        print("WARNING: bundle failed verification (%d problems); "
              "report carries the red banner." % len(result["verification_problems"]),
              file=sys.stderr)
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
