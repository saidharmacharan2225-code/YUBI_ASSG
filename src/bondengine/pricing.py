"""Exact (Decimal) bond pricing: cash-flow profile, price/yield, risk analytics.

Yield convention ("street"): ``y`` is an annual rate compounded ``f`` times per
year; a cash flow ``k`` periods after the next coupon is discounted by
``(1 + y/f) ** -(w + k)`` where ``w`` is the unexpired fraction of the current
coupon period measured with the bond's own day count (DSC/E). Stub periods are
measured in notional regular periods (ICMA Rule 251).
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass
from decimal import Decimal

from .calendar import HolidayCalendar
from .daycount import year_fraction
from .models import Bond
from .numeric import BP, ONE, ZERO, in_engine_context
from .schedule import CouponPeriod, build_schedule


class PricingError(ValueError):
    """Input is valid in isolation but cannot be priced (e.g. matured bond)."""


class ConvergenceError(PricingError):
    """The yield solver failed to bracket or converge."""


@dataclass(frozen=True, slots=True)
class CashflowProfile:
    """Everything needed to price one bond at one settlement date."""

    bond_id: str
    settlement: dt.date
    frequency: int
    amounts: tuple[Decimal, ...]  # per 100 face
    times: tuple[Decimal, ...]  # in coupon periods from settlement
    payment_dates: tuple[dt.date, ...]
    accrued: Decimal  # per 100 face, negative when trading ex-coupon
    ex_coupon: bool
    next_coupon_date: dt.date | None
    coupon_rate: Decimal
    redemption: Decimal


@dataclass(frozen=True, slots=True)
class YieldAnalytics:
    dirty_price: Decimal
    first_derivative: Decimal  # dP/dy
    second_derivative: Decimal  # d2P/dy2
    macaulay_years: Decimal


def _current_period(periods: tuple[CouponPeriod, ...], settlement: dt.date) -> int:
    lo, hi = 0, len(periods) - 1
    while lo < hi:  # first period whose accrual_end > settlement
        mid = (lo + hi) // 2
        if periods[mid].accrual_end > settlement:
            hi = mid
        else:
            lo = mid + 1
    return lo


@in_engine_context
def cashflow_profile(bond: Bond, settlement: dt.date, calendar: HolidayCalendar) -> CashflowProfile:
    if settlement < bond.issue_date:
        raise PricingError(f"{bond.bond_id}: settlement {settlement} precedes issue {bond.issue_date}")
    if settlement >= bond.maturity_date:
        raise PricingError(f"{bond.bond_id}: settlement {settlement} on/after maturity")
    periods = build_schedule(bond, calendar)
    idx = _current_period(periods, settlement)
    cur = periods[idx]
    f = int(bond.frequency)

    full = year_fraction(bond.day_count, cur.accrual_start, cur.accrual_end, frequency=f, notional=cur.notional)
    elapsed = year_fraction(bond.day_count, cur.accrual_start, settlement, frequency=f, notional=cur.notional)
    if full > ZERO:
        elapsed_ratio = elapsed / full
    else:  # degenerate 30/360 stub (e.g. 30th -> 31st): fall back to actual days
        elapsed_ratio = Decimal((settlement - cur.accrual_start).days) / Decimal(
            (cur.accrual_end - cur.accrual_start).days
        )
    elapsed_ratio = min(max(elapsed_ratio, ZERO), ONE)
    accrued = cur.coupon * elapsed_ratio
    w = cur.length_in_periods * (ONE - elapsed_ratio)

    # Ex-coupon window counted in calendar days before the unadjusted coupon date.
    # A period with no coupon (zero-coupon bond) has nothing to go ex.
    ex_window_start = cur.accrual_end - dt.timedelta(days=bond.ex_coupon_days)
    ex_coupon = bond.ex_coupon_days > 0 and cur.coupon > ZERO and settlement >= ex_window_start
    redemption = bond.redemption
    amounts: list[Decimal] = []
    times: list[Decimal] = []
    pay: list[dt.date] = []
    for k, p in enumerate(periods[idx:]):
        amount = p.coupon + (redemption if p.accrual_end == bond.maturity_date else ZERO)
        if k == 0 and ex_coupon:
            amount -= p.coupon  # coupon goes to the holder of record
            if amount == ZERO:
                continue
        amounts.append(amount)
        times.append(w + k)
        pay.append(p.payment_date)
    if ex_coupon:
        accrued -= cur.coupon
    return CashflowProfile(
        bond_id=bond.bond_id,
        settlement=settlement,
        frequency=f,
        amounts=tuple(amounts),
        times=tuple(times),
        payment_dates=tuple(pay),
        accrued=accrued,
        ex_coupon=ex_coupon,
        next_coupon_date=cur.payment_date,
        coupon_rate=bond.coupon_rate,
        redemption=redemption,
    )


def _check_yield(y: Decimal, f: int) -> Decimal:
    base = ONE + y / Decimal(f)
    if base <= ZERO:
        raise PricingError(f"yield {y} is at or below -frequency ({-f}); discount factor undefined")
    return base


@in_engine_context
def analytics_at_yield(profile: CashflowProfile, y: Decimal) -> YieldAnalytics:
    """Dirty price and its first two yield derivatives in a single O(n) pass.

    With base = 1 + y/f and v = 1/base, P = sum(c_i * v**t_i),
    dP/dy = -sum(t_i * c_i * v**t_i) * v / f and
    d2P/dy2 = sum(t_i * (t_i + 1) * c_i * v**t_i) * v**2 / f**2.
    """
    f = Decimal(profile.frequency)
    base = _check_yield(y, profile.frequency)
    v = ONE / base
    # v**t_0 via exp/ln once; each later flow is one period further, so multiply by v.
    discount = (-profile.times[0] * base.ln()).exp()
    price = weighted_time = weighted_convexity = ZERO
    for amount, t in zip(profile.amounts, profile.times, strict=True):
        pv = amount * discount
        price += pv
        weighted_time += t * pv
        weighted_convexity += t * (t + ONE) * pv
        discount *= v
    return YieldAnalytics(
        dirty_price=price,
        first_derivative=-(weighted_time * v) / f,
        second_derivative=weighted_convexity * v * v / (f * f),
        macaulay_years=weighted_time / price / f,
    )


@in_engine_context
def dirty_price_from_yield(profile: CashflowProfile, y: Decimal) -> Decimal:
    return analytics_at_yield(profile, y).dirty_price


def _float_seed(profile: CashflowProfile, target: Decimal) -> float | None:
    """Solve in binary floating point to ~1e-13 as a seed for the exact solver.

    Never trusted for the answer: it only shortens the Decimal Newton phase from
    ~6 to ~2-3 iterations. Any overflow or non-finite step returns None.
    """
    try:
        f = float(profile.frequency)
        amounts = [float(a) for a in profile.amounts]
        times = [float(t) for t in profile.times]
        tgt = float(target)
        total = math.fsum(amounts)
        tbar = math.fsum(a * t for a, t in zip(amounts, times, strict=False)) / total
        y = f * ((total / tgt) ** (1.0 / tbar) - 1.0) if tbar > 0 else 0.05
        for _ in range(30):
            lb = math.log1p(y / f)
            pv = slope = 0.0
            for a, t in zip(amounts, times, strict=False):
                term = a * math.exp(-t * lb)
                pv += term
                slope += t * term
            slope = -slope / (f * (1.0 + y / f))
            step = (pv - tgt) / slope
            y_next = y - step
            if not math.isfinite(y_next) or y_next <= -f:
                return None
            if abs(step) <= 1e-14 * (1.0 + abs(y)):
                return y_next
            y = y_next
    except (OverflowError, ValueError, ZeroDivisionError):
        return None
    return None


@in_engine_context
def yield_from_dirty_price(
    profile: CashflowProfile,
    dirty_price: Decimal,
    *,
    tolerance: Decimal = Decimal("1e-30"),
    max_iterations: int = 200,
) -> tuple[Decimal, int]:
    """Solve P(y) = dirty_price exactly. Returns (yield, Decimal iterations used).

    P(y) is strictly decreasing and convex on (-f, inf) for positive cash flows and
    maps onto (0, inf), so every positive price has exactly one yield. Newton steps
    are confined to a bracket (lo, hi) that only ever shrinks; any step leaving it
    is replaced by bisection (or a geometric expansion while hi is still open), so
    convergence is global. A float64 pre-solve supplies the starting point.
    """
    if dirty_price <= ZERO:
        raise PricingError("dirty price must be strictly positive")
    f = Decimal(profile.frequency)
    lo: Decimal = -f  # P(lo+) = +inf > target
    hi: Decimal | None = None  # P(+inf) = 0 < target
    seed = _float_seed(profile, dirty_price)
    y = Decimal(repr(seed)) if seed is not None else profile.coupon_rate
    if y <= lo:
        y = lo / 2

    for iteration in range(1, max_iterations + 1):
        a = analytics_at_yield(profile, y)
        err, slope = a.dirty_price - dirty_price, a.first_derivative
        if err == ZERO:
            return y, iteration
        if err > ZERO:
            lo = y
        else:
            hi = y
        candidate = y - err / slope if slope != ZERO else y
        inside = lo < candidate and (hi is None or candidate < hi)
        if not inside or candidate == y:
            candidate = (lo + hi) / 2 if hi is not None else max(y * 2, y + ONE)
        if abs(candidate - y) <= tolerance or (hi is not None and hi - lo <= tolerance):
            return candidate, iteration
        y = candidate
    raise ConvergenceError(f"yield solver did not converge in {max_iterations} iterations")


@in_engine_context
def risk_measures(profile: CashflowProfile, y: Decimal) -> dict[str, Decimal]:
    a = analytics_at_yield(profile, y)
    p = a.dirty_price
    modified = -a.first_derivative / p
    return {
        "dirty_price": p,
        "macaulay_duration": a.macaulay_years,
        "modified_duration": modified,
        "convexity": a.second_derivative / p,
        "dv01": modified * p * BP,
        "price_yield_elasticity": -modified * y,
    }
