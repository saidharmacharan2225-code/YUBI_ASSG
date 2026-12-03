"""Zero-coupon discount curve and Z-spread (spread over the curve) pricing."""

from __future__ import annotations

import bisect
import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from .numeric import ONE, ZERO, in_engine_context, to_decimal
from .pricing import CashflowProfile, ConvergenceError, PricingError

_DAYS_PER_YEAR = Decimal(365)


@dataclass(frozen=True, slots=True)
class ZeroCurve:
    """Continuously-compounded zero rates at pillar tenors (years, ACT/365F).

    Linear interpolation on rates, flat extrapolation at both ends. Linear-on-rate
    keeps forward rates bounded and is trivially explainable; see SUBMISSION.md
    for the monotone-convex alternative.
    """

    as_of: dt.date
    tenors: tuple[Decimal, ...]
    rates: tuple[Decimal, ...]

    @classmethod
    def from_points(cls, as_of: dt.date, points: Sequence[tuple[object, object]]) -> ZeroCurve:
        if len(points) < 1:
            raise ValueError("curve needs at least one pillar")
        pts = sorted((to_decimal(t), to_decimal(r)) for t, r in points)
        tenors = tuple(t for t, _ in pts)
        if tenors[0] <= ZERO:
            raise ValueError("pillar tenors must be positive")
        if len(set(tenors)) != len(tenors):
            raise ValueError("duplicate pillar tenor")
        if any(not (Decimal("-0.2") < r < Decimal(2)) for _, r in pts):
            raise ValueError("zero rate outside (-20%, 200%)")
        return cls(as_of=as_of, tenors=tenors, rates=tuple(r for _, r in pts))

    @in_engine_context
    def zero_rate(self, t: Decimal) -> Decimal:
        if t <= self.tenors[0]:
            return self.rates[0]
        if t >= self.tenors[-1]:
            return self.rates[-1]
        i = bisect.bisect_right(self.tenors, t)
        t0, t1 = self.tenors[i - 1], self.tenors[i]
        r0, r1 = self.rates[i - 1], self.rates[i]
        return r0 + (r1 - r0) * (t - t0) / (t1 - t0)

    @in_engine_context
    def discount(self, t: Decimal, spread: Decimal = ZERO) -> Decimal:
        return (-(self.zero_rate(t) + spread) * t).exp()


def _year_times(profile: CashflowProfile, curve: ZeroCurve) -> list[Decimal]:
    if profile.settlement < curve.as_of:
        raise PricingError("settlement precedes curve date")
    return [Decimal((d - curve.as_of).days) / _DAYS_PER_YEAR for d in profile.payment_dates]


@in_engine_context
def dirty_price_from_curve(profile: CashflowProfile, curve: ZeroCurve, spread: Decimal = ZERO) -> Decimal:
    times = _year_times(profile, curve)
    t_settle = Decimal((profile.settlement - curve.as_of).days) / _DAYS_PER_YEAR
    pv = sum(
        (a * curve.discount(t, spread) for a, t in zip(profile.amounts, times, strict=True)),
        start=ZERO,
    )
    # Forward the PV from the curve date to settlement.
    return pv / curve.discount(t_settle, spread) if t_settle > ZERO else pv


@in_engine_context
def z_spread(
    profile: CashflowProfile,
    curve: ZeroCurve,
    dirty_price: Decimal,
    *,
    tolerance: Decimal = Decimal("1e-24"),
) -> Decimal:
    """Constant spread z over the zero curve that reprices ``dirty_price`` (bisection; the price is monotone in z)."""
    if dirty_price <= ZERO:
        raise PricingError("dirty price must be strictly positive")
    lo, hi = Decimal("-0.5"), Decimal("0.5")
    for _ in range(60):
        if dirty_price_from_curve(profile, curve, lo) > dirty_price:
            break
        lo -= ONE
    else:
        raise ConvergenceError("z-spread: cannot bracket from below")
    for _ in range(60):
        if dirty_price_from_curve(profile, curve, hi) < dirty_price:
            break
        hi *= 2
    else:
        raise ConvergenceError("z-spread: cannot bracket from above")
    for _ in range(400):
        mid = (lo + hi) / 2
        if dirty_price_from_curve(profile, curve, mid) > dirty_price:
            lo = mid
        else:
            hi = mid
        if hi - lo <= tolerance:
            return (lo + hi) / 2
    raise ConvergenceError("z-spread did not converge")  # pragma: no cover
