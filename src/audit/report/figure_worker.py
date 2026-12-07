"""Child-process entry point for Phase 5B report figures.

Rendering is isolated so that a hard C-level crash in Matplotlib, NumPy,
rasterio or GDAL becomes a ``CHART_FAILED`` warning and a labelled placeholder
box in the report instead of terminating it.

Usage (invoked by :func:`src.audit.report.figures._render`):
    python figure_worker.py <payload.json> <output.png> <result.json>

Supported payload ``kind`` values: ``map``, ``trajectory``, ``did``,
``overview``.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _ensure_native_library_path() -> None:
    """Prepend the conda env's ``Library/bin`` to PATH.

    When ``python.exe`` is invoked directly instead of through ``conda
    activate``, Windows can load a mismatched BLAS/GDAL DLL from elsewhere on
    PATH (NumPy then dies with a C-level "procedure could not be found"
    error).  The env's own DLL directory must win.
    """
    for base in (Path(sys.prefix), Path(sys.executable).resolve().parent):
        candidate = base / "Library" / "bin"
        if not candidate.is_dir():
            continue
        current = os.environ.get("PATH", "")
        parts = [part for part in current.split(os.pathsep) if part]
        if str(candidate) not in parts:
            os.environ["PATH"] = os.pathsep.join([str(candidate)] + parts)
        break
    if not os.environ.get("GDAL_DATA"):
        for base in (Path(sys.prefix), Path(sys.executable).resolve().parent):
            gdal_data = base / "Library" / "share" / "gdal"
            if gdal_data.is_dir():
                os.environ["GDAL_DATA"] = str(gdal_data)
                break


_ensure_native_library_path()

import numpy as np  # noqa: E402  (must come after the PATH fix)


def _fail(result_path: Path, message: str) -> int:
    """Record a CHART_FAILED warning and leave no PNG behind."""
    try:
        result_path.write_text(
            json.dumps({"warnings": [message]}, ensure_ascii=True),
            encoding="utf-8",
        )
    except Exception:
        pass
    return 0


def _draw_map(payload: dict, output_path: Path) -> list[str]:
    """Latest-season NDVI composite with plot outline, control and changes."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Polygon as MplPolygon
    from matplotlib.collections import PatchCollection

    import rasterio
    from rasterio.plot import show
    from shapely.geometry import shape

    warnings: list[str] = []
    composite_tif = payload.get("composite_tif")
    boundary_geojson = payload.get("boundary_geojson")
    control_tif = payload.get("control_tif")
    changes_geojson = payload.get("changes_geojson")

    figure, ax = plt.subplots(figsize=(3.9, 2.7), dpi=150)
    ax.set_xticks([])
    ax.set_yticks([])

    ndvi = None
    transform = None
    if composite_tif:
        try:
            with rasterio.open(composite_tif) as src:
                # Bands are ndvi, bsi, ndbi, n_obs; NDVI is band 1.
                ndvi = src.read(1).astype("float32")
                nodata = src.nodata
                if nodata is not None:
                    ndvi[ndvi == nodata] = float("nan")
                transform = src.transform
        except Exception as exc:  # pragma: no cover - environment dependent
            warnings.append("CHART_FAILED: map composite unreadable (%s)" % exc)

    if ndvi is not None and transform is not None:
        finite = ndvi[~np.isnan(ndvi)]
        if finite.size:
            vlow, vhigh = float(np.percentile(finite, 2)), float(
                np.percentile(finite, 98)
            )
            if vhigh - vlow < 1e-6:
                vlow, vhigh = 0.0, 1.0
            show(
                ndvi,
                transform=transform,
                ax=ax,
                cmap="Greens",
                vmin=vlow,
                vmax=vhigh,
                alpha=0.85,
            )
    else:
        ax.text(0.5, 0.5, "NDVI composite unavailable", ha="center", va="center",
                fontsize=8, color="tab:red")
        ax.set_xticks([])
        ax.set_yticks([])

    # Plot outline.
    if boundary_geojson:
        try:
            geojson = json.loads(Path(boundary_geojson).read_text(encoding="utf-8"))
            geometry = geojson.get("geometry") or geojson
            geom = shape(geometry)
            polygons = geom.geoms if geom.geom_type == "MultiPolygon" else [geom]
            patches = []
            for polygon in polygons:
                exterior = polygon.exterior
                if exterior is not None:
                    patches.append(MplPolygon(list(exterior.coords), closed=True))
            if patches:
                collection = PatchCollection(
                    patches, facecolor="none", edgecolor="darkgreen",
                    linewidth=1.6, zorder=6,
                )
                ax.add_collection(collection)
        except Exception as exc:  # pragma: no cover - environment dependent
            warnings.append("CHART_FAILED: map boundary unreadable (%s)" % exc)

    # Control pixels lightly shaded.
    if control_tif:
        try:
            with rasterio.open(control_tif) as src:
                control = src.read(1)
            ctransform = src.transform
            if transform is not None and ctransform == transform and control.shape == ndvi.shape:
                shaded = np.zeros(ndvi.shape + (4,), dtype="float32")
                shaded[control == 1] = (0.55, 0.55, 0.55, 0.22)
                ax.imshow(shaded, extent=(
                    transform.c, transform.c + transform.a * ndvi.shape[1],
                    transform.f + transform.e * ndvi.shape[0], transform.f,
                ), origin="upper", zorder=5)
        except Exception as exc:  # pragma: no cover - environment dependent
            warnings.append("CHART_FAILED: map control layer unreadable (%s)" % exc)

    # Change polygons coloured by class.
    class_colours = {
        "built_up_like": "#c62828",
        "bare_or_cleared": "#e65100",
        "vegetation_loss_other": "#bf9000",
    }
    if changes_geojson:
        try:
            geojson = json.loads(Path(changes_geojson).read_text(encoding="utf-8"))
            features = geojson.get("features") or []
            drawn = 0
            patches = []
            labels = []
            for feature in features:
                if not isinstance(feature, dict):
                    continue
                geometry = feature.get("geometry") or {}
                properties = feature.get("properties") or {}
                try:
                    geom = shape(geometry)
                except Exception:
                    continue
                change_class = str(properties.get("change_class") or "none")
                colour = class_colours.get(change_class, "#666666")
                polygons = geom.geoms if geom.geom_type == "MultiPolygon" else [geom]
                for polygon in polygons:
                    exterior = polygon.exterior
                    if exterior is None:
                        continue
                    patches.append(MplPolygon(list(exterior.coords), closed=True))
                    labels.append(colour)
                    drawn += 1
            if patches:
                collection = PatchCollection(
                    patches, facecolor="none", edgecolor=labels, linewidth=1.4,
                    zorder=7,
                )
                ax.add_collection(collection)
            ax.text(
                0.985, 0.015, "change polygons: %d" % drawn,
                transform=ax.transAxes, ha="right", va="bottom", fontsize=6,
                color="black",
            )
        except Exception as exc:  # pragma: no cover - environment dependent
            warnings.append("CHART_FAILED: map changes unreadable (%s)" % exc)

    # North arrow and scale note.
    try:
        ax.annotate(
            "N", xy=(0.975, 0.975), xycoords="axes fraction", fontsize=9,
            fontweight="bold", ha="right", va="top",
            arrowprops=dict(arrowstyle="-|>", color="black", lw=1.2),
        )
    except Exception:
        pass
    ax.text(
        0.015, 0.035, "10 m pixels; north up", transform=ax.transAxes,
        fontsize=6, color="black",
    )
    year = payload.get("season_year")
    ax.set_title("NDVI composite %s" % (year if year is not None else ""), fontsize=8)
    figure.tight_layout(pad=0.3)
    temporary = output_path.with_name(output_path.name + ".tmp.png")
    try:
        figure.savefig(temporary, dpi=150, format="png")
        os.replace(temporary, output_path)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass
        plt.close(figure)
    return warnings


