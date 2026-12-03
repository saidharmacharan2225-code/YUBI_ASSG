"""Pricing engine facade: quote in, full analytics out, with per-item error isolation."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from decimal import Decimal

from .calendar import HolidayCalendar
from .models import MAX_YIELD, MIN_YIELD, Bond, BusinessDayConvention, PricingResult, Quote, QuoteType
from .numeric import PRICE_QUANTUM, RISK_QUANTUM, YIELD_QUANTUM, in_engine_context, quantize
from .pricing import (
    CashflowProfile,
    PricingError,
    cashflow_profile,
    dirty_price_from_yield,
    risk_measures,
    yield_from_dirty_price,
)


@dataclass(frozen=True, slots=True)
class PricingFailure:
    bond_id: str
    error_type: str
    message: str


Outcome = PricingResult | PricingFailure


class PricingEngine:
    """Stateless apart from an immutable calendar, so instances are freely shareable."""

    def __init__(self, calendar: HolidayCalendar | None = None) -> None:
        self.calendar = calendar or HolidayCalendar()

    def settlement_date(self, bond: Bond, quote: Quote) -> dt.date:
        if quote.settlement_date is not None:
            return quote.settlement_date
        trade = self.calendar.adjust(quote.trade_date, BusinessDayConvention.FOLLOWING)
        return self.calendar.add_business_days(trade, bond.settlement_days)

    def profile(self, bond: Bond, settlement: dt.date) -> CashflowProfile:
        return cashflow_profile(bond, settlement, self.calendar)

    @in_engine_context
    def price(self, bond: Bond, quote: Quote) -> PricingResult:
        if quote.bond_id != bond.bond_id:
            raise PricingError(f"quote for {quote.bond_id} applied to bond {bond.bond_id}")
        settlement = self.settlement_date(bond, quote)
        profile = self.profile(bond, settlement)
        iterations = 0
        if quote.quote_type is QuoteType.YIELD:
            y = quote.value
            dirty = dirty_price_from_yield(profile, y)
        else:
            dirty = quote.value if quote.quote_type is QuoteType.DIRTY_PRICE else quote.value + profile.accrued
            if dirty <= 0:
                raise PricingError("clean price plus accrued interest is not positive")
            y, iterations = yield_from_dirty_price(profile, dirty)
            if not (MIN_YIELD < y < MAX_YIELD):
                # Mathematically valid but economically implausible: almost always a
                # fat-fingered or stale quote. Refuse rather than publish it.
                raise PricingError(f"implied yield {y:.6E} outside plausible band ({MIN_YIELD}, {MAX_YIELD})")
        risk = risk_measures(profile, y)
        # Round dirty and accrued once, then derive clean from the rounded pair so the
        # published identity dirty == clean + accrued holds exactly (see SUBMISSION.md §8).
        dirty_q = quantize(dirty, PRICE_QUANTUM)
        accrued_q = quantize(profile.accrued, PRICE_QUANTUM)
        return PricingResult(
            bond_id=bond.bond_id,
            settlement_date=settlement,
            clean_price=dirty_q - accrued_q,
            dirty_price=dirty_q,
            accrued_interest=accrued_q,
            yield_to_maturity=quantize(y, YIELD_QUANTUM),
            macaulay_duration=quantize(risk["macaulay_duration"], RISK_QUANTUM),
            modified_duration=quantize(risk["modified_duration"], RISK_QUANTUM),
            convexity=quantize(risk["convexity"], RISK_QUANTUM),
            dv01=quantize(risk["dv01"], RISK_QUANTUM),
            price_yield_elasticity=quantize(risk["price_yield_elasticity"], RISK_QUANTUM),
            next_coupon_date=profile.next_coupon_date,
            remaining_cashflows=len(profile.amounts),
            ex_coupon=profile.ex_coupon,
            solver_iterations=iterations,
        )

    def try_price(self, bond: Bond, quote: Quote) -> Outcome:
        try:
            return self.price(bond, quote)
        except (ValueError, ArithmeticError) as exc:  # PricingError is a ValueError
            return PricingFailure(bond.bond_id, type(exc).__name__, str(exc))

    def price_batch(
        self, items: Sequence[tuple[Bond, Quote]], *, workers: int = 1, chunk_size: int = 256
    ) -> list[Outcome]:
        """Price many (bond, quote) pairs. Output order always equals input order,
        and results are bit-identical for any ``workers`` value."""
        if workers <= 1 or len(items) < 2 * chunk_size:
            return [self.try_price(b, q) for b, q in items]
        chunks = [items[i : i + chunk_size] for i in range(0, len(items), chunk_size)]
        with ProcessPoolExecutor(max_workers=workers) as pool:
            parts = pool.map(_price_chunk, [self.calendar] * len(chunks), chunks)
            return [o for part in parts for o in part]


def _price_chunk(calendar: HolidayCalendar, chunk: Iterable[tuple[Bond, Quote]]) -> list[Outcome]:
    engine = PricingEngine(calendar)
    return [engine.try_price(b, q) for b, q in chunk]


def to_jsonable(outcome: Outcome) -> dict[str, object]:
    if isinstance(outcome, PricingFailure):
        return {"bond_id": outcome.bond_id, "error": outcome.error_type, "message": outcome.message}
    data = outcome.model_dump()
    return {k: (str(v) if isinstance(v, (Decimal, dt.date)) else v) for k, v in data.items()}
