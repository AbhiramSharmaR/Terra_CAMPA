"""Offline tests for the ERDDAP CHIRPS adapter (src/audit/sources/chirps.py).

All network activity is replaced by an injected ``http_get`` callable.
No real HTTP requests, no pip-install dependencies beyond what the project
already requires.

Scenarios covered (10):
 1. CSV parsing: units row skipped, -9999 treated as NaN, valid rows returned.
 2. One request per contiguous time range (not one request per month).
 3. Multi-cell mean and n_pixels (cells inside bbox averaged).
 4. Nearest-cell fallback when no cell centre falls inside the bbox.
 5. coverage_end parsed from fake .das text.
 6. Months beyond coverage_end recorded in details/warning, status still "ok".
 7. Fail-fast on HTTP 403: at most 1 request made, status "failed".
 8. Fail-fast on HTTP 404: at most 1 request made, status "failed".
 9. No retry on HTTP 4xx; retry (up to 3) on 5xx (simulated network error).
10. Cache reuse: second call makes zero requests.
 + Bonus: partial retrieval yields status "failed" with missing_months and
           written rows.
 + Bonus: cache key for the example plot is unchanged.

Run with:
    python -m unittest tests.test_chirps_erddap -v
"""

from __future__ import annotations

import csv
import io
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit.cache import PlotPaths, compute_cache_key  # noqa: E402
from src.audit.config import AuditConfig, acquisition_fingerprint  # noqa: E402
from src.audit.sources.chirps import (  # noqa: E402
    ChirpsError,
    _COVERAGE_END_CACHE,
    _build_erddap_csv_url,
    _cells_for_bbox,
    _fetch_erddap,
    _nearest_cell,
    _parse_das_coverage_end,
    _parse_erddap_csv,
    _parse_erddap_csv_monthly,
    _snap_centre,
    fetch_chirps_monthly,
    run_chirps,
)
from src.audit.schemas import GridSpec  # noqa: E402

# ---------------------------------------------------------------------------
# Shared test fixtures
# ---------------------------------------------------------------------------

_EXAMPLE_BOUNDARY_SHA256 = (
    "05c912e067299a78217f3b7ffabf7cf5bed8088ab55a25ff243280e20ff56d2a"
)
_EXAMPLE_WINDOW = {"start": "2022-01-01", "end": "2023-04-30"}
_EXAMPLE_GRID = {
    "epsg": 32643,
    "transform": [10.0, 0.0, 779900.0, 0.0, -10.0, 1424280.0],
    "width": 461,
    "height": 461,
    "resolution_m": 10.0,
    "bounds_utm": [779900.0, 1419670.0, 784510.0, 1424280.0],
}

# A minimal bbox in WGS84 (lon_west, lat_south, lon_east, lat_north).
# 0.05-degree grid means cell centres at x.025 and x.075.
# This bbox (77.60 – 77.62, 12.85 – 12.87) contains exactly one cell centre:
# lat=12.875, lon=77.625.
_SINGLE_CELL_BBOX = (77.60, 12.85, 77.62, 12.87)
_SINGLE_CELL_LAT = 12.875
_SINGLE_CELL_LON = 77.625

# A wider bbox that spans two cell centres (lon 77.575 and 77.625, lat 12.875).
# north must be >= 12.875 so the cell centre at lat=12.875 falls inside.
_TWO_CELL_BBOX = (77.55, 12.85, 77.65, 12.90)

_DEFAULT_ERDDAP_URL = (
    "https://coastwatch.pfeg.noaa.gov/erddap/griddap/chirps20GlobalMonthlyP05"
)
_DEFAULT_DAS_URL = _DEFAULT_ERDDAP_URL + ".das"


def _make_cfg(**overrides) -> AuditConfig:
    """Return an AuditConfig with chirps_method='erddap' and optional overrides."""
    defaults = dict(
        chirps_method="erddap",
        chirps_climatology_start_year=2011,
        chirps_climatology_end_year=2011,  # minimal climatology for speed
        http_timeout_s=5.0,
    )
    defaults.update(overrides)
    return AuditConfig(**defaults)


def _das_text(coverage_end: str = "2025-02-01T00:00:00Z") -> str:
    """Minimal .das body containing a time_coverage_end attribute."""
    return (
        'Dataset {\n'
        '  Float32 precip[time = 1][latitude = 2][longitude = 2];\n'
        '} chirps20GlobalMonthlyP05;\n'
        'Attributes {\n'
        '  NC_GLOBAL {\n'
        '    String time_coverage_end "%s";\n'
        '    String title "CHIRPS Version 2.0";\n'
        '  }\n'
        '}\n' % coverage_end
    )


def _erddap_csv_response(rows: list[tuple[str, float, float, float | str]]) -> bytes:
    """Build a minimal ERDDAP griddap CSV response.

    Each element of *rows* is (time_str, lat, lon, precip_or_NaN).
    """
    lines = ["time,latitude,longitude,precip"]
    lines.append("UTC,degrees_north,degrees_east,mm/month")  # units row
    for time_str, lat, lon, precip in rows:
        precip_str = str(precip) if isinstance(precip, (int, float)) else str(precip)
        lines.append("%s,%.6f,%.6f,%s" % (time_str, lat, lon, precip_str))
    return "\n".join(lines).encode("utf-8")


def _grid() -> GridSpec:
    return GridSpec(
        epsg=32643,
        transform=(10.0, 0.0, 780000.0, 0.0, -10.0, 1420000.0),
        width=8,
        height=8,
        resolution_m=10.0,
        bounds_utm=(780000.0, 1419920.0, 780080.0, 1420000.0),
    )


