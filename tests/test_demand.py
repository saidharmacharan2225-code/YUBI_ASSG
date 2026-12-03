from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from bondengine.demand import (
    Bid,
    DemandCurvePoint,
    arc_elasticity,
    demand_curve,
    fit_constant_elasticity,
    uniform_price_cutoff,
    yield_elasticity_of_demand,
)


def _bids(rows: list[tuple[str, int]]) -> list[Bid]:
    return [Bid.of(p, q) for p, q in rows]


def test_cutoff_with_pro_rata_at_marginal_level() -> None:
    bids = _bids([("100.50", 300), ("100.25", 400), ("100.00", 600), ("99.75", 1000)])
    out = uniform_price_cutoff(bids, Decimal(1000))
    assert out.cutoff_price == Decimal("100.00")
    assert out.pro_rata_fill_at_cutoff == Decimal(300) / Decimal(600)
    assert out.bid_to_cover == Decimal("2.3")


def test_undersubscribed_allots_everything() -> None:
    out = uniform_price_cutoff(_bids([("100", 10), ("99", 10)]), Decimal(100))
    assert out.allotted == 20 and out.cutoff_price == Decimal(99)


@given(st.lists(st.tuples(st.integers(9000, 10100), st.integers(1, 10_000)), min_size=1, max_size=60))
def test_demand_curve_is_monotone_and_conserves_quantity(raw: list) -> None:
    bids = [Bid.of(Decimal(p) / 100, q) for p, q in raw]
    curve = demand_curve(bids)
    prices = [c.price for c in curve]
    qty = [c.cumulative_quantity for c in curve]
    assert prices == sorted(prices, reverse=True)
    assert qty == sorted(qty)
    assert qty[-1] == sum(Decimal(q) for _, q in raw)


@pytest.mark.parametrize("eps", [-0.5, -3.0, -40.0])
def test_fit_recovers_known_constant_elasticity(eps: float) -> None:
    points = [
        DemandCurvePoint(Decimal(str(p)), Decimal(repr(1e6 * p**eps))) for p in (95.0, 96.5, 98.0, 99.0, 100.0, 101.5)
    ]
    fit = fit_constant_elasticity(points)
    assert fit.elasticity == pytest.approx(eps, rel=1e-9)
    assert fit.r_squared == pytest.approx(1.0, abs=1e-9)
    assert fit.price_for(fit.quantity_at(99.0)) == pytest.approx(99.0, rel=1e-9)


def test_arc_elasticity_symmetric_and_guarded() -> None:
    a = arc_elasticity(Decimal(100), Decimal(50), Decimal(101), Decimal(40))
    b = arc_elasticity(Decimal(101), Decimal(40), Decimal(100), Decimal(50))
    assert a == b and a < 0
    with pytest.raises(ValueError):
        arc_elasticity(Decimal(1), Decimal(1), Decimal(1), Decimal(2))


def test_input_guards() -> None:
    with pytest.raises(ValueError):
        Bid.of("-1", 10)
    with pytest.raises(ValueError):
        fit_constant_elasticity([DemandCurvePoint(Decimal(1), Decimal(1))] * 2)
    with pytest.raises(ValueError):
        uniform_price_cutoff([], Decimal(1))
    assert yield_elasticity_of_demand(-10.0, Decimal("-0.4")) == pytest.approx(4.0)
