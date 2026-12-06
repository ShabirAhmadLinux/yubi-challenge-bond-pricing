"""Property-based invariant tests.

Hypothesis generates thousands of random term sheets, settlement dates and
yields (including month ends, leap days, stubs, negative and very high
yields) and checks that the core invariants hold for every one of them.
Nothing here depends on a lookup table or a known answer.
"""

from datetime import date, timedelta

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from bondengine import (
    Bond,
    BusinessDayConvention as BDC,
    DayCount,
    HolidayCalendar,
    analytics_from_clean_price,
    analytics_from_yield,
    build_schedule,
)
from bondengine.pricing import dirty_price_from_yield, locate

CAL = HolidayCalendar(name="T", holidays=frozenset({date(2030, 1, 1)}))
SETTINGS = settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@st.composite
def bond_and_settlement(draw):
    issue = draw(st.dates(min_value=date(1995, 1, 1), max_value=date(2045, 12, 31)))
    days = draw(st.integers(min_value=40, max_value=50 * 366))
    maturity = issue + timedelta(days=days)
    if draw(st.booleans()):  # force a month-end maturity a quarter of the time
        if draw(st.booleans()):
            maturity = (maturity.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    bond = Bond(
        bond_id="P",
        coupon_rate=draw(st.sampled_from([0.0, 0.001, 0.0425, 0.0725, 0.0999, 0.15, 0.25])),
        frequency=draw(st.sampled_from([1, 2, 4, 12])),
        issue_date=issue,
        maturity_date=maturity,
        day_count=draw(st.sampled_from(list(DayCount))),
        business_day_convention=draw(st.sampled_from(list(BDC))),
        end_of_month=draw(st.booleans()),
    )
    settle = issue + timedelta(days=draw(st.integers(0, (maturity - issue).days - 1)))
    return bond, build_schedule(bond, CAL), settle


yields = st.floats(min_value=-0.02, max_value=0.40, allow_nan=False)


@SETTINGS
@given(bond_and_settlement(), yields)
def test_dirty_equals_clean_plus_accrued(case, y):
    bond, flows, settle = case
    a = analytics_from_yield(bond, flows, settle, y)
    assert a.dirty_price == pytest.approx(a.clean_price + a.accrued_interest, abs=1e-12)


@SETTINGS
@given(bond_and_settlement(), yields)
def test_accrued_is_within_the_current_coupon(case, y):
    bond, flows, settle = case
    pos = locate(bond, flows, settle)
    current = flows[pos.index]
    assert -1e-12 <= pos.accrued <= current.coupon + 1e-12
    assert 0.0 < pos.w <= 1.0 + 1e-12
    if settle == current.accrual_start:
        assert pos.accrued == 0.0


@SETTINGS
@given(bond_and_settlement(), yields)
def test_yield_price_round_trip(case, y):
    bond, flows, settle = case
    a = analytics_from_yield(bond, flows, settle, y)
    assume(a.clean_price > 1e-6)
    back = analytics_from_clean_price(bond, flows, settle, a.clean_price)
    assert back.dirty_price == pytest.approx(a.dirty_price, rel=1e-11)
    # Yield is only identifiable to the precision the price carries.
    assert back.yield_to_maturity == pytest.approx(y, abs=1e-7 / max(a.modified_duration, 1e-3))


@SETTINGS
@given(bond_and_settlement(), yields, st.floats(min_value=1e-4, max_value=0.05))
def test_price_strictly_decreases_as_yield_rises(case, y, bump):
    bond, flows, settle = case
    pos = locate(bond, flows, settle)
    assert dirty_price_from_yield(pos, y + bump, bond.frequency) < dirty_price_from_yield(
        pos, y, bond.frequency
    )


@SETTINGS
@given(bond_and_settlement(), yields)
def test_risk_measures_are_consistent(case, y):
    bond, flows, settle = case
    a = analytics_from_yield(bond, flows, settle, y)
    pos = locate(bond, flows, settle)
    f = bond.frequency
    years_to_last_flow = (pos.w + len(pos.amounts) - 1) / f

    assert a.convexity > 0.0
    assert 0.0 < a.macaulay_duration <= years_to_last_flow + 1e-12
    if len(pos.amounts) > 1:
        assert a.modified_duration == pytest.approx(a.macaulay_duration / (1 + y / f), rel=1e-9)

    # DV01 must match a central finite difference of the pricing function.
    h = 1e-5
    up = dirty_price_from_yield(pos, y + h, f)
    down = dirty_price_from_yield(pos, y - h, f)
    assert a.dv01 == pytest.approx((down - up) / (2 * h) * 1e-4, rel=1e-6)
    h = 1e-4  # a wider step for the second derivative keeps rounding noise small
    up = dirty_price_from_yield(pos, y + h, f)
    down = dirty_price_from_yield(pos, y - h, f)
    numeric_convexity = (up + down - 2 * a.dirty_price) / (h * h) / a.dirty_price
    assert a.convexity == pytest.approx(numeric_convexity, rel=1e-3, abs=1e-3)


@SETTINGS
@given(bond_and_settlement(), st.floats(min_value=0.0, max_value=0.40))
def test_price_bounded_by_undiscounted_cash(case, y):
    bond, flows, settle = case
    pos = locate(bond, flows, settle)
    a = analytics_from_yield(bond, flows, settle, y)
    assert 0.0 < a.dirty_price <= sum(pos.amounts) + 1e-9


@SETTINGS
@given(bond_and_settlement(), yields)
def test_deterministic(case, y):
    bond, flows, settle = case
    first = analytics_from_yield(bond, flows, settle, y)
    again = analytics_from_yield(bond, build_schedule(bond, CAL), settle, y)
    assert first == again  # bit-identical, not just approximately equal
