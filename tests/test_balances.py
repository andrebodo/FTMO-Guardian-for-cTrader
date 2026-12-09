from datetime import datetime as dt

from ftmo_rules import (ClosedTrade as T, day_reference,
                        highest_midnight_balance, history_is_complete)

ISC = 100_000
NOW = dt(2026, 12, 10, 12, 0)
TRADES = [
    T(dt(2026, 12, 8, 10, 0), 4_000, 104_000),
    T(dt(2026, 12, 9, 10, 0), -1_000, 103_000),
    T(dt(2026, 12, 10, 9, 0), 500, 103_500),
]


def test_day_one():
    assert day_reference(ISC, ISC, [], NOW) == ISC
    assert highest_midnight_balance(ISC, [], NOW) == ISC


def test_reference_excludes_todays_trades():
    assert day_reference(ISC, 103_500, TRADES, NOW) == 103_000


def test_high_stays_after_a_losing_day():
    assert highest_midnight_balance(ISC, TRADES, NOW) == 104_000


def test_order_does_not_matter():
    assert highest_midnight_balance(ISC, TRADES[::-1], NOW) == 104_000
    assert day_reference(ISC, 103_500, TRADES[::-1], NOW) == 103_000


def test_intraday_peak_is_not_a_midnight_balance():
    t = [T(dt(2026, 12, 10, 8, 0), 9_000, 109_000),
         T(dt(2026, 12, 10, 9, 0), -9_000, 100_000)]
    assert highest_midnight_balance(ISC, t, NOW) == ISC


def test_close_at_midnight_belongs_to_new_day():
    t = [T(dt(2026, 12, 9, 23, 0), 2_000, 102_000)]  # 00:00 CET on 10 Dec
    assert day_reference(ISC, 102_000, t, NOW) == ISC


def test_withdrawal_resets_high_and_reference():
    w = dt(2026, 12, 10, 10, 0)
    assert highest_midnight_balance(ISC, TRADES, NOW, withdrawal_utc=w) == ISC
    assert day_reference(ISC, 100_000, TRADES, NOW, withdrawal_utc=w) == 100_000


def test_incomplete_history_is_detected():
    assert history_is_complete(ISC, 103_500, TRADES)
    assert not history_is_complete(ISC, 103_500, TRADES[1:])


def test_trades_closed_at_the_same_instant():
    # A closed first, then B, with one timestamp (close-all, partial closes).
    a = T(dt(2026, 12, 9, 15, 0), 1_000, 101_000)
    b = T(dt(2026, 12, 9, 15, 0), 500, 101_500)
    assert highest_midnight_balance(ISC, [a, b], NOW) == 101_500
    assert highest_midnight_balance(ISC, [b, a], NOW) == 101_500
    # A losing second close must end the day lower, in either order.
    c = T(dt(2026, 12, 9, 15, 0), -400, 100_600)
    assert highest_midnight_balance(ISC, [a, c], NOW) == 100_600
    assert highest_midnight_balance(ISC, [c, a], NOW) == 100_600
