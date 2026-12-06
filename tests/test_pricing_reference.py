"""Exact numerical parity with independent references.

* Microsoft Excel documentation examples for PRICE and YIELD (basis 0 = 30/360).
* Closed-form results any textbook gives (par bonds, zero-coupon bonds).
"""

from datetime import date
from decimal import Decimal

import pytest

from bondengine import (
    Bond,
    BusinessDayConvention as BDC,
    DayCount,
    HolidayCalendar,
    PricingError,
    ZeroCurve,
    analytics_from_clean_price,
    analytics_from_yield,
    build_schedule,
    dirty_price_from_curve,
    settlement_amount,
    yield_from_clean_price,
    z_spread,
)

CAL = HolidayCalendar()


def bond(**kw):
    fields = dict(bond_id="R", coupon_rate=0.0575, frequency=2, issue_date=date(2007, 11, 15),
                  maturity_date=date(2017, 11, 15), day_count=DayCount.THIRTY_360_US,
                  business_day_convention=BDC.UNADJUSTED)
    fields.update(kw)
    b = Bond(**fields)
    return b, build_schedule(b, CAL)


def test_excel_price_example():
    # =PRICE("2008-02-15","2017-11-15",5.75%,6.5%,100,2,0) -> 94.63436162
    b, flows = bond()
    a = analytics_from_yield(b, flows, date(2008, 2, 15), 0.065)
    assert a.clean_price == pytest.approx(94.63436162, abs=5e-9)
    assert a.accrued_interest == pytest.approx(5.75 / 2 * 90 / 180, abs=1e-12)


def test_excel_yield_example():
    # =YIELD("2008-02-15","2016-11-15",5.75%,95.04287,100,2,0) -> 6.5000%
    # Excel shows the yield to 4 dp because the input price has only 5 dp.
    b, flows = bond(issue_date=date(2006, 11, 15), maturity_date=date(2016, 11, 15))
    y = yield_from_clean_price(b, flows, date(2008, 2, 15), 95.04287)
    assert y == pytest.approx(0.065, abs=5e-8)


@pytest.mark.parametrize("dc", list(DayCount))
@pytest.mark.parametrize("freq", [1, 2, 4, 12])
def test_par_bond_prices_at_100_on_a_coupon_date(dc, freq):
    b, flows = bond(day_count=dc, frequency=freq, coupon_rate=0.07,
                    issue_date=date(2020, 1, 15), maturity_date=date(2030, 1, 15))
    a = analytics_from_yield(b, flows, date(2023, 1, 15), 0.07)
    if dc in (DayCount.ACT_360, DayCount.ACT_365F, DayCount.ACT_ACT_ISDA):
        # Coupons follow actual days, so they are not exactly 7/freq: price is only near par.
        assert a.clean_price == pytest.approx(100.0, abs=0.6)
    else:
        assert a.clean_price == pytest.approx(100.0, abs=1e-10)
        assert a.accrued_interest == 0.0


def test_zero_coupon_closed_form():
    b, flows = bond(coupon_rate=0.0, issue_date=date(2020, 6, 30), maturity_date=date(2030, 6, 30))
    a = analytics_from_yield(b, flows, date(2025, 6, 30), 0.08)
    assert a.dirty_price == pytest.approx(100 / 1.04**10, rel=1e-14)
    assert a.macaulay_duration == pytest.approx(5.0, rel=1e-14)
    assert a.modified_duration == pytest.approx(5.0 / 1.04, rel=1e-12)


def test_last_period_uses_simple_interest():
    b, flows = bond(issue_date=date(2015, 11, 15), maturity_date=date(2017, 11, 15))
    settle = date(2017, 8, 15)  # half way through the final period (30/360)
    a = analytics_from_yield(b, flows, settle, 0.06)
    assert a.dirty_price == pytest.approx(102.875 / (1 + 0.5 * 0.06 / 2), rel=1e-14)


def test_flat_curve_matches_continuous_yield():
    b, flows = bond(issue_date=date(2020, 1, 15), maturity_date=date(2030, 1, 15),
                    day_count=DayCount.ACT_365F, frequency=1)
    settle = date(2024, 1, 15)
    curve = ZeroCurve(tenors=(1.0, 10.0), rates=(0.06, 0.06))
    expected = sum(cf.amount * 2.718281828459045 ** (-0.06 * (cf.payment_date - settle).days / 365)
                   for cf in flows if cf.accrual_end > settle)
    assert dirty_price_from_curve(b, flows, settle, curve) == pytest.approx(expected, rel=1e-12)


def test_z_spread_reprices_the_quote():
    b, flows = bond(issue_date=date(2020, 1, 15), maturity_date=date(2035, 7, 15))
    settle = date(2026, 12, 8)
    curve = ZeroCurve(tenors=(0.5, 2, 5, 10, 30), rates=(0.055, 0.058, 0.061, 0.064, 0.067))
    clean = 92.3456
    s = z_spread(b, flows, settle, curve, clean)
    a = analytics_from_clean_price(b, flows, settle, clean)
    assert dirty_price_from_curve(b, flows, settle, curve, s) == pytest.approx(a.dirty_price, abs=1e-9)


def test_settlement_amount_uses_bankers_rounding():
    assert settlement_amount(100.125, Decimal("1000")) == Decimal("1001.25")
    assert settlement_amount(100.005, Decimal("100")) == Decimal("100.00")  # half -> even
    assert settlement_amount(100.015, Decimal("100")) == Decimal("100.02")  # half -> even
    assert settlement_amount(101.2345678, Decimal("10000000")) == Decimal("10123456.78")


@pytest.mark.parametrize("settle", [date(2007, 11, 14), date(2017, 11, 15), date(2018, 1, 1)])
def test_settlement_outside_life_is_rejected(settle):
    b, flows = bond()
    with pytest.raises(PricingError):
        analytics_from_yield(b, flows, settle, 0.05)


@pytest.mark.parametrize("price", [0.0, -1.0, float("nan"), float("inf")])
def test_bad_prices_are_rejected(price):
    b, flows = bond()
    with pytest.raises(PricingError):
        yield_from_clean_price(b, flows, date(2010, 1, 4), price)


def test_unreachable_price_is_rejected_not_looped():
    b, flows = bond()
    with pytest.raises(PricingError):
        yield_from_clean_price(b, flows, date(2010, 1, 4), 1e15)
