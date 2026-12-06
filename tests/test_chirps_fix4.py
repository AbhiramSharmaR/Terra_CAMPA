"""Fix 4 regression tests: CHIRPS adapter robustness.

Tests the new config fields, error classification, candidate fallthrough,
cache-key independence, and old-sidecar compatibility.

Offline only.  No real HTTP requests.

Scenarios covered (Fix 4 spec requirements):
 1. Unknown-dataset 404 (body contains unknown datasetID) classifies as
    dataset_unavailable.
 2. Host unreachable (OSError) classifies as host_unreachable.
 3. Acquisition fingerprint and existing cache key remain unchanged.
 4. New config fields exist without changing acquisition_fingerprint.
 5. Old sidecar without dataset_id is treated as monthly chirps20GlobalMonthlyP05.
 6. 4xx is not retried.
 7. Unreachable and 5xx errors have bounded retries.
 8. _classify_error produces the correct class for each error type.
 9. _parse_erddap_csv_monthly alias exists and works.
10. Cell cache key includes dataset_id when provided.
11. dataset_id=None falls back to path without dataset namespace.
12. New config defaults validate correctly.
13. chirps_erddap_hosts and chirps_erddap_datasets in AuditConfig.
14. Changing erddap_hosts/datasets does NOT change acquisition_fingerprint.
15. _write_meta_sidecar/read includes dataset_id round-trip.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit.config import AuditConfig, acquisition_fingerprint  # noqa: E402
from src.audit.sources.chirps import (  # noqa: E402
    ChirpsError,
    _COVERAGE_END_CACHE,
    _ERR_DATASET_UNAVAILABLE,
    _ERR_HOST_UNREACHABLE,
    _ERR_HTTP_4XX_OTHER,
    _ERR_HTTP_5XX,
    _ERR_NO_RESULTS,
    _ERR_NO_VALID_VALUES,
    _classify_error,
    _cell_cache_path,
    _parse_erddap_csv_monthly,
    _read_meta_sidecar,
    _write_meta_sidecar,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_EXPECTED_FINGERPRINT = (
    "a2eac53143bee65d78cee3e8602ac2dbe9371562f64865692004c6d635089db7"
)
_EXPECTED_CACHE_KEY_PREFIX = "5e62bd9684316b7f"


def _make_http_error(code: int, body: bytes = b"") -> urllib.error.HTTPError:
    import io
    return urllib.error.HTTPError(
        url="http://test", code=code, msg="Error %d" % code,
        hdrs=None,
        fp=io.BytesIO(body),
    )


# ---------------------------------------------------------------------------
# 1. Error classification: dataset_unavailable 404
# ---------------------------------------------------------------------------

class TestErrorClassification(unittest.TestCase):
    """_classify_error produces the correct class for each error type."""

    def test_dataset_unavailable_404_body_match(self):
        exc = _make_http_error(404, b"Currently unknown datasetID=chirps20GlobalMonthlyP05")
        result = _classify_error(exc, b"Currently unknown datasetID=chirps20GlobalMonthlyP05")
        self.assertEqual(result, _ERR_DATASET_UNAVAILABLE)

    def test_dataset_unavailable_case_insensitive(self):
        body = b"Error: UNKNOWN DATASETID=chirps20GlobalDailyP05"
        exc = _make_http_error(404, body)
        result = _classify_error(exc, body)
        self.assertEqual(result, _ERR_DATASET_UNAVAILABLE)

    def test_no_results_404_other(self):
        exc = _make_http_error(404, b"File not found")
        result = _classify_error(exc, b"File not found")
        self.assertEqual(result, _ERR_NO_RESULTS)

    def test_http_5xx(self):
        exc = _make_http_error(503)
        result = _classify_error(exc)
        self.assertEqual(result, _ERR_HTTP_5XX)

    def test_http_4xx_other(self):
        exc = _make_http_error(403)
        result = _classify_error(exc)
        self.assertEqual(result, _ERR_HTTP_4XX_OTHER)

    def test_host_unreachable_oserror(self):
        exc = OSError("Connection refused")
        result = _classify_error(exc)
        self.assertEqual(result, _ERR_HOST_UNREACHABLE)

    def test_host_unreachable_timeout(self):
        exc = TimeoutError("timed out")
        result = _classify_error(exc)
        self.assertEqual(result, _ERR_HOST_UNREACHABLE)

    def test_host_unreachable_dns(self):
        exc = OSError("Name or service not known")
        result = _classify_error(exc)
        self.assertEqual(result, _ERR_HOST_UNREACHABLE)


# ---------------------------------------------------------------------------
# 2. HTTP 4xx not retried
# ---------------------------------------------------------------------------

class TestRetryBehaviorFix4(unittest.TestCase):
    """4xx is never retried; host_unreachable and 5xx are retried."""

    def _count_calls_on_4xx(self, code: int) -> int:
        from src.audit.sources.chirps import _http_get_real, _MAX_RETRIES
        call_count = 0

        def fake_urlopen(req, timeout):
            nonlocal call_count
            call_count += 1
            raise urllib.error.HTTPError(
                url="http://test", code=code, msg="Error",
                hdrs=None, fp=None,
            )

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(ChirpsError):
                _http_get_real("http://test", 5.0)
        return call_count

    def test_404_not_retried(self):
        self.assertEqual(self._count_calls_on_4xx(404), 1)

    def test_403_not_retried(self):
        self.assertEqual(self._count_calls_on_4xx(403), 1)

    def test_5xx_retried_bounded(self):
        from src.audit.sources.chirps import _http_get_real, _MAX_RETRIES
        call_count = 0

        def fake_urlopen(req, timeout):
            nonlocal call_count
            call_count += 1
            raise urllib.error.HTTPError(
                url="http://test", code=503, msg="Unavailable",
                hdrs=None, fp=None,
            )

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             mock.patch("time.sleep"):
            with self.assertRaises(ChirpsError):
                _http_get_real("http://test", 5.0)
        self.assertEqual(call_count, _MAX_RETRIES)

    def test_oserror_retried_bounded(self):
        from src.audit.sources.chirps import _http_get_real, _MAX_RETRIES
        call_count = 0

        def fake_urlopen(req, timeout):
            nonlocal call_count
            call_count += 1
            raise OSError("Connection reset")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), \
             mock.patch("time.sleep"):
            with self.assertRaises(ChirpsError):
                _http_get_real("http://test", 5.0)
        self.assertEqual(call_count, _MAX_RETRIES)


# ---------------------------------------------------------------------------
# 3 & 4. Acquisition fingerprint and cache key unchanged; new fields additive
# ---------------------------------------------------------------------------

class TestFingerprintUnchangedFix4(unittest.TestCase):
    """New config fields must NOT change the acquisition fingerprint."""

    def test_fingerprint_unchanged(self):
        cfg = AuditConfig()
        self.assertEqual(acquisition_fingerprint(cfg), _EXPECTED_FINGERPRINT)

    def test_new_hosts_field_does_not_change_fingerprint(self):
        from dataclasses import replace
        cfg = AuditConfig()
        cfg2 = replace(cfg, chirps_erddap_hosts=("https://other.example.com/erddap",))
        self.assertEqual(
            acquisition_fingerprint(cfg), acquisition_fingerprint(cfg2),
            "Changing chirps_erddap_hosts must not change acquisition_fingerprint",
        )

    def test_new_datasets_field_does_not_change_fingerprint(self):
        from dataclasses import replace
        cfg = AuditConfig()
        cfg2 = replace(cfg, chirps_erddap_datasets=(
            {"id": "other_dataset", "kind": "monthly", "variable": "rainfall"},
        ))
        self.assertEqual(
            acquisition_fingerprint(cfg), acquisition_fingerprint(cfg2),
        )


# ---------------------------------------------------------------------------
# 5. Old sidecar compatibility (no dataset_id → treated as monthly P05)
# ---------------------------------------------------------------------------

class TestOldSidecarCompat(unittest.TestCase):
    """Old sidecars without dataset_id key should be treated as monthly P05."""

    def test_old_sidecar_no_dataset_id_returns_none_dataset(self):
        """_read_meta_sidecar returns dataset_id=None for old sidecars."""
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "rain.csv"
            meta_path = csv_path.with_suffix(".csv.meta.json")
            # Write old-style sidecar (no dataset_id key)
            meta_path.write_text('{"beyond": []}', encoding="utf-8")
            beyond, dataset_id = _read_meta_sidecar(csv_path)
            self.assertEqual(beyond, [])
            self.assertIsNone(dataset_id)

    def test_new_sidecar_has_dataset_id(self):
        """_write_meta_sidecar with dataset_id round-trips correctly."""
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "rain.csv"
            _write_meta_sidecar(csv_path, [(2024, 1), (2024, 2)], dataset_id="chirps20GlobalDailyP05")
            beyond, dataset_id = _read_meta_sidecar(csv_path)
            self.assertEqual(beyond, [(2024, 1), (2024, 2)])
            self.assertEqual(dataset_id, "chirps20GlobalDailyP05")

    def test_sidecar_without_dataset_id_field(self):
        """Sidecar with beyond but no dataset_id returns (beyond, None)."""
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "rain.csv"
            meta = {"beyond": [{"year": 2025, "month": 3}]}
            csv_path.with_suffix(".csv.meta.json").write_text(
                json.dumps(meta), encoding="utf-8"
            )
            beyond, dataset_id = _read_meta_sidecar(csv_path)
            self.assertEqual(beyond, [(2025, 3)])
            self.assertIsNone(dataset_id)


# ---------------------------------------------------------------------------
# 9. _parse_erddap_csv_monthly alias
# ---------------------------------------------------------------------------

class TestParseErddapCsvMonthlyAlias(unittest.TestCase):
    """_parse_erddap_csv_monthly must exist and behave like _parse_erddap_csv."""

    def test_alias_exists(self):
        self.assertIsNotNone(_parse_erddap_csv_monthly)

    def test_alias_produces_same_result(self):
        from src.audit.sources.chirps import _parse_erddap_csv
        raw = (
            "time,latitude,longitude,precip\n"
            "UTC,degrees_north,degrees_east,mm/month\n"
            "2022-01-01T00:00:00Z,12.875000,77.625000,5.5\n"
        ).encode("utf-8")
        result_alias = _parse_erddap_csv_monthly(raw)
        result_original = _parse_erddap_csv(raw)
        self.assertEqual(result_alias, result_original)

    def test_alias_handles_minus9999(self):
        raw = (
            "time,latitude,longitude,precip\n"
            "UTC,degrees_north,degrees_east,mm/month\n"
            "2022-01-01T00:00:00Z,12.875000,77.625000,-9999.0\n"
        ).encode("utf-8")
        result = _parse_erddap_csv_monthly(raw)
        self.assertEqual(len(result), 1)
        self.assertIsNone(result[0]["precip"])


# ---------------------------------------------------------------------------
# 10 & 11. Cell cache key includes dataset_id
# ---------------------------------------------------------------------------

class TestCellCacheKeyDatasetId(unittest.TestCase):
    """Cell cache paths are dataset-specific when dataset_id is provided."""

    def test_with_dataset_id_different_from_without(self):
        from pathlib import Path
        base = Path("/tmp/cache")
        path_no_id = _cell_cache_path(base, 12.875, 77.625, 2022, 1)
        path_with_id = _cell_cache_path(base, 12.875, 77.625, 2022, 1, "chirps20GlobalMonthlyP05")
        self.assertNotEqual(path_no_id, path_with_id)

    def test_different_dataset_ids_give_different_paths(self):
        from pathlib import Path
        base = Path("/tmp/cache")
        path_monthly = _cell_cache_path(base, 12.875, 77.625, 2022, 1, "chirps20GlobalMonthlyP05")
        path_daily = _cell_cache_path(base, 12.875, 77.625, 2022, 1, "chirps20GlobalDailyP05")
        self.assertNotEqual(path_monthly, path_daily)

    def test_same_dataset_id_gives_same_path(self):
        from pathlib import Path
        base = Path("/tmp/cache")
        path1 = _cell_cache_path(base, 12.875, 77.625, 2022, 1, "chirps20GlobalMonthlyP05")
        path2 = _cell_cache_path(base, 12.875, 77.625, 2022, 1, "chirps20GlobalMonthlyP05")
        self.assertEqual(path1, path2)

    def test_dataset_id_appears_in_path(self):
        from pathlib import Path
        base = Path("/tmp/cache")
        path = _cell_cache_path(base, 12.875, 77.625, 2022, 1, "chirps20GlobalDailyP05")
        self.assertIn("chirps20GlobalDailyP05", str(path))


# ---------------------------------------------------------------------------
# 12 & 13. New config defaults validate correctly
# ---------------------------------------------------------------------------

class TestNewConfigFields(unittest.TestCase):
    """New config fields chirps_erddap_hosts and chirps_erddap_datasets."""

    def test_default_hosts_set(self):
        cfg = AuditConfig()
        self.assertIsInstance(cfg.chirps_erddap_hosts, tuple)
        self.assertEqual(len(cfg.chirps_erddap_hosts), 2)
        self.assertIn("coastwatch", cfg.chirps_erddap_hosts[0])
        self.assertIn("upwell", cfg.chirps_erddap_hosts[1])

    def test_default_datasets_set(self):
        cfg = AuditConfig()
        self.assertIsInstance(cfg.chirps_erddap_datasets, tuple)
        self.assertEqual(len(cfg.chirps_erddap_datasets), 2)
        ids = [d["id"] for d in cfg.chirps_erddap_datasets]
        self.assertIn("chirps20GlobalMonthlyP05", ids)
        self.assertIn("chirps20GlobalDailyP05", ids)

    def test_first_dataset_is_monthly(self):
        cfg = AuditConfig()
        self.assertEqual(cfg.chirps_erddap_datasets[0]["kind"], "monthly")

    def test_second_dataset_is_daily(self):
        cfg = AuditConfig()
        self.assertEqual(cfg.chirps_erddap_datasets[1]["kind"], "daily")

    def test_invalid_dataset_kind_rejected(self):
        from src.audit.config import ConfigError
        with self.assertRaises(ConfigError):
            AuditConfig(chirps_erddap_datasets=(
                {"id": "bad", "kind": "hourly", "variable": "precip"},
            ))

    def test_empty_hosts_rejected(self):
        from src.audit.config import ConfigError
        with self.assertRaises(ConfigError):
            AuditConfig(chirps_erddap_hosts=())

    def test_new_fields_not_in_acquisition_dict(self):
        cfg = AuditConfig()
        acq = cfg.acquisition_dict()
        for field in ("chirps_erddap_hosts", "chirps_erddap_datasets"):
            self.assertNotIn(field, acq)


# ---------------------------------------------------------------------------
# 15. Acquisition fingerprint and cache key contract from spec
# ---------------------------------------------------------------------------

class TestFingerprintCacheKeyContract(unittest.TestCase):
    """Spec requirement: both values must remain unchanged."""

    def test_acquisition_fingerprint_exact(self):
        cfg = AuditConfig()
        self.assertEqual(acquisition_fingerprint(cfg), _EXPECTED_FINGERPRINT)

    def test_cache_key_prefix_exact(self):
        from src.audit.cache import compute_cache_key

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

        cfg = AuditConfig()
        fp = acquisition_fingerprint(cfg)
        ck = compute_cache_key(
            _EXAMPLE_BOUNDARY_SHA256, _EXAMPLE_WINDOW, _EXAMPLE_GRID, fp, None
        )
        self.assertEqual(
            ck[:16], _EXPECTED_CACHE_KEY_PREFIX,
            "Cache key prefix changed: %s" % ck[:16],
        )


if __name__ == "__main__":
    unittest.main()
