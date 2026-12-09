import pytest

from guard_logic import (buffer_amount, cap_level, consistency_pending,
                         lock_after, parse_buffer, parse_cap, parse_margin,
                         parse_warning, retry_ticks)

TODAY, TOMORROW = "2026-12-08", "2026-12-09"


def test_nothing_hit_means_no_lock():
    assert lock_after("", "", TODAY, False, False) == ("", "")


def test_daily_hit_locks_for_that_day():
    assert lock_after("", "", TODAY, True, False) == ("daily", TODAY)


def test_daily_lock_holds_after_equity_recovers():
    assert lock_after("daily", TODAY, TODAY, False, False) == ("daily", TODAY)


def test_daily_lock_ends_at_the_next_day():
    assert lock_after("daily", TODAY, TOMORROW, False, False) == ("", "")


def test_a_new_day_still_over_the_limit_locks_again():
    assert lock_after("daily", TODAY, TOMORROW, True, False) == ("daily", TOMORROW)


def test_max_loss_lock_stays():
    assert lock_after("max", "", TOMORROW, False, False) == ("max", "")


def test_max_loss_wins_over_daily():
    assert lock_after("daily", TODAY, TODAY, True, True) == ("max", "")


@pytest.mark.parametrize("text, value", [("0.5", 0.5), ("0", 0.0), ("2.9", 2.9)])
def test_margin_accepts_less_than_the_daily_limit(text, value):
    assert parse_margin(text) == value


@pytest.mark.parametrize("text", ["", "abc", "-1", "3", "nan", "inf"])
def test_margin_rejects_the_rest(text):
    assert parse_margin(text) is None


@pytest.mark.parametrize("text, value", [("80", 80.0), ("1", 1.0), ("100", 100.0),
                                         ("0", None), ("101", None), ("x", None)])
def test_warning_is_a_percentage_of_a_limit(text, value):
    assert parse_warning(text) == value


def test_close_retries_back_off_and_stop_growing_at_a_minute():
    # four timer ticks make a second
    assert [retry_ticks(n) // 4 for n in range(8)] == [2, 4, 8, 16, 32, 60, 60, 60]


def test_target_and_cap_lock():
    assert lock_after("", "", TODAY, False, False, True, False) == ("target", "")
    assert lock_after("", "", TODAY, False, False, False, True) == ("cap", TODAY)


def test_target_lock_does_not_reset_but_the_cap_does():
    assert lock_after("target", "", TOMORROW, False, False) == ("target", "")
    assert lock_after("cap", TODAY, TODAY, False, False) == ("cap", TODAY)
    assert lock_after("cap", TODAY, TOMORROW, False, False) == ("", "")


def test_a_loss_limit_comes_before_profit_locks():
    assert lock_after("target", "", TODAY, False, True) == ("max", "")
    assert lock_after("cap", TODAY, TODAY, False, True) == ("max", "")
    assert lock_after("", "", TODAY, True, False, True, True) == ("daily", TODAY)


@pytest.mark.parametrize("unit, amount, money", [
    ("%", 0.5, 500.0), ("$", 250.0, 250.0)])
def test_buffer_is_a_share_of_capital_or_dollars(unit, amount, money):
    assert buffer_amount(unit, amount, 100000) == money


@pytest.mark.parametrize("text, value", [("0", 0.0), ("0.5", 0.5), ("750", 750.0),
                                         ("-1", None), ("", None), ("inf", None),
                                         ("nan", None)])
def test_buffer_is_never_negative(text, value):
    assert parse_buffer(text) == value


@pytest.mark.parametrize("text, value", [("50", 50.0), ("0.1", 0.1), ("100", 100.0),
                                         ("0", None), ("101", None), ("x", None)])
def test_cap_is_a_share_of_the_profit_target(text, value):
    assert parse_cap(text) == value


def test_cap_level_in_money():
    assert cap_level(50, 100000) == 5000.0  # half of the 10% target


def test_consistency_is_pending_only_between_ten_percent_and_what_is_needed():
    assert consistency_pending(10500, 16000, 100000)
    assert not consistency_pending(9000, 16000, 100000)
    assert not consistency_pending(16000, 16000, 100000)
    assert not consistency_pending(10500, 10000, 100000)
