"""Offline Phase 2 tests for the GeoSpectra audit engine.

Run with:
    python -m unittest tests.test_audit_phase2 -v

The tests build a small synthetic Phase 1 cache under a temporary directory and
never use the network. Heavy geospatial libraries are only needed for the
fixture and are skipped cleanly when unavailable.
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

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit.baseline import (  # noqa: E402
    build_baseline,
    read_baseline_features,
    scene_date,
    scenes_in_season,
)
from src.audit.build_series import (  # noqa: E402
    ANALYSIS_MANIFEST,
    AnalysisError,
    main as build_series_main,
    resolve_paths,
    run_analysis,
    verify_analysis_manifest,
)
from src.audit.cache import (  # noqa: E402
    PlotPaths,
    build_grid_spec,
    make_plot_mask,
    write_json_atomic,
    write_raster_atomic,
)
from src.audit.config import (  # noqa: E402
    AuditConfig,
    acquisition_fingerprint,
    analysis_fingerprint,
    analysis_key,
    config_hash,
)
from src.audit.control import match_candidates, select_control  # noqa: E402
from src.audit.indices import (  # noqa: E402
    bsi,
    ndbi,
    ndvi,
    read_s1_scene,
    read_s2_scene,
    s1_to_db,
)
from src.audit.inspect_analysis import inspect_analysis  # noqa: E402
from src.audit.regions import build_regions  # noqa: E402
from src.audit.schemas import (  # noqa: E402
    ANNUAL_SUMMARY_COLUMNS,
    S1_SERIES_COLUMNS,
    SERIES_COLUMNS,
    PlotInput,
    validate_series_rows,
)
from src.audit.seasons import acquisition_window  # noqa: E402
from src.audit.sources.chirps import chirps_months_needed  # noqa: E402
from src.audit.timeseries import (  # noqa: E402
    build_annual_summary,
    build_composites,
    build_s1_series,
    build_s2_series,
    composite_from_scene_paths,
    format_s2_rows,
    median_composite_indices,
    rainfall_for_season,
    read_rainfall,
    write_annual_summary,
)

try:
    from shapely.affinity import translate  # noqa: F401
    from shapely.geometry import shape  # noqa: F401
    from pyproj import Transformer  # noqa: F401

    HAS_GEOMETRY = True
except Exception:  # pragma: no cover - environment dependent
    HAS_GEOMETRY = False

GEOMETRY_SKIP = "shapely, pyproj and rasterio are required for Phase 2 tests"

# Recorded BEFORE any Phase 2 code was added. The acquisition fingerprint and
# cache key must not change: appending analysis fields to the config must not
# invalidate existing caches.
START_ACQUISITION_FP = (
    "a2eac53143bee65d78cee3e8602ac2dbe9371562f64865692004c6d635089db7"
)
START_CACHE_KEY = (
    "5e62bd9684316b7f113568b457e59950e965a1c9bd4ac094a92cba32cd1aab0f"
)

PLOT_ID = "phase2_test"
PLOT_POLYGON = [
    [77.5991, 12.8491],
    [77.6009, 12.8491],
    [77.6009, 12.8509],
    [77.5991, 12.8509],
    [77.5991, 12.8491],
]

# Synthetic S2 scenes: (scene_id date, ndvi target, is_baseline-ish)
S2_SCENES = [
    ("2021-02-10", 0.30),
    ("2021-03-10", 0.32),
    ("2021-09-10", 0.40),  # inside the acquisition window, outside any season
    ("2022-02-10", 0.45),
    ("2022-03-10", 0.48),
    ("2023-02-10", 0.55),
    ("2023-03-10", 0.58),
]
S1_SCENES = [
    ("2021-02-15", "ascending", 12, 0.040, 0.180),
    ("2021-09-15", "ascending", 12, 0.042, 0.182),
    ("2022-02-15", "ascending", 12, 0.050, 0.190),
    ("2023-02-15", "ascending", 12, 0.060, 0.200),
    ("2022-03-15", "descending", 88, 0.045, 0.185),
]


def _test_config() -> AuditConfig:
    return AuditConfig(
        control_inner_m=30.0,
        control_outer_m=100.0,
        acquisition_margin_m=20.0,
        baseline_years=1,
        canopy_closure_year=2.0,
        min_plot_pixels=20,
        control_k=3,
        control_caliper_std=3.0,
        control_min_pixels=10,
        control_min_matched_plot_fraction=0.2,
        control_min_feature_sd=0.01,
        baseline_min_obs=1,
        baseline_min_scenes=1,
        series_min_valid_pixels=1,
        chirps_climatology_start_year=2019,
        chirps_climatology_end_year=2020,
    )


def _plot_payload() -> dict:
    return {
        "schema_version": "1.0",
        "plot_id": PLOT_ID,
        "name": "Phase 2 synthetic test plot",
        "boundary": {
            "geometry": {"type": "Polygon", "coordinates": [PLOT_POLYGON]}
        },
        "plantation_start_date": "2021-07-01",
        "audit_end_date": "2023-04-30",
        "reported_area_ha": 4.0,
        "synthetic": True,
        "source_note": "Synthetic Phase 2 fixture; no real planting.",
        "expected_verdict": None,
        "metadata": {"purpose": "phase 2 tests"},
    }


def _s2_stack(ndvi_target: float, height: int, width: int) -> np.ndarray:
    blue, green, red, swir1, swir2 = 500, 600, 800, 1800, 900
    nir = int(round(red * (1.0 + ndvi_target) / (1.0 - ndvi_target)))
    bands = [
        np.full((height, width), blue, dtype=np.uint16),
        np.full((height, width), green, dtype=np.uint16),
        np.full((height, width), red, dtype=np.uint16),
        np.full((height, width), nir, dtype=np.uint16),
        np.full((height, width), swir1, dtype=np.uint16),
        np.full((height, width), swir2, dtype=np.uint16),
    ]
    stack = np.stack(bands, axis=0)
    stack[:, :3, :3] = 0  # nodata corner; outside the plot and ring interior
    return stack


def _s1_stack(vh: float, vv: float, height: int, width: int) -> np.ndarray:
    stack = np.empty((2, height, width), dtype=np.float32)
    stack[0] = np.float32(vh)
    stack[1] = np.float32(vv)
    stack[:, :3, :3] = np.float32(-9999.0)
    return stack


def _write_rainfall(path: Path) -> int:
    import csv

    path.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["year", "month", "precip_mm", "n_pixels", "source"])
    count = 0
    for year in range(2019, 2024):
        for month in range(1, 13):
            value = 40.0 + 10.0 * month + (year - 2019)
            writer.writerow([year, month, value, 1, "synthetic"])
            count += 1
    path.write_text(buffer.getvalue(), encoding="utf-8")
    return count


def _build_fixture(root: Path, cfg: AuditConfig) -> dict:
    """Create a minimal but complete Phase 1 cache under ``root``."""
    plot_dir = root / PLOT_ID
    plot_dir.mkdir(parents=True, exist_ok=True)
    plot_json = plot_dir / "plot.json"
    write_json_atomic(plot_json, _plot_payload())

    plot, boundary, paths = resolve_paths(plot_json, cfg, root)
    # resolve_paths does not write; the Phase 1 prepare step normally does.
    from src.audit.boundary import write_boundary_outputs

    write_boundary_outputs(boundary, paths.plot_dir)
    paths.cache_dir.mkdir(parents=True, exist_ok=True)

    grid = build_grid_spec(
        boundary.report.bbox_utm, cfg, epsg=boundary.report.utm_epsg
    )
    write_json_atomic(paths.grid_json, grid.to_dict())

    mask, all_touched, n_pixels = make_plot_mask(
        grid, boundary.geometry_utm, cfg.min_plot_pixels
    )
    write_raster_atomic(
        paths.plot_mask,
        mask.astype(np.uint8),
        grid,
        dtype="uint8",
        nodata=0,
        descriptions=("plot_mask",),
        predictor=1,
    )

    from src.audit.indices import S2_BANDS

    s2_scenes = []
    for day, target in S2_SCENES:
        scene_id = "S2_TEST_%s" % day.replace("-", "")
        filename = "%s.tif" % scene_id
        write_raster_atomic(
            paths.s2_dir / filename,
            _s2_stack(target, grid.height, grid.width),
            grid,
            dtype="uint16",
            nodata=0,
            descriptions=S2_BANDS,
            predictor=1,
        )
        s2_scenes.append(
            {
                "scene_id": scene_id,
                "datetime_utc": "%sT05:07:01Z" % day,
                "platform": "sentinel-2a",
                "mgrs_tile": "43PGQ",
                "cloud_cover_scene": 1.0,
                "processing_baseline": "05.10",
                "offset_dn": 1000,
                "offset_source": "metadata",
                "file": filename,
                "valid_fraction_region": 0.99,
                "valid_fraction_plot": 1.0,
                "skipped": False,
                "skip_reason": None,
            }
        )
    # A skipped scene must never appear in a series row.
    s2_scenes.append(
        {
            "scene_id": "S2_TEST_SKIPPED",
            "datetime_utc": "2021-02-20T05:07:01Z",
            "platform": "sentinel-2a",
            "mgrs_tile": "43PGQ",
            "cloud_cover_scene": 90.0,
            "processing_baseline": "05.10",
            "offset_dn": 1000,
            "offset_source": "metadata",
            "file": None,
            "valid_fraction_region": 0.01,
            "valid_fraction_plot": 0.0,
            "skipped": True,
            "skip_reason": "cloud_cover",
        }
    )
    s2_scenes.sort(key=lambda item: (item["datetime_utc"], item["scene_id"]))
    write_json_atomic(
        paths.s2_index,
        {
            "schema_version": "1.0",
            "grid_ref": "../grid.json",
            "bands": list(S2_BANDS),
            "storage": "uint16 reflectance x 10000, nodata 0",
            "scl_valid_classes": [4, 5, 6],
            "search": {
                "start": "2021-01-01",
                "end": "2023-04-30",
                "cloud_cover_max": 40.0,
                "max_scenes": None,
                "scenes_discovered": len(S2_SCENES) + 1,
                "scenes_after_cloud_filter": len(S2_SCENES) + 1,
                "duplicate_scenes_discarded": 0,
                "unique_scenes_retained": len(S2_SCENES) + 1,
                "discarded_scenes": [],
            },
            "scenes": s2_scenes,
        },
    )

    s1_scenes = []
    for day, orbit_state, relative_orbit, vh, vv in S1_SCENES:
        scene_id = "S1_TEST_%s_%s" % (day.replace("-", ""), relative_orbit)
        filename = "%s.tif" % scene_id
        write_raster_atomic(
            paths.s1_dir / filename,
            _s1_stack(vh, vv, grid.height, grid.width),
            grid,
            dtype="float32",
            nodata=-9999.0,
            descriptions=("vh", "vv"),
            predictor=1,
        )
        s1_scenes.append(
            {
                "scene_id": scene_id,
                "datetime_utc": "%sT06:00:00Z" % day,
                "platform": "sentinel-1a",
                "sat:orbit_state": orbit_state,
                "sat:relative_orbit": relative_orbit,
                "polarizations": ["vh", "vv"],
                "file": filename,
                "valid_fraction": 0.99,
            }
        )
    s1_scenes.sort(key=lambda item: (item["datetime_utc"], item["scene_id"]))
    write_json_atomic(
        paths.s1_index,
        {
            "schema_version": "1.0",
            "grid_ref": "../grid.json",
            "storage": "float32 linear gamma0, nodata -9999",
            "scenes": s1_scenes,
        },
    )

    classes = np.full((grid.height, grid.width), 2, dtype=np.uint8)
    classes[:, : grid.width // 3] = 0  # water
    classes[:, (2 * grid.width) // 3 :] = 1  # built-up
    write_raster_atomic(
        paths.worldcover_raster,
        classes,
        grid,
        dtype="uint8",
        nodata=255,
        descriptions=("worldcover_class",),
        predictor=1,
    )

    rain_rows = _write_rainfall(paths.chirps_csv)
    window_start, window_end = acquisition_window(
        plot.plantation_start_date,
        plot.audit_end_date,
        cfg.baseline_years,
        cfg.seasonal_window,
    )
    manifest = {
        "schema_version": "1.0",
        "plot_id": PLOT_ID,
        "cache_key": paths.cache_key,
        "created_utc": "2026-01-01T00:00:00Z",
        "code_commit": "0" * 40,
        "code_dirty": False,
        "config_hash": config_hash(cfg),
        "acquisition_fingerprint": acquisition_fingerprint(cfg),
        "boundary_sha256": boundary.report.boundary_sha256,
        "window": {
            "start": window_start.isoformat(),
            "end": window_end.isoformat(),
        },
        "grid": grid.to_dict(),
        "max_scenes": None,
        "plot_mask": {"all_touched": bool(all_touched), "n_pixels": int(n_pixels)},
        "sources": {
            "sentinel2": {
                "status": "ok",
                "error": None,
                "n_items": len(S2_SCENES) + 1,
                "dir": str(paths.s2_dir),
                "details": {"written_scenes": len(S2_SCENES)},
            },
            "worldcover": {
                "status": "ok",
                "error": None,
                "n_items": 1,
                "dir": str(paths.worldcover_dir),
                "details": {},
            },
            "sentinel1": {
                "status": "ok",
                "error": None,
                "n_items": len(S1_SCENES),
                "dir": str(paths.s1_dir),
                "details": {},
            },
            "chirps": {
                "status": "ok",
                "error": None,
                "n_items": rain_rows,
                "dir": str(paths.rainfall_dir),
                "details": {},
            },
            "hansen": {
                "status": "skipped",
                "error": None,
                "n_items": 0,
                "dir": None,
                "details": {},
            },
        },
        "warnings": [],
    }
    write_json_atomic(paths.manifest, manifest)

    return {
        "root": root,
        "plot": plot,
        "boundary": boundary,
        "paths": paths,
        "grid": grid,
        "plot_json": plot_json,
        "manifest": manifest,
        "n_s2_scenes": len(S2_SCENES),
        "n_s1_scenes": len(S1_SCENES),
        "n_rain_rows": rain_rows,
    }


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _capture(function, *args, **kwargs):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        result = function(*args, **kwargs)
    return result, stdout.getvalue(), stderr.getvalue()


@unittest.skipUnless(HAS_GEOMETRY, GEOMETRY_SKIP)
class Phase2AnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._template_dir = tempfile.mkdtemp(prefix="gs2_template_")
        cls.cfg = _test_config()
        cls.template = _build_fixture(Path(cls._template_dir), cls.cfg)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._template_dir, ignore_errors=True)

    def setUp(self):
        self._temp_dir = tempfile.mkdtemp(prefix="gs2_")
        self.root = Path(self._temp_dir)
        shutil.copytree(Path(self._template_dir), self.root, dirs_exist_ok=True)
        self.plot_json = self.root / PLOT_ID / "plot.json"
        self.paths = PlotPaths(self.root, PLOT_ID, self.template["paths"].cache_key)
        self.plot = PlotInput.from_file(self.plot_json)
        self.grid = self.template["grid"]
        self.config_json = self.root / "phase2_config.json"
        write_json_atomic(self.config_json, self.cfg.to_dict())

    def tearDown(self):
        shutil.rmtree(self._temp_dir, ignore_errors=True)

    # ------------------------------------------------------------------
    # Config / fingerprint guarantees
    # ------------------------------------------------------------------

    def test_default_fingerprints_and_cache_key_unchanged(self):
        cfg = AuditConfig()
        self.assertEqual(acquisition_fingerprint(cfg), START_ACQUISITION_FP)
        with tempfile.TemporaryDirectory(prefix="gs2_fp_") as temporary:
            _, _, paths = resolve_paths("plots/_example/plot.json", cfg, temporary)
        self.assertEqual(paths.cache_key, START_CACHE_KEY)

    def test_analysis_fingerprint_ignores_acquisition_and_changes_analysis(self):
        cfg = AuditConfig()
        changed = AuditConfig(control_k=9)
        self.assertEqual(
            acquisition_fingerprint(cfg), acquisition_fingerprint(changed)
        )
        self.assertNotEqual(
            analysis_fingerprint(cfg), analysis_fingerprint(changed)
        )
        cache_key = "f" * 64
        self.assertEqual(
            analysis_key(cache_key, cfg), analysis_key(cache_key, AuditConfig())
        )
        self.assertNotEqual(analysis_key(cache_key, cfg), analysis_key(cache_key, changed))
        self.assertEqual(len(analysis_key(cache_key, cfg)), 16)

    # ------------------------------------------------------------------
    # Index and region helpers
    # ------------------------------------------------------------------

    def test_spectral_indices_and_s1_db(self):
        nir = np.array([[3000.0, 0.0], [np.nan, 1000.0]])
        red = np.array([[1000.0, 1000.0], [500.0, 1000.0]])
        values = ndvi(nir, red)
        self.assertAlmostEqual(values[0, 0], 0.5)
        self.assertTrue(np.isnan(values[0, 1]))  # invalid zero band
        self.assertTrue(np.isnan(values[1, 0]))  # non-finite
        self.assertAlmostEqual(values[1, 1], 0.0)

        bsi_values = bsi(
            np.array([[2000.0]]),
            np.array([[1000.0]]),
            np.array([[3000.0]]),
            np.array([[500.0]]),
        )
        self.assertAlmostEqual(bsi_values[0, 0], (3000.0 - 3500.0) / 6500.0)
        ndbi_values = ndbi(np.array([[2000.0]]), np.array([[1000.0]]))
        self.assertAlmostEqual(ndbi_values[0, 0], 1.0 / 3.0)

        db = s1_to_db(np.array([1.0, 0.1, 0.0, -9999.0, np.nan]))
        self.assertAlmostEqual(db[0], 0.0)
        self.assertAlmostEqual(db[1], -10.0)
        self.assertTrue(np.isnan(db[2]))
        self.assertTrue(np.isnan(db[3]))
        self.assertTrue(np.isnan(db[4]))
        self.assertAlmostEqual(float(s1_to_db(np.asarray(0.1))), -10.0)

    def test_scene_readers_use_band_descriptions(self):
        s2_path = self.paths.s2_dir / ("S2_TEST_%s.tif" % S2_SCENES[0][0].replace("-", ""))
        scene = read_s2_scene(s2_path)
        for band in ("B02", "B03", "B04", "B08", "B11", "B12"):
            self.assertIn(band, scene)
        self.assertEqual(int(scene["B02"][0, 0]), 0)
        self.assertFalse(bool(scene["valid"][0, 0]))
        self.assertTrue(bool(scene["valid"][-1, -1]))

        s1_path = self.paths.s1_dir / (
            "S1_TEST_%s_12.tif" % S1_SCENES[0][0].replace("-", "")
        )
        s1 = read_s1_scene(s1_path)
        self.assertFalse(bool(s1["valid"][0, 0]))
        self.assertTrue(bool(s1["valid"][-1, -1]))

    def test_regions_plot_ring_and_exclusions(self):
        regions = build_regions(self.paths, self.cfg)
        self.assertGreater(regions.n_plot_pixels, 0)
        self.assertGreater(regions.n_ring_pixels, 0)
        self.assertFalse(bool(np.any(regions.plot_mask & regions.ring_mask)))
        counts = regions.exclusion_counts()
        self.assertGreater(counts["water"], 0)
        self.assertGreater(counts["built_up"], 0)

        # A translated copy of the boundary inside the ring becomes an
        # "other plot" exclusion.
        from shapely.affinity import translate

        other = translate(
            self.template["boundary"].geometry_utm,
            xoff=float(self.cfg.control_inner_m) + 20.0,
        )
        regions2 = build_regions(self.paths, self.cfg, exclude_geometries=[other])
        self.assertGreater(regions2.exclusion_counts()["other_plot"], 0)

    # ------------------------------------------------------------------
    # Baseline and control
    # ------------------------------------------------------------------

    def test_scene_season_helpers(self):
        self.assertEqual(scene_date("2021-02-10T05:07:01Z"), "2021-02-10")
        self.assertEqual(scene_date("not-a-date"), "")
        scenes = [
            {"scene_id": "b", "datetime_utc": "2021-02-10T00:00:00Z"},
            {"scene_id": "a", "datetime_utc": "2021-03-10T00:00:00Z"},
            {"scene_id": "skipped", "datetime_utc": "2021-02-15T00:00:00Z", "skipped": True},
        ]
        selected = scenes_in_season(scenes, "2021-01-01", "2021-04-30")
        self.assertEqual([scene["scene_id"] for scene in selected], ["b", "a"])

    def test_baseline_features_and_summary(self):
        out_dir = self.root / PLOT_ID / "analysis" / "baseline_test"
        result = build_baseline(
            self.paths,
            self.cfg,
            plot_input=self.plot,
            out_dir=out_dir,
            write=True,
        )
        summary = result["summary"]
        self.assertEqual(summary["n_scenes"], 2)
        self.assertEqual(summary["reliability"], "ok")
        self.assertGreater(summary["valid_plot_pixels"], 0)
        self.assertIsNotNone(summary["ndvi_mean"])
        self.assertAlmostEqual(summary["ndvi_mean"], 0.31, places=2)
        self.assertTrue((out_dir / "baseline" / "baseline_features.tif").is_file())
        self.assertTrue((out_dir / "baseline" / "baseline_summary.json").is_file())
        features = read_baseline_features(out_dir / "baseline" / "baseline_features.tif")
        self.assertEqual(features["ndvi"].shape, (self.grid.height, self.grid.width))
        self.assertGreater(int(np.count_nonzero(features["valid"])), 0)

        thin = AuditConfig(**{
            **self.cfg.to_dict(),
            "baseline_min_scenes": 99,
        })
        thin_result = build_baseline(
            self.paths,
            thin,
            plot_input=self.plot,
            out_dir=self.root / PLOT_ID / "analysis" / "baseline_thin",
        )
        self.assertEqual(thin_result["summary"]["reliability"], "thin")

    def test_control_is_deterministic_and_matched(self):
        out_dir = self.root / PLOT_ID / "analysis" / "control_test"
        baseline = build_baseline(
            self.paths, self.cfg, plot_input=self.plot, out_dir=out_dir
        )
        regions = build_regions(self.paths, self.cfg)
        report = select_control(
            self.paths,
            self.cfg,
            plot_input=self.plot,
            regions=regions,
            baseline_features=baseline["features"],
            out_dir=out_dir,
            write=True,
        )
        self.assertEqual(report["method"], "knn_baseline_matched")
        self.assertGreater(report["n_selected"], 0)
        self.assertIn("_selected_mask", report)
        self.assertEqual(
            int(np.count_nonzero(report["_selected_mask"])), report["n_selected"]
        )
        self.assertTrue((out_dir / "control" / "control_pixels.tif").is_file())
        self.assertTrue((out_dir / "control" / "control.geojson").is_file())
        self.assertTrue((out_dir / "control" / "control_report.json").is_file())

        report_no_write = select_control(
            self.paths,
            self.cfg,
            plot_input=self.plot,
            regions=regions,
            baseline_features=baseline["features"],
            out_dir=out_dir,
            write=False,
        )
        self.assertNotIn("_selected_mask", report_no_write)

    def test_match_candidates_breaks_ties_by_index(self):
        cfg = AuditConfig(
            control_k=1,
            control_caliper_std=10.0,
            control_min_feature_sd=0.01,
        )
        selected, matched = match_candidates(
            np.array([0.5]),
            np.array([0.5]),
            np.array([0.5, 0.5, 0.5]),
            np.array([0.5, 0.5, 0.5]),
            np.array([5, 3, 4]),
            cfg,
        )
        self.assertEqual(matched, 1)
        self.assertEqual(np.flatnonzero(selected).tolist(), [1])

    # ------------------------------------------------------------------
    # Series, composites and annual summary
    # ------------------------------------------------------------------

    def _masks(self):
        regions = build_regions(self.paths, self.cfg)
        out_dir = self.root / PLOT_ID / "analysis" / "masks"
        baseline = build_baseline(
            self.paths, self.cfg, plot_input=self.plot, out_dir=out_dir
        )
        control = select_control(
            self.paths,
            self.cfg,
            plot_input=self.plot,
            regions=regions,
            baseline_features=baseline["features"],
            out_dir=out_dir,
            write=True,
        )
        return regions.plot_mask, control["_selected_mask"]

    def test_s2_series_rows(self):
        plot_mask, control_mask = self._masks()
        rows = build_s2_series(
            self.paths,
            self.cfg,
            plot_mask=plot_mask,
            control_mask=control_mask,
            plot_id=PLOT_ID,
        )
        self.assertEqual(len(rows), 2 * self.template["n_s2_scenes"])
        keys = [
            (str(row["datetime_utc"]), str(row["scene_id"]), str(row["region"]))
            for row in rows
        ]
        self.assertEqual(keys, sorted(keys))
        self.assertNotIn("S2_TEST_SKIPPED", {row["scene_id"] for row in rows})
        self.assertTrue(all(set(SERIES_COLUMNS) <= set(row) for row in rows))

        first_plot = next(
            row for row in rows
            if row["region"] == "plot" and row["date"] == S2_SCENES[0][0]
        )
        self.assertAlmostEqual(first_plot["ndvi_mean"], S2_SCENES[0][1], places=2)
        self.assertGreater(first_plot["n_valid_pixels"], 0)
        self.assertEqual(first_plot["n_region_pixels"], int(np.count_nonzero(plot_mask)))

    def test_s2_series_allows_empty_optional_statistics(self):
        plot_mask, _ = self._masks()
        empty_control = np.zeros_like(plot_mask)
        rows = build_s2_series(
            self.paths,
            self.cfg,
            plot_mask=plot_mask,
            control_mask=empty_control,
            plot_id=PLOT_ID,
        )
        control_rows = [row for row in rows if row["region"] == "control"]
        self.assertTrue(control_rows)
        self.assertTrue(all(row["n_valid_pixels"] == 0 for row in control_rows))
        self.assertTrue(all(row["ndvi_mean"] is None for row in control_rows))
        self.assertEqual(validate_series_rows(format_s2_rows(rows)), [])

        broken = format_s2_rows(rows)
        broken[0]["valid_fraction"] = ""
        self.assertTrue(validate_series_rows(broken))

    def test_s1_series_rows(self):
        plot_mask, control_mask = self._masks()
        rows = build_s1_series(
            self.paths,
            self.cfg,
            plot_mask=plot_mask,
            control_mask=control_mask,
            plot_id=PLOT_ID,
        )
        self.assertEqual(len(rows), 2 * self.template["n_s1_scenes"])
        self.assertTrue(all(set(S1_SERIES_COLUMNS) <= set(row) for row in rows))
        plot_rows = [row for row in rows if row["region"] == "plot"]
        self.assertTrue(plot_rows)
        expected_db = 10.0 * math.log10(S1_SCENES[0][3])
        self.assertAlmostEqual(plot_rows[0]["vh_mean_db"], expected_db, places=3)
        self.assertEqual(
            {row["orbit_state"] for row in plot_rows}, {"ascending", "descending"}
        )

    def test_median_composite_indices(self):
        band_stack = np.array(
            [
                [
                    [[1.0, 2.0], [3.0, 4.0]],
                    [[1.0, 1.0], [1.0, 1.0]],
                    [[1.0, 1.0], [1.0, 1.0]],
                    [[2.0, 4.0], [6.0, 8.0]],
                    [[1.0, 1.0], [1.0, 1.0]],
                    [[1.0, 1.0], [1.0, 1.0]],
                ],
                [
                    [[3.0, 4.0], [5.0, 6.0]],
                    [[1.0, 1.0], [1.0, 1.0]],
                    [[1.0, 1.0], [1.0, 1.0]],
                    [[6.0, 8.0], [10.0, 12.0]],
                    [[1.0, 1.0], [1.0, 1.0]],
                    [[1.0, 1.0], [1.0, 1.0]],
                ],
            ],
            dtype=np.float64,
        )
        valid_stack = np.ones((2, 2, 2), dtype=bool)
        composite = median_composite_indices(band_stack, valid_stack, block_rows=1)
        self.assertTrue(np.allclose(composite["n_obs"], 2.0))
        self.assertAlmostEqual(float(composite["ndvi"][0, 0]), (4.0 - 1.0) / (4.0 + 1.0))
        self.assertTrue(np.all(np.isfinite(composite["bsi"])))

    def test_composites_and_annual_summary(self):
        out_dir = self.root / PLOT_ID / "analysis" / "composites_test"
        composites = build_composites(
            self.paths, self.cfg, self.plot, out_dir=out_dir
        )
        years = {item["year"] for item in composites if item.get("file")}
        self.assertEqual(years, {2021, 2022, 2023})
        for item in composites:
            if item.get("file"):
                path = Path(item["file"])
                self.assertTrue(path.is_file())
                from src.audit.timeseries import _read_composite

                data = _read_composite(path)
                self.assertEqual(data["ndvi"].shape, (self.grid.height, self.grid.width))
                self.assertGreater(float(np.nanmax(data["n_obs"])), 0.0)

        plot_mask, control_mask = self._masks()
        rainfall = read_rainfall(self.paths)
        self.assertTrue(rainfall)
        season = next(item for item in composites if item.get("file"))
        rain = rainfall_for_season(rainfall, self.cfg, season)
        self.assertIsNotNone(rain["window_mm"])
        self.assertIsNotNone(rain["window_anom_pct"])
        self.assertIsNotNone(rain["prev_monsoon_mm"])

        seasons, rows = build_annual_summary(
            self.paths,
            self.cfg,
            composites,
            plot_mask=plot_mask,
            control_mask=control_mask,
            out_dir=out_dir,
        )
        self.assertEqual(len(seasons), 3)
        self.assertEqual(len(rows), 6)
        baseline = next(item for item in seasons if item["is_baseline"])
        self.assertIsNotNone(baseline["plot"]["ndvi_mean"])
        self.assertIsNotNone(baseline["control"]["ndvi_mean"])
        write_annual_summary(out_dir / "series" / "annual_summary.csv", rows)
        text = (out_dir / "series" / "annual_summary.csv").read_text(encoding="utf-8")
        self.assertEqual(text.splitlines()[0], ",".join(ANNUAL_SUMMARY_COLUMNS))

    def test_composite_from_scene_paths(self):
        paths = [
            self.paths.s2_dir / ("S2_TEST_%s.tif" % day.replace("-", ""))
            for day, _ in S2_SCENES[:2]
        ]
        data = composite_from_scene_paths(paths, self.grid, block_rows=16)
        self.assertEqual(data["ndvi"].shape, (self.grid.height, self.grid.width))
        self.assertTrue(np.isfinite(data["ndvi"]).any())

    # ------------------------------------------------------------------
    # Chart
    # ------------------------------------------------------------------

    def test_trajectory_chart(self):
        from src.audit.charts import render_trajectory_chart

        plot_mask, control_mask = self._masks()
        s2_rows = build_s2_series(
            self.paths, self.cfg, plot_mask=plot_mask, control_mask=control_mask
        )
        s1_rows = build_s1_series(
            self.paths, self.cfg, plot_mask=plot_mask, control_mask=control_mask
        )
        out_dir = self.root / PLOT_ID / "analysis" / "chart_test"
        composites = build_composites(self.paths, self.cfg, self.plot, out_dir=out_dir)
        seasons, _ = build_annual_summary(
            self.paths,
            self.cfg,
            composites,
            plot_mask=plot_mask,
            control_mask=control_mask,
            out_dir=out_dir,
        )
        target = out_dir / "charts" / "trajectory.png"
        warnings = render_trajectory_chart(
            target,
            s2_rows=s2_rows,
            s1_rows=s1_rows,
            seasons=seasons,
            control_report={"method": "test", "quality": "good"},
            plantation_start_date=self.plot.plantation_start_date,
            rainfall=read_rainfall(self.paths),
            study_window=self.template["manifest"]["window"],
        )
        if target.is_file():
            self.assertEqual(warnings, [])
            self.assertGreater(target.stat().st_size, 1000)
        else:
            # Some Windows numpy/matplotlib builds abort inside a C call. The
            # contract is that this degrades to a recorded warning.
            self.assertTrue(
                any(warning.startswith("CHART_FAILED") for warning in warnings),
                warnings,
            )

    # ------------------------------------------------------------------
    # Run orchestration, manifest and inspection
    # ------------------------------------------------------------------

    def test_full_run_outputs_and_manifest(self):
        result = run_analysis(self.plot_json, self.cfg, out_root=self.root)
        self.assertEqual(result["status"], "complete")
        analysis_dir = Path(result["analysis_dir"])
        self.assertTrue((analysis_dir / ANALYSIS_MANIFEST).is_file())
        self.assertEqual(verify_analysis_manifest(analysis_dir), [])

        expected = [
            "baseline/baseline_features.tif",
            "baseline/baseline_summary.json",
            "control/control_pixels.tif",
            "control/control.geojson",
            "control/control_report.json",
            "series/s2_series.csv",
            "series/s1_series.csv",
            "series/annual_summary.csv",
            "composites/season_2021.tif",
            "composites/season_2022.tif",
            "composites/season_2023.tif",
        ]
        for relative in expected:
            self.assertTrue((analysis_dir / relative).is_file(), relative)
        chart_path = analysis_dir / "charts" / "trajectory.png"
        if not chart_path.is_file():
            self.assertTrue(
                any(
                    str(warning).startswith("CHART_FAILED")
                    for warning in result["warnings"]
                ),
                result["warnings"],
            )

        manifest = _load_json(analysis_dir / ANALYSIS_MANIFEST)
        self.assertEqual(manifest["cache_key"], self.paths.cache_key)
        self.assertEqual(manifest["analysis_fingerprint"], analysis_fingerprint(self.cfg))
        self.assertEqual(manifest["analysis_key"], analysis_key(self.paths.cache_key, self.cfg))
        self.assertEqual(manifest["counts"]["rows"]["s2_series"], 2 * self.template["n_s2_scenes"])

        audit_result = _load_json(self.root / PLOT_ID / "audit_result.json")
        self.assertEqual(audit_result["run"]["phase_completed"], 2)
        self.assertEqual(audit_result["data"]["cache_key"], self.paths.cache_key)
        self.assertEqual(len(audit_result["data"]["scene_ids"]), self.template["n_s2_scenes"])
        self.assertEqual(len(audit_result["trajectory"]["seasons"]), 3)
        self.assertEqual(audit_result["control"]["method"], "knn_baseline_matched")

        # A second run without --overwrite must not rewrite anything.
        second = run_analysis(self.plot_json, self.cfg, out_root=self.root)
        self.assertEqual(second["status"], "up_to_date")

    def test_dry_run_writes_nothing(self):
        result = run_analysis(
            self.plot_json, self.cfg, out_root=self.root, dry_run=True
        )
        self.assertEqual(result["status"], "dry_run")
        self.assertFalse((self.root / PLOT_ID / "analysis").exists())

    def test_inspect_succeeds_and_detects_tampering(self):
        run_analysis(self.plot_json, self.cfg, out_root=self.root)
        analysis_dir = next((self.root / PLOT_ID / "analysis").iterdir())
        code, stdout, _ = _capture(inspect_analysis, self.root / PLOT_ID)
        self.assertEqual(code, 0)
        self.assertIn("consistent", stdout)

        csv_path = analysis_dir / "series" / "s2_series.csv"
        with csv_path.open("a", encoding="utf-8") as handle:
            handle.write("tampered,row\n")
        self.assertTrue(verify_analysis_manifest(analysis_dir))
        code, _, stderr = _capture(inspect_analysis, self.root / PLOT_ID)
        self.assertEqual(code, 1)
        self.assertIn("hash mismatch", stderr)

        fixed = run_analysis(
            self.plot_json, self.cfg, out_root=self.root, overwrite=True
        )
        self.assertEqual(fixed["status"], "complete")
        self.assertEqual(verify_analysis_manifest(analysis_dir), [])

    def test_inspect_without_analysis_returns_two(self):
        code, _, stderr = _capture(inspect_analysis, self.root / PLOT_ID)
        self.assertEqual(code, 2)
        self.assertIn("no complete analysis manifest", stderr)

    def test_cli_dry_run_and_full_run(self):
        code, stdout, _ = _capture(
            build_series_main,
            [
                "--plot",
                str(self.plot_json),
                "--config",
                str(self.config_json),
                "--out-root",
                str(self.root),
                "--dry-run",
            ],
        )
        self.assertEqual(code, 0)
        self.assertIn("dry run", stdout)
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
            ],
        )
        self.assertEqual(code, 0)
        self.assertIn("Analysis complete", stdout)

        code, stdout, _ = _capture(
            build_series_main,
            [
                "--plot",
                str(self.plot_json),
                "--config",
                str(self.config_json),
                "--out-root",
                str(self.root),
            ],
        )
        self.assertEqual(code, 0)
        self.assertIn("up to date", stdout)

    def test_cli_missing_cache_manifest_exits_two(self):
        (self.paths.cache_dir / "acquisition_manifest.json").unlink()
        code, _, stderr = _capture(
            build_series_main,
            [
                "--plot",
                str(self.plot_json),
                "--config",
                str(self.config_json),
                "--out-root",
                str(self.root),
                "--dry-run",
            ],
        )
        self.assertEqual(code, 2)
        self.assertIn("Error:", stderr)

    def test_degraded_sources_are_nonfatal(self):
        manifest = _load_json(self.paths.manifest)
        manifest["sources"]["sentinel1"]["status"] = "failed"
        manifest["sources"]["sentinel1"]["error"] = "synthetic failure"
        write_json_atomic(self.paths.manifest, manifest)

        result = run_analysis(self.plot_json, self.cfg, out_root=self.root)
        self.assertEqual(result["status"], "complete")
        analysis_dir = Path(result["analysis_dir"])
        self.assertFalse((analysis_dir / "series" / "s1_series.csv").exists())
        combined = "\n".join(result["warnings"])
        self.assertIn("Sentinel-1 series skipped", combined)
        self.assertIn("hansen", combined)

    def test_run_analysis_requires_sentinel2_ok(self):
        manifest = _load_json(self.paths.manifest)
        manifest["sources"]["sentinel2"]["status"] = "failed"
        write_json_atomic(self.paths.manifest, manifest)
        with self.assertRaises(AnalysisError):
            run_analysis(self.plot_json, self.cfg, out_root=self.root)


@unittest.skipUnless(HAS_GEOMETRY, GEOMETRY_SKIP)
class ChirpsMonthsTests(unittest.TestCase):
    def test_prior_year_months_are_included(self):
        cfg = AuditConfig(
            chirps_climatology_start_year=2011,
            chirps_climatology_end_year=2012,
        )
        months = chirps_months_needed(
            (date(2021, 1, 15), date(2021, 3, 20)), cfg
        )
        self.assertIn((2020, 1), months)
        self.assertIn((2020, 12), months)
        self.assertEqual(len([m for m in months if m[0] == 2020]), 12)
        self.assertEqual(
            months[-3:], [(2021, 1), (2021, 2), (2021, 3)]
        )


if __name__ == "__main__":
    unittest.main()
