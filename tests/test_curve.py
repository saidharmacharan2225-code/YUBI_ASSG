from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from bondengine.calendar import HolidayCalendar
from bondengine.curve import ZeroCurve, dirty_price_from_curve, z_spread
from bondengine.pricing import cashflow_profile

from .helpers import make_bond

D = dt.date
CAL = HolidayCalendar()
CURVE = ZeroCurve.from_points(D(2026, 3, 1), [("0.5", "0.055"), ("2", "0.06"), ("10", "0.068"), ("30", "0.07")])


def test_interpolation_and_flat_extrapolation() -> None:
    assert CURVE.zero_rate(Decimal("0.1")) == Decimal("0.055")
    assert CURVE.zero_rate(Decimal(50)) == Decimal("0.07")
    assert CURVE.zero_rate(Decimal(6)) == Decimal("0.064")
    assert CURVE.discount(Decimal(0)) == 1


@given(st.integers(min_value=-300, max_value=800))
def test_z_spread_recovers_the_spread_used_to_price(spread_bp: int) -> None:
    p = cashflow_profile(make_bond(), D(2026, 3, 3), CAL)
    s = Decimal(spread_bp) / Decimal(10000)
    price = dirty_price_from_curve(p, CURVE, s)
    assert abs(z_spread(p, CURVE, price) - s) < Decimal("1e-20")


def test_curve_validation() -> None:
    with pytest.raises(ValueError):
        ZeroCurve.from_points(D(2026, 1, 1), [])
    with pytest.raises(ValueError):
        ZeroCurve.from_points(D(2026, 1, 1), [("1", "0.05"), ("1", "0.06")])
    with pytest.raises(ValueError):
        ZeroCurve.from_points(D(2026, 1, 1), [("0", "0.05")])
    with pytest.raises(ValueError):
        ZeroCurve.from_points(D(2026, 1, 1), [("1", "5")])


def test_flat_curve_matches_closed_form() -> None:
    """On a flat curve each flow is discounted by exp(-r * (T_pay - T_settle)), ACT/365F."""
    rate = Decimal("0.065")
    flat = ZeroCurve.from_points(D(2026, 3, 1), [("1", rate)])
    p = cashflow_profile(make_bond(), D(2026, 3, 3), CAL)
    expected = sum(
        a * (-rate * Decimal((pay - p.settlement).days) / Decimal(365)).exp()
        for a, pay in zip(p.amounts, p.payment_dates, strict=True)
    )
    assert abs(dirty_price_from_curve(p, flat) - expected) < Decimal("1e-40")


def test_curve_dated_after_settlement_is_rejected() -> None:
    from bondengine.pricing import PricingError

    late = ZeroCurve.from_points(D(2027, 1, 1), [("1", "0.05")])
    p = cashflow_profile(make_bond(), D(2026, 3, 3), CAL)
    with pytest.raises(PricingError):
        dirty_price_from_curve(p, late)
