"""Term sheet and cash-flow schedule.

Prices, coupons and accrued interest are all quoted per 100 of face value,
which is how the bond market quotes them. Conversion to money happens only
at the very end (``settlement_amount`` in ``pricing.py``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

from .calendars import BusinessDayConvention, HolidayCalendar, add_months
from .daycount import DayCount, year_fraction

VALID_FREQUENCIES = (1, 2, 4, 12)


@dataclass(frozen=True)
class Bond:
    """A fixed-rate bullet bond, as written on its term sheet."""

    bond_id: str
    coupon_rate: float  # annual, as a decimal: 0.0725 means 7.25%
    frequency: int  # coupons per year: 1, 2, 4 or 12
    issue_date: date
    maturity_date: date
    day_count: DayCount
    business_day_convention: BusinessDayConvention = BusinessDayConvention.FOLLOWING
    calendar_name: str = "WEEKENDS_ONLY"
    settlement_days: int = 1  # T+1 is the Indian market standard
    end_of_month: bool = True
    redemption: float = 100.0  # paid at maturity, per 100 face

    def __post_init__(self) -> None:
        problems = []
        if not self.bond_id:
            problems.append("bond_id is empty")
        if self.frequency not in VALID_FREQUENCIES:
            problems.append(f"frequency must be one of {VALID_FREQUENCIES}")
        if not math.isfinite(self.coupon_rate) or not (0.0 <= self.coupon_rate < 1.0):
            problems.append("coupon_rate must be in [0, 1)")
        if self.maturity_date <= self.issue_date:
            problems.append("maturity_date must be after issue_date")
        if not math.isfinite(self.redemption) or not (0.0 < self.redemption <= 1000.0):
            problems.append("redemption must be in (0, 1000] per 100 face")
        if not (0 <= self.settlement_days <= 10):
            problems.append("settlement_days must be in [0, 10]")
        if problems:
            raise ValueError(f"invalid bond {self.bond_id!r}: " + "; ".join(problems))

    @property
    def months_per_period(self) -> int:
        return 12 // self.frequency


@dataclass(frozen=True)
class CashFlow:
    accrual_start: date  # unadjusted; equals issue_date for the first period
    accrual_end: date  # unadjusted
    reference_start: date  # start of the regular ("quasi") period ending at accrual_end
    payment_date: date  # business-day adjusted
    coupon: float  # per 100 face
    principal: float  # per 100 face (non-zero only at maturity)

    @property
    def amount(self) -> float:
        return self.coupon + self.principal


def build_schedule(bond: Bond, calendar: HolidayCalendar) -> list[CashFlow]:
    """Generate the coupon schedule backwards from maturity.

    Rolling backwards keeps every period regular except possibly the first,
    which becomes a short stub when the issue date is off-cycle. Accrual uses
    unadjusted dates (the usual bond convention); only the payment date is
    moved to a business day.
    """
    step = bond.months_per_period
    eom = bond.end_of_month and _is_month_end(bond.maturity_date)

    # Every roll is measured from maturity (not from the previous date), so a
    # 30th or 31st never drifts down to the 28th after passing February.
    ends: list[date] = []
    k = 0
    while True:
        end = add_months(bond.maturity_date, -step * k, end_of_month=eom)
        if end <= bond.issue_date:
            first_reference_start = end  # regular start of the (maybe short) first period
            break
        ends.append(end)
        k += 1
    ends.reverse()

    flows: list[CashFlow] = []
    for i, end in enumerate(ends):
        reference_start = first_reference_start if i == 0 else ends[i - 1]
        start = bond.issue_date if i == 0 else ends[i - 1]
        fraction = year_fraction(
            bond.day_count, start, end, reference_start, end, bond.frequency
        )
        coupon = 100.0 * bond.coupon_rate * fraction
        principal = bond.redemption if end == bond.maturity_date else 0.0
        flows.append(
            CashFlow(
                accrual_start=start,
                accrual_end=end,
                reference_start=reference_start,
                payment_date=calendar.adjust(end, bond.business_day_convention),
                coupon=coupon,
                principal=principal,
            )
        )
    return flows


def _is_month_end(d: date) -> bool:
    return (d + timedelta(days=1)).month != d.month
