"""Pydantic contracts for the GeoCAM map-preview service."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

PreviewRole = Literal["input", "output"]
LegendType = Literal["sequential", "diverging", "categorical"]


class LegendStop(BaseModel):
    value: float | None = None
    color: str
    label: str | None = None


class Legend(BaseModel):
    type: LegendType
    stops: list[LegendStop] = Field(default_factory=list)
    min: float | None = None
    max: float | None = None
    units: str | None = None
    subtraction_order: str | None = None
    description: str | None = None


class PreviewRecord(BaseModel):
    preview_id: str
    run_id: str
    source_artifact_id: str | None = None
    kind: str
    role: PreviewRole
    relative_path: str
    url: str
    date: str | None = None
    period: str | None = None
    corners: list[list[float]] = Field(default_factory=list)
    legend: Legend
    source_crs: str | None = None
    source_resolution: float | None = None
    stretch: dict[str, Any] | None = None
    sha256: str
    png_sha256: str
    source_path: str
    width: int
    height: int
    subtitle: str | None = None


class PreviewIndex(BaseModel):
    run_id: str
    site_id: str | None = None
    built_utc: str | None = None
    previews: list[PreviewRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class LayerGroup(BaseModel):
    role: PreviewRole
    label: str
    items: list[PreviewRecord] = Field(default_factory=list)


class LayersResponse(BaseModel):
    run_id: str
    available: bool
    status: str = "ok"
    reason: str | None = None
    groups: list[LayerGroup] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list)


class TimeseriesColumn(BaseModel):
    key: str
    label: str
    units: str | None = None
    aggregation: str | None = None
    derived: bool = False
    source_column: str | None = None


class TimeseriesPoint(BaseModel):
    season_year: int | None = None
    season_start: str | None = None
    season_end: str | None = None
    is_baseline: bool | None = None
    date: str | None = None
    plot: dict[str, Any] | None = None
    control: dict[str, Any] | None = None
    rainfall: dict[str, Any] | None = None
    missing: bool = False


class TimeseriesResponse(BaseModel):
    run_id: str
    available: bool
    status: str = "ok"
    reason: str | None = None
    source_artifact: str | None = None
    source_csv: str | None = None
    schema_: list[TimeseriesColumn] = Field(default_factory=list, alias="schema")
    series: list[TimeseriesPoint] = Field(default_factory=list)
    missing_periods: list[TimeseriesPoint] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


class CandidatesResponse(BaseModel):
    run_id: str
    status: str
    reason: str | None = None
    method: str | None = None
    crs: str = "EPSG:4326"
    feature_count: int = 0
    features: list[dict[str, Any]] = Field(default_factory=list)
    note: str | None = None


class SampleResponse(BaseModel):
    run_id: str
    artifact_id: str
    lon: float
    lat: float
    date: str | None = None
    layer: str
    value: Any = None
    bands: dict[str, Any] | None = None
    nodata: bool = False
    outside_extent: bool = False
    units: str | None = None


class ChartRecord(BaseModel):
    chart_id: str
    name: str
    title: str
    description: str
    url: str
    sha256: str
    size: int
    source_path: str
    shared_with: list[str] = Field(default_factory=list)


class ChartsResponse(BaseModel):
    run_id: str
    available: bool
    status: str = "ok"
    reason: str | None = None
    charts: list[ChartRecord] = Field(default_factory=list)


class ThumbnailMeta(BaseModel):
    site_id: str
    available: bool
    status: str = "ok"
    reason: str | None = None
    sensor: str | None = None
    date: str | None = None
    source: str | None = None
    url: str | None = None
    sha256: str | None = None
    width: int | None = None
    height: int | None = None
    caption: str | None = None
    #: Geographic corners [lon, lat] of the rendered thumbnail extent, clockwise
    #: from top-left, for MapLibre image-source placement.
    corners: list[list[float]] | None = None
    #: Ground resolution in metres per pixel (native resolution).
    resolution_m: float | None = None
    #: Padded extent in kilometres across (grid width × resolution / 1000).
    coverage_km: float | None = None