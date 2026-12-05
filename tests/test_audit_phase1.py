"""Offline Phase 1 tests for the GeoSpectra audit engine.

Run with:
    python -m unittest tests.test_audit_phase1 -v

No network access is used. Heavy acquisition libraries are never imported by
the tests; the Sentinel-2 path is driven with a fake catalog and fake loader.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import math
import shutil
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest import mock

import numpy as np
import rasterio
from rasterio.transform import from_origin

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit import acquisition as acquisition_module  # noqa: E402
from src.audit.acquisition import prepare_plot  # noqa: E402
from src.audit.boundary import (  # noqa: E402
    BoundaryError,
    boundary_sha256,
    ingest_boundary,
    load_boundary,
    write_boundary_outputs,
)
from src.audit.cache import (  # noqa: E402
    PlotPaths,
    build_grid_spec,
    compute_cache_key,
    is_complete,
    make_plot_mask,
    write_atomic,
    write_raster_atomic,
)
from src.audit.config import (  # noqa: E402
    AuditConfig,
    ConfigError,
    acquisition_fingerprint,
    config_hash,
    load_config,
)
from src.audit.schemas import (  # noqa: E402
    SERIES_COLUMNS,
    GridSpec,
    PlotInput,
    SchemaError,
    new_audit_result_skeleton,
    validate_acquisition_manifest,
    validate_audit_result,
    validate_boundary_report,
    validate_grid_spec,
    validate_plot_input_dict,
    validate_s2_index,
    validate_series_rows,
)
from src.audit.seasons import (  # noqa: E402
    SeasonError,
    acquisition_window,
    audit_seasons,
    baseline_seasons,
    trajectory_phase,
)
from src.audit.sources.chirps import (  # noqa: E402
    chirps_months_needed,
    fetch_chirps_monthly,
    run_chirps,
)
from src.audit.sources.hansen import hansen_tile_names  # noqa: E402
from src.audit.sources.sentinel2 import run_sentinel2  # noqa: E402

try:
    import geopandas as gpd  # noqa: F401
    from shapely.geometry import MultiPolygon, Point, Polygon, mapping  # noqa: F401

    HAS_GEOPANDAS = True
except Exception:
    HAS_GEOPANDAS = False

try:
    import pyproj  # noqa: F401
    from shapely.geometry import MultiPolygon, Point, Polygon, mapping  # noqa: F401
    from shapely.ops import transform as shapely_transform  # noqa: F401

    HAS_SHAPELY_PYPROJ = True
except Exception:
    HAS_SHAPELY_PYPROJ = False

GEOMETRY_SKIP = "shapely and pyproj are required for boundary tests"
SHAPEFILE_SKIP = "geopandas/pyogrio are required for shapefile tests"


def _copy_plot_payload():
    return {
        "schema_version": "1.0",
        "plot_id": "kolar_demo_01",
        "name": "Kolar demonstration plot",
        "boundary": {
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [77.60, 12.85],
                        [77.602, 12.85],
                        [77.602, 12.852],
                        [77.60, 12.852],
                        [77.60, 12.85],
                    ]
                ],
            }
        },
        "plantation_start_date": "2021-07-15",
        "audit_end_date": "2025-04-30",
        "reported_area_ha": 4.2,
        "synthetic": False,
        "source_note": "Revenue record and field GPS survey",
        "expected_verdict": None,
        "metadata": {"district": "Kolar"},
    }


def _square_utm(lon=77.60, lat=12.85, side_m=200.0):
    from pyproj import Transformer
    from shapely.geometry import Polygon
    from shapely.ops import transform

    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32643", always_xy=True)
    to_ll = Transformer.from_crs("EPSG:32643", "EPSG:4326", always_xy=True)
    cx, cy = to_utm.transform(lon, lat)
    half = side_m / 2.0
    square = Polygon(
        [
            (cx - half, cy - half),
            (cx + half, cy - half),
            (cx + half, cy + half),
            (cx - half, cy + half),
        ]
    )
    return transform(to_ll.transform, square)


def _grid() -> GridSpec:
    return GridSpec(
        epsg=32643,
        transform=(10.0, 0.0, 780000.0, 0.0, -10.0, 1420000.0),
        width=8,
        height=8,
        resolution_m=10.0,
        bounds_utm=(780000.0, 1419920.0, 780080.0, 1420000.0),
    )


class ConfigTests(unittest.TestCase):
    def test_defaults(self):
        cfg = AuditConfig()
        self.assertEqual(cfg.resolution_m, 10.0)
        self.assertEqual(cfg.bands, ("B02", "B03", "B04", "B08", "B11", "B12"))
        self.assertEqual(cfg.seasonal_window, {"start_md": "01-01", "end_md": "04-30"})
        self.assertEqual(cfg.max_workers, 4)

    def test_json_override(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cfg.json"
            path.write_text(json.dumps({"scene_cloud_cover_max": 20, "bands": ["B02"]}), encoding="utf-8")
            cfg = load_config(path)
        self.assertEqual(cfg.scene_cloud_cover_max, 20.0)
        self.assertEqual(cfg.bands, ("B02",))

    def test_unknown_key_is_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cfg.json"
            path.write_text(json.dumps({"not_a_field": 1}), encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "Unknown config key"):
                load_config(path)

    def test_fingerprint_ignores_analysis_only_change(self):
        cfg = AuditConfig()
        changed = replace(cfg, canopy_closure_year=7.0, area_discrepancy_warn_pct=25.0)
        self.assertEqual(acquisition_fingerprint(cfg), acquisition_fingerprint(changed))
        self.assertNotEqual(config_hash(cfg), config_hash(changed))

    def test_fingerprint_changes_with_acquisition_fields(self):
        cfg = AuditConfig()
        self.assertNotEqual(
            acquisition_fingerprint(cfg),
            acquisition_fingerprint(replace(cfg, bands=("B02", "B03"))),
        )
        self.assertNotEqual(
            acquisition_fingerprint(cfg),
            acquisition_fingerprint(replace(cfg, scene_cloud_cover_max=10.0)),
        )

    def test_year_wrapping_window_rejected(self):
        with self.assertRaisesRegex(ConfigError, "start_md"):
            AuditConfig(seasonal_window={"start_md": "11-01", "end_md": "02-28"})


class PlotInputTests(unittest.TestCase):
    def _validate(self, payload):
        PlotInput.from_dict(payload)

    def test_valid_example_passes(self):
        plot = PlotInput.from_dict(_copy_plot_payload())
        self.assertEqual(plot.plot_id, "kolar_demo_01")
        self.assertEqual(plot.plantation_start_date, date(2021, 7, 15))
        self.assertEqual(plot.boundary_geometry["type"], "Polygon")

    def test_bad_plot_id(self):
        payload = _copy_plot_payload()
        payload["plot_id"] = "Bad ID"
        with self.assertRaisesRegex(SchemaError, "plot_id"):
            self._validate(payload)

    def test_both_boundary_forms(self):
        payload = _copy_plot_payload()
        payload["boundary"]["path"] = "boundary.geojson"
        with self.assertRaisesRegex(SchemaError, "exactly one"):
            self._validate(payload)

    def test_neither_boundary_form(self):
        payload = _copy_plot_payload()
        payload["boundary"] = {}
        with self.assertRaisesRegex(SchemaError, "exactly one"):
            self._validate(payload)

    def test_bad_dates(self):
        payload = _copy_plot_payload()
        payload["plantation_start_date"] = "2021-2-1"
        with self.assertRaisesRegex(SchemaError, "ISO date"):
            self._validate(payload)

    def test_start_not_before_end(self):
        payload = _copy_plot_payload()
        payload["audit_end_date"] = payload["plantation_start_date"]
        with self.assertRaisesRegex(SchemaError, "strictly before"):
            self._validate(payload)

    def test_negative_reported_area(self):
        payload = _copy_plot_payload()
        payload["reported_area_ha"] = -1
        with self.assertRaisesRegex(SchemaError, "reported_area_ha"):
            self._validate(payload)

    def test_unknown_top_level_key(self):
        payload = _copy_plot_payload()
        payload["free_text"] = "not allowed"
        with self.assertRaisesRegex(SchemaError, "Unknown top-level key"):
            self._validate(payload)

    def test_bad_expected_verdict(self):
        payload = _copy_plot_payload()
        payload["expected_verdict"] = "great"
        with self.assertRaisesRegex(SchemaError, "expected_verdict"):
            self._validate(payload)

    def test_non_synthetic_empty_source_note_warns(self):
        payload = _copy_plot_payload()
        payload["source_note"] = ""
        plot = PlotInput.from_dict(payload)
        self.assertTrue(any("source_note" in warning for warning in plot.warnings))


@unittest.skipUnless(HAS_SHAPELY_PYPROJ, GEOMETRY_SKIP)
class BoundaryTests(unittest.TestCase):
    def test_valid_square(self):
        result = ingest_boundary(_square_utm(), plot_id="square_plot")
        self.assertFalse(result.report.geometry_was_invalid)
        self.assertAlmostEqual(result.report.area_ha, 4.0, delta=0.04)
        self.assertEqual(result.report.utm_epsg, 32643)

    def test_bowtie_is_repaired_and_flagged(self):
        from shapely.geometry import Polygon

        square = _square_utm()
        x0, y0, x1, y1 = square.bounds
        bowtie = Polygon([(x0, y0), (x1, y1), (x1, y0), (x0, y1)])
        result = ingest_boundary(bowtie, plot_id="bowtie_plot")
        self.assertTrue(result.report.geometry_was_invalid)
        self.assertTrue(result.report.repairs_applied)
        self.assertGreater(result.report.area_ha, 0)

    def test_polygon_with_hole(self):
        from shapely.geometry import Polygon

        outer = _square_utm()
        minx, miny, maxx, maxy = outer.bounds
        cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
        hole = Polygon(
            [
                (cx - 0.0002, cy - 0.0002),
                (cx + 0.0002, cy - 0.0002),
                (cx + 0.0002, cy + 0.0002),
                (cx - 0.0002, cy + 0.0002),
            ]
        )
        result = ingest_boundary(Polygon(outer.exterior.coords, [hole.exterior.coords]), plot_id="hole_plot")
        self.assertGreater(result.report.area_ha, 0)
        self.assertEqual(result.report.n_parts, 1)

    def test_multipolygon_two_parts(self):
        from shapely.geometry import MultiPolygon, Polygon

        first = _square_utm(side_m=100)
        second = _square_utm(side_m=100)
        minx, miny, maxx, maxy = second.bounds
        shifted = Polygon([(x + 0.002, y) for x, y in second.exterior.coords])
        result = ingest_boundary(MultiPolygon([first, shifted]), plot_id="multi_plot")
        self.assertEqual(result.report.n_parts, 2)
        self.assertAlmostEqual(result.report.area_ha, 2.0, delta=0.05)

    def test_z_coordinates_dropped(self):
        from shapely.geometry import Polygon

        square = _square_utm()
        zsquare = Polygon([(x, y, 12.0) for x, y in square.exterior.coords])
        result = ingest_boundary(zsquare, plot_id="z_plot")
        self.assertFalse(result.geometry_wgs84.has_z)

    def test_geojson_geometry_feature_featurecollection(self):
        square = _square_utm()
        geometry = mapping(square)
        feature = {"type": "Feature", "properties": {}, "geometry": geometry}
        collection = {"type": "FeatureCollection", "features": [feature]}
        for payload in (geometry, feature, collection):
            result = ingest_boundary(payload, plot_id="geojson_plot")
            self.assertGreater(result.report.area_ha, 0)
            self.assertEqual(result.report.source_format, "inline")

    def test_kml_polygon_and_multigeometry(self):
        square = _square_utm()
        coords = " ".join("%.8f,%.8f,0" % (x, y) for x, y in square.exterior.coords)
        kml = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark>
<Polygon><outerBoundaryIs><LinearRing><coordinates>%s</coordinates></LinearRing></outerBoundaryIs></Polygon>
</Placemark></Document></kml>""" % coords
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "boundary.kml"
            path.write_text(kml, encoding="utf-8")
            loaded = load_boundary(path)
        self.assertEqual(loaded.source_format, "kml")
        self.assertEqual(loaded.n_parts, 1)

        multi = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><MultiGeometry>
