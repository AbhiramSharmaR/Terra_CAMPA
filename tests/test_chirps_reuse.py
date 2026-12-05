"""Offline tests for CHIRPS CSV reuse validation logic.

These tests verify that run_chirps correctly validates existing CSV files
before reuse, ensuring:
- Header-only CSV is NOT reused (triggers refetch)
- CSV missing some in-coverage months triggers refetch of missing months
- Complete CSV is reused with zero data requests
- Empty result gives status 'failed' (not 'ok')
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.audit.cache import PlotPaths
from src.audit.sources.chirps import run_chirps, _write_csv, _write_meta_sidecar


# ===========================================================================
# Fixtures
# ===========================================================================

@pytest.fixture
def mock_config() -> Any:
    """Minimal config for CHIRPS tests."""
    cfg = MagicMock()
    cfg.chirps_enabled = True
    cfg.chirps_method = "erddap"
    cfg.chirps_erddap_url = "https://coastwatch.pfeg.noaa.gov/erddap/griddap/chirps20GlobalMonthlyP05"
    cfg.chirps_erddap_variable = "precip"
    cfg.http_timeout_s = 30.0
    cfg.chirps_climatology_start_year = 2000
    cfg.chirps_climatology_end_year = 2020
    cfg.chirps_local_dir = None
    return cfg


@pytest.fixture
def mock_grid() -> Any:
    """Minimal grid spec."""
    grid = MagicMock()
    grid.bounds = (500000.0, 1000000.0, 510000.0, 1010000.0)
    grid.crs = "EPSG:32632"
    return grid


@pytest.fixture
def mock_paths(tmp_path: Path) -> PlotPaths:
    """PlotPaths pointing to temp directories."""
    rainfall_dir = tmp_path / "rainfall"
    rainfall_dir.mkdir(parents=True, exist_ok=True)
    external_dir = tmp_path / "external"
    external_dir.mkdir(parents=True, exist_ok=True)
    
    paths = MagicMock(spec=PlotPaths)
    paths.rainfall_dir = rainfall_dir
    paths.external_chirps_dir = external_dir
    paths.chirps_csv = rainfall_dir / "chirps_monthly.csv"
    return paths


# ===========================================================================
# Test 1: Header-only CSV is NOT reused
# ===========================================================================

def test_header_only_csv_not_reused(
    mock_config: Any, mock_grid: Any, mock_paths: PlotPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Header-only CSV (no data rows) is NOT reused; triggers refetch."""
    # Write a header-only CSV.
    csv_path = mock_paths.chirps_csv
    csv_path.write_text("year,month,precip_mm,n_pixels,source\n", encoding="utf-8")
    
    # Write a valid sidecar with beyond=[] (all months in coverage).
    _write_meta_sidecar(csv_path, [])
    
    # Mock fetch_chirps_monthly to return 2 rows.
    mock_fetch_called = []
    def mock_fetch(window: Any, cfg: Any, bbox: Any, out_csv: Any, external_dir: Any) -> dict[str, Any]:
        mock_fetch_called.append(True)
        rows = [
            {"year": 2022, "month": 1, "precip_mm": 100.0, "n_pixels": 1, "source": "erddap"},
            {"year": 2022, "month": 2, "precip_mm": 150.0, "n_pixels": 1, "source": "erddap"},
        ]
        _write_csv(out_csv, rows)
        _write_meta_sidecar(Path(out_csv), [])
        return {
            "rows": rows,
            "errors": [],
            "beyond": [],
            "details": {"method": "erddap"},
        }
    
    monkeypatch.setattr("src.audit.sources.chirps.fetch_chirps_monthly", mock_fetch)
    
    window = (date(2022, 1, 1), date(2022, 2, 28))
    result = run_chirps(mock_config, mock_grid, window, mock_paths, overwrite=False)
    
    # Verify refetch was triggered (fetch was called).
    assert len(mock_fetch_called) == 1, "Expected fetch to be called (header-only CSV not reused)"
    
    # Verify result status is ok with 2 items.
    assert result["status"] == "ok"
    assert result["n_items"] == 2
    assert result["details"]["reused"] is False
    assert result["details"]["n_rows"] == 2


# ===========================================================================
# Test 2: CSV missing some in-coverage months triggers refetch
# ===========================================================================

