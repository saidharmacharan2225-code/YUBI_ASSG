"""Adversarial and high-volume workloads: extreme yields, prices and tenors."""

from __future__ import annotations

import datetime as dt
import random
from decimal import Decimal

import pytest

from bondengine import Bond, PricingResult, Quote, QuoteType
from bondengine.calendar import HolidayCalendar
from bondengine.models import BusinessDayConvention, DayCount, Frequency
from bondengine.pricing import cashflow_profile, dirty_price_from_yield, yield_from_dirty_price

from .helpers import make_bond

D = dt.date
CAL = HolidayCalendar()


@pytest.mark.parametrize("y", ["-0.45", "-0.2", "0", "1e-12", "0.5", "2", "9.5"])
def test_extreme_yields_round_trip(y: str) -> None:
    bond = make_bond(maturity_date=D(2054, 1, 15), frequency=Frequency.MONTHLY, coupon_rate="0.12")
    p = cashflow_profile(bond, D(2026, 2, 3), CAL)
    price = dirty_price_from_yield(p, Decimal(y))
    solved, _ = yield_from_dirty_price(p, price)
    assert abs(solved - Decimal(y)) < Decimal("1e-20")


@pytest.mark.parametrize("price", ["1e-9", "0.5", "5000", "1e7"])
def test_extreme_prices_solve_or_fail_loudly(price: str) -> None:
    p = cashflow_profile(make_bond(), D(2026, 3, 3), CAL)
    y, _ = yield_from_dirty_price(p, Decimal(price))
    assert abs(dirty_price_from_yield(p, y) / Decimal(price) - 1) < Decimal("1e-18")


def test_hundred_year_monthly_bond() -> None:
    bond = make_bond(
        issue_date=D(2000, 1, 31),
        maturity_date=D(2099, 12, 31),
        frequency=Frequency.MONTHLY,
        end_of_month=True,
        day_count=DayCount.ACT_ACT_ICMA,
    )
    p = cashflow_profile(bond, D(2000, 2, 1), CAL)
    assert len(p.amounts) == 1199
    y, _ = yield_from_dirty_price(p, Decimal("87.5"))
    assert abs(dirty_price_from_yield(p, y) - Decimal("87.5")) < Decimal("1e-30")


@pytest.mark.stress
def test_randomised_book_of_3000_bonds_never_crashes(engine) -> None:  # type: ignore[no-untyped-def]
    rng = random.Random(7700)
    items = []
    for i in range(3000):
        issue = D(2000, 1, 1) + dt.timedelta(days=rng.randrange(0, 9500))
        maturity = issue + dt.timedelta(days=rng.randrange(30, 365 * 50))
        bond = Bond(
            bond_id=f"R{i}",
            issue_date=issue,
            maturity_date=maturity,
            coupon_rate=Decimal(rng.randrange(0, 2500)) / 10000,
            frequency=rng.choice(list(Frequency)),
            day_count=rng.choice(list(DayCount)),
            business_day_convention=rng.choice(list(BusinessDayConvention)),
            end_of_month=rng.random() < 0.5,
            ex_coupon_days=rng.choice([0, 0, 7]),
        )
        kind = rng.choice(list(QuoteType))
        value = (
            Decimal(rng.randrange(-400, 4000)) / 10000
            if kind is QuoteType.YIELD
            else Decimal(rng.randrange(100, 30000)) / 100
        )
        items.append((bond, Quote(bond_id=bond.bond_id, trade_date=D(2026, 12, 3), quote_type=kind, value=value)))
    out = engine.price_batch(items)
    priced = [o for o in out if isinstance(o, PricingResult)]
    failures = [o for o in out if not isinstance(o, PricingResult)]
    # Only legitimate rejections: matured or not-yet-issued bonds, or clean+accrued <= 0.
    assert all(f.error_type == "PricingError" for f in failures)
    assert len(priced) > 1000
    for r in priced:
        assert r.dirty_price == r.clean_price + r.accrued_interest
        assert r.modified_duration > 0 and r.dv01 > 0
