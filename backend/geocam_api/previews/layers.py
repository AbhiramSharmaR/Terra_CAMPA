"""Group a run's previews into the layer panel's input/output sections."""

from __future__ import annotations

from pathlib import Path

from .models import LayerGroup, LayersResponse
from .service import load_preview_index


def build_layers(run_id: str, run_dir: str | Path) -> LayersResponse:
    index = load_preview_index(run_dir)
    if index is None or not index.previews:
        return LayersResponse(
            run_id=run_id,
            available=False,
            status="not_produced",
            reason="no map previews have been built for this run",
        )
    inputs = [p for p in index.previews if p.role == "input"]
    outputs = [p for p in index.previews if p.role == "output"]
    dates = sorted({p.date for p in inputs if p.date})
    groups = [
        LayerGroup(role="input", label="Inputs (satellite imagery)", items=inputs),
        LayerGroup(role="output", label="Analysis outputs", items=outputs),
    ]
    return LayersResponse(
        run_id=run_id,
        available=True,
        status="ok",
        reason=None,
        groups=groups,
        dates=dates,
    )