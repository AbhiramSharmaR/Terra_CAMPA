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


def render_inference_chart(
    path: str | Path,
    *,
    rows: Sequence[Mapping[str, Any]],
    placebo_rows: Sequence[Mapping[str, Any]],
    persistence: Mapping[str, Any],
    cfg: Any,
) -> list[str]:
    """Render the Phase 3 inference chart in an isolated child process."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload_path = target.with_name(target.name + ".payload.json")
    result_path = target.with_name(target.name + ".result.json")
    temporary = target.with_name(target.name + ".tmp.png")
    payload = {
        "kind": "inference",
        "rows": list(rows),
        "placebo_rows": list(placebo_rows),
        "persistence": dict(persistence),
        "config": {
            "block_size_px": int(getattr(cfg, "block_size_px", 5)),
            "bootstrap_n": int(getattr(cfg, "bootstrap_n", 2000)),
            "bootstrap_seed": int(getattr(cfg, "bootstrap_seed", 0)),
            "ci_level": float(getattr(cfg, "ci_level", 0.90)),
            "mde_multiplier": float(getattr(cfg, "mde_multiplier", 2.8)),
        },
    }
    try:
        payload_path.write_text(
            json.dumps(payload, default=_json_default, allow_nan=True),
            encoding="utf-8",
        )
    except Exception as exc:
        return ["CHART_FAILED: could not serialise inference chart payload (%s)" % exc]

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
            "CHART_FAILED: inference chart subprocess timed out after %d s"
            % CHART_TIMEOUT_S
        )
    except Exception as exc:
        warnings.append(
            "CHART_FAILED: inference chart subprocess could not start (%s)" % exc
        )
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
            "CHART_FAILED: inference chart subprocess exited with code %d%s"
            % (completed.returncode, suffix)
        )
    if not target.is_file() and not any(
        warning.startswith("CHART_FAILED") for warning in warnings
    ):
        warnings.append("CHART_FAILED: inference chart subprocess produced no PNG")
    return warnings


def render_changes_chart(
    path: str | Path,
    *,
    summary: Mapping[str, Any],
    cover_rows: Sequence[Mapping[str, Any]],
    cfg: Any,
) -> list[str]:
    """Render the Phase 4 changes chart in an isolated child process."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload_path = target.with_name(target.name + ".payload.json")
    result_path = target.with_name(target.name + ".result.json")
    temporary = target.with_name(target.name + ".tmp.png")
    payload = {
        "kind": "changes",
        "summary": dict(summary),
        "cover_rows": list(cover_rows),
        "config": {
            "change_min_patch_px": int(getattr(cfg, "change_min_patch_px", 4)),
            "change_min_consecutive": int(
                getattr(cfg, "change_min_consecutive", 2)
            ),
            "change_pseudo_n": int(getattr(cfg, "change_pseudo_n", 100)),
        },
    }
    try:
        payload_path.write_text(
            json.dumps(payload, default=_json_default, allow_nan=True),
            encoding="utf-8",
        )
    except Exception as exc:
        return ["CHART_FAILED: could not serialise changes chart payload (%s)" % exc]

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
            "CHART_FAILED: changes chart subprocess timed out after %d s"
            % CHART_TIMEOUT_S
        )
    except Exception as exc:
        warnings.append(
            "CHART_FAILED: changes chart subprocess could not start (%s)" % exc
        )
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
            "CHART_FAILED: changes chart subprocess exited with code %d%s"
            % (completed.returncode, suffix)
        )
    if not target.is_file() and not any(
        warning.startswith("CHART_FAILED") for warning in warnings
    ):
        warnings.append("CHART_FAILED: changes chart subprocess produced no PNG")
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
            figure.savefig(temporary, dpi=110, format="png")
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


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def make_inference_chart(
    path: str | Path,
    *,
    rows: Sequence[Mapping[str, Any]],
    placebo_rows: Sequence[Mapping[str, Any]],
    persistence: Mapping[str, Any],
    config: Mapping[str, Any],
) -> list[str]:
    """Render the four-panel Phase 3 inference chart. Returns warnings."""
    warnings: list[str] = []
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:  # pragma: no cover - environment dependent
        return ["CHART_FAILED: matplotlib unavailable (%s)" % exc]

    try:
        ordered = sorted(rows, key=lambda row: int(row.get("season_year", 0)))
        figure, axes = plt.subplots(2, 2, figsize=(14, 10))
        ax_did, ax_placebo, ax_series, ax_rain = axes.ravel()
        years = [int(row["season_year"]) for row in ordered]

        # (1) DiD per season with CI bars, zero line and MDE band.
        plotted = False
        for year, row in zip(years, ordered):
            did = _number(row.get("did"))
            if did is None:
                continue
            plotted = True
            low = _number(row.get("ci_low"))
            high = _number(row.get("ci_high"))
            if low is not None and high is not None:
                ax_did.errorbar(
                    [year],
                    [did],
                    yerr=[[max(0.0, did - low)], [max(0.0, high - did)]],
                    fmt="o",
                    color="tab:blue",
                    capsize=4,
                )
            else:
                ax_did.plot([year], [did], "o", color="tab:blue")
            mde_value = _number(row.get("mde_80"))
            if mde_value is not None:
                ax_did.fill_between(
                    [year - 0.32, year + 0.32],
                    [-mde_value, -mde_value],
                    [mde_value, mde_value],
                    color="tab:gray",
                    alpha=0.18,
                    linewidth=0.0,
                )
        ax_did.axhline(0.0, color="black", linewidth=0.8)
        if plotted:
            ax_did.set_title("Seasonal DiD with bootstrap CI and MDE band")
            ax_did.set_ylabel("NDVI DiD (plot - control)")
            ax_did.set_xlabel("season year")
        else:
            _skip(ax_did, "no finite seasonal DiD")

        # (2) Placebo histogram for the latest complete season.
        latest_year = years[-1] if years else None
        latest_row = ordered[-1] if ordered else {}
        observed = _number(latest_row.get("did"))
        placebo_values = [
            value
            for value in (
                _number(row.get("did"))
                for row in placebo_rows
                if latest_year is not None
                and int(row.get("season_year", 0)) == int(latest_year)
            )
            if value is not None
        ]
        if placebo_values:
            ax_placebo.hist(placebo_values, bins=20, color="tab:orange", alpha=0.65)
            if observed is not None:
                ax_placebo.axvline(
                    observed, color="tab:red", linewidth=1.4, label="observed DiD"
                )
                ax_placebo.legend(fontsize=7, loc="best")
            ax_placebo.axvline(0.0, color="black", linewidth=0.8)
            ax_placebo.set_title("Spatial placebo, season %s" % latest_year)
            ax_placebo.set_xlabel("pseudo-plot DiD")
            ax_placebo.set_ylabel("count")
        else:
            _skip(ax_placebo, "no accepted placebo pseudo-plots")

        # (3) Seasonal DiD series with the Theil-Sen line when available.
        x_values = []
        y_values = []
        for row in ordered:
            did = _number(row.get("did"))
            x_value = _number(row.get("years_since_planting"))
            if did is None or x_value is None:
                continue
            x_values.append(x_value)
            y_values.append(did)
        if x_values:
            ax_series.plot(x_values, y_values, "o-", color="tab:green", linewidth=1.0)
            trend = (persistence or {}).get("trend") or {}
            slope = _number(trend.get("slope_per_year"))
            intercept = _number(trend.get("intercept"))
            if trend.get("available") and slope is not None and intercept is not None:
                line_x = [min(x_values), max(x_values)]
                ax_series.plot(
                    line_x,
                    [intercept + slope * value for value in line_x],
                    "--",
                    color="tab:red",
                    linewidth=1.2,
                    label="Theil-Sen slope %.4f/yr" % slope,
                )
                ax_series.legend(fontsize=7, loc="best")
            ax_series.axhline(0.0, color="black", linewidth=0.8)
            ax_series.set_title("Seasonal DiD series and trend")
            ax_series.set_xlabel("years since planting")
            ax_series.set_ylabel("NDVI DiD")
        else:
            _skip(ax_series, "no paired years/DID values")

        # (4) Rainfall anomaly difference with confounded flags.
        rain_years = []
        rain_values = []
        rain_colors = []
        for row in ordered:
            value = _number(row.get("rain_anom_diff_pp"))
            if value is None:
                continue
            rain_years.append(int(row["season_year"]))
            rain_values.append(value)
            rain_colors.append("tab:red" if row.get("rain_confounded") is True else "tab:cyan")
        if rain_values:
            ax_rain.bar(rain_years, rain_values, color=rain_colors)
            ax_rain.axhline(0.0, color="black", linewidth=0.8)
            ax_rain.set_title("Rain anomaly difference vs baseline (red = confounded)")
            ax_rain.set_xlabel("season year")
            ax_rain.set_ylabel("percentage points")
        else:
            _skip(ax_rain, "rainfall comparison unavailable")

        footer = (
            "block=%d px, n_boot=%d, seed=%d, CI=%.2f; descriptive trajectory "
            "evidence, not a verdict."
            % (
                int(config.get("block_size_px", 5)),
                int(config.get("bootstrap_n", 2000)),
                int(config.get("bootstrap_seed", 0)),
                float(config.get("ci_level", 0.90)),
            )
        )
        figure.suptitle("GeoSpectra audit inference - Phase 3", fontsize=13)
        figure.text(0.5, 0.01, footer, ha="center", fontsize=8)
        figure.tight_layout(rect=(0, 0.03, 1, 0.97))
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp.png")
        try:
            figure.savefig(temporary, dpi=110, format="png")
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


