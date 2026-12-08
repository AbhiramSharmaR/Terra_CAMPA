"""GeoCAM map-preview service (post-run GeoCAM stage).

Everything here only displays data the pipeline or the prepared source cache
already wrote.  It computes no index and no change value.
"""

from __future__ import annotations

from .candidates import build_candidates
from .charts import build_charts, find_chart_path
from .layers import build_layers
from .models import (
    CandidatesResponse,
    ChartRecord,
    ChartsResponse,
    LayersResponse,
    Legend,
    LegendStop,
    PreviewIndex,
    PreviewRecord,
    SampleResponse,
    ThumbnailMeta,
    TimeseriesResponse,
)
from .sample import sample_artifact
from .service import build_previews, index_path, load_preview_index
from .thumbnail import get_thumbnail
from .timeseries import build_timeseries

__all__ = [
    "build_candidates",
    "build_charts",
    "build_layers",
    "build_previews",
    "build_timeseries",
    "CandidatesResponse",
    "ChartRecord",
    "ChartsResponse",
    "find_chart_path",
    "get_thumbnail",
    "index_path",
    "LayersResponse",
    "Legend",
    "LegendStop",
    "load_preview_index",
    "PreviewIndex",
    "PreviewRecord",
    "SampleResponse",
    "sample_artifact",
    "ThumbnailMeta",
    "TimeseriesResponse",
]