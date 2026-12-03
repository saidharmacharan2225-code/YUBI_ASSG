"""Parity between the NumPy fast path and the exact Decimal engine."""

from __future__ import annotations

import datetime as dt

import numpy as np
from hypothesis import given
from hypothesis import strategies as st

from bondengine.calendar import HolidayCalendar
from bondengine.pricing import cashflow_profile, dirty_price_from_yield, yield_from_dirty_price
from bondengine.vectorized import CashflowMatrix

from .helpers import bonds_with_settlement, make_bond, yields

CAL = HolidayCalendar()


@given(st.lists(st.tuples(bonds_with_settlement(), yields), min_size=1, max_size=25))
def test_vector_prices_and_yields_match_decimal(cases: list) -> None:
    profiles = [cashflow_profile(b, s, CAL) for (b, s), _ in cases]
    ys = np.array([float(y) for _, y in cases])  # yields are on a 1bp grid, so exact in both paths
    matrix = CashflowMatrix.from_profiles(profiles)
    vec = matrix.dirty_prices(ys)
    exact = [dirty_price_from_yield(p, y) for p, (_, y) in zip(profiles, cases, strict=True)]
    for v, e in zip(vec, exact, strict=True):
        assert abs(v - float(e)) <= 1e-11 * float(e)
    solved = matrix.solve_yields(np.array([float(e) for e in exact]))
    assert solved.converged.all()
    for p, e, yv in zip(profiles, exact, solved.yields, strict=True):
        y_exact, _ = yield_from_dirty_price(p, e)
        assert abs(yv - float(y_exact)) < 1e-9


def test_scenario_grid_shape_and_monotonicity() -> None:
    profiles = [cashflow_profile(make_bond(coupon_rate=c), dt.date(2026, 3, 3), CAL) for c in ("0.05", "0.07", "0.09")]
    m = CashflowMatrix.from_profiles(profiles)
    shocks = np.linspace(-0.02, 0.02, 41)[:, None] + np.array([0.07, 0.07, 0.07])[None, :]
    grid = m.dirty_prices(shocks)
    assert grid.shape == (41, 3)
    chunked = m.scenario_prices(shocks, max_elements=1)  # forces one scenario per chunk
    assert np.array_equal(chunked, grid)
    assert np.all(np.diff(grid, axis=0) < 0)  # every bond reprices lower as yields rise


def test_unbracketable_targets_are_flagged_not_fabricated() -> None:
    m = CashflowMatrix.from_profiles([cashflow_profile(make_bond(), dt.date(2026, 3, 3), CAL)] * 3)
    res = m.solve_yields(np.array([100.0, -1.0, 1e12]))
    assert res.converged.tolist() == [True, False, False]
