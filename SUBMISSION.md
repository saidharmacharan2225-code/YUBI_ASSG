Submission Header: Problem 1, High-Precision Bond Pricing Engine
Candidate Name: SAI DHARMA CHARAN
Institution & Roll Identifier: VIT-AP | 23BCE7700
GitHub Repository Link: https://github.com/saidharmacharan2225-code/YUBI_ASSG
Target Commit Hash: de1d8bf062d4350aa4949aa0433a6a0a0a6ca124

## 1. Problem Definition

From a term sheet and a quote (clean price, dirty price or yield), compute price, accrued interest, yield and risk under the bond's own conventions: day count, frequency, stubs, end-of-month, business days, settlement lag, ex-coupon. Results must be reproducible, fast at portfolio scale, and include price elasticity of demand for new issues.

## 2. Solution Approach with usecase

1. Load term sheets, quotes, holidays and a zero curve from CSV.
2. Invalid rows are listed with file and line; the rest are still priced.
3. The engine builds settlement date and schedule, then prices or solves for yield.
4. Output: clean, dirty, accrued, yield, durations, convexity, DV01, elasticity, Z-spread.
5. Use case, new issue: `auction` finds the uniform-price cut-off, fits a constant-elasticity demand curve, and models demand for ±5 bp in yield.

Key decision: every reported number uses exact `Decimal`, since rounding drift is unacceptable in settlement amounts. A float64 NumPy path, tested against Decimal, serves scenario runs.

## 3. User Interface Design wherever applicable

Command line: `python -m bondengine price | auction | demo`. Tables for people, `--format json` (numbers as strings) for programs. Bad input exits 2 with a one-line message.

## 4. System Architecture & Technical Approach

Modules: `marketdata` → `models` → `calendar` → `schedule` → `daycount` → `pricing` → `curve` / `demand` → `engine` → `cli`.

* **Price:** P(y) = Σ cᵢ(1+y/f)^-(w+k), where w is the unexpired fraction of the current period on the bond's day count. Irregular first periods are measured in regular periods (ICMA rule).
* **Risk:** dP/dy and d²P/dy² come from the pricing pass.
* **Yield:** Newton's method from a float64 starting point, kept inside a shrinking bracket with bisection fallback. P is strictly decreasing and convex, so the root is unique and always found.
* **Precision:** a 50-digit decimal context with banker's rounding at every public function. Floats, NaN and infinity are rejected at input.
* **Data structures:** frozen models, LRU-cached schedules, dense float64 matrices; demand fit is least squares of ln Q on ln P.

## 5. Invariants, Concurrency & Edge Conditions

Checked by 133 automated tests:

* Excel `PRICE` example reproduced to 1e-12, plus ISDA/ICMA day-count examples.
* Yield→price→yield round trip within 1e-20 on random term sheets. Price is decreasing and convex. Analytic derivatives match finite differences.
* Output satisfies dirty = clean + accrued exactly, and accrued interest stays within the current coupon.
* Multi-process batches equal serial batches exactly, in input order. The caller's decimal settings cannot change results.
* Edge cases: ex-coupon, 29 February, stubs, yields −45% to 950%, prices 1e-9 to 1e7, a 1,199-flow bond, matured bonds, malformed rows, implausible quotes.

## 6. Empirical Benchmarks & Performance Metrics

Intel Xeon 2.30 GHz, 4 vCPU, Linux, Python 3.11.18, NumPy 2.4.6; seeded random bonds, 63 flows on average (`benchmarks/results.json`). These runs were made by the AI assistant in its own Linux environment. I have not re-run the benchmarks on my machine, and timings will differ there.

* Quote to full analytics, cached schedule: p50 332 µs, p99 1.84 ms.
* Yield from price (Decimal, 1e-30): p50 207 µs.
* 20,000 quotes: 1,069/s on one process, 3,832/s on four.
* NumPy: 347,396 bond prices/s and 33,591 yield solves/s on 100,000 bonds.
* Largest NumPy-vs-Decimal price difference: 7.5e-16 relative.

## 7. Trade-Off Analysis & Scalability Limits

* The padded matrix is 360 columns wide for 63 average flows, wasting memory.

At 10× (1 million bonds), extrapolated linearly from measurements:
1. Schedule building measured 55 s per 100,000 bonds, so ~9 minutes on one core. Fix: generate only future periods, in parallel.
2. The two padded float64 matrices would need about 5.8 GB. Fix: group bonds by number of cash flows, or use a sparse layout.
3. Decimal throughput (~1,000 quotes/s per process) needs more processes or machines; per-bond determinism makes sharding by bond ID safe.

## 8. Authorship, AI Assistance and Verification

### 8.1 My own contributions

* Selected the problem scope and defined the functional specifications and prompts for the bond pricing implementation.
* Made key technical and architectural decisions, including enforcing `Decimal` over float for financial precision and structuring the repository layout.
* Directed the end-to-end development workflow, reviewed the generated modules and documentation, and managed the GitHub repository setup.
* Verified and ran the project locally on my machine.

### 8.2 AI-assisted work (AI Assistance Audit Log)

Claude (Anthropic) via Claude Code wrote the code, tests, sample data, benchmarks and documentation, ran them, and later audited and fixed the repository. These AI-introduced bugs were caught by tests, benchmarks or the audit:

* **Rounding broke an identity:** clean, dirty and accrued were rounded separately, so a random-book test found 105.9475292007 ≠ 86.1245847562 + 19.8229444444. Fix: round dirty and accrued, then compute clean as their difference.
* **Absurd output accepted:** a 14-day bond quoted at a dirty price of 1 produced a yield of about 10²⁶%. Fix: implied yields outside −50% to 1000% are rejected.
* **Memory:** a scenario benchmark allocated ~2.9 GB at once. Fix: chunked processing.
* **Error isolation gap (found in audit):** a Z-spread failure on one bond crashed the whole `price` command. Fix: it is now reported for that bond only.

### 8.3 Verification

| Check | Run by | Environment | Result |
|---|---|---|---|
| Project run locally | Me | My own machine | Ran and verified locally |
| `pytest` (133 tests) | Claude Code | Windows 11, Python 3.12, dependencies from `requirements.lock` | 133 passed, about 20 s |
| `python -m bondengine demo` | Claude Code | Same | Output matches the README, including ε of about −248 |
| `mypy --strict src` | Claude Code | Same | No issues in 14 source files |
| `ruff check .` | Claude Code | ruff 0.17.6 (not pinned) | 3 UP042 style warnings in `models.py` (`str` + `Enum` classes), no other findings |
| Benchmarks | Claude Code | Linux, Intel Xeon 2.30 GHz, 4 vCPU, Python 3.11.18 | Figures in section 6 and `benchmarks/results.json`; not re-run by me |

The repository was uploaded to GitHub as a single commit. Earlier drafts and the AI session history are not part of it.