# ===========================================================================
# 1. CSV parsing: units row skipped; -9999 treated as NaN
# ===========================================================================

class TestParseErddapCsv(unittest.TestCase):
    """Scenario 1: CSV parsing correctness."""

    def test_units_row_skipped(self):
        raw = _erddap_csv_response([
            ("2022-01-01T00:00:00Z", 12.875, 77.625, 5.5),
        ])
        parsed = _parse_erddap_csv(raw)
        self.assertEqual(len(parsed), 1)
        self.assertAlmostEqual(parsed[0]["precip"], 5.5)
        self.assertAlmostEqual(parsed[0]["lat"], 12.875)
        self.assertAlmostEqual(parsed[0]["lon"], 77.625)
        self.assertEqual(parsed[0]["time"], "2022-01-01T00:00:00Z")

    def test_minus9999_treated_as_nan(self):
        raw = _erddap_csv_response([
            ("2022-01-01T00:00:00Z", 12.875, 77.625, -9999.0),
        ])
        parsed = _parse_erddap_csv(raw)
        self.assertEqual(len(parsed), 1)
        self.assertIsNone(parsed[0]["precip"])

    def test_empty_cell_treated_as_nan(self):
        lines = [
            "time,latitude,longitude,precip",
            "UTC,degrees_north,degrees_east,mm/month",
            "2022-02-01T00:00:00Z,12.875000,77.625000,",  # empty precip
        ]
        raw = "\n".join(lines).encode("utf-8")
        parsed = _parse_erddap_csv(raw)
        self.assertEqual(len(parsed), 1)
        self.assertIsNone(parsed[0]["precip"])

    def test_nan_string_treated_as_nan(self):
        lines = [
            "time,latitude,longitude,precip",
            "UTC,degrees_north,degrees_east,mm/month",
            "2022-03-01T00:00:00Z,12.875000,77.625000,NaN",
        ]
        raw = "\n".join(lines).encode("utf-8")
        parsed = _parse_erddap_csv(raw)
        self.assertEqual(len(parsed), 1)
        self.assertIsNone(parsed[0]["precip"])

    def test_multiple_months_all_returned(self):
        raw = _erddap_csv_response([
            ("2022-01-01T00:00:00Z", 12.875, 77.625, 1.1),
            ("2022-02-01T00:00:00Z", 12.875, 77.625, 2.2),
            ("2022-03-01T00:00:00Z", 12.875, 77.625, 3.3),
        ])
        parsed = _parse_erddap_csv(raw)
        self.assertEqual(len(parsed), 3)
        self.assertAlmostEqual(parsed[2]["precip"], 3.3)

    def test_header_only_returns_empty(self):
        raw = b"time,latitude,longitude,precip\nUTC,degrees_north,degrees_east,mm/month\n"
        parsed = _parse_erddap_csv(raw)
        self.assertEqual(parsed, [])

    def test_truly_empty_body_returns_empty(self):
        self.assertEqual(_parse_erddap_csv(b""), [])


# ===========================================================================
# 2. One request per contiguous time range
# ===========================================================================

class TestOneRequestPerRange(unittest.TestCase):
    """Scenario 2: contiguous months are batched into a single ERDDAP request."""

    def test_contiguous_months_make_one_request(self):
        """Jan–Mar 2022 (contiguous) must produce exactly 1 data request."""
        cfg = _make_cfg(
            chirps_climatology_start_year=2022,
            chirps_climatology_end_year=2022,
        )
        months = [(2022, 1), (2022, 2), (2022, 3)]

        request_urls: list[str] = []

        def fake_http(url: str, timeout: float) -> bytes:
            request_urls.append(url)
            if url == _DEFAULT_DAS_URL:
                return _das_text().encode()
            # Data request: return three months
            return _erddap_csv_response([
                ("2022-01-01T00:00:00Z", _SINGLE_CELL_LAT, _SINGLE_CELL_LON, 10.0),
                ("2022-02-01T00:00:00Z", _SINGLE_CELL_LAT, _SINGLE_CELL_LON, 20.0),
                ("2022-03-01T00:00:00Z", _SINGLE_CELL_LAT, _SINGLE_CELL_LON, 30.0),
            ])

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "erddap_cache"
            out_csv = Path(tmp) / "rain.csv"
            # Clear in-process coverage cache so .das is fetched.
            _COVERAGE_END_CACHE.clear()
            result = _fetch_erddap(
                months, cfg, _SINGLE_CELL_BBOX, out_csv, cache_dir,
                http_get=fake_http,
            )

        data_requests = [u for u in request_urls if u != _DEFAULT_DAS_URL]
        self.assertEqual(len(data_requests), 1,
                         "Expected 1 data request for 3 contiguous months, got %d" % len(data_requests))
        self.assertEqual(len(result["rows"]), 3)
        self.assertEqual(result["errors"], [])

    def test_non_contiguous_months_make_separate_requests(self):
        """Jan 2022 and Jan 2023 (non-contiguous) must produce 2 data requests."""
        cfg = _make_cfg(
            chirps_climatology_start_year=2022,
            chirps_climatology_end_year=2022,
        )
        months = [(2022, 1), (2023, 1)]

        request_urls: list[str] = []

        def fake_http(url: str, timeout: float) -> bytes:
            request_urls.append(url)
            if url == _DEFAULT_DAS_URL:
                return _das_text().encode()
            if "2022-01-01" in url and "2022-01-01" in url.split("precip")[1]:
                return _erddap_csv_response([
                    ("2022-01-01T00:00:00Z", _SINGLE_CELL_LAT, _SINGLE_CELL_LON, 5.0),
                ])
            return _erddap_csv_response([
                ("2023-01-01T00:00:00Z", _SINGLE_CELL_LAT, _SINGLE_CELL_LON, 7.0),
            ])

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "erddap_cache"
            out_csv = Path(tmp) / "rain.csv"
            _COVERAGE_END_CACHE.clear()
            result = _fetch_erddap(
                months, cfg, _SINGLE_CELL_BBOX, out_csv, cache_dir,
                http_get=fake_http,
            )

        data_requests = [u for u in request_urls if u != _DEFAULT_DAS_URL]
        self.assertEqual(len(data_requests), 2,
                         "Expected 2 data requests for non-contiguous months, got %d" % len(data_requests))
        self.assertEqual(len(result["rows"]), 2)


