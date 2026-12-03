"""Local, network-free tests for the GeoSpectra data pipeline.

Run with either:
    python -m unittest discover -s tests -v
    python tests/test_data_pipeline.py

These tests use only numpy, rasterio and the standard library. Heavy
acquisition libraries are imported lazily by the production module, so this
suite runs without pystac-client, planetary-computer or odc-stac installed.
"""

from __future__ import annotations

import contextlib
import io
import itertools
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.data import download_data as dd  # noqa: E402


def write_raster(path, array, crs="EPSG:32643", transform=None):
    """Write a small synthetic GeoTIFF with rasterio."""
    array = np.asarray(array)
    if array.ndim == 2:
        array = array[np.newaxis, ...]
    bands, height, width = array.shape
    if transform is None:
        transform = from_origin(0, height * 10, 10, 10)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=bands,
        dtype=str(array.dtype),
        crs=crs,
        transform=transform,
    ) as destination:
        destination.write(array)


def raster_grid_signature(path):
    with rasterio.open(path) as source:
        return dd.grid_signature(
            source.crs, source.transform, source.width, source.height
        )


def make_scene_item(
    scene_id,
    datetime_value="2023-01-01T05:30:00Z",
    platform="sentinel-2a",
    tile="43PGM",
    baseline="04.00",
    cloud=10.0,
):
    properties = {"eo:cloud_cover": cloud}
    if datetime_value is not None:
        properties["datetime"] = datetime_value
    if platform is not None:
        properties["platform"] = platform
    if tile is not None:
        properties["s2:mgrs_tile"] = tile
    if baseline is not None:
        properties["s2:processing_baseline"] = baseline
    return {"id": scene_id, "properties": properties, "assets": {}}


class _FakeSearch:
    def __init__(self, items):
        self._items = list(items)

    def items(self):
        return iter(self._items)


class _FakeCatalog:
    def __init__(self, items):
        self._items = list(items)
        self.last_search_kwargs = None

    def search(self, **kwargs):
        self.last_search_kwargs = kwargs
        return _FakeSearch(self._items)


class WorldCoverRemapTests(unittest.TestCase):
    def test_mapped_classes(self):
        source = np.array([[80, 50, 10, 40, 60]], dtype=np.uint8)
        result = dd.remap_worldcover(source)
        np.testing.assert_array_equal(result, [[0, 1, 2, 3, 4]])
        self.assertEqual(result.dtype, np.uint8)

    def test_bare_is_class_four(self):
        result = dd.remap_worldcover(np.array([[60]], dtype=np.uint8))
        self.assertEqual(int(result[0, 0]), 4)

    def test_unmapped_classes_become_ignore(self):
        source = np.array([[20, 30, 70, 90, 95, 100]], dtype=np.uint8)
        result = dd.remap_worldcover(source)
        np.testing.assert_array_equal(result, np.full((1, 6), 255, dtype=np.uint8))

    def test_worldcover_nodata_becomes_ignore(self):
        source = np.array([[0, 80]], dtype=np.uint8)
        result = dd.remap_worldcover(source)
        np.testing.assert_array_equal(result, [[255, 0]])

    def test_float_nan_becomes_ignore(self):
        source = np.array([[np.nan, 10.0]], dtype=np.float32)
        result = dd.remap_worldcover(source)
        np.testing.assert_array_equal(result, [[255, 2]])


class GridAlignmentTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self._tmp.name)
        self.transform = from_origin(765000, 1438000, 10, 10)
        self.crs = CRS.from_epsg(32643)

    def tearDown(self):
        self._tmp.cleanup()

    def test_matching_grid_signatures(self):
        first = dd.grid_signature(self.crs, self.transform, 64, 64)
        second = dd.grid_signature(self.crs, self.transform, 64, 64)
        self.assertTrue(dd.grids_match(first, second))
        dd.assert_same_grid(first, second)  # must not raise

    def test_mismatching_grids_raise(self):
        reference = dd.grid_signature(self.crs, self.transform, 64, 64)
        wrong_crs = dd.grid_signature(
            CRS.from_epsg(32644), self.transform, 64, 64
        )
        wrong_transform = dd.grid_signature(
            self.crs, from_origin(765010, 1438000, 10, 10), 64, 64
        )
        wrong_shape = dd.grid_signature(self.crs, self.transform, 63, 64)
        for candidate in (wrong_crs, wrong_transform, wrong_shape):
            self.assertFalse(dd.grids_match(reference, candidate))
            with self.assertRaises(dd.DataPipelineError):
                dd.assert_same_grid(reference, candidate)

    def test_synthetic_rasters_matching_and_mismatching(self):
        array = np.zeros((1, 32, 32), dtype=np.uint8)
        first = self.tmpdir / "first.tif"
        second = self.tmpdir / "second.tif"
        third = self.tmpdir / "third.tif"
        write_raster(first, array, crs="EPSG:32643", transform=self.transform)
        write_raster(second, array, crs="EPSG:32643", transform=self.transform)
        write_raster(
            third,
            array,
            crs="EPSG:32643",
            transform=from_origin(765000, 1438000, 20, 20),
        )

        first_sig = raster_grid_signature(first)
        second_sig = raster_grid_signature(second)
        third_sig = raster_grid_signature(third)
        self.assertTrue(dd.grids_match(first_sig, second_sig))
        self.assertFalse(dd.grids_match(first_sig, third_sig))
        with self.assertRaises(dd.DataPipelineError):
            dd.assert_same_grid(
                first_sig, third_sig, "s2_composite", "worldcover_gs"
            )


class NodataHandlingTests(unittest.TestCase):
    def test_valid_pixels_clipped_to_one_and_invalid_are_nan(self):
        dn = np.array([[0, 2000], [500, 4000]], dtype=np.uint16)
        mask = np.array([[True, True], [False, True]])
        result = dd.apply_scene_offset(dn, 1000, mask)
        self.assertEqual(result.dtype, np.float32)
        self.assertEqual(float(result[0, 0]), 1.0)      # 0 - 1000 clipped
        self.assertEqual(float(result[0, 1]), 1000.0)    # 2000 - 1000
        self.assertTrue(np.isnan(result[1, 0]))          # masked
        self.assertEqual(float(result[1, 1]), 3000.0)    # 4000 - 1000

    def test_nobs_zero_produces_nodata_zero(self):
        median = np.array([[[0.0, 5.0], [np.nan, 7.0]]], dtype=np.float32)
        nobs = np.array([[0, 1], [0, 1]], dtype=np.uint8)
        result = dd.finalize_composite(median, nobs)
        self.assertEqual(result.dtype, np.uint16)
        self.assertEqual(int(result[0, 0, 0]), 0)
        self.assertEqual(int(result[0, 1, 0]), 0)
        self.assertEqual(int(result[0, 0, 1]), 5)
        self.assertEqual(int(result[0, 1, 1]), 7)

    def test_observed_low_reflectance_is_at_least_one(self):
        median = np.array([[0.0, 0.2]], dtype=np.float32)
        nobs = np.array([[1, 1]], dtype=np.uint8)
        result = dd.finalize_composite(median, nobs)
        np.testing.assert_array_equal(result, [[1, 1]])

    def test_nobs_zero_remains_distinguishable_from_valid(self):
        median = np.array([[0.0, 1.0]], dtype=np.float32)
        nobs = np.array([[0, 1]], dtype=np.uint8)
        result = dd.finalize_composite(median, nobs)
        self.assertEqual(int(result[0, 0]), 0)
        self.assertGreaterEqual(int(result[0, 1]), 1)

    def test_observation_counts_capped_at_255(self):
        counts = np.array([0, 1, 255, 300, 1000], dtype=np.uint16)
        result = dd.cap_observation_counts(counts)
        np.testing.assert_array_equal(result, [0, 1, 255, 255, 255])
        self.assertEqual(result.dtype, np.uint8)

    def test_scl_valid_mask(self):
        scl = np.arange(12, dtype=np.uint8).reshape(3, 4)
        mask = dd.build_scl_valid_mask(scl)
        expected = np.isin(scl, [4, 5, 6])
        np.testing.assert_array_equal(mask, expected)
        for value in (0, 1, 2, 3, 7, 8, 9, 10, 11):
            self.assertFalse(bool(dd.build_scl_valid_mask(np.array([value]))[0]))
        for value in (4, 5, 6):
            self.assertTrue(bool(dd.build_scl_valid_mask(np.array([value]))[0]))

    def test_scl_mixed_array_keeps_only_clear_surface_classes(self):
        scl = np.array(
            [
                [0, 1, 2, 3],
                [4, 5, 6, 7],
                [8, 9, 10, 11],
            ],
            dtype=np.uint8,
        )
        mask = dd.build_scl_valid_mask(scl)
        expected = np.array(
            [
                [False, False, False, False],
                [True, True, True, False],
                [False, False, False, False],
            ]
        )
        np.testing.assert_array_equal(mask, expected)
        self.assertEqual(set(dd.SCL_VALID_CLASSES), {4, 5, 6})
        self.assertNotIn(7, dd.SCL_VALID_CLASSES)
        self.assertIn(7, dd.SCL_MASKED_CLASSES)
        self.assertFalse(
            set(dd.SCL_VALID_CLASSES) & set(dd.SCL_MASKED_CLASSES)
        )
        self.assertEqual(
            set(dd.SCL_VALID_CLASSES) | set(dd.SCL_MASKED_CLASSES),
            set(range(12)),
        )