def _as_date(value: Any):
    from datetime import date

    text = str(value or "")[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _draw_trajectory(payload: dict, output_path: Path) -> list[str]:
    """Plot vs control NDVI per season; baseline shaded; planting date line."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates

    warnings: list[str] = []
    rows = payload.get("rows") or []
    plantation = _as_date(payload.get("plantation_start_date"))

    figure, ax = plt.subplots(figsize=(3.9, 2.7), dpi=150)

    plot_points: list[tuple[Any, float]] = []
    control_points: list[tuple[Any, float]] = []
    baseline_spans: list[tuple[Any, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        start = _as_date(row.get("season_start"))
        end = _as_date(row.get("season_end"))
        midpoint = None
        if start is not None and end is not None:
            midpoint = type(start).fromordinal(
                start.toordinal() + (end.toordinal() - start.toordinal()) // 2
            )
        region = str(row.get("region") or "")
        value = row.get("ndvi_mean")
        try:
            value = float(value)
        except (TypeError, ValueError):
            value = None
        if value is None or midpoint is None:
            continue
        if region == "plot":
            plot_points.append((midpoint, value))
        elif region == "control":
            control_points.append((midpoint, value))
        if row.get("is_baseline") is True and start is not None and end is not None:
            baseline_spans.append((start, end))

    for start, end in baseline_spans:
        ax.axvspan(start, end, color="tab:gray", alpha=0.08, zorder=1)
    if plot_points:
        plot_points.sort()
        ax.plot(
            [p[0] for p in plot_points], [p[1] for p in plot_points],
            marker="o", markersize=3, linewidth=1.0, color="tab:green",
            label="plot",
        )
    if control_points:
        control_points.sort()
        ax.plot(
            [p[0] for p in control_points], [p[1] for p in control_points],
            marker="o", markersize=3, linewidth=1.0, color="tab:gray",
            label="control",
        )
    if plantation is not None:
        ax.axvline(plantation, color="tab:red", linestyle="--", linewidth=1.0,
                   label="planting start", zorder=4)
    if plot_points or control_points or baseline_spans or plantation is not None:
        ax.set_title("NDVI: plot vs matched control", fontsize=8)
        ax.set_ylabel("NDVI", fontsize=7)
        ax.legend(fontsize=6, loc="best")
    else:
        ax.text(0.5, 0.5, "no seasonal NDVI series", ha="center", va="center",
                fontsize=7, color="tab:red")
        ax.set_xticks([])
        ax.set_yticks([])

    try:
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
        ax.tick_params(axis="x", labelrotation=30, labelsize=6)
        ax.tick_params(axis="y", labelsize=6)
    except Exception:
        pass
    figure.tight_layout(pad=0.3)
    temporary = output_path.with_name(output_path.name + ".tmp.png")
    try:
        figure.savefig(temporary, dpi=150, format="png")
        os.replace(temporary, output_path)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass
        plt.close(figure)
    return warnings


def _draw_did(payload: dict, output_path: Path) -> list[str]:
    """DiD per season with CI bars, robust placebo q05-q95 band, zero line."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    warnings: list[str] = []
    rows = payload.get("rows") or []
    placebo = payload.get("placebo") or []

    figure, ax = plt.subplots(figsize=(6.9, 2.2), dpi=150)

    ordered = sorted(
        (row for row in rows if isinstance(row, dict)),
        key=lambda row: row.get("season_year", 0),
    )
    years = [row.get("season_year") for row in ordered]
    dids = []
    lows = []
    highs = []
    x_positions = []
    for position, row in enumerate(ordered):
        did = row.get("did")
        low = row.get("ci_low")
        high = row.get("ci_high")
        try:
            did = float(did)
        except (TypeError, ValueError):
            continue
        try:
            low = float(low) if low is not None else None
        except (TypeError, ValueError):
            low = None
        try:
            high = float(high) if high is not None else None
        except (TypeError, ValueError):
            high = None
        dids.append(did)
        lows.append(low)
        highs.append(high)
        x_positions.append(position)

    placebo_by_year: dict[Any, tuple[float, float]] = {}
    for row in placebo:
        if not isinstance(row, dict):
            continue
        try:
            year = row.get("season_year")
            p05 = float(row.get("p05"))
            p95 = float(row.get("p95"))
        except (TypeError, ValueError):
            continue
        if year is not None:
            placebo_by_year[year] = (p05, p95)

    band_x = []
    band_low = []
    band_high = []
    for year, position in zip(years, x_positions):
        band = placebo_by_year.get(year)
        if band is not None:
            band_x.append(position)
            band_low.append(band[0])
            band_high.append(band[1])
    if band_x:
        ax.fill_between(band_x, band_low, band_high, color="tab:gray", alpha=0.18,
                        label="robust placebo q05-q95")

    if dids:
        ax.errorbar(
            x_positions, dids,
            yerr=[
                [max(0.0, dids[i] - (lows[i] if lows[i] is not None else dids[i]))
                 for i in range(len(dids))],
                [max(0.0, (highs[i] if highs[i] is not None else dids[i]) - dids[i])
                 for i in range(len(dids))],
            ],
            fmt="o", color="tab:blue", capsize=3, markersize=4, label="seasonal DiD",
        )
        ax.set_xticks(x_positions)
        ax.set_xticklabels([str(y) for y in years], fontsize=7)
        ax.set_title("Seasonal DiD with CI and placebo band", fontsize=8)
        ax.set_ylabel("NDVI DiD", fontsize=7)
        ax.legend(fontsize=6, loc="best")
    else:
        ax.text(0.5, 0.5, "no seasonal DiD rows", ha="center", va="center",
                fontsize=7, color="tab:red")
        ax.set_xticks([])
        ax.set_yticks([])

    ax.axhline(0.0, color="black", linewidth=0.8)
    ax.tick_params(axis="y", labelsize=6)
    figure.tight_layout(pad=0.3)
    temporary = output_path.with_name(output_path.name + ".tmp.png")
    try:
        figure.savefig(temporary, dpi=150, format="png")
        os.replace(temporary, output_path)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass
        plt.close(figure)
    return warnings


def _draw_overview(payload: dict, output_path: Path) -> list[str]:
    """Portfolio overview: one row per plot with verdict state and confidence."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    warnings: list[str] = []
    rows = [row for row in (payload.get("rows") or []) if isinstance(row, dict)]
    height = max(2.2, 0.38 * max(1, len(rows)) + 1.3)
    figure, ax = plt.subplots(figsize=(7.2, height), dpi=150)
    ax.set_xlim(0.0, 1.0)
    ax.set_ylim(0.0, float(max(1, len(rows))))
    ax.invert_yaxis()
    ax.axis("off")

    colours = {
        "on_track": "#2e7d32",
        "likely_non_compliant": "#c62828",
        "needs_field_verification": "#ef6c00",
        "insufficient_data": "#6d6d6d",
        "unknown": "#546e7a",
    }

    if not rows:
        ax.text(
            0.5, 0.5, "No plots found", ha="center", va="center",
            fontsize=9, color="tab:red",
        )
    else:
        for position, row in enumerate(rows):
            y = position + 0.5
            state = str(row.get("state") or "unknown")
            colour = colours.get(state, colours["unknown"])
            ax.add_patch(
                Rectangle(
                    (0.0, y - 0.32), 0.17, 0.64,
                    facecolor=colour, edgecolor="none",
                )
            )
            ax.text(
                0.008, y, state.replace("_", " "), va="center", ha="left",
                fontsize=6.3, color="white", fontweight="bold",
            )
            name = str(row.get("name") or row.get("plot_id") or "")
            if len(name) > 44:
                name = name[:41] + "..."
            ax.text(0.185, y, name, va="center", ha="left", fontsize=7.0)
            confidence = row.get("confidence")
            if confidence is None:
                confidence_text = "confidence n/a"
            else:
                try:
                    confidence_text = "confidence %.2f" % float(confidence)
                except (TypeError, ValueError):
                    confidence_text = "confidence n/a"
            ax.text(
                0.835, y, confidence_text, va="center", ha="left",
                fontsize=6.3, color="#333333",
            )
            if row.get("synthetic"):
                ax.text(
                    0.995, y, "SYNTHETIC", va="center", ha="right",
                    fontsize=5.8, color="#b26a00",
                )

    ax.set_title("Portfolio overview: %d plot(s)" % len(rows), fontsize=8.5)
    figure.tight_layout(pad=0.35)
    temporary = output_path.with_name(output_path.name + ".tmp.png")
    try:
        figure.savefig(temporary, dpi=150, format="png")
        os.replace(temporary, output_path)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass
        plt.close(figure)
    return warnings


_KIND_DRAWERS = {
    "map": _draw_map,
    "trajectory": _draw_trajectory,
    "did": _draw_did,
    "overview": _draw_overview,
}


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) != 3:
        print("Error: figure_worker expects payload, output and result paths.")
        return 2
    payload_path = Path(arguments[0])
    output_path = Path(arguments[1])
    result_path = Path(arguments[2])

    project_root = str(Path(__file__).resolve().parent.parent.parent)
    if project_root not in sys.path:
        sys.path.insert(0, project_root)

    try:
        payload = json.loads(payload_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return _fail(result_path, "CHART_FAILED: could not read chart payload: %s" % exc)

    kind = payload.get("kind")
    drawer = _KIND_DRAWERS.get(kind)
    if drawer is None:
        return _fail(result_path, "CHART_FAILED: unknown figure kind: %r" % kind)

    try:
        warnings = drawer(dict(payload), output_path)
    except Exception as exc:  # pragma: no cover - child must never crash the parent
        try:
            if output_path.exists():
                output_path.unlink()
        except OSError:
            pass
        return _fail(result_path, "CHART_FAILED: %s: %s" % (type(exc).__name__, exc))

    try:
        result_path.write_text(
            json.dumps({"warnings": list(warnings)}, ensure_ascii=True),
            encoding="utf-8",
        )
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
