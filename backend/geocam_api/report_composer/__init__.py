"""GeoCAM report composer (Phase 4).

Composes the GeoCAM Monitoring Assessment and the consolidated multi-site
report from a run's own artifacts.  Presentation only: no scientific
computation.
"""

from .compose import build_context, compose_assessment
from .consolidated import compose_consolidated
from .render import chromium_available, html_to_pdf

__all__ = [
    "build_context",
    "chromium_available",
    "compose_assessment",
    "compose_consolidated",
    "html_to_pdf",
]
