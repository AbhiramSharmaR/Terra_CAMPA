"""Offline unittest coverage for CHIRPS CSV reuse validation.

These tests verify that run_chirps correctly validates existing CSV files
before reuse:

* a header-only CSV is not reused;
* a CSV missing any required month (including the 12 months before the study
  window, which Phase 2 needs for the previous monsoon) triggers a refetch;
* a complete CSV is reused with zero fetch calls;
* an older Phase 1 CSV without the 12 prior months triggers a refetch;
* an empty fetch result yields status ``failed``, not ``ok``.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path
from typing import Any
from unittest import mock
from unittest.mock import MagicMock

from src.audit.cache import PlotPaths
from src.audit.sources.chirps import (
    _write_csv,
    _write_meta_sidecar,
    chirps_months_needed,
    run_chirps,
)

WINDOW = (date(2022, 1, 1), date(2022, 2, 28))
CLIMATOLOGY = (2000, 2020)


def _config() -> Any:
    cfg = MagicMock()
    cfg.chirps_enabled = True
    cfg.chirps_method = "erddap"
    cfg.chirps_erddap_url = (
        "https://coastwatch.pfeg.noaa.gov/erddap/griddap/chirps20GlobalMonthlyP05"
    )
    cfg.chirps_erddap_variable = "precip"
    cfg.http_timeout_s = 30.0
    cfg.chirps_climatology_start_year = CLIMATOLOGY[0]
    cfg.chirps_climatology_end_year = CLIMATOLOGY[1]
    cfg.chirps_local_dir = None
    return cfg


def _grid() -> Any:
    grid = MagicMock()
    grid.bounds = (500000.0, 1000000.0, 510000.0, 1010000.0)
    grid.crs = "EPSG:32632"
    return grid


def _rows_for(months) -> list[dict[str, Any]]:
    return [
        {
            "year": int(year),
            "month": int(month),
            "precip_mm": 100.0 + month,
            "n_pixels": 1,
            "source": "erddap",
        }
        for year, month in months
    ]


def _complete_rows() -> list[dict[str, Any]]:
    return _rows_for(chirps_months_needed(WINDOW, _config()))


class ChirpsReuseTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory(prefix="chirps_reuse_")
        self.root = Path(self._temporary.name)
        self.paths = PlotPaths(self.root, "chirps_plot", "a" * 64)
        self.config = _config()

    def tearDown(self):
        self._temporary.cleanup()

    def _run(self, fetch):
        with mock.patch(
            "src.audit.sources.chirps.fetch_chirps_monthly", new=fetch
        ):
            return run_chirps(
                self.config, _grid(), WINDOW, self.paths, overwrite=False
            )

    def test_header_only_csv_not_reused(self):
        csv_path = self.paths.chirps_csv
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        csv_path.write_text(
            "year,month,precip_mm,n_pixels,source\n", encoding="utf-8"
        )
        _write_meta_sidecar(csv_path, [])

        calls: list[bool] = []

        def fetch(window, cfg, bbox, out_csv, external_dir):
            calls.append(True)
            rows = _rows_for([(2022, 1), (2022, 2)])
            _write_csv(out_csv, rows)
            _write_meta_sidecar(Path(out_csv), [])
            return {
                "rows": rows,
                "errors": [],
                "beyond": [],
                "details": {"method": "erddap"},
            }

        result = self._run(fetch)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["n_items"], 2)
        self.assertIs(result["details"]["reused"], False)
        self.assertEqual(result["details"]["n_rows"], 2)

    def test_missing_month_triggers_refetch(self):
        complete = _complete_rows()
        # Drop one required month (April 2021) from the CSV.
        incomplete = [
            row for row in complete if not (row["year"] == 2021 and row["month"] == 4)
        ]
        _write_csv(self.paths.chirps_csv, incomplete)
        _write_meta_sidecar(self.paths.chirps_csv, [])

        calls: list[bool] = []

        def fetch(window, cfg, bbox, out_csv, external_dir):
            calls.append(True)
            rows = _complete_rows()
            _write_csv(out_csv, rows)
            _write_meta_sidecar(Path(out_csv), [])
            return {
                "rows": rows,
                "errors": [],
                "beyond": [],
                "details": {"method": "erddap"},
            }

        result = self._run(fetch)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["n_items"], len(complete))
        self.assertIs(result["details"]["reused"], False)

    def test_old_csv_without_prior_months_triggers_refetch(self):
        # Phase 1 only requested the study window and climatology months.
        study = [(2022, 1), (2022, 2)]
        climatology = [
            (year, month)
            for year in range(CLIMATOLOGY[0], CLIMATOLOGY[1] + 1)
            for month in (1, 2)
        ]
        _write_csv(self.paths.chirps_csv, _rows_for(study + climatology))
        _write_meta_sidecar(self.paths.chirps_csv, [])

        calls: list[bool] = []

        def fetch(window, cfg, bbox, out_csv, external_dir):
            calls.append(True)
            rows = _complete_rows()
            _write_csv(out_csv, rows)
            _write_meta_sidecar(Path(out_csv), [])
            return {
                "rows": rows,
                "errors": [],
                "beyond": [],
                "details": {"method": "erddap"},
            }

        result = self._run(fetch)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["status"], "ok")
        self.assertIs(result["details"]["reused"], False)

    def test_complete_csv_reused_without_fetch(self):
        complete = _complete_rows()
        _write_csv(self.paths.chirps_csv, complete)
        _write_meta_sidecar(self.paths.chirps_csv, [])

        calls: list[bool] = []

        def fetch(*args, **kwargs):
            calls.append(True)
            return {"rows": [], "errors": [], "beyond": [], "details": {}}

        result = self._run(fetch)
        self.assertEqual(calls, [])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["n_items"], len(complete))
        self.assertIs(result["details"]["reused"], True)
        self.assertEqual(result["details"]["n_rows"], len(complete))
        self.assertEqual(result["details"]["first_month"], "2000-01")
        self.assertEqual(result["details"]["last_month"], "2022-02")

    def test_empty_result_gives_failed_status(self):
        csv_path = self.paths.chirps_csv
        self.assertFalse(csv_path.exists())

        def fetch(window, cfg, bbox, out_csv, external_dir):
            errors = [
                {"year": 2022, "month": 1, "error": "HTTP 500"},
                {"year": 2022, "month": 2, "error": "HTTP 500"},
            ]
            _write_csv(out_csv, [])
            _write_meta_sidecar(Path(out_csv), [])
            return {
                "rows": [],
                "errors": errors,
                "beyond": [],
                "details": {"method": "erddap"},
            }

        result = self._run(fetch)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["n_items"], 0)
        self.assertIsNotNone(result["error"])
        self.assertIn("failed", result["error"].lower())
        self.assertIs(result["details"]["reused"], False)
        self.assertEqual(result["details"]["n_rows"], 0)
        self.assertIsNone(result["details"]["first_month"])
        self.assertIsNone(result["details"]["last_month"])
        self.assertFalse(csv_path.exists())


if __name__ == "__main__":
    unittest.main()
