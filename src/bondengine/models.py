"""Validated domain models: term sheets, market quotes and pricing results.

Pydantic validates every external input at the boundary, so the numerical core
can assume well-formed data (finite Decimals, ordered dates, legal enums).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from enum import Enum, IntEnum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from .numeric import to_decimal


def _strict_decimal(value: Any) -> Decimal:
    try:
        return to_decimal(value)
    except TypeError as exc:  # report as a validation error, not a crash
        raise ValueError(str(exc)) from exc


ExactDecimal = Annotated[Decimal, BeforeValidator(_strict_decimal)]


class DayCount(str, Enum):
    """Supported day-count conventions (ISDA 2006 §4.16 / ICMA Rule 251)."""

    ACT_360 = "ACT/360"
    ACT_365F = "ACT/365F"
    ACT_ACT_ISDA = "ACT/ACT-ISDA"
    ACT_ACT_ICMA = "ACT/ACT-ICMA"
    THIRTY_360_BOND = "30/360"
    THIRTY_E_360 = "30E/360"


class Frequency(IntEnum):
    """Coupon payments per year."""

    ANNUAL = 1
    SEMI_ANNUAL = 2
    QUARTERLY = 4
    MONTHLY = 12

    @property
    def months(self) -> int:
        return 12 // int(self)


class BusinessDayConvention(str, Enum):
    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"


class QuoteType(str, Enum):
    CLEAN_PRICE = "CLEAN_PRICE"
    DIRTY_PRICE = "DIRTY_PRICE"
    YIELD = "YIELD"


#: Plausibility band for yields, both quoted and implied (decimal fractions).
MIN_YIELD = Decimal("-0.5")
MAX_YIELD = Decimal(10)


class Bond(BaseModel):
    """A fixed-coupon bullet bond term sheet. All prices and amounts are per 100 of face value."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bond_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,39}$")
    issue_date: dt.date
    maturity_date: dt.date
    coupon_rate: ExactDecimal = Field(ge=Decimal(0), lt=Decimal(1))
    frequency: Frequency
    day_count: DayCount
    redemption: ExactDecimal = Field(default=Decimal(100), gt=Decimal(0))
    business_day_convention: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING
    end_of_month: bool = True
    first_coupon_date: dt.date | None = None
    settlement_days: int = Field(default=1, ge=0, le=10)
    ex_coupon_days: int = Field(default=0, ge=0, le=31)

    @model_validator(mode="after")
    def _check_dates(self) -> Bond:
        if self.maturity_date <= self.issue_date:
            raise ValueError("maturity_date must be after issue_date")
        if (self.maturity_date - self.issue_date).days > 366 * 100:
            raise ValueError("tenor above 100 years is not supported")
        fc = self.first_coupon_date
        if fc is not None and not (self.issue_date < fc <= self.maturity_date):
            raise ValueError("first_coupon_date must lie in (issue_date, maturity_date]")
        return self


class Quote(BaseModel):
    """A market observation for one bond on one trade date."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bond_id: str
    trade_date: dt.date
    quote_type: QuoteType
    value: ExactDecimal
    settlement_date: dt.date | None = None

    @model_validator(mode="after")
    def _check_value(self) -> Quote:
        if self.quote_type is QuoteType.YIELD:
            if not (MIN_YIELD < self.value < MAX_YIELD):
                raise ValueError("yield quote must be in (-50%, 1000%) as a decimal fraction")
        elif self.value <= 0:
            raise ValueError("price quotes must be strictly positive")
        if self.settlement_date is not None and self.settlement_date < self.trade_date:
            raise ValueError("settlement_date cannot precede trade_date")
        return self


class PricingResult(BaseModel):
    """All analytics for one bond at one settlement date. Prices per 100 face."""

    model_config = ConfigDict(frozen=True)

    bond_id: str
    settlement_date: dt.date
    clean_price: Decimal
    dirty_price: Decimal
    accrued_interest: Decimal
    yield_to_maturity: Decimal
    macaulay_duration: Decimal
    modified_duration: Decimal
    convexity: Decimal
    dv01: Decimal
    price_yield_elasticity: Decimal
    next_coupon_date: dt.date | None
    remaining_cashflows: int
    ex_coupon: bool
    solver_iterations: int = 0
