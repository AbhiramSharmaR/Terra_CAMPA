"""Pipeline PNG charts, deduplicated by content hash.

Charts are content-addressed: identical plotted inputs produce identical bytes.
When two chart files share a ``sha256`` the API returns one record with a note
listing which outputs share it, so the same chart is never shown twice as if it
were independent evidence.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..analysis_selection import select_newest_analysis
from .models import ChartRecord, ChartsResponse

_DESCRIPTIONS = {
    "trajectory.png": (
        "Vegetation trajectory",
        "NDVI trajectory, plot-minus-control difference, Sentinel-1 VH and CHIRPS rainfall.",
    ),
    "inference.png": (
        "Difference-in-differences",
        "Per-season difference-in-differences estimate with bootstrap interval and placebo band.",
    ),
    "changes.png": (
        "Change timeline",
        "Detected change/encroachment timeline from the spatial change analysis.",
    ),
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _chart_id(run_id: str, relative: str) -> str:
    return hashlib.sha256((run_id + "|" + relative).encode("utf-8")).hexdigest()[:16]


def build_charts(run_id: str, workspace: str | Path) -> ChartsResponse:
    ws = Path(workspace)
    search_roots: list[Path] = []
    analysis = select_newest_analysis(ws)
    if analysis is not None and (analysis / "charts").is_dir():
        search_roots.append(analysis)
    bundles_root = ws / "bundles"
    if bundles_root.is_dir():
        search_roots.append(bundles_root)
    files: list[Path] = []
    for root in search_roots:
        files.extend(sorted(root.rglob("charts/*.png")))
    if not files:
        return ChartsResponse(
            run_id=run_id,
            available=False,
            status="not_produced",
            reason="this run produced no pipeline chart PNGs",
        )
    by_hash: dict[str, list[tuple[Path, str]]] = {}
    for path in files:
        try:
            digest = _sha256(path)
        except OSError:
            continue
        relative = path.relative_to(ws).as_posix()
        by_hash.setdefault(digest, []).append((path, relative))

    charts: list[ChartRecord] = []
    for digest, entries in by_hash.items():
        # Prefer the analysis path over the bundle copy for the canonical record.
        entries.sort(key=lambda item: (0 if item[1].startswith("analysis/") else 1, item[1]))
        canonical_path, canonical_relative = entries[0]
        name = canonical_path.name
        title, description = _DESCRIPTIONS.get(
            name, (name, "Pipeline chart (%s)." % name)
        )
        shared = sorted({rel for _path, rel in entries})
        charts.append(
            ChartRecord(
                chart_id=_chart_id(run_id, canonical_relative),
                name=name,
                title=title,
                description=description,
                url="/api/v1/runs/%s/charts/%s.png" % (run_id, _chart_id(run_id, canonical_relative)),
                sha256=digest,
                size=canonical_path.stat().st_size,
                source_path=canonical_relative,
                shared_with=shared if len(shared) > 1 else [],
            )
        )
    charts.sort(key=lambda c: (c.name != "trajectory.png", c.name))
    return ChartsResponse(run_id=run_id, available=True, status="ok", charts=charts)


def find_chart_path(run_id: str, workspace: str | Path, chart_id: str) -> Path | None:
    ws = Path(workspace)
    response = build_charts(run_id, ws)
    for chart in response.charts:
        if chart.chart_id == chart_id:
            return ws / chart.source_path
    return None