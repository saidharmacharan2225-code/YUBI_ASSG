"""Reproducible benchmark harness. Usage: python benchmarks/run_benchmarks.py [--out results.json] [--quick]

Workloads are generated from a fixed seed (no hand-picked bonds), covering every
day count, frequency, business-day rule, stub and ex-coupon setting.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bondengine import Bond, PricingEngine, PricingResult, Quote, QuoteType  # noqa: E402
from bondengine.calendar import HolidayCalendar  # noqa: E402
from bondengine.models import BusinessDayConvention, DayCount, Frequency  # noqa: E402
from bondengine.pricing import cashflow_profile, dirty_price_from_yield, yield_from_dirty_price  # noqa: E402
from bondengine.schedule import _build_schedule_cached  # noqa: E402
from bondengine.vectorized import CashflowMatrix  # noqa: E402

TRADE = dt.date(2026, 12, 3)
SETTLE = dt.date(2026, 12, 4)


def random_book(n: int, seed: int) -> list[tuple[Bond, Quote]]:
    rng = random.Random(seed)
    out = []
    for i in range(n):
        issue = dt.date(2006, 1, 1) + dt.timedelta(days=rng.randrange(0, 7300))
        maturity = max(issue, SETTLE) + dt.timedelta(days=rng.randrange(180, 365 * 30))
        bond = Bond(
            bond_id=f"BM{i:06d}",
            issue_date=issue,
            maturity_date=maturity,
            coupon_rate=Decimal(rng.randrange(0, 1500)) / 10000,
            frequency=rng.choice(
                [Frequency.SEMI_ANNUAL, Frequency.SEMI_ANNUAL, Frequency.ANNUAL, Frequency.QUARTERLY, Frequency.MONTHLY]
            ),
            day_count=rng.choice(list(DayCount)),
            business_day_convention=rng.choice(list(BusinessDayConvention)),
            end_of_month=rng.random() < 0.3,
            ex_coupon_days=rng.choice([0, 0, 0, 7]),
        )
        out.append(
            (
                bond,
                Quote(
                    bond_id=bond.bond_id,
                    trade_date=TRADE,
                    quote_type=QuoteType.CLEAN_PRICE,
                    value=Decimal(rng.randrange(8500, 11500)) / 100,
                ),
            )
        )
    return out


def percentiles(samples_s: list[float]) -> dict[str, float]:
    us = sorted(s * 1e6 for s in samples_s)

    def pct(p: float) -> float:
        return us[min(len(us) - 1, int(round(p / 100 * (len(us) - 1))))]

    return {
        "p50_us": round(pct(50), 1),
        "p95_us": round(pct(95), 1),
        "p99_us": round(pct(99), 1),
        "max_us": round(us[-1], 1),
        "mean_us": round(statistics.fmean(us), 1),
        "n": len(us),
    }


def timed(fn: Callable[[], object]) -> float:
    t0 = time.perf_counter()
    fn()
    return time.perf_counter() - t0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("benchmarks/results.json"))
    ap.add_argument("--quick", action="store_true", help="smaller workloads for CI smoke runs")
    args = ap.parse_args()
    scale = 0.1 if args.quick else 1.0
    n_scalar = int(5000 * scale)
    n_batch = int(20000 * scale)
    n_vec = int(100_000 * scale)

    engine = PricingEngine(HolidayCalendar())
    results: dict[str, object] = {}

    book = random_book(n_scalar, seed=23)
    # 1. Cold end-to-end quote -> analytics (schedule build + yield solve + risk), per bond.
    _build_schedule_cached.cache_clear()
    cold: list[float] = []
    priced: list[PricingResult] = []
    for b, q in book:
        t0 = time.perf_counter()
        r = engine.price(b, q)
        cold.append(time.perf_counter() - t0)
        priced.append(r)
    results["engine_price_cold_clean_quote"] = percentiles(cold)
    # 2. Warm (schedule cached), the steady state for intraday re-quotes.
    warm = [timed(lambda b=b, q=q: engine.price(b, q)) for b, q in book]
    results["engine_price_warm_clean_quote"] = percentiles(warm)
    iters = [r.solver_iterations for r in priced]
    results["yield_solver_iterations"] = {
        "mean": round(statistics.fmean(iters), 2),
        "max": max(iters),
        "tolerance": "1e-30 on yield",
    }

    # 3. Exact Decimal primitives on prebuilt profiles.
    profiles = [cashflow_profile(b, SETTLE, engine.calendar) for b, _ in book]
    ys = [r.yield_to_maturity for r in priced]
    results["decimal_price_from_yield"] = percentiles(
        [timed(lambda p=p, y=y: dirty_price_from_yield(p, y)) for p, y in zip(profiles, ys, strict=True)]
    )
    dirties = [r.dirty_price for r in priced]
    results["decimal_yield_from_price"] = percentiles(
        [timed(lambda p=p, d=d: yield_from_dirty_price(p, d)) for p, d in zip(profiles, dirties, strict=True)]
    )
    results["avg_cashflows_per_bond"] = round(statistics.fmean(len(p.amounts) for p in profiles), 1)

    # 4. Batch throughput through the engine, serial vs process pool (bit-identical outputs).
    big = random_book(n_batch, seed=99)
    _build_schedule_cached.cache_clear()
    t1 = timed(lambda: engine.price_batch(big, workers=1))
    serial_out = engine.price_batch(big, workers=1)
    workers = min(4, os.cpu_count() or 1)
    _build_schedule_cached.cache_clear()
    t0 = time.perf_counter()
    par_out = engine.price_batch(big, workers=workers, chunk_size=512)
    tp = time.perf_counter() - t0
    results["batch_engine"] = {
        "items": n_batch,
        "serial_items_per_s": round(n_batch / t1),
        "workers": workers,
        "parallel_items_per_s": round(n_batch / tp),
        "speedup": round(t1 / tp, 2),
        "parallel_equals_serial": par_out == serial_out,
    }

    # 5. NumPy vector path.
    vec_book = random_book(n_vec, seed=7)
    t0 = time.perf_counter()
    vprofiles = [cashflow_profile(b, SETTLE, engine.calendar) for b, _ in vec_book]
    matrix = CashflowMatrix.from_profiles(vprofiles)
    build_s = time.perf_counter() - t0
    rng = np.random.default_rng(11)
    y = rng.uniform(0.02, 0.12, size=n_vec)
    matrix.dirty_prices(y)  # warm-up
    reps = 5
    tprice = min(timed(lambda: matrix.dirty_prices(y)) for _ in range(reps))
    prices = matrix.dirty_prices(y)
    tsolve = min(timed(lambda: matrix.solve_yields(prices)) for _ in range(3))
    solved = matrix.solve_yields(prices)
    n_scen_bonds = min(10_000, n_vec)
    sub = CashflowMatrix(
        matrix.bond_ids[:n_scen_bonds],
        matrix.amounts[:n_scen_bonds],
        matrix.times[:n_scen_bonds],
        matrix.frequency[:n_scen_bonds],
    )
    shocks = np.linspace(-0.02, 0.02, 101)[:, None] + y[None, :n_scen_bonds]
    tscen = min(timed(lambda: sub.scenario_prices(shocks)) for _ in range(3))
    # Parity against the exact engine on a sample.
    idx = list(range(0, n_vec, max(1, n_vec // 1000)))
    rel = max(
        abs(prices[i] - float(dirty_price_from_yield(vprofiles[i], Decimal(float(y[i]))))) / prices[i] for i in idx
    )
    ydiff = max(abs(solved.yields[i] - y[i]) for i in idx)
    results["numpy_vector_path"] = {
        "bonds": n_vec,
        "matrix_shape": list(matrix.amounts.shape),
        "schedule_build_and_pack_s": round(build_s, 3),
        "price_bonds_per_s": round(n_vec / tprice),
        "price_batch_ms": round(tprice * 1e3, 2),
        "yield_solve_bonds_per_s": round(n_vec / tsolve),
        "yield_solve_ms": round(tsolve * 1e3, 2),
        "yield_solve_iterations": solved.iterations,
        "yield_solve_converged_pct": round(100 * solved.converged.mean(), 4),
        "scenario_grid": f"{n_scen_bonds} bonds x 101 shocks",
        "scenario_reprices_per_s": round(n_scen_bonds * 101 / tscen),
        "max_rel_price_error_vs_decimal": float(f"{rel:.3e}"),
        "max_abs_yield_roundtrip_error": float(f"{ydiff:.3e}"),
    }

    # 6. One-command demo wall time.
    t0 = time.perf_counter()
    subprocess.run(
        [sys.executable, "-m", "bondengine", "demo"],
        check=True,
        capture_output=True,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
    )
    results["cli_demo_wall_s"] = round(time.perf_counter() - t0, 3)

    results["environment"] = {
        "python": platform.python_version(),
        "numpy": np.__version__,
        "platform": platform.platform(),
        "processor": _cpu_model(),
        "logical_cpus": os.cpu_count(),
        "decimal_precision_digits": 50,
        "workload_seeds": {"scalar": 23, "batch": 99, "vector": 7},
        "quick_mode": args.quick,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))
    return 0


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


if __name__ == "__main__":
    raise SystemExit(main())