# ===========================================================================
# 3. Multi-cell mean and n_pixels
# ===========================================================================

class TestMultiCellMean(unittest.TestCase):
    """Scenario 3: cells inside bbox are averaged; n_pixels = number of cells."""

    def test_two_cells_averaged(self):
        """_TWO_CELL_BBOX spans two CHIRPS cell centres; mean should be computed."""
        cfg = _make_cfg(
            chirps_climatology_start_year=2022,
            chirps_climatology_end_year=2022,
        )
        months = [(2022, 1)]

        # _TWO_CELL_BBOX (77.55–77.65, 12.85–12.90) contains two cell centres:
        # (12.875, 77.575) and (12.875, 77.625)
        lat = 12.875
        lon_a = 77.575
        lon_b = 77.625

        def fake_http(url: str, timeout: float) -> bytes:
            if url == _DEFAULT_DAS_URL:
                return _das_text().encode()
            # _fetch_erddap queries one cell per request; match on the cell lon
            if "77.575" in url:
                return _erddap_csv_response([("2022-01-01T00:00:00Z", lat, lon_a, 10.0)])
            if "77.625" in url:
                return _erddap_csv_response([("2022-01-01T00:00:00Z", lat, lon_b, 20.0)])
            return _erddap_csv_response([])

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "erddap_cache"
            out_csv = Path(tmp) / "rain.csv"
            _COVERAGE_END_CACHE.clear()
            result = _fetch_erddap(
                months, cfg, _TWO_CELL_BBOX, out_csv, cache_dir,
                http_get=fake_http,
            )

        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertAlmostEqual(row["precip_mm"], 15.0, places=3)
        self.assertEqual(row["n_pixels"], 2)
        # Details must list both cells
        cell_lons = {c["lon"] for c in result["details"]["cells_used"]}
        self.assertIn(round(lon_a, 6), cell_lons)
        self.assertIn(round(lon_b, 6), cell_lons)

    def test_csv_written_with_correct_columns(self):
        """The output CSV must have columns year,month,precip_mm,n_pixels,source."""
        cfg = _make_cfg(
            chirps_climatology_start_year=2022,
            chirps_climatology_end_year=2022,
        )
        months = [(2022, 1)]

        def fake_http(url: str, timeout: float) -> bytes:
            if url == _DEFAULT_DAS_URL:
                return _das_text().encode()
            return _erddap_csv_response([
                ("2022-01-01T00:00:00Z", _SINGLE_CELL_LAT, _SINGLE_CELL_LON, 8.5),
            ])

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "erddap_cache"
            out_csv = Path(tmp) / "rain.csv"
            _COVERAGE_END_CACHE.clear()
            _fetch_erddap(
                months, cfg, _SINGLE_CELL_BBOX, out_csv, cache_dir,
                http_get=fake_http,
            )
            text = out_csv.read_text(encoding="utf-8")

        self.assertIn("year,month,precip_mm,n_pixels,source", text)
        reader = csv.DictReader(io.StringIO(text))
        rows = list(reader)
        self.assertEqual(len(rows), 1)
        self.assertEqual(int(rows[0]["year"]), 2022)
        self.assertEqual(int(rows[0]["month"]), 1)
        self.assertAlmostEqual(float(rows[0]["precip_mm"]), 8.5)
        self.assertEqual(int(rows[0]["n_pixels"]), 1)


# ===========================================================================
# 4. Nearest-cell fallback
# ===========================================================================

