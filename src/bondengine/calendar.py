"""Business-day calendar and date-rolling rules."""

from __future__ import annotations

import calendar as _cal
import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass, field

from .models import BusinessDayConvention

_ONE_DAY = dt.timedelta(days=1)


_MONTH_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def days_in_month(year: int, month: int) -> int:
    if month == 2 and _cal.isleap(year):
        return 29
    return _MONTH_DAYS[month - 1]


def is_month_end(d: dt.date) -> bool:
    return d.day == days_in_month(d.year, d.month)


def add_months(anchor: dt.date, months: int, *, end_of_month: bool) -> dt.date:
    """Shift ``anchor`` by a signed number of months.

    Always computed from the *anchor*, never iteratively from the previous
    result, so day-of-month never drifts (31 Aug -> 28 Feb -> 31 Aug, not 28 Aug).
    With ``end_of_month`` and a month-end anchor, results are month-ends.
    """
    total = anchor.year * 12 + (anchor.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    if year < 1 or year > 9999:
        raise ValueError("date roll out of supported range")
    last = days_in_month(year, month)
    if end_of_month and is_month_end(anchor):
        return dt.date(year, month, last)
    return dt.date(year, month, min(anchor.day, last))


@dataclass(frozen=True, slots=True)
class HolidayCalendar:
    """Weekends plus an explicit holiday set. Immutable, so safe to share across workers."""

    name: str = "WEEKEND_ONLY"
    holidays: frozenset[dt.date] = field(default_factory=frozenset)
    weekend: frozenset[int] = frozenset({5, 6})  # Saturday, Sunday

    @classmethod
    def from_dates(cls, name: str, dates: Iterable[dt.date]) -> HolidayCalendar:
        return cls(name=name, holidays=frozenset(dates))

    def is_business_day(self, d: dt.date) -> bool:
        return d.weekday() not in self.weekend and d not in self.holidays

    def adjust(self, d: dt.date, convention: BusinessDayConvention) -> dt.date:
        if convention is BusinessDayConvention.UNADJUSTED or self.is_business_day(d):
            return d
        if convention is BusinessDayConvention.FOLLOWING:
            return self._roll(d, +1)
        if convention is BusinessDayConvention.PRECEDING:
            return self._roll(d, -1)
        # MODIFIED_FOLLOWING: following, unless that crosses into the next month.
        fwd = self._roll(d, +1)
        return fwd if fwd.month == d.month else self._roll(d, -1)

    def add_business_days(self, d: dt.date, n: int) -> dt.date:
        if n < 0:
            raise ValueError("n must be non-negative")
        out = d
        while n > 0:
            out += _ONE_DAY
            if self.is_business_day(out):
                n -= 1
        return out

    def _roll(self, d: dt.date, step: int) -> dt.date:
        out = d
        for _ in range(366):  # a calendar with a full year of holidays is a data error
            out += dt.timedelta(days=step)
            if self.is_business_day(out):
                return out
        raise ValueError(f"calendar {self.name!r} has no business day near {d}")
