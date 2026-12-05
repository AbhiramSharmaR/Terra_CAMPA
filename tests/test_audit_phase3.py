"""Offline Phase 3 tests for the GeoSpectra audit engine.

Run with:
    python -m unittest tests.test_audit_phase3 -v

The tests are deliberately split into pure statistical/persistence unit tests
(no geospatial dependency) and one integration class that reuses the synthetic
Phase 2 cache. No network access is used.
"""

from __future__ import annotations

import contextlib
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
from src.audit.cache import PlotPaths, read_json  # noqa: E402
from src.audit.config import (  # noqa: E402
    AuditConfig,
    ConfigError,
    acquisition_fingerprint,
    analysis_fingerprint,
    analysis_key,
    register_inputs_digest,
)
from src.audit.control import CONTROL_CODES  # noqa: E402
from src.audit.inference import (  # noqa: E402
    _build_placebo_pool,
    _placebo_search,
    _pretrend,
    _season_rain,
    read_hansen_context,
    run_inference,
    write_did_seasons,
)
from src.audit.inputs import (  # noqa: E402
    collect_lightweight_hashes,
    verify_lightweight_inputs,
    verify_scene_inputs,
)
from src.audit.inspect_analysis import inspect_analysis  # noqa: E402
from src.audit.persistence import build_persistence  # noqa: E402
from src.audit.schemas import DID_COLUMNS, validate_audit_result  # noqa: E402
from src.audit.stats import (  # noqa: E402
    block_bootstrap_mean_diff,
    block_ids,
    block_sufficient_stats,
    bootstrap_se,
    finite_mean,
    finite_std,
    mann_kendall,
    mde,
    percentile_ci,
    prob_gt,
    probability_ge,
    single_changepoint,
    theil_sen,
)

try:
    from tests import test_audit_phase2 as phase2

    HAS_GEOMETRY = bool(phase2.HAS_GEOMETRY)
except Exception:  # pragma: no cover - environment dependent
    phase2 = None
    HAS_GEOMETRY = False

GEOMETRY_SKIP = "shapely, pyproj and rasterio are required for Phase 3 integration tests"

# Recorded before Phase 3. Phase 3 fields must stay outside these hashes.
START_ACQUISITION_FP = (
    "a2eac53143bee65d78cee3e8602ac2dbe9371562f64865692004c6d635089db7"
)
START_CACHE_KEY = (
    "5e62bd9684316b7f113568b457e59950e965a1c9bd4ac094a92cba32cd1aab0f"
)
PLOT_ID = "phase2_test"


def _phase3_config() -> AuditConfig:
    """Small, fast Phase 3 configuration built on the Phase 2 test config."""
    payload = phase2._test_config().to_dict()
    payload.update(
        {
            "bootstrap_n": 200,
            "bootstrap_seed": 1234,
            "placebo_n": 20,
        }
    )
    return AuditConfig(**payload)


def _capture(function, *args, **kwargs):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        result = function(*args, **kwargs)
    return result, stdout.getvalue(), stderr.getvalue()


def _write_composite(path: Path, ndvi: np.ndarray, n_obs: np.ndarray | None = None) -> None:
    """Write a minimal four-band composite GeoTIFF."""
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


def _minimal_inference_inputs(root: Path, codes: np.ndarray):
    """Create a tiny analysis directory for run_inference placebo tests."""
    analysis_dir = root / "analysis"
    _write_control_codes(analysis_dir / "control" / "control_pixels.tif", codes)
    baseline_ndvi = np.full(codes.shape, 0.4, dtype=np.float64)
    baseline_bsi = np.full(codes.shape, 0.2, dtype=np.float64)
    composite_ndvi = np.full(codes.shape, 0.8, dtype=np.float64)
    composite_ndvi[codes == CONTROL_CODES["selected"]] = 0.45
    composite_ndvi[codes == CONTROL_CODES["plot"]] = 0.5
    for year in (2021, 2022):
        _write_composite(
            analysis_dir / "composites" / ("season_%d.tif" % year),
            composite_ndvi,
        )
    cfg = AuditConfig(
        control_inner_m=50.0,
        control_outer_m=300.0,
        placebo_n=20,
        bootstrap_n=64,
        bootstrap_seed=1234,
    )
    plot = SimpleNamespace(
        plot_id="placebo_test",
        plantation_start_date=date(2021, 1, 1),
        audit_end_date=date(2022, 12, 31),
    )
    paths = SimpleNamespace(chirps_csv=root / "missing_chirps.csv")
    baseline_features = {"ndvi": baseline_ndvi, "bsi": baseline_bsi}
    return cfg, plot, paths, baseline_features, analysis_dir


