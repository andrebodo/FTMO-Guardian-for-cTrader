"""Custom targets and popups inside the built plugin."""

import types
from datetime import datetime

import pytest

from test_guard_plugin import (closes, earlier_days, gain, lock_lines, popups,
                               run, status)
from test_panel_plugin import errors, fake_time, plugin, storage  # noqa: F401


@pytest.fixture
def goals(plugin):
    plugin.store = storage(plugin)
    plugin.bot.guard.apply({"GuardOn": True, "PopupOn": True,
                            "DailyCapOn": False})
    run(plugin, 4)
    return plugin


def rows(plugin):
    return [(name.Text, value.Text) for line, name, value in plugin.panel.goal_rows
            if line.IsVisible]


def box(plugin, **values):
    plugin.bot.guard.apply(values)
    run(plugin, 4)


def test_no_goal_no_line(goals):
    assert rows(goals) == []


def test_daily_target_shows_how_far(goals):
    box(goals, DailyTargetAmount=500.0, DailyTargetInDollars=True)
    goals.api.Positions = [gain(120)]
    run(goals)
    assert rows(goals) == [("Day goal", "120 / 500")]


def test_daily_target_in_percent_of_capital(goals):
    box(goals, DailyTargetAmount=1.0, DailyTargetInDollars=False)
    assert rows(goals) == [("Day goal", "0 / 1,000")]


def test_challenge_daily_target_closes_and_locks_for_the_day(goals):
    box(goals, DailyTargetAmount=500.0, DailyTargetInDollars=True,
        CloseAtDailyTargetChallenge=True)
    goals.api.Positions = [gain(499)]
    run(goals)
    assert status(goals) == "ACTIVE"
    goals.api.Positions = [gain(500)]
    run(goals)
    assert closes(goals)
    assert lock_lines(goals) == [("Limit", "Day target"), ("Until", "00:00 CE(S)T")]
    assert popups(goals)[-1] == "Daily target reached: until 00:00 CE(S)T"
    assert goals.bot.guard.set_enabled(False) is False
    goals.api.Positions = []
    next_day = fake_time(datetime(2026, 12, 9, 12))
    goals.api.Server.TimeInUtc = goals.api.Server.Time = next_day
    run(goals, 4)
    assert status(goals) == "ACTIVE"


def test_without_close_out_it_only_says_so_once(goals):
    box(goals, DailyTargetAmount=500.0, DailyTargetInDollars=True,
        CloseAtDailyTargetChallenge=False)
    goals.api.Positions = [gain(600)]
    run(goals, 8)
    goals.api.ClosePosition.assert_not_called()
    assert popups(goals) == ["Daily target reached: 600 of 500"]


def test_funded_uses_its_own_close_out_switch(goals):
    box(goals, AccountType="OneStepFunded", DailyTargetAmount=500.0,
        DailyTargetInDollars=True, CloseAtDailyTargetChallenge=True,
        CloseAtDailyTargetFunded=False)
    goals.api.Positions = [gain(600)]
    run(goals)
    goals.api.ClosePosition.assert_not_called()
    box(goals, CloseAtDailyTargetFunded=True)
    assert closes(goals) and status(goals) == "LOCKED"


def test_funded_target_is_measured_from_the_highest_balance(goals):
    box(goals, AccountType="OneStepFunded")
    earlier_days(goals, 4000, -1000)  # high 104,000, now 103,000
    box(goals, FundedTargetAmount=2000.0, FundedTargetInDollars=True,
        CloseAtFundedTarget=True)
    assert rows(goals) == [("HWM goal", "-1,000 / 2,000")]
    goals.api.Positions = [gain(2999)]
    run(goals)
    assert status(goals) == "ACTIVE"
    goals.api.Positions = [gain(3000)]  # equity 106,000
    run(goals)
    assert closes(goals)
    assert lock_lines(goals) == [("Limit", "HWM target"), ("Until", "00:00 CE(S)T")]


def test_challenge_has_no_funded_target(goals):
    box(goals, FundedTargetAmount=100.0, FundedTargetInDollars=True,
        CloseAtFundedTarget=True)
    goals.api.Positions = [gain(500)]
    run(goals)
    goals.api.ClosePosition.assert_not_called()
    assert rows(goals) == []


def test_lines_show_with_the_guard_off_but_nothing_is_closed(goals):
    box(goals, GuardOn=False, DailyTargetAmount=500.0, DailyTargetInDollars=True)
    goals.api.Positions = [gain(600)]
    run(goals, 4)
    assert rows(goals) == [("Day goal", "600 / 500")]
    goals.api.ClosePosition.assert_not_called()


def reach(goals, **values):
    box(goals, DailyTargetAmount=500.0, DailyTargetInDollars=True,
        CloseAtDailyTargetChallenge=True, **values)
    goals.api.Positions = [gain(600)]
    run(goals)


def test_popups_can_be_turned_off(goals):
    reach(goals, PopupOn=False)
    assert popups(goals) == [] and closes(goals)
