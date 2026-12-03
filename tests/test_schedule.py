from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from hypothesis import given

from bondengine.calendar import HolidayCalendar
from bondengine.models import DayCount, Frequency
from bondengine.schedule import build_schedule

from .helpers import bonds_with_settlement, make_bond

D = dt.date
CAL = HolidayCalendar()


def test_regular_semiannual_schedule() -> None:
    sched = build_schedule(make_bond(), CAL)
    assert len(sched) == 20
    assert sched[0].accrual_start == D(2024, 1, 15)
    assert sched[-1].accrual_end == D(2034, 1, 15)
    assert all(not p.is_stub and p.length_in_periods == 1 for p in sched)
    assert all(p.coupon == Decimal("3.5") for p in sched)


def test_short_front_stub_is_inferred() -> None:
    bond = make_bond(issue_date=D(2024, 3, 1), day_count=DayCount.ACT_ACT_ICMA)
    sched = build_schedule(bond, CAL)
    first = sched[0]
    assert first.is_stub and first.accrual_end == D(2024, 7, 15)
    assert Decimal(0) < first.length_in_periods < 1
    # ICMA stub coupon = full coupon * fraction of the notional period.
    expected = (
        Decimal("3.5")
        * Decimal((D(2024, 7, 15) - D(2024, 3, 1)).days)
        / Decimal((D(2024, 7, 15) - D(2024, 1, 15)).days)
    )
    assert abs(first.coupon - expected) < Decimal("1e-40")


def test_long_front_stub_with_first_coupon_date() -> None:
    bond = make_bond(
        issue_date=D(2025, 1, 10),
        first_coupon_date=D(2025, 9, 30),
        maturity_date=D(2028, 3, 31),
        frequency=Frequency.QUARTERLY,
        day_count=DayCount.ACT_ACT_ICMA,
        end_of_month=True,
        coupon_rate="0.094",
    )
    sched = build_schedule(bond, CAL)
    first = sched[0]
    assert first.is_stub and len(first.notional) == 3
    assert Decimal(2) < first.length_in_periods < Decimal(3)
    assert [p.accrual_end for p in sched[1:4]] == [D(2025, 12, 31), D(2026, 3, 31), D(2026, 6, 30)]


def test_misaligned_first_coupon_rejected() -> None:
    bond = make_bond(first_coupon_date=D(2024, 6, 1))
    with pytest.raises(ValueError, match="roll cycle"):
        build_schedule(bond, CAL)


def test_end_of_month_february_maturity() -> None:
    bond = make_bond(
        issue_date=D(2021, 2, 28), maturity_date=D(2031, 2, 28), end_of_month=True, day_count=DayCount.ACT_ACT_ICMA
    )
    ends = {p.accrual_end for p in build_schedule(bond, CAL)}
    assert D(2024, 2, 29) in ends and D(2024, 8, 31) in ends and D(2023, 8, 31) in ends


def test_payment_dates_follow_business_day_convention() -> None:
    from bondengine.models import BusinessDayConvention as BDC

    bond = make_bond(
        issue_date=D(2025, 1, 31),
        maturity_date=D(2027, 1, 31),
        end_of_month=True,
        business_day_convention=BDC.MODIFIED_FOLLOWING,
    )
    for p in build_schedule(bond, CAL):
        assert CAL.is_business_day(p.payment_date)
        assert p.payment_date.month == p.accrual_end.month  # modified following never crosses months


@given(bonds_with_settlement())
def test_schedule_invariants(case: tuple) -> None:
    bond, _ = case
    sched = build_schedule(bond, CAL)
    assert sched[0].accrual_start == bond.issue_date
    assert sched[-1].accrual_end == bond.maturity_date
    for a, b in zip(sched, sched[1:], strict=False):
        assert a.accrual_end == b.accrual_start  # contiguous, no gaps or overlaps
        assert a.accrual_start < a.accrual_end
    assert all(not p.is_stub for p in sched[1:])  # only the first period may be a stub
    assert all(p.coupon >= 0 for p in sched)
