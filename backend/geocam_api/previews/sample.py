"""Point sampling for the workspace inspector.

Returns the value the run's raster stores at a lon/lat point, or ``null`` for
NoData or a point outside the raster extent.  It does not derive any index.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import rasterio

from ..jobs.models import Artifact
from .models import SampleResponse


def _transform_lonlat(src_crs, lon: float, lat: float) -> tuple[float, float]:
    from rasterio.warp import transform as warp_transform

    if str(src_crs) in {"EPSG:4326", "OGC:CRS84"}:
        return lon, lat
    xs, ys = warp_transform("EPSG:4326", src_crs, [lon], [lat])
    return xs[0], ys[0]


def _is_nodata(value: Any, nodata: Any) -> bool:
    if value is None:
        return True
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    if number != number:  # NaN
        return True
    if nodata is None:
        return False
    try:
        return bool(number == float(nodata))
    except (TypeError, ValueError):
        return False


def sample_artifact(
    *, run_id: str, workspace: str | Path, artifact: Artifact, lon: float, lat: float
) -> SampleResponse:
    path = (Path(workspace) / artifact.path).resolve()
    try:
        path.relative_to(Path(workspace).resolve())
    except ValueError:
        return SampleResponse(
            run_id=run_id,
            artifact_id=artifact.id,
            lon=lon,
            lat=lat,
            layer=artifact.path,
            value=None,
            outside_extent=True,
        )
    if not path.is_file():
        return SampleResponse(
            run_id=run_id,
            artifact_id=artifact.id,
            lon=lon,
            lat=lat,
            layer=artifact.path,
            value=None,
            outside_extent=True,
        )
    try:
        with rasterio.open(path) as dataset:
            if dataset.crs is None:
                return SampleResponse(
                    run_id=run_id,
                    artifact_id=artifact.id,
                    lon=lon,
                    lat=lat,
                    layer=artifact.path,
                    value=None,
                    nodata=True,
                )
            x, y = _transform_lonlat(dataset.crs, lon, lat)
            bounds = dataset.bounds
            if not (bounds.left <= x <= bounds.right and bounds.bottom <= y <= bounds.top):
                return SampleResponse(
                    run_id=run_id,
                    artifact_id=artifact.id,
                    lon=lon,
                    lat=lat,
                    layer=artifact.path,
                    value=None,
                    outside_extent=True,
                )
            row, col = dataset.index(x, y, op="floor")
            if row < 0 or col < 0 or row >= dataset.height or col >= dataset.width:
                return SampleResponse(
                    run_id=run_id,
                    artifact_id=artifact.id,
                    lon=lon,
                    lat=lat,
                    layer=artifact.path,
                    value=None,
                    outside_extent=True,
                )
            descriptions = list(dataset.descriptions)
            values: dict[str, Any] = {}
            primary = None
            any_valid = False
            for index in range(1, dataset.count + 1):
                window = dataset.read(index, window=((row, row + 1), (col, col + 1)))
                raw = window[0, 0]
                key = descriptions[index - 1] or ("band_%d" % index)
                if _is_nodata(raw, dataset.nodata):
                    values[key] = None
                else:
                    value = float(raw)
                    values[key] = value
                    any_valid = True
                    if primary is None:
                        primary = value
            date = None
            for key, value in dataset.tags().items():
                text = str(value)
                if len(text) >= 10 and text[4] == "-" and text[7] == "-":
                    date = text[:10]
                    break
            return SampleResponse(
                run_id=run_id,
                artifact_id=artifact.id,
                lon=lon,
                lat=lat,
                date=date,
                layer=artifact.path,
                value=primary if dataset.count == 1 else values,
                bands=values if dataset.count > 1 else None,
                nodata=not any_valid,
                outside_extent=False,
            )
    except Exception:
        return SampleResponse(
            run_id=run_id,
            artifact_id=artifact.id,
            lon=lon,
            lat=lat,
            layer=artifact.path,
            value=None,
            nodata=True,
        )