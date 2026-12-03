"""Deterministic decimal arithmetic primitives.

Every Decimal computation in the engine runs inside ``ENGINE_CONTEXT`` so that
results never depend on the caller's (thread-local) decimal context. Floats are
never allowed into the Decimal path: a binary float such as ``0.1`` cannot be
represented exactly and would silently break bit-for-bit reproducibility.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from functools import wraps
from typing import ParamSpec, TypeVar

#: 50 significant digits: ~16 more than IEEE decimal128, so 1e-20 tolerances
#: on prices are meaningful and rounding error never reaches reported digits.
PRECISION = 50

ENGINE_CONTEXT = Context(
    prec=PRECISION,
    rounding=ROUND_HALF_EVEN,
    Emin=-999_999,
    Emax=999_999,
    traps=[InvalidOperation, DivisionByZero, Overflow],
)

ZERO = Decimal(0)
ONE = Decimal(1)
HUNDRED = Decimal(100)
BP = Decimal("0.0001")

#: Reporting quanta (banker's rounding, applied only at the output boundary).
PRICE_QUANTUM = Decimal("1e-10")
YIELD_QUANTUM = Decimal("1e-12")
RISK_QUANTUM = Decimal("1e-10")

P = ParamSpec("P")
R = TypeVar("R")


def in_engine_context(fn: Callable[P, R]) -> Callable[P, R]:
    """Run ``fn`` under the engine's fixed decimal context."""

    @wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        with localcontext(ENGINE_CONTEXT):
            return fn(*args, **kwargs)

    return wrapper


def to_decimal(value: object) -> Decimal:
    """Convert int/str/Decimal to a finite Decimal; refuse floats and non-finite values."""
    if isinstance(value, bool):
        raise TypeError("booleans are not numeric inputs")
    if isinstance(value, float):
        raise TypeError(f"float {value!r} rejected: pass a string or Decimal to keep pricing exact")
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, (int, str)):
        try:
            d = Decimal(value.strip() if isinstance(value, str) else value)
        except InvalidOperation as exc:
            raise ValueError(f"not a decimal number: {value!r}") from exc
    else:
        raise TypeError(f"unsupported numeric type {type(value).__name__}")
    if not d.is_finite():
        raise ValueError(f"non-finite number rejected: {value!r}")
    return d


def quantize(value: Decimal, quantum: Decimal) -> Decimal:
    """Round half-even to ``quantum`` under the engine context."""
    with localcontext(ENGINE_CONTEXT):
        return value.quantize(quantum, rounding=ROUND_HALF_EVEN)
