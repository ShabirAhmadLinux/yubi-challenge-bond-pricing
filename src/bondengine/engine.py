"""Batch pricing: term sheets + quotes + curve in, one result row per quote out.

Design rules:
* One bad row never stops the batch. It is reported with status ERROR.
* Output order equals input order, whatever the number of worker processes,
  so the same input always gives a byte-identical output file.
"""

from __future__ import annotations

import math
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date

from .bond import Bond, CashFlow, build_schedule
from .calendars import HolidayCalendar
from .io import Quote, parse_bond, parse_quote
from .pricing import (
    YIELD_MAX,
    YIELD_MIN,
    PricingError,
    ZeroCurve,
    analytics_from_clean_price,
    analytics_from_yield,
    dirty_price_from_curve,
    settlement_amount,
    settlement_date,
    z_spread,
)

RESULT_FIELDS = [
    "bond_id",
    "status",
    "error",
    "settlement_date",
    "clean_price",
    "accrued_interest",
    "dirty_price",
    "yield_to_maturity",
    "macaulay_duration",
    "modified_duration",
    "convexity",
    "dv01",
    "yield_elasticity",
    "face_amount",
    "settlement_amount",
    "curve_dirty_price",
    "z_spread_bp",
]


# Anything one malformed row can raise. ArithmeticError covers overflow,
# division by zero and decimal.InvalidOperation. Each is turned into an
# ERROR row for that quote so a single bad row can never stop the batch.
ROW_ERRORS = (ValueError, KeyError, TypeError, AttributeError, ArithmeticError)


@dataclass(frozen=True)
class Job:
    trade_date: date
    calendars: dict[str, HolidayCalendar]
    curve: ZeroCurve | None


def _fmt(x: float, places: int = 10) -> str:
    return f"{x:.{places}f}"


def price_one(
    bond: Bond, flows: list[CashFlow], quote: Quote, job: Job
) -> dict[str, str]:
    calendar = job.calendars.get(bond.calendar_name)
    if calendar is None:
        raise PricingError(f"unknown calendar {bond.calendar_name!r}")
    settle = settlement_date(bond, job.trade_date, calendar)
    if not math.isfinite(quote.value):
        raise PricingError("quote value is not a finite number")
    if quote.quote_type == "CLEAN_PRICE":
        a = analytics_from_clean_price(bond, flows, settle, quote.value)
    else:
        if not (YIELD_MIN < quote.value < YIELD_MAX):
            raise PricingError("yield quote outside the accepted range (-50%, 1000%)")
        a = analytics_from_yield(bond, flows, settle, quote.value)

    row = {
        "bond_id": bond.bond_id,
        "status": "OK",
        "error": "",
        "settlement_date": settle.isoformat(),
        "clean_price": _fmt(a.clean_price),
        "accrued_interest": _fmt(a.accrued_interest),
        "dirty_price": _fmt(a.dirty_price),
        "yield_to_maturity": _fmt(a.yield_to_maturity, 12),
        "macaulay_duration": _fmt(a.macaulay_duration),
        "modified_duration": _fmt(a.modified_duration),
        "convexity": _fmt(a.convexity),
        "dv01": _fmt(a.dv01, 12),
        "yield_elasticity": _fmt(a.yield_elasticity),
        "face_amount": str(quote.face_amount),
        "settlement_amount": str(settlement_amount(a.dirty_price, quote.face_amount)),
        "curve_dirty_price": "",
        "z_spread_bp": "",
    }
    if job.curve is not None:
        row["curve_dirty_price"] = _fmt(dirty_price_from_curve(bond, flows, settle, job.curve))
        row["z_spread_bp"] = _fmt(
            1e4 * z_spread(bond, flows, settle, job.curve, a.clean_price), 6
        )
    return row


def _error_row(bond_id: str, message: str) -> dict[str, str]:
    row = {name: "" for name in RESULT_FIELDS}
    row.update(bond_id=bond_id, status="ERROR", error=message)
    return row


def _price_chunk(args: tuple[list[dict], list[dict], Job]) -> list[dict[str, str]]:
    bond_rows, quote_rows, job = args
    bonds: dict[str, Bond | str] = {}
    flows: dict[str, list[CashFlow]] = {}
    for raw in bond_rows:
        bond_id = str(raw.get("bond_id") or "").strip()
        if bond_id in bonds:
            bonds[bond_id] = f"duplicate bond_id {bond_id!r} in term sheets"
            continue
        try:
            bond = parse_bond(raw)
            calendar = job.calendars.get(bond.calendar_name, HolidayCalendar())
            bonds[bond_id] = bond
            flows[bond_id] = build_schedule(bond, calendar)
        except ROW_ERRORS as exc:
            bonds[bond_id] = f"bad term sheet: {exc}"

    out = []
    for raw in quote_rows:
        bond_id = str(raw.get("bond_id") or "").strip()
        try:
            quote = parse_quote(raw)
            bond = bonds.get(bond_id)
            if bond is None:
                raise PricingError("no term sheet for this bond_id")
            if isinstance(bond, str):
                raise PricingError(bond)
            out.append(price_one(bond, flows[bond_id], quote, job))
        except ROW_ERRORS as exc:
            out.append(_error_row(bond_id, str(exc) or type(exc).__name__))
    return out


def price_batch(
    bond_rows: list[dict[str, str]],
    quote_rows: list[dict[str, str]],
    job: Job,
    workers: int = 1,
    chunk_size: int = 2000,
) -> list[dict[str, str]]:
    """Price every quote. Order of the output equals order of ``quote_rows``."""
    if workers <= 1 or len(quote_rows) <= chunk_size:
        return _price_chunk((bond_rows, quote_rows, job))

    by_id: dict[str, list[dict]] = {}
    for raw in bond_rows:
        by_id.setdefault(str(raw.get("bond_id") or "").strip(), []).append(raw)
    chunks = []
    for start in range(0, len(quote_rows), chunk_size):
        part = quote_rows[start : start + chunk_size]
        ids = {str(q.get("bond_id") or "").strip() for q in part}
        needed = [row for i in sorted(ids) for row in by_id.get(i, [])]
        chunks.append((needed, part, job))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_price_chunk, chunks))  # map keeps chunk order
    return [row for chunk in results for row in chunk]
