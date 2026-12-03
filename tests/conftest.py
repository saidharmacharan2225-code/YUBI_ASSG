"""Shared fixtures and the Hypothesis profile.

Hypothesis runs derandomized (fixed seed derived from each test), so the suite
is itself deterministic: the same commit always explores the same examples.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from decimal import localcontext

import pytest
from hypothesis import HealthCheck, settings

from bondengine import HolidayCalendar, PricingEngine
from bondengine.numeric import ENGINE_CONTEXT

settings.register_profile(
    "deterministic",
    derandomize=True,
    max_examples=150,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")


@pytest.fixture(autouse=True)
def _expected_values_use_engine_precision() -> Iterator[None]:
    """Expected values computed inside tests use the same 50-digit context as the engine."""
    with localcontext(ENGINE_CONTEXT):
        yield


@pytest.fixture(scope="session")
def engine() -> PricingEngine:
    holidays = [dt.date(2026, 12, 25), dt.date(2027, 1, 26)]
    return PricingEngine(HolidayCalendar.from_dates("TEST", holidays))