class ClassStatisticsTests(unittest.TestCase):
    def test_counts_and_percentages_exclude_ignore(self):
        labels = np.array(
            [0] * 1 + [1] * 2 + [2] * 3 + [3] * 4 + [4] * 5 + [255] * 5,
            dtype=np.uint8,
        )
        statistics = dd.compute_class_statistics(labels)
        self.assertEqual(statistics["counts"], {0: 1, 1: 2, 2: 3, 3: 4, 4: 5})
        self.assertEqual(statistics["labelled_pixel_count"], 15)
        self.assertEqual(statistics["ignored_pixel_count"], 5)
        self.assertEqual(statistics["total_pixel_count"], 20)
        self.assertAlmostEqual(sum(statistics["percentages"].values()), 100.0)

    def test_under_one_percent_warning(self):
        labels = np.array(
            [0] * 1 + [1] * 50 + [2] * 50 + [3] * 50 + [4] * 49 + [255] * 10,
            dtype=np.uint8,
        )
        statistics = dd.compute_class_statistics(labels)
        self.assertEqual(dd.classes_below_threshold(statistics), [0])

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            dd.print_class_report(statistics)
        report = output.getvalue()
        self.assertIn("Water", report)
        self.assertIn("WARNING", report)
        self.assertIn("below 1.0%", report)

    def test_no_labelled_pixels_does_not_divide_by_zero(self):
        statistics = dd.compute_class_statistics(
            np.full((4, 4), 255, dtype=np.uint8)
        )
        self.assertEqual(statistics["labelled_pixel_count"], 0)
        self.assertEqual(statistics["percentages"][0], 0.0)

    def test_nobs_statistics(self):
        nobs = np.array([[0, 1], [0, 3]], dtype=np.uint8)
        statistics = dd.compute_nobs_statistics(nobs)
        self.assertEqual(statistics["min"], 0)
        self.assertEqual(statistics["max"], 3)
        self.assertEqual(statistics["zero_count"], 2)
        self.assertEqual(statistics["zero_percent"], 50.0)