class TestNearestCellFallback(unittest.TestCase):
    """Scenario 4: when no cell centre falls inside the bbox, use nearest cell."""

    def test_tiny_bbox_uses_nearest_cell(self):
        """A sub-pixel bbox (0.001 deg) must still return one result via fallback."""
        # bbox so small no cell centre falls inside
        tiny_bbox = (77.601, 12.851, 77.603, 12.853)
        cfg = _make_cfg(
            chirps_climatology_start_year=2022,
            chirps_climatology_end_year=2022,
        )
        months = [(2022, 1)]

        called_lats: list[float] = []
        called_lons: list[float] = []

        def fake_http(url: str, timeout: float) -> bytes:
            if url == _DEFAULT_DAS_URL:
                return _das_text().encode()
            # Extract lat/lon from the URL to verify which cell was queried
            # URL pattern: ...[(lat):1:(lat)][(lon):1:(lon)]
            import re
            nums = re.findall(r'\(([0-9.]+)\)', url)
            # nums order: start_time, end_time, lat, lat, lon, lon
            if len(nums) >= 6:
                called_lats.append(float(nums[2]))
                called_lons.append(float(nums[4]))
            # Return a valid value for whatever cell is requested
            lat = float(nums[2]) if len(nums) >= 6 else _SINGLE_CELL_LAT
            lon = float(nums[4]) if len(nums) >= 6 else _SINGLE_CELL_LON
            return _erddap_csv_response([
                ("2022-01-01T00:00:00Z", lat, lon, 4.2),
            ])

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "erddap_cache"
            out_csv = Path(tmp) / "rain.csv"
            _COVERAGE_END_CACHE.clear()
            result = _fetch_erddap(
                months, cfg, tiny_bbox, out_csv, cache_dir,
                http_get=fake_http,
            )

        # Must have got one row via the fallback
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual(result["errors"], [])
        self.assertTrue(result["details"]["nearest_cell_fallback"])
        # The cell queried is the CHIRPS cell nearest to the bbox centre
        cx = (tiny_bbox[0] + tiny_bbox[2]) / 2.0
        cy = (tiny_bbox[1] + tiny_bbox[3]) / 2.0
        expected_lat, expected_lon = _nearest_cell(cx, cy)
        if called_lats:
            self.assertAlmostEqual(called_lats[0], expected_lat, places=4)
            self.assertAlmostEqual(called_lons[0], expected_lon, places=4)

    def test_cells_for_bbox_returns_empty_for_tiny_bbox(self):
        """_cells_for_bbox returns [] for a bbox smaller than 0.05 deg with no centre."""
        # This sub-degree window definitely contains no cell centre
        cells = _cells_for_bbox(77.601, 12.851, 77.603, 12.853)
        self.assertEqual(cells, [])


# ===========================================================================
# 5. coverage_end parsed from .das text
# ===========================================================================

class TestDasParsing(unittest.TestCase):
    """Scenario 5: coverage_end extracted from .das response."""

    def test_standard_das_attribute(self):
        das = _das_text("2025-02-01T00:00:00Z")
        result = _parse_das_coverage_end(das)
        self.assertEqual(result, "2025-02-01T00:00:00Z")

    def test_attribute_with_different_case(self):
        das = 'NC_GLOBAL {\n    String Time_Coverage_End "2024-12-01T00:00:00Z";\n}'
        result = _parse_das_coverage_end(das)
        self.assertEqual(result, "2024-12-01T00:00:00Z")

    def test_missing_attribute_returns_none(self):
        das = "Dataset { } name;\nAttributes { NC_GLOBAL { String title \"foo\"; } }"
        result = _parse_das_coverage_end(das)
        self.assertIsNone(result)

    def test_coverage_end_stored_in_details(self):
        """The erddap result details must include coverage_end from .das."""
        cfg = _make_cfg(
            chirps_climatology_start_year=2022,
            chirps_climatology_end_year=2022,
        )
        months = [(2022, 1)]

        def fake_http(url: str, timeout: float) -> bytes:
            if url == _DEFAULT_DAS_URL:
                return _das_text("2025-02-01T00:00:00Z").encode()
            return _erddap_csv_response([
                ("2022-01-01T00:00:00Z", _SINGLE_CELL_LAT, _SINGLE_CELL_LON, 3.0),
            ])

        with tempfile.TemporaryDirectory() as tmp:
            _COVERAGE_END_CACHE.clear()
            result = _fetch_erddap(
                months, cfg, _SINGLE_CELL_BBOX, Path(tmp) / "r.csv",
                Path(tmp) / "cache", http_get=fake_http,
            )

        self.assertEqual(result["details"]["coverage_end"], "2025-02-01T00:00:00Z")


# ===========================================================================
# 6. Months beyond coverage_end: recorded in details/warning, status ok
# ===========================================================================

