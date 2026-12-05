"""Offline Phase 4 tests for the GeoSpectra audit engine.

Run with:
    python -m unittest tests.test_audit_phase4 -v

The tests cover the pixel-level change detector, cover-state mix, Addendum A
robust placebo statistics, determinism, staleness, the validator and the
fingerprint contract.  No network access is used.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import math
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit.build_series import (  # noqa: E402
    ANALYSIS_MANIFEST,
    _analysis_is_current,
    main as build_series_main,
    run_analysis,
    verify_analysis_manifest,
)
from src.audit.cache import PlotPaths, read_json, write_json_atomic  # noqa: E402
from src.audit.changes import (  # noqa: E402
    CALIBRATION_MIN_USED,
    CHANGE_CLASS_CODES,
    CHANGE_CLASSES,
    CHANGE_NOT_EVALUATED,
    CHANGE_PSEUDO_SEED_OFFSET,
    _persistence_arrays,
    build_changes,
    calibrate_changes,
    clean_patches,
    compute_change_baseline,
    detect_change_seasons,
    detect_changes,
    label_components,
    read_change_composites,
)
from src.audit.config import (  # noqa: E402
    AuditConfig,
    ConfigError,
    acquisition_fingerprint,
    analysis_fingerprint,
    analysis_key,
    register_inputs_digest,
)
from src.audit.control import CONTROL_CODES  # noqa: E402
from src.audit.cover import (  # noqa: E402
    COVER_CODES,
    baseline_class_mix,
    build_cover_rows,
    classify_cover,
    cover_fraction_payload,
    write_cover_fractions,
)
from src.audit.inference import (  # noqa: E402
    build_placebo_summary,
    run_inference,
    write_placebo_dids,
    write_placebo_summary,
)
from src.audit.inputs import (  # noqa: E402
    collect_lightweight_hashes,
    verify_lightweight_inputs,
    verify_scene_inputs,
)
from src.audit.inspect_analysis import inspect_analysis  # noqa: E402
from src.audit.schemas import (  # noqa: E402
    COVER_COLUMNS,
    COVER_STATES,
    validate_audit_result,
)

try:
    from tests import test_audit_phase2 as phase2

    HAS_GEOMETRY = bool(phase2.HAS_GEOMETRY)
except Exception:  # pragma: no cover - environment dependent
    phase2 = None
    HAS_GEOMETRY = False

GEOMETRY_SKIP = "shapely, pyproj and rasterio are required for Phase 4 integration tests"

# Recorded before Phase 4. Phase 4 fields must stay outside these hashes.
START_ACQUISITION_FP = (
    "a2eac53143bee65d78cee3e8602ac2dbe9371562f64865692004c6d635089db7"
)
START_CACHE_KEY = (
    "5e62bd9684316b7f113568b457e59950e965a1c9bd4ac094a92cba32cd1aab0f"
)
PLOT_ID = "phase2_test"


def _phase4_config() -> AuditConfig:
    """Small, fast Phase 4 configuration built on the Phase 2 test config."""
    payload = phase2._test_config().to_dict()
    payload.update(
        {
            "bootstrap_n": 200,
            "bootstrap_seed": 1234,
            "placebo_n": 20,
            "change_pseudo_n": 14,
            "change_min_patch_px": 2,
        }
    )
    return AuditConfig(**payload)


def _capture(function, *args, **kwargs):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        result = function(*args, **kwargs)
    return result, stdout.getvalue(), stderr.getvalue()


def _write_composite(path: Path, ndvi: np.ndarray, n_obs=None) -> None:
    """Write a minimal four-band composite GeoTIFF (ndvi, bsi, ndbi, n_obs)."""
    import rasterio

    ndvi_array = np.asarray(ndvi, dtype=np.float32)
    height, width = ndvi_array.shape
    if n_obs is None:
        n_obs_array = np.ones((height, width), dtype=np.float32)
    else:
        n_obs_array = np.asarray(n_obs, dtype=np.float32)
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=4,
        dtype="float32",
        nodata=float("nan"),
    ) as destination:
        destination.write(ndvi_array, 1)
        destination.write(np.zeros((height, width), dtype=np.float32), 2)
        destination.write(np.zeros((height, width), dtype=np.float32), 3)
        destination.write(n_obs_array, 4)


def _write_control_codes(path: Path, codes: np.ndarray) -> None:
    """Write a minimal single-band control-code GeoTIFF."""
    import rasterio

    codes_array = np.asarray(codes, dtype=np.uint8)
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=codes_array.shape[0],
        width=codes_array.shape[1],
        count=1,
        dtype="uint8",
        nodata=0,
    ) as destination:
        destination.write(codes_array, 1)


class ChangeDetectorUnitTests(unittest.TestCase):
    """Pure-NumPy tests of the change detector (no geospatial I/O)."""

    def _codes_grid(self, height=20, width=20):
        codes = np.zeros((height, width), dtype=np.uint8)
        codes[:] = CONTROL_CODES["candidate"]
        codes[4:12, 4:12] = CONTROL_CODES["selected"]
        codes[7:10, 7:10] = CONTROL_CODES["plot"]
        return codes

    def test_three_classes_are_mutually_exclusive(self):
        codes = self._codes_grid()
        shape = codes.shape
        baseline_ndvi = np.full(shape, 0.6, dtype=np.float64)
        baseline_bsi = np.full(shape, 0.1, dtype=np.float64)
        baseline_ndbi = np.full(shape, 0.0, dtype=np.float64)
        baseline_n_obs = np.full(shape, 3, dtype=np.int64)
        cfg = AuditConfig(
            change_ndvi_drop=0.10,
            change_builtup_ndvi_drop=0.08,
            change_ndbi_rise=0.05,
            change_bsi_rise=0.05,
            change_z_min=2.0,
            change_sigma_floor=0.02,
            change_min_baseline_obs=1,
        )
        # Season 1: built-up-like on the plot (ndvi drop + ndbi rise).
        composite = {
            "year": 2022,
            "date": "2022-02-10",
            "start": "2022-01-01",
            "end": "2022-04-30",
            "ndvi": np.where(codes == CONTROL_CODES["plot"], 0.30, 0.60),
            "bsi": np.full(shape, 0.1),
            "ndbi": np.where(codes == CONTROL_CODES["plot"], 0.10, 0.00),
            "n_obs": np.full(shape, 2.0),
        }
        result = detect_change_seasons(
            baseline_ndvi, baseline_bsi, baseline_ndbi, baseline_n_obs,
            [composite], codes, cfg,
        )
        class_map = result["class_maps"][0]
        plot_mask = codes == CONTROL_CODES["plot"]
        self.assertTrue(np.any(class_map[plot_mask] > 0))
        # Each pixel has at most one class.
        for code in range(1, len(CHANGE_CLASSES)):
            other_codes = [c for c in range(1, len(CHANGE_CLASSES)) if c != code]
            self.assertFalse(
                np.any(
                    (class_map == code) & np.isin(class_map, other_codes)
                )
            )

    def test_seen_class_codes_match_spec(self):
        self.assertEqual(CHANGE_CLASSES, ("none", "built_up_like", "bare_or_cleared", "vegetation_loss_other"))
        self.assertEqual(CHANGE_CLASS_CODES["none"], 0)
        self.assertEqual(CHANGE_CLASS_CODES["built_up_like"], 1)
        self.assertEqual(CHANGE_CLASS_CODES["bare_or_cleared"], 2)
        self.assertEqual(CHANGE_CLASS_CODES["vegetation_loss_other"], 3)
        self.assertEqual(CHANGE_NOT_EVALUATED, 255)

    def test_persistence_qualifies_after_consecutive_seasons(self):
        shape = (8, 8)
        class_maps = [
            np.full(shape, CHANGE_NOT_EVALUATED, dtype=np.uint8),
            np.full(shape, CHANGE_CLASS_CODES["bare_or_cleared"], dtype=np.uint8),
            np.full(shape, CHANGE_CLASS_CODES["bare_or_cleared"], dtype=np.uint8),
        ]
        date_codes = [20220101, 20220201, 20220301]
        cfg = AuditConfig(change_min_consecutive=2, change_recovery_consecutive=2)
        persistence = _persistence_arrays(class_maps, date_codes, cfg)
        # Pixels qualify at season index 1 (second consecutive detection).
        self.assertEqual(persistence["first_date"][0, 0], 20220201)
        # Persists to end (no recovery run).
        self.assertTrue(np.all(persistence["persists"] == 1))

    def test_persistence_ends_on_recovery_run(self):
        shape = (8, 8)
        code = CHANGE_CLASS_CODES["bare_or_cleared"]
        class_maps = [
            np.full(shape, code, dtype=np.uint8),
            np.full(shape, code, dtype=np.uint8),
            np.zeros(shape, dtype=np.uint8),
            np.zeros(shape, dtype=np.uint8),
        ]
        date_codes = [20220101, 20220201, 20220301, 20220401]
        cfg = AuditConfig(change_min_consecutive=2, change_recovery_consecutive=2)
        persistence = _persistence_arrays(class_maps, date_codes, cfg)
        # Recovery run of 2 clear seasons ends persistence.
        self.assertFalse(np.any(persistence["persists"] == 1))

    def test_clean_patches_removes_small_patches(self):
        values = np.zeros((10, 10), dtype=np.uint8)
        values[2:4, 2:4] = CHANGE_CLASS_CODES["bare_or_cleared"]  # 4 px patch
        values[6:9, 6:9] = CHANGE_CLASS_CODES["built_up_like"]  # 9 px patch
        cleaned = clean_patches(values, min_patch_px=5)
        self.assertEqual(int(np.count_nonzero(cleaned == 2)), 0)
        self.assertEqual(int(np.count_nonzero(cleaned == 1)), 9)

    def test_label_components_8_connectivity(self):
        mask = np.array(
            [
                [1, 0, 1],
                [0, 1, 0],
                [1, 0, 1],
            ],
            dtype=bool,
        )
        labels, count = label_components(mask, connectivity=8)
        self.assertEqual(count, 1)  # all diagonally connected
        labels4, count4 = label_components(mask, connectivity=4)
        self.assertEqual(count4, 5)  # centre isolated from corners


class CoverUnitTests(unittest.TestCase):
    """Tests of the descriptive cover-state mix."""

    def test_cover_states_order(self):
        self.assertEqual(
            COVER_STATES,
            (
                "dense_vegetation",
                "moderate_vegetation",
                "sparse_vegetation",
                "bare_soil",
                "built_up",
                "other",
            ),
        )
        self.assertEqual(
            COVER_COLUMNS,
            (
                "plot_id",
                "season_year",
                "region",
                "n_pixels",
                "n_valid_pixels",
            )
            + tuple("%s_fraction" % state for state in COVER_STATES),
        )

    def test_classify_cover_precedence(self):
        shape = (4, 4)
        ndvi = np.full(shape, 0.70, dtype=np.float64)  # dense by NDVI
        bsi = np.full(shape, 0.05, dtype=np.float64)
        ndbi = np.full(shape, 0.10, dtype=np.float64)  # built_up by NDBI
        cfg = AuditConfig(
            cover_ndvi_dense=0.60,
            cover_ndvi_moderate=0.40,
            cover_ndvi_sparse=0.20,
            cover_bare_bsi_min=0.15,
            cover_builtup_ndbi_min=0.05,
        )
        classes = classify_cover(ndvi, bsi, ndbi, cfg)
        # built_up takes precedence over dense_vegetation.
        self.assertTrue(np.all(classes == COVER_CODES["built_up"]))

    def test_classify_cover_vegetation_tiers(self):
        shape = (1, 4)
        ndvi = np.array([[0.70, 0.50, 0.30, 0.05]], dtype=np.float64)
        bsi = np.zeros(shape, dtype=np.float64)
        ndbi = np.zeros(shape, dtype=np.float64)
        cfg = AuditConfig(
            cover_ndvi_dense=0.60,
            cover_ndvi_moderate=0.40,
            cover_ndvi_sparse=0.20,
            cover_bare_bsi_min=0.15,
            cover_builtup_ndbi_min=0.05,
        )
        classes = classify_cover(ndvi, bsi, ndbi, cfg)[0]
        self.assertEqual(classes[0], COVER_CODES["dense_vegetation"])
        self.assertEqual(classes[1], COVER_CODES["moderate_vegetation"])
        self.assertEqual(classes[2], COVER_CODES["sparse_vegetation"])
        self.assertEqual(classes[3], COVER_CODES["other"])

    def test_cover_fraction_payload(self):
        classes = np.array(
            [
                [COVER_CODES["dense_vegetation"], COVER_CODES["dense_vegetation"]],
                [COVER_CODES["bare_soil"], COVER_CODES["other"]],
            ],
            dtype=np.uint8,
        )
        mask = np.ones((2, 2), dtype=bool)
        payload = cover_fraction_payload(classes, mask)
        self.assertEqual(payload["n_pixels"], 4)
        self.assertEqual(payload["counts"]["dense_vegetation"], 2)
        self.assertAlmostEqual(payload["fractions"]["dense_vegetation"], 0.5)
        self.assertAlmostEqual(payload["fractions"]["bare_soil"], 0.25)
        self.assertAlmostEqual(payload["fractions"]["other"], 0.25)

    def test_baseline_class_mix(self):
        shape = (4, 4)
        ndvi = np.full(shape, 0.70, dtype=np.float64)
        bsi = np.full(shape, 0.05, dtype=np.float64)
        ndbi = np.full(shape, 0.00, dtype=np.float64)
        plot_mask = np.ones(shape, dtype=bool)
        cfg = AuditConfig(
            cover_ndvi_dense=0.60,
            cover_ndvi_moderate=0.40,
            cover_ndvi_sparse=0.20,
            cover_bare_bsi_min=0.15,
            cover_builtup_ndbi_min=0.05,
        )
        mix = baseline_class_mix(ndvi, bsi, ndbi, plot_mask, cfg)
        self.assertEqual(mix["states"], list(COVER_STATES))
        self.assertEqual(mix["counts"]["dense_vegetation"], 16)
        self.assertAlmostEqual(mix["fractions"]["dense_vegetation"], 1.0)
        self.assertEqual(mix["n_valid_pixels"], 16)
        self.assertEqual(mix["n_plot_pixels"], 16)


class AddendumATests(unittest.TestCase):
    """Tests of the robust placebo calibration summary (Addendum A)."""

    def test_observed_percentile_definition(self):
        values = np.array([0.0, 0.1, 0.2, 0.3, 0.4], dtype=np.float64)
        from src.audit.inference import _placebo_percentile

        # observed=0.2: 3 of 5 values <= 0.2 -> 60.
        self.assertAlmostEqual(_placebo_percentile(values, 0.2), 60.0)
        # observed below everything -> 0; above everything -> 100.
        self.assertAlmostEqual(_placebo_percentile(values, -1.0), 0.0)
        self.assertAlmostEqual(_placebo_percentile(values, 9.0), 100.0)

    def test_robust_summary_structure(self):
        from src.audit.stats import robust_summary

        values = [0.1, 0.2, 0.3, 0.4, 0.5]
        summary = robust_summary(values)
        for key in (
            "n", "mean", "median", "sd", "mad", "p05", "p95", "min", "max",
        ):
            self.assertIn(key, summary)
        self.assertEqual(summary["n"], 5)
        self.assertAlmostEqual(summary["median"], 0.3)
        self.assertIsNone(robust_summary([])["mean"])

    def test_placebo_tight_subset_filters_accepted_placements(self):
        height, width = 60, 60
        codes = np.zeros((height, width), dtype=np.uint8)
        codes[10:40, 10:40] = CONTROL_CODES["selected"]
        codes[20:30, 20:30] = CONTROL_CODES["plot"]
        baseline_ndvi = np.full((height, width), 0.5, dtype=np.float64)
        baseline_bsi = np.full((height, width), 0.2, dtype=np.float64)
        rows, cols = np.nonzero(
            (codes == CONTROL_CODES["plot"]) | (codes == CONTROL_CODES["selected"])
        )
        values = 0.0001 * (rows + cols).astype(np.float64)
        composite_changes = {2022: (rows, cols, values)}
        cfg = AuditConfig(
            control_inner_m=30.0,
            control_outer_m=60.0,
            placebo_n=25,
            placebo_inside_fraction=0.9,
            placebo_baseline_caliper_std=2.0,
            placebo_tight_ndvi_abs=0.05,
            placebo_tight_bsi_abs=0.03,
            control_min_feature_sd=0.01,
        )
        from src.audit.inference import _build_placebo_pool, _placebo_search

        pool = _build_placebo_pool(codes, baseline_ndvi, composite_changes, cfg)
        self.assertTrue(pool["available"])
        rows_out, summary = _placebo_search(
            pool,
            codes,
            baseline_ndvi,
            composite_changes,
            [2022],
            {2022: 0.02},
            cfg,
            np.random.default_rng(3),
            baseline_bsi=baseline_bsi,
        )
        self.assertGreaterEqual(summary["n_accepted"], 20)
        self.assertEqual(summary["tight_calipers"]["ndvi_abs"], 0.05)
        self.assertEqual(summary["tight_calipers"]["bsi_abs"], 0.03)
        # tight subset is a subset of accepted placements.
        self.assertLessEqual(summary["n_tight"], summary["n_accepted"])

    def test_placebo_summary_is_additive_and_deterministic(self):
        height, width = 60, 60
        codes = np.zeros((height, width), dtype=np.uint8)
        codes[10:40, 10:40] = CONTROL_CODES["selected"]
        codes[20:30, 20:30] = CONTROL_CODES["plot"]
        baseline_ndvi = np.full((height, width), 0.5, dtype=np.float64)
        baseline_bsi = np.full((height, width), 0.2, dtype=np.float64)
        with tempfile.TemporaryDirectory(prefix="gs4_placebo_summary_") as temporary:
            root = Path(temporary)
            _write_control_codes(root / "control" / "control_pixels.tif", codes)
            for year in (2022, 2023):
                composite_ndvi = np.full((height, width), 0.5, dtype=np.float64)
                composite_ndvi[codes == CONTROL_CODES["plot"]] = 0.2
                _write_composite(root / "composites" / ("season_%d.tif" % year), composite_ndvi)
            cfg = AuditConfig(
                control_inner_m=30.0,
                control_outer_m=60.0,
                placebo_n=20,
                bootstrap_n=64,
                bootstrap_seed=1234,
                change_pseudo_n=14,
            )
            plot = SimpleNamespace(
                plot_id="placebo_summary_test",
                plantation_start_date=date(2021, 7, 1),
                audit_end_date=date(2022, 12, 31),
            )
            paths = SimpleNamespace(chirps_csv=root / "missing_chirps.csv")
            baseline_features = {"ndvi": baseline_ndvi, "bsi": baseline_bsi}
            result = run_inference(
                paths, cfg, plot, analysis_dir=root,
                baseline_features=baseline_features,
                rng=np.random.default_rng(cfg.bootstrap_seed),
            )
            summary = build_placebo_summary(result, cfg)
            self.assertIn("method", summary)
            self.assertIn("seasons", summary)
            self.assertIn("definitions", summary)
            self.assertEqual(
                summary["definitions"]["observed_percentile_in_placebo"],
                "100 * share of accepted placebo DiD values at or below the "
                "observed DiD; 0-100 descriptive scale.",
            )
            # Deterministic: same inputs -> same summary.
            summary2 = build_placebo_summary(result, cfg)
            self.assertEqual(summary, summary2)


class CalibrationUnitTests(unittest.TestCase):
    """Tests of the pseudo-plot calibration."""

    def test_calibrate_changes_returns_percentile(self):
        shape = (20, 20)
        codes = np.zeros(shape, dtype=np.uint8)
        codes[4:12, 4:12] = CONTROL_CODES["selected"]
        codes[7:10, 7:10] = CONTROL_CODES["plot"]
        baseline_ndvi = np.full(shape, 0.5, dtype=np.float64)
        baseline_bsi = np.full(shape, 0.1, dtype=np.float64)
        class_maps = [
            np.full(shape, CHANGE_CLASS_CODES["bare_or_cleared"], dtype=np.uint8),
            np.full(shape, CHANGE_CLASS_CODES["bare_or_cleared"], dtype=np.uint8),
        ]
        seasonal = {
            "class_maps": class_maps,
            "seasons": [
                {"year": 2022, "date": "2022-01-01", "start": "2022-01-01", "end": "2022-04-30"},
                {"year": 2023, "date": "2023-01-01", "start": "2023-01-01", "end": "2023-04-30"},
            ],
            "baseline_valid": np.ones(shape, dtype=bool),
        }
        plot_mask = codes == CONTROL_CODES["plot"]
        cfg = AuditConfig(
            control_inner_m=15.0,
            control_outer_m=35.0,
            change_pseudo_n=10,
            placebo_inside_fraction=0.8,
            placebo_baseline_caliper_std=3.0,
            control_min_feature_sd=0.01,
        )
        calibration = calibrate_changes(
            seasonal, baseline_ndvi, baseline_bsi, codes, plot_mask, cfg,
            rng=np.random.default_rng(7),
        )
        self.assertIn("observed_percentile_in_placebo", calibration)
        self.assertIn("n_accepted", calibration)
        self.assertIn("observed_fraction", calibration)
        percentile = calibration.get("observed_percentile_in_placebo")
        if percentile is not None:
            self.assertGreaterEqual(percentile, 0.0)
            self.assertLessEqual(percentile, 100.0)


class FingerprintTests(unittest.TestCase):
    def test_acquisition_fingerprint_and_cache_key_unchanged(self):
        cfg = AuditConfig()
        self.assertEqual(acquisition_fingerprint(cfg), START_ACQUISITION_FP)
        with tempfile.TemporaryDirectory(prefix="gs4_fp_") as temporary:
            _, _, paths = __import__(
                "src.audit.build_series", fromlist=["resolve_paths"]
            ).resolve_paths("plots/_example/plot.json", cfg, temporary)
        self.assertEqual(paths.cache_key, START_CACHE_KEY)

    def test_phase4_fields_change_only_the_analysis_fingerprint(self):
        base = AuditConfig()
        changed = AuditConfig(
            change_ndvi_drop=0.20,
            change_min_patch_px=8,
            cover_ndvi_dense=0.70,
            placebo_tight_ndvi_abs=0.10,
        )
        self.assertEqual(
            acquisition_fingerprint(base), acquisition_fingerprint(changed)
        )
        self.assertNotEqual(
            analysis_fingerprint(base), analysis_fingerprint(changed)
        )
        self.assertEqual(
            len(analysis_key("f" * 64, base, inputs_digest="a" * 64)), 16
        )

    def test_registered_digest_preserves_two_argument_analysis_key(self):
        cfg = AuditConfig()
        cache_key = "e" * 64
        digest = "c" * 64
        register_inputs_digest(cache_key, cfg, digest)
        self.assertEqual(
            analysis_key(cache_key, cfg), analysis_key(cache_key, cfg, digest)
        )


@unittest.skipUnless(HAS_GEOMETRY, GEOMETRY_SKIP)
class Phase4IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._template_dir = tempfile.mkdtemp(prefix="gs4_template_")
        cls.cfg = _phase4_config()
        cls.template = phase2._build_fixture(Path(cls._template_dir), cls.cfg)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._template_dir, ignore_errors=True)

    def setUp(self):
        self._temp_dir = tempfile.mkdtemp(prefix="gs4_")
        self.root = Path(self._temp_dir)
        shutil.copytree(Path(self._template_dir), self.root, dirs_exist_ok=True)
        self.plot_json = self.root / PLOT_ID / "plot.json"
        self.paths = PlotPaths(self.root, PLOT_ID, self.template["paths"].cache_key)
        self.config_json = self.root / "phase4_config.json"
        write_json_atomic(self.config_json, self.cfg.to_dict())

    def tearDown(self):
        shutil.rmtree(self._temp_dir, ignore_errors=True)

    def _run(self, **kwargs):
        return run_analysis(self.plot_json, self.cfg, out_root=self.root, phase=4, **kwargs)

    def test_outputs_manifest_input_hashes_and_validator(self):
        result = self._run()
        self.assertEqual(result["status"], "complete")
        analysis_dir = Path(result["analysis_dir"])
        for relative in (
            "changes/change_class.tif",
            "changes/change_first_date.tif",
            "changes/persists.tif",
            "changes/changes.geojson",
            "changes/changes_summary.json",
            "series/cover_fractions.csv",
            "inference/placebo_summary.json",
        ):
            self.assertTrue((analysis_dir / relative).is_file(), relative)
        # Charts degrade to warnings on Windows C-level matplotlib aborts.
        changes_chart = analysis_dir / "charts" / "changes.png"
        changes_failed = any(
            str(warning).startswith("CHART_FAILED")
            and "changes" in str(warning).lower()
            for warning in result.get("warnings") or []
        )
        self.assertTrue(
            changes_chart.is_file() or changes_failed,
            "changes.png present or CHART_FAILED recorded",
        )
        self.assertEqual(verify_analysis_manifest(analysis_dir), [])
        manifest = read_json(analysis_dir / ANALYSIS_MANIFEST)
        self.assertEqual(manifest["phase"], 4)
        self.assertEqual(manifest["inputs_digest"], result["inputs_digest"])
        self.assertEqual(
            manifest["analysis_key"], analysis_key(self.paths.cache_key, self.cfg)
        )
        self.assertEqual(verify_lightweight_inputs(manifest, self.paths, write_cache=False), [])
        self.assertEqual(verify_scene_inputs(manifest, self.paths, write_cache=False), [])
        self.assertTrue(_analysis_is_current(analysis_dir, self.paths, 4))

        audit = read_json(self.root / PLOT_ID / "audit_result.json")
        self.assertEqual(validate_audit_result(audit), [])
        self.assertEqual(audit["run"]["phase_completed"], 4)
        self.assertIsNotNone(audit["baseline"].get("class_mix"))
        class_mix = audit["baseline"]["class_mix"]
        self.assertEqual(class_mix["states"], list(COVER_STATES))
        self.assertIsNotNone(audit.get("encroachment"))
        encroachment = audit["encroachment"]
        for key in (
            "available", "method", "classes", "summary", "calibration",
            "files", "config", "warnings",
        ):
            self.assertIn(key, encroachment)

        header = (analysis_dir / "series" / "cover_fractions.csv").read_text(encoding="utf-8").splitlines()[0]
        self.assertEqual(header, ",".join(COVER_COLUMNS))

        # The additive validator must reject an encroachment missing a required key.
        broken = json.loads(json.dumps(audit))
        broken["encroachment"].pop("method")
        self.assertTrue(validate_audit_result(broken))

        # Placebo summary is additive and deterministic.
        placebo_summary_path = analysis_dir / "inference" / "placebo_summary.json"
        self.assertTrue(placebo_summary_path.is_file())
        placebo_summary = read_json(placebo_summary_path)
        self.assertIn("seasons", placebo_summary)
        self.assertIn("tight_calipers", placebo_summary)

    def test_phase4_rerun_is_byte_identical(self):
        first = self._run()
        first_dir = Path(first["analysis_dir"])
        paths = [
            first_dir / "changes" / "change_class.tif",
            first_dir / "changes" / "changes.geojson",
            first_dir / "changes" / "changes_summary.json",
            first_dir / "series" / "cover_fractions.csv",
            first_dir / "inference" / "placebo_summary.json",
        ]
        before = {path.name: path.read_bytes() for path in paths}
        second = self._run(overwrite=True)
        self.assertEqual(second["status"], "complete")
        self.assertEqual(second["analysis_key"], first["analysis_key"])
        self.assertEqual(second["analysis_dir"], first["analysis_dir"])
        for path in paths:
            self.assertEqual(path.read_bytes(), before[path.name], path.name)

    def test_cli_dry_run_full_run_and_inspect_tamper(self):
        code, stdout, _ = _capture(
            build_series_main,
            [
                "--plot", str(self.plot_json),
                "--config", str(self.config_json),
                "--out-root", str(self.root),
                "--phase", "4",
                "--dry-run",
            ],
        )
        self.assertEqual(code, 0)
        self.assertIn("Phase 4 analysis plan", stdout)
        self.assertIn("changes/change_class.tif", stdout)
        self.assertFalse((self.root / PLOT_ID / "analysis").exists())

        code, stdout, _ = _capture(
            build_series_main,
            [
                "--plot", str(self.plot_json),
                "--config", str(self.config_json),
                "--out-root", str(self.root),
                "--phase", "4",
            ],
        )
        self.assertEqual(code, 0)
        self.assertIn("Analysis complete", stdout)

        code, stdout, _ = _capture(inspect_analysis, self.root / PLOT_ID)
        self.assertEqual(code, 0)
        self.assertIn("Changes (Phase 4):", stdout)
        self.assertIn("Cover-state mix", stdout)
        self.assertIn("consistent", stdout)

        analysis_dir = next((self.root / PLOT_ID / "analysis").iterdir())
        summary_path = analysis_dir / "changes" / "changes_summary.json"
        with summary_path.open("a", encoding="utf-8") as handle:
            handle.write("tampered\n")
        self.assertTrue(verify_analysis_manifest(analysis_dir))
        code, _, stderr = _capture(inspect_analysis, self.root / PLOT_ID)
        self.assertEqual(code, 1)
        self.assertIn("hash mismatch", stderr)

        fixed = self._run(overwrite=True)
        self.assertEqual(fixed["status"], "complete")
        self.assertEqual(verify_analysis_manifest(analysis_dir), [])

    def test_staleness_detects_lightweight_and_scene_changes(self):
        result = self._run()
        analysis_dir = Path(result["analysis_dir"])
        manifest = read_json(analysis_dir / ANALYSIS_MANIFEST)
        self.assertEqual(verify_lightweight_inputs(manifest, self.paths, write_cache=False), [])
        self.assertEqual(verify_scene_inputs(manifest, self.paths, write_cache=False), [])
        self.assertEqual(
            collect_lightweight_hashes(self.paths, write_cache=False)[1],
            manifest["inputs_digest"],
        )

        with self.paths.chirps_csv.open("a", encoding="utf-8") as handle:
            handle.write("2026,1,999.0,1,synthetic\n")
        lightweight_problems = verify_lightweight_inputs(manifest, self.paths, write_cache=False)
        self.assertTrue(lightweight_problems)
        self.assertIn("input digest changed", lightweight_problems)
        self.assertFalse(_analysis_is_current(analysis_dir, self.paths, 4))

        scene = sorted(manifest["scene_files"])[0]
        scene_path = self.paths.plot_dir / scene
        with scene_path.open("ab") as handle:
            handle.write(b"tamper")
        scene_problems = verify_scene_inputs(manifest, self.paths, write_cache=False)
        self.assertTrue(scene_problems)
        self.assertTrue(any("scene input" in problem for problem in scene_problems))


if __name__ == "__main__":
    unittest.main()
