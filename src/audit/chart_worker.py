"""Child-process entry point for the Phase 2 trajectory chart.

Rendering is isolated so that a hard C-level crash in Matplotlib, NumPy or
GDAL becomes a warning in the parent analysis instead of terminating it.

Usage (invoked by :func:`src.audit.charts.render_trajectory_chart`):
    python chart_worker.py <payload.json> <output.png> <result.json>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) != 3:
        print("Error: chart_worker expects payload, output and result paths.")
        return 2
    payload_path = Path(arguments[0])
    output_path = Path(arguments[1])
    result_path = Path(arguments[2])

    project_root = str(Path(__file__).resolve().parent.parent.parent)
    if project_root not in sys.path:
        sys.path.insert(0, project_root)

    try:
        payload = json.loads(payload_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print("Error: could not read chart payload: %s" % exc)
        return 2

    if payload.get("kind") == "inference":
        from src.audit.charts import make_inference_chart

        warnings = make_inference_chart(
            output_path,
            rows=payload.get("rows") or [],
            placebo_rows=payload.get("placebo_rows") or [],
            persistence=payload.get("persistence") or {},
            config=payload.get("config") or {},
        )
    elif payload.get("kind") == "changes":
        from src.audit.charts import make_changes_chart

        warnings = make_changes_chart(
            output_path,
            summary=payload.get("summary") or {},
            cover_rows=payload.get("cover_rows") or [],
            config=payload.get("config") or {},
        )
    else:
        rainfall = {
            (int(year), int(month)): float(value)
            for year, month, value in payload.get("rainfall") or []
        }
        from src.audit.charts import make_trajectory_chart

        warnings = make_trajectory_chart(
            output_path,
            s2_rows=payload.get("s2_rows") or [],
            s1_rows=payload.get("s1_rows") or [],
            seasons=payload.get("seasons") or [],
            control_report=payload.get("control_report") or {},
            plantation_start_date=payload.get("plantation_start_date"),
            rainfall=rainfall,
            study_window=payload.get("study_window") or {},
        )
    try:
        result_path.write_text(
            json.dumps({"warnings": list(warnings)}, ensure_ascii=True),
            encoding="utf-8",
        )
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