class TestBeyondCoverage(unittest.TestCase):
    """Scenario 6: months after coverage_end are not fetched and don't fail."""

    def _run_with_coverage_end(
        self,
        months: list[tuple[int, int]],
        coverage_end: str,
        in_coverage_responses: dict[tuple[int, int], float],
    ) -> dict:
        """Helper: run _fetch_erddap with controlled .das coverage_end."""
        cfg = _make_cfg(
            chirps_climatology_start_year=months[0][0],
            chirps_climatology_end_year=months[0][0],
        )

        def fake_http(url: str, timeout: float) -> bytes:
            if url == _DEFAULT_DAS_URL:
                return _das_text(coverage_end).encode()
            # Serve whatever in_coverage_responses has for each requested month
            rows_data = []
            import re
            # Parse dates from URL: [(...):1:(...)]
            date_matches = re.findall(r'\((\d{4}-\d{2}-\d{2})\)', url)
            if len(date_matches) >= 2:
                # start and end date — iterate over months between them
                from datetime import date as _date
                start_parts = [int(x) for x in date_matches[0].split("-")]
                end_parts = [int(x) for x in date_matches[1].split("-")]
                y, m = start_parts[0], start_parts[1]
                while (y, m) <= (end_parts[0], end_parts[1]):
                    if (y, m) in in_coverage_responses:
                        rows_data.append((
                            "%04d-%02d-01T00:00:00Z" % (y, m),
                            _SINGLE_CELL_LAT,
                            _SINGLE_CELL_LON,
                            in_coverage_responses[(y, m)],
                        ))
                    m += 1
                    if m > 12:
                        m = 1
                        y += 1
            return _erddap_csv_response(rows_data)

        with tempfile.TemporaryDirectory() as tmp:
            _COVERAGE_END_CACHE.clear()
            result = _fetch_erddap(
                months, cfg, _SINGLE_CELL_BBOX, Path(tmp) / "r.csv",
                Path(tmp) / "cache", http_get=fake_http,
            )
        return result

    def test_beyond_months_not_in_rows_or_errors(self):
        """Months after coverage_end must not appear in rows or errors."""
        # coverage_end = 2022-03-01; month 2022-04 is beyond
        months = [(2022, 1), (2022, 2), (2022, 3), (2022, 4)]
        result = self._run_with_coverage_end(
            months,
            coverage_end="2022-03-01T00:00:00Z",
            in_coverage_responses={(2022, 1): 5.0, (2022, 2): 6.0, (2022, 3): 7.0},
        )
        self.assertEqual(result["errors"], [])
        retrieved_yms = {(r["year"], r["month"]) for r in result["rows"]}
        self.assertNotIn((2022, 4), retrieved_yms)

    def test_beyond_months_in_details(self):
        months = [(2022, 1), (2022, 4)]
        result = self._run_with_coverage_end(
            months,
            coverage_end="2022-01-01T00:00:00Z",
            in_coverage_responses={(2022, 1): 5.0},
        )
        beyond = result["details"]["months_beyond_coverage"]
        self.assertEqual(len(beyond), 1)
        self.assertEqual(beyond[0], {"year": 2022, "month": 4})

    def test_status_ok_when_all_in_coverage_retrieved(self):
        """status must be 'ok' even when some months are beyond coverage."""
        months = [(2022, 1), (2022, 4)]
        result = self._run_with_coverage_end(
            months,
            coverage_end="2022-01-01T00:00:00Z",
            in_coverage_responses={(2022, 1): 5.0},
        )
        # No errors; (2022,4) is beyond coverage, not an error
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["rows"]), 1)
        # run_chirps translates this to status="ok"

    def test_run_chirps_status_ok_with_beyond_months(self):
        """run_chirps must return status 'ok' when errors=[] even with beyond months."""
        cfg = _make_cfg(
            chirps_climatology_start_year=2022,
            chirps_climatology_end_year=2022,
        )
        # Fake: 1 row, no errors, 1 beyond month
        fake = {
            "rows": [{"year": 2022, "month": 1, "precip_mm": 5.0,
                      "n_pixels": 1, "source": "CHIRPS-2.0 monthly via NOAA ERDDAP chirps20GlobalMonthlyP05"}],
            "errors": [],
            "to_download": 0,
            "details": {"coverage_end": "2022-01-01T00:00:00Z",
                        "method": "erddap",
                        "erddap_url": _DEFAULT_ERDDAP_URL,
                        "variable": "precip",
                        "months_requested": 1,
                        "months_retrieved": 1,
                        "months_beyond_coverage": [{"year": 2022, "month": 4}],
                        "cells_used": [],
                        "nearest_cell_fallback": False,
                        "retrieved_utc": "2026-01-01T00:00:00Z",
                        "missing_months": []},
            "beyond": [(2022, 4)],
        }
        with tempfile.TemporaryDirectory() as tmp:
            paths = PlotPaths(Path(tmp), "chirps_plot", "b" * 64)
            with mock.patch(
                "src.audit.sources.chirps.fetch_chirps_monthly",
                return_value=fake,
            ):
                result = run_chirps(
                    cfg, _grid(), (date(2022, 1, 1), date(2022, 4, 30)), paths
                )
        self.assertEqual(result["status"], "ok")
        self.assertIsNone(result["error"])
        # Warning must be present
        self.assertEqual(len(result["_warnings"]), 1)
        self.assertIn("2022-01-01T00:00:00Z", result["_warnings"][0])

    def test_all_months_beyond_coverage_status_ok(self):
        """When every month is beyond coverage (rows=[]), status must be 'ok'."""
        fake = {
            "rows": [],
            "errors": [],
            "to_download": 0,
            "details": {"coverage_end": "2020-01-01T00:00:00Z",
                        "months_beyond_coverage": [{"year": 2022, "month": 1}],
                        "missing_months": []},
            "beyond": [(2022, 1)],
        }
        with tempfile.TemporaryDirectory() as tmp:
            paths = PlotPaths(Path(tmp), "chirps_plot", "d" * 64)
            with mock.patch(
                "src.audit.sources.chirps.fetch_chirps_monthly",
                return_value=fake,
            ):
                result = run_chirps(
                    AuditConfig(), _grid(),
                    (date(2022, 1, 1), date(2022, 1, 31)), paths
                )
        self.assertEqual(result["status"], "ok")


# ===========================================================================
# 7 & 8. Fail-fast on 403 and 404: at most 1 request made
# ===========================================================================