class OffsetSelectionTests(unittest.TestCase):
    def test_metadata_scale_offset_is_converted_to_dn(self):
        item = {
            "id": "scene-metadata",
            "properties": {"s2:processing_baseline": "05.00"},
            "assets": {
                "B04": {
                    "raster:bands": [{"scale": 0.0001, "offset": -0.1}]
                }
            },
        }
        offset, method = dd.select_boa_offset(item)
        self.assertEqual(offset, 1000)
        self.assertIn("metadata", method)

    def test_metadata_zero_offset(self):
        item = {
            "assets": {
                "B02": {"raster:bands": [{"scale": 0.0001, "offset": 0.0}]}
            },
            "properties": {"s2:processing_baseline": "04.00"},
        }
        offset, method = dd.select_boa_offset(item)
        self.assertEqual(offset, 0)
        self.assertIn("metadata", method)

    def test_fallback_old_baseline(self):
        item = {
            "assets": {},
            "properties": {"s2:processing_baseline": "03.00"},
        }
        offset, method = dd.select_boa_offset(item)
        self.assertEqual(offset, 0)
        self.assertIn("fallback", method)

    def test_fallback_new_baselines(self):
        for baseline in ("04.00", "04.10", "05.00"):
            item = {
                "assets": {},
                "properties": {"s2:processing_baseline": baseline},
            }
            offset, method = dd.select_boa_offset(item)
            self.assertEqual(offset, 1000, baseline)
            self.assertIn("fallback", method)

    def test_fallback_unknown_baseline(self):
        item = {"assets": {}, "properties": {}}
        offset, _ = dd.select_boa_offset(item)
        self.assertEqual(offset, 0)

    def test_scene_record_contains_offset_handling(self):
        item = {
            "id": "scene-1",
            "properties": {
                "datetime": "2023-02-01T05:00:00Z",
                "eo:cloud_cover": 12.5,
                "s2:processing_baseline": "04.00",
            },
            "assets": {},
        }
        record = dd.build_scene_record(item)
        self.assertEqual(record["id"], "scene-1")
        self.assertEqual(record["boa_offset_dn"], 1000)
        self.assertTrue(record["offset_applied_before_compositing"])


class UtmSelectionTests(unittest.TestCase):
    def test_bengaluru_is_epsg_32643(self):
        self.assertEqual(dd.utm_epsg_from_lonlat(77.5946, 12.9716), 32643)

    def test_southern_hemisphere_uses_327xx(self):
        self.assertEqual(dd.utm_epsg_from_lonlat(77.5946, -12.9716), 32743)

    def test_invalid_longitude_raises(self):
        with self.assertRaises(dd.DataPipelineError):
            dd.utm_epsg_from_lonlat(200.0, 12.0)