def _single_year_margin(axis: Any, values: Sequence[Any], pad: float = 0.5) -> None:
    """Give a one-point x-axis a readable span.

    Matplotlib autoscaling leaves a single year at the plot edge, which makes
    the marker hard to see.  When at least one finite value exists, widen the
    axis to a symmetric pad around the observed range.
    """
    finite = []
    for value in values:
        number = _number(value)
        if number is not None:
            finite.append(number)
    if not finite:
        return
    low = min(finite)
    high = max(finite)
    if high - low < 1e-12:
        low -= float(pad)
        high += float(pad)
    else:
        span = (high - low) * 0.1
        low -= span
        high += span
    try:
        axis.set_xlim(low, high)
    except Exception:
        pass


def make_changes_chart(
    path: str | Path,
    *,
    summary: Mapping[str, Any],
    cover_rows: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any],
) -> list[str]:
    """Render the four-panel Phase 4 changes chart. Returns warnings."""
    warnings: list[str] = []
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:  # pragma: no cover - environment dependent
        return ["CHART_FAILED: matplotlib unavailable (%s)" % exc]

    try:
        from .schemas import COVER_STATES

        summary = summary or {}
        figure, axes = plt.subplots(2, 2, figsize=(14, 10))
        ax_area, ax_season, ax_cal, ax_cover = axes.ravel()

        # (1) Persistent change area by mutually exclusive class.
        totals = summary.get("totals") or {}
        class_area = totals.get("class_area_ha") or {}
        class_names = [
            name
            for name in (
                "built_up_like",
                "bare_or_cleared",
                "vegetation_loss_other",
            )
            if name in class_area
        ]
        areas = [_number(class_area.get(name)) or 0.0 for name in class_names]
        if class_names and any(value > 0.0 for value in areas):
            positions = list(range(len(class_names)))
            ax_area.bar(positions, areas, color=("tab:red", "tab:orange", "tab:olive"))
            ax_area.set_xticks(positions)
            ax_area.set_xticklabels(
                [name.replace("_", "\n") for name in class_names], fontsize=8
            )
            ax_area.set_title("Persistent change by class")
            ax_area.set_ylabel("area (ha)")
            for position, value in zip(positions, areas):
                ax_area.text(
                    position,
                    value,
                    "%.3f" % value,
                    ha="center",
                    va="bottom",
                    fontsize=7,
                )
        else:
            _skip(ax_area, "no persistent change pixels")

        # (2) Changed fraction by season.
        season_rows = [
            row
            for row in (summary.get("seasons") or [])
            if isinstance(row, Mapping)
        ]
        years = []
        fractions = []
        for row in season_rows:
            value = _number(row.get("changed_fraction"))
            year = _number(row.get("year"))
            if value is None or year is None:
                continue
            years.append(int(year))
            fractions.append(value)
        if fractions:
            ax_season.bar(years, fractions, color="tab:blue", width=0.6)
            ax_season.set_title("Pixel change fraction by season")
            ax_season.set_xlabel("season year")
            ax_season.set_ylabel("share of evaluated pixels")
            _single_year_margin(ax_season, years)
        else:
            _skip(ax_season, "no evaluated change seasons")

        # (3) Placebo calibration distribution.
        calibration = summary.get("calibration") or {}
        placebo_fractions = [
            value
            for value in (
                _number(item) for item in (calibration.get("placebo_fractions") or [])
            )
            if value is not None
        ]
        observed = _number(calibration.get("observed_fraction"))
        if placebo_fractions:
            ax_cal.hist(
                placebo_fractions, bins=20, color="tab:purple", alpha=0.65
            )
            if observed is not None:
                ax_cal.axvline(
                    observed,
                    color="tab:red",
                    linewidth=1.4,
                    label="observed fraction",
                )
                ax_cal.legend(fontsize=7, loc="best")
            ax_cal.set_title(
                "Pseudo-plot calibration (n=%d)" % len(placebo_fractions)
            )
            ax_cal.set_xlabel("persistent-change fraction")
            ax_cal.set_ylabel("count")
        else:
            _skip(ax_cal, "no accepted pseudo-plots")

        # (4) Descriptive cover-state mix for the plot.
        plot_rows = [
            row
            for row in cover_rows
            if isinstance(row, Mapping) and str(row.get("region")) == "plot"
        ]
        plot_rows.sort(key=lambda row: int(row.get("season_year", 0)))
        cover_years = [int(row.get("season_year", 0)) for row in plot_rows]
        plotted = False
        for state in COVER_STATES:
            values = []
            for row in plot_rows:
                values.append(_number(row.get("%s_fraction" % state)))
            if all(value is None for value in values):
                continue
            plotted = True
            ax_cover.plot(
                cover_years,
                [value if value is not None else float("nan") for value in values],
                marker="o",
                markersize=3,
                linewidth=1.0,
                label=state.replace("_", " "),
            )
        if plotted:
            ax_cover.set_title("Plot cover-state mix (descriptive)")
            ax_cover.set_xlabel("season year")
            ax_cover.set_ylabel("fraction")
            ax_cover.set_ylim(0.0, 1.0)
            ax_cover.legend(fontsize=6, loc="best")
            _single_year_margin(ax_cover, cover_years)
        else:
            _skip(ax_cover, "no cover fractions")

        footer = (
            "min_consecutive=%d, min_patch=%d px, pseudo_n=%d; uncalibrated "
            "starting thresholds, evidence for field triage."
            % (
                int(config.get("change_min_consecutive", 2)),
                int(config.get("change_min_patch_px", 4)),
                int(config.get("change_pseudo_n", 100)),
            )
        )
        figure.suptitle("GeoSpectra audit changes - Phase 4", fontsize=13)
        figure.text(0.5, 0.01, footer, ha="center", fontsize=8)
        figure.tight_layout(rect=(0, 0.03, 1, 0.97))
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp.png")
        try:
            figure.savefig(temporary, dpi=110, format="png")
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
