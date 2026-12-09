from datetime import date, datetime as dt, timedelta

from ftmo_rules import cet_offset, trading_day, day_start_utc


def test_winter_boundary():
    assert trading_day(dt(2026, 12, 8, 22, 59)) == date(2026, 12, 8)
    assert trading_day(dt(2026, 12, 8, 23, 0)) == date(2026, 12, 9)


def test_summer_boundary():
    assert trading_day(dt(2026, 7, 1, 21, 59)) == date(2026, 7, 1)
    assert trading_day(dt(2026, 7, 1, 22, 0)) == date(2026, 7, 2)


def test_change_instants():
    assert cet_offset(dt(2026, 3, 29, 0, 59)) == timedelta(hours=1)
    assert cet_offset(dt(2026, 3, 29, 1, 0)) == timedelta(hours=2)
    assert cet_offset(dt(2026, 10, 25, 1, 0)) == timedelta(hours=1)


def test_day_start_around_change():
    assert day_start_utc(date(2026, 3, 29)) == dt(2026, 3, 28, 23, 0)
    assert day_start_utc(date(2026, 3, 30)) == dt(2026, 3, 29, 22, 0)
    assert day_start_utc(date(2026, 10, 26)) == dt(2026, 10, 25, 23, 0)
