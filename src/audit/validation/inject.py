"""Injection harness: modify a copy of an existing Phase 1 cache.

The pipeline under test runs unmodified on the copy.  The original cache is
never touched.

SPECTRAL RULES
--------------
NDVI-change with brightness S held constant:
    S = B08 + B04
    B08' = S * (1 + NDVI') / 2
    B04' = S * (1 - NDVI') / 2
    => exact target NDVI, preserves S.

BSI rise for bare/cleared (additionally applied after NDVI rule):
    After the NDVI step above the bands already satisfy the new NDVI.
    We additionally shift B11 up and B03 down by delta to raise BSI:
        BSI = (B11 + B04 - B08 - B03) / (B11 + B04 + B08 + B03)
    Raising B11 by delta_B11 and lowering B03 by delta_B03 (= delta_B11)
    while keeping B04 and B08 unchanged raises the numerator by 2*delta
    and raises the denominator by 0 (symmetric).
    We set delta_B11 = 0.5 * target_bsi_rise * (B11 + B03) so that
    bsi_rise is fractional relative to the current denominator contribution.
    This is an approximation; the exact BSI delta depends on current values.

Built-up paste:
    Sample real built-up reference spectra from WorldCover class 1 pixels
    inside the control ring of the SAME scene (valid pixels only), selected
    deterministically (sorted flat-index, seeded selection), and assign them
    to the patch pixels.

All modified values are clipped to [1, 10000].
Masks and S1/other sources are never touched.
Only valid pixels (all six bands > 0) are modified.
Nothing is injected before the plantation start date.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from ..cache import PlotPaths, read_json, write_json_atomic
from ..config import AuditConfig, acquisition_fingerprint, analysis_key
from ..hashing import canonical_json_bytes, sha256_hex
from ..schemas import PlotInput

# WorldCover class codes (from src/data/download_data.py via WORLDCOVER_TO_GEOSPECTRA)
_WORLDCOVER_BUILT_UP_GS = 1  # GeoSpectra class 1 = urban/built-up

# Band indices in the uint16 raster (B02, B03, B04, B08, B11, B12 = 0-indexed 1..6)
_BAND_NAMES = ("B02", "B03", "B04", "B08", "B11", "B12")
_B02 = 0
_B03 = 1
_B04 = 2
_B08 = 3
_B11 = 4
_B12 = 5

INJECTION_TRUTH_FILE = "injection_truth.json"
INJECTED_MANIFEST_WARNING = (
    "INJECTED: synthetic modification, see injection_truth.json"
)


@dataclass
class InjectionScenario:
    """Parameterised injection scenario specification."""

    name: str
    seed: int
    parameters: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "seed": self.seed,
            "parameters": dict(self.parameters),
        }


def _plot_id_for_injection(source_plot_id: str, scenario_name: str, rep: int, seed: int) -> str:
    """Generate a deterministic plot_id for an injected copy."""
    h = hashlib.sha256(
        ("%s|%s|%d|%d" % (source_plot_id, scenario_name, rep, seed)).encode()
    ).hexdigest()[:12]
    return "inj-%s" % h


def _load_scene(path: Path) -> np.ndarray:
    """Load a uint16 scene raster as (bands, height, width)."""
    import rasterio
    with rasterio.open(path) as src:
        return src.read()  # (bands, H, W) uint16


def _write_scene(path: Path, data: np.ndarray, template_path: Path) -> None:
    """Write a uint16 scene raster using the template's metadata.

    Band descriptions are per-band metadata and are *not* part of
    ``template.meta``.  They must be copied explicitly or downstream readers
    reject the scene ("missing band description(s): B02, ...").  This was the
    real cause of the Phase 5A greening-run failure.

    The destination is always a brand-new file: data is written to a temporary
    sibling and then atomically renamed over ``path``.  ``os.replace`` unlinks
    an existing destination directory entry; it never writes through a hard
    link, so a linked source file can not be modified.
    """
    import rasterio
    with rasterio.open(template_path) as template:
        meta = template.meta.copy()
        descriptions = template.descriptions
        dataset_tags = template.tags()
        band_tags = [template.tags(index + 1) for index in range(template.count)]
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".scene_", suffix=".tif.tmp")
    os.close(fd)
    try:
        with rasterio.open(tmp, "w", **meta) as dst:
            dst.write(data)
            if descriptions:
                dst.descriptions = descriptions
            for index, tags in enumerate(band_tags):
                if tags:
                    dst.update_tags(index + 1, **tags)
            if dataset_tags:
                dst.update_tags(**dataset_tags)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _all_valid_mask(data: np.ndarray) -> np.ndarray:
    """Return (H, W) bool mask where ALL bands > 0."""
    return np.all(data > 0, axis=0)


def _apply_ndvi_target(
    data: np.ndarray,
    pixel_mask: np.ndarray,
    ndvi_target: float,
) -> np.ndarray:
    """Apply NDVI' to selected pixels, preserving S = B08 + B04.

    Exact formula:
        S = B08 + B04
        B08' = S * (1 + ndvi_target) / 2
        B04' = S * (1 - ndvi_target) / 2
    """
    out = data.copy()
    rows, cols = np.where(pixel_mask)
    if len(rows) == 0:
        return out
    b04 = out[_B04, rows, cols].astype(np.float64)
    b08 = out[_B08, rows, cols].astype(np.float64)
    s = b04 + b08
    new_b08 = s * (1.0 + ndvi_target) / 2.0
    new_b04 = s * (1.0 - ndvi_target) / 2.0
    out[_B08, rows, cols] = np.clip(np.round(new_b08), 1, 10000).astype(np.uint16)
    out[_B04, rows, cols] = np.clip(np.round(new_b04), 1, 10000).astype(np.uint16)
    return out


def _apply_bsi_rise(
    data: np.ndarray,
    pixel_mask: np.ndarray,
    bsi_rise: float,
) -> np.ndarray:
    """Raise BSI by approximately bsi_rise on pixel_mask by adjusting B11 and B03.

    BSI = (B11 + B04 - B08 - B03) / (B11 + B04 + B08 + B03)

    We raise B11 by delta and lower B03 by delta, where
        delta = 0.5 * bsi_rise * (B11 + B03)
    This keeps the denominator change first-order small and raises the
    numerator by 2*delta.  Values are clipped to [1, 10000].
    """
    out = data.copy()
    rows, cols = np.where(pixel_mask)
    if len(rows) == 0:
        return out
    b03 = out[_B03, rows, cols].astype(np.float64)
    b11 = out[_B11, rows, cols].astype(np.float64)
    delta = 0.5 * float(bsi_rise) * (b11 + b03)
    new_b11 = np.clip(np.round(b11 + delta), 1, 10000).astype(np.uint16)
    new_b03 = np.clip(np.round(b03 - delta), 1, 10000).astype(np.uint16)
    out[_B11, rows, cols] = new_b11
    out[_B03, rows, cols] = new_b03
    return out


def _sample_builtup_spectra(
    scene_data: np.ndarray,
    worldcover_path: Path,
    grid_shape: tuple[int, int],
    rng: np.random.Generator,
    n_pixels: int,
) -> np.ndarray | None:
    """Sample built-up reference spectra from the control ring.

    Selects WorldCover class 1 (built-up/urban in GeoSpectra codes) pixels
    that are valid in the scene, sorted by flat index for determinism, then
    randomly subsampled to n_pixels.

    Returns (n_pixels, n_bands) uint16 array, or None if no built-up pixels.
    """
    import rasterio

    if not worldcover_path.is_file():
        return None
    try:
        with rasterio.open(worldcover_path) as src:
            wc = src.read(1)
    except Exception:
        return None

    H, W = grid_shape
    if wc.shape != (H, W):
        return None

    built_mask = (wc == _WORLDCOVER_BUILT_UP_GS)
    valid_mask = _all_valid_mask(scene_data)
    candidate_mask = built_mask & valid_mask
    rows, cols = np.where(candidate_mask)
    if len(rows) == 0:
        return None

    # Sort by flat index for determinism before random selection
    flat_idx = rows * W + cols
    order = np.argsort(flat_idx, kind="stable")
    rows = rows[order]
    cols = cols[order]

    n_avail = len(rows)
    if n_avail >= n_pixels:
        chosen = rng.choice(n_avail, size=n_pixels, replace=False)
        chosen_rows = rows[np.sort(chosen)]
        chosen_cols = cols[np.sort(chosen)]
    else:
        # Repeat with replacement if not enough built-up pixels
        chosen = rng.choice(n_avail, size=n_pixels, replace=True)
        chosen_rows = rows[chosen]
        chosen_cols = cols[chosen]

    spectra = scene_data[:, chosen_rows, chosen_cols].T  # (n_pixels, bands)
    return spectra.astype(np.uint16)


def _contiguous_blob(
    pixel_rows: np.ndarray,
    pixel_cols: np.ndarray,
    fraction: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    """Select a contiguous circular blob covering ~fraction of the pixel set."""
    n_total = len(pixel_rows)
    if n_total == 0:
        return pixel_rows, pixel_cols
    n_target = max(1, int(round(fraction * n_total)))

    # Find centroid and select pixels closest to a seeded random centre
    flat_idx = np.arange(n_total)
    seed_idx = int(rng.integers(0, n_total))
    centre_r = float(pixel_rows[seed_idx])
    centre_c = float(pixel_cols[seed_idx])
    dist = (pixel_rows.astype(np.float64) - centre_r) ** 2 + (
        pixel_cols.astype(np.float64) - centre_c
    ) ** 2
    order = np.argsort(dist, kind="stable")
    selected = order[:n_target]
    return pixel_rows[selected], pixel_cols[selected]


def _injection_date(
    scene_dates: list[str],
    plantation_start: date,
    rng: np.random.Generator,
    min_post_scenes: int = 6,
) -> str | None:
    """Return a seeded injection date with at least min_post_scenes afterwards.

    The date must be strictly after plantation_start.
    """
    post = [
        d for d in scene_dates
        if d > plantation_start.isoformat()
    ]
    if len(post) < min_post_scenes + 1:
        # Not enough scenes; pick the earliest post-planting date
        if post:
            return post[0]
        return None
    # Pick from indices that leave at least min_post_scenes after
    n_eligible = len(post) - min_post_scenes
    idx = int(rng.integers(0, n_eligible))
    chosen = post[idx]
    return chosen


def _validate_explicit_injection_date(
    value: Any,
    scene_dates: list[str],
    plantation_start: date,
    min_post_scenes: int = 6,
) -> str:
    """Validate an explicit ``parameters.injection_date`` ISO date."""
    if not isinstance(value, str):
        raise ValueError(
            "parameters.injection_date must be an ISO date string YYYY-MM-DD"
        )
    try:
        chosen = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(
            "parameters.injection_date must be a real ISO date YYYY-MM-DD: %r"
            % (value,)
        ) from exc
    if chosen <= plantation_start:
        raise ValueError(
            "parameters.injection_date %s must be after plantation start %s"
            % (chosen.isoformat(), plantation_start.isoformat())
        )
    n_after = sum(1 for d in scene_dates if d >= chosen.isoformat())
    if n_after < min_post_scenes:
        raise ValueError(
            "parameters.injection_date %s leaves only %d valid scene(s) "
            "afterwards; at least %d are required"
            % (chosen.isoformat(), n_after, min_post_scenes)
        )
    return chosen.isoformat()


def _first_scene_at_least_days_after(
    scene_dates: list[str],
    plantation_start: date,
    days: int,
) -> str | None:
    """Return the first valid scene at least *days* after plantation start."""
    cutoff = plantation_start + timedelta(days=int(days))
    for raw in sorted(scene_dates):
        try:
            d = date.fromisoformat(str(raw)[:10])
        except ValueError:
            continue
        if d > plantation_start and d >= cutoff:
            return d.isoformat()
    return None


def _integral_sums(values: np.ndarray, k: int) -> np.ndarray:
    """Return k x k window sums for all fully inside top-left positions."""
    arr = np.asarray(values, dtype=np.int64)
    integral = np.pad(arr.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    return (
        integral[k:, k:]
        - integral[:-k, k:]
        - integral[k:, :-k]
        + integral[:-k, :-k]
    )


def _legacy_patch_pixels(
    plot_rows: np.ndarray,
    plot_cols: np.ndarray,
    k: int,
    rng: np.random.Generator,
    shape: tuple[int, int],
) -> tuple[np.ndarray, np.ndarray, tuple[int, int] | None]:
    """Old seeded-centre placement, retained as the documented fallback."""
    H, W = shape
    centre_idx = int(rng.integers(0, len(plot_rows)))
    cr = int(plot_rows[centre_idx])
    cc = int(plot_cols[centre_idx])
    half = k // 2
    pr_list: list[int] = []
    pc_list: list[int] = []
    for dr in range(-half, half + 1):
        for dc in range(-half, half + 1):
            nr, nc = cr + dr, cc + dc
            if 0 <= nr < H and 0 <= nc < W:
                pr_list.append(nr)
                pc_list.append(nc)
    return (
        np.array(pr_list, dtype=np.int64),
        np.array(pc_list, dtype=np.int64),
        (cr - half, cc - half),
    )


def _choose_least_builtup_patch(
    plot_rows: np.ndarray,
    plot_cols: np.ndarray,
    k: int,
    worldcover_path: Path,
    grid_shape: tuple[int, int],
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, float | None, tuple[int, int] | None, str | None]:
    """Choose the k x k in-mask window with the fewest built-up pixels.

    Returns (rows, cols, nonbuilt_fraction, origin, warning).  When the
    WorldCover raster is absent or unusable, the legacy placement is used and
    a warning is returned.
    """
    H, W = grid_shape
    if int(k) < 1:
        raise ValueError("encroach_patch parameter k must be >= 1")
    k = int(k)

    def _fallback(reason: str):
        rows, cols, origin = _legacy_patch_pixels(
            plot_rows, plot_cols, k, rng, (H, W)
        )
        return rows, cols, None, origin, reason

    if not worldcover_path.is_file():
        return _fallback(
            "worldcover raster unavailable; used legacy seeded-centre patch placement"
        )
    try:
        import rasterio
        with rasterio.open(worldcover_path) as src:
            wc = src.read(1)
    except Exception:
        return _fallback(
            "worldcover raster unreadable; used legacy seeded-centre patch placement"
        )
    if wc.shape != (H, W):
        return _fallback(
            "worldcover raster does not match the scene grid; used legacy "
            "seeded-centre patch placement"
        )

    mask = np.zeros((H, W), dtype=bool)
    mask[plot_rows, plot_cols] = True
    mask_sums = _integral_sums(mask, k)
    inside = mask_sums == k * k
    if not np.any(inside):
        return _fallback(
            "no %dx%d window fits fully inside the plot mask; used legacy "
            "seeded-centre patch placement" % (k, k)
        )
    built = (wc == _WORLDCOVER_BUILT_UP_GS).astype(np.int64)
    built_sums = _integral_sums(built, k)
    nonbuilt = (k * k) - built_sums
    scores = np.where(inside, nonbuilt, -1)
    best = int(scores.max())
    candidates = np.argwhere(scores == best)
    pick = int(rng.integers(0, len(candidates)))
    r0, c0 = (int(v) for v in candidates[pick])
    rows = np.array(
        [r0 + dr for dr in range(k) for _ in range(k)], dtype=np.int64
    )
    cols = np.array(
        [c0 + dc for _ in range(k) for dc in range(k)], dtype=np.int64
    )
    fraction = best / float(k * k)
    return rows, cols, fraction, (r0, c0), None


# Files smaller than this are always copied, never hard-linked.
_SMALL_FILE_BYTES = 5 * 1024 * 1024

# Small text/metadata formats are always copied even if large.
_COPY_SUFFIXES = frozenset({
    ".json", ".csv", ".txt", ".geojson", ".xml", ".yaml", ".yml", ".md",
})
_COPY_NAMES = frozenset({"index.json", "acquisition_manifest.json"})


def _same_file(src: Path, dst: Path) -> bool:
    try:
        return src.exists() and dst.exists() and os.path.samefile(src, dst)
    except OSError:
        return False


def _prepare_destination(src: Path, dst: Path) -> bool:
    """Ensure *dst* is a fresh directory entry, never a link to *src*.

    Returns False when src and dst are literally the same file (nothing to do),
    True when the caller may create *dst*.
    """
    if _same_file(src, dst):
        return False
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    return True


def _must_copy(path: Path) -> bool:
    """True when a file must be byte-copied instead of hard-linked."""
    lower_name = path.name.lower()
    if lower_name in _COPY_NAMES:
        return True
    if path.suffix.lower() in _COPY_SUFFIXES:
        return True
    try:
        return int(path.stat().st_size) < _SMALL_FILE_BYTES
    except OSError:
        return True


def _copy_fresh(src: Path, dst: Path) -> bool:
    """Copy *src* to a brand-new *dst*.  Never writes through an existing file."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not _prepare_destination(src, dst):
        return False
    shutil.copy2(src, dst)
    return True


