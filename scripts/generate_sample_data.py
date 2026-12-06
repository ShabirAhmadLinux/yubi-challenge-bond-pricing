"""Generate a reproducible sample book of bonds, quotes and market data.

    python scripts/generate_sample_data.py --seed 42 --count 10000 --out data/sample

The data is synthetic (not real securities). It mixes Indian-market style
G-sec and corporate term sheets, deliberately awkward dates (month ends,
29 February, settlement on a coupon date, short first coupons) and about 1%
deliberately broken rows so the run also shows how bad input is rejected.
"""

from __future__ import annotations

import argparse
import csv
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bondengine import (  # noqa: E402
    HolidayCalendar,
    analytics_from_yield,
    build_schedule,
    settlement_date,
)
from bondengine.io import parse_bond, read_calendars  # noqa: E402

TRADE_DATE = date(2026, 12, 7)

# Synthetic zero curve, continuously compounded. Shape only resembles an
# upward-sloping INR curve; it is not market data.
CURVE = [(0.25, 0.0545), (0.5, 0.0552), (1, 0.0565), (2, 0.0585), (3, 0.0598),
         (5, 0.0615), (7, 0.0628), (10, 0.0640), (15, 0.0655), (20, 0.0662), (30, 0.0670)]

# Fixed-date Indian public holidays only. A production deployment would load
# the exchange's published holiday list for each year instead.
FIXED_HOLIDAYS = [(1, 26), (5, 1), (8, 15), (10, 2), (12, 25)]

STYLES = [
    # (weight, day_count, frequency, bdc, calendar, eom)
    (35, "30/360", 2, "UNADJUSTED", "IN_FIXED", "false"),  # G-sec style
    (25, "ACT/365F", 1, "FOLLOWING", "IN_FIXED", "false"),  # corporate (SEBI ACT/365)
    (15, "ACT/ACT-ICMA", 2, "FOLLOWING", "WEEKENDS_ONLY", "true"),  # Treasury style
    (10, "ACT/360", 4, "MODIFIED_FOLLOWING", "IN_FIXED", "true"),
    (10, "30E/360", 1, "FOLLOWING", "WEEKENDS_ONLY", "false"),
    (5, "ACT/ACT-ISDA", 12, "MODIFIED_FOLLOWING", "WEEKENDS_ONLY", "true"),
]

BOND_FIELDS = ["bond_id", "coupon_rate", "frequency", "issue_date", "maturity_date",
               "day_count", "business_day_convention", "calendar", "settlement_days",
               "end_of_month", "redemption"]
QUOTE_FIELDS = ["bond_id", "quote_type", "value", "face_amount"]


def _random_date(rng: random.Random, start: date, end: date) -> date:
    return start + timedelta(days=rng.randrange((end - start).days))