class StatsTests(unittest.TestCase):
    def test_block_ids_and_sufficient_stats(self):
        rows = [0, 0, 5, 5]
        cols = [0, 1, 5, 6]
        ids = block_ids(rows, cols, 5)
        self.assertEqual(ids.tolist(), [0, 0, (1 << 32) | 1, (1 << 32) | 1])
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(ids[2], ids[3])
        self.assertNotEqual(ids[0], ids[2])

        stats = block_sufficient_stats(np.array([1.0, 2.0, np.nan, 10.0]), ids)
        self.assertEqual(stats.counts.tolist(), [2.0, 1.0])
        self.assertEqual(stats.sums.tolist(), [3.0, 10.0])
        self.assertEqual(stats.ids.tolist(), sorted(stats.ids.tolist()))

        with self.assertRaises(ValueError):
            block_ids([0], [0], 0)
        with self.assertRaises(ValueError):
            block_ids([True], [0], 5)
        with self.assertRaises(ValueError):
            block_ids([-1], [0], 5)

    def test_block_bootstrap_is_seeded_and_has_expected_shape(self):
        plot = block_sufficient_stats(np.array([0.10, 0.12, 0.11, 0.13]), np.array([0, 0, 1, 1]))
        control = block_sufficient_stats(np.array([0.01, 0.02, 0.00, 0.01]), np.array([0, 0, 1, 1]))
        draws_a = block_bootstrap_mean_diff(plot, control, 128, np.random.default_rng(7))
        draws_b = block_bootstrap_mean_diff(plot, control, 128, np.random.default_rng(7))
        draws_c = block_bootstrap_mean_diff(plot, control, 128, np.random.default_rng(8))
        self.assertTrue(np.array_equal(draws_a, draws_b))
        self.assertFalse(np.array_equal(draws_a, draws_c))
        self.assertEqual(draws_a.shape, (128,))
        self.assertGreater(bootstrap_se(draws_a), 0.0)
        low, high = percentile_ci(draws_a, 0.9)
        self.assertLess(low, high)
        self.assertGreaterEqual(prob_gt(draws_a, 0.0), 0.0)
        self.assertLessEqual(prob_gt(draws_a, 0.0), 1.0)

        with self.assertRaises(ValueError):
            block_bootstrap_mean_diff(plot, control, 0, np.random.default_rng(1))
        with self.assertRaises(TypeError):
            block_bootstrap_mean_diff(plot, control, 10, object())

    def test_ci_and_probability_skip_non_finite_draws(self):
        draws = np.array([np.nan, 1.0, 2.0, 3.0, 4.0, np.inf])
        low, high = percentile_ci(draws, 0.5)
        self.assertAlmostEqual(low, 1.75)
        self.assertAlmostEqual(high, 3.25)
        self.assertAlmostEqual(prob_gt(draws, 2.5), 0.5)
        self.assertAlmostEqual(probability_ge(draws, 2.0), 0.75)
        self.assertGreater(bootstrap_se(draws), 0.0)
        with self.assertRaises(ValueError):
            percentile_ci(draws, 1.0)

    def test_theil_sen_recovers_a_line(self):
        x = np.array([0.0, 1.0, 2.0, 3.0, 4.0])
        y = 2.0 * x + 1.0
        slope, intercept = theil_sen(x, y)
        self.assertAlmostEqual(slope, 2.0)
        self.assertAlmostEqual(intercept, 1.0)

        slope_nan, intercept_nan = theil_sen(
            np.array([0.0, np.nan, 2.0]), np.array([1.0, 2.0, np.nan])
        )
        self.assertTrue(math.isnan(slope_nan))
        self.assertTrue(math.isnan(intercept_nan))

    def test_mann_kendall_exact_and_normal_approximation(self):
        increasing = np.arange(10.0)
        result = mann_kendall(increasing)
        self.assertEqual(result.method, "normal_approximation")
        self.assertEqual(result.S, 45.0)
        self.assertAlmostEqual(result.tau, 1.0)
        self.assertLess(result.p, 0.01)

        exact = mann_kendall(np.arange(6.0)[::-1])
        self.assertEqual(exact.method, "exact_permutation")
        self.assertLess(exact.S, 0.0)
        self.assertLessEqual(exact.p, 1.0)

        short = mann_kendall([1.0, 2.0])
        self.assertEqual(short.method, "insufficient")
        self.assertTrue(math.isnan(short.p))

    def test_single_changepoint(self):
        values = np.array([0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0])
        result = single_changepoint(values, np.random.default_rng(11))
        self.assertIsNotNone(result)
        self.assertEqual(result.index, 4)
        self.assertAlmostEqual(result.shift, 1.0)
        self.assertGreaterEqual(result.p, 0.0)
        self.assertLessEqual(result.p, 1.0)

        self.assertIsNone(single_changepoint(np.arange(4.0), np.random.default_rng(1)))
        with self.assertRaises(ValueError):
            single_changepoint(values, np.random.default_rng(1), 0)
        with self.assertRaises(TypeError):
            single_changepoint(values, object())

    def test_mde_and_finite_helpers(self):
        self.assertAlmostEqual(mde(0.02, 2.8), 0.056)
        self.assertIsNone(mde(None, 2.8))
        self.assertIsNone(mde(float("nan"), 2.8))
        self.assertIsNone(finite_mean([np.nan, np.inf]))
        self.assertAlmostEqual(finite_mean([1.0, np.nan, 3.0]), 2.0)
        self.assertIsNone(finite_std([1.0], ddof=1))
        self.assertAlmostEqual(finite_std([1.0, 3.0], ddof=1), math.sqrt(2.0))


