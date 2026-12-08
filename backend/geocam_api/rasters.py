"""Read-only raster metadata helpers shared by the artifact index and previews.

``rasterio`` is imported lazily so importing the API never pays for GDAL unless a
raster is actually inspected.  Nothing here computes or alters data; it only
reports what the pipeline already wrote.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

#: Sentinel-2 band order used by the prepared cache (see B1 catalogue).
S2_BAND_ORDER = ("B02", "B03", "B04", "B08", "B11", "B12")


def _jsonify(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonify(item) for item in value]
    return str(value)


def _value_range(dataset) -> list[float] | None:
    try:
        import numpy as np
    except Exception:  # pragma: no cover - numpy is a hard dependency
        return None
    try:
        arr = dataset.read(masked=True).astype("float64")
    except Exception:
        return None
    if arr.count() == 0:
        return None
    low = float(np.ma.min(arr))
    high = float(np.ma.max(arr))
    if low != low or high != high:  # NaN
        return None
    return [low, high]


def raster_metadata(path: str | Path, *, compute_range: bool = True) -> dict[str, Any]:
    """Return the B1 metadata for a raster, or an ``error`` key when unreadable."""

    import rasterio

    target = Path(path)
    try:
        with rasterio.open(target) as dataset:
            transform = dataset.transform
            pixel_x = float(abs(transform.a)) if transform.a else None
            pixel_y = float(abs(transform.e)) if transform.e else None
            bounds = dataset.bounds
            meta: dict[str, Any] = {
                "crs": str(dataset.crs) if dataset.crs else None,
                "crs_epsg": dataset.crs.to_epsg() if dataset.crs else None,
                "transform": [
                    transform.a,
                    transform.b,
                    transform.c,
                    transform.d,
                    transform.e,
                    transform.f,
                ],
                "width": dataset.width,
                "height": dataset.height,
                "pixel_size": [pixel_x, pixel_y],
                "resolution_m": pixel_x,
                "count": dataset.count,
                "dtypes": list(dataset.dtypes),
                "nodata": dataset.nodata,
                "descriptions": [d or None for d in dataset.descriptions],
                "tags": {k: _jsonify(v) for k, v in dataset.tags().items()},
                "band_tags": [
                    {k: _jsonify(v) for k, v in dataset.tags(i).items()}
                    for i in range(1, dataset.count + 1)
                ],
                "bounds_native": [
                    float(bounds.left),
                    float(bounds.bottom),
                    float(bounds.right),
                    float(bounds.top),
                ],
            }
            if compute_range:
                meta["value_range"] = _value_range(dataset)
            # Date tags: any tag whose value parses as an ISO date.
            date_tags: dict[str, str] = {}
            for key, value in meta["tags"].items():
                text = str(value)
                if len(text) >= 10 and text[4] == "-" and text[7] == "-":
                    try:
                        date.fromisoformat(text[:10])
                    except ValueError:
                        continue
                    date_tags[key] = text[:10]
            meta["date_tags"] = date_tags
            return meta
    except Exception as exc:  # pragma: no cover - defensive
        return {"error": str(exc)}


def scene_date_from_name(name: str) -> str | None:
    """Parse the acquisition date from a Sentinel scene filename.

    Handles ``S2A_MSIL2A_YYYYMMDDT...`` and Sentinel-1 ``S1A_..._YYYYMMDDT...``
    filenames.  Returns ``YYYY-MM-DD`` or ``None``.
    """

    stem = Path(name).name
    for token in stem.split("_"):
        if len(token) >= 8 and token[:8].isdigit():
            try:
                parsed = date(
                    int(token[0:4]), int(token[4:6]), int(token[6:8])
                )
            except ValueError:
                continue
            return parsed.isoformat()
    return None


def date_window(start: str, end: str) -> list[str]:
    """All ISO dates from ``start`` to ``end`` inclusive (small helper)."""

    first = date.fromisoformat(start)
    last = date.fromisoformat(end)
    out: list[str] = []
    cursor = first
    while cursor <= last:
        out.append(cursor.isoformat())
        cursor += timedelta(days=1)
    return out