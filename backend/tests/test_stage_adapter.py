"""Stage adapter tests built from real captured pipeline stdout."""

from __future__ import annotations

from geocam_api.jobs.stage_adapter import (
    StageScan,
    _bundle_id_from_path,
    is_terminal_success,
    scan_stdout,
)

# Real stdout lines captured from a DEV-EXAMPLE run.
REAL_RUN_AUDIT_STDOUT = [
    "Verdict: needs_field_verification",
    "  confidence: not applicable (not_applicable)",
    "  headline: Field inspection required: only 1 complete post-planting season(s); at least 2 are required.",
    r"Bundle: C:\runs\01M9BDPS\workspace\bundles\2ff86fdaf181cd9f",
    "  entry_sha256: 539403e0538b1f03cec75eb61989c3fb4cfbb99fef371f0b0cffcd9c39f43c7c",
]

REAL_INSPECT_STDOUT = (
    "Grid consistency: all cached rasters share the manifest grid."
)


def test_bundle_id_from_path_uses_directory_name() -> None:
    assert _bundle_id_from_path(r"C:\runs\x\bundles\2ff86fdaf181cd9f") == "2ff86fdaf181cd9f"
    assert _bundle_id_from_path("/a/b/bundles/deadbeef") == "deadbeef"


def test_scan_stdout_run_audit_captures_verdict_and_bundle() -> None:
    scan = StageScan()
    for line in REAL_RUN_AUDIT_STDOUT:
        scan = scan_stdout(line, "run_audit", scan)
    assert scan.bundle_id == "2ff86fdaf181cd9f"
    assert scan.verdict == "needs_field_verification"
    assert scan.completed is True


def test_scan_stdout_inspect_cache_marker() -> None:
    scan = scan_stdout(REAL_INSPECT_STDOUT, "inspect_cache", StageScan())
    assert scan.completed is True


def test_scan_stdout_verify_bundle_pass() -> None:
    scan = scan_stdout(
        "PASS: bundle 2ff86fdaf181cd9f is consistent.", "verify_bundle", StageScan()
    )
    assert scan.completed is True


def test_scan_stdout_build_series_up_to_date_counts_as_complete() -> None:
    scan = scan_stdout(
        "Analysis is up to date: C:\\x\\analysis\\key", "build_series", StageScan()
    )
    assert scan.completed is True


def test_chart_failed_is_a_warning_not_a_failure() -> None:
    scan = scan_stdout(
        "CHART_FAILED: trajectory chart could not be rendered", "build_series", StageScan()
    )
    assert scan.chart_failed is True
    # Exit 0 with a CHART_FAILED warning is still a successful step.
    assert is_terminal_success(0, scan) is True
    assert is_terminal_success(1, scan) is False


def test_scan_stdout_does_not_treat_verdict_as_completion_alone() -> None:
    # Only the Bundle line marks run_audit complete.
    scan = scan_stdout("Verdict: needs_field_verification", "run_audit", StageScan())
    assert scan.completed is False
    scan = scan_stdout("Bundle: /x/bundles/abc123", "run_audit", scan)
    assert scan.completed is True