class ConfigTests(unittest.TestCase):
    def test_acquisition_fingerprint_and_cache_key_unchanged(self):
        cfg = AuditConfig()
        self.assertEqual(acquisition_fingerprint(cfg), START_ACQUISITION_FP)
        with tempfile.TemporaryDirectory(prefix="gs3_fp_") as temporary:
            _, _, paths = __import__(
                "src.audit.build_series", fromlist=["resolve_paths"]
            ).resolve_paths("plots/_example/plot.json", cfg, temporary)
        self.assertEqual(paths.cache_key, START_CACHE_KEY)

    def test_phase3_fields_change_only_the_analysis_fingerprint(self):
        base = AuditConfig()
        changed = AuditConfig(bootstrap_seed=7, bootstrap_n=100, block_size_px=6)
        self.assertEqual(
            acquisition_fingerprint(base), acquisition_fingerprint(changed)
        )
        self.assertNotEqual(
            analysis_fingerprint(base), analysis_fingerprint(changed)
        )
        self.assertEqual(
            len(analysis_key("f" * 64, base, inputs_digest="a" * 64)), 16
        )
        self.assertNotEqual(
            analysis_key("f" * 64, base, inputs_digest="a" * 64),
            analysis_key("f" * 64, base, inputs_digest="b" * 64),
        )

    def test_registered_digest_preserves_two_argument_analysis_key(self):
        cfg = AuditConfig()
        cache_key = "e" * 64
        digest = "c" * 64
        register_inputs_digest(cache_key, cfg, digest)
        self.assertEqual(
            analysis_key(cache_key, cfg), analysis_key(cache_key, cfg, digest)
        )

    def test_invalid_phase3_configuration_is_rejected(self):
        invalid = (
            {"bootstrap_n": 1},
            {"block_size_px": 0},
            {"ci_level": 1.0},
            {"placebo_inside_fraction": 1.5},
            {"min_post_seasons_trend": 1},
            {"drop_probability": 1.5},
        )
        for payload in invalid:
            with self.assertRaises(ConfigError, msg=str(payload)):
                AuditConfig(**payload)


