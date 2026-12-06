"""Day-count conventions.

A day-count convention turns two dates into a year fraction. Bonds use it
for two things: how much coupon has accrued since the last payment, and
(for ACT/ACT ICMA) how far through the current coupon period we are.

Every function here is pure: same dates in, same float out.
"""

from __future__ import annotations

import calendar
from datetime import date
from enum import Enum


class DayCount(str, Enum):
    ACT_360 = "ACT/360"
    ACT_365F = "ACT/365F"
    THIRTY_360_US = "30/360"  # US (NASD / bond basis), used by US corporates
    THIRTY_E_360 = "30E/360"  # Eurobond basis
    ACT_ACT_ISDA = "ACT/ACT-ISDA"
    ACT_ACT_ICMA = "ACT/ACT-ICMA"  # US Treasuries, most government bonds

    @classmethod
    def parse(cls, text: str) -> "DayCount":
        key = text.strip().upper().replace(" ", "")
        aliases = {
            "ACT/360": cls.ACT_360,
            "A/360": cls.ACT_360,
            "ACT/365": cls.ACT_365F,
            "ACT/365F": cls.ACT_365F,
            "ACT/365FIXED": cls.ACT_365F,
            "30/360": cls.THIRTY_360_US,
            "30/360US": cls.THIRTY_360_US,
            "30U/360": cls.THIRTY_360_US,
            "30E/360": cls.THIRTY_E_360,
            "ACT/ACT-ISDA": cls.ACT_ACT_ISDA,
            "ACT/ACTISDA": cls.ACT_ACT_ISDA,
            "ACT/ACT-ICMA": cls.ACT_ACT_ICMA,
            "ACT/ACTICMA": cls.ACT_ACT_ICMA,
            "ACT/ACT": cls.ACT_ACT_ICMA,
        }
        if key not in aliases:
            raise ValueError(f"unknown day-count convention: {text!r}")
        return aliases[key]


def _is_last_day_of_feb(d: date) -> bool:
    return d.month == 2 and d.day == calendar.monthrange(d.year, 2)[1]


def _thirty_360_days(start: date, end: date, us: bool) -> int:
    d1, d2 = start.day, end.day
    if us:
        # 30/360 US (ISDA 2006 4.16(f) "Bond Basis" with the SIA February rule).
        if _is_last_day_of_feb(start) and _is_last_day_of_feb(end):
            d2 = 30
        if _is_last_day_of_feb(start):
            d1 = 30
        if d2 == 31 and d1 >= 30:
            d2 = 30
        if d1 == 31:
            d1 = 30
    else:
        d1 = min(d1, 30)
        d2 = min(d2, 30)
    return (
        360 * (end.year - start.year)
        + 30 * (end.month - start.month)
        + (d2 - d1)
    )


def day_count_days(convention: DayCount, start: date, end: date) -> int:
    """Number of 'days' between two dates under the convention's counting rule."""
    if convention in (DayCount.THIRTY_360_US, DayCount.THIRTY_E_360):
        return _thirty_360_days(start, end, us=convention is DayCount.THIRTY_360_US)
    return (end - start).days


def year_fraction(
    convention: DayCount,
    start: date,
    end: date,
    period_start: date | None = None,
    period_end: date | None = None,
    frequency: int | None = None,
) -> float:
    """Year fraction between ``start`` and ``end``.

    ACT/ACT-ICMA needs the reference coupon period that contains the interval
    and the coupon frequency; the other conventions ignore those arguments.
    """
    if end < start:
        return -year_fraction(convention, end, start, period_start, period_end, frequency)
    if start == end:
        return 0.0

    if convention is DayCount.ACT_360:
        return (end - start).days / 360.0
    if convention is DayCount.ACT_365F:
        return (end - start).days / 365.0
    if convention in (DayCount.THIRTY_360_US, DayCount.THIRTY_E_360):
        return day_count_days(convention, start, end) / 360.0
    if convention is DayCount.ACT_ACT_ISDA:
        return _act_act_isda(start, end)
    if convention is DayCount.ACT_ACT_ICMA:
        if period_start is None or period_end is None or not frequency:
            raise ValueError("ACT/ACT-ICMA needs the reference period and frequency")
        period_days = (period_end - period_start).days
        return (end - start).days / (frequency * period_days)
    raise ValueError(f"unsupported convention {convention}")


def _act_act_isda(start: date, end: date) -> float:
    """Split the interval by calendar year; each piece is divided by that year's length."""
    if start.year == end.year:
        return (end - start).days / (366.0 if calendar.isleap(start.year) else 365.0)
    first = (date(start.year + 1, 1, 1) - start).days / (
        366.0 if calendar.isleap(start.year) else 365.0
    )
    last = (end - date(end.year, 1, 1)).days / (366.0 if calendar.isleap(end.year) else 365.0)
    return first + (end.year - start.year - 1) + last
