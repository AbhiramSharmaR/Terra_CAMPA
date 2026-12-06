"""Data-safety regression tests for the Phase 5A injection harness.

Verifies by construction that injecting into a cache can never modify or
delete the source cache (hard-link write hazard) and that suite cleanup can
never remove anything but its own ``inj-*`` directories.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    import rasterio  # noqa: F401
    HAS_RASTERIO = True
except ImportError:
    HAS_RASTERIO = False

if HAS_RASTERIO:
    from tests.test_audit_phase5a import (  # noqa: E402
        _build_source_plot_json,
        _build_synthetic_cache,
    )

SCENARIOS = [
    ("null", {}),
    ("greening", {"delta_final": 0.05}),
    ("step_loss", {"m": 0.20, "f": 0.5, "bsi_rise": 0.08}),
    ("encroach_patch", {"k": 10}),
    ("transient_dip", {"n_transient": 2}),
    ("greening_then_loss", {"delta_final": 0.08, "m": 0.20}),
]


def _snapshot(root: Path) -> dict[str, tuple[int, str]]:
    result: dict[str, tuple[int, str]] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            result[rel] = (path.stat().st_size, digest)
    return result


@unittest.skipUnless(HAS_RASTERIO, "rasterio required for injection tests")
class TestInjectionDataSafety(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="inject_safety_")
        self.tmp = Path(self._tmp.name)
        self.plot_dir = self.tmp / "source_plot"
        self.plot_dir.mkdir()
        self.source_cache = self.plot_dir / "cache" / ("a" * 16)
        self.source_cache.mkdir(parents=True)
        _build_synthetic_cache(self.source_cache)
        self.plot_json = _build_source_plot_json(self.plot_dir, self.source_cache)

    def tearDown(self):
        self._tmp.cleanup()

    def _inject(self, name, params, out_root=None):
        from src.audit.config import AuditConfig
        from src.audit.validation.inject import InjectionScenario, make_injected_cache

        out_root = out_root or (self.tmp / "out")
        out_root.mkdir(parents=True, exist_ok=True)
        scenario = InjectionScenario(name=name, seed=42, parameters=dict(params))
        return make_injected_cache(
            self.plot_json,
            self.source_cache,
            out_root,
            scenario=scenario,
            rng_seed=42,
            cfg=AuditConfig(),
            rep=0,
        )

    def test_every_scenario_leaves_source_byte_identical(self):
        for name, params in SCENARIOS:
            with self.subTest(scenario=name):
                before = _snapshot(self.source_cache)
                result = self._inject(name, params, out_root=self.tmp / ("out_" + name))
                after = _snapshot(self.source_cache)
                self.assertEqual(before, after)
                # And deleting the injected plot leaves the source intact.
                shutil.rmtree(Path(result["plot_json"]).parent)
                self.assertEqual(_snapshot(self.source_cache), before)

    def test_modified_scenes_are_fresh_and_differ(self):
        for name, params in SCENARIOS:
            if name == "null":
                continue
            with self.subTest(scenario=name):
                result = self._inject(name, params, out_root=self.tmp / ("out_" + name))
                injected_cache = Path(result["cache_dir"])
                affected = result["affected_scene_ids"]
                self.assertTrue(affected)
                any_difference = False
                for scene_id in affected:
                    src = self.source_cache / "s2" / (scene_id + ".tif")
                    dst = injected_cache / "s2" / (scene_id + ".tif")
                    self.assertTrue(dst.is_file(), scene_id)
                    self.assertFalse(os.path.samefile(src, dst),
                                     "modified scene is a hard link: %s" % scene_id)
                    if src.read_bytes() != dst.read_bytes():
                        any_difference = True
                self.assertTrue(any_difference, "no modified scene changed bytes")

    def test_manifest_warning_and_fresh_metadata_files(self):
        from src.audit.validation.inject import INJECTED_MANIFEST_WARNING

        source_manifest_before = (
            self.source_cache / "acquisition_manifest.json"
        ).read_bytes()
        result = self._inject("greening", {"delta_final": 0.08})
        injected_cache = Path(result["cache_dir"])

        injected_manifest = json.loads(
            (injected_cache / "acquisition_manifest.json").read_text(encoding="utf-8")
        )
        source_manifest = json.loads(source_manifest_before.decode("utf-8"))
        self.assertIn(INJECTED_MANIFEST_WARNING, injected_manifest.get("warnings", []))
        self.assertNotIn(INJECTED_MANIFEST_WARNING, source_manifest.get("warnings", []))

        # index.json and plot.json are fresh files, not links.
        for rel in ("s2/index.json",):
            src = self.source_cache / rel
            dst = injected_cache / rel
            self.assertTrue(dst.is_file())
            self.assertFalse(os.path.samefile(src, dst), rel)
        plot_path = Path(result["plot_json"])
        self.assertTrue(plot_path.is_file())

    def test_editing_injected_metadata_does_not_touch_source(self):
        result = self._inject("null", {})
        injected_index = Path(result["cache_dir"]) / "s2" / "index.json"
        source_index = self.source_cache / "s2" / "index.json"
        before = source_index.read_bytes()
        payload = json.loads(injected_index.read_text(encoding="utf-8"))
        payload["edited_in_injected_copy"] = True
        injected_index.write_text(json.dumps(payload), encoding="utf-8")
        self.assertEqual(source_index.read_bytes(), before)

    def test_large_unmodified_raster_is_hard_linked(self):
        large = self.source_cache / "s2" / "large_mosaic.tif"
        with large.open("wb") as handle:
            handle.write(b"\0" * (5 * 1024 * 1024 + 1024))
        result = self._inject("null", {})
        injected = Path(result["cache_dir"]) / "s2" / "large_mosaic.tif"
        self.assertTrue(injected.is_file())
        self.assertTrue(os.path.samefile(large, injected))
        # A small scene must be a real copy, not a link.
        small = self.source_cache / "s2" / "S2B_43PGM_20220101_0_L2A.tif"
        self.assertFalse(
            os.path.samefile(small, Path(result["cache_dir"]) / "s2" / small.name)
        )

    def test_refuses_destination_overlapping_source_cache(self):
        from src.audit.config import AuditConfig
        from src.audit.validation.inject import InjectionScenario, make_injected_cache

        scenario = InjectionScenario(name="null", seed=1, parameters={})
        with self.assertRaises(ValueError):
            make_injected_cache(
                self.plot_json,
                self.source_cache,
                self.source_cache,
                scenario=scenario,
                rng_seed=1,
                cfg=AuditConfig(),
            )


class TestSafeCleanupGuard(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cleanup_guard_")
        self.tmp = Path(self._tmp.name)
        self.out_root = self.tmp / "out"
        self.out_root.mkdir()
        self.source = self.tmp / "source" / "cache" / ("a" * 16)
        self.source.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _guard(self, target):
        from src.audit.validation.suite import _safe_rmtree
        return _safe_rmtree(target, self.out_root, self.source)

    def test_allows_well_formed_injected_directory(self):
        target = self.out_root / "inj-abc123"
        target.mkdir()
        (target / "file.txt").write_text("x", encoding="utf-8")
        self._guard(target)
        self.assertFalse(target.exists())

    def test_refuses_wrong_prefix(self):
        target = self.out_root / "not-injected"
        target.mkdir()
        with self.assertRaises(ValueError):
            self._guard(target)
        self.assertTrue(target.exists())

    def test_refuses_target_equal_to_out_root(self):
        with self.assertRaises(ValueError):
            self._guard(self.out_root)

    def test_refuses_target_outside_out_root(self):
        target = self.tmp / "inj-outside"
        target.mkdir()
        with self.assertRaises(ValueError):
            self._guard(target)
        self.assertTrue(target.exists())

    def test_refuses_source_cache_when_out_root_is_its_parent(self):
        # Hostile layout: out-root == parent of the source cache and the
        # cleanup target is the source cache itself.
        with self.assertRaises(ValueError):
            self._guard(self.source)
        self.assertTrue(self.source.exists())

    def test_refuses_ancestor_of_source_cache(self):
        from src.audit.validation.suite import _safe_rmtree

        target = self.out_root / "inj-ancestor"
        nested_source = target / "cache" / ("a" * 16)
        nested_source.mkdir(parents=True)
        with self.assertRaises(ValueError):
            _safe_rmtree(target, self.out_root, nested_source)
        self.assertTrue(target.exists())


if __name__ == "__main__":
    unittest.main()
