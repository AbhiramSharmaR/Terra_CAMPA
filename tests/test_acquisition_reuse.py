"""Offline tests for hardened prepare_plot up-to-date checks.

These tests verify that prepare_plot correctly validates manifest entries
before reuse, checking:
- status == "ok"
- n_items > 0 (for item-producing sources)
- output directory/file still exists on disk

If any check fails, the source must re-run even if the manifest says "ok".
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.audit import acquisition as acquisition_module
from src.audit.acquisition import prepare_plot
from src.audit.config import AuditConfig

ROOT = Path(__file__).resolve().parent.parent


class ReuseStalenessTests(unittest.TestCase):
    """Hardened reuse logic: n_items > 0 and output exists are required."""

    def _make_fake_run(self, call_log):
        """Return a fake _run_source that records calls and always succeeds."""
        def fake_run(name, cfg, grid, window, paths, *, overwrite, max_scenes):
            call_log.append(name)
            # Create the actual output file/dir so staleness checks pass.
            if name == "s2":
                paths.s2_dir.mkdir(parents=True, exist_ok=True)
                paths.s2_index.write_text("{}", encoding="utf-8")
            elif name == "worldcover":
                paths.worldcover_dir.mkdir(parents=True, exist_ok=True)
                paths.worldcover_raster.write_text("fake raster", encoding="utf-8")
            elif name == "hansen":
                paths.hansen_dir.mkdir(parents=True, exist_ok=True)
                paths.hansen_raster.write_text("fake raster", encoding="utf-8")
            elif name == "chirps":
                paths.rainfall_dir.mkdir(parents=True, exist_ok=True)
                paths.chirps_csv.write_text("year,month,precip_mm,n_pixels,source\n", encoding="utf-8")
            elif name == "s1":
                paths.s1_dir.mkdir(parents=True, exist_ok=True)
                paths.s1_index.write_text("{}", encoding="utf-8")
            # Return valid output with n_items=1.
            return {
                "status": "ok",
                "error": None,
                "n_items": 1,
                "dir": str(getattr(paths, name + "_dir", None)),
                "details": {"ran": True},
            }
        return fake_run

    def _read_manifest(self, manifest_path):
        return json.loads(manifest_path.read_text(encoding="utf-8"))

    def _prepare(self, plot, sources, out_root, overwrite=False, fake_run=None):
        with mock.patch.object(
            acquisition_module, "_run_source", side_effect=fake_run
        ):
            return prepare_plot(
                plot,
                AuditConfig(),
                sources=sources,
                out_root=out_root,
                overwrite=overwrite,
            )

    def test_status_ok_with_n_items_zero_reruns(self):
        """A manifest entry with status='ok' but n_items=0 is stale and must re-run."""
        plot = ROOT / "plots" / "_example" / "plot.json"
        call_log = []
        with tempfile.TemporaryDirectory() as temporary:
            # First run: worldcover succeeds normally.
            result1 = self._prepare(
                plot, ["worldcover"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result1["status"], "complete")
            self.assertEqual(call_log, ["worldcover"])
            manifest1 = self._read_manifest(Path(result1["manifest"]))
            self.assertEqual(manifest1["sources"]["worldcover"]["status"], "ok")
            self.assertEqual(manifest1["sources"]["worldcover"]["n_items"], 1)

            # Corrupt the manifest: set worldcover n_items to 0 (simulates old bug).
            manifest_path = Path(result1["manifest"])
            manifest1["sources"]["worldcover"]["n_items"] = 0
            manifest_path.write_text(json.dumps(manifest1, indent=2), encoding="utf-8")

            # Second run: worldcover n_items=0 is stale → must re-run.
            call_log.clear()
            result2 = self._prepare(
                plot, ["worldcover"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result2["status"], "complete")
            self.assertEqual(call_log, ["worldcover"], "Expected worldcover to re-run (n_items=0)")
            manifest2 = self._read_manifest(Path(result2["manifest"]))
            self.assertEqual(manifest2["sources"]["worldcover"]["status"], "ok")
            self.assertEqual(manifest2["sources"]["worldcover"]["n_items"], 1)

    def test_status_ok_with_deleted_directory_reruns(self):
        """A manifest entry with status='ok' but missing output must re-run."""
        plot = ROOT / "plots" / "_example" / "plot.json"
        call_log = []
        with tempfile.TemporaryDirectory() as temporary:
            # First run: hansen succeeds normally.
            result1 = self._prepare(
                plot, ["hansen"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result1["status"], "complete")
            self.assertEqual(call_log, ["hansen"])
            manifest1 = self._read_manifest(Path(result1["manifest"]))
            self.assertEqual(manifest1["sources"]["hansen"]["status"], "ok")

            # Delete the hansen output directory (simulates user cleanup or failed copy).
            hansen_dir = Path(result1["cache_dir"]) / "hansen"
            if hansen_dir.exists():
                import shutil
                shutil.rmtree(hansen_dir)

            # Second run: hansen output missing → must re-run.
            call_log.clear()
            result2 = self._prepare(
                plot, ["hansen"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result2["status"], "complete")
            self.assertEqual(call_log, ["hansen"], "Expected hansen to re-run (files missing)")
            manifest2 = self._read_manifest(Path(result2["manifest"]))
            self.assertEqual(manifest2["sources"]["hansen"]["status"], "ok")

    def test_valid_ok_source_is_still_reused(self):
        """A valid manifest entry (status=ok, n_items>0, output exists) is reused."""
        plot = ROOT / "plots" / "_example" / "plot.json"
        call_log = []
        with tempfile.TemporaryDirectory() as temporary:
            # First run: chirps succeeds normally.
            result1 = self._prepare(
                plot, ["chirps"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result1["status"], "complete")
            self.assertEqual(call_log, ["chirps"])
            manifest1 = self._read_manifest(Path(result1["manifest"]))
            self.assertEqual(manifest1["sources"]["chirps"]["status"], "ok")
            self.assertGreater(manifest1["sources"]["chirps"]["n_items"], 0)

            # Verify chirps output exists (rainfall/chirps_monthly.csv).
            chirps_csv = Path(result1["cache_dir"]) / "rainfall" / "chirps_monthly.csv"
            self.assertTrue(chirps_csv.exists(), "chirps CSV should exist after first run")

            # Second run: chirps is valid (status=ok, n_items>0, csv exists) → reused.
            call_log.clear()
            result2 = self._prepare(
                plot, ["chirps"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result2["status"], "up_to_date")
            self.assertEqual(call_log, [], "Expected chirps NOT to re-run (valid entry)")

            # Verify manifest still has the same chirps entry.
            manifest2 = self._read_manifest(Path(result2["manifest"]))
            self.assertEqual(manifest2["sources"]["chirps"]["status"], "ok")
            self.assertGreater(manifest2["sources"]["chirps"]["n_items"], 0)


if __name__ == "__main__":
    unittest.main()
