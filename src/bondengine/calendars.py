"""Business-day calendars and date rolling.

Holidays are data, not code: they are loaded from a file
(``data/holidays.csv``) or passed in, so nothing here is hard-coded to one
market.
"""

from __future__ import annotations

import calendar as _cal
import csv
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum
from pathlib import Path


class BusinessDayConvention(str, Enum):
    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"

    @classmethod
    def parse(cls, text: str) -> "BusinessDayConvention":
        key = text.strip().upper().replace(" ", "_").replace("-", "_")
        try:
            return cls(key)
        except ValueError as exc:
            raise ValueError(f"unknown business-day convention: {text!r}") from exc


@dataclass(frozen=True)
class HolidayCalendar:
    """Weekends (Saturday, Sunday) plus an explicit set of holiday dates."""

    name: str = "WEEKENDS_ONLY"
    holidays: frozenset[date] = field(default_factory=frozenset)

    def is_business_day(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.holidays

    def adjust(self, d: date, convention: BusinessDayConvention) -> date:
        if convention is BusinessDayConvention.UNADJUSTED or self.is_business_day(d):
            return d
        if convention is BusinessDayConvention.PRECEDING:
            return self._step(d, -1)
        following = self._step(d, +1)
        if (
            convention is BusinessDayConvention.MODIFIED_FOLLOWING
            and following.month != d.month
        ):
            return self._step(d, -1)
        return following

    def add_business_days(self, d: date, n: int) -> date:
        if n < 0:
            raise ValueError("n must be >= 0")
        current = d
        for _ in range(n):
            current = self._step(current, +1)
        return current

    def _step(self, d: date, direction: int) -> date:
        current = d + timedelta(days=direction)
        # Bounded loop: no real calendar has a year of consecutive holidays.
        for _ in range(366):
            if self.is_business_day(current):
                return current
            current += timedelta(days=direction)
        raise ValueError(f"no business day within a year of {d}")

    @classmethod
    def from_csv(cls, path: str | Path, name: str) -> "HolidayCalendar":
        """Load holidays for ``name`` from a CSV with columns ``calendar,date``."""
        days: set[date] = set()
        with open(path, newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                if row["calendar"].strip().upper() == name.upper():
                    days.add(date.fromisoformat(row["date"].strip()))
        return cls(name=name.upper(), holidays=frozenset(days))


def add_months(d: date, months: int, end_of_month: bool = False) -> date:
    """Shift by whole months, clamping to the month's last day.

    With ``end_of_month`` set and ``d`` on a month end, the result is also a
    month end (so 28-Feb-2025 + 6M = 31-Aug-2025, not 28-Aug-2025).
    """
    total = d.year * 12 + (d.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = _cal.monthrange(year, month)[1]
    if end_of_month and d.day == _cal.monthrange(d.year, d.month)[1]:
        return date(year, month, last)
    return date(year, month, min(d.day, last))