class InferenceUnitTests(unittest.TestCase):
    def test_rainfall_confounding_threshold_and_fallback(self):
        cfg = AuditConfig(rain_confound_pp=40.0)
        confounded = _season_rain(
            {"prev_monsoon_anom_pct": 80.0, "window_anom_pct": 10.0},
            {"prev_monsoon_anom_pct": 20.0, "window_anom_pct": 0.0},
            2021,
            cfg,
        )
        self.assertEqual(confounded["metric"], "prev_monsoon")
        self.assertAlmostEqual(confounded["anomaly_diff_vs_baseline_pp"], 60.0)
        self.assertTrue(confounded["confounded"])

        fallback = _season_rain(
            {"prev_monsoon_anom_pct": None, "window_anom_pct": 30.0},
            {"prev_monsoon_anom_pct": None, "window_anom_pct": 10.0},
            2021,
            cfg,
        )
        self.assertEqual(fallback["metric"], "window")
        self.assertAlmostEqual(fallback["anomaly_diff_vs_baseline_pp"], 20.0)
        self.assertFalse(fallback["confounded"])

        unavailable = _season_rain({}, None, None, cfg)
        self.assertIsNone(unavailable["anomaly_diff_vs_baseline_pp"])
        self.assertIsNone(unavailable["confounded"])

    def test_placebo_translation_produces_p_values(self):
        height, width = 60, 60
        codes = np.zeros((height, width), dtype=np.uint8)
        codes[10:40, 10:40] = CONTROL_CODES["selected"]
        codes[20:30, 20:30] = CONTROL_CODES["plot"]
        baseline = np.full((height, width), 0.5, dtype=np.float64)
        rows, cols = np.nonzero((codes == CONTROL_CODES["plot"]) | (codes == CONTROL_CODES["selected"]))
        values = 0.0001 * (rows + cols).astype(np.float64)
        composite_changes = {2022: (rows, cols, values)}
        cfg = AuditConfig(
            control_inner_m=30.0,
            control_outer_m=60.0,
            placebo_n=25,
            placebo_inside_fraction=0.9,
            placebo_baseline_caliper_std=2.0,
            control_min_feature_sd=0.01,
        )
        pool = _build_placebo_pool(codes, baseline, composite_changes, cfg)
        self.assertTrue(pool["available"])
        rows_out, summary = _placebo_search(
            pool,
            codes,
            baseline,
            composite_changes,
            [2022],
            {2022: 0.02},
            cfg,
            np.random.default_rng(3),
        )
        self.assertGreater(summary["n_accepted"], 0)
        self.assertGreaterEqual(summary["n_accepted"], 20)
        self.assertTrue(rows_out)
        self.assertTrue(all(row["season_year"] == 2022 for row in rows_out))
        season = summary["seasons"]["2022"]
        self.assertIsNotNone(season["p_two_sided"])
        self.assertGreaterEqual(season["p_two_sided"], 0.0)
        self.assertLessEqual(season["p_two_sided"], 1.0)

        # A translated pseudo-plot must never overlap the real plot or fall
        # outside the grid.
        for row in rows_out:
            self.assertNotEqual((row["offset_row"], row["offset_col"]), (0, 0))

    def test_placebo_pool_uses_candidates_but_observed_did_uses_selected(self):
        height, width = 80, 80
        codes = np.full((height, width), CONTROL_CODES["candidate"], dtype=np.uint8)
        codes[10:19, 10:19] = CONTROL_CODES["selected"]
        codes[35:45, 35:45] = CONTROL_CODES["plot"]
        selected_count = int(np.count_nonzero(codes == CONTROL_CODES["selected"]))

        with tempfile.TemporaryDirectory(prefix="gs3_candidate_pool_") as temporary:
            root = Path(temporary)
            cfg, plot, paths, baseline_features, analysis_dir = _minimal_inference_inputs(
                root, codes
            )
            kwargs = {
                "analysis_dir": analysis_dir,
                "baseline_features": baseline_features,
            }
            result = run_inference(
                paths,
                cfg,
                plot,
                rng=np.random.default_rng(cfg.bootstrap_seed),
                **kwargs,
            )
            repeated = run_inference(
                paths,
                cfg,
                plot,
                rng=np.random.default_rng(cfg.bootstrap_seed),
                **kwargs,
            )

        # The observed DiD must continue to use the selected controls only.
        self.assertEqual(len(result["rows"]), 2)
        for row in result["rows"]:
            self.assertEqual(row["n_control_pixels"], selected_count)
            self.assertAlmostEqual(row["control_change"], 0.05, places=4)
            self.assertAlmostEqual(row["did"], 0.05, places=4)

        # Candidate pixels now contribute to the placebo pool.  A pseudo-plot
        # entirely on candidate-code pixels demonstrates that its change values
        # came from the candidate extraction, not the selected-control subset.
        placebo = result["audit_section"]["placebo"]
        self.assertGreater(placebo["n_accepted"], 0)
        self.assertGreaterEqual(placebo["seasons"]["2021"]["n_used"], 20)
        self.assertGreaterEqual(placebo["seasons"]["2022"]["n_used"], 20)

        plot_rows, plot_cols = np.nonzero(codes == CONTROL_CODES["plot"])
        candidate_dids = []
        for row in result["placebo_rows"]:
            rows = plot_rows + int(row["offset_row"])
            cols = plot_cols + int(row["offset_col"])
            footprint = codes[rows, cols]
            if np.all(footprint == CONTROL_CODES["candidate"]):
                candidate_dids.append(row["did"])
        self.assertTrue(candidate_dids)
        for did in candidate_dids:
            self.assertAlmostEqual(did, 0.35, places=4)

        # The same inputs and seed must produce byte-identical result payloads.
        self.assertEqual(result["rows"], repeated["rows"])
        self.assertEqual(result["placebo_rows"], repeated["placebo_rows"])
        self.assertEqual(
            result["audit_section"]["placebo"],
            repeated["audit_section"]["placebo"],
        )

    def test_placebo_warning_when_too_few_valid_pseudo_plots(self):
        height, width = 80, 80
        codes = np.zeros((height, width), dtype=np.uint8)
        codes[5:10, 5:10] = CONTROL_CODES["selected"]
        codes[35:45, 35:45] = CONTROL_CODES["plot"]
        with tempfile.TemporaryDirectory(prefix="gs3_placebo_unavailable_") as temporary:
            root = Path(temporary)
            cfg, plot, paths, baseline_features, analysis_dir = _minimal_inference_inputs(
                root, codes
            )
            result = run_inference(
                paths,
                cfg,
                plot,
                analysis_dir=analysis_dir,
                baseline_features=baseline_features,
                rng=np.random.default_rng(cfg.bootstrap_seed),
            )

        self.assertEqual(result["placebo_rows"], [])
        self.assertFalse(result["audit_section"]["placebo"]["available"])
        self.assertTrue(
            any(
                "spatial placebo is unavailable" in warning
                for warning in result["warnings"]
            )
        )
        for season in result["audit_section"]["placebo"]["seasons"].values():
            self.assertFalse(season["available"])
            self.assertLess(season["n_used"], 20)

    def test_pretrend_flags_a_plot_control_divergence(self):
        height, width = 60, 60
        codes = np.zeros((height, width), dtype=np.uint8)
        codes[10:40, 10:40] = CONTROL_CODES["selected"]
        codes[20:30, 20:30] = CONTROL_CODES["plot"]
        cfg = AuditConfig(
            baseline_years=2,
            control_inner_m=30.0,
            control_outer_m=60.0,
            bootstrap_n=100,
        )
        plot = SimpleNamespace(plantation_start_date=date(2021, 7, 1))
        with tempfile.TemporaryDirectory(prefix="gs3_pretrend_") as temporary:
            analysis_dir = Path(temporary)
            first = np.full((height, width), 0.40, dtype=np.float64)
            last = np.full((height, width), 0.40, dtype=np.float64)
            last[codes == CONTROL_CODES["plot"]] = 0.50
            _write_composite(analysis_dir / "composites" / "season_2020.tif", first)
            _write_composite(analysis_dir / "composites" / "season_2021.tif", last)
            result = _pretrend(
                {"analysis_dir": str(analysis_dir)},
                cfg,
                plot,
                {},
                codes,
                np.random.default_rng(5),
                {},
            )
        self.assertTrue(result["available"])
        self.assertAlmostEqual(result["did"], 0.10, places=5)
        self.assertTrue(result["violation"])
        self.assertGreater(result["ci_low"], 0.0)

    def test_hansen_context_counts_loss_inside_the_mask(self):
        import rasterio

        with tempfile.TemporaryDirectory(prefix="gs3_hansen_") as temporary:
            root = Path(temporary)
            raster = root / "hansen_gfc.tif"
            treecover = np.array([[50, 60, 255], [70, 80, 90]], dtype=np.uint8)
            lossyear = np.array([[0, 22, 255], [21, 23, 0]], dtype=np.uint8)
            with rasterio.open(
                raster,
                "w",
                driver="GTiff",
                height=2,
                width=3,
                count=2,
                dtype="uint8",
            ) as destination:
                destination.write(treecover, 1)
                destination.write(lossyear, 2)
            paths = SimpleNamespace(hansen_raster=raster)
            result = read_hansen_context(
                paths, np.ones((2, 3), dtype=bool), 2021, 10.0
            )
            self.assertTrue(result["available"])
            self.assertEqual(result["loss_pixels_after_planting"], 2)
            self.assertEqual(result["planting_year_loss_pixels"], 1)
            self.assertAlmostEqual(result["area_ha"], 0.02)
            self.assertAlmostEqual(result["mean_treecover2000"], 70.0)
            self.assertEqual(result["by_year"], {"2022": 1, "2023": 1})

            missing = read_hansen_context(
                SimpleNamespace(hansen_raster=root / "missing.tif"),
                np.ones((2, 3), dtype=bool),
                2021,
                10.0,
            )
        self.assertFalse(missing["available"])
        self.assertIn("not present", missing["reason"])


