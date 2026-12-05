"""Input hashing and staleness detection for the Phase 3 analysis.

The analysis key includes a digest of every lightweight input that Phase 2/3
reads (manifests, indexes, rainfall, masks, reference rasters and the
boundary).  Individual scene GeoTIFFs are much larger, so their SHA-256 hashes
live in the analysis manifest and a sidecar keyed by ``(path, size, mtime)``
makes repeated runs cheap.

All paths written into a manifest are relative to the plot directory so an
analysis folder is portable and hashing is independent of the absolute root.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping

from .cache import PlotPaths, read_json, write_json_atomic
from .hashing import canonical_json_bytes, sha256_file, sha256_hex

HASH_CACHE_NAME = "_input_hash_cache.json"
HASH_CACHE_VERSION = 1

# The lightweight inputs named by the Phase 3 contract.  Missing files are
# recorded with a null hash so that a later appearance changes the digest.
_LIGHTWEIGHT_FILES = (
    "acquisition_manifest.json",
    "s2/index.json",
    "s1/index.json",
    "rainfall/chirps_monthly.csv",
    "plot_mask.tif",
    "worldcover/worldcover_gs.tif",
    "hansen/hansen_gfc.tif",
    "../boundary.geojson",
)


def relative_to_plot(path: str | Path, paths: PlotPaths) -> str:
    """Return a forward-slash path relative to the plot directory."""
    target = Path(path)
    try:
        return str(target.relative_to(paths.plot_dir)).replace("\\", "/")
    except ValueError:
        return str(target).replace("\\", "/")


def lightweight_paths(paths: PlotPaths) -> list[tuple[str, Path]]:
    """Return the ``(relative path, absolute path)`` lightweight inputs."""
    pairs: list[tuple[str, Path]] = []
    for relative in _LIGHTWEIGHT_FILES:
        if relative.startswith("../"):
            target = paths.plot_dir / relative
            label = relative[3:]
        else:
            target = paths.cache_dir / relative
            label = "cache/%s/%s" % (paths.cache_key[:16], relative)
        pairs.append((label, target))
    return pairs


def _hash_cache_path(paths: PlotPaths) -> Path:
    return paths.plot_dir / "analysis" / HASH_CACHE_NAME


def _load_hash_cache(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"version": HASH_CACHE_VERSION, "entries": {}}
    try:
        payload = read_json(path)
    except Exception:
        return {"version": HASH_CACHE_VERSION, "entries": {}}
    if not isinstance(payload, Mapping) or payload.get("version") != HASH_CACHE_VERSION:
        return {"version": HASH_CACHE_VERSION, "entries": {}}
    entries = payload.get("entries")
    if not isinstance(entries, Mapping):
        return {"version": HASH_CACHE_VERSION, "entries": {}}
    return {"version": HASH_CACHE_VERSION, "entries": dict(entries)}


def _write_hash_cache(path: Path, cache: Mapping[str, Any]) -> None:
    try:
        write_json_atomic(path, {"version": HASH_CACHE_VERSION, "entries": cache.get("entries", {})})
    except Exception:
        # A cache failure must never fail the analysis; it only costs time.
        pass


def _stat(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return (int(stat.st_size), int(stat.st_mtime_ns))


def _cached_hash(
    path: Path,
    relative: str,
    entries: dict[str, Any],
) -> tuple[str | None, dict[str, Any] | None]:
    """Return ``(sha256, updated_entry)`` for one file using the sidecar."""
    stat = _stat(path)
    if stat is None:
        entries.pop(relative, None)
        return (None, None)
    size, mtime_ns = stat
    existing = entries.get(relative)
    if (
        isinstance(existing, Mapping)
        and existing.get("size") == size
        and existing.get("mtime_ns") == mtime_ns
        and isinstance(existing.get("sha256"), str)
    ):
        return (str(existing["sha256"]), dict(existing))
    digest = sha256_file(path)
    entry = {"size": size, "mtime_ns": mtime_ns, "sha256": digest}
    entries[relative] = entry
    return (digest, entry)


def collect_lightweight_hashes(
    paths: PlotPaths,
    *,
    write_cache: bool = True,
) -> tuple[dict[str, str | None], str]:
    """Hash every lightweight input and return ``(hashes, inputs_digest)``."""
    cache_path = _hash_cache_path(paths)
    cache = _load_hash_cache(cache_path)
    entries = cache["entries"]
    hashes: dict[str, str | None] = {}
    for relative, target in lightweight_paths(paths):
        digest, _ = _cached_hash(target, relative, entries)
        hashes[relative] = digest
    if write_cache:
        _write_hash_cache(cache_path, cache)
    pairs = sorted([[relative, hashes[relative]] for relative in hashes])
    return hashes, sha256_hex(canonical_json_bytes(pairs))


def compute_inputs_digest(hashes: Mapping[str, str | None]) -> str:
    """Digest of sorted ``(relative path, sha256)`` pairs."""
    pairs = sorted([[str(key), value] for key, value in hashes.items()])
    return sha256_hex(canonical_json_bytes(pairs))


def used_scene_paths(
    paths: PlotPaths,
    *,
    include_sentinel1: bool = True,
) -> dict[str, Path]:
    """Return every scene file actually used by the phase, keyed relatively."""
    scenes: dict[str, Path] = {}
    if paths.s2_index.is_file():
        try:
            index = read_json(paths.s2_index)
        except Exception:
            index = {}
        for scene in index.get("scenes") or []:
            if scene.get("skipped") or not scene.get("file"):
                continue
            target = paths.s2_dir / str(scene["file"])
            scenes[relative_to_plot(target, paths)] = target
    if include_sentinel1 and paths.s1_index.is_file():
        try:
            index = read_json(paths.s1_index)
        except Exception:
            index = {}
        for scene in index.get("scenes") or []:
            if not scene.get("file"):
                continue
            target = paths.s1_dir / str(scene["file"])
            scenes[relative_to_plot(target, paths)] = target
    return scenes


def collect_scene_hashes(
    paths: PlotPaths,
    scene_paths: Mapping[str, Path],
    *,
    write_cache: bool = True,
) -> dict[str, dict[str, Any]]:
    """Hash used scene files lazily and return manifest-ready metadata."""
    cache_path = _hash_cache_path(paths)
    cache = _load_hash_cache(cache_path)
    entries = cache["entries"]
    result: dict[str, dict[str, Any]] = {}
    for relative in sorted(scene_paths):
        digest, entry = _cached_hash(Path(scene_paths[relative]), relative, entries)
        if digest is None or entry is None:
            continue
        result[relative] = {
            "sha256": digest,
            "size": int(entry["size"]),
            "mtime_ns": int(entry["mtime_ns"]),
        }
    if write_cache:
        _write_hash_cache(cache_path, cache)
    return result


def verify_lightweight_inputs(
    manifest: Mapping[str, Any],
    paths: PlotPaths,
    *,
    write_cache: bool = True,
) -> list[str]:
    """Verify that the lightweight inputs still match the manifest."""
    problems: list[str] = []
    hashes, digest = collect_lightweight_hashes(paths, write_cache=write_cache)
    expected_digest = manifest.get("inputs_digest")
    if expected_digest is not None and digest != expected_digest:
        problems.append("input digest changed")
    expected_hashes = manifest.get("input_hashes")
    if isinstance(expected_hashes, Mapping):
        for relative, expected in expected_hashes.items():
            actual = hashes.get(str(relative))
            if actual != expected:
                problems.append("input hash mismatch: %s" % relative)
                break
    return problems


def verify_scene_inputs(
    manifest: Mapping[str, Any],
    paths: PlotPaths,
    *,
    write_cache: bool = True,
) -> list[str]:
    """Verify size/mtime and (when either changed) hashes of used scenes."""
    problems: list[str] = []
    expected = manifest.get("scene_files")
    if not isinstance(expected, Mapping):
        return problems
    scene_paths = {
        str(relative): paths.plot_dir / str(relative) for relative in expected
    }
    actual = collect_scene_hashes(paths, scene_paths, write_cache=write_cache)
    for relative, info in expected.items():
        if not isinstance(info, Mapping):
            continue
        path = paths.plot_dir / str(relative)
        if not path.is_file():
            problems.append("scene input missing: %s" % relative)
            break
        current = actual.get(str(relative))
        if current is None or current.get("sha256") != info.get("sha256"):
            problems.append("scene input hash mismatch: %s" % relative)
            break
    return problems


def file_signature(path: str | Path) -> dict[str, Any] | None:
    """Small helper used by tests and diagnostics."""
    target = Path(path)
    stat = _stat(target)
    if stat is None:
        return None
    return {"size": stat[0], "mtime_ns": stat[1]}


__all__ = [
    "HASH_CACHE_NAME",
    "collect_lightweight_hashes",
    "collect_scene_hashes",
    "compute_inputs_digest",
    "file_signature",
    "lightweight_paths",
    "relative_to_plot",
    "used_scene_paths",
    "verify_lightweight_inputs",
    "verify_scene_inputs",
]
