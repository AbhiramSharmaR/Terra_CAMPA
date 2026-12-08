"""Trajectory series passthrough for the monitoring workspace.

The API never computes NDVI or any other index.  It reads the run's own
``annual_summary.csv`` (and ``s2_series.csv`` only to report per-season valid
coverage) and maps the existing columns to a documented schema.  Missing
periods are emitted as explicit rows; nothing is interpolated.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from ..jobs.artifact_index import artifact_id_for
from .models import TimeseriesColumn, TimeseriesPoint, TimeseriesResponse


def analysis_dir(workspace: str | Path) -> Path | None:
    root = Path(workspace) / "analysis"
    if not root.is_dir():
        return None
    candidates = [p.parent.parent for p in root.glob("*/series/annual_summary.csv")]
    if not candidates:
        return None
    return sorted(candidates, key=lambda p: p.stat().st_mtime)[-1]


def _read_csv(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _f(value: Any) -> float | None:
    if value in (None, "", "nan", "NaN"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _i(value: Any) -> int | None:
    number = _f(value)
    return int(number) if number is not None else None


def _b(value: Any) -> bool | None:
    if value in (None, ""):
        return None
    text = str(value).strip().lower()
    if text in {"true", "1", "yes"}:
        return True
    if text in {"false", "0", "no"}:
        return False
    return None


_SCHEMA = [
    TimeseriesColumn(key="season_year", label="Season year", source_column="annual_summary.season_year"),
    TimeseriesColumn(key="date", label="Season start", source_column="annual_summary.season_start"),
    TimeseriesColumn(key="plot.ndvi_mean", label="Plot NDVI", units="NDVI", source_column="annual_summary.ndvi_mean (region=plot)"),
    TimeseriesColumn(key="control.ndvi_mean", label="Control NDVI", units="NDVI", source_column="annual_summary.ndvi_mean (region=control)"),
    TimeseriesColumn(key="plot.valid_pixels", label="Plot valid pixels", units="pixels", source_column="annual_summary.n_valid_pixels (region=plot)"),
    TimeseriesColumn(key="plot.valid_fraction", label="Plot valid fraction", units="fraction", derived=True, source_column="n_valid_pixels / n_region_pixels"),
    TimeseriesColumn(key="plot.cloud_fraction", label="Plot cloud fraction", units="fraction", derived=True, source_column="1 - median(s2_series.valid_fraction)"),
    TimeseriesColumn(key="rainfall.mm", label="Rainfall", units="mm", aggregation="season window", source_column="annual_summary.rain_window_mm"),
    TimeseriesColumn(key="rainfall.anomaly_pct", label="Rainfall anomaly", units="%", aggregation="season window", source_column="annual_summary.rain_window_anom_pct"),
]


def _season_cloud_fraction(workspace: Path, year: int, start: str | None, end: str | None) -> float | None:
    analysis = analysis_dir(workspace)
    if analysis is None:
        return None
    s2_path = analysis / "series" / "s2_series.csv"
    if not s2_path.is_file():
        return None
    fractions: list[float] = []
    for row in _read_csv(s2_path):
        if str(row.get("region")) != "plot":
            continue
        date = str(row.get("date") or "")
        if start and end:
            if not (start <= date <= end):
                continue
        elif date[:4] != str(year):
            continue
        value = _f(row.get("valid_fraction"))
        if value is not None:
            fractions.append(value)
    if not fractions:
        return None
    fractions.sort()
    median = fractions[len(fractions) // 2]
    return round(max(0.0, min(1.0, 1.0 - median)), 4)


def build_timeseries(run_id: str, workspace: str | Path) -> TimeseriesResponse:
    ws = Path(workspace)
    analysis = analysis_dir(ws)
    if analysis is None:
        return TimeseriesResponse(
            run_id=run_id,
            available=False,
            status="not_produced",
            reason="this run produced no annual_summary.csv",
        )
    summary_path = analysis / "series" / "annual_summary.csv"
    rows = _read_csv(summary_path)
    by_season: dict[int, dict[str, dict[str, Any]]] = {}
    for row in rows:
        year = _i(row.get("season_year"))
        if year is None:
            continue
        region = str(row.get("region") or "")
        by_season.setdefault(year, {})[region] = row

    points: list[TimeseriesPoint] = []
    for year in sorted(by_season):
        bucket = by_season[year]
        plot = bucket.get("plot")
        control = bucket.get("control")
        anchor = plot or control or {}
        start = anchor.get("season_start")
        end = anchor.get("season_end")
        plot_payload = None
        control_payload = None
        if plot:
            valid = _i(plot.get("n_valid_pixels"))
            region_px = _i(plot.get("n_region_pixels"))
            plot_payload = {
                "ndvi_mean": _f(plot.get("ndvi_mean")),
                "ndvi_p10": _f(plot.get("ndvi_p10")),
                "ndvi_p50": _f(plot.get("ndvi_p50")),
                "ndvi_p90": _f(plot.get("ndvi_p90")),
                "bsi_mean": _f(plot.get("bsi_mean")),
                "ndbi_mean": _f(plot.get("ndbi_mean")),
                "valid_pixels": valid,
                "valid_fraction": round(valid / region_px, 4) if valid is not None and region_px else None,
                "cloud_fraction": _season_cloud_fraction(ws, year, start, end),
                "n_scenes": _i(plot.get("n_scenes_used")),
            }
        if control:
            control_payload = {
                "ndvi_mean": _f(control.get("ndvi_mean")),
                "ndvi_p10": _f(control.get("ndvi_p10")),
                "ndvi_p50": _f(control.get("ndvi_p50")),
                "ndvi_p90": _f(control.get("ndvi_p90")),
                "bsi_mean": _f(control.get("bsi_mean")),
                "ndbi_mean": _f(control.get("ndbi_mean")),
                "valid_pixels": _i(control.get("n_valid_pixels")),
                "n_scenes": _i(control.get("n_scenes_used")),
            }
        rainfall = None
        if anchor:
            rainfall = {
                "mm": _f(anchor.get("rain_window_mm")),
                "anomaly_pct": _f(anchor.get("rain_window_anom_pct")),
                "prev_monsoon_mm": _f(anchor.get("rain_prev_monsoon_mm")),
                "prev_monsoon_anomaly_pct": _f(anchor.get("rain_prev_monsoon_anom_pct")),
                "units": "mm",
                "aggregation": "season window",
            }
        points.append(
            TimeseriesPoint(
                season_year=year,
                season_start=str(start) if start else None,
                season_end=str(end) if end else None,
                is_baseline=_b(anchor.get("is_baseline")),
                date=str(start) if start else None,
                plot=plot_payload if plot_payload else None,
                control=control_payload if control_payload else None,
                rainfall=rainfall,
                missing=False,
            )
        )

    missing: list[TimeseriesPoint] = []
    if points:
        years = {p.season_year for p in points if p.season_year is not None}
        for year in range(min(years), max(years) + 1):
            if year not in years:
                missing.append(TimeseriesPoint(season_year=year, missing=True))
                points.append(TimeseriesPoint(season_year=year, missing=True))
        points.sort(key=lambda p: p.season_year or 0)

    return TimeseriesResponse(
        run_id=run_id,
        available=True,
        status="ok",
        source_artifact=artifact_id_for(
            run_id, (analysis / "series" / "annual_summary.csv").relative_to(ws).as_posix()
        ),
        source_csv=(analysis / "series" / "annual_summary.csv").relative_to(ws).as_posix(),
        schema_=_SCHEMA,
        series=points,
        missing_periods=missing,
        notes=[
            "Values are passed through verbatim from the run's own CSVs; nothing is interpolated.",
            "valid_fraction is n_valid_pixels / n_region_pixels; cloud_fraction is 1 - the median "
            "per-scene valid_fraction (both marked derived).",
        ],
    )