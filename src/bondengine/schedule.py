"""Coupon schedule generation (backward from maturity, front stubs, EOM rule)."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache

from .calendar import HolidayCalendar, add_months
from .daycount import year_fraction_raw
from .models import Bond, DayCount
from .numeric import HUNDRED, ONE, in_engine_context


@dataclass(frozen=True, slots=True)
class CouponPeriod:
    accrual_start: dt.date
    accrual_end: dt.date
    payment_date: dt.date
    #: Regular reference periods covering this accrual period (len > 1 => long stub).
    notional: tuple[tuple[dt.date, dt.date], ...]
    #: Length of the period measured in regular coupon periods (1 for regular periods).
    length_in_periods: Decimal
    #: Coupon paid at the end of the period, per 100 face.
    coupon: Decimal
    is_stub: bool


def _roll_dates(bond: Bond) -> list[dt.date]:
    """Unadjusted roll dates generated backward from maturity, anchored on maturity."""
    step = bond.frequency.months
    floor = bond.first_coupon_date or bond.issue_date
    dates = [bond.maturity_date]
    k = 1
    while True:
        d = add_months(bond.maturity_date, -k * step, end_of_month=bond.end_of_month)
        if d <= floor:
            if bond.first_coupon_date is not None and d != bond.first_coupon_date:
                raise ValueError(f"first_coupon_date is not on the maturity roll cycle (nearest roll date {d})")
            # Keep the notional date that starts on/before the floor for stub sizing.
            dates.append(d)
            break
        dates.append(d)
        k += 1
    dates.reverse()
    return dates


def _notional_before(bond: Bond, end: dt.date, start: dt.date) -> tuple[tuple[dt.date, dt.date], ...]:
    """Regular notional periods, on the maturity cycle, that cover [start, end]."""
    step = bond.frequency.months
    # Months between end and maturity are a multiple of step by construction.
    months_back = (bond.maturity_date.year - end.year) * 12 + (bond.maturity_date.month - end.month)
    k = round(months_back / step)
    out: list[tuple[dt.date, dt.date]] = []
    ne = end
    while ne > start:
        k += 1
        ns = add_months(bond.maturity_date, -k * step, end_of_month=bond.end_of_month)
        out.append((ns, ne))
        ne = ns
    out.reverse()
    return tuple(out)


@in_engine_context
def build_schedule(bond: Bond, calendar: HolidayCalendar) -> tuple[CouponPeriod, ...]:
    """Full coupon schedule from issue to maturity, per 100 face."""
    return _build_schedule_cached(bond, calendar)


@lru_cache(maxsize=65_536)
def _build_schedule_cached(bond: Bond, calendar: HolidayCalendar) -> tuple[CouponPeriod, ...]:
    rolls = _roll_dates(bond)
    # rolls[0] is the first date <= floor; replace it with the true accrual start.
    if bond.first_coupon_date is None:
        boundaries = [bond.issue_date, *rolls[1:]]
    else:
        boundaries = [bond.issue_date, *rolls]
        if boundaries[1] == boundaries[0]:  # pragma: no cover - guarded by validator
            boundaries.pop(0)
    rate = bond.coupon_rate
    f = int(bond.frequency)
    dc = bond.day_count
    regular_icma_coupon = HUNDRED * rate / f
    periods: list[CouponPeriod] = []
    for i, (start, end) in enumerate(zip(boundaries[:-1], boundaries[1:], strict=True)):
        if i == 0:
            notional = _notional_before(bond, end, start)
            regular = len(notional) == 1 and notional[0][0] == start
        else:  # every later boundary is a roll date, so the period is its own notional period
            notional = ((start, end),)
            regular = True
        if regular:
            length = ONE
        else:
            length = year_fraction_raw(DayCount.ACT_ACT_ICMA, start, end, frequency=f, notional=notional) * f
        if regular and dc is DayCount.ACT_ACT_ICMA:
            coupon = regular_icma_coupon
        else:
            coupon = HUNDRED * rate * year_fraction_raw(dc, start, end, frequency=f, notional=notional)
        periods.append(
            CouponPeriod(
                accrual_start=start,
                accrual_end=end,
                payment_date=calendar.adjust(end, bond.business_day_convention),
                notional=notional,
                length_in_periods=length,
                coupon=coupon,
                is_stub=not regular,
            )
        )
    return tuple(periods)