class SceneDeduplicationTests(unittest.TestCase):
    def test_prefers_newer_processing_version(self):
        older = make_scene_item("scene-v1", baseline="04.00")
        newer = make_scene_item("scene-v2", baseline="05.00")
        retained, discarded = dd.deduplicate_scenes([older, newer])

        self.assertEqual([item["id"] for item in retained], ["scene-v2"])
        self.assertEqual(len(discarded), 1)
        self.assertEqual(discarded[0]["id"], "scene-v1")
        self.assertEqual(discarded[0]["reason"], "duplicate_acquisition")
        self.assertEqual(discarded[0]["duplicate_of"], "scene-v2")
        self.assertEqual(
            discarded[0]["acquisition_key"],
            {
                "datetime": "2023-01-01T05:30:00.000000+00:00",
                "platform": "sentinel-2a",
                "mgrs_tile": "43PGM",
            },
        )

    def test_equal_processing_version_uses_id_tiebreak(self):
        first = make_scene_item("scene-b", baseline="04.00")
        second = make_scene_item("scene-a", baseline="04.00")
        retained, discarded = dd.deduplicate_scenes([first, second])

        self.assertEqual([item["id"] for item in retained], ["scene-a"])
        self.assertEqual([record["id"] for record in discarded], ["scene-b"])

    def test_unavailable_processing_version_uses_id_tiebreak(self):
        first = make_scene_item("scene-z", baseline=None)
        second = make_scene_item("scene-a", baseline=None)
        retained, discarded = dd.deduplicate_scenes([first, second])

        self.assertEqual([item["id"] for item in retained], ["scene-a"])
        self.assertEqual([record["id"] for record in discarded], ["scene-z"])

    def test_mixed_processing_metadata_falls_back_to_id_tiebreak(self):
        known = make_scene_item("scene-z", baseline="05.00")
        unknown = make_scene_item("scene-a", baseline=None)
        retained, discarded = dd.deduplicate_scenes([known, unknown])

        self.assertEqual([item["id"] for item in retained], ["scene-a"])
        self.assertEqual([record["id"] for record in discarded], ["scene-z"])

    def test_processing_version_from_product_uri(self):
        item = {
            "id": "uri-scene",
            "properties": {
                "s2:product_uri": (
                    "S2B_MSIL2A_20230101T053009_N0500_R123_T43PGM_20230101T073000.SAFE"
                )
            },
            "assets": {},
        }
        self.assertEqual(dd.processing_version_rank(item), (5, 0))

    def test_different_times_on_same_date_are_retained(self):
        first = make_scene_item(
            "scene-morning", datetime_value="2023-01-01T05:30:00Z"
        )
        second = make_scene_item(
            "scene-later", datetime_value="2023-01-01T06:30:00Z"
        )
        retained, discarded = dd.deduplicate_scenes([first, second])

        self.assertEqual(
            [item["id"] for item in retained], ["scene-morning", "scene-later"]
        )
        self.assertEqual(discarded, [])

    def test_different_mgrs_tiles_are_retained(self):
        first = make_scene_item("scene-tile-a", tile="43PGM")
        second = make_scene_item("scene-tile-b", tile="43PGN")
        retained, discarded = dd.deduplicate_scenes([first, second])

        self.assertEqual(len(retained), 2)
        self.assertEqual(discarded, [])

    def test_different_platforms_are_retained(self):
        first = make_scene_item("scene-2a", platform="sentinel-2a")
        second = make_scene_item("scene-2b", platform="sentinel-2b")
        retained, discarded = dd.deduplicate_scenes([first, second])

        self.assertEqual(len(retained), 2)
        self.assertEqual(discarded, [])

    def test_missing_or_insufficient_metadata_is_retained(self):
        items = [
            make_scene_item("scene-base"),
            make_scene_item("scene-no-platform", platform=None),
            make_scene_item("scene-no-tile", tile=None),
            make_scene_item("scene-no-datetime", datetime_value=None),
            make_scene_item("scene-date-only", datetime_value="2023-01-01"),
            make_scene_item("scene-bad-datetime", datetime_value="not-a-date"),
        ]
        retained, discarded = dd.deduplicate_scenes(items)

        self.assertEqual(len(retained), len(items))
        self.assertEqual(discarded, [])

    def test_deduplication_is_independent_of_input_order(self):
        items = [
            make_scene_item("scene-v1", baseline="04.00"),
            make_scene_item("scene-v2", baseline="05.00"),
            make_scene_item(
                "scene-later", datetime_value="2023-01-01T06:30:00Z"
            ),
            make_scene_item("scene-tile-b", tile="43PGN"),
            make_scene_item("scene-2b", platform="sentinel-2b"),
            make_scene_item("scene-no-platform", platform=None),
        ]

        expected = None
        for permutation in itertools.permutations(items):
            retained, discarded = dd.deduplicate_scenes(permutation)
            snapshot = (
                [item["id"] for item in retained],
                [
                    (
                        record["id"],
                        record["reason"],
                        record.get("duplicate_of"),
                    )
                    for record in discarded
                ],
            )
            if expected is None:
                expected = snapshot
            else:
                self.assertEqual(snapshot, expected)

    def test_search_applies_cloud_filter_dedup_and_provenance(self):
        items = [
            make_scene_item("scene-cloudy", cloud=80.0),
            make_scene_item("scene-v1", baseline="04.00"),
            make_scene_item("scene-v2", baseline="05.00"),
            make_scene_item(
                "scene-other-time",
                datetime_value="2023-01-01T06:30:00Z",
            ),
        ]
        catalog = _FakeCatalog(items)
        result = dd.search_sentinel2_scenes_with_provenance(
            catalog,
            bbox=(77.5, 12.8, 77.6, 12.9),
            start=date(2023, 1, 1),
            end=date(2023, 1, 2),
            cloud_cover=30.0,
        )

        self.assertEqual(result["discovered_count"], 4)
        self.assertEqual(result["after_cloud_filter_count"], 3)
        self.assertEqual(result["duplicate_discarded_count"], 1)
        self.assertEqual(result["retained_count"], 2)
        self.assertEqual(
            result["retained_scene_ids"], ["scene-v2", "scene-other-time"]
        )
        reasons = {
            record["id"]: record["reason"]
            for record in result["discarded_scenes"]
        }
        self.assertEqual(reasons["scene-cloudy"], "cloud_cover_exceeded")
        self.assertEqual(reasons["scene-v1"], "duplicate_acquisition")
        self.assertEqual(
            catalog.last_search_kwargs["collections"], ["sentinel-2-l2a"]
        )

        public_items = dd.search_sentinel2_scenes(
            catalog,
            bbox=(77.5, 12.8, 77.6, 12.9),
            start=date(2023, 1, 1),
            end=date(2023, 1, 2),
            cloud_cover=30.0,
        )
        self.assertEqual(
            [item["id"] for item in public_items],
            result["retained_scene_ids"],
        )


