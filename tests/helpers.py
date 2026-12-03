"""Test helpers: a default term sheet and Hypothesis strategies for random bonds."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from hypothesis import strategies as st

from bondengine import Bond, BusinessDayConvention, DayCount, Frequency


def make_bond(**overrides: object) -> Bond:
    base: dict[str, object] = {
        "bond_id": "TEST-BOND",
        "issue_date": dt.date(2024, 1, 15),
        "maturity_date": dt.date(2034, 1, 15),
        "coupon_rate": "0.07",
        "frequency": Frequency.SEMI_ANNUAL,
        "day_count": DayCount.THIRTY_360_BOND,
        "business_day_convention": BusinessDayConvention.UNADJUSTED,
        "end_of_month": False,
    }
    base.update(overrides)
    return Bond.model_validate(base)


@st.composite
def bonds_with_settlement(draw: st.DrawFn, max_years: int = 40) -> tuple[Bond, dt.date]:
    issue = draw(st.dates(min_value=dt.date(1995, 1, 1), max_value=dt.date(2045, 12, 31)))
    tenor_days = draw(st.integers(min_value=40, max_value=366 * max_years))
    maturity = issue + dt.timedelta(days=tenor_days)
    coupon_bp = draw(st.integers(min_value=0, max_value=2000))
    bond = Bond(
        bond_id="HYP-BOND",
        issue_date=issue,
        maturity_date=maturity,
        coupon_rate=Decimal(coupon_bp) / Decimal(10000),
        frequency=draw(st.sampled_from(list(Frequency))),
        day_count=draw(st.sampled_from(list(DayCount))),
        business_day_convention=draw(st.sampled_from(list(BusinessDayConvention))),
        end_of_month=draw(st.booleans()),
        ex_coupon_days=draw(st.sampled_from([0, 0, 0, 5, 10])),
        redemption=draw(st.sampled_from([Decimal(100), Decimal(100), Decimal(101), Decimal("97.5")])),
    )
    offset = draw(st.integers(min_value=0, max_value=tenor_days - 1))
    return bond, issue + dt.timedelta(days=offset)


yields = st.integers(min_value=-300, max_value=3000).map(lambda bp: Decimal(bp) / Decimal(10000))
