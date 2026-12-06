"""C6 offline tests for multi-host/multi-dataset CHIRPS selection.

Every test injects an ``http_get`` fake.  No real network access is used.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audit.cache import PlotPaths, compute_cache_key  # noqa: E402
from src.audit.config import AuditConfig, acquisition_fingerprint  # noqa: E402
from src.audit.sources.chirps import (  # noqa: E402
    ChirpsError,
    _COVERAGE_END_CACHE,
    _fetch_erddap_multi,
    _read_meta_sidecar_full,
    _write_csv,
    _write_meta_sidecar,
    fetch_chirps_monthly,
)

WINDOW = (date(2022, 1, 1), date(2022, 3, 31))
MONTHS = [(2022, 1), (2022, 2), (2022, 3)]
BBOX = (77.60, 12.85, 77.62, 12.87)  # exactly one CHIRPS cell

MONTHLY = {"id": "chirps20GlobalMonthlyP05", "kind": "monthly", "variable": "precip"}
DAILY = {"id": "chirps20GlobalDailyP05", "kind": "daily", "variable": "precip"}

H1 = "https://h1.example/erddap"
H2 = "https://h2.example/erddap"

_URL_RE = re.compile(
    r"^(?P<base>https?://[^/]+/erddap)/griddap/(?P<dataset>[^/.?]+)"
    r"(?P<ext>\.das|\.csv)(?P<query>\?.*)?$"
)
_SLICE_RE = re.compile(r"\[\(([^)]+)\):1:\(([^)]+)\)\]")


class _Dataset:
    def __init__(
        self,
        *,
        kind: str,
        coverage_end: str,
        valid_until: tuple[int, int],
        value: float = 2.0,
        missing_months: tuple[tuple[int, int], ...] = (),
        missing_days: tuple[tuple[int, int, int], ...] = (),
        broken_years: tuple[int, ...] = (),
        unavailable: bool = False,
        unknown: bool = False,
    ):
        self.kind = kind
        self.coverage_end = coverage_end
        self.valid_until = valid_until
        self.value = value
        self.missing_months = set(missing_months)
        self.missing_days = set(missing_days)
        self.broken_years = set(broken_years)
        self.unavailable = unavailable
        self.unknown = unknown


class _FakeErddap:
    """Deterministic in-memory griddap server."""

    def __init__(self, specs: dict[tuple[str, str], _Dataset]):
        self.specs = specs
        self.requests: list[str] = []
        self.data_requests: list[str] = []

    def __call__(self, url: str, timeout: float) -> bytes:
        self.requests.append(url)
        match = _URL_RE.match(url)
        if not match:
            raise ChirpsError("fake: unrecognised URL %s" % url)
        host = match.group("base")
        dataset = match.group("dataset")
        spec = self.specs.get((host, dataset))
        if spec is None or spec.unknown:
            raise ChirpsError(
                "HTTP 404 unknown datasetID=%s from %s" % (dataset, host)
            )
        if spec.unavailable:
            raise ChirpsError(
                "ERDDAP request failed after 3 attempts [host_unreachable]: %s" % host
            )
        if match.group("ext") == ".das":
            return (
                '<datasets><time_coverage_end>%s</time_coverage_end></datasets>'
                % spec.coverage_end
            ).encode("utf-8")

        self.data_requests.append(url)
        slices = _SLICE_RE.findall(match.group("query") or "")
        if len(slices) != 3:
            raise ChirpsError("fake: malformed query %s" % url)
        start = datetime.fromisoformat(slices[0][0][:10]).date()
        end = datetime.fromisoformat(slices[0][1][:10]).date()
        lat = slices[1][0]
        lon = slices[2][0]

        if spec.kind == "monthly":
            return self._monthly_csv(spec, start, end, lat, lon)
        return self._daily_csv(spec, start, end, lat, lon)

    @staticmethod
    def _fmt(ym: tuple[int, int]) -> str:
        return "%04d-%02d-01T00:00:00Z" % ym

    def _monthly_csv(self, spec, start, end, lat, lon) -> bytes:
        lines = ["time,latitude,longitude,precip", "UTC,degrees_north,degrees_east,mm/month"]
        y, m = start.year, start.month
        while (y, m) <= (end.year, end.month):
            valid = (y, m) <= spec.valid_until and (y, m) not in spec.missing_months
            value = ("%.4f" % spec.value) if valid else "NaN"
            lines.append("%s,%s,%s,%s" % (self._fmt((y, m)), lat, lon, value))
            m += 1
            if m > 12:
                m = 1
                y += 1
        return ("\n".join(lines) + "\n").encode("utf-8")

    def _daily_csv(self, spec, start, end, lat, lon) -> bytes:
        # A failed whole-year request falls back to month-by-month requests.
        if (
            start.month == 1 and start.day == 1
            and end.month == 12 and end.day == 31
            and start.year in spec.broken_years
        ):
            raise ChirpsError("HTTP 503 service unavailable for year %d" % start.year)
        lines = ["time,latitude,longitude,precip", "UTC,degrees_north,degrees_east,mm/day"]
        day = start
        while day <= end:
            ym = (day.year, day.month)
            valid = (
                ym <= spec.valid_until
                and ym not in spec.missing_months
                and (day.year, day.month, day.day) not in spec.missing_days
            )
            value = ("%.4f" % spec.value) if valid else "NaN"
            lines.append(
                "%sT00:00:00Z,%s,%s,%s"
                % (day.isoformat(), lat, lon, value)
            )
            day += timedelta(days=1)
        return ("\n".join(lines) + "\n").encode("utf-8")


def _cfg(hosts=(H1,), datasets=(MONTHLY,)):
    return replace(
        AuditConfig(),
        chirps_erddap_hosts=tuple(hosts),
        chirps_erddap_datasets=tuple(datasets),
    )


class _Base(unittest.TestCase):
    def setUp(self):
        _COVERAGE_END_CACHE.clear()
        self._tmp = tempfile.TemporaryDirectory(prefix="chirps_multi_")
        self.tmp = Path(self._tmp.name)
        self.out_csv = self.tmp / "rainfall" / "chirps_monthly.csv"
        self.external = self.tmp / "external" / "chirps"

    def tearDown(self):
        self._tmp.cleanup()
        _COVERAGE_END_CACHE.clear()

    def fetch(self, cfg, fake, months=None):
        return fetch_chirps_monthly(
            WINDOW, cfg, BBOX, self.out_csv, self.external,
            months=list(months or MONTHS), http_get=fake,
        )


class TestCandidateSelection(_Base):
    def test_unknown_dataset_falls_through_to_next_candidate(self):
        fake = _FakeErddap({
            (H1, MONTHLY["id"]): _Dataset(
                kind="monthly", coverage_end="2023-01-01",
                valid_until=(2022, 3), unknown=True,
            ),
            (H1, DAILY["id"]): _Dataset(
                kind="daily", coverage_end="2023-01-01",
                valid_until=(2022, 3), value=1.0,
            ),
        })
        result = self.fetch(_cfg(datasets=(MONTHLY, DAILY)), fake)
        self.assertEqual([a["outcome_class"] for a in result["details"]["attempts"]][0],
                         "dataset_unavailable")
        self.assertEqual(result["details"]["selected"]["dataset"], DAILY["id"])
        self.assertEqual(result["details"]["selected"]["kind"], "daily")
        self.assertEqual(len(result["rows"]), 3)

    def test_unreachable_first_host_then_second_host(self):
        fake = _FakeErddap({
            (H1, MONTHLY["id"]): _Dataset(
                kind="monthly", coverage_end="2023-01-01",
                valid_until=(2022, 3), unavailable=True,
            ),
            (H2, MONTHLY["id"]): _Dataset(
                kind="monthly", coverage_end="2023-01-01",
                valid_until=(2022, 3),
            ),
        })
        result = self.fetch(_cfg(hosts=(H1, H2)), fake)
        attempts = result["details"]["attempts"]
        self.assertEqual(attempts[0]["outcome_class"], "host_unreachable")
        self.assertEqual(result["details"]["selected"]["host"], H2)
        self.assertEqual(len(result["rows"]), 3)

    def test_monthly_cutoff_then_daily_selected(self):
        fake = _FakeErddap({
            (H1, MONTHLY["id"]): _Dataset(
                kind="monthly", coverage_end="2025-02-28",  # .das lies
                valid_until=(2022, 1),  # only January has values
            ),
            (H1, DAILY["id"]): _Dataset(
                kind="daily", coverage_end="2026-06-30",
                valid_until=(2022, 3), value=1.5,
            ),
        })
        result = self.fetch(_cfg(datasets=(MONTHLY, DAILY)), fake)
        self.assertEqual(result["details"]["selected"]["dataset"], DAILY["id"])
        self.assertEqual(len(result["rows"]), 3)
        for row in result["rows"]:
            self.assertIn("daily summed to monthly", row["source"])
        meta = _read_meta_sidecar_full(self.out_csv)
        self.assertEqual(meta["dataset_id"], DAILY["id"])
        self.assertEqual(meta["kind"], "daily")
        self.assertEqual(meta["host"], H1)

    def test_complete_first_candidate_stops_evaluation(self):
        fake = _FakeErddap({
            (H1, MONTHLY["id"]): _Dataset(
                kind="monthly", coverage_end="2023-01-01",
                valid_until=(2022, 3),
            ),
            (H2, MONTHLY["id"]): _Dataset(
                kind="monthly", coverage_end="2023-01-01",
                valid_until=(2022, 3),
            ),
        })
        result = self.fetch(_cfg(hosts=(H1, H2)), fake)
        self.assertEqual(len(result["details"]["attempts"]), 1)
        self.assertFalse(any(H2 in url for url in fake.requests))

    def test_best_partial_and_tail_count(self):
        fake = _FakeErddap({
            (H1, MONTHLY["id"]): _Dataset(
                kind="monthly", coverage_end="2025-02-28",
                valid_until=(2022, 1),
            ),
            (H1, DAILY["id"]): _Dataset(
                kind="daily", coverage_end="2026-06-30",
                valid_until=(2022, 2), value=1.0,
            ),
        })
        result = self.fetch(_cfg(datasets=(MONTHLY, DAILY)), fake)
        self.assertEqual(result["details"]["selected"]["dataset"], DAILY["id"])
        self.assertEqual(result["details"]["months_unavailable_tail"], 1)
        self.assertEqual(result["details"]["last_valid_month"], "2022-02")

    def test_months_after_last_valid_are_tail_not_failure(self):
        fake = _FakeErddap({
            (H1, MONTHLY["id"]): _Dataset(
                kind="monthly", coverage_end="2023-01-01",  # .das claims more
                valid_until=(2022, 1),
            ),
        })
        result = self.fetch(_cfg(), fake)
        self.assertEqual([(r["year"], r["month"]) for r in result["rows"]], [(2022, 1)])
        self.assertFalse(result["errors"])
        self.assertEqual(result["details"]["months_unavailable_tail"], 2)
        self.assertEqual(result["details"]["incomplete_months"], [])
        self.assertEqual(
            [(b[0], b[1]) for b in result["beyond"]], [(2022, 2), (2022, 3)]
        )

    def test_middle_hole_marks_failed_but_keeps_rows(self):
        fake = _FakeErddap({
            (H1, MONTHLY["id"]): _Dataset(
                kind="monthly", coverage_end="2023-01-01",
                valid_until=(2022, 3), missing_months=((2022, 2),),
            ),
        })
        result = self.fetch(_cfg(), fake)
        self.assertEqual({(r["year"], r["month"]) for r in result["rows"]},
                         {(2022, 1), (2022, 3)})
        self.assertTrue(any(e.get("error") == "internal_hole" for e in result["errors"]))
        self.assertIn(
            "2022-02",
            ",".join(
                "%04d-%02d" % (m["year"], m["month"])
                for m in result["details"]["incomplete_months"]
            ),
        )
        rows = self.out_csv.read_text(encoding="utf-8")
        self.assertIn("2022,1", rows)
        self.assertIn("2022,3", rows)
        self.assertNotIn("2022,2,", rows)


class TestDailyAggregation(_Base):
    def test_daily_month_missing_one_day_is_unavailable(self):
        fake = _FakeErddap({
            (H1, DAILY["id"]): _Dataset(
                kind="daily", coverage_end="2023-01-01",
                valid_until=(2022, 3), missing_days=((2022, 2, 15),),
            ),
        })
        result = self.fetch(_cfg(datasets=(DAILY,)), fake)
        self.assertEqual({(r["year"], r["month"]) for r in result["rows"]},
                         {(2022, 1), (2022, 3)})
        incomplete = result["details"]["incomplete_months"]
        self.assertEqual([(m["year"], m["month"]) for m in incomplete], [(2022, 2)])

    def test_daily_year_failure_falls_back_month_by_month(self):
        fake = _FakeErddap({
            (H1, DAILY["id"]): _Dataset(
                kind="daily", coverage_end="2023-01-01",
                valid_until=(2022, 3), broken_years=(2022,),
            ),
        })
        result = self.fetch(_cfg(datasets=(DAILY,)), fake)
        self.assertEqual(len(result["rows"]), 3)
        self.assertFalse(result["errors"])

    def test_daily_sum_is_mm_per_day_summed(self):
        fake = _FakeErddap({
            (H1, DAILY["id"]): _Dataset(
                kind="daily", coverage_end="2023-01-01",
                valid_until=(2022, 3), value=2.0,
            ),
        })
        result = self.fetch(_cfg(datasets=(DAILY,)), fake)
        by_month = {(r["year"], r["month"]): r["precip_mm"] for r in result["rows"]}
        self.assertAlmostEqual(by_month[(2022, 1)], 62.0, places=4)
        self.assertAlmostEqual(by_month[(2022, 2)], 56.0, places=4)
        self.assertAlmostEqual(by_month[(2022, 3)], 62.0, places=4)


class TestNoMixingAndReuse(_Base):
    def test_second_dataset_rebuilds_csv_and_sidecar(self):
        monthly_fake = _FakeErddap({
            (H1, MONTHLY["id"]): _Dataset(
                kind="monthly", coverage_end="2023-01-01",
                valid_until=(2022, 3), value=5.0,
            ),
        })
        self.fetch(_cfg(datasets=(MONTHLY,)), monthly_fake)
        first = _read_meta_sidecar_full(self.out_csv)
        self.assertEqual(first["dataset_id"], MONTHLY["id"])

        daily_fake = _FakeErddap({
            (H1, DAILY["id"]): _Dataset(
                kind="daily", coverage_end="2023-01-01",
                valid_until=(2022, 3), value=1.0,
            ),
        })
        result = self.fetch(_cfg(datasets=(DAILY,)), daily_fake)
        second = _read_meta_sidecar_full(self.out_csv)
        self.assertEqual(second["dataset_id"], DAILY["id"])
        self.assertEqual(result["details"]["selected"]["dataset"], DAILY["id"])
        for row in result["rows"]:
            self.assertIn(DAILY["id"], row["source"])

    def test_failed_refetch_keeps_old_csv(self):
        complete = [
            {"year": 2022, "month": m, "precip_mm": 10.0 + m,
             "n_pixels": 1, "source": "old"}
            for m in (1, 2, 3)
        ]
        _write_csv(self.out_csv, complete)
        _write_meta_sidecar(
            self.out_csv, [], dataset_id=MONTHLY["id"], host=H1, kind="monthly"
        )
        before_csv = self.out_csv.read_bytes()
        before_meta = self.out_csv.with_suffix(".csv.meta.json").read_bytes()

        fake = _FakeErddap({
            (H1, MONTHLY["id"]): _Dataset(
                kind="monthly", coverage_end="2023-01-01",
                valid_until=(2022, 3), unavailable=True,
            ),
        })
        result = self.fetch(_cfg(), fake)
        self.assertTrue(result["details"]["reused"])
        self.assertEqual(self.out_csv.read_bytes(), before_csv)
        self.assertEqual(
            self.out_csv.with_suffix(".csv.meta.json").read_bytes(), before_meta
        )

    def test_cell_cache_is_dataset_specific(self):
        fake = _FakeErddap({
            (H1, DAILY["id"]): _Dataset(
                kind="daily", coverage_end="2023-01-01",
                valid_until=(2022, 3), value=1.0,
            ),
        })
        self.fetch(_cfg(datasets=(DAILY,)), fake)
        cache_root = self.external.parent / "chirps_erddap"
        matches = [
            p for p in cache_root.rglob("2022-01.json")
            if DAILY["id"] in p.parts
        ]
        self.assertTrue(matches, "expected dataset-specific cell cache path")


class TestRunChirpsReuseAndWarnings(unittest.TestCase):
    def _paths(self, tmp: Path) -> PlotPaths:
        return PlotPaths(tmp, "chirps_plot", "a" * 64)

    def test_old_sidecar_counts_as_monthly_and_is_reused(self):
        from unittest import mock
        from src.audit.sources.chirps import chirps_months_needed, run_chirps

        cfg = _cfg()
        window = (date(2022, 1, 1), date(2022, 2, 28))
        needed = chirps_months_needed(window, cfg)
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            rows = [
                {"year": y, "month": m, "precip_mm": 1.0, "n_pixels": 1, "source": "old"}
                for y, m in needed
            ]
            _write_csv(paths.chirps_csv, rows)
            _write_meta_sidecar(paths.chirps_csv, [])  # old-style: no dataset_id
            with mock.patch(
                "src.audit.sources.chirps.fetch_chirps_monthly"
            ) as fetch:
                result = run_chirps(cfg, _grid(), window, paths)
            fetch.assert_not_called()
            self.assertTrue(result["details"]["reused"])
            self.assertEqual(result["details"]["dataset_id"], MONTHLY["id"])

    def test_sidecar_from_unconfigured_dataset_triggers_refetch(self):
        from unittest import mock
        from src.audit.sources.chirps import chirps_months_needed, run_chirps

        cfg = _cfg(datasets=(DAILY,))
        window = (date(2022, 1, 1), date(2022, 2, 28))
        needed = chirps_months_needed(window, cfg)
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            rows = [
                {"year": y, "month": m, "precip_mm": 1.0, "n_pixels": 1, "source": "old"}
                for y, m in needed
            ]
            _write_csv(paths.chirps_csv, rows)
            _write_meta_sidecar(
                paths.chirps_csv, [], dataset_id=MONTHLY["id"],
                host=H1, kind="monthly",
            )
            fake_result = {
                "rows": rows,
                "errors": [],
                "beyond": [],
                "details": {
                    "selected": {"host": H1, "dataset": DAILY["id"], "kind": "daily"},
                    "months_unavailable_tail": 0,
                },
            }
            with mock.patch(
                "src.audit.sources.chirps.fetch_chirps_monthly",
                return_value=fake_result,
            ) as fetch:
                result = run_chirps(cfg, _grid(), window, paths)
            fetch.assert_called_once()
            self.assertFalse(result["details"]["reused"])

    def test_tail_warning_reaches_adapter_warnings(self):
        from unittest import mock
        from src.audit.sources.chirps import chirps_months_needed, run_chirps

        cfg = _cfg(datasets=(DAILY,))
        window = (date(2022, 1, 1), date(2022, 3, 31))
        needed = chirps_months_needed(window, cfg)
        rows = [
            {"year": y, "month": m, "precip_mm": 1.0, "n_pixels": 1, "source": "daily"}
            for y, m in needed if (y, m) <= (2022, 2)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            fake_result = {
                "rows": rows,
                "errors": [],
                "beyond": [],
                "details": {
                    "selected": {"host": H1, "dataset": DAILY["id"], "kind": "daily"},
                    "months_unavailable_tail": 1,
                },
            }
            with mock.patch(
                "src.audit.sources.chirps.fetch_chirps_monthly",
                return_value=fake_result,
            ):
                result = run_chirps(cfg, _grid(), window, paths)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(
            any(
                w.startswith(
                    "CHIRPS rainfall unavailable after 2022-02 from "
                    + DAILY["id"]
                )
                for w in result["_warnings"]
            ),
            result["_warnings"],
        )


class TestFingerprintAndCacheKey(unittest.TestCase):
    _FP = "a2eac53143bee65d78cee3e8602ac2dbe9371562f64865692004c6d635089db7"
    _CK = "5e62bd9684316b7f"

    def test_fingerprint_unchanged(self):
        self.assertEqual(acquisition_fingerprint(AuditConfig()), self._FP)

    def test_cache_key_prefix_unchanged(self):
        ck = compute_cache_key(
            "05c912e067299a78217f3b7ffabf7cf5bed8088ab55a25ff243280e20ff56d2a",
            {"start": "2022-01-01", "end": "2023-04-30"},
            {
                "epsg": 32643,
                "transform": [10.0, 0.0, 779900.0, 0.0, -10.0, 1424280.0],
                "width": 461, "height": 461, "resolution_m": 10.0,
                "bounds_utm": [779900.0, 1419670.0, 784510.0, 1424280.0],
            },
            acquisition_fingerprint(AuditConfig()),
            None,
        )
        self.assertEqual(ck[:16], self._CK)


def _grid():
    class _G:
        bounds = (77.60, 12.85, 77.62, 12.87)
        crs = "EPSG:4326"
    return _G()


if __name__ == "__main__":
    unittest.main()
