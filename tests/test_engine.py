"""Engine-level invariants: determinism, isolation, ordering, input hygiene."""

from __future__ import annotations

import datetime as dt
import decimal
from decimal import Decimal

import pytest
from pydantic import ValidationError

from bondengine import Bond, PricingEngine, PricingFailure, PricingResult, Quote, QuoteType
from bondengine.engine import to_jsonable

from .helpers import make_bond

D = dt.date


def _book(n: int) -> list[tuple[Bond, Quote]]:
    items = []
    for i in range(n):
        bond = make_bond(
            bond_id=f"B{i:05d}",
            coupon_rate=Decimal(300 + (i * 37) % 900) / 10000,
            maturity_date=D(2027 + i % 30, 1 + i % 12, 15),
            issue_date=D(2020, 1 + i % 12, 15),
        )
        q = Quote(
            bond_id=bond.bond_id,
            trade_date=D(2026, 12, 3),
            quote_type=QuoteType.CLEAN_PRICE,
            value=Decimal(9000 + (i * 53) % 2000) / 100,
        )
        items.append((bond, q))
    return items


def test_settlement_uses_business_days(engine: PricingEngine) -> None:
    bond = make_bond(settlement_days=2)
    q = Quote(bond_id=bond.bond_id, trade_date=D(2026, 12, 24), quote_type=QuoteType.YIELD, value="0.07")
    # 24 Dec (Thu) + 2 business days skipping 25 Dec holiday and the weekend -> 29 Dec.
    assert engine.settlement_date(bond, q) == D(2026, 12, 29)


def test_results_independent_of_ambient_decimal_context(engine: PricingEngine) -> None:
    bond = make_bond()
    q = Quote(bond_id=bond.bond_id, trade_date=D(2026, 12, 3), quote_type=QuoteType.CLEAN_PRICE, value="98.765")
    reference = engine.price(bond, q)
    with decimal.localcontext() as ctx:
        ctx.prec = 6
        ctx.rounding = decimal.ROUND_DOWN
        hostile = engine.price(bond, q)
    assert hostile == reference


def test_batch_is_deterministic_and_order_preserving(engine: PricingEngine) -> None:
    items = _book(600)
    serial = engine.price_batch(items, workers=1)
    parallel = engine.price_batch(items, workers=4, chunk_size=64)
    assert [o.bond_id for o in serial] == [b.bond_id for b, _ in items]
    assert serial == parallel  # bit-identical regardless of process fan-out
    assert engine.price_batch(items, workers=1) == serial


def test_one_bad_item_never_poisons_the_batch(engine: PricingEngine) -> None:
    items = _book(5)
    matured = make_bond(bond_id="MATURED", issue_date=D(2010, 1, 1), maturity_date=D(2020, 1, 1))
    items.insert(
        2, (matured, Quote(bond_id="MATURED", trade_date=D(2026, 12, 3), quote_type=QuoteType.YIELD, value="0.05"))
    )
    out = engine.price_batch(items)
    assert isinstance(out[2], PricingFailure) and out[2].error_type == "PricingError"
    assert sum(isinstance(o, PricingResult) for o in out) == 5
    assert to_jsonable(out[2])["error"] == "PricingError"
    assert isinstance(to_jsonable(out[0])["clean_price"], str)


def test_quote_bond_mismatch_rejected(engine: PricingEngine) -> None:
    q = Quote(bond_id="OTHER", trade_date=D(2026, 12, 3), quote_type=QuoteType.YIELD, value="0.07")
    assert isinstance(engine.try_price(make_bond(), q), PricingFailure)


def test_clean_price_that_makes_dirty_negative_is_rejected(engine: PricingEngine) -> None:
    bond = make_bond(ex_coupon_days=10, day_count="ACT/365F")
    q = Quote(bond_id=bond.bond_id, trade_date=D(2026, 7, 10), quote_type=QuoteType.CLEAN_PRICE, value="0.01")
    out = engine.try_price(bond, q)
    assert isinstance(out, PricingFailure)


@pytest.mark.parametrize(
    "overrides",
    [
        {"coupon_rate": 0.07},  # binary float: rejected to protect exactness
        {"coupon_rate": "NaN"},
        {"coupon_rate": "Infinity"},
        {"coupon_rate": "-0.01"},
        {"coupon_rate": "1.5"},
        {"maturity_date": D(2020, 1, 1)},
        {"first_coupon_date": D(2040, 1, 1)},
        {"bond_id": "bad id with spaces"},
        {"frequency": 3},
        {"day_count": "ACT/999"},
        {"unexpected_field": 1},
        {"maturity_date": D(2200, 1, 1)},
    ],
)
def test_term_sheet_validation(overrides: dict) -> None:
    with pytest.raises(ValidationError):
        make_bond(**overrides)


@pytest.mark.parametrize(
    ("qtype", "value"),
    [(QuoteType.CLEAN_PRICE, "0"), (QuoteType.DIRTY_PRICE, "-1"), (QuoteType.YIELD, "12"), (QuoteType.YIELD, "-0.9")],
)
def test_quote_validation(qtype: QuoteType, value: str) -> None:
    with pytest.raises(ValidationError):
        Quote(bond_id="X", trade_date=D(2026, 1, 1), quote_type=qtype, value=value)


def test_quote_settlement_before_trade_rejected() -> None:
    with pytest.raises(ValidationError):
        Quote(
            bond_id="X",
            trade_date=D(2026, 1, 2),
            settlement_date=D(2026, 1, 1),
            quote_type=QuoteType.YIELD,
            value="0.05",
        )


def test_implausible_implied_yield_is_refused(engine: PricingEngine) -> None:
    bond = make_bond(maturity_date=D(2027, 1, 15))
    q = Quote(bond_id=bond.bond_id, trade_date=D(2026, 12, 3), quote_type=QuoteType.DIRTY_PRICE, value="1")
    out = engine.try_price(bond, q)
    assert isinstance(out, PricingFailure) and "plausible band" in out.message
