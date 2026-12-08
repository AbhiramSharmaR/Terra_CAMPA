"""Read-only CAMPA site registry loader and API projections."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from ..jobs.pipeline_config import load_pipeline_config
from ..models import (
    CacheManifest,
    CacheSummary,
    ConfigSummary,
    PipelineStepInfo,
    PipelineSummary,
    ReadinessAssessment,
    SiteDetail,
    SiteRecord,
    SiteSummary,
    ValidationSummary,
)
from .boundary import check_boundary
from .readiness import assess_readiness

_SITE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass
class SiteBundle:
    site_dir: Path
    record: SiteRecord | None = None
    boundary: Any = None
    cache: CacheManifest | None = None
    cache_summary: CacheSummary | None = None
    config: ConfigSummary | None = None
    pipeline: PipelineSummary | None = None
    readiness: ReadinessAssessment | None = None
    is_fixture: bool = False
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return self.record is not None and not self.problems

    def summary(self) -> SiteSummary | None:
        record = self.record
        readiness = self.readiness
        if record is None or readiness is None:
            return None
        boundary = self.boundary
        return SiteSummary(
            site_id=record.site_id,
            site_name=record.site_name,
            state=record.state,
            district=record.district,
            division=record.division,
            range=record.range,
            work_type=record.work_type,
            activity_type=record.activity_type,
            reported_work_year=record.reported_work_year,
            plantation_date=record.plantation_date,
            reported_area_ha=record.reported_area_ha,
            progress_status=record.progress_status,
            readiness_grade=readiness.grade,
            readiness_reasons=readiness.reasons,
            satellite_period=record.satellite_period,
            cache_date_range=self.cache_summary.date_range if self.cache_summary else None,
            cache_status=self.cache_summary.status if self.cache_summary else None,
            boundary_geometry=boundary.geometry if boundary else None,
            boundary_centroid=boundary.centroid_lonlat if boundary else None,
            boundary_area_ha=boundary.area_ha_projected if boundary else None,
            boundary_valid=boundary.geometry_valid if boundary else None,
            is_fixture=self.is_fixture,
        )

    def detail(self) -> SiteDetail | None:
        record = self.record
        readiness = self.readiness
        if record is None or readiness is None:
            return None
        return SiteDetail(
            site=record,
            readiness=readiness,
            boundary=self.boundary,
            cache=self.cache_summary,
            config=self.config,
            pipeline=self.pipeline,
            is_fixture=self.is_fixture,
            validation=ValidationSummary(
                valid=not self.problems,
                problems=list(self.problems),
                warnings=list(self.warnings),
            ),
        )


class SiteRegistry:
    """Filesystem registry rooted at ``GEOCAM_SITES_DIR``."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()

    def _safe_site_dir(self, site_id: str) -> Path | None:
        if not _SITE_ID_RE.fullmatch(site_id or ""):
            return None
        candidate = (self.root / site_id).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError:
            return None
        return candidate

    def site_ids(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(
            entry.name
            for entry in self.root.iterdir()
            if entry.is_dir() and (entry / "site.json").is_file()
        )

    def site_dir(self, site_id: str) -> Path | None:
        """Return the resolved site directory, or None when unsafe/missing."""
        return self._safe_site_dir(site_id)


    def load(self, site_id: str) -> SiteBundle | None:
        site_dir = self._safe_site_dir(site_id)
        if site_dir is None or not site_dir.is_dir():
            return None
        return self._load_dir(site_dir)

    def list(self) -> list[SiteSummary]:
        summaries: list[SiteSummary] = []
        for site_id in self.site_ids():
            bundle = self.load(site_id)
            if bundle is None or bundle.record is None:
                continue
            summary = bundle.summary()
            if summary is not None:
                summaries.append(summary)
        return summaries

    def _load_dir(self, site_dir: Path) -> SiteBundle:
        bundle = SiteBundle(site_dir=site_dir)
        bundle.is_fixture = (site_dir / ".geocam_fixture").is_file()

        site_path = site_dir / "site.json"
        if not site_path.is_file():
            bundle.problems.append("site.json is missing")
            return bundle
        try:
            payload = _read_json(site_path)
            record = SiteRecord.model_validate(payload)
        except ValidationError as exc:
            for error in exc.errors():
                location = ".".join(str(part) for part in error.get("loc", ()))
                bundle.problems.append(
                    "site.json schema error at %s: %s" % (location, error.get("msg"))
                )
            return bundle
        except Exception as exc:
            bundle.problems.append("site.json does not parse: %s" % exc)
            return bundle

        bundle.record = record
        if record.site_id != site_dir.name:
            bundle.warnings.append(
                "site_id %r differs from registry folder %r"
                % (record.site_id, site_dir.name)
            )

        boundary_result = check_boundary(
            site_dir,
            record.boundary_file,
            reported_area_ha=record.reported_area_ha,
        )
        bundle.boundary = boundary_result.summary
        bundle.problems.extend(boundary_result.problems)
        bundle.warnings.extend(boundary_result.warnings)

        cache_path = site_dir / "cache_manifest.json"
        if not cache_path.is_file():
            bundle.problems.append("cache_manifest.json is missing")
        else:
            try:
                cache = CacheManifest.model_validate(_read_json(cache_path))
                bundle.cache = cache
                if cache.site_id and cache.site_id != record.site_id:
                    bundle.warnings.append(
                        "cache manifest site_id %r differs from site record %r"
                        % (cache.site_id, record.site_id)
                    )
                if cache.date_range is None:
                    bundle.warnings.append("cache manifest has no date_range")
                bundle.cache_summary = CacheSummary(
                    manifest=cache,
                    date_range=cache.date_range,
                    status=cache.status,
                    scene_count=cache.scene_count,
                    valid_observation_count=cache.valid_observation_count,
                    prepared_utc=cache.prepared_utc,
                )
            except Exception as exc:
                bundle.problems.append("cache_manifest.json is invalid: %s" % exc)

        config_path = site_dir / "config.yaml"
        if not config_path.is_file():
            bundle.problems.append("config.yaml is missing")
        else:
            try:
                config_payload = yaml.safe_load(config_path.read_text(encoding="utf-8"))
                if not isinstance(config_payload, dict):
                    raise ValueError("config.yaml must contain a mapping")
                if config_payload.get("site_id") not in (None, record.site_id):
                    bundle.warnings.append(
                        "config.yaml site_id %r differs from site record %r"
                        % (config_payload.get("site_id"), record.site_id)
                    )
                bundle.config = ConfigSummary(
                    path="config.yaml",
                    sha256=_sha256_file(config_path),
                    plot_id=(
                        str(config_payload.get("plot_id"))
                        if config_payload.get("plot_id") is not None
                        else None
                    ),
                )
            except Exception as exc:
                bundle.problems.append("config.yaml is invalid: %s" % exc)

        # Pipeline readiness (separate from registry readiness).  A missing or
        # invalid pipeline block does not invalidate the site record.
        if config_path.is_file():
            try:
                pipeline_config = load_pipeline_config(config_path, site_dir)
            except Exception as exc:
                bundle.pipeline = PipelineSummary(
                    available=False,
                    blocked_reasons=["pipeline block is missing or invalid: %s" % exc],
                )
            else:
                pipeline_reasons: list[str] = []
                try:
                    pipeline_source = pipeline_config.resolve_source_dir(site_dir)
                except Exception as exc:
                    pipeline_source = None
                    pipeline_reasons.append(
                        "pipeline source could not be resolved: %s" % exc
                    )
                if pipeline_source is not None and not (pipeline_source / "cache").is_dir():
                    pipeline_reasons.append("prepared cache is missing")
                bundle.pipeline = PipelineSummary(
                    available=not pipeline_reasons,
                    source_dir=str(pipeline_config.source_dir),
                    plot_id=pipeline_config.plot_id,
                    expected_cache_key=pipeline_config.expected_cache_key,
                    steps=[
                        PipelineStepInfo(
                            stage=step.stage,
                            blueprint_stages=list(step.blueprint_stages),
                            markers=list(step.markers),
                            outputs=list(step.outputs),
                            warning_markers=list(step.warning_markers),
                        )
                        for step in pipeline_config.steps
                    ],
                    blocked_reasons=pipeline_reasons,
                )
        else:
            bundle.pipeline = PipelineSummary(
                available=False,
                blocked_reasons=["config.yaml is missing"],
            )

        bundle.readiness = assess_readiness(
            record,
            bundle.boundary,
            bundle.cache,
            config_present=bundle.config is not None,
        )
        if (
            bundle.readiness.reported_grade
            and bundle.readiness.reported_grade != bundle.readiness.grade
        ):
            bundle.warnings.append(
                "reported readiness grade %s differs from computed grade %s"
                % (bundle.readiness.reported_grade, bundle.readiness.grade)
            )
        return bundle


def default_sites_dir() -> Path:
    """Repository ``data/campa_sites`` unless ``GEOCAM_SITES_DIR`` is set."""

    import os

    configured = os.environ.get("GEOCAM_SITES_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path(__file__).resolve().parents[3] / "data" / "campa_sites").resolve()
