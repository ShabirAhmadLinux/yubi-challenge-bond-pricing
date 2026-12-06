"""Day-count conventions against published reference values."""

from datetime import date

import pytest

from bondengine.daycount import DayCount, day_count_days, year_fraction

# ISDA "EMU and market conventions" worked example: 1-Nov-2003 to 1-May-2004.
START, END = date(2003, 11, 1), date(2004, 5, 1)


def test_act_360():
    assert year_fraction(DayCount.ACT_360, START, END) == pytest.approx(182 / 360, abs=1e-15)


def test_act_365f():
    assert year_fraction(DayCount.ACT_365F, START, END) == pytest.approx(182 / 365, abs=1e-15)


def test_act_act_isda_splits_by_calendar_year():
    expected = 61 / 365 + 121 / 366  # 2003 is not leap, 2004 is
    assert year_fraction(DayCount.ACT_ACT_ISDA, START, END) == pytest.approx(expected, abs=1e-15)


def test_act_act_isda_multi_year():
    # 1 Jul 2003 -> 1 Jul 2006: 184/365 + 2004 + 2005 + 181/365
    yf = year_fraction(DayCount.ACT_ACT_ISDA, date(2003, 7, 1), date(2006, 7, 1))
    assert yf == pytest.approx(184 / 365 + 2 + 181 / 365, abs=1e-15)


def test_act_act_icma_regular_period_is_exactly_one_over_frequency():
    yf = year_fraction(DayCount.ACT_ACT_ICMA, START, END, START, END, 2)
    assert yf == 0.5


def test_act_act_icma_needs_reference_period():
    with pytest.raises(ValueError):
        year_fraction(DayCount.ACT_ACT_ICMA, START, END)


def test_thirty_360_regular_half_year():
    assert year_fraction(DayCount.THIRTY_360_US, START, END) == 0.5


@pytest.mark.parametrize(
    "start,end,us_days,eu_days",
    [
        (date(2024, 1, 31), date(2024, 3, 31), 60, 60),
        (date(2024, 1, 30), date(2024, 3, 31), 60, 60),
        (date(2024, 1, 15), date(2024, 3, 31), 76, 75),  # US keeps D2=31 when D1<30
        (date(2023, 2, 28), date(2023, 8, 28), 178, 180),  # US: 28-Feb is "30th"
        # SIA February rule: last day of Feb counts as the 30th in US 30/360
        (date(2023, 2, 28), date(2023, 8, 31), 180, 182),
        (date(2024, 2, 29), date(2025, 2, 28), 360, 359),
    ],
)
def test_thirty_360_variants(start, end, us_days, eu_days):
    assert day_count_days(DayCount.THIRTY_360_US, start, end) == us_days
    assert day_count_days(DayCount.THIRTY_E_360, start, end) == eu_days


@pytest.mark.parametrize("dc", list(DayCount))
def test_zero_length_and_antisymmetry(dc):
    a, b = date(2025, 3, 10), date(2026, 9, 17)
    assert year_fraction(dc, a, a, a, b, 2) == 0.0
    assert year_fraction(dc, b, a, a, b, 2) == -year_fraction(dc, a, b, a, b, 2)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("act/360", DayCount.ACT_360),
        ("ACT/365", DayCount.ACT_365F),
        ("30/360", DayCount.THIRTY_360_US),
        ("ACT/ACT", DayCount.ACT_ACT_ICMA),
        (" 30E/360 ", DayCount.THIRTY_E_360),
    ],
)
def test_parse_aliases(text, expected):
    assert DayCount.parse(text) is expected


def test_parse_rejects_unknown():
    with pytest.raises(ValueError):
        DayCount.parse("ACT/999")
