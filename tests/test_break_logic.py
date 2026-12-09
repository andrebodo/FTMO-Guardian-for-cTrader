from datetime import datetime, timedelta

from break_logic import countdown, day_number, next_break, open_periods, in_zone

MON, TUE, WED, THU, FRI, SAT, SUN = 1, 2, 3, 4, 5, 6, 0
H = 3600


def forex():
    """Sun 21:05 to Fri 20:55, closed 20:55-21:05 each night."""
    return [(day, 21 * H + 300, day + 1, 20 * H + 3300) for day in range(0, 5)]


def index():
    """Mon-Fri 01:00 to 23:00: two hours a night closed, not more."""
    return [(day, 1 * H, day, 23 * H) for day in range(1, 6)]


NOW = datetime(2026, 12, 8, 12)  # a Tuesday


def test_day_numbers_from_cTrader():
    assert [day_number(d) for d in ("Sunday", "Monday", "Saturday", 3)] == [0, 1, 6, 3]


def test_short_nightly_breaks_do_not_count():
    start, end = next_break(open_periods(forex(), [], NOW), NOW)
    assert (start, end) == (datetime(2026, 12, 11, 20, 55),
                            datetime(2026, 12, 13, 21, 5))


def test_exactly_two_hours_is_not_longer_than_two_hours():
    start, _ = next_break(open_periods(index(), [], NOW), NOW)
    assert start == datetime(2026, 12, 11, 23)  # the weekend, not tonight


def test_a_long_nightly_break_counts():
    sessions = [(day, 8 * H, day, 16 * H) for day in range(1, 6)]
    assert next_break(open_periods(sessions, [], NOW), NOW) == (
        datetime(2026, 12, 8, 16), datetime(2026, 12, 9, 8))


def test_sessions_split_at_midnight_are_one_session():
    sessions = [(day, 0, day, 24 * H - 1) for day in range(1, 6)]
    start, _ = next_break(open_periods(sessions, [], NOW), NOW)
    assert start == datetime(2026, 12, 11, 23, 59, 59)


def test_a_holiday_brings_the_break_forward():
    holiday = (datetime(2026, 12, 9, 18), datetime(2026, 12, 10, 21, 5), False)
    assert next_break(open_periods(forex(), [holiday], NOW), NOW) == (
        datetime(2026, 12, 9, 18), datetime(2026, 12, 10, 21, 5))


def test_a_yearly_holiday_counts_this_year():
    holiday = (datetime(2020, 12, 9, 18), datetime(2020, 12, 10, 12), True)
    start, _ = next_break(open_periods(forex(), [holiday], NOW), NOW)
    assert start == datetime(2026, 12, 9, 18)


def test_an_old_one_off_holiday_is_ignored():
    holiday = (datetime(2020, 12, 9, 18), datetime(2020, 12, 10, 12), False)
    start, _ = next_break(open_periods(forex(), [holiday], NOW), NOW)
    assert start == datetime(2026, 12, 11, 20, 55)


def test_during_a_break_the_next_one_is_named():
    saturday = datetime(2026, 12, 12, 12)
    start, _ = next_break(open_periods(forex(), [], saturday), saturday)
    assert start == datetime(2026, 12, 18, 20, 55)


def test_a_market_that_never_closes_has_no_break():
    sessions = [(day, 0, (day + 1) % 7, 0) for day in range(7)]
    assert next_break(open_periods(sessions, [], NOW), NOW) is None


def test_zone_runs_from_hours_before_up_to_the_break():
    start = datetime(2026, 12, 11, 20, 55)
    assert not in_zone(start, start - timedelta(hours=2, minutes=31), 2.5)
    assert in_zone(start, start - timedelta(hours=2, minutes=30), 2.5)
    assert in_zone(start, start - timedelta(seconds=1), 2.5)
    assert not in_zone(start, start, 2.5)


def test_countdown_text():
    assert countdown(timedelta(hours=2, minutes=5, seconds=9)) == "2h 05m"
    assert countdown(timedelta(minutes=4, seconds=59)) == "4m"
    assert countdown(timedelta(days=3, hours=1)) == "73h 00m"
