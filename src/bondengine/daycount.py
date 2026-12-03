"""Day-count fractions (ISDA 2006 §4.16, ICMA Rule 251). Exact Decimal results."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from decimal import Decimal

from .models import DayCount
from .numeric import ZERO, in_engine_context

NotionalPeriods = Sequence[tuple[dt.date, dt.date]]


def _days_30_360(start: dt.date, end: dt.date, *, european: bool) -> int:
    d1, d2 = start.day, end.day
    if european:
        d1 = min(d1, 30)
        d2 = min(d2, 30)
    else:  # 30/360 Bond Basis (ISDA 4.16(f))
        d1 = min(d1, 30)
        if d2 == 31 and d1 == 30:
            d2 = 30
    return 360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)


def _act_act_isda(start: dt.date, end: dt.date) -> Decimal:
    total = ZERO
    cursor = start
    while cursor < end:
        year_end = dt.date(cursor.year + 1, 1, 1)
        seg_end = min(year_end, end)
        basis = 366 if _is_leap(cursor.year) else 365
        total += Decimal((seg_end - cursor).days) / Decimal(basis)
        cursor = seg_end
    return total


def _is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _icma(start: dt.date, end: dt.date, frequency: int, notional: NotionalPeriods) -> Decimal:
    """Sum of overlap/(f * notional period length) across the notional periods."""
    if not notional:
        raise ValueError("ACT/ACT-ICMA requires the notional reference period(s)")
    total = ZERO
    f = Decimal(frequency)
    for ns, ne in notional:
        lo, hi = max(start, ns), min(end, ne)
        if hi > lo:
            total += Decimal((hi - lo).days) / (f * Decimal((ne - ns).days))
    return total


def year_fraction_raw(
    convention: DayCount,
    start: dt.date,
    end: dt.date,
    *,
    frequency: int = 1,
    notional: NotionalPeriods = (),
) -> Decimal:
    """Year fraction from ``start`` to ``end`` (``end >= start``)."""
    if end < start:
        raise ValueError(f"end {end} precedes start {start}")
    if end == start:
        return ZERO
    days = (end - start).days
    if convention is DayCount.ACT_360:
        return Decimal(days) / Decimal(360)
    if convention is DayCount.ACT_365F:
        return Decimal(days) / Decimal(365)
    if convention is DayCount.ACT_ACT_ISDA:
        return _act_act_isda(start, end)
    if convention is DayCount.ACT_ACT_ICMA:
        return _icma(start, end, frequency, notional)
    if convention is DayCount.THIRTY_360_BOND:
        return Decimal(_days_30_360(start, end, european=False)) / Decimal(360)
    if convention is DayCount.THIRTY_E_360:
        return Decimal(_days_30_360(start, end, european=True)) / Decimal(360)
    raise ValueError(f"unsupported day count {convention}")  # pragma: no cover


#: Public entry point; ``year_fraction_raw`` skips the context switch for callers
#: that are already running inside the engine context (hot loops).
year_fraction = in_engine_context(year_fraction_raw)
