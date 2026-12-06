"""Garbage in must never crash the batch: it must come back as ERROR rows."""

import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bondengine import Bond, DayCount, HolidayCalendar, ZeroCurve, settlement_date
from bondengine.engine import Job, price_batch
from bondengine.io import read_calendars

ROOT = Path(__file__).resolve().parents[1]
JOB = Job(date(2026, 12, 7), read_calendars(None), ZeroCurve((1.0, 10.0), (0.06, 0.065)))
GOOD = {"bond_id": "G", "coupon_rate": "0.07", "frequency": "2", "issue_date": "2020-01-15",
        "maturity_date": "2030-01-15", "day_count": "30/360"}
BOND_FIELDS = ["bond_id", "coupon_rate", "frequency", "issue_date", "maturity_date", "day_count",
               "business_day_convention", "calendar", "settlement_days", "end_of_month", "redemption"]
QUOTE_FIELDS = ["bond_id", "quote_type", "value", "face_amount"]

# Plausible-looking junk plus real values, so fuzzing reaches deep code paths.
cell = st.one_of(
    st.none(),
    st.text(max_size=12),
    st.sampled_from(["G", "nan", "inf", "-inf", "1e999", "0", "-1", "2", "12", "0.07", "99.5",
                     "2020-01-15", "2030-02-29", "30/360", "ACT/ACT", "CLEAN_PRICE", "YIELD",
                     "sNaN", "Infinity", "1e15", "true", "MODIFIED_FOLLOWING"]),
)


@settings(max_examples=300, deadline=None)
@given(
    st.lists(st.fixed_dictionaries({k: cell for k in BOND_FIELDS}), max_size=4),
    st.lists(st.fixed_dictionaries({k: cell for k in QUOTE_FIELDS}), min_size=1, max_size=6),
)
def test_fuzzed_rows_never_crash_the_batch(bad_bonds, bad_quotes):
    quotes = bad_quotes + [{"bond_id": "G", "quote_type": "CLEAN_PRICE", "value": "98"}]
    results = price_batch([GOOD, *bad_bonds], quotes, JOB)
    assert len(results) == len(quotes)
    for r in results:
        assert r["status"] in ("OK", "ERROR")
        assert (r["status"] == "ERROR") == bool(r["error"])


@pytest.mark.parametrize(
    "override",
    [{"redemption": "nan"}, {"redemption": "inf"}, {"coupon_rate": "nan"},
     {"day_count": None}, {"maturity_date": None}, {"frequency": "2.5"}],
)
def test_non_finite_or_missing_term_sheet_fields_are_rejected(override):
    bond = {**GOOD, "bond_id": "X", **override}
    [r] = price_batch([bond], [{"bond_id": "X", "quote_type": "YIELD", "value": "0.07"}], JOB)
    assert r["status"] == "ERROR"


@pytest.mark.parametrize("face", ["nan", "inf", "Infinity", "sNaN", "1e999999", "-0", "abc"])
def test_bad_face_amounts_are_rejected(face):
    [r] = price_batch([GOOD], [{"bond_id": "G", "quote_type": "YIELD", "value": "0.07",
                                "face_amount": face}], JOB)
    assert r["status"] == "ERROR"


def test_t_plus_zero_on_a_holiday_rolls_forward():
    cal = HolidayCalendar("H", frozenset({date(2026, 12, 25)}))
    bond = Bond("Z", 0.07, 2, date(2020, 1, 15), date(2030, 1, 15), DayCount.THIRTY_360_US,
                settlement_days=0)
    assert settlement_date(bond, date(2026, 12, 25), cal) == date(2026, 12, 28)


@pytest.mark.parametrize("rates", [(0.06, float("nan")), (0.06, float("inf")), (0.06, 5.0)])
def test_bad_curves_are_rejected(rates):
    with pytest.raises(ValueError):
        ZeroCurve((1.0, 10.0), rates)


def test_cli_reports_bad_market_data_cleanly(tmp_path):
    (tmp_path / "b.csv").write_text(",".join(GOOD) + "\n" + ",".join(GOOD.values()) + "\n")
    (tmp_path / "q.csv").write_text("bond_id,quote_type,value\nG,YIELD,0.07\n")
    (tmp_path / "c.csv").write_text("tenor_years,zero_rate\n1,0.06\n1,0.07\n")  # duplicate tenor
    proc = subprocess.run(
        [sys.executable, "-m", "bondengine", "price", "--bonds", str(tmp_path / "b.csv"),
         "--quotes", str(tmp_path / "q.csv"), "--curve", str(tmp_path / "c.csv"),
         "--trade-date", "2026-12-07", "--out", str(tmp_path / "o.csv")],
        capture_output=True, text=True, env={"PYTHONPATH": str(ROOT / "src")},
    )
    assert proc.returncode == 2
    assert "cannot run" in proc.stderr and "Traceback" not in proc.stderr
