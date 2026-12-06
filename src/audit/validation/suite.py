"""Validation suite: run all injection scenarios, collect metrics, write report.

Offline.  All disk writes are inside the out_root passed to run_suite.
The original cache is never modified.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from ..build_series import run_analysis
from ..cache import read_json
from ..config import AuditConfig, load_config
from ..schemas import PlotInput
from ..verdict import (
    _as_float,
    _complete_post_seasons,
    _latest_did_row,
    _placebo_p95_for_season,
    run_verdict,
)
from .inject import InjectionScenario, make_injected_cache

# Default scenario parameter grids
_SCENARIO_PARAMS: dict[str, list[dict]] = {
    "null": [{}],
    "greening": [{"delta_final": d} for d in (0.03, 0.05, 0.08, 0.12)],
    "step_loss": [
        {"m": m, "f": 0.5, "bsi_rise": 0.08}
        for m in (0.10, 0.20, 0.30)
    ],
    "encroach_patch": [{"k": k} for k in (3, 5, 10, 14)],
    "transient_dip": [{"n_transient": 2}],
    "greening_then_loss": [{"delta_final": 0.08, "m": 0.20}],
}

_QUICK_PARAMS: dict[str, list[dict]] = {
    "null": [{}],
    "greening": [{"delta_final": 0.08}],
    "step_loss": [{"m": 0.20, "f": 0.5, "bsi_rise": 0.08}],
    "encroach_patch": [{"k": 10}],
    "transient_dip": [{"n_transient": 2}],
    "greening_then_loss": [{"delta_final": 0.08, "m": 0.20}],
}

# Canonical scenario order and the representative parameter set used for the
# first "one of each type" round of a balanced plan.
_SCENARIO_ORDER: tuple[str, ...] = (
    "null",
    "greening",
    "step_loss",
    "encroach_patch",
    "transient_dip",
    "greening_then_loss",
)

_PRIMARY_PARAMS: dict[str, dict] = {
    "null": {},
    "greening": {"delta_final": 0.08},
    "step_loss": {"m": 0.20, "f": 0.5, "bsi_rise": 0.08},
    "encroach_patch": {"k": 10},
    "transient_dip": {"n_transient": 2},
    "greening_then_loss": {"delta_final": 0.08, "m": 0.20},
}

_SUITE_ID_BYTES = 8


def _suite_id() -> str:
    import hashlib
    import uuid
    return hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:16]


def _primary_params(scenario_name: str, combos: Sequence[dict]) -> dict:
    """Return the canonical first-round parameter set for a scenario type."""
    target = _PRIMARY_PARAMS.get(scenario_name)
    if target is not None:
        for params in combos:
            if params == target:
                return params
    return combos[0]


def _build_plan(
    param_grid: Mapping[str, Sequence[dict]],
    scenario_names: Sequence[str],
    reps: int,
    max_runs: int | None = None,
) -> list[tuple[str, dict, int]]:
    """Build a type-balanced plan.

    The first ``len(scenario_names)`` picks contain exactly one run of each
    scenario type (in canonical order, using the primary magnitude).  Remaining
    magnitudes follow, and rep 0 is exhausted before rep 1.
    """
    ordered = [name for name in _SCENARIO_ORDER if name in scenario_names]
    ordered += [name for name in scenario_names if name not in _SCENARIO_ORDER]

    primaries: list[tuple[str, dict]] = []
    remaining: list[tuple[str, dict]] = []
    for name in ordered:
        combos = list(param_grid[name])
        primary = _primary_params(name, combos)
        primaries.append((name, primary))
        for params in combos:
            if params is not primary:
                remaining.append((name, params))

    plan: list[tuple[str, dict, int]] = []
    for rep in range(int(reps)):
        for name, params in primaries:
            plan.append((name, params, rep))
        for name, params in remaining:
            plan.append((name, params, rep))
    if max_runs is not None:
        plan = plan[: int(max_runs)]
    return plan


def _count_post_season_years(
    source_plot_json: str | Path,
    source_cache_dir: str | Path,
) -> int:
    """Count distinct calendar years with usable S2 scenes after planting.

    Used by ``--quick`` to skip ``greening_then_loss`` when the source cache
    does not contain at least three post-planting seasons.
    """
    try:
        plot = PlotInput.from_file(source_plot_json)
        index = read_json(Path(source_cache_dir) / "s2" / "index.json")
        start = plot.plantation_start_date.isoformat()
        years = {
            str(scene.get("datetime_utc", ""))[:4]
            for scene in (index.get("scenes") or [])
            if not scene.get("skipped")
            and scene.get("file")
            and str(scene.get("datetime_utc", ""))[:10] > start
        }
        return len(years)
    except Exception:
        return 0


def _safe_rmtree(
    injected_dir: str | Path,
    out_root: str | Path,
    source_cache_dir: str | Path,
) -> None:
    """Delete an injected plot directory only when the path is provably safe.

    Refuses (raises ValueError) unless the resolved target:

    * is strictly inside *out_root*;
    * has a basename beginning with ``inj-``;
    * is neither equal to, inside, nor an ancestor of the source cache.
    """
    target = Path(injected_dir).resolve()
    root = Path(out_root).resolve()
    source = Path(source_cache_dir).resolve()

    if not target.name.startswith("inj-"):
        raise ValueError(
            "Refusing to delete %s: directory name does not start with 'inj-'" % target
        )
    if target == root or root not in target.parents:
        raise ValueError(
            "Refusing to delete %s: not strictly inside out-root %s" % (target, root)
        )
    if target == source or source in target.parents or target in source.parents:
        raise ValueError(
            "Refusing to delete %s: overlaps source cache %s" % (target, source)
        )
    shutil.rmtree(target)


def _wilson_90(successes: int, n: int) -> tuple[float, float]:
    """Wilson score confidence interval at 90% (z=1.645)."""
    if n == 0:
        return (0.0, 0.0)
    z = 1.645
    p = successes / n
    denom = 1 + z ** 2 / n
    centre = (p + z ** 2 / (2 * n)) / denom
    spread = z * math.sqrt(p * (1 - p) / n + z ** 2 / (4 * n ** 2)) / denom
    return (max(0.0, centre - spread), min(1.0, centre + spread))


def _iou(pred_pixels: set[tuple], truth_pixels: set[tuple]) -> float:
    if not pred_pixels and not truth_pixels:
        return 1.0
    if not pred_pixels or not truth_pixels:
        return 0.0
    inter = len(pred_pixels & truth_pixels)
    union = len(pred_pixels | truth_pixels)
    return inter / union if union > 0 else 0.0


_EFFECT_SCENARIOS = ("greening", "step_loss", "encroach_patch", "greening_then_loss")


def _latest_did_placebo(
    audit_result: Mapping[str, Any],
) -> tuple[float | None, float | None, float | None, int | None]:
    """Return (did, ci_low, placebo_p95, season_year) for the latest season."""
    post = _complete_post_seasons(audit_result)
    latest = _latest_did_row(post)
    if latest is None:
        return None, None, None, None
    did = _as_float(latest.get("did"))
    ci_low = _as_float(latest.get("ci_low"))
    year = latest.get("season_year")
    try:
        year_int = int(year) if year is not None else None
    except (TypeError, ValueError):
        year_int = None
    inference = audit_result.get("inference") or {}
    placebo = inference.get("placebo") or {}
    seasons = placebo.get("seasons") or {}
    p95 = None
    if isinstance(seasons, Mapping):
        stats = seasons.get(str(year)) or seasons.get(year) or {}
        if isinstance(stats, Mapping) and stats.get("available"):
            p95 = _placebo_p95_for_season(stats)
    return did, ci_low, p95, year_int


def _read_change_class(analysis_dir: Path) -> tuple[np.ndarray | None, str | None]:
    path = analysis_dir / "changes" / "change_class.tif"
    if not path.is_file():
        return None, "change_class.tif unavailable"
    try:
        import rasterio
        with rasterio.open(path) as src:
            return src.read(1), None
    except Exception as exc:
        return None, "change_class.tif unreadable: %s" % exc


def _first_change_date_error(
    analysis_dir: Path,
    injection_date: str | None,
) -> int | None:
    """Earliest change-polygon first_change_date minus injection date, in days."""
    if not injection_date:
        return None
    geojson_path = analysis_dir / "changes" / "changes.geojson"
    if not geojson_path.is_file():
        return None
    try:
        collection = json.loads(geojson_path.read_text(encoding="utf-8"))
        dates = []
        for feature in collection.get("features") or []:
            value = (feature.get("properties") or {}).get("first_change_date")
            if not value:
                continue
            try:
                dates.append(date.fromisoformat(str(value)))
            except ValueError:
                continue
        if not dates:
            return None
        injected = date.fromisoformat(injection_date)
        return (min(dates) - injected).days
    except Exception:
        return None


def _effect_metrics(
    scenario_name: str,
    audit_result: Mapping[str, Any],
    analysis_dir: Path,
    truth: Mapping[str, Any],
    injection_date: str | None,
    persistence_flag: bool | None,
) -> dict[str, Any]:
    """Compute effect_detected plus IoU/class/date-error metrics."""
    out: dict[str, Any] = {
        "effect_detected": None,
        "effect_note": None,
        "iou": None,
        "class_correct": None,
        "first_change_date_error_days": None,
    }
    if scenario_name not in _EFFECT_SCENARIOS:
        out["effect_note"] = "not applicable (no injected effect)"
        return out

    did, ci_low, p95, _year = _latest_did_placebo(audit_result)
    if scenario_name == "greening":
        if did is None or ci_low is None or p95 is None:
            out["effect_note"] = "latest DiD, CI or placebo p95 unavailable"
        else:
            out["effect_detected"] = bool(ci_low > 0.0 and did > p95)
            out["effect_note"] = (
                "latest DiD=%.4f CI_low=%.4f placebo_p95=%.4f"
                % (did, ci_low, p95)
            )
        return out

    expected_polygons = truth.get("expected_polygons") or []
    truth_pixels: set[tuple] = set()
    for pg in expected_polygons:
        for r, c in zip(pg.get("pixel_rows", []), pg.get("pixel_cols", [])):
            truth_pixels.add((int(r), int(c)))
    if not truth_pixels:
        out["effect_note"] = "truth pixel list unavailable"
        return out

    change_class, reason = _read_change_class(analysis_dir)
    if change_class is not None:
        pred_mask = (change_class > 0) & (change_class != 255)
        rows, cols = np.where(pred_mask)
        pred_pixels = {(int(r), int(c)) for r, c in zip(rows, cols)}
        out["iou"] = _iou(pred_pixels, truth_pixels)
        expected_classes = truth.get("expected_change_classes") or []
        codes = []
        try:
            from ..changes import CHANGE_CLASS_CODES
            codes = [
                int(CHANGE_CLASS_CODES[name])
                for name in expected_classes
                if name in CHANGE_CLASS_CODES
            ]
        except Exception:
            codes = []
        if codes:
            matches = 0
            for r, c in truth_pixels:
                if 0 <= r < change_class.shape[0] and 0 <= c < change_class.shape[1]:
                    if int(change_class[r, c]) in codes:
                        matches += 1
            out["class_correct"] = matches / float(len(truth_pixels))
        overlap = bool(pred_pixels & truth_pixels)
        out["effect_detected"] = bool(overlap or persistence_flag)
        out["effect_note"] = "truth overlap=%s flagged_decline=%s" % (
            overlap,
            bool(persistence_flag),
        )
    else:
        out["effect_detected"] = bool(persistence_flag)
        out["effect_note"] = (
            "%s; flagged_decline=%s"
            % (reason or "change raster unavailable", bool(persistence_flag))
        )

    out["first_change_date_error_days"] = _first_change_date_error(
        analysis_dir, injection_date
    )
    return out


def _run_one(
    source_plot_json: str | Path,
    source_cache_dir: str | Path,
    scenario: InjectionScenario,
    out_root: str | Path,
    cfg: AuditConfig,
    rep: int,
    keep: bool,
) -> dict[str, Any]:
    """Run one injection + analysis + verdict, collect metrics."""
    t0 = time.monotonic()
    result: dict[str, Any] = {
        "scenario": scenario.name,
        "parameters": json.dumps(scenario.parameters, sort_keys=True),
        "rep": rep,
        "seed": scenario.seed,
        "error": None,
        "injection_date": None,
        "expected_verdict": None,
        "verdict_state": None,
        "verdict_confidence": None,
        "did_ci_excludes_0": None,
        "did_above_placebo_q95": None,
        "persistence_flag": None,
        "effect_detected": None,
        "effect_note": None,
        "first_change_date_error_days": None,
        "iou": None,
        "class_correct": None,
        "runtime_s": None,
    }
    injected_dir: str | None = None
    try:
        inject_result = make_injected_cache(
            source_plot_json,
            source_cache_dir,
            out_root,
            scenario,
            rng_seed=scenario.seed,
            cfg=cfg,
            rep=rep,
        )
        result["injection_date"] = inject_result.get("injection_date")
        result["expected_verdict"] = inject_result.get("expected_verdict")
        injected_dir = str(Path(out_root) / inject_result["plot_id"])
        new_plot_json = inject_result["plot_json"]

        analysis = run_analysis(
            new_plot_json,
            cfg,
            out_root=str(out_root),
            phase=4,
        )
        if analysis.get("status") not in ("complete", "up_to_date"):
            result["error"] = "analysis status: %s" % analysis.get("status")
            return result

        # Read audit_result.json
        plot_id = inject_result["plot_id"]
        audit_result_path = Path(out_root) / plot_id / "audit_result.json"
        if not audit_result_path.is_file():
            result["error"] = "audit_result.json not found"
            return result
        audit_result = read_json(audit_result_path)

        # Run verdict engine
        verdict_dict = run_verdict(audit_result, cfg)
        result["verdict_state"] = verdict_dict["state"]
        result["verdict_confidence"] = verdict_dict["confidence"]

        # Latest-season effect statistics.  "Effect detected" is deliberately
        # separate from "expected verdict matched".
        did, ci_low, placebo_p95, _latest_year = _latest_did_placebo(audit_result)
        complete_post = _complete_post_seasons(audit_result)
        if complete_post:
            last = complete_post[-1]
            raw_low = _as_float(last.get("ci_low"))
            raw_high = _as_float(last.get("ci_high"))
            if raw_low is not None and raw_high is not None:
                result["did_ci_excludes_0"] = bool(raw_low > 0 or raw_high < 0)
        result["did_above_placebo_q95"] = (
            bool(did is not None and placebo_p95 is not None and did > placebo_p95)
            if (did is not None and placebo_p95 is not None)
            else None
        )

        # Persistence flags
        persistence = audit_result.get("persistence") or {}
        declines = persistence.get("declines") or []
        result["persistence_flag"] = any(
            d.get("flagged") for d in declines if isinstance(d, Mapping)
        )

        # Pixel-level effect metrics and truth metadata.
        truth_path = Path(inject_result["truth_path"])
        truth: Mapping[str, Any] = {}
        if truth_path.is_file():
            truth = read_json(truth_path)
        analysis_dir = Path(analysis.get("analysis_dir", ""))
        effect = _effect_metrics(
            scenario.name,
            audit_result,
            analysis_dir,
            truth,
            inject_result.get("injection_date"),
            result["persistence_flag"],
        )
        result.update(effect)

        result["runtime_s"] = round(time.monotonic() - t0, 2)
    except Exception as exc:
        result["error"] = str(exc)
        result["runtime_s"] = round(time.monotonic() - t0, 2)
    finally:
        if not keep and injected_dir and Path(injected_dir).is_dir():
            _safe_rmtree(injected_dir, out_root, source_cache_dir)
    return result


def _scenarios_csv_header() -> list[str]:
    return [
        "scenario", "parameters", "rep", "seed",
        "error", "injection_date", "expected_verdict",
        "verdict_state", "verdict_confidence",
        "did_ci_excludes_0", "did_above_placebo_q95",
        "persistence_flag", "effect_detected", "effect_note",
        "first_change_date_error_days",
        "iou", "class_correct", "runtime_s",
    ]


def _write_csv(path: Path, rows: list[dict]) -> None:
    import csv
    header = _scenarios_csv_header()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".suite_", suffix=".csv.tmp")
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=header, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _detection_curves(rows: list[dict]) -> dict[str, Any]:
    """Build per-scenario expected-verdict agreement curves.

    The old ``detected`` / ``detection_rate`` names described verdict-state
    agreement, not physical effect detection.  They are intentionally renamed.
    """
    by_scenario: dict[str, list[dict]] = {}
    for row in rows:
        by_scenario.setdefault(row["scenario"], []).append(row)

    curves: dict[str, Any] = {}
    for scenario_name, scenario_rows in by_scenario.items():
        by_params: dict[str, list[dict]] = {}
        for row in scenario_rows:
            by_params.setdefault(row["parameters"], []).append(row)
        param_curves = []
        for params_str, param_rows in sorted(by_params.items()):
            n = len(param_rows)
            expected_match = sum(
                1 for r in param_rows
                if r.get("verdict_state") == r.get("expected_verdict")
                and r.get("expected_verdict") is not None
                and r.get("error") is None
            )
            lo, hi = _wilson_90(expected_match, n)
            param_curves.append({
                "parameters": params_str,
                "n": n,
                "expected_match": expected_match,
                "expected_match_rate": expected_match / n if n > 0 else None,
                "wilson_90_lo": round(lo, 4),
                "wilson_90_hi": round(hi, 4),
            })
        curves[scenario_name] = param_curves
    return curves


def _effect_curves(rows: list[dict]) -> dict[str, Any]:
    """Build effect-detection curves for scenarios that inject a real effect."""
    by_scenario: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("scenario") not in _EFFECT_SCENARIOS:
            continue
        by_scenario.setdefault(row["scenario"], []).append(row)

    curves: dict[str, Any] = {}
    for scenario_name, scenario_rows in by_scenario.items():
        by_params: dict[str, list[dict]] = {}
        for row in scenario_rows:
            by_params.setdefault(row["parameters"], []).append(row)
        param_curves = []
        for params_str, param_rows in sorted(by_params.items()):
            eligible = [
                r for r in param_rows
                if not r.get("error") and r.get("effect_detected") is not None
            ]
            n = len(eligible)
            effect_hits = sum(1 for r in eligible if r.get("effect_detected"))
            lo, hi = _wilson_90(effect_hits, n)
            param_curves.append({
                "parameters": params_str,
                "n": n,
                "effect_detected": effect_hits,
                "effect_detection_rate": effect_hits / n if n > 0 else None,
                "wilson_90_lo": round(lo, 4),
                "wilson_90_hi": round(hi, 4),
            })
        curves[scenario_name] = param_curves
    return curves


def _confusion_matrix(rows: list[dict]) -> dict[str, Any]:
    """Build expected vs actual verdict confusion matrix."""
    states = ("on_track", "likely_non_compliant", "needs_field_verification", "unknown")
    matrix: dict[str, dict[str, int]] = {s: {t: 0 for t in states} for s in states}
    for row in rows:
        if row.get("error"):
            continue
        expected = str(row.get("expected_verdict") or "unknown")
        actual = str(row.get("verdict_state") or "unknown")
        if expected not in matrix:
            expected = "unknown"
        if actual not in matrix[expected]:
            actual = "unknown"
        matrix[expected][actual] += 1
    return {"states": list(states), "matrix": matrix}


def _false_alarm_summary(rows: list[dict]) -> dict[str, Any]:
    """Summarise false alarms from null and transient_dip runs."""
    null_rows = [r for r in rows if r["scenario"] == "null" and not r.get("error")]
    transient_rows = [r for r in rows if r["scenario"] == "transient_dip" and not r.get("error")]

    def _fa_rate(scenario_rows: list[dict]) -> dict:
        n = len(scenario_rows)
        flagged = sum(
            1 for r in scenario_rows
            if r.get("verdict_state") == "likely_non_compliant"
        )
        lo, hi = _wilson_90(flagged, n)
        return {
            "n": n,
            "false_alarms": flagged,
            "false_alarm_rate": flagged / n if n > 0 else None,
            "wilson_90_lo": round(lo, 4),
            "wilson_90_hi": round(hi, 4),
        }

    return {
        "null": _fa_rate(null_rows),
        "transient_dip": _fa_rate(transient_rows),
        "note": (
            "False-alarm rate measured on null (identity) and transient_dip "
            "(one-off dip with recovery) scenarios. "
            "These use the same thresholds as the detector; the pseudo-plot "
            "calibration from Phase 4 provides the within-Phase-4 baseline rate."
        ),
    }


def _write_report(
    path: Path,
    rows: list[dict],
    detection_curves: dict,
    confusion_matrix: dict,
    false_alarms: dict,
    suite_id: str,
    source_plot_id: str,
    effect_curves: dict | None = None,
) -> None:
    total = len(rows)
    errors = sum(1 for r in rows if r.get("error"))
    lines = [
        "# Injection Validation Suite Report",
        "",
        "Suite ID: `%s`" % suite_id,
        "Source plot: `%s`" % source_plot_id,
        "Total runs: %d  |  Errors: %d" % (total, errors),
        "",
        "## Notes on Validity",
        "",
        "- Injected effects are **idealised**: spatially uniform or compact patches.",
        "  Real-world detection performance will be lower.",
        "- All runs use **one polygon** (the source plot).",
        "  Repetitions vary only injection placement, date and noise.",
        "- All detection thresholds are **uncalibrated starting values**.",
        "- Confidence intervals are Wilson 90% score intervals.",
        "",
        "## Expected-Verdict Mapping",
        "",
        "| scenario | condition | expected verdict |",
        "|---|---|---|",
        "| null | any | needs_field_verification |",
        "| transient_dip | any | needs_field_verification |",
        "| greening | delta_final >= 0.08 | on_track |",
        "| greening | delta_final < 0.08 | (sensitivity; no guarantee) |",
        "| step_loss | m >= 0.20 | likely_non_compliant |",
        "| step_loss | m < 0.20 | (sensitivity; no guarantee) |",
        "| encroach_patch | k >= 5 | likely_non_compliant |",
        "| encroach_patch | k < 5 | (sensitivity; no guarantee) |",
        "| greening_then_loss | any | likely_non_compliant |",
        "",
        "## Expected-Verdict Agreement",
        "",
        "Agreement between the expected verdict and the produced verdict.  This is "
        "not a physical effect-detection rate.",
        "",
    ]
    for scenario_name, param_curves in sorted(detection_curves.items()):
        lines.append("### %s" % scenario_name)
        lines.append("")
        lines.append("| parameters | n | expected_match | rate | 90% CI |")
        lines.append("|---|---|---|---|---|")
        for pc in param_curves:
            rate = pc.get("expected_match_rate")
            rate_str = ("%.3f" % rate) if rate is not None else "n/a"
            lines.append(
                "| %s | %d | %d | %s | [%.3f, %.3f] |"
                % (pc["parameters"], pc["n"], pc["expected_match"], rate_str,
                   pc["wilson_90_lo"], pc["wilson_90_hi"])
            )
        lines.append("")

    if effect_curves:
        lines += [
            "## Effect Detection (injected-effect scenarios only)",
            "",
            "Whether the physically injected effect was detected.  This is "
            "independent of whether the expected verdict string matched.",
            "",
        ]
        for scenario_name, param_curves in sorted(effect_curves.items()):
            lines.append("### %s" % scenario_name)
            lines.append("")
            lines.append("| parameters | n | effect_detected | rate | 90% CI |")
            lines.append("|---|---|---|---|---|")
            for pc in param_curves:
                rate = pc.get("effect_detection_rate")
                rate_str = ("%.3f" % rate) if rate is not None else "n/a"
                lines.append(
                    "| %s | %d | %d | %s | [%.3f, %.3f] |"
                    % (pc["parameters"], pc["n"], pc["effect_detected"],
                       rate_str, pc["wilson_90_lo"], pc["wilson_90_hi"])
                )
            lines.append("")

    lines += [
        "## Verdict Confusion Matrix",
        "",
        "(expected verdict vs actual verdict; errored runs excluded)",
        "",
    ]
    states = confusion_matrix.get("states", [])
    matrix = confusion_matrix.get("matrix", {})
    if states:
        lines.append("| expected \\ actual | " + " | ".join(states) + " |")
        lines.append("|" + "---|" * (len(states) + 1))
        for expected in states:
            row_vals = " | ".join(
                str(matrix.get(expected, {}).get(actual, 0)) for actual in states
            )
            lines.append("| %s | %s |" % (expected, row_vals))
    lines.append("")

    fa = false_alarms
    lines += [
        "## False-Alarm Summary",
        "",
        "null runs: n=%d, false_alarms=%d (rate=%.3f, 90%% CI [%.3f, %.3f])"
        % (
            fa["null"]["n"],
            fa["null"]["false_alarms"],
            fa["null"]["false_alarm_rate"] or 0.0,
            fa["null"]["wilson_90_lo"],
            fa["null"]["wilson_90_hi"],
        ),
        "",
        "transient_dip runs: n=%d, false_alarms=%d (rate=%.3f, 90%% CI [%.3f, %.3f])"
        % (
            fa["transient_dip"]["n"],
            fa["transient_dip"]["false_alarms"],
            fa["transient_dip"]["false_alarm_rate"] or 0.0,
            fa["transient_dip"]["wilson_90_lo"],
            fa["transient_dip"]["wilson_90_hi"],
        ),
        "",
        fa["note"],
        "",
    ]

    # Error section — only present when errors > 0
    errored_rows = [r for r in rows if r.get("error")]
    if errored_rows:
        lines += [
            "## Errored Runs",
            "",
            "| scenario | parameters | rep | seed | error |",
            "|---|---|---|---|---|",
        ]
        for r in errored_rows:
            err_msg = str(r.get("error") or "").replace("|", "/").replace("\n", " ")[:200]
            lines.append(
                "| %s | %s | %s | %s | %s |"
                % (r.get("scenario", ""), r.get("parameters", ""),
                   r.get("rep", ""), r.get("seed", ""), err_msg)
            )
        lines.append("")

    lines += [
        "---",
        "Generated by GeoSpectra Phase 5A injection validation harness.",
    ]
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".report_", suffix=".md.tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _write_json_atomic(path: Path, obj: Any) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".json_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(obj, handle, sort_keys=True, indent=2, ensure_ascii=True)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _render_validation_chart(
    chart_path: Path,
    detection_curves: dict,
    false_alarms: dict,
) -> str | None:
    """Render validation.png in a child process; return warning string on failure."""
    script = Path(__file__).parent / "_chart_worker_validation.py"
    payload = {
        "detection_curves": detection_curves,
        "false_alarms": false_alarms,
        "out_path": str(chart_path),
    }
    try:
        result = subprocess.run(
            [sys.executable, str(script)],
            input=json.dumps(payload, ensure_ascii=True),
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            return "CHART_FAILED: validation chart: %s" % (result.stderr or "returncode=%d" % result.returncode)
        return None
    except Exception as exc:
        return "CHART_FAILED: validation chart: %s" % exc


def run_suite(
    source_plot_json: str | Path,
    source_cache_dir: str | Path,
    out_root: str | Path,
    cfg: AuditConfig | None = None,
    scenarios: Sequence[str] | None = None,
    reps: int = 3,
    quick: bool = False,
    keep: bool = False,
    max_runs: int | None = None,
    dry_run: bool = False,
    injection_date: str | None = None,
) -> dict[str, Any]:
    """Run the full injection validation suite.

    Parameters
    ----------
    source_plot_json : path to the source plot.json
    source_cache_dir : path to the Phase 1 cache directory
    out_root : output root for injected plots and suite results
    cfg : AuditConfig (defaults to AuditConfig())
    scenarios : subset of scenario names to run (None = all)
    reps : number of repetitions per scenario x parameter
    quick : use reduced parameter grid
    keep : keep injected plot directories after each run
    max_runs : maximum total runs (truncates the plan)
    dry_run : print plan and estimated disk use without writing

    Returns
    -------
    dict with keys: suite_id, out_dir, n_runs, rows, detection_curves,
        confusion_matrix, false_alarms
    """
    if cfg is None:
        cfg = AuditConfig()

    source_plot = PlotInput.from_file(source_plot_json)
    param_grid = _QUICK_PARAMS if quick else _SCENARIO_PARAMS

    # Build a type-balanced plan: one run of each scenario type first, then
    # remaining magnitudes, with rep 0 before rep 1.
    all_scenario_names = list(param_grid.keys())
    if scenarios:
        all_scenario_names = [s for s in all_scenario_names if s in scenarios]

    skipped_scenarios: list[str] = []
    if quick and "greening_then_loss" in all_scenario_names:
        n_post_years = _count_post_season_years(source_plot_json, source_cache_dir)
        if n_post_years < 3:
            all_scenario_names.remove("greening_then_loss")
            skipped_scenarios.append("greening_then_loss")
            print(
                "Quick mode: skipping greening_then_loss - source cache has only "
                "%d complete post-planting season(s); at least 3 are required."
                % n_post_years
            )

    plan = _build_plan(param_grid, all_scenario_names, reps, max_runs=max_runs)
    if injection_date is not None:
        plan = [
            (name, {**params, "injection_date": injection_date}, rep)
            for name, params, rep in plan
        ]

    # Estimate disk usage
    cache_size_mb = 0
    try:
        cache_path = Path(source_cache_dir)
        for f in cache_path.rglob("*"):
            if f.is_file():
                cache_size_mb += f.stat().st_size
        cache_size_mb = cache_size_mb / (1024 * 1024)
    except Exception:
        cache_size_mb = 0.0

    if dry_run:
        print("GeoSpectra Phase 5A injection validation suite (DRY RUN)")
        print("Source plot: %s" % source_plot.plot_id)
        print("Source cache: %s" % source_cache_dir)
        print("Planned runs: %d" % len(plan))
        print("Estimated disk use: ~%.0f MB (%.1f MB/run, not accounting for hard links)"
              % (cache_size_mb * len(plan), cache_size_mb))
        print("Scenarios:")
        for scenario_name, params, rep in plan:
            print("  %s params=%s rep=%d" % (scenario_name, json.dumps(params), rep))
        return {
            "status": "dry_run",
            "planned_runs": len(plan),
            "plan": [{"scenario": s, "params": p, "rep": r} for s, p, r in plan],
            "skipped_scenarios": skipped_scenarios,
        }

    # Create suite output dir
    suite_id = _suite_id()
    suite_out = Path(out_root) / ("suite_%s" % suite_id)
    suite_out.mkdir(parents=True, exist_ok=True)
    (suite_out / "charts").mkdir(exist_ok=True)

    rows: list[dict] = []
    for scenario_name, params, rep in plan:
        # Seed: deterministic from scenario name + params + rep
        import hashlib
        param_hash = int(
            hashlib.sha256(
                json.dumps({"n": scenario_name, "p": params, "r": rep},
                           sort_keys=True).encode()
            ).hexdigest()[:8],
            16,
        )
        scenario = InjectionScenario(
            name=scenario_name,
            seed=param_hash,
            parameters=dict(params),
        )
        row = _run_one(
            source_plot_json,
            source_cache_dir,
            scenario,
            out_root,
            cfg,
            rep=rep,
            keep=keep,
        )
        rows.append(row)

    # Aggregate metrics
    detection_curves = _detection_curves(rows)
    effect_curves = _effect_curves(rows)
    confusion = _confusion_matrix(rows)
    false_alarms = _false_alarm_summary(rows)

    # Write outputs
    _write_csv(suite_out / "scenarios.csv", rows)
    _write_json_atomic(suite_out / "detection_curves.json", detection_curves)
    _write_json_atomic(suite_out / "effect_detection_curves.json", effect_curves)
    _write_json_atomic(suite_out / "confusion_matrix.json", confusion)
    _write_report(
        suite_out / "report.md",
        rows,
        detection_curves,
        confusion,
        false_alarms,
        suite_id,
        source_plot.plot_id,
        effect_curves=effect_curves,
    )

    chart_warning = _render_validation_chart(
        suite_out / "charts" / "validation.png",
        detection_curves,
        false_alarms,
    )

    result = {
        "suite_id": suite_id,
        "out_dir": str(suite_out),
        "n_runs": len(rows),
        "rows": rows,
        "detection_curves": detection_curves,
        "effect_curves": effect_curves,
        "confusion_matrix": confusion,
        "false_alarms": false_alarms,
        "skipped_scenarios": skipped_scenarios,
    }
    if chart_warning:
        result["chart_warning"] = chart_warning
    return result


__all__ = [
    "run_suite",
    "_wilson_90",
    "_detection_curves",
    "_effect_curves",
    "_confusion_matrix",
    "_false_alarm_summary",
]
