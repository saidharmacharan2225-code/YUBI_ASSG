from __future__ import annotations

import datetime as dt

import pytest
from hypothesis import given
from hypothesis import strategies as st

from bondengine.calendar import HolidayCalendar, add_months, is_month_end
from bondengine.models import BusinessDayConvention as BDC

D = dt.date


def test_add_months_anchored_no_day_drift() -> None:
    anchor = D(2023, 8, 31)
    assert add_months(anchor, -6, end_of_month=False) == D(2023, 2, 28)
    # Rolling from the anchor (not the previous result) returns to the 31st.
    assert add_months(anchor, -12, end_of_month=False) == D(2022, 8, 31)
    assert add_months(D(2023, 8, 30), -6, end_of_month=True) == D(2023, 2, 28)


def test_end_of_month_rule() -> None:
    assert add_months(D(2023, 2, 28), 6, end_of_month=True) == D(2023, 8, 31)
    assert add_months(D(2023, 2, 28), 6, end_of_month=False) == D(2023, 8, 28)
    assert add_months(D(2024, 2, 29), 12, end_of_month=True) == D(2025, 2, 28)


@given(st.dates(min_value=D(1950, 1, 1), max_value=D(2150, 12, 31)), st.integers(-600, 600), st.booleans())
def test_add_months_properties(anchor: dt.date, months: int, eom: bool) -> None:
    out = add_months(anchor, months, end_of_month=eom)
    assert (out.year * 12 + out.month) - (anchor.year * 12 + anchor.month) == months
    if eom and is_month_end(anchor):
        assert is_month_end(out)
    else:
        assert out.day == anchor.day or is_month_end(out)


def test_business_day_conventions() -> None:
    cal = HolidayCalendar.from_dates("T", [D(2026, 12, 25)])
    sat = D(2026, 1, 31)  # Saturday at month end
    assert cal.adjust(sat, BDC.FOLLOWING) == D(2026, 2, 2)
    assert cal.adjust(sat, BDC.MODIFIED_FOLLOWING) == D(2026, 1, 30)
    assert cal.adjust(sat, BDC.PRECEDING) == D(2026, 1, 30)
    assert cal.adjust(sat, BDC.UNADJUSTED) == sat
    assert cal.adjust(D(2026, 12, 25), BDC.FOLLOWING) == D(2026, 12, 28)
    assert cal.add_business_days(D(2026, 12, 24), 1) == D(2026, 12, 28)
    assert cal.add_business_days(D(2026, 12, 24), 0) == D(2026, 12, 24)
    with pytest.raises(ValueError):
        cal.add_business_days(D(2026, 12, 24), -1)


def test_calendar_without_business_days_fails_loudly() -> None:
    cal = HolidayCalendar(name="NEVER", weekend=frozenset(range(7)))
    with pytest.raises(ValueError):
        cal.adjust(D(2026, 1, 1), BDC.FOLLOWING)
