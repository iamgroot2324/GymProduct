from __future__ import annotations

from datetime import date

import pytest

from app.core.periods import DurationUnit, add_months, period_end


@pytest.mark.parametrize(
    ("start", "value", "unit", "end"),
    [
        (date(2026, 1, 15), 1, "months", date(2026, 2, 14)),
        (date(2026, 1, 1), 1, "months", date(2026, 1, 31)),
        (date(2026, 1, 31), 1, "months", date(2026, 2, 27)),  # clamps to 28 Feb, minus a day
        (date(2028, 1, 31), 1, "months", date(2028, 2, 28)),  # leap year: 29 Feb - 1
        (date(2026, 1, 1), 3, "months", date(2026, 3, 31)),  # quarterly
        (date(2026, 1, 1), 6, "months", date(2026, 6, 30)),  # half-yearly
        (date(2026, 11, 27), 1, "years", date(2027, 11, 26)),  # yearly
        (date(2028, 2, 29), 1, "years", date(2029, 2, 27)),  # 29 Feb + 1y clamps to 28 Feb
        (date(2026, 12, 31), 2, "months", date(2027, 2, 27)),  # crosses the year
        (date(2026, 1, 1), 1, "days", date(2026, 1, 1)),
        (date(2026, 1, 1), 30, "days", date(2026, 1, 30)),
        (date(2026, 1, 1), 2, "weeks", date(2026, 1, 14)),
    ],
)
def test_period_end(start: date, value: int, unit: str, end: date) -> None:
    assert period_end(start, value, unit) == end


def test_consecutive_periods_never_gap_or_overlap() -> None:
    start = date(2026, 1, 31)
    for _ in range(24):
        end = period_end(start, 1, DurationUnit.MONTHS)
        assert end >= start
        start = date.fromordinal(end.toordinal() + 1)
    assert start.year == 2028


def test_add_months_clamps_and_rejects_zero_duration() -> None:
    assert add_months(date(2026, 3, 31), -1) == date(2026, 2, 28)
    with pytest.raises(ValueError, match="at least 1"):
        period_end(date(2026, 1, 1), 0, "days")
