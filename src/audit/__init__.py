"""GeoSpectra audit engine, Phase 1: data and geometry foundation."""

from .schemas import (
    PHASE_MODES,
    SERIES_COLUMNS,
    SOURCE_STATUS,
    VERDICT_STATES,
)

__all__ = [
    "PHASE_MODES",
    "SERIES_COLUMNS",
    "SOURCE_STATUS",
    "VERDICT_STATES",
]

__version__ = "1.0.0-phase1"