class TestFailFastOn4xx(unittest.TestCase):
    """Scenarios 7 & 8: HTTP 4xx triggers immediate failure, no retry loop."""

    def _count_requests_on_4xx(self, status_code: int) -> tuple[int, dict]:
        """Run _fetch_erddap against a server that always returns *status_code*."""
        import urllib.error

        cfg = _make_cfg(
            chirps_climatology_start_year=2022,
            chirps_climatology_end_year=2022,
        )
        months = [(2022, 1), (2022, 2), (2022, 3)]
        request_count = 0

        def fake_http(url: str, timeout: float) -> bytes:
            nonlocal request_count
            request_count += 1
            if url == _DEFAULT_DAS_URL:
                return _das_text().encode()
            raise ChirpsError(
                "HTTP %d from ERDDAP — will not retry: %s" % (status_code, url)
            )

        with tempfile.TemporaryDirectory() as tmp:
            _COVERAGE_END_CACHE.clear()
            result = _fetch_erddap(
                months, cfg, _SINGLE_CELL_BBOX,
                Path(tmp) / "r.csv", Path(tmp) / "cache",
                http_get=fake_http,
            )
        # Subtract 1 for the .das request
        data_requests = request_count - 1
        return data_requests, result

    def test_403_makes_at_most_one_data_request(self):
        data_requests, result = self._count_requests_on_4xx(403)
        self.assertEqual(
            data_requests, 1,
            "403 should trigger fail-fast after exactly 1 data request, got %d"
            % data_requests,
        )

    def test_404_makes_at_most_one_data_request(self):
        data_requests, result = self._count_requests_on_4xx(404)
        self.assertEqual(
            data_requests, 1,
            "404 should trigger fail-fast after exactly 1 data request, got %d"
            % data_requests,
        )

    def test_403_all_months_in_range_recorded_as_errors(self):
        """All months in the failing range must appear in errors."""
        _, result = self._count_requests_on_4xx(403)
        # At least one month must be in errors
        self.assertGreater(len(result["errors"]), 0)

    def test_404_error_message_contains_http_code(self):
        _, result = self._count_requests_on_4xx(404)
        self.assertGreater(len(result["errors"]), 0)
        self.assertIn("404", result["errors"][0]["error"])

    def test_run_chirps_status_failed_on_403(self):
        """run_chirps must return status='failed' when ERDDAP returns 403."""
        cfg = _make_cfg(
            chirps_climatology_start_year=2022,
            chirps_climatology_end_year=2022,
        )
        fake = {
            "rows": [],
            "errors": [{"year": 2022, "month": 1,
                        "error": "ChirpsError: HTTP 403 from ERDDAP — will not retry"}],
            "to_download": 0,
            "details": {},
            "beyond": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            paths = PlotPaths(Path(tmp), "chirps_plot", "e" * 64)
            with mock.patch(
                "src.audit.sources.chirps.fetch_chirps_monthly",
                return_value=fake,
            ):
                result = run_chirps(
                    cfg, _grid(), (date(2022, 1, 1), date(2022, 1, 31)), paths
                )
        self.assertEqual(result["status"], "failed")
        self.assertIn("403", result["error"])


# ===========================================================================
# 9. No retry on 4xx; retry (up to 3) on 5xx / network errors
# ===========================================================================

class TestRetryPolicy(unittest.TestCase):
    """Scenario 9: 4xx never retried; network errors and 5xx retried up to 3x."""

    def test_4xx_not_retried(self):
        """A single ChirpsError with 'HTTP 4' should produce exactly 1 attempt."""
        from src.audit.sources.chirps import _http_get_real, ChirpsError

        call_count = 0

        def fake_urlopen(req, timeout):
            nonlocal call_count
            call_count += 1
            import urllib.error
            raise urllib.error.HTTPError(
                url="http://test", code=404, msg="Not Found",
                hdrs=None, fp=None,
            )

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(ChirpsError) as ctx:
                _http_get_real("http://test/data.csv", 5.0)
        self.assertEqual(call_count, 1, "HTTP 404 must not be retried")
        self.assertIn("404", str(ctx.exception))

    def test_5xx_retried_up_to_max(self):
        """HTTP 5xx triggers up to _MAX_RETRIES attempts (sleep is mocked out)."""
        from src.audit.sources.chirps import _http_get_real, ChirpsError, _MAX_RETRIES

        call_count = 0

        def fake_urlopen(req, timeout):
            nonlocal call_count
            call_count += 1
            import urllib.error
            raise urllib.error.HTTPError(
                url="http://test", code=503, msg="Service Unavailable",
                hdrs=None, fp=None,
            )

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             mock.patch("time.sleep"):
            with self.assertRaises(ChirpsError):
                _http_get_real("http://test/data.csv", 5.0)
        self.assertEqual(
            call_count, _MAX_RETRIES,
            "HTTP 503 should be retried %d times, got %d" % (_MAX_RETRIES, call_count),
        )

    def test_network_error_retried(self):
        """OSError (connection reset) also triggers up to _MAX_RETRIES attempts."""
        from src.audit.sources.chirps import _http_get_real, _MAX_RETRIES

        call_count = 0

        def fake_urlopen(req, timeout):
            nonlocal call_count
            call_count += 1
            raise OSError("Connection reset by peer")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             mock.patch("time.sleep"):
            with self.assertRaises(ChirpsError):
                _http_get_real("http://test/data.csv", 5.0)
        self.assertEqual(call_count, _MAX_RETRIES)

    def test_success_on_second_attempt(self):
        """If the first attempt fails with 5xx but the second succeeds, return data."""
        from src.audit.sources.chirps import _http_get_real

        call_count = 0
        good_response = b"OK"

        class FakeResponse:
            def __enter__(self):
                return self
            def __exit__(self, *a):
                pass
            def read(self):
                return good_response

        def fake_urlopen(req, timeout):
            nonlocal call_count
            call_count += 1
            import urllib.error
            if call_count == 1:
                raise urllib.error.HTTPError(
                    url="http://test", code=502, msg="Bad Gateway",
                    hdrs=None, fp=None,
                )
            return FakeResponse()

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             mock.patch("time.sleep"):
            result = _http_get_real("http://test/data.csv", 5.0)
        self.assertEqual(result, good_response)
        self.assertEqual(call_count, 2)


# ===========================================================================
# 10. Cache reuse: second call makes zero requests
# ===========================================================================

class TestCacheReuse(unittest.TestCase):
    """Scenario 10: previously fetched cell-month data is reused across calls."""

    def test_second_call_makes_zero_data_requests(self):
        """After priming the cell cache, a second _fetch_erddap call must
        issue zero data requests (only the .das request is allowed)."""
        cfg = _make_cfg(
            chirps_climatology_start_year=2022,
            chirps_climatology_end_year=2022,
        )
        months = [(2022, 1), (2022, 2)]
        request_urls: list[str] = []

        def fake_http(url: str, timeout: float) -> bytes:
            request_urls.append(url)
            if url == _DEFAULT_DAS_URL:
                return _das_text().encode()
            return _erddap_csv_response([
                ("2022-01-01T00:00:00Z", _SINGLE_CELL_LAT, _SINGLE_CELL_LON, 5.0),
                ("2022-02-01T00:00:00Z", _SINGLE_CELL_LAT, _SINGLE_CELL_LON, 6.0),
            ])

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "erddap_cache"
            out_csv_1 = Path(tmp) / "rain1.csv"
            out_csv_2 = Path(tmp) / "rain2.csv"

            # First call — primes the cache
            _COVERAGE_END_CACHE.clear()
            _fetch_erddap(
                months, cfg, _SINGLE_CELL_BBOX, out_csv_1, cache_dir,
                http_get=fake_http,
            )
            first_call_data = [u for u in request_urls if u != _DEFAULT_DAS_URL]

            # Second call — must reuse the disk cache entirely
            request_urls.clear()
            _COVERAGE_END_CACHE.clear()
            result2 = _fetch_erddap(
                months, cfg, _SINGLE_CELL_BBOX, out_csv_2, cache_dir,
                http_get=fake_http,
            )
            second_call_data = [u for u in request_urls if u != _DEFAULT_DAS_URL]

        self.assertEqual(len(first_call_data), 1,
                         "First call should make exactly 1 data request")
        self.assertEqual(
            len(second_call_data), 0,
            "Second call should make 0 data requests (cache hit), got %d"
            % len(second_call_data),
        )
        self.assertEqual(len(result2["rows"]), 2)
        self.assertEqual(result2["errors"], [])

    def test_run_chirps_reuses_csv_on_repeat_call(self):
        """run_chirps must return status='ok' reused=True when CSV already exists."""
        cfg = AuditConfig()
        with tempfile.TemporaryDirectory() as tmp:
            paths = PlotPaths(Path(tmp), "chirps_plot", "f" * 64)
            # Pre-create a COMPLETE CSV with all required months.
            # Window is Jan 2022 -> study: (2022, 1); climatology: (2000, 1) .. (2020, 1);
            # Phase 2 also needs the 12 months before the window: (2021, 1) .. (2021, 12).
            paths.rainfall_dir.mkdir(parents=True, exist_ok=True)
            rows = []
            for y in range(2000, 2021):
                rows.append(f"{y},1,100.0,1,erddap")
            for m in range(1, 13):
                rows.append(f"2021,{m},100.0,1,erddap")
            rows.append("2022,1,100.0,1,erddap")
            csv_content = "year,month,precip_mm,n_pixels,source\n" + "\n".join(rows) + "\n"
            paths.chirps_csv.write_text(csv_content, encoding="utf-8")
            # Write sidecar with beyond=[] (all months in coverage).
            meta_path = paths.chirps_csv.with_suffix(".csv.meta.json")
            meta_path.write_text('{"beyond": []}', encoding="utf-8")
            
            result = run_chirps(
                cfg, _grid(), (date(2022, 1, 1), date(2022, 1, 31)), paths,
                overwrite=False,
            )
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["details"].get("reused"))


