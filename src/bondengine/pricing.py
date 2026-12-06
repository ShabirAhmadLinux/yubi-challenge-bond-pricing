"""Price, yield and risk for fixed-rate bonds.

Conventions (the "street" convention used by Excel's PRICE/YIELD, Bloomberg
YAS and most dealer systems):

* Yield is compounded ``frequency`` times a year.
* The settlement date sits inside a coupon period. ``w`` is the fraction of
  that period still to run: ``w = 1 - A / E`` where ``A`` is days from the
  period start to settlement and ``E`` is days in the period, both counted
  with the bond's own day-count rule.
* Cash flow ``k`` (0 = next coupon) is discounted by ``(1 + y/f) ** (w + k)``.
* When only the final cash flow remains, the market uses simple interest:
  ``dirty = CF / (1 + w * y / f)``.
* dirty price = clean price + accrued interest. Quotes are clean.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

from .bond import Bond, CashFlow, build_schedule
from .calendars import BusinessDayConvention, HolidayCalendar
from .daycount import DayCount, day_count_days, year_fraction

PRICE_TOLERANCE = 1e-12  # per 100 face, i.e. far below a paisa on a crore
MAX_ITERATIONS = 200
# Business sanity band for yields. Mathematically a bond can have a yield of
# -190%, but no real quote does; anything outside this band is a data error.
YIELD_MIN, YIELD_MAX = -0.5, 10.0


class PricingError(ValueError):
    """Raised when a request cannot be priced (bad dates, impossible price...)."""


@dataclass(frozen=True)
class Analytics:
    settlement_date: date
    clean_price: float
    dirty_price: float
    accrued_interest: float
    yield_to_maturity: float
    macaulay_duration: float  # years
    modified_duration: float  # % price change per 1.00 change in yield
    convexity: float
    dv01: float  # price change (per 100 face) for a 1 bp fall in yield
    yield_elasticity: float  # (dP/P) / (dy/y): % price change per 1% change in yield


@dataclass(frozen=True)
class _Position:
    """Where settlement falls in the schedule."""

    index: int  # first cash flow still to be received
    w: float  # fraction of the current period remaining, in (0, 1]
    accrued: float
    amounts: tuple[float, ...]  # remaining cash flows, per 100 face


def settlement_date(bond: Bond, trade_date: date, calendar: HolidayCalendar) -> date:
    """Trade date + n business days. T+0 on a holiday settles the next business day."""
    if bond.settlement_days == 0:
        return calendar.adjust(trade_date, BusinessDayConvention.FOLLOWING)
    return calendar.add_business_days(trade_date, bond.settlement_days)


def locate(bond: Bond, flows: list[CashFlow], settle: date) -> _Position:
    if settle < bond.issue_date:
        raise PricingError(f"settlement {settle} is before issue {bond.issue_date}")
    if settle >= bond.maturity_date:
        raise PricingError(f"settlement {settle} is on/after maturity {bond.maturity_date}")

    ends = [cf.accrual_end for cf in flows]
    index = bisect.bisect_right(ends, settle)  # first period ending strictly after settle
    cf = flows[index]

    accrued = 100.0 * bond.coupon_rate * year_fraction(
        bond.day_count, cf.accrual_start, settle, cf.reference_start, cf.accrual_end, bond.frequency
    )
    elapsed = day_count_days(bond.day_count, cf.reference_start, settle)
    period = day_count_days(bond.day_count, cf.reference_start, cf.accrual_end)
    w = 1.0 - elapsed / period
    if w <= 0.0:
        # 30/360 counts the 30th and 31st as the same day, so settling on the
        # 30th of a period ending on the 31st gives "0 days left" although a
        # real day remains. w = 0 would make price independent of yield (no
        # yield could be solved), so fall back to actual days for w.
        w = (cf.accrual_end - settle).days / (cf.accrual_end - cf.reference_start).days
    amounts = tuple(f.amount for f in flows[index:])
    return _Position(index=index, w=w, accrued=accrued, amounts=amounts)


def _price_and_derivatives(pos: _Position, y: float, f: int) -> tuple[float, float, float]:
    """Dirty price P(y) and its first and second derivatives."""
    if len(pos.amounts) == 1:
        cash = pos.amounts[0]
        r = pos.w / f
        base = 1.0 + r * y
        if base <= 0.0:
            raise PricingError("yield is below the valid range for this bond")
        return cash / base, -cash * r / base**2, 2.0 * cash * r * r / base**3

    base = 1.0 + y / f
    if base <= 0.0:
        raise PricingError("yield is below the valid range for this bond")
    log_base = math.log(base)
    pv, d1, d2 = [], [], []
    for k, cash in enumerate(pos.amounts):
        n = pos.w + k
        disc = cash * math.exp(-n * log_base)
        pv.append(disc)
        d1.append(-n / f * disc / base)
        d2.append(n * (n + 1) / (f * f) * disc / (base * base))
    return math.fsum(pv), math.fsum(d1), math.fsum(d2)


def _solve_decreasing(
    func: Callable[[float], tuple[float, float]],
    target: float,
    lower_limit: float,
    guess: float,
) -> float:
    """Solve func(x) = target for a strictly decreasing func on (lower_limit, inf).

    Newton's method for speed, kept inside a bracket that always contains the
    root; any Newton step that leaves the bracket is replaced by bisection.
    So the solver cannot diverge or oscillate, whatever the input.
    """
    hi = max(guess, 0.0) + 0.5
    for _ in range(60):
        if func(hi)[0] < target:
            break
        hi = hi * 2.0 + 1.0
    else:
        raise PricingError("price is too low to correspond to any yield")

    lo = min(guess, 0.0) - 0.01
    if lo <= lower_limit:
        lo = lower_limit + 0.5 * (min(guess, 0.0) - lower_limit)
    for step in range(1, 60):
        if func(lo)[0] > target:
            break
        lo = lower_limit + (lo - lower_limit) * 0.5
    else:
        raise PricingError("price is too high to correspond to any yield")

    x = guess if lo < guess < hi else 0.5 * (lo + hi)
    for _ in range(MAX_ITERATIONS):
        value, slope = func(x)
        gap = value - target
        if abs(gap) <= PRICE_TOLERANCE * max(1.0, abs(target)):
            return x
        if gap > 0.0:
            lo = x  # price too high -> yield must rise
        else:
            hi = x
        candidate = x - gap / slope if slope < 0.0 else None
        x = candidate if candidate is not None and lo < candidate < hi else 0.5 * (lo + hi)
        if hi - lo < 1e-15:
            return x
    raise PricingError("yield solver did not converge")


def dirty_price_from_yield(pos: _Position, y: float, f: int) -> float:
    return _price_and_derivatives(pos, y, f)[0]


def analytics_from_yield(bond: Bond, flows: list[CashFlow], settle: date, y: float) -> Analytics:
    pos = locate(bond, flows, settle)
    f = bond.frequency
    dirty, d1, d2 = _price_and_derivatives(pos, y, f)
    if dirty <= 0.0:
        raise PricingError("non-positive price")
    if len(pos.amounts) == 1:
        macaulay = pos.w / f
    else:
        base = 1.0 + y / f
        weighted = math.fsum(
            (pos.w + k) / f * cash * base ** -(pos.w + k) for k, cash in enumerate(pos.amounts)
        )
        macaulay = weighted / dirty
    modified = -d1 / dirty
    return Analytics(
        settlement_date=settle,
        clean_price=dirty - pos.accrued,
        dirty_price=dirty,
        accrued_interest=pos.accrued,
        yield_to_maturity=y,
        macaulay_duration=macaulay,
        modified_duration=modified,
        convexity=d2 / dirty,
        dv01=modified * dirty * 1e-4,
        yield_elasticity=-modified * y,
    )


def yield_from_clean_price(bond: Bond, flows: list[CashFlow], settle: date, clean: float) -> float:
    if not math.isfinite(clean) or clean <= 0.0:
        raise PricingError("clean price must be a positive finite number")
    pos = locate(bond, flows, settle)
    target = clean + pos.accrued
    f = bond.frequency
    lower = -f / pos.w if len(pos.amounts) == 1 else -float(f)
    y = _solve_decreasing(
        lambda y: _price_and_derivatives(pos, y, f)[:2],
        target,
        lower_limit=lower,
        guess=bond.coupon_rate,
    )
    if not (YIELD_MIN < y < YIELD_MAX):
        raise PricingError(f"implied yield {y:.4%} is outside the accepted range")
    return y


def analytics_from_clean_price(
    bond: Bond, flows: list[CashFlow], settle: date, clean: float
) -> Analytics:
    y = yield_from_clean_price(bond, flows, settle, clean)
    result = analytics_from_yield(bond, flows, settle, y)
    # Report the exact quoted clean price rather than the re-derived one.
    return Analytics(**{**result.__dict__, "clean_price": clean, "dirty_price": clean + result.accrued_interest})


# ---------------------------------------------------------------------------
# Curve-based valuation (market data: a zero-coupon yield curve)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ZeroCurve:
    """Continuously-compounded zero rates by tenor (years), linear in rate.

    Flat extrapolation beyond the first and last tenor.
    """

    tenors: tuple[float, ...]
    rates: tuple[float, ...]

    def __post_init__(self) -> None:
        if not self.tenors or len(self.tenors) != len(self.rates):
            raise ValueError("curve needs equal, non-empty tenor and rate lists")
        if any(b <= a for a, b in zip(self.tenors, self.tenors[1:])):
            raise ValueError("curve tenors must be strictly increasing")
        if any(t <= 0 for t in self.tenors):
            raise ValueError("curve tenors must be positive")
        if not all(math.isfinite(x) for x in (*self.tenors, *self.rates)):
            raise ValueError("curve tenors and rates must be finite numbers")
        if any(not (-0.5 < r < 1.0) for r in self.rates):
            raise ValueError("curve zero rates must be within (-50%, 100%)")

    def zero_rate(self, t: float) -> float:
        if t <= self.tenors[0]:
            return self.rates[0]
        if t >= self.tenors[-1]:
            return self.rates[-1]
        i = bisect.bisect_right(self.tenors, t)
        t0, t1 = self.tenors[i - 1], self.tenors[i]
        r0, r1 = self.rates[i - 1], self.rates[i]
        return r0 + (r1 - r0) * (t - t0) / (t1 - t0)


def _curve_terms(bond: Bond, flows: list[CashFlow], settle: date, curve: ZeroCurve):
    pos = locate(bond, flows, settle)
    terms = []
    for cf in flows[pos.index :]:
        t = year_fraction(DayCount.ACT_365F, settle, cf.payment_date)
        terms.append((t, curve.zero_rate(t), cf.amount))
    return pos, terms


def dirty_price_from_curve(
    bond: Bond, flows: list[CashFlow], settle: date, curve: ZeroCurve, spread: float = 0.0
) -> float:
    _, terms = _curve_terms(bond, flows, settle, curve)
    return math.fsum(cash * math.exp(-(z + spread) * t) for t, z, cash in terms)


def z_spread(
    bond: Bond, flows: list[CashFlow], settle: date, curve: ZeroCurve, clean: float
) -> float:
    """Constant spread over the zero curve that reproduces the quoted clean price."""
    pos, terms = _curve_terms(bond, flows, settle, curve)
    target = clean + pos.accrued

    def func(s: float) -> tuple[float, float]:
        pv = [cash * math.exp(-(z + s) * t) for t, z, cash in terms]
        return math.fsum(pv), -math.fsum(t * v for (t, _, _), v in zip(terms, pv))

    return _solve_decreasing(func, target, lower_limit=-1.0, guess=0.0)


def settlement_amount(dirty_price: float, face_amount: Decimal) -> Decimal:
    """Money to pay for ``face_amount`` of bonds, rounded to 2 dp, banker's rounding."""
    return (Decimal(repr(dirty_price)) * face_amount / Decimal(100)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_EVEN
    )


def schedule_for(bond: Bond, calendar: HolidayCalendar) -> list[CashFlow]:
    return build_schedule(bond, calendar)
