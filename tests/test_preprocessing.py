"""Preprocessing tests that do not require the pretrained model.

Run with either:
    python -m unittest discover -s tests -v
    python tests/test_preprocessing.py
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import rasterio
import torch
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "terramind"))
from inference_sentinel2 import preprocess_sentinel2  # noqa: E402


def write_raster(path, array, dtype, crs="EPSG:32633"):
    bands, height, width = array.shape
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=bands,
        dtype=dtype,
        crs=crs,
        transform=from_origin(0, height, 10, 10),
    ) as dst:
        dst.write(array.astype(dtype))


class PreprocessingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write_uint16(self, bands=13, size=64, fill=1000, name="s2.tif"):
        array = np.full((bands, size, size), fill, dtype=np.uint16)
        path = self.tmpdir / name
        write_raster(path, array, "uint16")
        return path

    def test_valid_13_band_input(self):
        path = self._write_uint16()
        tensor = preprocess_sentinel2(path)
        self.assertIsInstance(tensor, torch.Tensor)
        self.assertEqual(tuple(tensor.shape), (1, 12, 224, 224))

    def test_band_removal_uses_index_10(self):
        # All bands are 1000 except index 10, which is huge. After removal and
        # /10000 scaling, values should be ~0.1, not ~6.5.
        array = np.full((13, 64, 64), 1000, dtype=np.uint16)
        array[10, :, :] = 65535
        path = self.tmpdir / "band10.tif"
        write_raster(path, array, "uint16")

        tensor = preprocess_sentinel2(path)
        self.assertLess(float(tensor.max()), 1.0)

    def test_output_channel_count(self):
        path = self._write_uint16()
        tensor = preprocess_sentinel2(path)
        self.assertEqual(tensor.shape[1], 12)

    def test_output_spatial_dimensions_default(self):
        path = self._write_uint16()
        tensor = preprocess_sentinel2(path)
        self.assertEqual(tuple(tensor.shape[2:]), (224, 224))

    def test_output_spatial_dimensions_custom(self):
        path = self._write_uint16()
        tensor = preprocess_sentinel2(path, output_size=128)
        self.assertEqual(tuple(tensor.shape[2:]), (128, 128))

    def test_output_dtype(self):
        path = self._write_uint16()
        tensor = preprocess_sentinel2(path)
        self.assertEqual(tensor.dtype, torch.float32)

    def test_already_12_band_input(self):
        path = self._write_uint16(bands=12, name="s2_12.tif")
        tensor = preprocess_sentinel2(path)
        self.assertEqual(tensor.shape[1], 12)

    def test_reflectance_scaling_applied(self):
        path = self._write_uint16(fill=1000)
        tensor = preprocess_sentinel2(path)
        # 1000 / 10000 = 0.1
        self.assertAlmostEqual(float(tensor.mean()), 0.1, places=4)

    def test_no_scaling_when_values_small(self):
        array = np.full((13, 64, 64), 0.5, dtype=np.float32)
        path = self.tmpdir / "reflectance.tif"
        write_raster(path, array, "float32")
        tensor = preprocess_sentinel2(path)
        self.assertAlmostEqual(float(tensor.mean()), 0.5, places=4)

    def test_invalid_file_path(self):
        with self.assertRaises(FileNotFoundError):
            preprocess_sentinel2(self.tmpdir / "missing.tif")

    def test_unexpected_band_count(self):
        path = self._write_uint16(bands=10, name="s2_10.tif")
        with self.assertRaises(ValueError):
            preprocess_sentinel2(path)

    def test_non_finite_values(self):
        array = np.full((13, 64, 64), 1000.0, dtype=np.float32)
        array[0, 0, 0] = np.nan
        path = self.tmpdir / "nan.tif"
        write_raster(path, array, "float32")
        with self.assertRaises(ValueError):
            preprocess_sentinel2(path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
