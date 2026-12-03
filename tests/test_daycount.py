"""Day-count golden values (ISDA 2006 / ICMA examples) and algebraic properties."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from bondengine.daycount import year_fraction
from bondengine.models import DayCount

D = dt.date


def test_act_act_isda_split_across_leap_year() -> None:
    got = year_fraction(DayCount.ACT_ACT_ISDA, D(2003, 11, 1), D(2004, 5, 1))
    assert abs(got - (Decimal(61) / 365 + Decimal(121) / 366)) < Decimal("1e-45")


def test_act_act_icma_regular_semiannual_period_is_exactly_half() -> None:
    got = year_fraction(
        DayCount.ACT_ACT_ICMA, D(2003, 11, 1), D(2004, 5, 1), frequency=2, notional=[(D(2003, 11, 1), D(2004, 5, 1))]
    )
    assert got == Decimal("0.5")


def test_act_act_icma_short_stub_uses_notional_period() -> None:
    # ICMA example: short first period 1999-02-01 -> 1999-07-01, annual, notional 1998-07-01 -> 1999-07-01.
    got = year_fraction(
        DayCount.ACT_ACT_ICMA, D(1999, 2, 1), D(1999, 7, 1), frequency=1, notional=[(D(1998, 7, 1), D(1999, 7, 1))]
    )
    assert abs(got - Decimal(150) / Decimal(365)) < Decimal("1e-45")


@pytest.mark.parametrize(
    ("convention", "start", "end", "days360"),
    [
        (DayCount.THIRTY_360_BOND, D(2007, 1, 31), D(2007, 2, 28), 28),
        (DayCount.THIRTY_360_BOND, D(2007, 1, 30), D(2007, 3, 31), 60),
        (DayCount.THIRTY_360_BOND, D(2007, 2, 28), D(2007, 3, 31), 33),
        (DayCount.THIRTY_E_360, D(2007, 2, 28), D(2007, 3, 31), 32),
        (DayCount.THIRTY_E_360, D(2007, 1, 31), D(2007, 3, 31), 60),
        (DayCount.THIRTY_360_BOND, D(2006, 8, 31), D(2007, 2, 28), 178),
    ],
)
def test_thirty_360_variants(convention: DayCount, start: dt.date, end: dt.date, days360: int) -> None:
    assert year_fraction(convention, start, end) == Decimal(days360) / Decimal(360)


def test_actual_conventions() -> None:
    assert year_fraction(DayCount.ACT_360, D(2026, 1, 1), D(2026, 7, 1)) == Decimal(181) / Decimal(360)
    assert year_fraction(DayCount.ACT_365F, D(2024, 1, 1), D(2025, 1, 1)) == Decimal(366) / Decimal(365)


def test_guards() -> None:
    assert year_fraction(DayCount.ACT_360, D(2026, 1, 1), D(2026, 1, 1)) == 0
    with pytest.raises(ValueError):
        year_fraction(DayCount.ACT_360, D(2026, 1, 2), D(2026, 1, 1))
    with pytest.raises(ValueError):
        year_fraction(DayCount.ACT_ACT_ICMA, D(2026, 1, 1), D(2026, 2, 1), frequency=2)


_dates = st.dates(min_value=D(1990, 1, 1), max_value=D(2090, 12, 31))


@given(_dates, _dates, _dates, st.sampled_from([DayCount.ACT_360, DayCount.ACT_365F, DayCount.ACT_ACT_ISDA]))
def test_actual_day_counts_are_additive(a: dt.date, b: dt.date, c: dt.date, dc: DayCount) -> None:
    a, b, c = sorted((a, b, c))
    total = year_fraction(dc, a, c)
    parts = year_fraction(dc, a, b) + year_fraction(dc, b, c)
    assert abs(total - parts) < Decimal("1e-40")


@given(_dates, _dates, st.sampled_from(list(DayCount)))
def test_year_fraction_non_negative_and_bounded(a: dt.date, b: dt.date, dc: DayCount) -> None:
    a, b = sorted((a, b))
    notional = [(a, b)] if b > a else []
    yf = year_fraction(dc, a, b, frequency=2, notional=notional)
    if dc is DayCount.ACT_ACT_ICMA:
        assert yf == (Decimal("0.5") if b > a else 0)  # one full notional period = 1/f
    else:
        assert yf >= 0
        assert yf <= Decimal((b - a).days) / Decimal(360) + Decimal("0.02")
