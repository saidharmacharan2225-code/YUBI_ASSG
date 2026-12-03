"""Golden values and closed-form identities for the exact Decimal pricer."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from bondengine import Quote, QuoteType
from bondengine.calendar import HolidayCalendar
from bondengine.models import DayCount, Frequency
from bondengine.pricing import (
    PricingError,
    cashflow_profile,
    dirty_price_from_yield,
    yield_from_dirty_price,
)

from .helpers import make_bond

D = dt.date
CAL = HolidayCalendar()


def test_excel_price_reference_example() -> None:
    # Microsoft Excel PRICE() documentation example: 30/360 US, semi-annual.
    bond = make_bond(issue_date=D(2007, 11, 15), maturity_date=D(2017, 11, 15), coupon_rate="0.0575")
    p = cashflow_profile(bond, D(2008, 2, 15), CAL)
    clean = dirty_price_from_yield(p, Decimal("0.065")) - p.accrued
    assert abs(clean - Decimal("94.6343616213221")) < Decimal("1e-12")
    assert p.accrued == Decimal("1.4375")


def test_excel_yield_reference_example() -> None:
    # Excel YIELD() documentation example: price 95.04287 -> 6.5000% (to the 7 d.p. Excel shows).
    bond = make_bond(issue_date=D(2006, 11, 15), maturity_date=D(2016, 11, 15), coupon_rate="0.0575")
    p = cashflow_profile(bond, D(2008, 2, 15), CAL)
    y, _ = yield_from_dirty_price(p, Decimal("95.04287") + p.accrued)
    assert abs(y - Decimal("0.065")) < Decimal("5e-8")


@pytest.mark.parametrize("dc", list(DayCount))
@pytest.mark.parametrize("freq", list(Frequency))
def test_par_bond_on_coupon_date_prices_at_par(dc: DayCount, freq: Frequency) -> None:
    bond = make_bond(day_count=dc, frequency=freq, coupon_rate="0.0725")
    p = cashflow_profile(bond, D(2024, 1, 15), CAL)
    assert p.accrued == 0
    price = dirty_price_from_yield(p, Decimal("0.0725"))
    if dc in (DayCount.ACT_ACT_ICMA, DayCount.THIRTY_360_BOND, DayCount.THIRTY_E_360):
        assert abs(price - 100) < Decimal("1e-40")  # coupons are exactly c/f
    elif dc is DayCount.ACT_360:
        assert price > 100  # 365/360 coupon uplift: ACT/360 pays more than the nominal rate
    else:
        assert abs(price - 100) < Decimal("0.05")  # actual-day coupons vary period to period


def test_zero_coupon_closed_form() -> None:
    bond = make_bond(coupon_rate="0", frequency=Frequency.ANNUAL, day_count=DayCount.ACT_ACT_ICMA)
    p = cashflow_profile(bond, D(2026, 1, 15), CAL)
    y = Decimal("0.0613")
    expected = Decimal(100) / (1 + y) ** 8
    assert abs(dirty_price_from_yield(p, y) - expected) < Decimal("1e-40")


def test_accrued_resets_on_coupon_date_and_coupon_leaves_dirty_price() -> None:
    bond = make_bond()
    y = Decimal("0.08")
    before = cashflow_profile(bond, D(2026, 7, 14), CAL)
    on = cashflow_profile(bond, D(2026, 7, 15), CAL)
    assert on.accrued == 0 and before.accrued > Decimal("3.48")
    dirty_before = dirty_price_from_yield(before, y)
    dirty_on = dirty_price_from_yield(on, y)
    # Dirty drops by ~the coupon; clean price is continuous (changes only by one day of pull-to-par).
    assert Decimal("3.3") < dirty_before - dirty_on < Decimal("3.6")
    clean_gap = abs((dirty_before - before.accrued) - (dirty_on - on.accrued))
    assert clean_gap < Decimal("0.01")


def test_ex_coupon_trading_has_negative_accrued_and_drops_next_coupon() -> None:
    bond = make_bond(day_count=DayCount.ACT_365F, ex_coupon_days=7)
    cum = cashflow_profile(bond, D(2026, 7, 7), CAL)  # 8 days before coupon: cum-coupon
    ex = cashflow_profile(bond, D(2026, 7, 9), CAL)  # 6 days before: ex-coupon
    assert not cum.ex_coupon and cum.accrued > 0
    assert ex.ex_coupon and ex.accrued < 0
    assert len(ex.amounts) == len(cum.amounts) - 1
    assert abs(ex.accrued + Decimal(100) * Decimal("0.07") * Decimal(6) / Decimal(365)) < Decimal("1e-40")


def test_settlement_bounds() -> None:
    bond = make_bond()
    with pytest.raises(PricingError):
        cashflow_profile(bond, D(2023, 1, 1), CAL)
    with pytest.raises(PricingError):
        cashflow_profile(bond, bond.maturity_date, CAL)
    last_day = cashflow_profile(bond, bond.maturity_date - dt.timedelta(days=1), CAL)
    assert len(last_day.amounts) == 1


def test_premium_redemption_included_in_final_flow() -> None:
    bond = make_bond(redemption="102")
    p = cashflow_profile(bond, D(2033, 3, 1), CAL)
    assert p.amounts[-1] == Decimal("105.5")


def test_yield_quote_round_trip_through_engine(engine) -> None:  # type: ignore[no-untyped-def]
    bond = make_bond()
    q = Quote(bond_id=bond.bond_id, trade_date=D(2026, 12, 3), quote_type=QuoteType.YIELD, value="0.0712")
    r = engine.price(bond, q)
    back = Quote(bond_id=bond.bond_id, trade_date=D(2026, 12, 3), quote_type=QuoteType.CLEAN_PRICE, value=r.clean_price)
    r2 = engine.price(bond, back)
    assert abs(r2.yield_to_maturity - Decimal("0.0712")) < Decimal("1e-11")
    assert r.dirty_price == r.clean_price + r.accrued_interest


def test_risk_measures_known_relationships(engine) -> None:  # type: ignore[no-untyped-def]
    bond = make_bond(coupon_rate="0", frequency=Frequency.ANNUAL, day_count=DayCount.ACT_ACT_ICMA, settlement_days=0)
    q = Quote(bond_id=bond.bond_id, trade_date=D(2026, 1, 15), quote_type=QuoteType.YIELD, value="0.05")
    r = engine.price(bond, q)
    # Zero coupon: Macaulay duration equals time to maturity; modified = mac/(1+y).
    assert r.macaulay_duration == Decimal(8)
    assert abs(r.modified_duration - Decimal(8) / Decimal("1.05")) < Decimal("1e-9")
    assert abs(r.convexity - Decimal(72) / Decimal("1.05") ** 2) < Decimal("1e-9")


def test_zero_coupon_bond_never_trades_ex_coupon() -> None:
    bond = make_bond(coupon_rate="0", ex_coupon_days=7)
    p = cashflow_profile(bond, D(2026, 7, 12), CAL)  # inside the would-be ex window
    assert not p.ex_coupon and p.accrued == 0
