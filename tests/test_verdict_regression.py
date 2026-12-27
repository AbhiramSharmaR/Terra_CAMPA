"""Offline regression: verdict fields on trimmed copies of example/demo plots.

The tracked fixtures under ``tests/fixtures/verdict_regression`` are small,
trimmed copies of the synthetic ``example`` plot and the seven injected demo
plots (``data/audit/demo/inj-*``).  Each trimmed plot keeps two baseline
Sentinel-2 scenes and one post-planting scene; injected pixel changes are
stored as tiny delta arrays and applied to temporary copies at test time.
Nothing in ``data/`` or ``runs/`` is read or written here, so the test works
on a fresh clone.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURE_ROOT = ROOT / "tests" / "fixtures" / "verdict_regression"
EXPECTED_PATH = FIXTURE_ROOT / "expected.json"
BASE_CACHE_ROOT = FIXTURE_ROOT / "base_cache"
PLOTS_ROOT = FIXTURE_ROOT / "plots"


def _expected_payload() -> dict:
    return json.loads(EXPECTED_PATH.read_text(encoding="utf-8"))


def _base_cache_key() -> str:
    entries = [p for p in BASE_CACHE_ROOT.iterdir() if p.is_dir()]
    assert len(entries) == 1, "expected exactly one shared base-cache key"
    return entries[0].name


def _apply_delta(scene_path: Path, delta_path: Path) -> None:
    """Add a stored int32 pixel delta to a base scene and rewrite the GeoTIFF."""
    import rasterio

    diff = np.load(delta_path)["diff"].astype(np.int32)
    with rasterio.open(scene_path) as source:
        profile = source.profile.copy()
        descriptions = source.descriptions
        base = source.read()
    if base.shape != diff.shape:
        raise AssertionError(
            "delta shape %s does not match scene %s" % (diff.shape, base.shape)
        )
    modified = base.astype(np.int32) + diff
    if modified.min() < 0 or modified.max() > 65535:
        raise AssertionError("delta produced out-of-range uint16 values")
    temporary = scene_path.with_name(scene_path.name + ".tmp")
    with rasterio.open(temporary, "w", **profile) as destination:
        destination.descriptions = descriptions
        destination.write(modified.astype(np.uint16))
    temporary.replace(scene_path)


def _build_plot_copy(plot_id: str, out_root: Path) -> Path:
    """Assemble a temporary copy of one trimmed fixture plot."""
    fixture_dir = PLOTS_ROOT / plot_id
    plot_dir = out_root / plot_id
    cache_key = _base_cache_key()
    cache_dir = plot_dir / "cache" / cache_key
    shutil.copytree(BASE_CACHE_ROOT / cache_key, cache_dir)

    for name in ("plot.json", "boundary.geojson", "boundary_report.json"):
        source = fixture_dir / name
        if source.is_file():
            shutil.copy2(source, plot_dir / name)

    shutil.copy2(fixture_dir / "acquisition_manifest.json", cache_dir / "acquisition_manifest.json")
    shutil.copy2(fixture_dir / "s2_index.json", cache_dir / "s2" / "index.json")
    truth = fixture_dir / "injection_truth.json"
    if truth.is_file():
        shutil.copy2(truth, cache_dir / "injection_truth.json")

    deltas_dir = fixture_dir / "deltas"
    if deltas_dir.is_dir():
        for delta_path in sorted(deltas_dir.glob("*.delta.npz")):
            scene_name = delta_path.name[: -len(".delta.npz")]
            _apply_delta(cache_dir / "s2" / scene_name, delta_path)
    return plot_dir


@pytest.mark.parametrize("plot_id", list(_expected_payload()["expected"].keys()))
def test_verdict_regression_offline(tmp_path: Path, plot_id: str, capsys) -> None:
    payload = _expected_payload()
    expected = payload["expected"][plot_id]
    out_root = tmp_path / "out"
    out_root.mkdir()
    plot_dir = _build_plot_copy(plot_id, out_root)

    from src.audit import run_audit

    exit_code = run_audit.main(
        [
            "--plot",
            str(plot_dir / "plot.json"),
            "--out-root",
            str(out_root),
            "--overwrite",
        ]
    )
    capsys.readouterr()
    assert exit_code == 0, "run_audit failed for %s" % plot_id

    audit_result = json.loads((plot_dir / "audit_result.json").read_text(encoding="utf-8"))
    verdict = audit_result["verdict"]
    assert verdict["state"] == expected["state"]
    assert verdict["confidence"] == expected["confidence"]
    assert list(verdict["reasons"]) == list(expected["reasons"])
    assert audit_result["run"]["phase_completed"] == 5
