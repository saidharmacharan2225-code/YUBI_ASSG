# Bond Pricing Engine (Yubi Engineering Campus Challenge, Problem 1)

This project prices fixed-coupon bonds from term sheets and market quotes. For each
quote it returns the clean and dirty price, accrued interest, yield to maturity,
Macaulay and modified duration, convexity, DV01, price-yield elasticity and,
optionally, the Z-spread over a zero curve. A second command estimates the price
elasticity of demand for a new issue from a book of bids.

All money and rate arithmetic uses Python's `decimal` module with a fixed
50-digit context, so the same inputs always give the same digits. No network
access or API keys are needed.

## Quick start

Requires Python 3.11, 3.12 or 3.13 and `make`. Run from the repository root.

```bash
make install   # creates .venv and installs the hash-pinned dependencies from requirements.lock
make run       # prices data/quotes.csv and runs the auction example (about 0.3 s)
make test      # runs the test suite (133 tests, about 20 s)
make benchmark # writes benchmarks/results.json (about 2 minutes)
```

Docker (needs internet access to pull the base image and packages from PyPI):

```bash
docker build -t yubi-bondengine .   # the build also runs the test suite
docker run --rm yubi-bondengine     # runs the same demo as `make run`
```

## Usage

```bash
# Price a set of quotes; add --format json for machine-readable output
PYTHONPATH=src .venv/bin/python -m bondengine price \
    --bonds data/bonds.csv --quotes data/quotes.csv \
    --holidays data/holidays_in.csv --curve data/zero_curve.csv

# Auction cut-off and demand elasticity for a new issue
PYTHONPATH=src .venv/bin/python -m bondengine auction \
    --bonds data/bonds.csv --bond-id NEWISS-7.10-2035 \
    --bids data/auction_bids.csv --issue-size 10000000000 --trade-date 2026-12-03
```

Input files are CSV. Lines starting with `#` are ignored. The files in `data/` show
every column. Rates are decimal fractions (`0.0712` means 7.12%) and prices are per
100 of face value. A row that fails validation is reported with its file and line
number and does not stop the other rows from being priced. Bad command-line input
exits with status 2 and a one-line `error:` message.

## How it works

```mermaid
flowchart LR
    CSV[CSV files] --> MD[marketdata.py: parse and validate rows]
    MD --> EN[engine.py: PricingEngine]
    EN --> CAL[calendar.py: business days, settlement date]
    EN --> SCH[schedule.py: coupon periods, cached per bond]
    SCH --> DC[daycount.py: year fractions]
    EN --> PR[pricing.py: price, yield, risk]
    PR --> CU[curve.py: Z-spread]
    PR --> VEC[vectorized.py: NumPy batch pricing]
    EN --> DEM[demand.py: auction cut-off, elasticity]
    EN --> CLI[cli.py: table or JSON]
```

For one quote:

1. The settlement date is the trade date plus `settlement_days` business days on the
   holiday calendar.
2. The coupon schedule is generated backwards from maturity. Only the first period
   can be irregular (a short or long stub). Payment dates are adjusted for business
   days and accrual dates are not.
3. Accrued interest is the coupon times the elapsed fraction of the current period,
   measured with the bond's day count. Within the ex-coupon window, accrued interest
   is negative and the next coupon is excluded.
4. A remaining cash flow `k` periods after the next coupon is discounted by
   `(1 + y/f)^-(w + k)`, where `w` is the unexpired fraction of the current period.
   This is the standard street convention. The Excel `PRICE` example is reproduced
   to 1e-12.
5. For a price quote, the yield is found with Newton's method, starting from a
   float64 estimate and kept inside a bracket with a bisection fallback. Price is
   strictly decreasing and convex in yield, so the solution is unique.
6. Duration, convexity and DV01 come from the same pass that computes the price.
   Results are rounded once, at the end. Clean price is derived as dirty minus
   accrued, so `dirty = clean + accrued` holds exactly in the output.

Supported conventions:

* Day counts: ACT/360, ACT/365F, ACT/ACT-ISDA, ACT/ACT-ICMA, 30/360 (ISDA Bond Basis), 30E/360.
* Frequencies: annual, semi-annual, quarterly, monthly.
* Business-day rules: unadjusted, following, modified following, preceding.
* Schedule options: end-of-month rule, explicit first coupon date, redemption other than 100, ex-coupon days.

