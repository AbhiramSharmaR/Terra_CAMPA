"""Per-site 2-98% band stretch computed once from the SOURCE cache.

The stretch is stored in ``geocam_cache/sites/{site_id}/stretch.json`` together
with hashes of the source files it was derived from.  Because the source cache
is immutable, the same stretch is reused for every date and every run of that
site, which is what the before/after swipe needs.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Reflectance fallback (Sentinel-2 L2A surface reflectance scaled by 10 000).
_FALLBACK = {"p2": 200.0, "p98": 3200.0}
_SAMPLE_SCENES = 8


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cache_root(source_dir: Path) -> Path | None:
    for candidate in (source_dir / "cache", source_dir):
        if candidate.is_dir() and any(candidate.glob("*/s2/index.json")):
            return candidate
        if candidate.is_dir() and any(candidate.glob("s2/index.json")):
            return candidate
    return None


def _scene_dir(source_dir: Path) -> Path | None:
    for pattern in ("cache/*/s2", "s2"):
        for candidate in sorted(source_dir.glob(pattern)):
            if candidate.is_dir() and any(candidate.glob("*.tif")):
                return candidate
    return None


def _source_hashes(source_dir: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for pattern in ("cache/*/acquisition_manifest.json", "acquisition_manifest.json",
                    "cache/*/s2/index.json", "s2/index.json"):
        for path in sorted(source_dir.glob(pattern)):
            try:
                hashes[path.relative_to(source_dir).as_posix()] = _sha256_file(path)
            except OSError:
                continue
    return hashes


def _sample_scenes(scene_dir: Path) -> list[Path]:
    scenes = sorted(scene_dir.glob("*.tif"))
    if not scenes:
        return []
    if len(scenes) <= _SAMPLE_SCENES:
        return scenes
    step = max(1, len(scenes) // _SAMPLE_SCENES)
    return scenes[::step][:_SAMPLE_SCENES]


def _compute(source_dir: Path) -> dict[str, Any]:
    scene_dir = _scene_dir(source_dir)
    bands: dict[str, dict[str, float]] = {}
    if scene_dir is not None:
        try:
            import numpy as np
            import rasterio
        except Exception:  # pragma: no cover
            np = None  # type: ignore
            rasterio = None  # type: ignore
        if np is not None and rasterio is not None:
            samples: dict[str, list[Any]] = {}
            for scene in _sample_scenes(scene_dir):
                try:
                    with rasterio.open(scene) as dataset:
                        descriptions = list(dataset.descriptions)
                        for index in range(1, dataset.count + 1):
                            name = descriptions[index - 1] or ("band_%d" % index)
                            if name not in {"B02", "B03", "B04", "B08", "B11", "B12"}:
                                continue
                            data = dataset.read(index, masked=True)
                            valid = data.compressed()
                            if valid.size == 0:
                                continue
                            # subsample large arrays for speed and determinism
                            if valid.size > 200_000:
                                valid = valid[:: max(1, valid.size // 200_000)]
                            samples.setdefault(name, []).append(
                                np.percentile(valid.astype("float64"), [2, 98])
                            )
                except Exception:
                    continue
            for name, values in samples.items():
                if not values:
                    continue
                stacked = np.vstack(values)
                bands[name] = {
                    "p2": round(float(np.median(stacked[:, 0])), 2),
                    "p98": round(float(np.median(stacked[:, 1])), 2),
                }
    return {
        "site_source": str(source_dir),
        "bands": bands,
        "source_hashes": _source_hashes(source_dir),
        "computed_utc": datetime.now(timezone.utc).isoformat(),
    }


def stretch_path(cache_root: Path, site_id: str) -> Path:
    return cache_root / "sites" / site_id / "stretch.json"


def load_or_compute_site_stretch(
    source_dir: str | Path, site_id: str, cache_root: str | Path
) -> dict[str, Any]:
    """Return the site stretch, computing and caching it on first use."""

    source = Path(source_dir).resolve()
    store = stretch_path(Path(cache_root), site_id)
    current_hashes = _source_hashes(source)
    if store.is_file():
        try:
            existing = json.loads(store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = None
        if (
            isinstance(existing, dict)
            and existing.get("source_hashes") == current_hashes
            and existing.get("bands")
        ):
            return existing
    computed = _compute(source)
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(
        json.dumps(computed, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    return computed


def band_stretch(stretch: dict[str, Any], band: str) -> tuple[float, float]:
    bands = stretch.get("bands") or {}
    entry = bands.get(band)
    if not entry:
        return _FALLBACK["p2"], _FALLBACK["p98"]
    return float(entry["p2"]), float(entry["p98"])


def stretch_for_bands(
    stretch: dict[str, Any], bands: list[str]
) -> dict[str, list[float]]:
    return {band: list(band_stretch(stretch, band)) for band in bands}