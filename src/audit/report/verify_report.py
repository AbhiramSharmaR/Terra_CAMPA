"""Phase 5B report verification CLI.

Usage:
    python -m src.audit.report.verify_report <reports/<bundle_id> dir>

Checks, in order:

1. ``report.pdf`` SHA-256 matches ``report.json.pdf_sha256``.
2. ``report.json.bundle_sha256`` equals the bundle's ``provenance.json``
   ``bundle_sha256``.
3. ``report.json.qr_payload`` matches
   ``geospectra:v1:<plot_id>:<bundle_id>:<bundle_sha256>``.
4. ``verify_bundle`` passes on the bundle.

Prints ``PASS`` or a precise failure list and exits nonzero on any failure.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from ..provenance import verify_bundle

_QR_PATTERN = re.compile(r"^geospectra:v1:([^:]+):([^:]+):([0-9a-f]{64})$")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def verify_report(report_dir: str | Path) -> list[str]:
    """Return a list of precise problems (empty = PASS)."""
    rdir = Path(report_dir)
    problems: list[str] = []

    report_json_path = rdir / "report.json"
    pdf_path = rdir / "report.pdf"

    if not report_json_path.is_file():
        return ["report.json is missing"]
    if not pdf_path.is_file():
        return ["report.pdf is missing"]
    try:
        report_info = _load_json(report_json_path)
    except Exception as exc:
        return ["report.json does not parse: %s" % exc]

    # 1. PDF hash.
    actual_pdf_hash = _sha256_file(pdf_path)
    if actual_pdf_hash != report_info.get("pdf_sha256"):
        problems.append(
            "pdf_sha256 mismatch: report.json says %s, file is %s"
            % (report_info.get("pdf_sha256"), actual_pdf_hash)
        )

    # Locate the bundle: <plot-dir>/reports/<bundle_id> -> <plot-dir>/bundles/<bundle_id>.
    bundle_id = report_info.get("bundle_id") or rdir.name
    plot_dir = rdir.parent.parent
    bundle_dir = plot_dir / "bundles" / str(bundle_id)
    prov_path = bundle_dir / "provenance.json"
    if not prov_path.is_file():
        problems.append("bundle provenance.json not found at %s" % prov_path)
        prov = {}
    else:
        try:
            prov = _load_json(prov_path)
        except Exception as exc:
            problems.append("bundle provenance.json does not parse: %s" % exc)
            prov = {}

    # 2. Bundle hash equality.
    if prov:
        if report_info.get("bundle_sha256") != prov.get("bundle_sha256"):
            problems.append(
                "bundle_sha256 mismatch: report.json says %s, provenance.json says %s"
                % (report_info.get("bundle_sha256"), prov.get("bundle_sha256"))
            )

    # 3. QR payload pattern.
    qr_payload = str(report_info.get("qr_payload") or "")
    match = _QR_PATTERN.match(qr_payload)
    if not match:
        problems.append(
            "qr_payload does not match geospectra:v1:<plot_id>:<bundle_id>:<bundle_sha256>: %r"
            % qr_payload
        )
    else:
        qr_plot_id, qr_bundle_id, qr_bundle_sha = match.groups()
        if prov:
            if qr_plot_id != str(prov.get("plot_id")):
                problems.append(
                    "qr_payload plot_id %r does not match provenance plot_id %r"
                    % (qr_plot_id, prov.get("plot_id"))
                )
            if qr_bundle_sha != str(prov.get("bundle_sha256")):
                problems.append(
                    "qr_payload bundle_sha256 does not match provenance bundle_sha256"
                )
        if qr_bundle_id != str(bundle_id):
            problems.append(
                "qr_payload bundle_id %r does not match report bundle_id %r"
                % (qr_bundle_id, bundle_id)
            )

    # 4. Bundle verification (hash chain, files, boundary).
    if bundle_dir.is_dir():
        problems.extend(verify_bundle(bundle_dir))
    else:
        problems.append("bundle directory not found: %s" % bundle_dir)

    return problems


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.audit.report.verify_report",
        description="Verify a report package against its provenance bundle.",
    )
    parser.add_argument("report_dir", help="Path to reports/<bundle_id>.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    problems = verify_report(args.report_dir)
    if problems:
        print("FAIL")
        for problem in problems:
            print("  - %s" % problem)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
