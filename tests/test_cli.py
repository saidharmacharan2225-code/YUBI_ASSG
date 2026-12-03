from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from bondengine.cli import main
from bondengine.marketdata import load_bids

DATA = Path(__file__).resolve().parents[1] / "data"


def _price_args(*extra: str) -> list[str]:
    return ["price", "--bonds", str(DATA / "bonds.csv"), "--quotes", str(DATA / "quotes.csv"), *extra]


def test_demo_runs_end_to_end(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["demo", "--data-dir", str(DATA)]) == 0
    out = capsys.readouterr().out
    assert "PRICING RESULTS (10 priced, 2 rejected" in out
    assert "bonds.csv:15" in out  # physical line number of the broken term sheet
    assert "cut-off clean price      : 99.85" in out


def test_json_output_is_machine_readable(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(_price_args("--curve", str(DATA / "zero_curve.csv"), "--format", "json")) == 0
    payload = json.loads(capsys.readouterr().out)
    priced = [r for r in payload["results"] if "error" not in r]
    assert len(priced) == 10 and all("z_spread_bp" in r for r in priced)
    assert len(payload["input_errors"]) == 2 and payload["z_spread_errors"] == []
    for r in priced:  # strings preserve every digit of the Decimal results
        assert Decimal(r["dirty_price"]) == Decimal(r["clean_price"]) + Decimal(r["accrued_interest"])


def test_z_spread_failure_does_not_abort_pricing(capsys: pytest.CaptureFixture[str]) -> None:
    args = _price_args("--curve", str(DATA / "zero_curve.csv"), "--curve-date", "2027-06-01", "--format", "json")
    assert main(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert len([r for r in payload["results"] if "error" not in r]) == 10
    assert len(payload["z_spread_errors"]) == 10


def test_auction_cutoff_matches_independent_computation(capsys: pytest.CaptureFixture[str]) -> None:
    size = Decimal(10_000_000_000)
    bids, _ = load_bids(DATA / "auction_bids.csv")
    # Independent rule: highest price p such that total quantity bid at >= p covers the issue.
    expected = max(b.price for b in bids if sum(x.quantity for x in bids if x.price >= b.price) >= size)
    args = [
        "auction",
        "--bonds",
        str(DATA / "bonds.csv"),
        "--bond-id",
        "NEWISS-7.10-2035",
        "--bids",
        str(DATA / "auction_bids.csv"),
        "--issue-size",
        str(size),
        "--trade-date",
        "2026-12-03",
    ]
    assert main(args) == 0
    assert f"cut-off clean price      : {expected}" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args",
    [
        [
            "auction",
            "--bonds",
            str(DATA / "bonds.csv"),
            "--bond-id",
            "NOPE",
            "--bids",
            str(DATA / "auction_bids.csv"),
            "--issue-size",
            "100",
            "--trade-date",
            "2026-12-03",
        ],
        [
            "auction",
            "--bonds",
            str(DATA / "bonds.csv"),
            "--bond-id",
            "NEWISS-7.10-2035",
            "--bids",
            str(DATA / "auction_bids.csv"),
            "--issue-size",
            "abc",
            "--trade-date",
            "2026-12-03",
        ],
        [
            "auction",
            "--bonds",
            str(DATA / "bonds.csv"),
            "--bond-id",
            "NEWISS-7.10-2035",
            "--bids",
            str(DATA / "auction_bids.csv"),
            "--issue-size",
            "100",
            "--trade-date",
            "2026-01-01",
        ],
        ["price", "--bonds", "does-not-exist.csv", "--quotes", str(DATA / "quotes.csv")],
        ["demo", "--data-dir", "does-not-exist"],
    ],
    ids=["unknown-bond", "bad-issue-size", "trade-before-issue", "missing-file", "missing-data-dir"],
)
def test_bad_input_exits_2_with_a_message(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(args) == 2
    assert capsys.readouterr().err.startswith("error: ")


def test_auction_with_too_few_price_levels_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bids = tmp_path / "bids.csv"
    bids.write_text("price,quantity\n100.00,5000\n99.50,5000\n")
    args = [
        "auction",
        "--bonds",
        str(DATA / "bonds.csv"),
        "--bond-id",
        "NEWISS-7.10-2035",
        "--bids",
        str(bids),
        "--issue-size",
        "6000",
        "--trade-date",
        "2026-12-03",
    ]
    assert main(args) == 2
    assert "at least 3 distinct price levels" in capsys.readouterr().err
