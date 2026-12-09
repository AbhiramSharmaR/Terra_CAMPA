"""Consolidated multi-site report (blueprint 8.2).

Compares the selected runs without ranking.  Every value comes from the runs'
own artifacts; the note explains when periods or methods differ.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..reports import consolidated_root, sha256_file
from ..verdict_mapping import field_notice, map_verdict
from .compose import _CAVEAT, _find_verdict
from .render import html_to_pdf

_TEMPLATES = Path(__file__).resolve().parent / "templates"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _data_url(path: Path) -> str | None:
    if not path.is_file():
        return None
    payload = base64.b64encode(path.read_bytes()).decode("ascii")
    return "data:image/png;base64,%s" % payload


def _load_preview_index(run_dir: Path) -> dict[str, Any] | None:
    path = run_dir / "previews" / "index.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _locator(run_dir: Path) -> str | None:
    index = _load_preview_index(run_dir)
    if not index:
        return None
    true_colour = sorted(
        (
            item
            for item in index.get("previews") or []
            if item.get("kind") == "true_colour" and item.get("date")
        ),
        key=lambda item: item["date"],
    )
    if not true_colour:
        return None
    return _data_url(run_dir / true_colour[-1]["relative_path"])


def _row(
    *,
    run_id: str,
    workspace: Path,
    run_dir: Path,
    site_record: dict[str, Any],
    readiness: dict[str, Any] | None,
) -> dict[str, Any]:
    verdict = _find_verdict(workspace) or {}
    mapping = map_verdict(verdict)
    notice = field_notice(verdict)
    period = site_record.get("satellite_period") or {}
    return {
        "run_id": run_id,
        "site_id": site_record.get("site_id"),
        "site_name": site_record.get("site_name"),
        "activity_year": site_record.get("reported_work_year"),
        "reported_area_ha": site_record.get("reported_area_ha"),
        "satellite_period": "%s → %s" % (period.get("start") or "—", period.get("end") or "—"),
        "period_start": period.get("start"),
        "period_end": period.get("end"),
        "phase_mode": verdict.get("phase_mode"),
        "sufficiency": (
            "passed"
            if isinstance(verdict.get("data_sufficiency"), dict)
            and verdict["data_sufficiency"].get("passed")
            else "gates reported"
        ),
        "state": mapping.state,
        "justification": mapping.justification,
        "notice_label": notice.label if notice else None,
        "notice_detail": notice.detail if notice else None,
        "readiness_grade": (readiness or {}).get("grade"),
        "locator": _locator(run_dir),
    }


def compose_consolidated(
    *,
    runs: list[dict[str, Any]],
    runs_root: str | Path,
    run_dir_for: Callable[[str], Path],
    environment_lookup: Callable[[str], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Compose the consolidated report for the given run records.

    ``runs`` is a list of dicts with ``run_id``, ``workspace``, ``site_record``
    and ``readiness``.
    """

    rows = [
        _row(
            run_id=entry["run_id"],
            workspace=Path(entry["workspace"]),
            run_dir=run_dir_for(entry["run_id"]),
            site_record=entry["site_record"],
            readiness=entry.get("readiness"),
        )
        for entry in runs
    ]
    periods = {(row["period_start"], row["period_end"], row["phase_mode"]) for row in rows}
    periods_differ = len(periods) > 1

    report_id = "consolidated-%s" % hashlib.sha256(
        "\n".join(sorted(row["run_id"] for row in rows)).encode("utf-8")
    ).hexdigest()[:12]

    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATES)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    html = env.get_template("consolidated.html.j2").render(
        generated_utc=_now(),
        report_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        rows=rows,
        periods_differ=periods_differ,
        caveat=_CAVEAT,
        run_ids=[row["run_id"] for row in rows],
    )

    target = consolidated_root(runs_root) / report_id
    target.mkdir(parents=True, exist_ok=True)
    html_path = target / "geocam_consolidated.html"
    html_path.write_text(html, encoding="utf-8")
    pdf_path = target / "geocam_consolidated.pdf"
    ok, reason = html_to_pdf(html, pdf_path, run_id=report_id)

    base = {
        "report_id": report_id,
        "type": "consolidated",
        "label": "Consolidated multi-site report",
        "generated_utc": _now(),
        "verification": {"status": "not_applicable", "problems": [], "verified_utc": None},
        "run_ids": [row["run_id"] for row in rows],
        "site_ids": [row["site_id"] for row in rows],
    }
    if ok and pdf_path.is_file():
        base.update(
            {
                "status": "generated",
                "path": pdf_path.relative_to(consolidated_root(runs_root)).as_posix(),
                "sha256": sha256_file(pdf_path),
                "size": pdf_path.stat().st_size,
            }
        )
    else:
        base.update(
            {
                "status": "html_only",
                "reason": reason,
                "path": html_path.relative_to(consolidated_root(runs_root)).as_posix(),
                "sha256": sha256_file(html_path),
                "size": html_path.stat().st_size,
            }
        )
    return base
