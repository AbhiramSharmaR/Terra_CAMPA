"""Shared utility functions for the CAMPA audit engine.

Centralises helpers that were previously copy-pasted into multiple modules:

- ``utc_timestamp``  — ISO 8601 UTC timestamp for manifests and logs.
- ``relative_path``  — forward-slash path relative to a base directory.
- ``optional_relative_path``  — None-safe variant of ``relative_path``.
- ``as_optional_float``  — safe float conversion, returns None on failure or
  non-finite result.
- ``as_optional_int``  — safe int conversion, returns None on failure.

All helpers are deliberately dependency-free (stdlib only) so they can be
imported anywhere in the package without circular-import risk.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_timestamp() -> str:
    """Return an ISO 8601 UTC timestamp for manifests and audit logs.

    Format: ``YYYY-MM-DDTHH:MM:SSZ`` (no microseconds, explicit Z suffix).

    Previously duplicated as ``_utc_now()`` in acquisition.py,
    build_series.py, schemas.py, provenance.py, report/make_report.py,
    report/summary.py, portfolio.py, and demo_set.py.
    """
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def relative_path(path: str | Path, base: Path) -> str:
    """Return *path* as a forward-slash string relative to *base*.

    Falls back to the absolute string representation when *path* is not
    inside *base* (e.g. a temp file on a different drive on Windows).

    Previously duplicated as ``_relative()`` in build_series.py and
    provenance.py with identical bodies.
    """
    try:
        return str(Path(path).relative_to(base)).replace("\\", "/")
    except ValueError:
        return str(Path(path)).replace("\\", "/")


def optional_relative_path(path: str | Path | None, base: Path) -> str | None:
    """None-safe variant of :func:`relative_path`.

    Returns ``None`` when *path* is ``None`` or empty.  Resolves both paths
    before computing the relative form so symlinks don't cause spurious
    failures.

    Previously duplicated as ``_relative()`` in portfolio.py and demo_set.py
    with an extra None-guard and ``Path.resolve()`` call.
    """
    if not path:
        return None
    try:
        return Path(path).resolve().relative_to(base.resolve()).as_posix()
    except (ValueError, OSError):
        return Path(path).as_posix()


def as_optional_float(value: Any) -> float | None:
    """Convert *value* to float, returning ``None`` on failure or non-finite.

    Scattered across verdict.py, inference.py, persistence.py, and
    build_series.py as private ``_optional_float`` / ``_as_float`` helpers
    with slightly different names but identical logic.
    """
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def as_optional_int(value: Any) -> int | None:
    """Convert *value* to int, returning ``None`` on failure.

    Previously defined inline in multiple places as a one-liner try/except.
    """
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


__all__ = [
    "as_optional_float",
    "as_optional_int",
    "optional_relative_path",
    "relative_path",
    "utc_timestamp",
]