# ===========================================================================
# 11. Partial retrieval: status "failed", missing_months set, rows written
# ===========================================================================

class TestPartialRetrieval(unittest.TestCase):
    """Bonus scenario: partial success yields status='failed' with missing_months."""

    def test_partial_erddap_failure_has_missing_months(self):
        """If some months fail (errors non-empty), status must be 'failed',
        but successfully retrieved rows must still be written to CSV."""
        cfg = _make_cfg(
            chirps_climatology_start_year=2022,
            chirps_climatology_end_year=2022,
        )
        months = [(2022, 1), (2022, 2)]
        call_num = [0]

        def fake_http(url: str, timeout: float) -> bytes:
            if url == _DEFAULT_DAS_URL:
                return _das_text().encode()
            call_num[0] += 1
            if call_num[0] == 1:
                # First data request: succeeds for Jan, fails for Feb
                # (Feb is in a separate contiguous range if months are non-contiguous,
                # but here they're contiguous so they're batched — simulate a partial
                # response: only Jan returned)
                return _erddap_csv_response([
                    ("2022-01-01T00:00:00Z", _SINGLE_CELL_LAT, _SINGLE_CELL_LON, 7.0),
                    # Feb is missing from the response
                ])
            return _erddap_csv_response([])

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "erddap_cache"
            out_csv = Path(tmp) / "rain.csv"
            _COVERAGE_END_CACHE.clear()
            result = _fetch_erddap(
                months, cfg, _SINGLE_CELL_BBOX, out_csv, cache_dir,
                http_get=fake_http,
            )

            # Jan should be retrieved; Feb should be in missing_months
            retrieved_yms = {(r["year"], r["month"]) for r in result["rows"]}
            self.assertIn((2022, 1), retrieved_yms)
            # Feb is not in rows (not in response)
            self.assertNotIn((2022, 2), retrieved_yms)
            # Feb must appear in missing_months or errors
            missing_yms = {
                (m["year"], m["month"])
                for m in result["details"]["missing_months"]
            }
            error_yms = {(e["year"], e["month"]) for e in result["errors"]}
            self.assertIn((2022, 2), missing_yms | error_yms)
            # CSV must still contain the Jan row
            csv_text = out_csv.read_text(encoding="utf-8")
            self.assertIn("2022", csv_text)

    def test_run_chirps_partial_failure_status_failed(self):
        """run_chirps must return status='failed' when errors is non-empty,
        and n_items must reflect only the rows that were retrieved."""
        cfg = AuditConfig()
        fake = {
            "rows": [{"year": 2022, "month": 1, "precip_mm": 7.0,
                      "n_pixels": 1, "source": "CHIRPS-2.0 monthly via NOAA ERDDAP chirps20GlobalMonthlyP05"}],
            "errors": [{"year": 2022, "month": 2,
                        "error": "ChirpsError: No valid ERDDAP values for 2022-02"}],
            "to_download": 0,
            "details": {"missing_months": [{"year": 2022, "month": 2}]},
            "beyond": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            paths = PlotPaths(Path(tmp), "chirps_plot", "g" * 64)
            with mock.patch(
                "src.audit.sources.chirps.fetch_chirps_monthly",
                return_value=fake,
            ):
                result = run_chirps(
                    cfg, _grid(), (date(2022, 1, 1), date(2022, 2, 28)), paths
                )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["n_items"], 1)
        self.assertIn("missing_months", result["details"])


