"""Property-based invariants over randomly generated term sheets (Hypothesis).

These are the system's non-negotiable guarantees, checked across every day-count,
frequency, business-day rule, stub shape, ex-coupon setting and yield regime.
"""

from __future__ import annotations

from decimal import Decimal

from hypothesis import assume, given

from bondengine.calendar import HolidayCalendar
from bondengine.pricing import (
    analytics_at_yield,
    cashflow_profile,
    dirty_price_from_yield,
    risk_measures,
    yield_from_dirty_price,
)
from bondengine.schedule import build_schedule

from .helpers import bonds_with_settlement, yields

CAL = HolidayCalendar()


@given(bonds_with_settlement(), yields)
def test_yield_price_round_trip(case: tuple, y: Decimal) -> None:
    bond, settle = case
    p = cashflow_profile(bond, settle, CAL)
    price = dirty_price_from_yield(p, y)
    solved, iterations = yield_from_dirty_price(p, price)
    assert abs(solved - y) < Decimal("1e-20")
    assert iterations <= 60


@given(bonds_with_settlement(), yields, yields)
def test_price_strictly_decreasing_in_yield(case: tuple, y1: Decimal, y2: Decimal) -> None:
    assume(y1 != y2)
    bond, settle = case
    p = cashflow_profile(bond, settle, CAL)
    lo, hi = sorted((y1, y2))
    assert dirty_price_from_yield(p, lo) > dirty_price_from_yield(p, hi)


@given(bonds_with_settlement(), yields)
def test_price_convex_in_yield(case: tuple, y: Decimal) -> None:
    bond, settle = case
    p = cashflow_profile(bond, settle, CAL)
    h = Decimal("0.001")
    mid = dirty_price_from_yield(p, y)
    up, down = dirty_price_from_yield(p, y + h), dirty_price_from_yield(p, y - h)
    assert up + down - 2 * mid > 0


@given(bonds_with_settlement(), yields)
def test_analytic_derivatives_match_finite_differences(case: tuple, y: Decimal) -> None:
    bond, settle = case
    p = cashflow_profile(bond, settle, CAL)
    a = analytics_at_yield(p, y)
    h = Decimal("1e-12")
    up, down = dirty_price_from_yield(p, y + h), dirty_price_from_yield(p, y - h)
    fd1 = (up - down) / (2 * h)
    fd2 = (up + down - 2 * a.dirty_price) / (h * h)
    assert abs(fd1 - a.first_derivative) <= Decimal("1e-15") * (1 + abs(a.first_derivative))
    assert abs(fd2 - a.second_derivative) <= Decimal("1e-6") * (1 + abs(a.second_derivative))


@given(bonds_with_settlement(), yields)
def test_risk_measure_bounds(case: tuple, y: Decimal) -> None:
    bond, settle = case
    p = cashflow_profile(bond, settle, CAL)
    r = risk_measures(p, y)
    years_to_last_flow = p.times[-1] / p.frequency
    assert 0 < r["macaulay_duration"] <= years_to_last_flow + Decimal("1e-30")
    assert r["modified_duration"] > 0 and r["convexity"] > 0 and r["dv01"] > 0
    # Elasticity has the opposite sign to the yield (price falls as yield rises).
    assert r["price_yield_elasticity"] * y <= 0


@given(bonds_with_settlement())
def test_accrued_interest_bounds(case: tuple) -> None:
    bond, settle = case
    p = cashflow_profile(bond, settle, CAL)
    current = next(c for c in build_schedule(bond, CAL) if c.accrual_end > settle)
    # Accrued is a fraction of the coupon of the period containing settlement:
    # in [0, coupon) cum-coupon, and in (-coupon, 0] when trading ex-coupon.
    if p.ex_coupon:
        assert -current.coupon <= p.accrued <= 0
    else:
        assert 0 <= p.accrued <= current.coupon
        assert settle != current.accrual_start or p.accrued == 0
    assert all(a >= 0 for a in p.amounts) and p.amounts[-1] >= bond.redemption
    assert list(p.times) == sorted(p.times) and p.times[0] >= 0