def test_missing_months_triggers_refetch(
    mock_config: Any, mock_grid: Any, mock_paths: PlotPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CSV missing required months (per sidecar) triggers refetch."""
    # Write a CSV with only January 2022 and January 2000-2020 (climatology).
    csv_path = mock_paths.chirps_csv
    rows_incomplete = [{"year": 2022, "month": 1, "precip_mm": 100.0, "n_pixels": 1, "source": "erddap"}]
    for y in range(2000, 2021):
        rows_incomplete.append({"year": y, "month": 1, "precip_mm": 80.0, "n_pixels": 1, "source": "erddap"})
    _write_csv(csv_path, rows_incomplete)
    
    # Sidecar says beyond=[] (all months are in coverage).
    _write_meta_sidecar(csv_path, [])
    
    # run_chirps will compute required_months = {(2022,1), (2022,2), (2000,1), (2000,2), ..., (2020,1), (2020,2)}.
    # CSV has only month=1 for all years, missing month=2.
    # Reuse validation should fail and trigger refetch.
    
    mock_fetch_called = []
    def mock_fetch(window: Any, cfg: Any, bbox: Any, out_csv: Any, external_dir: Any) -> dict[str, Any]:
        mock_fetch_called.append(True)
        # Return complete rows (months 1 and 2 for 2022 and climatology years).
        rows_complete = [
            {"year": 2022, "month": 1, "precip_mm": 100.0, "n_pixels": 1, "source": "erddap"},
            {"year": 2022, "month": 2, "precip_mm": 150.0, "n_pixels": 1, "source": "erddap"},
        ]
        for y in range(2000, 2021):
            rows_complete.append({"year": y, "month": 1, "precip_mm": 80.0, "n_pixels": 1, "source": "erddap"})
            rows_complete.append({"year": y, "month": 2, "precip_mm": 90.0, "n_pixels": 1, "source": "erddap"})
        _write_csv(out_csv, rows_complete)
        _write_meta_sidecar(Path(out_csv), [])
        return {
            "rows": rows_complete,
            "errors": [],
            "beyond": [],
            "details": {"method": "erddap"},
        }
    
    monkeypatch.setattr("src.audit.sources.chirps.fetch_chirps_monthly", mock_fetch)
    
    window = (date(2022, 1, 1), date(2022, 2, 28))
    result = run_chirps(mock_config, mock_grid, window, mock_paths, overwrite=False)
    
    # Verify refetch was triggered.
    assert len(mock_fetch_called) == 1, "Expected fetch to be called (CSV incomplete)"
    
    # Verify result.
    assert result["status"] == "ok"
    assert result["n_items"] == 2 + 21 * 2  # 2 study months + 21 years * 2 climatology months
    assert result["details"]["reused"] is False


# ===========================================================================
# Test 3: Complete CSV is reused with zero data requests
# ===========================================================================

def test_complete_csv_reused(
    mock_config: Any, mock_grid: Any, mock_paths: PlotPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Complete CSV (all required months present) is reused; fetch is NOT called."""
    csv_path = mock_paths.chirps_csv
    
    # Build complete rows: months 1,2 for 2022 and months 1,2 for climatology years 2000-2020.
    rows_complete = [
        {"year": 2022, "month": 1, "precip_mm": 100.0, "n_pixels": 1, "source": "erddap"},
        {"year": 2022, "month": 2, "precip_mm": 150.0, "n_pixels": 1, "source": "erddap"},
    ]
    for y in range(2000, 2021):
        rows_complete.append({"year": y, "month": 1, "precip_mm": 80.0, "n_pixels": 1, "source": "erddap"})
        rows_complete.append({"year": y, "month": 2, "precip_mm": 90.0, "n_pixels": 1, "source": "erddap"})
    
    _write_csv(csv_path, rows_complete)
    _write_meta_sidecar(csv_path, [])
    
    mock_fetch_called = []
    def mock_fetch(*args: Any, **kwargs: Any) -> dict[str, Any]:
        mock_fetch_called.append(True)
        return {"rows": [], "errors": [], "beyond": [], "details": {}}
    
    monkeypatch.setattr("src.audit.sources.chirps.fetch_chirps_monthly", mock_fetch)
    
    window = (date(2022, 1, 1), date(2022, 2, 28))
    result = run_chirps(mock_config, mock_grid, window, mock_paths, overwrite=False)
    
    # Verify fetch was NOT called (CSV reused).
    assert len(mock_fetch_called) == 0, "Expected fetch NOT to be called (complete CSV reused)"
    
    # Verify result.
    assert result["status"] == "ok"
    assert result["n_items"] == 2 + 21 * 2
    assert result["details"]["reused"] is True
    assert result["details"]["n_rows"] == 2 + 21 * 2
    assert result["details"]["first_month"] == "2000-01"
    assert result["details"]["last_month"] == "2022-02"


# ===========================================================================
# Test 4: Empty result (all months fail) gives status 'failed'
# ===========================================================================

def test_empty_result_gives_failed_status(
    mock_config: Any, mock_grid: Any, mock_paths: PlotPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When fetch returns zero rows and zero beyond-coverage months, status is 'failed'."""
    csv_path = mock_paths.chirps_csv
    
    # No pre-existing CSV.
    assert not csv_path.exists()
    
    # Mock fetch to return zero rows and errors.
    def mock_fetch(window: Any, cfg: Any, bbox: Any, out_csv: Any, external_dir: Any) -> dict[str, Any]:
        # Simulate all months failed.
        errors = [
            {"year": 2022, "month": 1, "error": "HTTP 500"},
            {"year": 2022, "month": 2, "error": "HTTP 500"},
        ]
        # _write_csv with empty rows does nothing (guarded).
        _write_csv(out_csv, [])
        # Sidecar still written with beyond=[].
        _write_meta_sidecar(Path(out_csv), [])
        return {
            "rows": [],
            "errors": errors,
            "beyond": [],
            "details": {"method": "erddap"},
        }
    
    monkeypatch.setattr("src.audit.sources.chirps.fetch_chirps_monthly", mock_fetch)
    
    window = (date(2022, 1, 1), date(2022, 2, 28))
    result = run_chirps(mock_config, mock_grid, window, mock_paths, overwrite=False)
    
    # Verify status is 'failed', not 'ok'.
    assert result["status"] == "failed"
    assert result["n_items"] == 0
    assert result["error"] is not None
    assert "failed" in result["error"].lower()
    assert result["details"]["reused"] is False
    assert result["details"]["n_rows"] == 0
    assert result["details"]["first_month"] is None
    assert result["details"]["last_month"] is None
    
    # Verify CSV was NOT written (empty rows guard).
    assert not csv_path.exists(), "Expected CSV NOT to be written when rows is empty"