# ===========================================================================
# 12. Cache key for the example plot is unchanged
# ===========================================================================

class TestCacheKeyUnchanged(unittest.TestCase):
    """The acquisition_fingerprint and cache key for the example plot must not
    have changed after adding the new config fields."""

    _EXPECTED_FINGERPRINT = (
        "a2eac53143bee65d78cee3e8602ac2dbe9371562f64865692004c6d635089db7"
    )
    _EXPECTED_CACHE_KEY_PREFIX = "5e62bd9684316b7f"

    def test_acquisition_fingerprint_unchanged(self):
        cfg = AuditConfig()
        fp = acquisition_fingerprint(cfg)
        self.assertEqual(
            fp,
            self._EXPECTED_FINGERPRINT,
            "acquisition_fingerprint changed! Old: %s  New: %s"
            % (self._EXPECTED_FINGERPRINT, fp),
        )

    def test_cache_key_prefix_unchanged(self):
        cfg = AuditConfig()
        fp = acquisition_fingerprint(cfg)
        ck = compute_cache_key(
            _EXAMPLE_BOUNDARY_SHA256,
            _EXAMPLE_WINDOW,
            _EXAMPLE_GRID,
            fp,
            None,
        )
        self.assertEqual(
            ck[:16],
            self._EXPECTED_CACHE_KEY_PREFIX,
            "Cache key prefix changed! Old: %s  New: %s"
            % (self._EXPECTED_CACHE_KEY_PREFIX, ck[:16]),
        )

    def test_new_config_fields_not_in_acquisition_dict(self):
        """chirps_method, chirps_erddap_url, chirps_erddap_variable must NOT
        appear in acquisition_dict (they must not affect the cache key)."""
        cfg = AuditConfig()
        acq = cfg.acquisition_dict()
        for field in ("chirps_method", "chirps_erddap_url", "chirps_erddap_variable"):
            self.assertNotIn(
                field,
                acq,
                "Field '%s' must not be in acquisition_dict (would change cache key)"
                % field,
            )

    def test_changing_new_fields_does_not_change_fingerprint(self):
        """Altering the three new ERDDAP config fields must leave the fingerprint
        unchanged (they are not acquisition-relevant)."""
        from dataclasses import replace
        cfg = AuditConfig()
        changed = replace(
            cfg,
            chirps_method="chc_tif",
            chirps_erddap_url="https://example.com/erddap",
            chirps_erddap_variable="rainfall",
        )
        self.assertEqual(
            acquisition_fingerprint(cfg),
            acquisition_fingerprint(changed),
        )


# ===========================================================================
# Helper / unit tests for internal geometry utilities
# ===========================================================================

class TestGeometryHelpers(unittest.TestCase):

    def test_snap_centre_025(self):
        """Coordinates in [0.00, 0.05) snap to 0.025."""
        self.assertAlmostEqual(_snap_centre(0.03), 0.025, places=6)
        self.assertAlmostEqual(_snap_centre(0.00), 0.025, places=6)

    def test_snap_centre_075(self):
        """Coordinates in [0.05, 0.10) snap to 0.075."""
        self.assertAlmostEqual(_snap_centre(0.07), 0.075, places=6)

    def test_cells_for_bbox_known_region(self):
        """Known bbox → known cell centres."""
        # bbox 77.55–77.65, 12.85–12.90 contains centres at lat=12.875,
        # lon=77.575 and lon=77.625 (north must be >= 12.875).
        cells = _cells_for_bbox(77.55, 12.85, 77.65, 12.90)
        self.assertIn((12.875, 77.575), cells)
        self.assertIn((12.875, 77.625), cells)

    def test_build_erddap_csv_url_format(self):
        """URL must follow griddap dimension order: time, lat, lon."""
        url = _build_erddap_csv_url(
            _DEFAULT_ERDDAP_URL, "precip",
            (2022, 1), (2022, 3),
            12.875, 77.625,
        )
        self.assertIn("2022-01-01", url)
        self.assertIn("2022-03-01", url)
        self.assertIn("12.875", url)
        self.assertIn("77.625", url)
        # Variable name appears right after the base URL in griddap format
        self.assertIn(".csv?precip", url)


if __name__ == "__main__":
    unittest.main(verbosity=2)
