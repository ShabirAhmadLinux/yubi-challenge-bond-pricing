"""Reading term sheets, quotes and market data from CSV files.

Parsing is strict: a malformed row becomes an error record for that bond,
it never silently turns into a default value.
"""

from __future__ import annotations

import csv
import math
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


def _text(row: dict, name: str, default: str | None = None) -> str:
    """A required (or defaulted) field as stripped text; missing/blank is an error."""
    value = row.get(name)
    if value is None or not str(value).strip():
        if default is not None:
            return default
        raise ValueError(f"missing field {name!r}")
    return str(value).strip()


def _float(row: dict, name: str, default: str | None = None) -> float:
    text = _text(row, name, default)
    try:
        value = float(text)
    except ValueError as exc:
        raise ValueError(f"{name} is not a number: {text!r}") from exc
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {text!r}")
    return value


def _int(row: dict, name: str, default: str | None = None) -> int:
    text = _text(row, name, default)
    try:
        return int(text)
    except ValueError as exc:
        raise ValueError(f"{name} is not a whole number: {text!r}") from exc


def _date(row: dict, name: str) -> date:
    text = _text(row, name)
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{name} is not a YYYY-MM-DD date: {text!r}") from exc


def _bool(text: str) -> bool:
    value = text.strip().lower()
    if value in ("true", "1", "yes", "y"):
        return True
    if value in ("false", "0", "no", "n"):
        return False
    raise ValueError(f"not a boolean: {text!r}")


def parse_bond(row: dict[str, str]) -> Bond:
    return Bond(
        bond_id=_text(row, "bond_id"),
        coupon_rate=_float(row, "coupon_rate"),
        frequency=_int(row, "frequency"),
        issue_date=_date(row, "issue_date"),
        maturity_date=_date(row, "maturity_date"),
        day_count=DayCount.parse(_text(row, "day_count")),
        business_day_convention=BusinessDayConvention.parse(
            _text(row, "business_day_convention", "FOLLOWING")
        ),
        calendar_name=_text(row, "calendar", "WEEKENDS_ONLY").upper(),
        settlement_days=_int(row, "settlement_days", "1"),
        end_of_month=_bool(_text(row, "end_of_month", "true")),
        redemption=_float(row, "redemption", "100"),
    )


def parse_quote(row: dict[str, str]) -> Quote:
    quote_type = _text(row, "quote_type").upper()
    if quote_type not in QUOTE_TYPES:
        raise ValueError(f"quote_type must be one of {QUOTE_TYPES}")
    face_text = _text(row, "face_amount", "100")
    try:
        face = Decimal(face_text)
    except InvalidOperation as exc:
        raise ValueError(f"bad face_amount {face_text!r}") from exc
    if not face.is_finite() or face <= 0 or face > Decimal("1e15"):
        raise ValueError(f"face_amount must be a positive amount up to 1e15, got {face_text!r}")
    return Quote(
        bond_id=_text(row, "bond_id"),
        quote_type=quote_type,
        value=_float(row, "value"),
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
