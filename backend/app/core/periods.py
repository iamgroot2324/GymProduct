"""Membership period arithmetic (pure functions, no I/O).

Conventions
-----------
* A subscription covers whole days, ``start_date`` and ``end_date`` inclusive.
* ``end_date = add(start_date, duration) - 1 day``: a 1-month plan starting 15 Jan ends
  14 Feb, and the renewal starts 15 Feb.
* Month/year arithmetic clamps to the end of shorter months (31 Jan + 1 month = 28/29 Feb),
  the same rule PostgreSQL and dateutil use, so a period never spills into the month after.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from enum import StrEnum


class DurationUnit(StrEnum):
    DAYS = "days"
    WEEKS = "weeks"
    MONTHS = "months"
    YEARS = "years"


# Upper bounds keep plans sensible (10 years) and dates far from date.max.
MAX_DURATION: dict[DurationUnit, int] = {
    DurationUnit.DAYS: 3650,
    DurationUnit.WEEKS: 520,
    DurationUnit.MONTHS: 120,
    DurationUnit.YEARS: 10,
}


def add_months(start: date, months: int) -> date:
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def add_duration(start: date, value: int, unit: DurationUnit | str) -> date:
    """The date ``value`` ``unit``s after ``start`` (the next period's start date)."""
    if value < 1:
        raise ValueError("Duration must be at least 1.")
    match DurationUnit(unit):
        case DurationUnit.DAYS:
            return start + timedelta(days=value)
        case DurationUnit.WEEKS:
            return start + timedelta(weeks=value)
        case DurationUnit.MONTHS:
            return add_months(start, value)
        case DurationUnit.YEARS:
            return add_months(start, 12 * value)


def period_end(start: date, value: int, unit: DurationUnit | str) -> date:
    """Last day (inclusive) of a period of ``value`` ``unit``s beginning on ``start``."""
    return add_duration(start, value, unit) - timedelta(days=1)
