"""Phase 2 descriptive trajectory chart.

One PNG with four panels: NDVI trajectory, plot-minus-control difference,
Sentinel-1 VH for one orbit, and CHIRPS monthly rainfall. Chart failures are
recorded as warnings and never fail the analysis run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

CHART_TIMEOUT_S = 180


def _json_default(value: Any) -> Any:
    if isinstance(value, date):
        return value.isoformat()
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    return str(value)


def render_trajectory_chart(
    path: str | Path,
    *,
    s2_rows: Sequence[Mapping[str, Any]],
    s1_rows: Sequence[Mapping[str, Any]],
    seasons: Sequence[Mapping[str, Any]],
    control_report: Mapping[str, Any],
    plantation_start_date: Any,
    rainfall: Mapping[tuple[int, int], float],
    study_window: Mapping[str, Any],
) -> list[str]:
    """Render the chart in a child process and never let a crash reach us.

    Some Windows GDAL/NumPy/Matplotlib builds abort the interpreter inside a
    C call, which ``try``/``except`` cannot catch. A child process keeps the
    analysis run alive and converts any failure into a warning.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload_path = target.with_name(target.name + ".payload.json")
    result_path = target.with_name(target.name + ".result.json")
    temporary = target.with_name(target.name + ".tmp.png")
    payload = {
        "s2_rows": list(s2_rows),
        "s1_rows": list(s1_rows),
        "seasons": list(seasons),
        "control_report": dict(control_report),
        "plantation_start_date": _json_default(plantation_start_date),
        "study_window": dict(study_window),
        "rainfall": [
            [int(year), int(month), float(value)]
            for (year, month), value in sorted(rainfall.items())
        ],
    }
    try:
        payload_path.write_text(
            json.dumps(payload, default=_json_default, allow_nan=True),
            encoding="utf-8",
        )
    except Exception as exc:
        return ["CHART_FAILED: could not serialise chart payload (%s)" % exc]

    worker = Path(__file__).with_name("chart_worker.py")
    environment = dict(os.environ)
    project_root = str(Path(__file__).resolve().parent.parent.parent)
    environment["PYTHONPATH"] = os.pathsep.join(
        [project_root, environment.get("PYTHONPATH", "")]
    ).strip(os.pathsep)
    warnings: list[str] = []
    completed = None
    try:
        completed = subprocess.run(
            [
                sys.executable,
                str(worker),
                str(payload_path),
                str(target),
                str(result_path),
            ],
            capture_output=True,
            text=True,
            timeout=CHART_TIMEOUT_S,
            env=environment,
        )
    except subprocess.TimeoutExpired:
        warnings.append(
            "CHART_FAILED: chart subprocess timed out after %d s"
            % CHART_TIMEOUT_S
        )
    except Exception as exc:
        warnings.append("CHART_FAILED: chart subprocess could not start (%s)" % exc)
    finally:
        if result_path.is_file():
            try:
                result = json.loads(result_path.read_text(encoding="utf-8"))
                for warning in result.get("warnings") or []:
                    warnings.append(str(warning))
            except Exception:
                pass
        for leftover in (payload_path, result_path, temporary):
            if leftover.exists():
                try:
                    leftover.unlink()
                except OSError:
                    pass

    if completed is not None and completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        suffix = (": " + detail[-1][:200]) if detail else ""
        warnings.append(
            "CHART_FAILED: chart subprocess exited with code %d%s"
            % (completed.returncode, suffix)
        )
    if not target.is_file() and not any(
        warning.startswith("CHART_FAILED") for warning in warnings
    ):
        warnings.append("CHART_FAILED: chart subprocess produced no PNG")
    return warnings


