"""Phase 5B report figures.

All figures are rendered in an isolated child process (``figure_worker.py``)
following the existing :mod:`src.audit.charts` / :mod:`src.audit.chart_worker`
pattern: matplotlib is imported only in the child, so a hard C-level crash
becomes a ``CHART_FAILED`` warning and a labelled placeholder box instead of
aborting the report.  Successful PNGs are written into
``reports/<bundle_id>/figures/`` and kept for the UI.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any, Mapping

FIGURE_TIMEOUT_S = 180

_KINDS = ("map", "trajectory", "did", "overview")


def _json_default(value: Any) -> Any:
    if isinstance(value, date):
        return value.isoformat()
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    return str(value)


def _worker() -> Path:
    return Path(__file__).with_name("figure_worker.py")


def _native_library_bin() -> Path | None:
    """Return the conda env's ``Library/bin`` when it exists."""
    for base in (Path(sys.prefix), Path(sys.executable).resolve().parent):
        candidate = base / "Library" / "bin"
        if candidate.is_dir():
            return candidate
    return None


def _child_environment() -> dict[str, str]:
    environment = dict(os.environ)
    library_bin = _native_library_bin()
    if library_bin is not None:
        current = environment.get("PATH", "")
        parts = [part for part in current.split(os.pathsep) if part]
        if str(library_bin) not in parts:
            environment["PATH"] = os.pathsep.join([str(library_bin)] + parts)
    project_root = str(Path(__file__).resolve().parent.parent.parent)
    environment["PYTHONPATH"] = os.pathsep.join(
        [project_root, environment.get("PYTHONPATH", "")]
    ).strip(os.pathsep)
    if not environment.get("GDAL_DATA"):
        for base in (Path(sys.prefix), Path(sys.executable).resolve().parent):
            gdal_data = base / "Library" / "share" / "gdal"
            if gdal_data.is_dir():
                environment["GDAL_DATA"] = str(gdal_data)
                break
    return environment


def _render(
    kind: str,
    output_path: Path,
    *,
    payload: Mapping[str, Any],
) -> tuple[Path | None, list[str]]:
    """Render one figure in a child process.

    Returns ``(png_path_or_none, warnings)``.  On any failure the PNG is not
    produced and the warnings contain a ``CHART_FAILED`` entry.
    """
    assert kind in _KINDS, kind
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload_path = output_path.with_name(output_path.name + ".payload.json")
    result_path = output_path.with_name(output_path.name + ".result.json")
    temporary = output_path.with_name(output_path.name + ".tmp.png")

    serialisable = {key: value for key, value in dict(payload).items()}
    try:
        payload_path.write_text(
            json.dumps(serialisable, default=_json_default, allow_nan=True),
            encoding="utf-8",
        )
    except Exception as exc:
        return None, ["CHART_FAILED: could not serialise %s figure payload (%s)" % (kind, exc)]

    environment = _child_environment()
    warnings: list[str] = []
    completed = None
    try:
        completed = subprocess.run(
            [
                sys.executable,
                str(_worker()),
                str(payload_path),
                str(output_path),
                str(result_path),
            ],
            capture_output=True,
            text=True,
            timeout=FIGURE_TIMEOUT_S,
            env=environment,
        )
    except subprocess.TimeoutExpired:
        warnings.append(
            "CHART_FAILED: %s figure subprocess timed out after %d s"
            % (kind, FIGURE_TIMEOUT_S)
        )
    except Exception as exc:
        warnings.append(
            "CHART_FAILED: %s figure subprocess could not start (%s)" % (kind, exc)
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
            "CHART_FAILED: %s figure subprocess exited with code %d%s"
            % (kind, completed.returncode, suffix)
        )
    if not output_path.is_file() and not any(
        warning.startswith("CHART_FAILED") for warning in warnings
    ):
        warnings.append("CHART_FAILED: %s figure subprocess produced no PNG" % kind)
    return (output_path if output_path.is_file() else None, warnings)


def render_map_figure(
    output_path: str | Path,
    *,
    composite_tif: str | Path | None,
    boundary_geojson: str | Path | None,
    control_tif: str | Path | None,
    changes_geojson: str | Path | None,
    season_year: Any,
) -> tuple[Path | None, list[str]]:
    """Latest-season NDVI map: composite, plot outline, control pixels, change polygons."""
    payload: dict[str, Any] = {
        "kind": "map",
        "composite_tif": str(composite_tif) if composite_tif else None,
        "boundary_geojson": str(boundary_geojson) if boundary_geojson else None,
        "control_tif": str(control_tif) if control_tif else None,
        "changes_geojson": str(changes_geojson) if changes_geojson else None,
        "season_year": season_year,
    }
    return _render("map", Path(output_path), payload=payload)


def render_trajectory_figure(
    output_path: str | Path,
    *,
    rows: list[Mapping[str, Any]],
    plantation_start_date: Any,
) -> tuple[Path | None, list[str]]:
    """Plot vs control NDVI per season, baseline shaded, planting date line."""
    payload: dict[str, Any] = {
        "kind": "trajectory",
        "rows": list(rows),
        "plantation_start_date": plantation_start_date,
    }
    return _render("trajectory", Path(output_path), payload=payload)


def render_did_figure(
    output_path: str | Path,
    *,
    rows: list[Mapping[str, Any]],
    placebo: list[Mapping[str, Any]],
) -> tuple[Path | None, list[str]]:
    """DiD per season with CI bars, robust placebo q05-q95 band, zero line."""
    payload: dict[str, Any] = {
        "kind": "did",
        "rows": list(rows),
        "placebo": list(placebo),
    }
    return _render("did", Path(output_path), payload=payload)


def render_overview_figure(
    output_path: str | Path,
    *,
    rows: list[Mapping[str, Any]],
) -> tuple[Path | None, list[str]]:
    """Portfolio overview: one row per plot with verdict state and confidence."""
    payload: dict[str, Any] = {
        "kind": "overview",
        "rows": list(rows),
    }
    return _render("overview", Path(output_path), payload=payload)


__all__ = [
    "render_map_figure",
    "render_trajectory_figure",
    "render_did_figure",
    "render_overview_figure",
]
