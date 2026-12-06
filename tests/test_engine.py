"""End-to-end batch engine: adversarial input, ordering and determinism."""

import csv
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from bondengine.engine import Job, price_batch
from bondengine.io import read_calendars, read_curve, read_rows

ROOT = Path(__file__).resolve().parents[1]
TRADE = date(2026, 12, 7)


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    out = tmp_path_factory.mktemp("sample")
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "generate_sample_data.py"),
         "--seed", "7", "--count", "3000", "--out", str(out)],
        check=True, capture_output=True,
    )
    job = Job(TRADE, read_calendars(out / "holidays.csv"), read_curve(out / "curve.csv"))
    return read_rows(out / "bonds.csv"), read_rows(out / "quotes.csv"), job


def test_every_quote_gets_exactly_one_result_in_input_order(sample):
    bonds, quotes, job = sample
    results = price_batch(bonds, quotes, job)
    assert len(results) == len(quotes)
    assert [r["bond_id"] for r in results] == [q["bond_id"].strip() for q in quotes]


def test_adversarial_rows_are_rejected_not_crashing(sample):
    bonds, quotes, job = sample
    results = price_batch(bonds, quotes, job)
    bad_ids = {"BAD_DAYCOUNT", "BAD_FREQ", "BAD_DATES", "MATURED", "NOT_ISSUED_YET",
               "BAD_CALENDAR", "GARBAGE_DATE", "NEG_COUPON", "UNKNOWN_BOND", ""}
    for r in results:
        if r["bond_id"] in bad_ids:
            assert r["status"] == "ERROR" and r["error"]
    # the generator appends 20 broken quotes; plus the duplicated bond's own quote
    assert sum(r["status"] == "ERROR" for r in results) == 21
    for r in results:
        if r["status"] == "OK":
            assert float(r["clean_price"]) > 0
            assert float(r["dirty_price"]) == pytest.approx(
                float(r["clean_price"]) + float(r["accrued_interest"]), abs=1e-9)


def test_quoted_yields_and_prices_agree_with_generator(sample):
    """Clean-price quotes were made from a yield; the engine must recover it."""
    bonds, quotes, job = sample
    results = price_batch(bonds, quotes, job)
    for q, r in zip(quotes, results):
        if r["status"] == "OK" and q["quote_type"] == "YIELD":
            assert float(r["yield_to_maturity"]) == pytest.approx(float(q["value"]), abs=1e-12)
        if r["status"] == "OK" and q["quote_type"] == "CLEAN_PRICE":
            assert float(r["clean_price"]) == pytest.approx(float(q["value"]), abs=1e-9)


def test_parallel_output_is_identical_to_sequential(sample):
    bonds, quotes, job = sample
    sequential = price_batch(bonds, quotes, job, workers=1)
    parallel = price_batch(bonds, quotes, job, workers=3, chunk_size=500)
    assert parallel == sequential


def test_cli_is_byte_for_byte_reproducible(tmp_path):
    data = tmp_path / "d"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_sample_data.py"),
                    "--seed", "11", "--count", "500", "--out", str(data)], check=True,
                   capture_output=True)
    outputs = []
    for n, workers in enumerate(("1", "2")):
        out = tmp_path / f"r{n}.csv"
        subprocess.run(
            [sys.executable, "-m", "bondengine", "price", "--bonds", str(data / "bonds.csv"),
             "--quotes", str(data / "quotes.csv"), "--curve", str(data / "curve.csv"),
             "--holidays", str(data / "holidays.csv"), "--trade-date", "2026-12-07",
             "--workers", workers, "--out", str(out)],
            check=True, capture_output=True, env={"PYTHONPATH": str(ROOT / "src")},
        )
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]
    rows = list(csv.DictReader(outputs[0].decode().splitlines()))
    assert len(rows) == 520


def test_settlement_amount_is_money_from_dirty_price(sample):
    bonds, quotes, job = sample
    for r in price_batch(bonds, quotes[:300], job):
        if r["status"] == "OK":
            expected = float(r["dirty_price"]) * float(r["face_amount"]) / 100
            assert float(r["settlement_amount"]) == pytest.approx(expected, abs=0.006)
