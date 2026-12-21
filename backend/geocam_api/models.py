"""Pydantic v2 contracts for the GeoCAM site registry and API."""

from datetime import date as Date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class BoundaryFileRef(StrictModel):
    """Original boundary file reference from the site record."""

    path: str = Field(min_length=1)
    checksum: str = Field(min_length=8)
    original_filename: str | None = None
    format: str | None = None

    @field_validator("checksum")
    @classmethod
    def _checksum_shape(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned.startswith("sha256:"):
            cleaned = cleaned[7:]
        if len(cleaned) != 64 or any(ch not in "0123456789abcdef" for ch in cleaned):
            raise ValueError("checksum must be a SHA-256 hex digest")
        return cleaned


class ProgressStatus(StrictModel):
    """Exact administrative status and its date, when exposed by the source."""

    status: str | None = None
    date: Date | None = None
    source_url: str | None = None


class SupportingDocument(StrictModel):
    title: str | None = None
    url: str | None = None
    retrieved_date: Date | None = None
    document_type: str | None = None


class SatellitePeriod(StrictModel):
    start: Date
    end: Date

    @model_validator(mode="after")
    def _ordered(self) -> "SatellitePeriod":
        if self.end < self.start:
            raise ValueError("satellite period end must not be before start")
        return self


class SiteRecord(StrictModel):
    """Blueprint 3.4 evidence-register fields plus source provenance."""

    schema_version: str = "1.0"
    site_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")
    site_name: str = Field(min_length=1)
    state: str | None = None
    district: str | None = None
    division: str | None = None
    range: str | None = None
    work_type: str | None = None
    fca_project_id: str | None = None
    activity_type: str | None = None
    reported_work_year: str | int | None = None
    registration_date: Date | None = None
    plantation_date: Date | None = None
    completion_date: Date | None = None
    reported_area_ha: float | None = Field(default=None, gt=0)
    reported_area_source_value: str | None = None
    boundary_file: BoundaryFileRef
    #: The original KML/KMZ/GeoJSON as downloaded from the source, unchanged.
    original_boundary: BoundaryFileRef | None = None
    progress_status: ProgressStatus | None = None
    supporting_documents: list[SupportingDocument] = Field(default_factory=list)
    satellite_period: SatellitePeriod | None = None
    readiness_grade: Literal["A", "B", "C"] | None = None
    readiness_explanation: str | None = None
    limitations: list[str] = Field(default_factory=list)
    source_url: str | None = None
    retrieved_date: Date | None = None


class CacheSource(StrictModel):
    name: str
    status: str
    scene_count: int | None = None


class CacheManifest(BaseModel):
    """Prepared satellite cache manifest.  Tolerant of additive fields."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    schema_version: str = "1.0"
    site_id: str | None = None
    cache_key: str | None = None
    status: str = "unknown"
    prepared_utc: str | None = None
    date_range: SatellitePeriod | None = None
    scene_count: int | None = None
    valid_observation_count: int | None = None
    sources: list[CacheSource] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class BoundarySummary(BaseModel):
    path: str
    checksum: str | None = None
    checksum_ok: bool | None = None
    source_format: str | None = None
    source_crs: str | None = None
    geometry: dict[str, Any] | None = None
    geometry_type: str | None = None
    geometry_valid: bool | None = None
    validity_reason: str | None = None
    area_ha_geodesic: float | None = None
    area_ha_projected: float | None = None
    reported_area_ha: float | None = None
    area_discrepancy_pct: float | None = None
    crs_projected: str | None = None
    centroid_lonlat: tuple[float, float] | None = None
    bbox_lonlat: tuple[float, float, float, float] | None = None


class ReadinessCheck(BaseModel):
    key: str
    label: str
    passed: bool
    detail: str


class ReadinessAssessment(BaseModel):
    grade: Literal["A", "B", "C"]
    reported_grade: Literal["A", "B", "C"] | None = None
    summary: str
    reasons: list[str]
    checks: list[ReadinessCheck]
    complete_post_seasons: int | None = None


class ConfigSummary(BaseModel):
    path: str
    sha256: str
    plot_id: str | None = None


class CacheSummary(BaseModel):
    manifest: CacheManifest | None = None
    date_range: SatellitePeriod | None = None
    status: str | None = None
    scene_count: int | None = None
    valid_observation_count: int | None = None
    prepared_utc: str | None = None


class ValidationSummary(BaseModel):
    valid: bool
    problems: list[str]
    warnings: list[str]


SiteKind = Literal["campa", "example"]


class ExampleSiteFacts(BaseModel):
    """Presentation facts for a demonstration plot (never a CAMPA record)."""

    plot_label: str
    imagery_window: SatellitePeriod | None = None
    sentinel2_scenes: int | None = None
    sentinel1_scenes: int | None = None
    rainfall_months: int | None = None
    grid_width: int | None = None
    grid_height: int | None = None
    resolution_m: float | None = None
    coverage_km: float | None = None
    cache_key: str | None = None
    readiness_checks: list[ReadinessCheck] = Field(default_factory=list)


class SiteSummary(BaseModel):
    site_id: str
    site_name: str
    state: str | None = None
    district: str | None = None
    division: str | None = None
    range: str | None = None
    work_type: str | None = None
    activity_type: str | None = None
    reported_work_year: str | int | None = None
    plantation_date: Date | None = None
    reported_area_ha: float | None = None
    progress_status: ProgressStatus | None = None
    readiness_grade: Literal["A", "B", "C"]
    readiness_reasons: list[str]
    satellite_period: SatellitePeriod | None = None
    cache_date_range: SatellitePeriod | None = None
    cache_status: str | None = None
    boundary_geometry: dict[str, Any] | None = None
    boundary_centroid: tuple[float, float] | None = None
    boundary_area_ha: float | None = None
    boundary_valid: bool | None = None
    is_fixture: bool = False
    site_kind: SiteKind = "campa"
    display_name: str | None = None
    display_subtitle: str | None = None
    accent_color: str | None = None
    cache_path: str | None = None
    cache_key: str | None = None
    example: ExampleSiteFacts | None = None


class PipelineStepInfo(BaseModel):
    """One observable pipeline step exposed to the frontend."""

    stage: str
    blueprint_stages: list[str] = Field(default_factory=list)
    markers: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    warning_markers: list[str] = Field(default_factory=list)


class PipelineSummary(BaseModel):
    """Site pipeline readiness surfaced with the site detail."""

    available: bool
    source_dir: str | None = None
    plot_id: str | None = None
    expected_cache_key: str | None = None
    steps: list[PipelineStepInfo] = Field(default_factory=list)
    blocked_reasons: list[str] = Field(default_factory=list)


class SiteDetail(BaseModel):
    site: SiteRecord
    readiness: ReadinessAssessment
    boundary: BoundarySummary | None = None
    cache: CacheSummary | None = None
    config: ConfigSummary | None = None
    pipeline: PipelineSummary | None = None
    is_fixture: bool = False
    site_kind: SiteKind = "campa"
    display_name: str | None = None
    display_subtitle: str | None = None
    accent_color: str | None = None
    example: ExampleSiteFacts | None = None
    validation: ValidationSummary


class MonitoringEntry(BaseModel):
    """Latest completed+verified run for a site, used by Site Monitoring."""

    site_id: str
    display_name: str | None = None
    site_kind: SiteKind = "campa"
    run_id: str
    status: str
    created_at: datetime
    finished_at: datetime | None = None
    bundle_id: str | None = None
    bundle_verified: bool | None = None
    verdict: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str = "geocam-api"
    version: str
    #: Rich runtime status (Phase 3).  All optional so existing clients keep
    #: working; the frontend status dot reads ``runs_enabled``.
    api_url: str | None = None
    sites_dir: str | None = None
    site_count: int | None = None
    runs_dir: str | None = None
    pipeline_python: str | None = None
    pipeline_python_exists: bool | None = None
    pipeline_python_version: str | None = None
    runs_enabled: bool = True
    runs_disabled_reason: str | None = None
    fixture_mode: bool = False