| Module | Purpose |
|---|---|
| `numeric.py` | Fixed decimal context, conversion that rejects floats, NaN and infinity, output rounding |
| `models.py` | Pydantic models for term sheets, quotes and results, with all input validation |
| `calendar.py` | Holiday calendar, business-day adjustment, month arithmetic without day drift |
| `daycount.py` | Year fractions for the six conventions |
| `schedule.py` | Coupon periods, stubs, payment dates |
| `pricing.py` | Cash flows from settlement, price from yield, yield from price, risk measures |
| `curve.py` | Zero curve (linear interpolation of continuously compounded rates), curve price, Z-spread |
| `vectorized.py` | Float64 matrix pricing for many bonds or yield scenarios, with a vectorised yield solver |
| `demand.py` | Demand curve from bids, uniform-price cut-off, constant-elasticity fit (log-log least squares) |
| `engine.py` | Ties the above together, isolates per-quote errors, optional multi-process batches |
| `cli.py` | The `price`, `auction` and `demo` commands |

### Price elasticity of demand

`auction` sorts the bids by price and finds the cut-off: the highest price at which
total demand covers the issue size. Bids exactly at the cut-off are filled pro rata.
It then fits `ln Q = a + ε ln P` to the cumulative demand curve, where ε is the
percentage change in demand per 1% change in price. Using the bond's price-yield
elasticity, it reports the modelled demand change for a ±5 bp move in the cut-off
yield.

The sample bid book is synthetic and tightly clustered around par, so its fitted ε
is large (about −248). The fit's R² and standard error are printed so the reader
can judge it.

## Tests

`make test` runs 133 tests. Hypothesis runs with a fixed seed, so every run explores the same cases.

* **Reference values:** Excel `PRICE` (to 1e-12) and `YIELD` (to 5e-8, because Excel's example price is itself rounded), ISDA and ICMA day-count examples, and par-bond and zero-coupon closed forms.
* **Properties over random term sheets:** yield→price→yield round trip within 1e-20; price strictly decreasing and convex in yield; analytic derivatives agree with finite differences; accrued interest within the current coupon; schedules contiguous; NumPy results agree with the Decimal results.
* **Engine:** a 4-process batch gives identical results to a serial one, in input order; results do not depend on the caller's decimal context; one bad row never affects the others.
* **Adversarial inputs:** extreme yields and prices, a 1,199-flow bond, floats, NaN, infinity, misaligned first coupon dates, matured bonds, implausible quotes (implied yield outside −50% to 1000% is rejected), and a 3,000-bond random book.
* **CSV loaders and CLI:** line numbers, duplicates, bad values, JSON output, and the exit code and message for each kind of bad input.

Lint and type checks are configured in `pyproject.toml`; neither tool is a project dependency. `mypy --strict src` passes. `ruff check` (version 0.17.6, not pinned) reports 3 UP042 style warnings in `models.py`, where enum classes inherit from both `str` and `Enum`.

## Benchmarks

`benchmarks/run_benchmarks.py` generates random bonds from fixed seeds and writes
`benchmarks/results.json`. The figures below were measured by the AI assistant in its own
environment (4-vCPU Intel Xeon @ 2.30 GHz, Linux, Python 3.11.18) and have not been
re-run on another machine:

| Measurement | Result |
|---|---|
| Clean-price quote to full analytics, schedule cached (p50 / p99) | 332 µs / 1.84 ms |
| Same, first time the bond is seen (p50 / p99) | 513 µs / 3.44 ms |
| Yield from price, Decimal, to 1e-30 (p50 / p99) | 207 µs / 1.27 ms |
| Batch of 20,000 quotes, 1 process / 4 processes | 1,069 / 3,832 per second |
| NumPy pricing, 100,000 bonds | 347,396 bonds per second |
| NumPy yield solve, 100,000 bonds | 33,591 bonds per second, all converged |
| NumPy vs Decimal, largest relative price difference | 7.5e-16 |

Bonds in this workload average 63 remaining cash flows. Timings vary between
machines and runs.

## Limitations

* Fixed-coupon bullet bonds only. Callable, floating-rate, amortising and inflation-linked bonds are not supported.
* 30/360 is the ISDA Bond Basis rule. It does not apply the February end-of-month adjustments of the US (NASD) variant.
* The ex-coupon window is counted in calendar days before the unadjusted coupon date.
* The zero curve uses linear interpolation and is not bootstrapped from market instruments.
* The holiday calendar and all sample data are illustrative.
* Pricing a bond for the first time builds its full coupon schedule from the issue date, which dominates cold-start cost for old monthly bonds.

## Repository layout

```
├── README.md, SUBMISSION.md, Dockerfile, Makefile, pyproject.toml, requirements.lock
├── src/bondengine/    the package
├── tests/            pytest and Hypothesis tests
├── data/             sample term sheets, quotes, holidays, zero curve and bids
└── benchmarks/       benchmark script and the latest results.json
```
