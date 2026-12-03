"""CSV loaders for term sheets, quotes, holidays, curves and bid books.

Each loader validates row by row and returns (good rows, row errors) so a single
malformed record never takes down a whole pricing run.
"""

from __future__ import annotations

import csv
import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from pydantic import ValidationError

from .curve import ZeroCurve
from .demand import Bid
from .models import Bond, Quote

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class RowError:
    source: str
    line: int
    message: str


def _read_numbered_rows(path: Path) -> list[tuple[int, dict[str, str]]]:
    """Rows with their 1-based physical line numbers; blank and '#' lines skipped."""
    with path.open(newline="", encoding="utf-8") as fh:
        kept = [(n, line) for n, line in enumerate(fh, start=1) if line.strip() and not line.lstrip().startswith("#")]
    if not kept:
        return []
    reader = csv.DictReader(line for _, line in kept)
    rows = [{k.strip(): (v or "").strip() for k, v in row.items() if k} for row in reader]
    return [(kept[i + 1][0], row) for i, row in enumerate(rows)]


def _read_rows(path: Path) -> list[dict[str, str]]:
    return [row for _, row in _read_numbered_rows(path)]


def _load(path: Path, build: Callable[[dict[str, str]], T]) -> tuple[list[tuple[int, T]], list[RowError]]:
    good: list[tuple[int, T]] = []
    errors: list[RowError] = []
    for line, row in _read_numbered_rows(path):
        clean = {k: v for k, v in row.items() if v != ""}
        try:
            good.append((line, build(clean)))
        except (ValidationError, ValueError, TypeError) as exc:
            msg = "; ".join(e["msg"] for e in exc.errors()) if isinstance(exc, ValidationError) else str(exc)
            errors.append(RowError(path.name, line, msg))
    return good, errors


def load_bonds(path: Path) -> tuple[list[Bond], list[RowError]]:
    rows, errors = _load(path, Bond.model_validate)
    seen: set[str] = set()
    unique: list[Bond] = []
    for line, bond in rows:
        if bond.bond_id in seen:
            errors.append(RowError(path.name, line, f"duplicate bond_id {bond.bond_id}"))
            continue
        seen.add(bond.bond_id)
        unique.append(bond)
    return unique, errors


def load_quotes(path: Path) -> tuple[list[Quote], list[RowError]]:
    rows, errors = _load(path, Quote.model_validate)
    return [quote for _, quote in rows], errors


def load_holidays(path: Path) -> list[dt.date]:
    return [dt.date.fromisoformat(r["date"]) for r in _read_rows(path)]


def load_curve(path: Path, as_of: dt.date) -> ZeroCurve:
    rows = _read_rows(path)
    return ZeroCurve.from_points(as_of, [(r["tenor_years"], r["zero_rate"]) for r in rows])


def load_bids(path: Path) -> tuple[list[Bid], list[RowError]]:
    rows, errors = _load(path, lambda r: Bid.of(r["price"], r["quantity"]))
    return [bid for _, bid in rows], errors
