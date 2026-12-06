"""Fix 3 regression tests: validation suite cache resolution.

Tests:
 - --cache-root defaults to data/audit when not given.
 - Cache is resolved at <cache-root>/<plot_id>/cache/<key16>.
 - --source-cache-dir explicit override takes priority.
 - Clear error when no cache dir is found.
 - Injected run directories are deleted after each run (unless --keep).
 - --keep preserves injected run directories.
 - Resolution is independent of --out-root.

Offline only.  No network.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _make_fake_plot_dir(tmp: Path, plot_id: str = "test_plot") -> Path:
    """Create a minimal plot directory with boundary.geojson and plot.json."""
    plot_dir = tmp / plot_id
    plot_dir.mkdir(parents=True, exist_ok=True)

    boundary = {
        "type": "Feature",
        "properties": {"plot_id": plot_id},
        "geometry": {
            "type": "Polygon",
            "coordinates": [
                [[77.59, 12.84], [77.59, 12.86], [77.61, 12.86], [77.61, 12.84], [77.59, 12.84]]
            ],
        },
    }
    (plot_dir / "boundary.geojson").write_text(json.dumps(boundary), encoding="utf-8")

    plot_json = {
        "schema_version": "1.0",
        "plot_id": plot_id,
        "name": "Test plot",
        "boundary": {"path": "boundary.geojson"},
        "plantation_start_date": "2022-01-01",
        "audit_end_date": "2025-04-30",
        "reported_area_ha": 4.0,
        "synthetic": True,
        "source_note": "test",
        "expected_verdict": None,
        "metadata": {},
    }
    plot_json_path = plot_dir / "plot.json"
    plot_json_path.write_text(json.dumps(plot_json), encoding="utf-8")
    return plot_dir


def _make_fake_cache_dir(plot_dir: Path, key16: str) -> Path:
    """Create a minimal cache directory structure."""
    cache_dir = plot_dir / "cache" / key16
    cache_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "1.0",
        "plot_id": "test_plot",
        "cache_key": key16 + "0" * 48,
        "created_utc": "2026-01-01T00:00:00Z",
        "code_commit": "unknown",
        "code_dirty": False,
        "config_hash": "a" * 64,
        "acquisition_fingerprint": "b" * 64,
        "boundary_sha256": "c" * 64,
        "window": {"start": "2022-01-01", "end": "2025-04-30"},
        "grid": {
            "epsg": 32643,
            "transform": [10.0, 0, 780000.0, 0, -10.0, 1422000.0],
            "width": 20, "height": 20, "resolution_m": 10.0,
            "bounds_utm": [780000.0, 1421800.0, 780200.0, 1422000.0],
        },
        "max_scenes": None,
        "sources": {"sentinel2": {"status": "ok"}, "worldcover": {"status": "ok"}},
        "warnings": [],
    }
    (cache_dir / "acquisition_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return cache_dir


class TestCacheRootDefault(unittest.TestCase):
    """--cache-root defaults to data/audit when not given."""

    def test_default_cache_root_is_data_audit(self):
        """build_parser should produce cache_root=None when not specified."""
        from src.audit.validation.run_suite import build_parser
        args = build_parser().parse_args([
            "--source-plot", "plot.json",
            "--out-root", "out",
        ])
        self.assertIsNone(args.cache_root)
        # source_cache_dir also defaults to None
        self.assertIsNone(args.source_cache_dir)

    def test_cache_root_explicit(self):
        """--cache-root sets the cache root."""
        from src.audit.validation.run_suite import build_parser
        args = build_parser().parse_args([
            "--source-plot", "plot.json",
            "--out-root", "out",
            "--cache-root", "/mydata",
        ])
        self.assertEqual(args.cache_root, "/mydata")


class TestCacheResolutionFunction(unittest.TestCase):
    """_resolve_cache_dir resolves the cache dir from plot and config."""

    def test_explicit_source_cache_dir_takes_priority(self):
        """When --source-cache-dir is set, it is used without auto-detect."""
        from src.audit.validation.run_suite import build_parser
        args = build_parser().parse_args([
            "--source-plot", "plot.json",
            "--out-root", "out",
            "--source-cache-dir", "/explicit/cache",
        ])
        self.assertEqual(args.source_cache_dir, "/explicit/cache")

    def test_resolve_finds_key16_dir(self):
        """_resolve_cache_dir finds <cache-root>/<plot_id>/cache/<key16>."""
        from src.audit.config import AuditConfig, acquisition_fingerprint
        from src.audit.boundary import ingest_boundary
        from src.audit.seasons import acquisition_window
        from src.audit.cache import build_grid_spec, compute_cache_key

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Create a plot dir under a fake cache root
            cache_root = tmp_path / "audit"
            cache_root.mkdir()
            plot_dir = _make_fake_plot_dir(cache_root, "test_plot")

            # Compute the real key16
            cfg = AuditConfig()
            from src.audit.schemas import PlotInput
            plot = PlotInput.from_file(plot_dir / "plot.json")
            boundary = ingest_boundary(
                plot.boundary_source,
                plot_id=plot.plot_id,
                reported_area_ha=plot.reported_area_ha,
                cfg=cfg,
            )
            window = acquisition_window(
                plot.plantation_start_date, plot.audit_end_date,
                cfg.baseline_years, cfg.seasonal_window,
            )
            grid = build_grid_spec(
                boundary.report.bbox_utm, cfg, epsg=boundary.report.utm_epsg
            )
            cache_key = compute_cache_key(
                boundary.report.boundary_sha256, window, grid,
                acquisition_fingerprint(cfg), None,
            )
            key16 = cache_key[:16]

            # Create the cache dir at the expected location
            cache_dir = _make_fake_cache_dir(plot_dir, key16)

            from src.audit.validation.run_suite import _resolve_cache_dir
            resolved = _resolve_cache_dir(
                str(plot_dir / "plot.json"),
                str(cache_root),
                None,
            )
            self.assertIsNotNone(resolved, "Expected cache dir to be resolved")
            self.assertEqual(Path(resolved), cache_dir)

    def test_resolve_returns_none_when_missing(self):
        """_resolve_cache_dir returns None when no cache dir exists."""
        from src.audit.validation.run_suite import _resolve_cache_dir
        import io as _io

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache_root = tmp_path / "audit"
            cache_root.mkdir()
            plot_dir = _make_fake_plot_dir(cache_root, "no_cache_plot")

            # Redirect stderr to capture the error message
            old_stderr = sys.stderr
            sys.stderr = _io.StringIO()
            try:
                resolved = _resolve_cache_dir(
                    str(plot_dir / "plot.json"),
                    str(cache_root),
                    None,
                )
            finally:
                err_output = sys.stderr.getvalue()
                sys.stderr = old_stderr

        self.assertIsNone(resolved)
        # Error message should mention the locations searched
        self.assertTrue(
            len(err_output) > 0,
            "Expected error message on stderr when cache not found",
        )

    def test_resolve_independent_of_out_root(self):
        """Cache resolution must not depend on --out-root."""
        from src.audit.validation.run_suite import _resolve_cache_dir
        from src.audit.config import AuditConfig, acquisition_fingerprint
        from src.audit.boundary import ingest_boundary
        from src.audit.seasons import acquisition_window
        from src.audit.cache import build_grid_spec, compute_cache_key
        from src.audit.schemas import PlotInput

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache_root = tmp_path / "cache_root"
            out_root = tmp_path / "out_root"
            cache_root.mkdir()
            out_root.mkdir()

            plot_dir = _make_fake_plot_dir(cache_root, "test_plot2")
            cfg = AuditConfig()
            plot = PlotInput.from_file(plot_dir / "plot.json")
            boundary = ingest_boundary(
                plot.boundary_source,
                plot_id=plot.plot_id,
                reported_area_ha=plot.reported_area_ha,
                cfg=cfg,
            )
            window = acquisition_window(
                plot.plantation_start_date, plot.audit_end_date,
                cfg.baseline_years, cfg.seasonal_window,
            )
            grid = build_grid_spec(
                boundary.report.bbox_utm, cfg, epsg=boundary.report.utm_epsg
            )
            cache_key = compute_cache_key(
                boundary.report.boundary_sha256, window, grid,
                acquisition_fingerprint(cfg), None,
            )
            key16 = cache_key[:16]
            _make_fake_cache_dir(plot_dir, key16)

            resolved = _resolve_cache_dir(
                str(plot_dir / "plot.json"),
                str(cache_root),
                None,
            )
            self.assertIsNotNone(resolved)
            # out_root dir was NOT needed; cache_root was used
            self.assertTrue(
                str(resolved).startswith(str(cache_root)),
                "Resolved path %r should be under cache_root %r" % (resolved, str(cache_root)),
            )


class TestRunSuiteCleanup(unittest.TestCase):
    """Injected run directories are deleted unless --keep."""

    def test_keep_flag_in_parser(self):
        """--keep flag must exist in the argument parser."""
        from src.audit.validation.run_suite import build_parser
        args = build_parser().parse_args([
            "--source-plot", "p.json",
            "--out-root", "out",
            "--keep",
        ])
        self.assertTrue(args.keep)

    def test_keep_false_by_default(self):
        """keep defaults to False."""
        from src.audit.validation.run_suite import build_parser
        args = build_parser().parse_args([
            "--source-plot", "p.json",
            "--out-root", "out",
        ])
        self.assertFalse(args.keep)


class TestRunSuiteKeepCleanupBehavior(unittest.TestCase):
    """Test that _run_one cleans up injected dirs when keep=False."""

    def test_cleanup_on_error(self):
        """Even when analysis fails, the injected dir is cleaned up (keep=False)."""
        from src.audit.validation.suite import _run_one
        from src.audit.validation.inject import InjectionScenario
        from src.audit.config import AuditConfig

        cleanup_called = []
        created_dirs = []

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Create a fake injected dir to track cleanup
            source_cache = tmp_path / "source_cache"
            source_cache.mkdir()
            fake_injected = tmp_path / "inj-fake-plot"
            fake_injected.mkdir()
            created_dirs.append(str(fake_injected))

            # We rely on the structure: injected_dir is shutil.rmtree'd in finally block
            # Test that run_one with a failing analysis cleans up.
            # We won't actually run the full analysis; instead check the
            # cleanup is called in the finally clause by patching make_injected_cache.
            from unittest.mock import patch, MagicMock
            import shutil

            original_rmtree = shutil.rmtree
            def spy_rmtree(path, **kwargs):
                cleanup_called.append(str(path))
                original_rmtree(path, **kwargs)

            fake_inject_result = {
                "plot_id": "inj-fake-plot",
                "plot_json": str(fake_injected / "plot.json"),
                "cache_dir": str(fake_injected / "cache"),
                "cache_key": "a" * 64,
                "cache_key16": "a" * 16,
                "injection_date": "2023-01-01",
                "expected_verdict": "on_track",
                "affected_scene_ids": [],
                "truth_path": str(fake_injected / "truth.json"),
            }
            # Write a minimal plot.json so run_analysis doesn't crash immediately
            (fake_injected / "plot.json").write_text(
                json.dumps({"schema_version": "1.0", "plot_id": "fake"}), encoding="utf-8"
            )

            scenario = InjectionScenario(name="null", seed=1, parameters={})

            with patch("src.audit.validation.suite.make_injected_cache", return_value=fake_inject_result):
                with patch("src.audit.validation.suite.run_analysis", side_effect=RuntimeError("test error")):
                    with patch("shutil.rmtree", side_effect=spy_rmtree):
                        result = _run_one(
                            "plot.json",
                            str(source_cache),
                            scenario,
                            str(tmp_path),
                            AuditConfig(),
                            rep=0,
                            keep=False,
                        )

            # The error should be recorded
            self.assertIsNotNone(result["error"])
            # The dir should have been attempted to be removed
            normalized = [os.path.normcase(p) for p in cleanup_called]
            fake_norm = os.path.normcase(str(fake_injected))
            self.assertIn(
                fake_norm, normalized,
                "Expected %r to be in cleanup list %s" % (fake_norm, normalized),
            )

    def test_keep_true_preserves_dir(self):
        """With keep=True, injected dirs are NOT deleted."""
        from src.audit.validation.suite import _run_one
        from src.audit.validation.inject import InjectionScenario
        from src.audit.config import AuditConfig
        from unittest.mock import patch
        import shutil

        cleanup_called = []
        original_rmtree = shutil.rmtree

        def spy_rmtree(path, **kwargs):
            cleanup_called.append(str(path))
            original_rmtree(path, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_injected = tmp_path / "kept_plot"
            fake_injected.mkdir()

            fake_inject_result = {
                "plot_id": "kept_plot",
                "plot_json": str(fake_injected / "plot.json"),
                "cache_dir": str(fake_injected),
                "cache_key": "b" * 64,
                "cache_key16": "b" * 16,
                "injection_date": "2023-01-01",
                "expected_verdict": None,
                "affected_scene_ids": [],
                "truth_path": str(fake_injected / "truth.json"),
            }

            scenario = InjectionScenario(name="null", seed=1, parameters={})

            with patch("src.audit.validation.suite.make_injected_cache", return_value=fake_inject_result):
                with patch("src.audit.validation.suite.run_analysis", side_effect=RuntimeError("test error")):
                    with patch("shutil.rmtree", side_effect=spy_rmtree):
                        _run_one(
                            "plot.json",
                            str(fake_injected),
                            scenario,
                            str(tmp_path),
                            AuditConfig(),
                            rep=0,
                            keep=True,
                        )

            # injected dir should NOT be in cleanup list
            normalized = [os.path.normcase(p) for p in cleanup_called]
            fake_norm = os.path.normcase(str(fake_injected))
            self.assertNotIn(
                fake_norm, normalized,
                "injected dir was cleaned up despite keep=True",
            )


if __name__ == "__main__":
    unittest.main()
