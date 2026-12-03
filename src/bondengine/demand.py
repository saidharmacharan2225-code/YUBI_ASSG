"""Price elasticity of demand for a bond issue, from an order book of bids.

Use case: an issuer (or arranger running a book-build) holds a set of bids
(price, quantity). Cumulative demand at price P is the total quantity bid at P
or better. We

1. compute the exact, deterministic cut-off price (uniform-price / Dutch rule):
   the highest price at which cumulative demand covers the issue size;
2. fit a constant-elasticity demand curve Q = A * P**eps by log-log OLS, giving
   eps (% change in demand per 1% change in price) with a standard error;
3. translate eps into yield space using the bond's price-yield elasticity, so a
   desk can answer "if we tighten the cut-off yield by 5 bp, how much demand do
   we lose?".
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

import numpy as np

from .numeric import ZERO, in_engine_context, to_decimal


@dataclass(frozen=True, slots=True)
class Bid:
    price: Decimal  # clean price per 100
    quantity: Decimal  # face amount

    @classmethod
    def of(cls, price: object, quantity: object) -> Bid:
        p, q = to_decimal(price), to_decimal(quantity)
        if p <= ZERO or q <= ZERO:
            raise ValueError("bid price and quantity must be positive")
        return cls(p, q)


@dataclass(frozen=True, slots=True)
class DemandCurvePoint:
    price: Decimal
    cumulative_quantity: Decimal


@dataclass(frozen=True, slots=True)
class ElasticityFit:
    elasticity: float  # d ln Q / d ln P
    log_scale: float  # ln A
    std_error: float
    r_squared: float
    n_points: int

    def quantity_at(self, price: float) -> float:
        return math.exp(self.log_scale) * math.pow(price, self.elasticity)

    def price_for(self, quantity: float) -> float:
        if self.elasticity == 0:
            raise ValueError("zero elasticity: demand does not respond to price")
        return math.exp((math.log(quantity) - self.log_scale) / self.elasticity)


@dataclass(frozen=True, slots=True)
class AuctionOutcome:
    cutoff_price: Decimal
    allotted: Decimal
    demand_at_cutoff: Decimal
    bid_to_cover: Decimal
    pro_rata_fill_at_cutoff: Decimal  # fraction filled for bids exactly at the cut-off


@in_engine_context
def demand_curve(bids: Sequence[Bid]) -> list[DemandCurvePoint]:
    """Cumulative demand by price level, highest price first (monotone non-decreasing qty)."""
    by_price: dict[Decimal, Decimal] = {}
    for b in bids:
        by_price[b.price] = by_price.get(b.price, ZERO) + b.quantity
    out: list[DemandCurvePoint] = []
    running = ZERO
    for price in sorted(by_price, reverse=True):
        running += by_price[price]
        out.append(DemandCurvePoint(price, running))
    return out


@in_engine_context
def uniform_price_cutoff(bids: Sequence[Bid], issue_size: Decimal) -> AuctionOutcome:
    if issue_size <= ZERO:
        raise ValueError("issue size must be positive")
    curve = demand_curve(bids)
    if not curve:
        raise ValueError("no bids")
    total = curve[-1].cumulative_quantity
    above = ZERO
    for point in curve:
        if point.cumulative_quantity >= issue_size:
            at_level = point.cumulative_quantity - above
            fill = (issue_size - above) / at_level
            return AuctionOutcome(
                cutoff_price=point.price,
                allotted=issue_size,
                demand_at_cutoff=point.cumulative_quantity,
                bid_to_cover=total / issue_size,
                pro_rata_fill_at_cutoff=fill,
            )
        above = point.cumulative_quantity
    # Undersubscribed: everything is allotted at the lowest bid price.
    return AuctionOutcome(
        cutoff_price=curve[-1].price,
        allotted=total,
        demand_at_cutoff=total,
        bid_to_cover=total / issue_size,
        pro_rata_fill_at_cutoff=Decimal(1),
    )


def fit_constant_elasticity(points: Sequence[DemandCurvePoint]) -> ElasticityFit:
    """OLS of ln Q on ln P. Needs >= 3 distinct price levels."""
    if len(points) < 3:
        raise ValueError("need at least 3 distinct price levels to fit elasticity")
    x = np.log(np.array([float(p.price) for p in points], dtype=np.float64))
    y = np.log(np.array([float(p.cumulative_quantity) for p in points], dtype=np.float64))
    xm, ym = x.mean(), y.mean()
    sxx = float(np.sum((x - xm) ** 2))
    if sxx == 0.0:
        raise ValueError("prices have no variation")
    slope = float(np.sum((x - xm) * (y - ym)) / sxx)
    intercept = float(ym - slope * xm)
    resid = y - (intercept + slope * x)
    sse = float(np.sum(resid**2))
    sst = float(np.sum((y - ym) ** 2))
    n = len(points)
    se = math.sqrt(sse / (n - 2) / sxx) if n > 2 else float("nan")
    r2 = 1.0 - sse / sst if sst > 0 else 1.0
    return ElasticityFit(elasticity=slope, log_scale=intercept, std_error=se, r_squared=r2, n_points=n)


@in_engine_context
def arc_elasticity(p1: Decimal, q1: Decimal, p2: Decimal, q2: Decimal) -> Decimal:
    """Midpoint (arc) elasticity between two observations; symmetric in the two points."""
    if p1 == p2:
        raise ValueError("arc elasticity undefined for equal prices")
    dq = (q2 - q1) / ((q1 + q2) / 2)
    dp = (p2 - p1) / ((p1 + p2) / 2)
    return dq / dp


def yield_elasticity_of_demand(price_elasticity_of_demand: float, price_yield_elasticity: Decimal) -> float:
    """%dQ / %dy = (%dQ/%dP) * (%dP/%dy)."""
    return price_elasticity_of_demand * float(price_yield_elasticity)
