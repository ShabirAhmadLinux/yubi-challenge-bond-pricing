"""Reading term sheets, quotes and market data from CSV files.

Parsing is strict: a malformed row becomes an error record for that bond,
it never silently turns into a default value.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .bond import Bond
from .calendars import BusinessDayConvention, HolidayCalendar
from .daycount import DayCount
from .pricing import ZeroCurve

QUOTE_TYPES = ("CLEAN_PRICE", "YIELD")


@dataclass(frozen=True)
class Quote:
    bond_id: str
    quote_type: str  # CLEAN_PRICE (per 100 face) or YIELD (decimal)
    value: float
    face_amount: Decimal  # face value held, in rupees


def _bool(text: str) -> bool:
    value = text.strip().lower()
    if value in ("true", "1", "yes", "y"):
        return True
    if value in ("false", "0", "no", "n", ""):
        return False
    raise ValueError(f"not a boolean: {text!r}")


def parse_bond(row: dict[str, str]) -> Bond:
    return Bond(
        bond_id=row["bond_id"].strip(),
        coupon_rate=float(row["coupon_rate"]),
        frequency=int(row["frequency"]),
        issue_date=date.fromisoformat(row["issue_date"].strip()),
        maturity_date=date.fromisoformat(row["maturity_date"].strip()),
        day_count=DayCount.parse(row["day_count"]),
        business_day_convention=BusinessDayConvention.parse(
            row.get("business_day_convention") or "FOLLOWING"
        ),
        calendar_name=(row.get("calendar") or "WEEKENDS_ONLY").strip().upper(),
        settlement_days=int(row.get("settlement_days") or 1),
        end_of_month=_bool(row.get("end_of_month") or "true"),
        redemption=float(row.get("redemption") or 100.0),
    )


def parse_quote(row: dict[str, str]) -> Quote:
    quote_type = row["quote_type"].strip().upper()
    if quote_type not in QUOTE_TYPES:
        raise ValueError(f"quote_type must be one of {QUOTE_TYPES}")
    try:
        face = Decimal(row.get("face_amount") or "100")
    except InvalidOperation as exc:
        raise ValueError(f"bad face_amount {row.get('face_amount')!r}") from exc
    if face <= 0:
        raise ValueError("face_amount must be positive")
    return Quote(
        bond_id=row["bond_id"].strip(),
        quote_type=quote_type,
        value=float(row["value"]),
        face_amount=face,
    )


def read_rows(path: str | Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def read_curve(path: str | Path) -> ZeroCurve:
    rows = read_rows(path)
    rows.sort(key=lambda r: float(r["tenor_years"]))
    return ZeroCurve(
        tenors=tuple(float(r["tenor_years"]) for r in rows),
        rates=tuple(float(r["zero_rate"]) for r in rows),
    )


def read_calendars(path: str | Path | None) -> dict[str, HolidayCalendar]:
    calendars = {"WEEKENDS_ONLY": HolidayCalendar()}
    if path is None:
        return calendars
    names = {r["calendar"].strip().upper() for r in read_rows(path)}
    for name in names:
        calendars[name] = HolidayCalendar.from_csv(path, name)
    return calendars
