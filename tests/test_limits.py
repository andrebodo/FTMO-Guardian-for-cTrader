import pytest

from ftmo_rules import (OpenPosition as P, check_losses, daily_floor, equity,
                        max_loss_floor)

ISC = 100_000


@pytest.mark.parametrize("ref,floor", [(100_000, 97_000), (102_000, 99_000),
                                       (101_000, 98_000)])
def test_ftmo_daily_examples(ref, floor):
    assert daily_floor(ref, ISC) == pytest.approx(floor)


@pytest.mark.parametrize("high,floor", [(100_000, 90_000), (104_000, 94_000),
                                        (99_000, 90_000)])
def test_ftmo_max_examples(high, floor):
    assert max_loss_floor(high, ISC) == pytest.approx(floor)


def test_equity_takes_off_swap_and_commission():
    assert equity(100_000, [P(200, -5, 7), P(-50, 0, 3)]) == pytest.approx(100_135)


def test_margin_makes_bot_act_early():
    assert not check_losses(99_501, ISC, 102_000, 102_000).daily_hit
    assert check_losses(99_500, ISC, 102_000, 102_000).daily_hit


def test_max_loss_hit_includes_margin():
    assert not check_losses(94_501, ISC, 95_000, 104_000).max_hit
    assert check_losses(94_500, ISC, 95_000, 104_000).max_hit


def test_used_and_limit():
    s = check_losses(101_200, ISC, 102_000, 104_000)
    assert (s.daily_used, s.daily_limit) == (pytest.approx(800), pytest.approx(3_000))
    assert (s.max_used, s.max_limit) == (pytest.approx(2_800), pytest.approx(10_000))
    assert not (s.daily_hit or s.max_hit or s.daily_warn or s.max_warn)


def test_warning_at_80_percent():
    assert check_losses(99_600, ISC, 102_000, 102_000).daily_warn
    assert not check_losses(99_601, ISC, 102_000, 102_000).daily_warn