def _as_date(value: Any) -> date | None:
    text = str(value or "")[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _skip(ax: Any, message: str) -> None:
    ax.text(0.5, 0.5, "Skipped: %s" % message, ha="center", va="center", fontsize=9)
    ax.set_xticks([])
    ax.set_yticks([])


def _series_points(rows: Sequence[Mapping[str, Any]], value_key: str) -> dict[str, dict[str, float]]:
    points: dict[str, dict[str, float]] = {}
    for row in rows:
        day = _as_date(row.get("date"))
        if day is None:
            continue
        value = row.get(value_key)
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number != number:
            continue
        points.setdefault(day.isoformat(), {})[str(row.get("region"))] = number
    return points


def make_trajectory_chart(
    path: str | Path,
    *,
    s2_rows: Sequence[Mapping[str, Any]],
    s1_rows: Sequence[Mapping[str, Any]],
    seasons: Sequence[Mapping[str, Any]],
    control_report: Mapping[str, Any],
    plantation_start_date: Any,
    rainfall: Mapping[tuple[int, int], float],
    study_window: Mapping[str, Any],
) -> list[str]:
    """Render the four-panel descriptive chart. Returns warnings."""
    warnings: list[str] = []
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
    except Exception as exc:  # pragma: no cover - environment dependent
        return ["CHART_FAILED: matplotlib unavailable (%s)" % exc]

    try:
        figure, axes = plt.subplots(2, 2, figsize=(14, 10))
        ax_ndvi, ax_diff, ax_s1, ax_rain = axes.ravel()

        points = _series_points(s2_rows, "ndvi_p50")
        plot_points = sorted(
            (date.fromisoformat(day), values["plot"])
            for day, values in points.items()
            if "plot" in values
        )
        control_points = sorted(
            (date.fromisoformat(day), values["control"])
            for day, values in points.items()
            if "control" in values
        )
        if plot_points:
            ax_ndvi.plot(
                [item[0] for item in plot_points],
                [item[1] for item in plot_points],
                marker="o",
                markersize=3,
                linewidth=1.0,
                label="plot (scene NDVI p50)",
            )
        if control_points:
            ax_ndvi.plot(
                [item[0] for item in control_points],
                [item[1] for item in control_points],
                marker="o",
                markersize=3,
                linewidth=1.0,
                label="control (scene NDVI p50)",
            )
        season_markers = []
        for season in seasons:
            start = _as_date(season.get("start"))
            end = _as_date(season.get("end"))
            if start is None or end is None:
                continue
            if season.get("is_baseline"):
                ax_ndvi.axvspan(start, end, color="tab:gray", alpha=0.08)
            y_value = (season.get("plot") or {}).get("ndvi_mean")
            if y_value is not None:
                midpoint = start + (end - start) / 2
                season_markers.append((midpoint, float(y_value)))
        if season_markers:
            ax_ndvi.scatter(
                [item[0] for item in season_markers],
                [item[1] for item in season_markers],
                marker="D",
                s=30,
                color="tab:green",
                label="season composite NDVI mean",
                zorder=5,
            )
        plantation = _as_date(plantation_start_date)
        if plantation is not None:
            ax_ndvi.axvline(plantation, color="tab:red", linestyle="--", linewidth=1.0, label="plantation start")
        if plot_points or control_points or season_markers:
            ax_ndvi.set_title("Sentinel-2 NDVI trajectory")
            ax_ndvi.set_ylabel("NDVI")
            ax_ndvi.legend(fontsize=7, loc="best")
        else:
            _skip(ax_ndvi, "no Sentinel-2 NDVI series")

        difference = []
        for day, values in points.items():
            if "plot" in values and "control" in values:
                difference.append(
                    (date.fromisoformat(day), values["plot"] - values["control"])
                )
        difference.sort()
        if difference:
            ax_diff.axhline(0.0, color="black", linewidth=0.8)
            ax_diff.plot(
                [item[0] for item in difference],
                [item[1] for item in difference],
                marker="o",
                markersize=3,
                linewidth=1.0,
                color="tab:purple",
            )
            ax_diff.set_title("Plot minus control NDVI (p50)")
            ax_diff.set_ylabel("NDVI difference")
        else:
            _skip(ax_diff, "no paired plot/control scenes")

        # Sentinel-1: choose the orbit with the most plot scenes.
        orbit_counts: dict[tuple[str, Any], set[str]] = {}
        for row in s1_rows:
            if row.get("region") != "plot":
                continue
            key = (str(row.get("orbit_state")), row.get("relative_orbit"))
            orbit_counts.setdefault(key, set()).add(str(row.get("scene_id")))
        if orbit_counts:
            chosen = sorted(
                orbit_counts,
                key=lambda key: (-len(orbit_counts[key]), str(key)),
            )[0]
            ax_s1.set_title(
                "Sentinel-1 VH (%s, orbit %s, %s scenes)"
                % (chosen[0], chosen[1], len(orbit_counts[chosen]))
            )
            for region_name, color in (("plot", "tab:blue"), ("control", "tab:orange")):
                selected = [
                    row
                    for row in s1_rows
                    if str(row.get("orbit_state")) == chosen[0]
                    and row.get("relative_orbit") == chosen[1]
                    and row.get("region") == region_name
                    and row.get("vh_mean_db") is not None
                ]
                selected.sort(key=lambda row: str(row.get("datetime_utc", "")))
                if selected:
                    ax_s1.plot(
                        [_as_date(row.get("date")) for row in selected],
                        [float(row["vh_mean_db"]) for row in selected],
                        marker="o",
                        markersize=3,
                        linewidth=1.0,
                        label=region_name,
                        color=color,
                    )
            ax_s1.set_ylabel("VH (dB)")
            ax_s1.legend(fontsize=7, loc="best")
        else:
            _skip(ax_s1, "no Sentinel-1 scenes")

        start = _as_date(study_window.get("start"))
        end = _as_date(study_window.get("end"))
        bars = []
        for (year, month), value in sorted(rainfall.items()):
            try:
                day = date(int(year), int(month), 1)
            except ValueError:
                continue
            if start is not None and day < date(start.year, start.month, 1):
                continue
            if end is not None and day > date(end.year, end.month, 1):
                continue
            bars.append((day, float(value)))
        if bars:
            ax_rain.bar(
                [item[0] for item in bars],
                [item[1] for item in bars],
                width=20,
                color="tab:cyan",
            )
            ax_rain.set_title("CHIRPS monthly rainfall (descriptive)")
            ax_rain.set_ylabel("mm / month")
        else:
            _skip(ax_rain, "no CHIRPS months in the study window")

        for axis in (ax_ndvi, ax_diff, ax_s1, ax_rain):
            try:
                axis.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
                axis.tick_params(axis="x", labelrotation=30, labelsize=7)
            except Exception:
                pass

        footer = "Control method: %s; quality: %s. descriptive; no inference yet." % (
            control_report.get("method", "unknown"),
            control_report.get("quality", "unknown"),
        )
        figure.suptitle("GeoSpectra audit trajectory - Phase 2", fontsize=13)
        figure.text(0.5, 0.01, footer, ha="center", fontsize=8)
        figure.tight_layout(rect=(0, 0.03, 1, 0.97))
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp.png")
        try:
            figure.savefig(temporary, dpi=110)
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                try:
                    temporary.unlink()
                except OSError:
                    pass
        plt.close(figure)
    except Exception as exc:  # pragma: no cover - chart must never fail the run
        warnings.append("CHART_FAILED: %s: %s" % (type(exc).__name__, exc))
        try:
            plt.close("all")
        except Exception:
            pass
    return warnings