def _bond_row(rng: random.Random, i: int) -> dict[str, str]:
    weights = [s[0] for s in STYLES]
    _, dc, freq, bdc, cal, eom = rng.choices(STYLES, weights)[0]
    issue = _random_date(rng, date(2008, 1, 1), date(2026, 11, 30))
    years = rng.choice([1, 2, 3, 5, 7, 10, 10, 15, 20, 30, 40])
    earliest = max(TRADE_DATE + timedelta(days=10), issue + timedelta(days=60))
    latest = max(issue + timedelta(days=int(365.25 * years)), earliest + timedelta(days=400))
    maturity = _random_date(rng, earliest, latest)
    kind = rng.random()
    if kind < 0.05:  # month-end bonds
        maturity = (maturity.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    elif kind < 0.07:  # 29 February maturities
        leap = [y for y in range(maturity.year, maturity.year + 8) if y % 4 == 0][0]
        maturity = date(leap, 2, 29)
    elif kind < 0.10:  # trade settles exactly on a coupon date
        maturity = date(TRADE_DATE.year + rng.randint(1, 20), TRADE_DATE.month, 8)
    coupon = 0.0 if rng.random() < 0.05 else round(rng.uniform(0.04, 0.12), 4)
    return {
        "bond_id": f"SYN{i:06d}",
        "coupon_rate": f"{coupon}",
        "frequency": str(freq),
        "issue_date": issue.isoformat(),
        "maturity_date": maturity.isoformat(),
        "day_count": dc,
        "business_day_convention": bdc,
        "calendar": cal,
        "settlement_days": rng.choice(["0", "1", "1", "1", "2"]),
        "end_of_month": eom,
        "redemption": "100",
    }


def _zero(t: float) -> float:
    if t <= CURVE[0][0]:
        return CURVE[0][1]
    for (t0, r0), (t1, r1) in zip(CURVE, CURVE[1:]):
        if t <= t1:
            return r0 + (r1 - r0) * (t - t0) / (t1 - t0)
    return CURVE[-1][1]


def _broken_rows(rng: random.Random, bonds: list[dict]) -> tuple[list[dict], list[dict]]:
    """Adversarial input: every one of these must come back as status ERROR."""
    good = bonds[0]["bond_id"]
    bad_bonds = [
        {**bonds[1], "bond_id": "BAD_DAYCOUNT", "day_count": "ACT/999"},
        {**bonds[1], "bond_id": "BAD_FREQ", "frequency": "3"},
        {**bonds[1], "bond_id": "BAD_DATES", "maturity_date": "2010-01-01", "issue_date": "2020-01-01"},
        {**bonds[1], "bond_id": "MATURED", "issue_date": "2015-01-01", "maturity_date": "2026-12-01"},
        {**bonds[1], "bond_id": "NOT_ISSUED_YET", "issue_date": "2027-06-01", "maturity_date": "2032-06-01"},
        {**bonds[1], "bond_id": "BAD_CALENDAR", "calendar": "MARS"},
        {**bonds[1], "bond_id": "GARBAGE_DATE", "issue_date": "31/02/2020"},
        {**bonds[1], "bond_id": "NEG_COUPON", "coupon_rate": "-0.05"},
        {**bonds[2]},  # duplicate bond_id with a conflicting copy
    ]
    bad_bonds[-1]["coupon_rate"] = "0.5"
    bad_quotes = [
        {"bond_id": good, "quote_type": "CLEAN_PRICE", "value": "-5", "face_amount": "100000"},
        {"bond_id": good, "quote_type": "CLEAN_PRICE", "value": "0", "face_amount": "100000"},
        {"bond_id": good, "quote_type": "CLEAN_PRICE", "value": "nan", "face_amount": "100000"},
        {"bond_id": good, "quote_type": "CLEAN_PRICE", "value": "inf", "face_amount": "100000"},
        {"bond_id": good, "quote_type": "CLEAN_PRICE", "value": "1e12", "face_amount": "100000"},
        {"bond_id": good, "quote_type": "YIELD", "value": "-0.9", "face_amount": "100000"},
        {"bond_id": good, "quote_type": "SPREAD", "value": "0.01", "face_amount": "100000"},
        {"bond_id": good, "quote_type": "CLEAN_PRICE", "value": "abc", "face_amount": "100000"},
        {"bond_id": good, "quote_type": "CLEAN_PRICE", "value": "99", "face_amount": "-1"},
        {"bond_id": "UNKNOWN_BOND", "quote_type": "CLEAN_PRICE", "value": "99", "face_amount": "100000"},
        {"bond_id": "", "quote_type": "CLEAN_PRICE", "value": "99", "face_amount": "100000"},
    ] + [
        {"bond_id": b["bond_id"], "quote_type": "CLEAN_PRICE", "value": "99.5", "face_amount": "100000"}
        for b in bad_bonds
    ]
    return bad_bonds, bad_quotes


def generate(seed: int, count: int, out: Path) -> None:
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)

    with open(out / "holidays.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(["calendar", "date"])
        for year in range(2005, 2081):
            for month, day in FIXED_HOLIDAYS:
                writer.writerow(["IN_FIXED", date(year, month, day).isoformat()])
    calendars = read_calendars(out / "holidays.csv")

    with open(out / "curve.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(["tenor_years", "zero_rate"])
        writer.writerows(CURVE)

    bonds = [_bond_row(rng, i) for i in range(count)]
    quotes = []
    for row in bonds:
        bond = parse_bond(row)
        cal = calendars.get(bond.calendar_name, HolidayCalendar())
        settle = settlement_date(bond, TRADE_DATE, cal)
        t = (bond.maturity_date - settle).days / 365.0
        y = _zero(t) + rng.uniform(0.002, 0.03)  # credit spread 20-300 bp
        face = str(rng.choice([100000, 500000, 1000000, 2500000, 10000000]))
        if rng.random() < 0.5:
            quotes.append({"bond_id": bond.bond_id, "quote_type": "YIELD",
                           "value": f"{y:.6f}", "face_amount": face})
        else:
            clean = analytics_from_yield(bond, build_schedule(bond, cal), settle, y).clean_price
            quotes.append({"bond_id": bond.bond_id, "quote_type": "CLEAN_PRICE",
                           "value": f"{clean:.4f}", "face_amount": face})

    bad_bonds, bad_quotes = _broken_rows(rng, bonds)
    for path, fields, rows in ((out / "bonds.csv", BOND_FIELDS, bonds + bad_bonds),
                               (out / "quotes.csv", QUOTE_FIELDS, quotes + bad_quotes)):
        with open(path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    print(f"wrote {len(bonds) + len(bad_bonds)} term sheets and "
          f"{len(quotes) + len(bad_quotes)} quotes to {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--count", type=int, default=10000)
    parser.add_argument("--out", default="data/sample")
    a = parser.parse_args()
    generate(a.seed, a.count, Path(a.out))