class CliValidationTests(unittest.TestCase):
    def _base_args(self):
        return [
            "--name",
            "test_aoi",
            "--bbox",
            "77.55",
            "12.80",
            "77.65",
            "12.90",
            "--start",
            "2023-01-01",
            "--end",
            "2023-04-30",
        ]

    def test_name_validation(self):
        self.assertEqual(dd.validate_aoi_name("blr_south-1"), "blr_south-1")
        for bad in ("bad name", "bad/name", "", "bad.name", "a" * 300 + "!"):
            with self.assertRaises(dd.DataPipelineError):
                dd.validate_aoi_name(bad)

    def test_bbox_validation(self):
        self.assertEqual(
            dd.validate_bbox((77.45, 12.70, 77.75, 13.00)),
            (77.45, 12.70, 77.75, 13.00),
        )
        bad_boxes = [
            (77.75, 12.70, 77.45, 13.00),  # west >= east
            (77.45, 13.00, 77.75, 12.70),  # south >= north
            (-181.0, 12.70, 77.75, 13.00),  # invalid longitude
            (77.45, -91.0, 77.75, 13.00),  # invalid latitude
            (77.45, 12.70, 78.75, 13.00),  # > 1 degree wide
            (77.45, 12.70, 77.75, 13.80),  # > 1 degree tall
            (float("nan"), 12.70, 77.75, 13.00),
        ]
        for bbox in bad_boxes:
            with self.assertRaises(dd.DataPipelineError):
                dd.validate_bbox(bbox)

    def test_date_validation(self):
        self.assertEqual(
            dd.validate_date_range(date(2023, 1, 1), date(2023, 4, 30)),
            (date(2023, 1, 1), date(2023, 4, 30)),
        )
        with self.assertRaises(dd.DataPipelineError):
            dd.validate_date_range(date(2023, 4, 30), date(2023, 1, 1))
        with self.assertRaises(dd.DataPipelineError):
            dd.validate_date_range(date(2023, 1, 1), date(2023, 1, 1))

    def test_strict_iso_date_parser(self):
        self.assertEqual(dd.parse_iso_date("2023-02-28"), date(2023, 2, 28))
        for bad in ("2023-2-1", "2023-13-01", "01/02/2023", "not-a-date"):
            with self.assertRaises(Exception):
                dd.parse_iso_date(bad)

    def test_label_year_validation(self):
        for good in (2020, 2021):
            self.assertEqual(dd.validate_label_year(good), good)
        for bad in (2019, 2022, 0):
            with self.assertRaises(dd.DataPipelineError):
                dd.validate_label_year(bad)

    def test_cloud_cover_validation(self):
        self.assertEqual(dd.validate_cloud_cover(30), 30.0)
        for bad in (-1, 101, float("nan")):
            with self.assertRaises(dd.DataPipelineError):
                dd.validate_cloud_cover(bad)

    def test_argparse_rejects_bad_name(self):
        args = self._base_args()
        args[1] = "bad name"
        with self.assertRaises(SystemExit):
            dd.build_parser().parse_args(args)

    def test_main_rejects_bad_bbox_without_network(self):
        args = self._base_args()
        args[3:7] = ["77.65", "12.80", "77.55", "12.90"]
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            return_code = dd.main(args)
        self.assertEqual(return_code, 2)
        self.assertIn("west", stderr.getvalue())

    def test_main_rejects_bad_dates_without_network(self):
        args = self._base_args()
        args[args.index("--start") + 1] = "2023-05-01"
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            return_code = dd.main(args)
        self.assertEqual(return_code, 2)
        self.assertIn("--start", stderr.getvalue())

    def test_main_rejects_bad_label_year_without_network(self):
        args = self._base_args() + ["--label-year", "2019"]
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            return_code = dd.main(args)
        self.assertEqual(return_code, 2)
        self.assertIn("label-year", stderr.getvalue())

    def test_main_rejects_oversize_bbox_without_network(self):
        args = self._base_args()
        args[3:7] = ["77.0", "12.0", "78.5", "13.5"]
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            return_code = dd.main(args)
        self.assertEqual(return_code, 2)
        self.assertIn("too large", stderr.getvalue())

    def test_dry_run_makes_no_network_call(self):
        with tempfile.TemporaryDirectory() as temporary:
            args = self._base_args() + [
                "--output-root",
                temporary,
                "--dry-run",
            ]
            stdout = io.StringIO()
            with mock.patch.object(
                dd,
                "run_acquisition",
                side_effect=AssertionError("network path must not run"),
            ), contextlib.redirect_stdout(stdout):
                return_code = dd.main(args)
            self.assertEqual(return_code, 0)
            output = stdout.getvalue().lower()
            self.assertIn("dry run", output)
            self.assertIn("no network requests were made", output)
            self.assertIn("epsg:32643", output)
            self.assertIn("b01", output)


class OutputWritingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self._tmp.name)
        self.grid = dd.OutputGrid(
            crs="EPSG:32643",
            transform=from_origin(765000, 1438000, 10, 10),
            width=8,
            height=6,
            resolution=10,
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_single_band_2d_array_is_written_with_metadata(self):
        path = self.tmpdir / "worldcover_gs.tif"
        array = np.arange(48, dtype=np.uint8).reshape(6, 8)
        dd.write_raster_atomic(
            path,
            array,
            dd.build_raster_profile(self.grid, 1, "uint8", 255, predictor=1),
            ("geospectra_class",),
        )
        with rasterio.open(path) as source:
            self.assertEqual(source.count, 1)
            self.assertEqual(source.dtypes[0], "uint8")
            self.assertEqual(source.nodata, 255)
            self.assertEqual(source.descriptions, ("geospectra_class",))
            np.testing.assert_array_equal(source.read(1), array)

    def test_multiband_descriptions_and_nodata(self):
        path = self.tmpdir / "s2_composite.tif"
        array = np.ones((12, 6, 8), dtype=np.uint16)
        dd.write_raster_atomic(
            path,
            array,
            dd.build_raster_profile(self.grid, 12, "uint16", 0, predictor=2),
            dd.FULL_BANDS,
        )
        with rasterio.open(path) as source:
            self.assertEqual(source.count, 12)
            self.assertEqual(source.nodata, 0)
            self.assertEqual(source.descriptions, dd.FULL_BANDS)


class ManifestAndYearTests(unittest.TestCase):
    def test_worldcover_year_filter(self):
        items = [
            {"id": "ESA_WorldCover_10m_2020_v100_N09E072_Map"},
            {"id": "ESA_WorldCover_10m_2021_v200_N09E072_Map"},
            {"id": "tile", "properties": {"esa_worldcover:year": 2021}},
        ]
        selected = dd.filter_worldcover_items(items, 2021)
        self.assertEqual(len(selected), 2)

    def test_manifest_band_order_and_unet_indices(self):
        grid = dd.compute_output_grid(
            (77.55, 12.80, 77.65, 12.90), 32643
        )
        labels = np.array([0, 1, 2, 3, 4, 255], dtype=np.uint8)
        class_statistics = dd.compute_class_statistics(labels)
        nobs_statistics = dd.compute_nobs_statistics(
            np.array([0, 1, 2], dtype=np.uint8)
        )
        manifest = dd.build_manifest(
            aoi_name="test_aoi",
            bbox=(77.55, 12.80, 77.65, 12.90),
            start=date(2023, 1, 1),
            end=date(2023, 4, 30),
            label_year=2021,
            cloud_cover=30.0,
            scene_records=[],
            worldcover_item_ids=["wc-2021"],
            grid=grid,
            class_statistics=class_statistics,
            nobs_statistics=nobs_statistics,
        )
        self.assertEqual(manifest["output_grid"]["crs"], "EPSG:32643")
        self.assertEqual(manifest["bands"]["order"], list(dd.FULL_BANDS))
        self.assertEqual(
            manifest["bands"]["unet_band_indices_1based"],
            [2, 3, 4, 8, 11, 12],
        )
        self.assertEqual(manifest["labels"]["class_mapping"]["4"]["worldcover_code"], 60)
        self.assertEqual(manifest["nodata"]["s2_composite"], 0)
        self.assertIsNone(manifest["nodata"]["s2_nobs"])
        self.assertIn("generated_utc", manifest)

    def test_manifest_records_scene_selection_provenance(self):
        grid = dd.compute_output_grid(
            (77.55, 12.80, 77.65, 12.90), 32643
        )
        labels = np.array([0, 1, 2, 3, 4, 255], dtype=np.uint8)
        provenance = {
            "discovered_count": 4,
            "after_cloud_filter_count": 3,
            "duplicate_discarded_count": 1,
            "retained_count": 2,
            "retained_scene_ids": ["scene-a", "scene-b"],
            "discarded_scenes": [
                {
                    "id": "scene-c",
                    "reason": "duplicate_acquisition",
                    "duplicate_of": "scene-a",
                },
                {
                    "id": "scene-d",
                    "reason": "cloud_cover_exceeded",
                    "eo:cloud_cover": 80.0,
                },
            ],
        }
        manifest = dd.build_manifest(
            aoi_name="test_aoi",
            bbox=(77.55, 12.80, 77.65, 12.90),
            start=date(2023, 1, 1),
            end=date(2023, 4, 30),
            label_year=2021,
            cloud_cover=30.0,
            scene_records=[{"id": "scene-a"}, {"id": "scene-b"}],
            worldcover_item_ids=["wc-2021"],
            grid=grid,
            class_statistics=dd.compute_class_statistics(labels),
            nobs_statistics=dd.compute_nobs_statistics(
                np.array([0, 1, 2], dtype=np.uint8)
            ),
            scene_provenance=provenance,
        )

        sources = manifest["sources"]
        self.assertEqual(sources["scene_count"], 2)
        self.assertEqual(sources["scenes_discovered"], 4)
        self.assertEqual(sources["scenes_after_cloud_filter"], 3)
        self.assertEqual(sources["duplicate_scenes_discarded"], 1)
        self.assertEqual(sources["unique_scenes_retained"], 2)
        self.assertEqual(sources["retained_scene_ids"], ["scene-a", "scene-b"])
        self.assertEqual(
            sources["discarded_scene_ids"], ["scene-c", "scene-d"]
        )
        self.assertEqual(
            sources["discarded_scenes"], provenance["discarded_scenes"]
        )
        self.assertFalse(sources["deduplication"]["calendar_date_alone_used"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
