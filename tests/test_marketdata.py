"""CSV loaders: row-level validation, physical line numbers, duplicates."""

from __future__ import annotations

from pathlib import Path

from bondengine.marketdata import load_bids, load_bonds, load_curve, load_holidays, load_quotes

DATA = Path(__file__).resolve().parents[1] / "data"

HEADER = (
    "bond_id,issue_date,maturity_date,coupon_rate,frequency,day_count,redemption,"
    "business_day_convention,end_of_month,first_coupon_date,settlement_days,ex_coupon_days\n"
)
ROW = "{id},2024-01-15,2034-01-15,0.07,2,30/360,100,UNADJUSTED,false,,1,0\n"


def test_bundled_sample_files_load() -> None:
    bonds, bond_errors = load_bonds(DATA / "bonds.csv")
    quotes, quote_errors = load_quotes(DATA / "quotes.csv")
    bids, bid_errors = load_bids(DATA / "auction_bids.csv")
    assert len(bonds) == 12 and [e.line for e in bond_errors] == [15]
    assert len(quotes) == 12 and [e.line for e in quote_errors] == [14]
    assert len(bids) == 40 and len(bid_errors) == 2
    assert len(load_holidays(DATA / "holidays_in.csv")) == 10


def test_comments_blank_lines_and_line_numbers(tmp_path: Path) -> None:
    f = tmp_path / "bonds.csv"
    f.write_text("# comment\n\n" + HEADER + ROW.format(id="OK-1") + "\n" + ROW.format(id="bad id"))
    bonds, errors = load_bonds(f)
    assert [b.bond_id for b in bonds] == ["OK-1"]
    assert len(errors) == 1 and errors[0].line == 6 and errors[0].source == "bonds.csv"


def test_duplicate_bond_id_reported_at_its_line(tmp_path: Path) -> None:
    f = tmp_path / "bonds.csv"
    f.write_text(HEADER + ROW.format(id="DUP-1") + ROW.format(id="DUP-1"))
    bonds, errors = load_bonds(f)
    assert len(bonds) == 1
    assert errors[0].line == 3 and "duplicate" in errors[0].message


def test_float_like_and_garbage_values_are_row_errors(tmp_path: Path) -> None:
    f = tmp_path / "quotes.csv"
    f.write_text(
        "bond_id,trade_date,quote_type,value\n"
        "A1,2026-12-03,YIELD,abc\n"
        "A1,2026-13-03,YIELD,0.05\n"
        "A1,2026-12-03,CLEAN,99\n"
        "A1,2026-12-03,YIELD,0.05\n"
    )
    quotes, errors = load_quotes(f)
    assert len(quotes) == 1 and [e.line for e in errors] == [2, 3, 4]


def test_empty_file_and_curve(tmp_path: Path) -> None:
    empty = tmp_path / "empty.csv"
    empty.write_text("# nothing here\n")
    assert load_bonds(empty) == ([], [])
    curve = load_curve(DATA / "zero_curve.csv", __import__("datetime").date(2026, 12, 3))
    assert len(curve.tenors) == 10 and list(curve.tenors) == sorted(curve.tenors)
