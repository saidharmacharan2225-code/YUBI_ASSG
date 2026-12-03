"""NumPy batch pricing: the high-throughput path for scenario and portfolio runs.

Cash-flow schedules are built once with the exact Decimal engine, then packed
into dense, zero-padded ``(n_bonds, max_flows)`` float64 matrices. Pricing many
yields or yield scenarios is then a handful of fused array operations. Parity
with the Decimal engine is asserted by the test-suite (relative error < 1e-11);
any element the vector solver fails to converge is reported so callers can fall
back to the exact solver rather than emit a wrong number.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from .pricing import CashflowProfile

F64 = NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class VectorSolveResult:
    yields: F64
    converged: NDArray[np.bool_]
    iterations: int


@dataclass(frozen=True, slots=True)
class CashflowMatrix:
    bond_ids: tuple[str, ...]
    amounts: F64  # (n, m), zero padded
    times: F64  # (n, m), coupon periods, zero padded
    frequency: F64  # (n,)

    @classmethod
    def from_profiles(cls, profiles: Sequence[CashflowProfile]) -> CashflowMatrix:
        if not profiles:
            raise ValueError("no profiles")
        n = len(profiles)
        m = max(len(p.amounts) for p in profiles)
        amounts = np.zeros((n, m), dtype=np.float64)
        times = np.zeros((n, m), dtype=np.float64)
        for i, p in enumerate(profiles):
            k = len(p.amounts)
            amounts[i, :k] = [float(a) for a in p.amounts]
            times[i, :k] = [float(t) for t in p.times]
        return cls(
            bond_ids=tuple(p.bond_id for p in profiles),
            amounts=amounts,
            times=times,
            frequency=np.array([p.frequency for p in profiles], dtype=np.float64),
        )

    def __len__(self) -> int:
        return int(self.amounts.shape[0])

    def _log_base(self, yields: F64) -> F64:
        x = np.asarray(yields, dtype=np.float64) / self.frequency
        if np.any(x <= -1.0):
            raise ValueError("yield at or below -frequency")
        return np.log1p(x)

    def dirty_prices(self, yields: F64) -> F64:
        """Dirty prices for yields of shape (n,) or scenario grids of shape (s, n)."""
        lb = self._log_base(yields)
        df = np.exp(-self.times * lb[..., None])
        prices: F64 = np.einsum("...ij,ij->...i", df, self.amounts)
        return prices

    def scenario_prices(self, yield_grid: F64, *, max_elements: int = 4_000_000) -> F64:
        """Reprice an (s, n) grid of yield scenarios in memory-bounded chunks.

        A naive broadcast materialises s * n * m float64s (10k bonds x 101 shocks x 360
        flows = 2.9 GB); chunking caps the working set at ``max_elements`` per temporary.
        """
        grid = np.asarray(yield_grid, dtype=np.float64)
        if grid.ndim != 2 or grid.shape[1] != len(self):
            raise ValueError("yield_grid must have shape (scenarios, n_bonds)")
        per_scenario = self.amounts.size
        step = max(1, max_elements // max(per_scenario, 1))
        out = np.empty(grid.shape, dtype=np.float64)
        for i in range(0, grid.shape[0], step):
            out[i : i + step] = self.dirty_prices(grid[i : i + step])
        return out

    def solve_yields(self, dirty: F64, *, tol: float = 1e-13, max_iter: int = 100) -> VectorSolveResult:
        """Vectorised safeguarded Newton with active-set compaction.

        Converged rows leave the working set, so late iterations only touch the few
        slow bonds instead of re-pricing the whole book. Rows that cannot be bracketed
        (non-positive or absurd prices) are reported via ``converged=False``.
        """
        target = np.asarray(dirty, dtype=np.float64)
        n = len(self)
        f_all = self.frequency
        lo_all = -0.5 * f_all
        hi_all = np.ones(n)
        for _ in range(12):
            too_low = self.dirty_prices(hi_all) >= target
            if not too_low.any():
                break
            hi_all = np.where(too_low, hi_all * 2.0, hi_all)
        bracketed = (target > 0) & (self.dirty_prices(lo_all) > target) & (self.dirty_prices(hi_all) < target)

        # Seed: yield of the single cash flow equivalent to the whole bond.
        total = self.amounts.sum(axis=1)
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            tbar = (self.amounts * self.times).sum(axis=1) / total
            seed = f_all * (np.power(total / target, 1.0 / tbar) - 1.0)
        seed = np.where(np.isfinite(seed), seed, 0.05)

        yields = np.full(n, np.nan)
        converged = np.zeros(n, dtype=bool)
        active = np.flatnonzero(bracketed)
        lo, hi = lo_all[active], hi_all[active]
        y = np.clip(seed[active], lo + 1e-12, hi - 1e-12)
        iterations = 0
        while active.size > 0 and iterations < max_iter:
            iterations += 1
            amounts, times, freq, tgt = self.amounts[active], self.times[active], f_all[active], target[active]
            lb = np.log1p(y / freq)
            pv = amounts * np.exp(-times * lb[:, None])
            price = pv.sum(axis=1)
            slope = -(times * pv).sum(axis=1) / (freq * np.exp(lb))
            err = price - tgt
            lo = np.where(err > 0, y, lo)
            hi = np.where(err < 0, y, hi)
            with np.errstate(divide="ignore", invalid="ignore"):
                cand = y - err / slope
            bad = ~np.isfinite(cand) | (cand <= lo) | (cand >= hi)
            cand = np.where(bad, 0.5 * (lo + hi), cand)
            done = (np.abs(cand - y) <= tol * (1.0 + np.abs(y))) | (err == 0)
            yields[active[done]] = cand[done]
            converged[active[done]] = True
            keep = ~done
            active, y, lo, hi = active[keep], cand[keep], lo[keep], hi[keep]
        return VectorSolveResult(yields=yields, converged=converged, iterations=iterations)
