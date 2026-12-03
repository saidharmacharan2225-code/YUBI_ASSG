"""Command-line interface: `python -m bondengine {price,auction,demo}`."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

from .calendar import HolidayCalendar
from .curve import ZeroCurve, z_spread
from .demand import demand_curve, fit_constant_elasticity, uniform_price_cutoff, yield_elasticity_of_demand
from .engine import PricingEngine, PricingFailure, to_jsonable
from .marketdata import load_bids, load_bonds, load_curve, load_holidays, load_quotes
from .models import PricingResult, Quote, QuoteType
from .numeric import quantize, to_decimal
from .pricing import PricingError


def _engine(holidays: Path | None) -> PricingEngine:
    if holidays is None:
        return PricingEngine()
    return PricingEngine(HolidayCalendar.from_dates(holidays.stem.upper(), load_holidays(holidays)))


def _fmt(d: Decimal, places: int) -> str:
    return f"{d:.{places}f}"


def _table(rows: list[list[str]], header: list[str]) -> str:
    widths = [max(len(header[i]), *(len(r[i]) for r in rows)) if rows else len(header[i]) for i in range(len(header))]
    line = "+".join("-" * (w + 2) for w in widths)
    out = [" | ".join(h.ljust(w) for h, w in zip(header, widths, strict=True)), line]
    out += [
        " | ".join(c.ljust(w) if i == 0 else c.rjust(w) for i, (c, w) in enumerate(zip(r, widths, strict=True)))
        for r in rows
    ]
    return "\n".join(out)


def cmd_price(args: argparse.Namespace) -> int:
    engine = _engine(args.holidays)
    bonds, bond_errors = load_bonds(args.bonds)
    quotes, quote_errors = load_quotes(args.quotes)
    by_id = {b.bond_id: b for b in bonds}
    pairs = []
    orphan = []
    for q in quotes:
        if q.bond_id in by_id:
            pairs.append((by_id[q.bond_id], q))
        else:
            orphan.append(PricingFailure(q.bond_id, "UnknownBond", "quote references unknown bond_id"))
    t0 = time.perf_counter()
    outcomes = engine.price_batch(pairs, workers=args.workers) + orphan
    elapsed = time.perf_counter() - t0

    # Z-spread is optional; a failure for one bond is reported, never fatal.
    zs: dict[int, Decimal] = {}
    z_errors: list[str] = []
    if args.curve is not None and pairs:
        curve: ZeroCurve = load_curve(args.curve, args.curve_date or pairs[0][1].trade_date)
        for i, (bond, _) in enumerate(pairs):  # outcomes[i] belongs to pairs[i]
            out = outcomes[i]
            if isinstance(out, PricingResult):
                try:
                    zs[i] = z_spread(engine.profile(bond, out.settlement_date), curve, out.dirty_price)
                except PricingError as exc:
                    z_errors.append(f"{bond.bond_id}: z-spread not computed: {exc}")

    if args.format == "json":
        payload = []
        for i, o in enumerate(outcomes):
            item = to_jsonable(o)
            if i in zs:
                item["z_spread_bp"] = str(quantize(zs[i] * 10000, Decimal("1e-6")))
            payload.append(item)
        errors = [asdict(e) for e in bond_errors + quote_errors]
        print(json.dumps({"results": payload, "input_errors": errors, "z_spread_errors": z_errors}, indent=2))
        return 0

    header = [
        "bond_id",
        "settle",
        "clean",
        "accrued",
        "dirty",
        "ytm %",
        "mod dur",
        "convexity",
        "dv01",
        "elast",
        "z bp",
    ]
    rows: list[list[str]] = []
    failures: list[PricingFailure] = []
    for i, o in enumerate(outcomes):
        if isinstance(o, PricingFailure):
            failures.append(o)
            continue
        rows.append(
            [
                o.bond_id,
                o.settlement_date.isoformat(),
                _fmt(o.clean_price, 6),
                _fmt(o.accrued_interest, 6),
                _fmt(o.dirty_price, 6),
                _fmt(o.yield_to_maturity * 100, 6),
                _fmt(o.modified_duration, 4),
                _fmt(o.convexity, 3),
                _fmt(o.dv01, 6),
                _fmt(o.price_yield_elasticity, 4),
                _fmt(zs[i] * 10000, 2) if i in zs else "-",
            ]
        )
    print(f"\nPRICING RESULTS ({len(rows)} priced, {len(failures)} rejected, {elapsed * 1000:.1f} ms)\n")
    print(_table(rows, header))
    if failures or bond_errors or quote_errors or z_errors:
        print("\nREJECTED INPUTS (each rejection affects only its own row)")
        for e in bond_errors + quote_errors:
            print(f"  {e.source}:{e.line}: {e.message}")
        for f in failures:
            print(f"  {f.bond_id}: {f.error_type}: {f.message}")
    for message in z_errors:
        print(f"  {message}")
    return 0


def cmd_auction(args: argparse.Namespace) -> int:
    engine = _engine(args.holidays)
    bonds, _ = load_bonds(args.bonds)
    bond = next((b for b in bonds if b.bond_id == args.bond_id), None)
    if bond is None:
        raise ValueError(f"unknown bond {args.bond_id}")
    size = to_decimal(args.issue_size)
    bids, bid_errors = load_bids(args.bids)
    outcome = uniform_price_cutoff(bids, size)
    fit = fit_constant_elasticity(demand_curve(bids))
    q = Quote(
        bond_id=bond.bond_id, trade_date=args.trade_date, quote_type=QuoteType.CLEAN_PRICE, value=outcome.cutoff_price
    )
    res = engine.price(bond, q)
    ye = yield_elasticity_of_demand(fit.elasticity, res.price_yield_elasticity)
    print(f"\nPRIMARY AUCTION / BOOK-BUILD: {bond.bond_id}, issue size {size:,}")
    print(f"  bids accepted            : {len(bids)} ({len(bid_errors)} rejected)")
    print(f"  cut-off clean price      : {outcome.cutoff_price}")
    print(f"  cut-off yield            : {res.yield_to_maturity * 100:.6f} %")
    print(f"  bid-to-cover             : {outcome.bid_to_cover:.4f}x")
    print(f"  pro-rata fill at cut-off : {outcome.pro_rata_fill_at_cutoff * 100:.4f} %")
    fit_quality = f"(R^2 {fit.r_squared:.4f}, n={fit.n_points})"
    print(f"  price elasticity (eps)   : {fit.elasticity:.4f} +/- {fit.std_error:.4f} {fit_quality}")
    print(f"  price-yield elasticity   : {res.price_yield_elasticity:.6f}")
    print(f"  yield elast. of demand   : {ye:.6f}  (% demand change per 1% change in yield)")
    for shift_bp in (-5, 5):
        shifted = Quote(
            bond_id=bond.bond_id,
            trade_date=args.trade_date,
            quote_type=QuoteType.YIELD,
            value=res.yield_to_maturity + Decimal(shift_bp) / 10000,
        )
        p2 = engine.price(bond, shifted).clean_price
        dq = (float(p2 / outcome.cutoff_price) ** fit.elasticity - 1.0) * 100
        print(f"  => cut-off yield {shift_bp:+d} bp (clean {p2:.4f}): modelled demand {dq:+.2f} %")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    data: Path = args.data_dir
    if not (data / "bonds.csv").is_file():
        raise ValueError(f"sample data not found in {data.resolve()} (run from the repository root or pass --data-dir)")
    base = argparse.Namespace(
        bonds=data / "bonds.csv",
        quotes=data / "quotes.csv",
        holidays=data / "holidays_in.csv",
        curve=data / "zero_curve.csv",
        curve_date=None,
        format="table",
        workers=1,
    )
    cmd_price(base)
    auction = argparse.Namespace(
        bonds=data / "bonds.csv",
        holidays=data / "holidays_in.csv",
        bond_id="NEWISS-7.10-2035",
        bids=data / "auction_bids.csv",
        issue_size="10000000000",
        trade_date=dt.date(2026, 12, 3),
    )
    return cmd_auction(auction)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bondengine", description="Deterministic bond pricing engine")
    sub = p.add_subparsers(dest="command", required=True)

    pr = sub.add_parser("price", help="price bonds from quotes")
    pr.add_argument("--bonds", type=Path, required=True)
    pr.add_argument("--quotes", type=Path, required=True)
    pr.add_argument("--holidays", type=Path)
    pr.add_argument("--curve", type=Path)
    pr.add_argument("--curve-date", type=dt.date.fromisoformat)
    pr.add_argument("--format", choices=["table", "json"], default="table")
    pr.add_argument("--workers", type=int, default=1)
    pr.set_defaults(func=cmd_price)

    au = sub.add_parser("auction", help="cut-off and demand elasticity for a new issue")
    au.add_argument("--bonds", type=Path, required=True)
    au.add_argument("--bond-id", required=True)
    au.add_argument("--bids", type=Path, required=True)
    au.add_argument("--issue-size", required=True)
    au.add_argument("--trade-date", type=dt.date.fromisoformat, required=True)
    au.add_argument("--holidays", type=Path)
    au.set_defaults(func=cmd_auction)

    de = sub.add_parser("demo", help="run the bundled sample end to end")
    de.add_argument("--data-dir", type=Path, default=Path("data"))
    de.set_defaults(func=cmd_demo)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (ValueError, ArithmeticError, OSError) as exc:  # bad input: a message, not a traceback
        print(f"error: {exc}", file=sys.stderr)
        return 2