<Polygon><outerBoundaryIs><LinearRing><coordinates>%s</coordinates></LinearRing></outerBoundaryIs></Polygon>
<Polygon><outerBoundaryIs><LinearRing><coordinates>%s</coordinates></LinearRing></outerBoundaryIs></Polygon>
</MultiGeometry></Placemark></Document></kml>""" % (coords, coords)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "multi.kml"
            path.write_text(multi, encoding="utf-8")
            loaded = load_boundary(path)
        self.assertEqual(loaded.n_parts, 2)

    def test_point_only_rejected(self):
        with self.assertRaisesRegex(BoundaryError, "no polygon"):
            ingest_boundary(Point(77.6, 12.85), plot_id="point_plot")

    def test_empty_geometry_rejected(self):
        with self.assertRaisesRegex(BoundaryError, "polygon"):
            ingest_boundary(
                {"type": "Polygon", "coordinates": []}, plot_id="empty_plot"
            )

    def test_small_plot_flag(self):
        side = math.sqrt(15 * 100.0)
        result = ingest_boundary(_square_utm(side_m=side), plot_id="tiny_plot")
        self.assertTrue(result.report.small_plot_flag)
        self.assertFalse(result.report.pixel_statistics_supported)
        self.assertTrue(any("threshold" in warning for warning in result.report.warnings))

    def test_reported_area_discrepancy_warning(self):
        result = ingest_boundary(
            _square_utm(), plot_id="area_plot", reported_area_ha=10.0
        )
        self.assertIsNotNone(result.report.area_discrepancy_pct)
        self.assertTrue(any("reported area" in warning for warning in result.report.warnings))

    def test_swapped_lat_lon_warning(self):
        result = ingest_boundary(
            _square_utm(lon=12.85, lat=77.6), plot_id="swap_plot"
        )
        self.assertTrue(any("lat,lon" in warning for warning in result.report.warnings))

    def test_outside_region_warning(self):
        result = ingest_boundary(_square_utm(lon=10.0, lat=10.0), plot_id="far_plot")
        self.assertTrue(any("outside" in warning for warning in result.report.warnings))

    def test_example_area_within_one_percent(self):
        path = ROOT / "plots" / "_example" / "boundary.geojson"
        result = ingest_boundary(path, plot_id="example")
        self.assertAlmostEqual(result.report.area_ha, 4.0, delta=0.04)
        self.assertEqual(result.report.utm_epsg, 32643)

    def test_write_boundary_outputs_is_one_feature(self):
        result = ingest_boundary(_square_utm(), plot_id="output_plot")
        with tempfile.TemporaryDirectory() as temporary:
            write_boundary_outputs(result, temporary)
            payload = json.loads(
                (Path(temporary) / "boundary.geojson").read_text(encoding="utf-8")
            )
            report = json.loads(
                (Path(temporary) / "boundary_report.json").read_text(encoding="utf-8")
            )
        self.assertEqual(payload["type"], "Feature")
        self.assertEqual(payload["properties"]["plot_id"], "output_plot")
        self.assertEqual(
            payload["properties"]["boundary_sha256"],
            result.report.boundary_sha256,
        )
        self.assertEqual(report["boundary_sha256"], result.report.boundary_sha256)
        self.assertEqual(report["source_format"], "inline")

    @unittest.skipUnless(HAS_GEOPANDAS, SHAPEFILE_SKIP)
    def test_shapefile_input(self):
        import geopandas as gpd
        from shapely.geometry import Polygon

        square = _square_utm()
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            shp = folder / "plot.shp"
            frame = gpd.GeoDataFrame(
                {"plot_id": ["shape_plot"]},
                geometry=[Polygon(square.exterior.coords)],
                crs="EPSG:4326",
            )
            frame.to_file(shp)
            self.assertTrue(shp.with_suffix(".prj").exists())
            result = ingest_boundary(shp, plot_id="shape_plot")
        self.assertEqual(result.report.source_format, "shapefile")
        self.assertGreater(result.report.area_ha, 0)


@unittest.skipUnless(HAS_SHAPELY_PYPROJ, GEOMETRY_SKIP)
class BoundaryHashTests(unittest.TestCase):
    def _square(self):
        return _square_utm()

    def test_rotated_start_vertex_and_reversed_orientation(self):
        from shapely.geometry import Polygon

        square = self._square()
        coords = list(square.exterior.coords)[:-1]
        rotated = Polygon(coords[2:] + coords[:2])
        reversed_ring = Polygon(list(reversed(coords)))
        self.assertEqual(boundary_sha256(square), boundary_sha256(rotated))
        self.assertEqual(boundary_sha256(square), boundary_sha256(reversed_ring))

    def test_noise_below_one_e_minus_seven(self):
        from shapely.geometry import Polygon

        square = self._square()
        noisy = Polygon([(x + 1e-9, y - 1e-9) for x, y in square.exterior.coords])
        self.assertEqual(boundary_sha256(square), boundary_sha256(noisy))

    def test_one_e_minus_five_shift_changes_hash(self):
        from shapely.geometry import Polygon

        square = self._square()
        coords = list(square.exterior.coords)
        coords[0] = (coords[0][0] + 1e-5, coords[0][1])
        shifted = Polygon(coords)
        self.assertNotEqual(boundary_sha256(square), boundary_sha256(shifted))


class SeasonsTests(unittest.TestCase):
    def test_worked_baseline_examples(self):
        window = {"start_md": "01-01", "end_md": "04-30"}
        self.assertEqual(
            baseline_seasons(date(2021, 7, 15), 1, window),
            [{"year": 2021, "start": "2021-01-01", "end": "2021-04-30"}],
        )
        self.assertEqual(
            baseline_seasons(date(2021, 2, 10), 1, window),
            [{"year": 2020, "start": "2020-01-01", "end": "2020-04-30"}],
        )

    def test_partial_final_season_marked_incomplete(self):
        seasons = audit_seasons(
            date(2022, 7, 1),
            date(2023, 2, 28),
            {"start_md": "01-01", "end_md": "04-30"},
            4.0,
        )
        self.assertEqual(len(seasons), 1)
        self.assertFalse(seasons[0]["complete"])

    def test_trajectory_phase_switch(self):
        self.assertEqual(trajectory_phase(3.99, 4.0), "greening_trajectory")
        self.assertEqual(trajectory_phase(4.0, 4.0), "canopy_closure")

    def test_year_wrapping_window_rejected(self):
        with self.assertRaisesRegex(SeasonError, "start_md"):
            baseline_seasons(
                date(2021, 7, 15),
                1,
                {"start_md": "05-01", "end_md": "04-30"},
            )

    def test_acquisition_window(self):
        self.assertEqual(
            acquisition_window(
                date(2021, 7, 15),
                date(2025, 4, 30),
                1,
                {"start_md": "01-01", "end_md": "04-30"},
            ),
            (date(2021, 1, 1), date(2025, 4, 30)),
        )


@unittest.skipUnless(HAS_SHAPELY_PYPROJ, GEOMETRY_SKIP)
class GridAndCacheTests(unittest.TestCase):
    def test_bounds_are_multiples_of_ten_and_cover_plot(self):
        cfg = AuditConfig()
        grid = build_grid_spec((780000.0, 1420000.0, 780200.0, 1420200.0), cfg, epsg=32643)
        for value in grid.bounds_utm:
            self.assertEqual(value % 10.0, 0.0)
        self.assertLessEqual(grid.bounds_utm[0], 780000.0 - cfg.control_outer_m - cfg.acquisition_margin_m)
        self.assertLessEqual(grid.bounds_utm[1], 1420000.0 - cfg.control_outer_m - cfg.acquisition_margin_m)
        self.assertGreaterEqual(grid.bounds_utm[2], 780200.0 + cfg.control_outer_m + cfg.acquisition_margin_m)
        self.assertGreaterEqual(grid.bounds_utm[3], 1420200.0 + cfg.control_outer_m + cfg.acquisition_margin_m)

    def test_plot_mask_pixel_count(self):
        cfg = AuditConfig()
        result = ingest_boundary(_square_utm(), plot_id="mask_plot")
        grid = build_grid_spec(result.report.bbox_utm, cfg, epsg=result.report.utm_epsg)
        mask, all_touched, count = make_plot_mask(grid, result.geometry_utm, cfg.min_plot_pixels)
        self.assertFalse(all_touched)
        self.assertAlmostEqual(count, result.report.area_pixels_10m, delta=8)

    def test_cache_key_changes(self):
        grid = _grid()
        window = (date(2021, 1, 1), date(2025, 4, 30))
        base = compute_cache_key("a" * 64, window, grid, "f" * 64, None)
        self.assertNotEqual(
            base,
            compute_cache_key("b" * 64, window, grid, "f" * 64, None),
        )
        self.assertNotEqual(
            base,
            compute_cache_key("a" * 64, (date(2021, 1, 1), date(2025, 5, 1)), grid, "f" * 64, None),
        )
        self.assertNotEqual(
            base,
            compute_cache_key("a" * 64, window, grid, "f" * 64, 3),
        )
        self.assertEqual(
            base,
            compute_cache_key("a" * 64, window, grid, "f" * 64, None),
        )

    def test_atomic_write_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            target = folder / "value.json"
            write_atomic(target, b"{}")
            self.assertEqual([path.name for path in folder.iterdir()], ["value.json"])

    def test_is_complete_semantics(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            self.assertFalse(is_complete(folder))
            (folder / "acquisition_manifest.json").write_text("{bad", encoding="utf-8")
            self.assertFalse(is_complete(folder))
            (folder / "acquisition_manifest.json").write_text("{}", encoding="utf-8")
            self.assertTrue(is_complete(folder))


class _FakeSearch:
    def __init__(self, items):
        self._items = list(items)

    def items(self):
        return iter(self._items)


class _FakeCatalog:
    def __init__(self, items):
        self._items = list(items)

    def search(self, **kwargs):
        return _FakeSearch(self._items)


def _scene_item(scene_id, dt="2023-01-01T05:30:00Z", cloud=10.0):
    return {
        "id": scene_id,
        "properties": {
            "datetime": dt,
            "platform": "sentinel-2a",
            "s2:mgrs_tile": "43PGM",
            "eo:cloud_cover": cloud,
            "s2:processing_baseline": "04.00",
        },
        "assets": {},
    }


def _fake_loader(item, grid, cfg):
    raw = np.full((len(cfg.bands), grid.height, grid.width), 2000, dtype=np.uint16)
    scl = np.full((grid.height, grid.width), 4, dtype=np.uint8)
    if "bad" in str(item.get("id", "")):
        scl[:] = 9
    if "partial" in str(item.get("id", "")):
        scl[:, : grid.width // 2] = 9
    return raw, scl


class Sentinel2Tests(unittest.TestCase):
    def _paths(self, folder):
        paths = PlotPaths(folder, "s2_plot", "a" * 64)
        paths.s2_dir.mkdir(parents=True, exist_ok=True)
        write_raster_atomic(
            paths.plot_mask,
            np.ones((8, 8), dtype=np.uint8),
            _grid(),
            dtype="uint8",
            nodata=0,
            descriptions=("plot_mask",),
        )
        return paths

    def test_scene_files_and_index_contract(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            paths = self._paths(folder)
            catalog = _FakeCatalog(
                [
                    _scene_item("scene-b", dt="2023-01-02T05:30:00Z"),
                    _scene_item("scene-a", dt="2023-01-01T05:30:00Z"),
                ]
            )
            result = run_sentinel2(
                AuditConfig(max_workers=1),
                _grid(),
                (date(2023, 1, 1), date(2023, 1, 3)),
                paths,
                catalog=catalog,
                load_scene=_fake_loader,
            )
            self.assertEqual(result["status"], "ok")
            index = json.loads(paths.s2_index.read_text(encoding="utf-8"))
            self.assertEqual(validate_s2_index(index), [])
            self.assertEqual(index["schema_version"], "1.0")
            self.assertEqual(index["grid_ref"], "../grid.json")
            self.assertEqual([scene["scene_id"] for scene in index["scenes"]], ["scene-a", "scene-b"])
            self.assertEqual(index["scenes"][0]["offset_source"], "fallback")
            for scene in index["scenes"]:
                with rasterio.open(paths.s2_dir / scene["file"]) as source:
                    self.assertEqual(source.nodata, 0)
                    self.assertEqual(source.descriptions, tuple(AuditConfig().bands))
                    data = source.read()
                    self.assertTrue(np.all(data > 0))

    def test_invalid_pixels_are_zero_and_valid_are_at_least_one(self):
        with tempfile.TemporaryDirectory() as temporary:
            paths = self._paths(Path(temporary))
            catalog = _FakeCatalog([_scene_item("partial-scene")])
            run_sentinel2(
                AuditConfig(max_workers=1),
                _grid(),
                (date(2023, 1, 1), date(2023, 1, 2)),
                paths,
                catalog=catalog,
                load_scene=_fake_loader,
            )
            index = json.loads(paths.s2_index.read_text(encoding="utf-8"))
            scene = index["scenes"][0]
            with rasterio.open(paths.s2_dir / scene["file"]) as source:
                data = source.read()
            self.assertTrue(np.any(data == 0))
            self.assertTrue(np.all(data[data > 0] >= 1))
            self.assertAlmostEqual(scene["valid_fraction_region"], 0.5, delta=0.01)

    def test_skip_logic_below_min_fraction(self):
        with tempfile.TemporaryDirectory() as temporary:
            paths = self._paths(Path(temporary))
            catalog = _FakeCatalog([_scene_item("bad-scene")])
            run_sentinel2(
                AuditConfig(max_workers=1),
                _grid(),
                (date(2023, 1, 1), date(2023, 1, 2)),
                paths,
                catalog=catalog,
                load_scene=_fake_loader,
            )
            index = json.loads(paths.s2_index.read_text(encoding="utf-8"))
            scene = index["scenes"][0]
            self.assertTrue(scene["skipped"])
            self.assertEqual(scene["skip_reason"], "valid_fraction_region_below_minimum")
            self.assertIsNone(scene["file"])
            self.assertFalse((paths.s2_dir / "bad-scene.tif").exists())

    def test_resume_reuses_existing_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            paths = self._paths(Path(temporary))
            catalog = _FakeCatalog([_scene_item("scene-a")])
            cfg = AuditConfig(max_workers=1)
            run_sentinel2(
                cfg,
                _grid(),
                (date(2023, 1, 1), date(2023, 1, 2)),
                paths,
                catalog=catalog,
                load_scene=_fake_loader,
            )

            def must_not_load(item, grid, config):
                raise AssertionError("existing scene should be reused")

            result = run_sentinel2(
                cfg,
                _grid(),
                (date(2023, 1, 1), date(2023, 1, 2)),
                paths,
                catalog=catalog,
                load_scene=must_not_load,
                overwrite=False,
            )
            self.assertEqual(result["status"], "ok")

    def test_max_scenes_limits_deterministically(self):
        items = [
            _scene_item("scene-c", dt="2023-01-03T05:30:00Z"),
            _scene_item("scene-a", dt="2023-01-01T05:30:00Z"),
            _scene_item("scene-b", dt="2023-01-02T05:30:00Z"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            paths = self._paths(Path(temporary))
            run_sentinel2(
                AuditConfig(max_workers=1),
                _grid(),
                (date(2023, 1, 1), date(2023, 1, 4)),
                paths,
                catalog=_FakeCatalog(items),
                load_scene=_fake_loader,
                max_scenes=1,
            )
            index = json.loads(paths.s2_index.read_text(encoding="utf-8"))
            self.assertEqual(len(index["scenes"]), 1)
            self.assertEqual(index["scenes"][0]["scene_id"], "scene-a")
            self.assertEqual(index["search"]["max_scenes"], 1)


class HansenTileTests(unittest.TestCase):
    def test_known_tiles(self):
        self.assertEqual(hansen_tile_names((77.6, 12.9, 77.7, 13.0), "v"), ["20N_070E"])
        self.assertEqual(hansen_tile_names((-65.0, -5.0, -64.0, -4.0), "v"), ["00N_070W"])
        self.assertEqual(hansen_tile_names((-0.1, 51.5, 0.0, 51.6), "v"), ["60N_010W"])

    def test_bbox_spanning_two_tiles_is_sorted(self):
        self.assertEqual(
            hansen_tile_names((69.5, 12.8, 70.5, 12.9), "v"),
            ["20N_060E", "20N_070E"],
        )


class ChirpsTests(unittest.TestCase):
    def test_months_needed(self):
        cfg = AuditConfig(chirps_climatology_start_year=2011, chirps_climatology_end_year=2012)
        months = chirps_months_needed(
            (date(2021, 1, 15), date(2021, 3, 20)), cfg
        )
        self.assertEqual(
            months,
            [
                (2011, 1),
                (2011, 2),
                (2011, 3),
                (2012, 1),
                (2012, 2),
                (2012, 3),
                (2020, 1),
                (2020, 2),
                (2020, 3),
                (2020, 4),
                (2020, 5),
                (2020, 6),
                (2020, 7),
                (2020, 8),
                (2020, 9),
                (2020, 10),
                (2020, 11),
                (2020, 12),
                (2021, 1),
                (2021, 2),
                (2021, 3),
            ],
        )

    def test_synthetic_raster_nodata_and_local_override(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            local = folder / "local"
            local.mkdir()
            path = local / "chirps-v2.0.2021.01.tif"
            data = np.array([[1.0, -9999.0], [3.0, 5.0]], dtype=np.float32)
            with rasterio.open(
                path,
                "w",
                driver="GTiff",
                height=2,
                width=2,
                count=1,
                dtype="float32",
                crs="EPSG:4326",
                transform=from_origin(77.50, 13.00, 0.01, 0.01),
                nodata=-9999.0,
            ) as destination:
                destination.write(data, 1)
            cfg = AuditConfig(chirps_local_dir=str(local))
            out_csv = folder / "rain.csv"

            def must_not_download(year, month, config, external):
                raise AssertionError("network download must not be used")

            result = fetch_chirps_monthly(
                (date(2021, 1, 1), date(2021, 1, 31)),
                cfg,
                (77.49, 12.97, 77.53, 13.01),
                out_csv,
                folder / "external",
                months=[(2021, 1)],
                downloader=must_not_download,
            )
            self.assertEqual(result["errors"], [])
            self.assertEqual(len(result["rows"]), 1)
            self.assertAlmostEqual(result["rows"][0]["precip_mm"], 3.0)
            self.assertEqual(result["rows"][0]["n_pixels"], 3)
            text = out_csv.read_text(encoding="utf-8")
            self.assertIn("year,month,precip_mm,n_pixels,source", text)

    def test_partial_month_failure_is_status_failed(self):
        cfg = AuditConfig()
        fake = {
            "rows": [
                {
                    "year": 2021,
                    "month": 1,
                    "precip_mm": 12.0,
                    "n_pixels": 1,
                    "source": "local:test.tif",
                }
            ],
            "errors": [{"year": 2021, "month": 2, "error": "ChirpsError: missing"}],
            "to_download": 0,
        }
        with tempfile.TemporaryDirectory() as temporary:
            paths = PlotPaths(Path(temporary), "chirps_plot", "b" * 64)
            with mock.patch(
                "src.audit.sources.chirps.fetch_chirps_monthly", return_value=fake
            ):
                result = run_chirps(
                    cfg,
                    _grid(),
                    (date(2021, 1, 1), date(2021, 2, 28)),
                    paths,
                )
        self.assertEqual(result["status"], "failed")
        self.assertIn("1 month(s) failed", result["error"])
        self.assertEqual(result["n_items"], 1)

    def test_no_successful_month_is_status_failed(self):
        cfg = AuditConfig()
        fake = {
            "rows": [],
            "errors": [{"year": 2021, "month": 1, "error": "ChirpsError: missing"}],
            "to_download": 0,
        }
        with tempfile.TemporaryDirectory() as temporary:
            paths = PlotPaths(Path(temporary), "chirps_plot", "c" * 64)
            with mock.patch(
                "src.audit.sources.chirps.fetch_chirps_monthly", return_value=fake
            ):
                result = run_chirps(
                    cfg,
                    _grid(),
                    (date(2021, 1, 1), date(2021, 1, 31)),
                    paths,
                )
        self.assertEqual(result["status"], "failed")
        self.assertIn("1 month(s) failed", result["error"])


class ContractTests(unittest.TestCase):
    @unittest.skipUnless(HAS_SHAPELY_PYPROJ, GEOMETRY_SKIP)
    def test_skeleton_passes_validator_and_bad_verdict_fails(self):
        result = ingest_boundary(_square_utm(), plot_id="skeleton_plot")
        cfg = AuditConfig()
        plot = PlotInput.from_dict(_copy_plot_payload())
        plot.plot_id = "skeleton_plot"
        skeleton = new_audit_result_skeleton(plot, result.report, cfg, "a" * 64)
        self.assertEqual(validate_audit_result(skeleton), [])
        skeleton["verdict"] = {
            "state": "not_a_state",
            "confidence": 0.5,
            "phase_mode": "greening_trajectory",
            "evidence": [],
        }
        problems = validate_audit_result(skeleton)
        self.assertTrue(any("verdict.state" in problem for problem in problems))

    def test_example_contract_files_pass_validators(self):
        examples = ROOT / "src" / "audit" / "examples"
        plot = json.loads(
            (examples / "plot_input.example.json").read_text(encoding="utf-8")
        )
        boundary = json.loads(
            (examples / "boundary_report.example.json").read_text(encoding="utf-8")
        )
        grid = json.loads(
            (examples / "grid.example.json").read_text(encoding="utf-8")
        )
        s2_index = json.loads(
            (examples / "s2_index.example.json").read_text(encoding="utf-8")
        )
        audit = json.loads(
            (examples / "audit_result.example.json").read_text(encoding="utf-8")
        )
        manifest = json.loads(
            (examples / "acquisition_manifest.example.json").read_text(
                encoding="utf-8"
            )
        )
        series = (examples / "series_rows.example.csv").read_text(encoding="utf-8")

        self.assertEqual(validate_plot_input_dict(plot), [])
        self.assertEqual(validate_boundary_report(boundary), [])
        self.assertEqual(validate_grid_spec(grid), [])
        self.assertEqual(validate_s2_index(s2_index), [])
        self.assertEqual(validate_series_rows(series), [])
        self.assertEqual(validate_audit_result(audit), [])
        self.assertEqual(validate_acquisition_manifest(manifest), [])

    def test_boundary_and_grid_validators_report_problems(self):
        self.assertTrue(validate_boundary_report({}))
        self.assertTrue(validate_grid_spec({}))
        self.assertTrue(validate_boundary_report({"source_format": "bad"}))

    def test_s2_index_validator_reports_bad_scene(self):
        examples = ROOT / "src" / "audit" / "examples"
        index = json.loads(
            (examples / "s2_index.example.json").read_text(encoding="utf-8")
        )
        index["scenes"][0]["offset_source"] = "guessed"
        self.assertTrue(
            any("offset_source" in problem for problem in validate_s2_index(index))
        )
        del index["scenes"][0]["scene_id"]
        self.assertTrue(
            any("missing key" in problem for problem in validate_s2_index(index))
        )

    def test_manifest_validator_reports_missing_source(self):
        examples = ROOT / "src" / "audit" / "examples"
        manifest = json.loads(
            (examples / "acquisition_manifest.example.json").read_text(
                encoding="utf-8"
            )
        )
        del manifest["sources"]["hansen"]
        self.assertTrue(
            any("hansen" in problem for problem in validate_acquisition_manifest(manifest))
        )
        manifest = json.loads(
            (examples / "acquisition_manifest.example.json").read_text(
                encoding="utf-8"
            )
        )
        manifest["max_scenes"] = 0
        self.assertTrue(
            any(
                "max_scenes" in problem
                for problem in validate_acquisition_manifest(manifest)
            )
        )

    def test_series_rows(self):
        row = {column: 0 for column in SERIES_COLUMNS}
        row.update(
            {
                "plot_id": "plot_01",
                "scene_id": "scene_01",
                "datetime_utc": "2023-01-01T05:30:00Z",
                "date": "2023-01-01",
                "platform": "sentinel-2a",
                "mgrs_tile": "43PGM",
                "region": "plot",
                "ndvi_mean": 0.4,
                "ndvi_p10": 0.2,
                "ndvi_p50": 0.4,
                "ndvi_p90": 0.6,
                "bsi_mean": 0.1,
                "ndbi_mean": -0.1,
                "valid_fraction": 0.9,
                "n_valid_pixels": 90,
                "n_region_pixels": 100,
            }
        )
        self.assertEqual(validate_series_rows([row]), [])
        broken = dict(row)
        del broken["ndvi_mean"]
        problems = validate_series_rows([broken])
        self.assertTrue(any("missing column" in problem for problem in problems))


class FailurePolicyTests(unittest.TestCase):
    def test_nonfatal_failure_still_writes_manifest(self):
        plot = ROOT / "plots" / "_example" / "plot.json"
        with tempfile.TemporaryDirectory() as temporary:
            def fake_run(name, cfg, grid, window, paths, *, overwrite, max_scenes):
                if name == "s2":
                    return {"status": "ok", "error": None, "n_items": 0, "dir": None, "details": {}}
                return {
                    "status": "failed",
                    "error": "RuntimeError: fake failure",
                    "n_items": 0,
                    "dir": None,
                    "details": {},
                }

            with mock.patch.object(acquisition_module, "_run_source", side_effect=fake_run):
                result = prepare_plot(
                    plot,
                    AuditConfig(),
                    sources=["s2", "worldcover"],
                    out_root=temporary,
                )
            self.assertEqual(result["status"], "complete")
            manifest_path = Path(result["manifest"])
            self.assertTrue(manifest_path.is_file())
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["sources"]["worldcover"]["status"], "failed")
            self.assertTrue(any("worldcover" in warning for warning in manifest["warnings"]))

    def test_sentinel2_failure_aborts_without_manifest(self):
        plot = ROOT / "plots" / "_example" / "plot.json"
        with tempfile.TemporaryDirectory() as temporary:
            with mock.patch.object(
                acquisition_module,
                "_run_source",
                side_effect=RuntimeError("fake S2 outage"),
            ):
                with self.assertRaisesRegex(Exception, "Sentinel-2"):
                    prepare_plot(
                        plot,
                        AuditConfig(),
                        sources=["s2"],
                        out_root=temporary,
                    )
            manifests = list(Path(temporary).glob("*/cache/*/acquisition_manifest.json"))
            self.assertEqual(manifests, [])


class CliTests(unittest.TestCase):
    def test_dry_run_and_validate_only_make_no_network_calls(self):
        from src.audit import prepare as prepare_cli

        with tempfile.TemporaryDirectory() as temporary:
            with mock.patch.object(
                acquisition_module,
                "_run_source",
                side_effect=AssertionError("network path must not run"),
            ), mock.patch(
                "urllib.request.urlopen",
                side_effect=AssertionError("network path must not run"),
            ):
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    code = prepare_cli.main(
                        [
                            "--plot",
                            str(ROOT / "plots" / "_example" / "plot.json"),
                            "--dry-run",
                        ]
                    )
                self.assertEqual(code, 0)
                self.assertIn("Cache key", stdout.getvalue())
                self.assertIn("no network requests", stdout.getvalue())

                code = prepare_cli.main(
                    [
                        "--plot",
                        str(ROOT / "plots" / "_example" / "plot.json"),
                        "--validate-only",
                        "--out-root",
                        temporary,
                    ]
                )
                self.assertEqual(code, 0)

    def test_bad_input_exits_nonzero_without_traceback(self):
        from src.audit import prepare as prepare_cli

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = prepare_cli.main(["--plot", "does-not-exist.json", "--dry-run"])
        self.assertNotEqual(code, 0)
        self.assertIn("Error:", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())


class IncrementalSourceTests(unittest.TestCase):
    """Offline tests for incremental source acquisition across multiple runs.

    Uses a fake ``_run_source`` so no network or real acquisition libraries are
    touched. Each ``prepare_plot`` call is a separate invocation with its own
    temp out-root, simulating successive CLI runs against the same cache key.
    """

    def _make_fake_run(self, call_log, fail_sources=None, fail_once=None):
        """Return a fake _run_source callable.

        ``fail_sources``: set of source names that always return "failed".
        ``fail_once``: dict of source_name -> call count at which to fail once
          (then succeed on subsequent calls).
        """
        fail_sources = fail_sources or set()
        fail_once = fail_once or {}
        counts: dict[str, int] = {}

        def fake_run(name, cfg, grid, window, paths, *, overwrite, max_scenes):
            call_log.append(name)
            counts[name] = counts.get(name, 0) + 1
            if name in fail_sources:
                return {
                    "status": "failed",
                    "error": "%sError: fake failure" % name.capitalize(),
                    "n_items": 0,
                    "dir": None,
                    "details": {},
                }
            if name in fail_once and counts[name] == fail_once[name]:
                return {
                    "status": "failed",
                    "error": "%sError: fake failure" % name.capitalize(),
                    "n_items": 0,
                    "dir": None,
                    "details": {},
                }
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
            return {
                "status": "ok",
                "error": None,
                "n_items": 1,
                "dir": str(getattr(paths, name + "_dir", None)),
                "details": {"ran": True},
            }

        return fake_run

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

    def _read_manifest(self, manifest_path):
        return json.loads(manifest_path.read_text(encoding="utf-8"))

    def test_up_to_date_when_all_requested_ok(self):
        plot = ROOT / "plots" / "_example" / "plot.json"
        call_log = []
        with tempfile.TemporaryDirectory() as temporary:
            result1 = self._prepare(
                plot, ["worldcover"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result1["status"], "complete")
            self.assertEqual(call_log, ["worldcover"])

            manifest1 = self._read_manifest(Path(result1["manifest"]))
            self.assertEqual(manifest1["sources"]["worldcover"]["status"], "ok")

            call_log.clear()
            result2 = self._prepare(
                plot, ["worldcover"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result2["status"], "up_to_date")
            self.assertEqual(call_log, [])

    def test_skipped_requested_source_is_rerun(self):
        """A requested source with status "skipped" must run on the next invocation."""
        plot = ROOT / "plots" / "_example" / "plot.json"
        call_log = []
        with tempfile.TemporaryDirectory() as temporary:
            # First run: worldcover is skipped (e.g. disabled).
            fake_run = self._make_fake_run(call_log, fail_sources=set())
            # Force worldcover to return "skipped" on first call.
            def skipped_first(name, cfg, grid, window, paths, *, overwrite, max_scenes):
                call_log.append(name)
                if name == "worldcover":
                    return {
                        "status": "skipped",
                        "error": None,
                        "n_items": 0,
                        "dir": None,
                        "details": {"reason": "chirps_enabled is false"},
                    }
                return {
                    "status": "ok",
                    "error": None,
                    "n_items": 1,
                    "dir": str(getattr(paths, name + "_dir", None)),
                    "details": {"ran": True},
                }

            result1 = self._prepare(
                plot, ["worldcover", "hansen"], temporary, fake_run=skipped_first
            )
            self.assertEqual(result1["status"], "complete")
            manifest1 = self._read_manifest(Path(result1["manifest"]))
            self.assertEqual(manifest1["sources"]["worldcover"]["status"], "skipped")
            self.assertEqual(manifest1["sources"]["hansen"]["status"], "ok")

            # Second run: worldcover was "skipped", so it must run again.
            call_log.clear()
            result2 = self._prepare(
                plot, ["worldcover"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result2["status"], "complete")
            self.assertEqual(call_log, ["worldcover"])
            manifest2 = self._read_manifest(Path(result2["manifest"]))
            self.assertEqual(manifest2["sources"]["worldcover"]["status"], "ok")
            # Hansen was not requested, so it keeps its prior "ok" status.
            self.assertEqual(manifest2["sources"]["hansen"]["status"], "ok")

    def test_failed_source_is_rerun_on_next_invocation(self):
        plot = ROOT / "plots" / "_example" / "plot.json"
        call_log = []
        fail_once = {"chirps": 1}  # fail first call, succeed second
        with tempfile.TemporaryDirectory() as temporary:
            # First run: chirps fails.
            result1 = self._prepare(
                plot, ["chirps"], temporary,
                fake_run=self._make_fake_run(call_log, fail_once=fail_once),
            )
            self.assertEqual(result1["status"], "complete")
            self.assertEqual(call_log, ["chirps"])
            manifest1 = self._read_manifest(Path(result1["manifest"]))
            self.assertEqual(manifest1["sources"]["chirps"]["status"], "failed")

            # Second run: chirps was "failed", so it must run again.
            call_log.clear()
            result2 = self._prepare(
                plot, ["chirps"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result2["status"], "complete")
            self.assertEqual(call_log, ["chirps"])
            manifest2 = self._read_manifest(Path(result2["manifest"]))
            self.assertEqual(manifest2["sources"]["chirps"]["status"], "ok")

    def test_incremental_runs_preserve_non_requested_sources(self):
        plot = ROOT / "plots" / "_example" / "plot.json"
        with tempfile.TemporaryDirectory() as temporary:
            call_log = []
            result1 = self._prepare(
                plot, ["worldcover"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result1["status"], "complete")
            self.assertEqual(call_log, ["worldcover"])
            manifest1 = self._read_manifest(Path(result1["manifest"]))
            self.assertEqual(manifest1["sources"]["worldcover"]["status"], "ok")
            # Non-requested sources are recorded as "not requested" in the
            # manifest (all five keys are always present per contract 2.9).
            self.assertEqual(
                manifest1["sources"]["hansen"]["status"], "skipped"
            )
            self.assertEqual(
                manifest1["sources"]["hansen"]["details"]["reason"],
                "not requested",
            )

            call_log = []
            result2 = self._prepare(
                plot, ["hansen"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result2["status"], "complete")
            self.assertEqual(call_log, ["hansen"])
            manifest2 = self._read_manifest(Path(result2["manifest"]))
            # Hansen ran in this invocation.
            self.assertEqual(manifest2["sources"]["hansen"]["status"], "ok")
            # Worldcover was not requested; its prior "ok" status is preserved.
            self.assertEqual(manifest2["sources"]["worldcover"]["status"], "ok")
            self.assertEqual(manifest2["sources"]["worldcover"]["details"], {"ran": True})

            call_log = []
            result3 = self._prepare(
                plot, ["chirps"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result3["status"], "complete")
            self.assertEqual(call_log, ["chirps"])
            manifest3 = self._read_manifest(Path(result3["manifest"]))
            self.assertEqual(manifest3["sources"]["chirps"]["status"], "ok")
            # Both earlier sources keep their "ok" status, untouched.
            self.assertEqual(manifest3["sources"]["worldcover"]["status"], "ok")
            self.assertEqual(manifest3["sources"]["hansen"]["status"], "ok")

    def test_overwrite_reruns_only_requested_sources(self):
        plot = ROOT / "plots" / "_example" / "plot.json"
        with tempfile.TemporaryDirectory() as temporary:
            # First run: worldcover and hansen both succeed.
            call_log = []
            result1 = self._prepare(
                plot, ["worldcover", "hansen"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result1["status"], "complete")
            self.assertEqual(sorted(call_log), ["hansen", "worldcover"])

            # Second run with --overwrite on worldcover only: worldcover re-runs,
            # hansen keeps its prior "ok" status and is not called.
            call_log = []
            result2 = self._prepare(
                plot, ["worldcover"], temporary, overwrite=True,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result2["status"], "complete")
            self.assertEqual(call_log, ["worldcover"])
            manifest2 = self._read_manifest(Path(result2["manifest"]))
            self.assertEqual(manifest2["sources"]["worldcover"]["status"], "ok")
            # Overwrite forced a re-run, so reused_existing_status is not set.
            self.assertNotEqual(
                manifest2["sources"]["worldcover"]["details"].get("reused_existing_status"),
                True,
            )
            # Hansen was not requested and not overwritten; preserved as-is.
            self.assertEqual(manifest2["sources"]["hansen"]["status"], "ok")

    def test_manifest_written_atomically_as_last_step(self):
        plot = ROOT / "plots" / "_example" / "plot.json"
        call_log = []
        with tempfile.TemporaryDirectory() as temporary:
            result = self._prepare(
                plot, ["worldcover", "chirps"], temporary,
                fake_run=self._make_fake_run(call_log),
            )
            self.assertEqual(result["status"], "complete")
            manifest_path = Path(result["manifest"])
            self.assertTrue(manifest_path.is_file())
            manifest = self._read_manifest(manifest_path)
            # Both sources ran in this invocation.
            self.assertEqual(call_log, ["worldcover", "chirps"])
            self.assertEqual(manifest["sources"]["worldcover"]["status"], "ok")
            self.assertEqual(manifest["sources"]["chirps"]["status"], "ok")
            # Manifest is the last-written file: grid and mask exist before it.
            cache_dir = manifest_path.parent
            self.assertTrue((cache_dir / "grid.json").is_file())
            self.assertTrue((cache_dir / "plot_mask.tif").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