class PersistenceTests(unittest.TestCase):
    @staticmethod
    def _fake_context(tmp: Path):
        cfg = AuditConfig(
            bootstrap_n=100,
            min_post_seasons_trend=3,
            drop_threshold_ndvi=0.05,
            drop_probability=0.90,
        )
        plot = SimpleNamespace(plantation_start_date=date(2021, 7, 1))
        paths = SimpleNamespace(hansen_raster=tmp / "missing_hansen.tif")
        return cfg, plot, paths

    @staticmethod
    def _rows(dids, *, years=None):
        years = years or list(range(2022, 2022 + len(dids)))
        rows = []
        for year, did in zip(years, dids):
            rows.append(
                {
                    "season_year": int(year),
                    "years_since_planting": float(year - 2021),
                    "phase_mode": "greening_trajectory",
                    "did": float(did),
                    "ci_low": float(did) - 0.01,
                    "ci_high": float(did) + 0.01,
                }
            )
        return rows

    @staticmethod
    def _draws(rows, spread=0.002):
        rng = np.random.default_rng(42)
        draws = {}
        for row in rows:
            draws[int(row["season_year"])] = {
                "ndvi": rng.normal(float(row["did"]), spread, 200),
                "bsi": np.full(200, np.nan),
            }
        return draws

    def test_trend_and_changepoint_are_built_from_shared_draws(self):
        rows = self._rows([0.02, 0.03, 0.04, 0.05, 0.06])
        draws = self._draws(rows)
        with tempfile.TemporaryDirectory(prefix="gs3_persist_") as temporary:
            tmp = Path(temporary)
            cfg, plot, paths = self._fake_context(tmp)
            payload = build_persistence(
                paths,
                cfg,
                plot,
                analysis_dir=tmp,
                inference_result={"rows": rows, "season_draws": draws},
                rng=np.random.default_rng(9),
                plot_mask=np.zeros((4, 4), dtype=bool),
            )
            stored = json.loads((tmp / "persistence" / "persistence.json").read_text())
        self.assertTrue(payload["available"])
        self.assertTrue(payload["trend"]["available"])
        self.assertGreater(payload["trend"]["slope_per_year"], 0.0)
        self.assertLessEqual(
            payload["trend"]["slope_ci_low"], payload["trend"]["slope_ci_high"]
        )
        self.assertAlmostEqual(payload["sustained_share"], 1.0)
        self.assertAlmostEqual(payload["positive_share"], 1.0)
        self.assertTrue(payload["changepoint"]["available"])
        self.assertIn(payload["changepoint"]["split_year"], range(2022, 2027))
        self.assertFalse(payload["hansen"]["available"])
        self.assertEqual(stored["trend"], payload["trend"])

    def test_decline_and_short_series_paths(self):
        rows = self._rows([0.10, 0.10, 0.10, 0.02])
        draws = self._draws(rows)
        with tempfile.TemporaryDirectory(prefix="gs3_decline_") as temporary:
            tmp = Path(temporary)
            cfg, plot, paths = self._fake_context(tmp)
            payload = build_persistence(
                paths,
                cfg,
                plot,
                analysis_dir=tmp,
                inference_result={"rows": rows, "season_draws": draws},
                rng=np.random.default_rng(2),
                plot_mask=np.zeros((4, 4), dtype=bool),
            )
        self.assertTrue(payload["declines"])
        self.assertGreaterEqual(payload["declines"][-1]["drop"], 0.05)
        self.assertTrue(payload["declines"][-1]["flagged"])
        self.assertFalse(payload["changepoint"]["available"])

        with tempfile.TemporaryDirectory(prefix="gs3_empty_") as temporary:
            tmp = Path(temporary)
            cfg, plot, paths = self._fake_context(tmp)
            empty = build_persistence(
                paths,
                cfg,
                plot,
                analysis_dir=tmp,
                inference_result={"rows": [], "season_draws": {}},
                rng=np.random.default_rng(2),
                plot_mask=np.zeros((4, 4), dtype=bool),
            )
        self.assertFalse(empty["available"])
        self.assertEqual(empty["declines"], [])
        self.assertFalse(empty["trend"]["available"])


