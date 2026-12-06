"""Calendars, date rolling and cash-flow schedules."""

from datetime import date

import pytest

from bondengine import (
    Bond,
    BusinessDayConvention as BDC,
    DayCount,
    HolidayCalendar,
    add_months,
    build_schedule,
)

CAL = HolidayCalendar(name="TEST", holidays=frozenset({date(2026, 12, 25), date(2027, 1, 26)}))


def make_bond(**overrides):
    fields = dict(
        bond_id="T",
        coupon_rate=0.08,
        frequency=2,
        issue_date=date(2020, 3, 15),
        maturity_date=date(2030, 3, 15),
        day_count=DayCount.THIRTY_360_US,
        business_day_convention=BDC.FOLLOWING,
    )
    fields.update(overrides)
    return Bond(**fields)


# --- calendar ---------------------------------------------------------------


def test_adjust_conventions():
    saturday = date(2026, 10, 31)  # month end on a Saturday
    assert CAL.adjust(saturday, BDC.UNADJUSTED) == saturday
    assert CAL.adjust(saturday, BDC.FOLLOWING) == date(2026, 11, 2)
    assert CAL.adjust(saturday, BDC.MODIFIED_FOLLOWING) == date(2026, 10, 30)
    assert CAL.adjust(saturday, BDC.PRECEDING) == date(2026, 10, 30)


def test_holidays_are_skipped():
    assert CAL.adjust(date(2026, 12, 25), BDC.FOLLOWING) == date(2026, 12, 28)
    assert CAL.add_business_days(date(2026, 12, 24), 1) == date(2026, 12, 28)
    assert CAL.add_business_days(date(2027, 1, 25), 1) == date(2027, 1, 27)


def test_add_months_clamps_and_keeps_month_end():
    assert add_months(date(2025, 8, 31), -6) == date(2025, 2, 28)
    assert add_months(date(2024, 8, 31), -6) == date(2024, 2, 29)
    assert add_months(date(2025, 2, 28), 6, end_of_month=True) == date(2025, 8, 31)
    assert add_months(date(2025, 2, 28), 6, end_of_month=False) == date(2025, 8, 28)


def test_calendar_from_csv(tmp_path):
    path = tmp_path / "h.csv"
    path.write_text("calendar,date\nin_fixed,2026-08-15\nOTHER,2026-08-17\n")
    cal = HolidayCalendar.from_csv(path, "IN_FIXED")
    assert cal.holidays == frozenset({date(2026, 8, 15)})


# --- schedule ---------------------------------------------------------------


def test_regular_schedule():
    flows = build_schedule(make_bond(), CAL)
    assert len(flows) == 20
    assert flows[0].accrual_start == date(2020, 3, 15)
    assert flows[-1].accrual_end == date(2030, 3, 15)
    assert all(cf.coupon == pytest.approx(4.0, abs=1e-12) for cf in flows)
    assert sum(cf.principal for cf in flows) == 100.0


def test_short_first_coupon_is_a_stub():
    flows = build_schedule(make_bond(issue_date=date(2020, 6, 1)), CAL)
    assert flows[0].accrual_start == date(2020, 6, 1)
    assert flows[0].accrual_end == date(2020, 9, 15)
    assert flows[0].reference_start == date(2020, 3, 15)
    assert 0.0 < flows[0].coupon < 4.0
    assert all(cf.coupon == pytest.approx(4.0) for cf in flows[1:])


def test_month_end_maturity_rolls_on_month_ends():
    bond = make_bond(maturity_date=date(2026, 8, 31), issue_date=date(2023, 8, 31))
    ends = [cf.accrual_end for cf in build_schedule(bond, CAL)]
    assert ends == [
        date(2024, 2, 29),
        date(2024, 8, 31),
        date(2025, 2, 28),
        date(2025, 8, 31),
        date(2026, 2, 28),
        date(2026, 8, 31),
    ]


def test_day_30_does_not_drift_after_february():
    bond = make_bond(maturity_date=date(2026, 8, 30), issue_date=date(2024, 8, 30))
    ends = [cf.accrual_end for cf in build_schedule(bond, CAL)]
    assert ends == [date(2025, 2, 28), date(2025, 8, 30), date(2026, 2, 28), date(2026, 8, 30)]


@pytest.mark.parametrize("dc", list(DayCount))
@pytest.mark.parametrize("freq", [1, 2, 4, 12])
def test_schedule_invariants(dc, freq):
    bond = make_bond(day_count=dc, frequency=freq, issue_date=date(2021, 1, 7),
                     maturity_date=date(2031, 10, 31), end_of_month=True)
    flows = build_schedule(bond, CAL)
    assert flows[0].accrual_start == bond.issue_date
    assert flows[-1].accrual_end == bond.maturity_date
    for prev, cur in zip(flows, flows[1:]):
        assert cur.accrual_start == prev.accrual_end  # no gaps, no overlaps
        assert cur.reference_start == cur.accrual_start  # only the first may be a stub
    for cf in flows:
        assert cf.accrual_start < cf.accrual_end
        assert cf.reference_start <= cf.accrual_start
        assert CAL.is_business_day(cf.payment_date)
        assert cf.coupon >= 0.0
    assert sum(cf.principal for cf in flows) == bond.redemption


@pytest.mark.parametrize(
    "overrides",
    [
        dict(frequency=3),
        dict(coupon_rate=-0.01),
        dict(coupon_rate=1.5),
        dict(maturity_date=date(2019, 1, 1)),
        dict(redemption=0.0),
        dict(bond_id=""),
        dict(settlement_days=-1),
    ],
)
def test_invalid_term_sheets_are_rejected(overrides):
    with pytest.raises(ValueError):
        make_bond(**overrides)
