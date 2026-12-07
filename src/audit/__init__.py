"""GeoSpectra audit engine, Phase 1: data and geometry foundation."""

import os as _os
import sys as _sys
from pathlib import Path as _Path


def _prepare_native_environment() -> None:
    """Make direct ``python.exe`` invocations behave like an activated env.

    Without ``conda activate`` the env's ``Library/bin`` is missing from PATH,
    so Windows can load a mismatched BLAS/GDAL DLL.  GDAL also needs its data
    directory.  Both fixes are no-ops when the env is already activated.
    """
    library_bin = _Path(_sys.prefix) / "Library" / "bin"
    if library_bin.is_dir():
        current = _os.environ.get("PATH", "")
        parts = [part for part in current.split(_os.pathsep) if part]
        if str(library_bin) not in parts:
            _os.environ["PATH"] = _os.pathsep.join([str(library_bin)] + parts)
    if not _os.environ.get("GDAL_DATA"):
        gdal_data = _Path(_sys.prefix) / "Library" / "share" / "gdal"
        if gdal_data.is_dir():
            _os.environ["GDAL_DATA"] = str(gdal_data)


_prepare_native_environment()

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