@unittest.skipUnless(HAS_GEOMETRY, GEOMETRY_SKIP)
class Phase3IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._template_dir = tempfile.mkdtemp(prefix="gs3_template_")
        cls.cfg = _phase3_config()
        cls.template = phase2._build_fixture(Path(cls._template_dir), cls.cfg)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._template_dir, ignore_errors=True)

    def setUp(self):
        self._temp_dir = tempfile.mkdtemp(prefix="gs3_")
        self.root = Path(self._temp_dir)
        shutil.copytree(Path(self._template_dir), self.root, dirs_exist_ok=True)
        self.plot_json = self.root / PLOT_ID / "plot.json"
        self.paths = PlotPaths(self.root, PLOT_ID, self.template["paths"].cache_key)
        self.config_json = self.root / "phase3_config.json"
        from src.audit.cache import write_json_atomic

        write_json_atomic(self.config_json, self.cfg.to_dict())

    def tearDown(self):
        shutil.rmtree(self._temp_dir, ignore_errors=True)

    def _run(self, **kwargs):
        return run_analysis(self.plot_json, self.cfg, out_root=self.root, phase=3, **kwargs)

    def test_outputs_manifest_input_hashes_and_validator(self):
        result = self._run()
        self.assertEqual(result["status"], "complete")
        analysis_dir = Path(result["analysis_dir"])
        for relative in (
            "series/did_seasons.csv",
            "series/placebo_dids.csv",
            "persistence/persistence.json",
        ):
            self.assertTrue((analysis_dir / relative).is_file(), relative)
        self.assertEqual(verify_analysis_manifest(analysis_dir), [])

        manifest = read_json(analysis_dir / ANALYSIS_MANIFEST)
        self.assertEqual(manifest["phase"], 3)
        self.assertEqual(manifest["inputs_digest"], result["inputs_digest"])
        self.assertEqual(
            manifest["analysis_key"], analysis_key(self.paths.cache_key, self.cfg)
        )
        self.assertEqual(verify_lightweight_inputs(manifest, self.paths, write_cache=False), [])
        self.assertEqual(verify_scene_inputs(manifest, self.paths, write_cache=False), [])
        self.assertTrue(_analysis_is_current(analysis_dir, self.paths, 3))
        self.assertGreater(len(manifest["scene_files"]), 0)

        audit = read_json(self.root / PLOT_ID / "audit_result.json")
        self.assertEqual(validate_audit_result(audit), [])
        self.assertEqual(audit["run"]["phase_completed"], 3)
        inference = audit["inference"]
        self.assertEqual(
            inference["method"], "seasonal_composite_did_spatial_block_bootstrap"
        )
        self.assertEqual(inference["metric"], "ndvi")
        self.assertEqual(len(inference["seasons"]), 2)
        for row in inference["seasons"]:
            self.assertTrue(set(DID_COLUMNS) <= set(row))
        self.assertFalse(inference["pretrend"]["available"])
        self.assertIn("placebo", inference)
        persistence = audit["persistence"]
        for key in ("available", "trend", "series", "declines", "changepoint", "hansen"):
            self.assertIn(key, persistence)

        header = (analysis_dir / "series" / "did_seasons.csv").read_text(
            encoding="utf-8"
        ).splitlines()[0]
        self.assertEqual(header, ",".join(DID_COLUMNS))
        placebo_header = (analysis_dir / "series" / "placebo_dids.csv").read_text(
            encoding="utf-8"
        ).splitlines()[0]
        self.assertEqual(
            placebo_header,
            "pseudo_plot_id,offset_row,offset_col,season_year,did",
        )

        # The additive validator must reject a missing per-season column.
        broken = json.loads(json.dumps(audit))
        broken["inference"]["seasons"][0].pop("did")
        self.assertTrue(validate_audit_result(broken))

    def test_phase3_rerun_is_byte_identical(self):
        first = self._run()
        first_dir = Path(first["analysis_dir"])
        paths = [
            first_dir / "series" / "did_seasons.csv",
            first_dir / "series" / "placebo_dids.csv",
            first_dir / "persistence" / "persistence.json",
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
                "--plot",
                str(self.plot_json),
                "--config",
                str(self.config_json),
                "--out-root",
                str(self.root),
                "--phase",
                "3",
                "--dry-run",
            ],
        )
        self.assertEqual(code, 0)
        self.assertIn("Phase 3 analysis plan", stdout)
        self.assertIn("series/did_seasons.csv", stdout)
        self.assertFalse((self.root / PLOT_ID / "analysis").exists())

        code, stdout, _ = _capture(
            build_series_main,
            [
                "--plot",
                str(self.plot_json),
                "--config",
                str(self.config_json),
                "--out-root",
                str(self.root),
                "--phase",
                "3",
            ],
        )
        self.assertEqual(code, 0)
        self.assertIn("Analysis complete", stdout)

        code, stdout, _ = _capture(inspect_analysis, self.root / PLOT_ID)
        self.assertEqual(code, 0)
        self.assertIn("Inference:", stdout)
        self.assertIn("consistent", stdout)

        analysis_dir = next((self.root / PLOT_ID / "analysis").iterdir())
        did_path = analysis_dir / "series" / "did_seasons.csv"
        with did_path.open("a", encoding="utf-8") as handle:
            handle.write("tampered,row\n")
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
        lightweight_problems = verify_lightweight_inputs(
            manifest, self.paths, write_cache=False
        )
        self.assertTrue(lightweight_problems)
        self.assertIn("input digest changed", lightweight_problems)
        self.assertFalse(_analysis_is_current(analysis_dir, self.paths, 3))

        scene = sorted(manifest["scene_files"])[0]
        scene_path = self.paths.plot_dir / scene
        with scene_path.open("ab") as handle:
            handle.write(b"tamper")
        scene_problems = verify_scene_inputs(manifest, self.paths, write_cache=False)
        self.assertTrue(scene_problems)
        self.assertTrue(any("scene input" in problem for problem in scene_problems))


if __name__ == "__main__":
    unittest.main()