def _link_fresh(src: Path, dst: Path) -> bool:
    """Hard-link *src* to a brand-new *dst*; copy if linking is unsupported."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not _prepare_destination(src, dst):
        return False
    try:
        os.link(src, dst)
        return True
    except (OSError, AttributeError):
        shutil.copy2(src, dst)
        return False


def _copy_or_link(src: Path, dst: Path) -> bool:
    """Copy or hard-link *src* to *dst*.  Returns True if hard-linked.

    Only files that provably will never be rewritten are hard-linked; every
    JSON/CSV/index/manifest file and every file below 5 MB is copied so that a
    later in-place write can never reach the source cache.
    """
    if _must_copy(src):
        _copy_fresh(src, dst)
        return False
    return _link_fresh(src, dst)


def _make_new_plot_id(source_plot_id: str, scenario_name: str, rep: int, seed: int) -> str:
    h = sha256_hex(
        canonical_json_bytes({
            "source": source_plot_id,
            "scenario": scenario_name,
            "rep": rep,
            "seed": seed,
        })
    )[:12]
    return "inj-%s" % h


def make_injected_cache(
    source_plot_json: str | Path,
    source_cache_dir: str | Path,
    out_root: str | Path,
    scenario: InjectionScenario,
    rng_seed: int,
    cfg: AuditConfig | None = None,
    rep: int = 0,
) -> dict[str, Any]:
    """Create an injected copy of a Phase 1 cache under out_root.

    Parameters
    ----------
    source_plot_json:
        Path to the original plot.json.
    source_cache_dir:
        Path to the cache directory containing the acquisition_manifest.json
        and scene files (e.g. ``data/audit/<plot_id>/cache/<key16>/``).
    out_root:
        Root directory for the new injected plot directory.
    scenario:
        Injection scenario specification (name, seed, parameters).
    rng_seed:
        Seed for the injection RNG.
    cfg:
        AuditConfig used for the original acquisition.  Defaults to AuditConfig().
    rep:
        Repetition index (used to vary placement/date).

    Returns
    -------
    dict with keys: plot_id, plot_json, cache_dir, cache_key, truth_path,
        injection_date, affected_scene_ids, modified_pixels, notes.
    """
    if cfg is None:
        cfg = AuditConfig()
    source_plot = PlotInput.from_file(source_plot_json)
    source_cache = Path(source_cache_dir)
    out_root_path = Path(out_root)

    rng = np.random.default_rng(rng_seed + rep)

    # Read the acquisition manifest from the source cache
    manifest_path = source_cache / "acquisition_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError("acquisition_manifest.json not found: %s" % manifest_path)
    manifest = read_json(manifest_path)

    # Read scene index
    s2_index_path = source_cache / "s2" / "index.json"
    if not s2_index_path.is_file():
        raise FileNotFoundError("s2/index.json not found: %s" % s2_index_path)
    s2_index = read_json(s2_index_path)
    scenes = [s for s in (s2_index.get("scenes") or []) if not s.get("skipped") and s.get("file")]

    scene_dates = sorted(str(s.get("datetime_utc", ""))[:10] for s in scenes)
    plantation_start = source_plot.plantation_start_date

    # Determine injection date.  An explicit parameters.injection_date always
    # wins and is validated strictly; defaults differ by scenario.
    inject_date_str = None
    injection_date_rationale = None
    explicit_date = scenario.parameters.get("injection_date")
    if explicit_date is not None:
        inject_date_str = _validate_explicit_injection_date(
            explicit_date, scene_dates, plantation_start, min_post_scenes=6
        )
        injection_date_rationale = "explicit parameters.injection_date"
    elif scenario.name in ("greening", "greening_then_loss"):
        inject_date_str = plantation_start.isoformat()
        injection_date_rationale = (
            "greening ramp starts at the plantation start date "
            "(0 at start, delta_final at the last scene)"
        )
    elif scenario.name in ("step_loss", "encroach_patch"):
        inject_date_str = _first_scene_at_least_days_after(
            scene_dates, plantation_start, 270
        )
        if inject_date_str is None:
            raise ValueError(
                "No valid S2 scene at least 270 days after plantation start "
                "for scenario %s." % scenario.name
            )
        injection_date_rationale = (
            "first valid S2 scene at least 270 days after plantation start"
        )
    elif scenario.name == "transient_dip":
        inject_date_str = _injection_date(
            scene_dates, plantation_start, rng, min_post_scenes=6
        )
        if inject_date_str is None:
            inject_date_str = scene_dates[-1] if scene_dates else None
        injection_date_rationale = "seeded random eligible post-planting scene"
    elif scenario.name != "null" and scene_dates:
        # Unknown new scenario: preserve the old seeded behaviour.
        inject_date_str = _injection_date(
            scene_dates, plantation_start, rng, min_post_scenes=6
        )
        injection_date_rationale = "seeded random eligible post-planting scene"

    # Choose which scenes to modify
    affected_scenes: list[dict] = []
    if inject_date_str is not None:
        for s in scenes:
            scene_date = str(s.get("datetime_utc", ""))[:10]
            if scene_date >= inject_date_str:
                affected_scenes.append(s)

    # Determine plot pixel coordinates from the source cache
    plot_mask_path = source_cache / "plot_mask.tif"
    plot_rows: np.ndarray | None = None
    plot_cols: np.ndarray | None = None
    grid_shape: tuple[int, int] | None = None
    if plot_mask_path.is_file():
        try:
            import rasterio
            with rasterio.open(plot_mask_path) as src:
                mask_arr = src.read(1)
                grid_shape = (src.height, src.width)
            plot_rows, plot_cols = np.where(mask_arr > 0)
        except Exception:
            pass

    # Determine patch for encroach_patch.  Placement maximises the number of
    # non-built-up WorldCover pixels inside a fully in-mask k x k window.
    patch_rows: np.ndarray = np.array([], dtype=np.int64)
    patch_cols: np.ndarray = np.array([], dtype=np.int64)
    patch_nonbuilt_fraction: float | None = None
    patch_origin: tuple[int, int] | None = None
    patch_warning: str | None = None
    k = int(scenario.parameters.get("k", 5))
    if (
        scenario.name == "encroach_patch"
        and plot_rows is not None
        and len(plot_rows) > 0
        and grid_shape is not None
    ):
        patch_rows, patch_cols, patch_nonbuilt_fraction, patch_origin, patch_warning = (
            _choose_least_builtup_patch(
                plot_rows,
                plot_cols,
                k,
                source_cache / "worldcover" / "worldcover_gs.tif",
                grid_shape,
                rng,
            )
        )

    # Build the blob for step_loss
    blob_rows: np.ndarray = np.array([], dtype=np.int64)
    blob_cols: np.ndarray = np.array([], dtype=np.int64)
    if plot_rows is not None and len(plot_rows) > 0:
        f = float(scenario.parameters.get("f", 0.5))
        blob_rows, blob_cols = _contiguous_blob(plot_rows, plot_cols, f, rng)

    # Set up greening_then_loss season counting
    post_scene_dates = sorted(
        str(s.get("datetime_utc", ""))[:10]
        for s in scenes
        if str(s.get("datetime_utc", ""))[:10] > plantation_start.isoformat()
    )
    # Group into seasons (simplistic: year of scene date)
    post_years = sorted({d[:4] for d in post_scene_dates})
    n_post_years = len(post_years)

    # Build new plot id
    new_plot_id = _make_new_plot_id(
        source_plot.plot_id, scenario.name, rep, rng_seed
    )
    new_plot_dir = out_root_path / new_plot_id
    new_plot_dir.mkdir(parents=True, exist_ok=True)

    # Cache key: computed by Phase 1 from boundary+window+grid+fingerprint.
    # The key does NOT contain the plot_id, so the same key resolves for the
    # new plot_id through the normal Phase 1 key computation.
    cache_key_full = str(manifest.get("cache_key", ""))
    cache_key16 = cache_key_full[:16] if len(cache_key_full) >= 16 else cache_key_full
    new_cache_dir = new_plot_dir / "cache" / cache_key16

    # Refuse to operate on a destination that overlaps the source cache.  Such a
    # layout would make a later cleanup capable of deleting source evidence.
    resolved_source = source_cache.resolve()
    resolved_dest = new_cache_dir.resolve()
    if (
        resolved_dest == resolved_source
        or resolved_source in resolved_dest.parents
        or resolved_dest in resolved_source.parents
    ):
        raise ValueError(
            "Refusing to inject into %s: it overlaps the source cache %s"
            % (new_cache_dir, source_cache)
        )
    new_cache_dir.mkdir(parents=True, exist_ok=True)

    # Compute the exact set of scene files that will be rewritten BEFORE any
    # linking, so those files are never hard-linked into the injected cache.
    affected_scene_ids_all: list[str] = [str(s.get("scene_id", "")) for s in affected_scenes]
    affected_files_set: set[str] = {str(s.get("file", "")) for s in affected_scenes}
    modified_rel_paths: set[str] = {
        "s2/" + name for name in affected_files_set if name
    }

    # Copy/link all files except scene TIFs that will be modified
    modified_scene_ids: list[str] = sorted(modified_rel_paths)
    linked_count = 0
    copied_count = 0

    def _process_cache_tree(src_dir: Path, dst_dir: Path) -> None:
        nonlocal linked_count, copied_count
        for item in src_dir.rglob("*"):
            if not item.is_file():
                continue
            rel = item.relative_to(src_dir)
            rel_str = str(rel).replace("\\", "/")
            dst_path = dst_dir / rel
            # Skip the acquisition manifest (we'll rewrite it as a fresh file)
            if rel_str == "acquisition_manifest.json":
                continue
            # S2 scene files that are affected: rewritten to a fresh file later
            if rel_str in modified_rel_paths:
                continue
            # Everything else: copy small/metadata files, link only large rasters
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            if _copy_or_link(item, dst_path):
                linked_count += 1
            else:
                copied_count += 1

    _process_cache_tree(source_cache, new_cache_dir)

    # WorldCover path for built-up sampling
    worldcover_path = new_cache_dir / "worldcover" / "worldcover_gs.tif"

    # Process each affected scene
    pixel_modifications: list[dict] = []
    for scene_meta in affected_scenes:
        fname = str(scene_meta.get("file", ""))
        src_path = source_cache / "s2" / fname
        dst_path = new_cache_dir / "s2" / fname
        if not src_path.is_file():
            continue
        dst_path.parent.mkdir(parents=True, exist_ok=True)

        scene_data = _load_scene(src_path)
        valid_mask_full = _all_valid_mask(scene_data)
        _, H, W = scene_data.shape
        if grid_shape is None:
            grid_shape = (H, W)

        mod_data = scene_data.copy()

        scene_date = str(scene_meta.get("datetime_utc", ""))[:10]
        # Fraction of the way through the post-planting period (for greening)
        post_dates_sorted = sorted(
            str(s.get("datetime_utc", ""))[:10]
            for s in scenes
            if str(s.get("datetime_utc", ""))[:10] >= (inject_date_str or "")
        )
        progress = 0.0
        if post_dates_sorted and len(post_dates_sorted) > 1:
            idx_in_post = post_dates_sorted.index(scene_date) if scene_date in post_dates_sorted else 0
            progress = idx_in_post / (len(post_dates_sorted) - 1)

        if scenario.name == "null":
            # Identity: copy unmodified
            pass

        elif scenario.name == "greening":
            delta_final = float(scenario.parameters.get("delta_final", 0.05))
            delta = delta_final * progress
            if plot_rows is not None and len(plot_rows) > 0:
                pixel_mask = np.zeros((H, W), dtype=bool)
                valid_plot = valid_mask_full[plot_rows, plot_cols]
                pixel_mask[plot_rows[valid_plot], plot_cols[valid_plot]] = True
                # Compute new NDVI as baseline_ndvi + delta
                b04f = mod_data[_B04].astype(np.float64)
                b08f = mod_data[_B08].astype(np.float64)
                with np.errstate(all="ignore"):
                    ndvi_current = np.where(
                        (b08f + b04f) > 0,
                        (b08f - b04f) / (b08f + b04f),
                        0.0,
                    )
                ndvi_new = np.clip(ndvi_current + delta, -1.0 + 1e-6, 1.0 - 1e-6)
                rows_v, cols_v = np.where(pixel_mask)
                for r, c in zip(rows_v, cols_v):
                    s_val = float(mod_data[_B08, r, c]) + float(mod_data[_B04, r, c])
                    tgt = float(ndvi_new[r, c])
                    new_b08 = s_val * (1.0 + tgt) / 2.0
                    new_b04 = s_val * (1.0 - tgt) / 2.0
                    mod_data[_B08, r, c] = int(np.clip(round(new_b08), 1, 10000))
                    mod_data[_B04, r, c] = int(np.clip(round(new_b04), 1, 10000))
                pixel_modifications.append({
                    "scene_id": str(scene_meta.get("scene_id")),
                    "type": "ndvi_shift",
                    "delta_ndvi": float(delta),
                    "n_pixels": int(np.sum(valid_plot)),
                })

        elif scenario.name == "step_loss":
            m = float(scenario.parameters.get("m", 0.20))
            if len(blob_rows) > 0:
                valid_blob = valid_mask_full[blob_rows, blob_cols]
                pixel_mask = np.zeros((H, W), dtype=bool)
                pixel_mask[blob_rows[valid_blob], blob_cols[valid_blob]] = True
                b04f = mod_data[_B04].astype(np.float64)
                b08f = mod_data[_B08].astype(np.float64)
                with np.errstate(all="ignore"):
                    ndvi_current = np.where(
                        (b08f + b04f) > 0,
                        (b08f - b04f) / (b08f + b04f),
                        0.0,
                    )
                ndvi_new = np.clip(ndvi_current - m, -1.0 + 1e-6, 1.0 - 1e-6)
                rows_v, cols_v = np.where(pixel_mask)
                for r, c in zip(rows_v, cols_v):
                    s_val = float(mod_data[_B08, r, c]) + float(mod_data[_B04, r, c])
                    tgt = float(ndvi_new[r, c])
                    new_b08 = s_val * (1.0 + tgt) / 2.0
                    new_b04 = s_val * (1.0 - tgt) / 2.0
                    mod_data[_B08, r, c] = int(np.clip(round(new_b08), 1, 10000))
                    mod_data[_B04, r, c] = int(np.clip(round(new_b04), 1, 10000))
                # BSI rise
                bsi_rise = float(scenario.parameters.get("bsi_rise", 0.08))
                mod_data = _apply_bsi_rise(mod_data, pixel_mask, bsi_rise)
                pixel_modifications.append({
                    "scene_id": str(scene_meta.get("scene_id")),
                    "type": "step_loss",
                    "delta_ndvi": -m,
                    "bsi_rise": bsi_rise,
                    "n_pixels": int(np.sum(valid_blob)),
                })

        elif scenario.name == "encroach_patch":
            if len(patch_rows) > 0:
                spectra = _sample_builtup_spectra(
                    scene_data, worldcover_path, (H, W), rng, len(patch_rows)
                )
                valid_patch = valid_mask_full[patch_rows, patch_cols]
                if spectra is not None:
                    n = int(np.sum(valid_patch))
                    for i, (pr, pc) in enumerate(zip(
                        patch_rows[valid_patch], patch_cols[valid_patch]
                    )):
                        if i < len(spectra):
                            for b in range(min(scene_data.shape[0], spectra.shape[1])):
                                val = int(np.clip(spectra[i, b], 1, 10000))
                                mod_data[b, pr, pc] = val
                    pixel_modifications.append({
                        "scene_id": str(scene_meta.get("scene_id")),
                        "type": "built_up_paste",
                        "k": k,
                        "n_pixels": n,
                    })
                else:
                    # Fallback: apply NDVI drop + NDBI rise directly
                    pixel_mask = np.zeros((H, W), dtype=bool)
                    pixel_mask[patch_rows[valid_patch], patch_cols[valid_patch]] = True
                    b04f = mod_data[_B04].astype(np.float64)
                    b08f = mod_data[_B08].astype(np.float64)
                    with np.errstate(all="ignore"):
                        ndvi_current = np.where(
                            (b08f + b04f) > 0, (b08f - b04f) / (b08f + b04f), 0.0
                        )
                    ndvi_new = np.clip(ndvi_current - 0.25, -1.0 + 1e-6, 1.0 - 1e-6)
                    rows_v, cols_v = np.where(pixel_mask)
                    for r, c in zip(rows_v, cols_v):
                        s_val = float(mod_data[_B08, r, c]) + float(mod_data[_B04, r, c])
                        tgt = float(ndvi_new[r, c])
                        new_b08 = s_val * (1.0 + tgt) / 2.0
                        new_b04 = s_val * (1.0 - tgt) / 2.0
                        mod_data[_B08, r, c] = int(np.clip(round(new_b08), 1, 10000))
                        mod_data[_B04, r, c] = int(np.clip(round(new_b04), 1, 10000))
                    pixel_modifications.append({
                        "scene_id": str(scene_meta.get("scene_id")),
                        "type": "encroach_fallback_ndvi",
                        "n_pixels": int(np.sum(valid_patch)),
                    })

        elif scenario.name == "transient_dip":
            # Only affect 1-2 consecutive scenes from inject_date, then stop
            if inject_date_str is not None:
                affected_sorted = sorted(
                    str(s.get("datetime_utc", ""))[:10]
                    for s in affected_scenes
                    if str(s.get("datetime_utc", ""))[:10] >= inject_date_str
                )
                n_transient = int(scenario.parameters.get("n_transient", 2))
                transient_dates = set(affected_sorted[:n_transient])
                if scene_date in transient_dates and plot_rows is not None and len(plot_rows) > 0:
                    valid_plot = valid_mask_full[plot_rows, plot_cols]
                    pixel_mask = np.zeros((H, W), dtype=bool)
                    pixel_mask[plot_rows[valid_plot], plot_cols[valid_plot]] = True
                    b04f = mod_data[_B04].astype(np.float64)
                    b08f = mod_data[_B08].astype(np.float64)
                    with np.errstate(all="ignore"):
                        ndvi_current = np.where(
                            (b08f + b04f) > 0, (b08f - b04f) / (b08f + b04f), 0.0
                        )
                    ndvi_new = np.clip(ndvi_current - 0.25, -1.0 + 1e-6, 1.0 - 1e-6)
                    rows_v, cols_v = np.where(pixel_mask)
                    for r, c in zip(rows_v, cols_v):
                        s_val = float(mod_data[_B08, r, c]) + float(mod_data[_B04, r, c])
                        tgt = float(ndvi_new[r, c])
                        new_b08 = s_val * (1.0 + tgt) / 2.0
                        new_b04 = s_val * (1.0 - tgt) / 2.0
                        mod_data[_B08, r, c] = int(np.clip(round(new_b08), 1, 10000))
                        mod_data[_B04, r, c] = int(np.clip(round(new_b04), 1, 10000))
                    pixel_modifications.append({
                        "scene_id": str(scene_meta.get("scene_id")),
                        "type": "transient_dip",
                        "delta_ndvi": -0.25,
                        "n_pixels": int(np.sum(valid_plot)),
                    })

        elif scenario.name == "greening_then_loss":
            # Greening in first post seasons, then step loss in later seasons
            # (requires >= 3 complete post seasons; caller should skip otherwise)
            loss_start_year = post_years[n_post_years // 2] if n_post_years >= 2 else None
            scene_year = scene_date[:4]
            if loss_start_year and scene_year >= loss_start_year:
                # Step loss
                m = float(scenario.parameters.get("m", 0.20))
                if len(blob_rows) > 0:
                    valid_blob = valid_mask_full[blob_rows, blob_cols]
                    pixel_mask = np.zeros((H, W), dtype=bool)
                    pixel_mask[blob_rows[valid_blob], blob_cols[valid_blob]] = True
                    b04f = mod_data[_B04].astype(np.float64)
                    b08f = mod_data[_B08].astype(np.float64)
                    with np.errstate(all="ignore"):
                        ndvi_current = np.where(
                            (b08f + b04f) > 0, (b08f - b04f) / (b08f + b04f), 0.0
                        )
                    ndvi_new = np.clip(ndvi_current - m, -1.0 + 1e-6, 1.0 - 1e-6)
                    rows_v, cols_v = np.where(pixel_mask)
                    for r, c in zip(rows_v, cols_v):
                        s_val = float(mod_data[_B08, r, c]) + float(mod_data[_B04, r, c])
                        tgt = float(ndvi_new[r, c])
                        new_b08 = s_val * (1.0 + tgt) / 2.0
                        new_b04 = s_val * (1.0 - tgt) / 2.0
                        mod_data[_B08, r, c] = int(np.clip(round(new_b08), 1, 10000))
                        mod_data[_B04, r, c] = int(np.clip(round(new_b04), 1, 10000))
                    pixel_modifications.append({
                        "scene_id": str(scene_meta.get("scene_id")),
                        "type": "greening_then_loss_step",
                        "delta_ndvi": -m,
                        "n_pixels": int(np.sum(valid_blob)),
                    })
            else:
                # Greening phase
                delta_final = float(scenario.parameters.get("delta_final", 0.08))
                if post_years:
                    year_progress = (post_years.index(scene_year) if scene_year in post_years else 0) / max(len(post_years) - 1, 1)
                else:
                    year_progress = 0.0
                delta = delta_final * year_progress
                if plot_rows is not None and len(plot_rows) > 0:
                    valid_plot = valid_mask_full[plot_rows, plot_cols]
                    pixel_mask = np.zeros((H, W), dtype=bool)
                    pixel_mask[plot_rows[valid_plot], plot_cols[valid_plot]] = True
                    b04f = mod_data[_B04].astype(np.float64)
                    b08f = mod_data[_B08].astype(np.float64)
                    with np.errstate(all="ignore"):
                        ndvi_current = np.where(
                            (b08f + b04f) > 0, (b08f - b04f) / (b08f + b04f), 0.0
                        )
                    ndvi_new = np.clip(ndvi_current + delta, -1.0 + 1e-6, 1.0 - 1e-6)
                    rows_v, cols_v = np.where(pixel_mask)
                    for r, c in zip(rows_v, cols_v):
                        s_val = float(mod_data[_B08, r, c]) + float(mod_data[_B04, r, c])
                        tgt = float(ndvi_new[r, c])
                        new_b08 = s_val * (1.0 + tgt) / 2.0
                        new_b04 = s_val * (1.0 - tgt) / 2.0
                        mod_data[_B08, r, c] = int(np.clip(round(new_b08), 1, 10000))
                        mod_data[_B04, r, c] = int(np.clip(round(new_b04), 1, 10000))
                    pixel_modifications.append({
                        "scene_id": str(scene_meta.get("scene_id")),
                        "type": "greening_then_loss_green",
                        "delta_ndvi": float(delta),
                        "n_pixels": int(np.sum(valid_plot)),
                    })

        _write_scene(dst_path, mod_data, src_path)

    # Write modified acquisition manifest
    new_manifest = dict(manifest)
    new_manifest["plot_id"] = new_plot_id
    new_warnings = list(manifest.get("warnings") or [])
    new_warnings.append(INJECTED_MANIFEST_WARNING)
    new_manifest["warnings"] = new_warnings
    write_json_atomic(new_cache_dir / "acquisition_manifest.json", new_manifest)

    # Write injection_truth.json
    expected_polygons: list[dict] = []
    if scenario.name in ("step_loss", "encroach_patch", "greening_then_loss"):
        affected_rows = blob_rows if scenario.name != "encroach_patch" else patch_rows
        affected_cols = blob_cols if scenario.name != "encroach_patch" else patch_cols
        if len(affected_rows) > 0:
            expected_polygons = [{
                "pixel_rows": affected_rows.tolist(),
                "pixel_cols": affected_cols.tolist(),
                "n_pixels": int(len(affected_rows)),
            }]

    expected_verdict: str | None = None
    if scenario.name == "null":
        expected_verdict = "needs_field_verification"
    elif scenario.name == "transient_dip":
        expected_verdict = "needs_field_verification"
    elif scenario.name == "greening":
        delta_final = scenario.parameters.get("delta_final", 0.0)
        if isinstance(delta_final, (int, float)) and delta_final >= 0.08:
            expected_verdict = "on_track"
        else:
            expected_verdict = None  # sensitivity range; smaller effects have no guaranteed outcome
    elif scenario.name == "step_loss":
        m = scenario.parameters.get("m", 0.0)
        if isinstance(m, (int, float)) and m >= 0.20:
            expected_verdict = "likely_non_compliant"
        else:
            expected_verdict = None  # sensitivity range
    elif scenario.name == "encroach_patch":
        k = scenario.parameters.get("k", 0)
        if isinstance(k, (int, float)) and k >= 5:
            expected_verdict = "likely_non_compliant"
        else:
            expected_verdict = None  # sensitivity range
    elif scenario.name == "greening_then_loss":
        expected_verdict = "likely_non_compliant"

    truth = {
        "scenario": scenario.to_dict(),
        "rng_seed": rng_seed,
        "rep": rep,
        "source_plot_id": source_plot.plot_id,
        "new_plot_id": new_plot_id,
        "injection_date": inject_date_str,
        "injection_date_rationale": injection_date_rationale,
        "affected_scene_ids": affected_scene_ids_all,
        "affected_files": list(affected_files_set),
        "pixel_modifications": pixel_modifications,
        "expected_polygons": expected_polygons,
        "expected_change_classes": (
            ["built_up_like"] if scenario.name == "encroach_patch"
            else ["bare_or_cleared", "vegetation_loss_other"]
            if scenario.name in ("step_loss", "greening_then_loss")
            else []
        ),
        "patch_nonbuiltup_fraction": patch_nonbuilt_fraction,
        "patch_window_origin": list(patch_origin) if patch_origin else None,
        "patch_warning": patch_warning,
        "expected_verdict": expected_verdict,
        "notes": [
            "Injected effects are idealised and spatially uniform or compact.",
            "Real-world detection performance will be lower.",
        ],
    }
    write_json_atomic(new_cache_dir / INJECTION_TRUTH_FILE, truth)

    # Write new plot.json
    new_plot_dict = source_plot.to_dict()
    new_plot_dict["plot_id"] = new_plot_id
    new_plot_dict["synthetic"] = True
    new_plot_dict["source_note"] = (
        "Injected copy of %s for validation harness." % source_plot.plot_id
    )
    if "metadata" not in new_plot_dict or not isinstance(new_plot_dict["metadata"], dict):
        new_plot_dict["metadata"] = {}
    new_plot_dict["metadata"]["injection"] = scenario.to_dict()
    # Boundary: inline geometry from source boundary.geojson
    source_boundary_path = source_cache.parent.parent / "boundary.geojson"
    if source_boundary_path.is_file():
        try:
            boundary_geojson = json.loads(source_boundary_path.read_text(encoding="utf-8"))
            geometry = boundary_geojson.get("geometry") or (
                boundary_geojson.get("features", [{}])[0].get("geometry")
            )
            if geometry:
                new_plot_dict["boundary"] = {"geometry": geometry}
                # Also copy the boundary file (fresh destination only)
                dst_boundary = new_plot_dir / "boundary.geojson"
                _copy_fresh(source_boundary_path, dst_boundary)
        except Exception:
            pass
    write_json_atomic(new_plot_dir / "plot.json", new_plot_dict)

    return {
        "plot_id": new_plot_id,
        "plot_json": str(new_plot_dir / "plot.json"),
        "cache_dir": str(new_cache_dir),
        "cache_key": cache_key_full,
        "cache_key16": cache_key16,
        "truth_path": str(new_cache_dir / INJECTION_TRUTH_FILE),
        "injection_date": inject_date_str,
        "injection_date_rationale": injection_date_rationale,
        "patch_nonbuiltup_fraction": patch_nonbuilt_fraction,
        "patch_warning": patch_warning,
        "affected_scene_ids": affected_scene_ids_all,
        "modified_pixels": pixel_modifications,
        "linked_files": linked_count,
        "copied_files": copied_count,
        "notes": truth["notes"],
        "expected_verdict": expected_verdict,
    }


__all__ = [
    "InjectionScenario",
    "INJECTION_TRUTH_FILE",
    "INJECTED_MANIFEST_WARNING",
    "make_injected_cache",
]
