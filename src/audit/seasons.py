"""Pure seasonal-window logic for the audit engine.

All functions are deliberately date-only and dependency-light. The same
seasonal window is used for every year; year-wrapping windows are rejected by
``AuditConfig`` and are also rejected here so the functions are safe when
called directly.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Mapping

from .schemas import PHASE_MODES


class SeasonError(ValueError):
    """Invalid seasonal-window request."""


def _as_date(value: Any, name: str) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise SeasonError("%s must be a real ISO date YYYY-MM-DD." % name) from exc
    raise SeasonError("%s must be a date or ISO date string." % name)


def _window_md(seasonal_window: Mapping[str, Any]) -> tuple[int, int, int, int]:
    if not isinstance(seasonal_window, Mapping):
        raise SeasonError("seasonal_window must be a mapping with start_md and end_md.")
    try:
        start_md = str(seasonal_window["start_md"])
        end_md = str(seasonal_window["end_md"])
        start_month, start_day = (int(part) for part in start_md.split("-"))
        end_month, end_day = (int(part) for part in end_md.split("-"))
    except (KeyError, TypeError, ValueError) as exc:
        raise SeasonError(
            "seasonal_window needs start_md and end_md in MM-DD form."
        ) from exc
    try:
        date(2000, start_month, start_day)
        date(2000, end_month, end_day)
    except ValueError as exc:
        raise SeasonError("seasonal_window contains an invalid month/day.") from exc
    if (start_month, start_day) > (end_month, end_day):
        raise SeasonError(
            "seasonal_window.start_md must be <= end_md; year-wrapping "
            "windows are not supported in Phase 1."
        )
    return start_month, start_day, end_month, end_day


def _window_for_year(year: int, seasonal_window: Mapping[str, Any]) -> tuple[date, date]:
    sm, sd, em, ed = _window_md(seasonal_window)
    start = date(int(year), sm, sd)
    end = date(int(year), em, ed)
    return start, end


def baseline_seasons(
    plantation_start: date | str,
    baseline_years: int,
    seasonal_window: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Return the most recent seasonal windows ending before planting.

    A window that overlaps the plantation date is not a baseline. Results are
    in chronological order (oldest first). The worked example in the Phase 1
    contract is reproduced by the tests.
    """
    start_date = _as_date(plantation_start, "plantation_start")
    try:
        years = int(baseline_years)
    except (TypeError, ValueError) as exc:
        raise SeasonError("baseline_years must be a positive integer.") from exc
    if years <= 0:
        raise SeasonError("baseline_years must be a positive integer.")
    _window_md(seasonal_window)

    selected: list[dict[str, Any]] = []
    year = start_date.year
    # A finite lower bound prevents an accidental infinite loop on absurd
    # dates. One extra year is enough because windows never wrap.
    while year >= 1900 and len(selected) < years:
        season_start, season_end = _window_for_year(year, seasonal_window)
        if season_end < start_date:
            selected.append(
                {
                    "year": int(year),
                    "start": season_start.isoformat(),
                    "end": season_end.isoformat(),
                }
            )
        year -= 1
    if len(selected) < years:
        raise SeasonError(
            "Could not find %d baseline season(s) ending before %s."
            % (years, start_date.isoformat())
        )
    selected.sort(key=lambda item: item["year"])
    return selected


def trajectory_phase(years_since_planting: float, canopy_closure_year: float) -> str:
    """Return ``greening_trajectory`` or ``canopy_closure`` at the threshold."""
    try:
        age = float(years_since_planting)
        threshold = float(canopy_closure_year)
    except (TypeError, ValueError) as exc:
        raise SeasonError("years_since_planting and canopy_closure_year must be numeric.") from exc
    if age < 0:
        raise SeasonError("years_since_planting must be >= 0.")
    if threshold <= 0:
        raise SeasonError("canopy_closure_year must be > 0.")
    return PHASE_MODES[1] if age >= threshold else PHASE_MODES[0]


def audit_seasons(
    plantation_start: date | str,
    audit_end: date | str,
    seasonal_window: Mapping[str, Any],
    canopy_closure_year: float,
) -> list[dict[str, Any]]:
    """Return every seasonal window that overlaps or follows planting.

    The final season is included and marked ``complete: false`` when its end
    lies after ``audit_end``. A season that ended before planting is excluded.
    """
    start_date = _as_date(plantation_start, "plantation_start")
    end_date = _as_date(audit_end, "audit_end")
    if start_date >= end_date:
        raise SeasonError("plantation_start must be before audit_end.")
    _window_md(seasonal_window)

    seasons: list[dict[str, Any]] = []
    for year in range(start_date.year, end_date.year + 1):
        season_start, season_end = _window_for_year(year, seasonal_window)
        if season_end <= start_date:
            continue
        if season_start > end_date:
            continue
        midpoint = season_start + (season_end - season_start) / 2
        years_since = (midpoint - start_date).days / 365.25
        seasons.append(
            {
                "year": int(year),
                "start": season_start.isoformat(),
                "end": season_end.isoformat(),
                "complete": bool(season_end <= end_date),
                "years_since_planting": round(float(years_since), 6),
                "phase_mode": trajectory_phase(years_since, canopy_closure_year),
            }
        )
    return seasons


def acquisition_window(
    plantation_start: date | str,
    audit_end: date | str,
    baseline_years: int,
    seasonal_window: Mapping[str, Any],
) -> tuple[date, date]:
    """Return the inclusive imagery window: Jan 1 of first baseline year .. audit_end."""
    baselines = baseline_seasons(plantation_start, baseline_years, seasonal_window)
    end_date = _as_date(audit_end, "audit_end")
    start_date = date(int(baselines[0]["year"]), 1, 1)
    if start_date >= end_date:
        raise SeasonError(
            "Acquisition window start %s is not before audit_end %s."
            % (start_date.isoformat(), end_date.isoformat())
        )
    return start_date, end_date


def warn_if_before_s2_reliable(window_start: date | str, cfg: Any) -> list[str]:
    """Return a warning when the requested window predates reliable S2 data."""
    start_date = _as_date(window_start, "window_start")
    earliest_text = getattr(cfg, "s2_earliest_reliable_date", "2018-01-01")
    earliest = _as_date(earliest_text, "s2_earliest_reliable_date")
    if start_date < earliest:
        return [
            "Acquisition window starts %s, before the configured reliable "
            "Sentinel-2 date %s; early scenes may be sparse or absent."
            % (start_date.isoformat(), earliest.isoformat())
        ]
    return []


# Kept for callers that want the contract wording without importing timedelta.
ONE_YEAR = timedelta(days=365)
