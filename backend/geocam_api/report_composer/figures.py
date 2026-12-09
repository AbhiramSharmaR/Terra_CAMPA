"""Server-side figures for the GeoCAM assessment report.

Presentation only: every value comes from the run's own ``timeseries``
endpoint data.  Missing periods are true gaps (never interpolated).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def _series(points: list[dict[str, Any]], key: str) -> tuple[list[float | None], list[float | None]]:
    years: list[float | None] = []
    values: list[float | None] = []
    for point in points:
        if point.get("missing"):
            continue
        year = point.get("season_year")
        years.append(float(year) if isinstance(year, (int, float)) else None)
        container = point.get(key) or {}
        value = container.get("ndvi_mean") if isinstance(container, dict) else None
        values.append(float(value) if isinstance(value, (int, float)) else None)
    return years, values


def _rainfall(points: list[dict[str, Any]]) -> tuple[list[float], list[float]]:
    years: list[float] = []
    values: list[float] = []
    for point in points:
        if point.get("missing"):
            continue
        year = point.get("season_year")
        rain = point.get("rainfall") or {}
        value = rain.get("mm") if isinstance(rain, dict) else None
        if isinstance(year, (int, float)) and isinstance(value, (int, float)):
            years.append(float(year))
            values.append(float(value))
    return years, values


def trajectory_chart(timeseries: dict[str, Any], out_path: Path) -> Path | None:
    """Render a presentation-only NDVI/rainfall trajectory PNG."""

    points = timeseries.get("series") or []
    plot_years, plot_values = _series(points, "plot")
    control_years, control_values = _series(points, "control")
    rain_years, rain_values = _rainfall(points)
    if not plot_years and not control_years:
        return None

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(10.0, 4.2), dpi=150)
    ax.plot(plot_years, plot_values, "-o", color="#1F3D2B", label="Site NDVI", markersize=4)
    if control_years:
        ax.plot(
            control_years,
            control_values,
            "--s",
            color="#b7791f",
            label="Matched control NDVI",
            markersize=3,
        )
    ax.set_xlabel("Season year")
    ax.set_ylabel("NDVI")
    ax.grid(True, color="#DDE3D4", linewidth=0.7)
    ax.set_title("Vegetation trajectory (NDVI)", color="#1F3D2B", fontsize=12, loc="left")

    handles, labels = ax.get_legend_handles_labels()
    if rain_values:
        rain_ax = ax.twinx()
        rain_ax.bar(
            rain_years,
            rain_values,
            width=0.5,
            alpha=0.25,
            color="#3f6e7a",
            label="Rainfall (mm)",
        )
        rain_ax.set_ylabel("Rainfall (mm, season window)", color="#3f6e7a")
        rain_ax.tick_params(axis="y", colors="#3f6e7a")
        rain_handles, rain_labels = rain_ax.get_legend_handles_labels()
        handles += rain_handles
        labels += rain_labels

    ax.legend(handles, labels, loc="best", frameon=False, fontsize=8)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, transparent=False)
    plt.close(fig)
    return out_path
