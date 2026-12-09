"""cTrader's Parameters box: the config file and reading it back.

Whether cTrader accepts the file can only be seen in cTrader.
"""

import json
from pathlib import Path

import pytest

from guard_logic import (DEFAULT_BUFFER_PCT, DEFAULT_CAP_PCT,
                         DEFAULT_MARGIN_PCT, DEFAULT_WARN_PCT, parse_cap,
                         parse_margin, parse_warning)
from test_panel_plugin import plugin  # noqa: F401

CONFIG = json.loads((Path(__file__).parent.parent / "dist" / "config.json")
                    .read_text(encoding="utf-8"))
ENTRIES = {p["Name"]: p for p in CONFIG["Parameters"]}


def test_the_plugin_reads_exactly_what_the_file_declares(plugin):
    namespace = type(plugin.bot).on_start.__globals__
    assert list(namespace["PARAMETERS"]) == list(ENTRIES)


def test_names_can_be_read_from_python():
    assert all(name.isidentifier() for name in ENTRIES)


def test_defaults_match_the_ones_in_the_code():
    assert ENTRIES["SafetyMarginPercent"]["DefaultValue"] == DEFAULT_MARGIN_PCT
    assert ENTRIES["WarningPercent"]["DefaultValue"] == DEFAULT_WARN_PCT
    assert ENTRIES["BufferAmount"]["DefaultValue"] == DEFAULT_BUFFER_PCT
    assert ENTRIES["DailyCapPercent"]["DefaultValue"] == DEFAULT_CAP_PCT
    assert ENTRIES["CloseDelayMs"]["DefaultValue"] == 500
    assert ENTRIES["GuardOn"]["DefaultValue"] is False
    assert ENTRIES["StayLockedAfterTarget"]["DefaultValue"] is True


def test_limits_stay_inside_what_the_code_accepts():
    for name, parse in (("SafetyMarginPercent", parse_margin),
                        ("WarningPercent", parse_warning),
                        ("DailyCapPercent", parse_cap)):
        for key in ("MinValue", "MaxValue"):
            assert parse(str(ENTRIES[name][key])) is not None, (name, key)


def lines(plugin):
    return [c.args[0] for c in plugin.api.Print.call_args_list
            if c.args[0].startswith("Parameter")]


def give(plugin, **values):
    for name, value in values.items():
        setattr(plugin.api, name, value)


def restart(plugin):
    plugin.bot.on_stop()
    plugin.api.Print.reset_mock()
    plugin.bot.on_start()


def test_values_are_logged_at_start(plugin):
    give(plugin, GuardOn=False, SafetyMarginPercent=0.5, CloseDelayMs=500)
    restart(plugin)
    text = lines(plugin)[0]
    assert text.startswith("Parameters read: ")
    assert "GuardOn=False" in text and "SafetyMarginPercent=0.5" in text
    assert "WarningPercent=missing" in text


def test_a_change_while_running_is_logged_once(plugin):
    give(plugin, WarningPercent=80.0)
    restart(plugin)
    give(plugin, WarningPercent=70.0)
    for _ in range(12):
        plugin.bot.on_timer()
    changed = [t for t in lines(plugin) if t.startswith("Parameters changed")]
    assert len(changed) == 1 and "WarningPercent=70.0" in changed[0]


# ---- the box is in control ----

from test_guard_plugin import position, run  # noqa: E402
from test_panel_plugin import storage  # noqa: E402

DEFAULTS = {name: entry["DefaultValue"] for name, entry in ENTRIES.items()}


class Choice:
    """A .NET enum value: not a Python str, but str() gives its name."""

    def __init__(self, name):
        self.name = name

    def __str__(self):
        return self.name


def boxed(plugin, **changes):
    """Start the plugin with a full Parameters box."""
    storage(plugin)
    defaults = dict(DEFAULTS, AccountType=Choice(DEFAULTS["AccountType"]))
    give(plugin, **dict(defaults, **changes))
    restart(plugin)
    return plugin.bot


def test_guard_follows_the_box(plugin):
    bot = boxed(plugin, GuardOn=True, SafetyMarginPercent=1.5, WarningPercent=70,
                AccountType=Choice("OneStepFunded"), BufferInDollars=True, BufferAmount=250,
                StayLockedAfterTarget=False, DailyCapOn=True, DailyCapPercent=40)
    guard = bot.guard
    assert (guard.enabled, guard.margin, guard.warning, guard.phase) == (
        True, 1.5, 70, "Funded")
    assert (guard.buffer_unit, guard.buffer, guard.stay_locked) == ("$", 250, False)
    assert (guard.cap_on, guard.cap) == (True, 40)


def test_panel_follows_the_box(plugin):
    bot = boxed(plugin, ShowBarClose=False, CloseDelayMs=750)
    panel = bot.panels["chart-1"]
    assert panel.bar_line.IsVisible is False
    assert panel.close_ticks == 4


def test_a_change_applies_within_a_second(plugin):
    bot = boxed(plugin)
    give(plugin, GuardOn=True, ShowBarClose=False)
    run(plugin, 4)
    assert bot.guard.enabled is True
    assert bot.panels["chart-1"].bar_line.IsVisible is False


def test_a_locked_guard_ignores_no_in_the_box(plugin):
    bot = boxed(plugin, GuardOn=True)
    plugin.api.Positions = [position(2600)]
    run(plugin, 4)
    assert bot.guard.locked
    give(plugin, GuardOn=False)
    run(plugin, 12)
    assert bot.guard.locked
    refused = [c.args[0] for c in plugin.api.Print.call_args_list
               if "cannot be turned off" in c.args[0]]
    assert len(refused) == 1


def test_bar_close_comes_back_and_new_charts_follow(plugin):
    bot = boxed(plugin, ShowBarClose=False)
    bot.panels.clear()
    bot.sync_charts()
    assert bot.panels["chart-1"].bar_line.IsVisible is False
    give(plugin, ShowBarClose=True)
    run(plugin, 4)
    assert bot.panels["chart-1"].bar_line.IsVisible is True


def test_every_setting_explains_itself():
    for name, entry in ENTRIES.items():
        text = entry.get("Description", "")
        assert len(text) > 40 and name not in text, name
    assert "2.5% loss" in ENTRIES["SafetyMarginPercent"]["Description"]


CS = (Path(__file__).parent.parent / "dist" / "FTMOGuardian.cs").read_text(encoding="utf-8")


def test_account_type_is_a_list_declared_in_the_cs_file():
    entry = ENTRIES["AccountType"]
    assert "FundedAccount" not in ENTRIES
    assert entry["Type"] == "Enum"
    # cAlgo.API already has an AccountType, so ours needs its own name
    assert entry["EnumTypeFullName"] == "cAlgo.Plugins.FtmoAccountType"
    assert "public enum FtmoAccountType" in CS
    assert "OneStepChallenge" in CS and "OneStepFunded" in CS
    assert "public partial class FTMOGuardian : Plugin" in CS
    assert entry["DefaultValue"] == "OneStepChallenge"


@pytest.mark.parametrize("choice, phase", [
    ("OneStepChallenge", "Challenge"), ("OneStepFunded", "Funded")])
def test_account_type_sets_the_rules(plugin, choice, phase):
    assert boxed(plugin, AccountType=Choice(choice)).guard.phase == phase


def test_an_unknown_account_type_is_reported_and_changes_nothing(plugin):
    bot = boxed(plugin, AccountType=Choice("1"))
    assert bot.guard.phase == "Challenge"
    said = [c.args[0] for c in plugin.api.Print.call_args_list
            if c.args[0].startswith("AccountType not recognised")]
    assert said and said[0].endswith(": 1")


def printed(plugin):
    return [c.args[0] for c in plugin.api.Print.call_args_list]


def test_log_level_is_a_list_that_starts_at_the_most_verbose():
    entry = ENTRIES["LogLevel"]
    assert entry["Type"] == "Enum" and entry["DefaultValue"] == "Debug"
    assert entry["EnumTypeFullName"] == "cAlgo.Plugins.FtmoLogLevel"
    body = CS.split("public enum FtmoLogLevel")[1].split("}")[0]
    assert [w.strip(" {\r\n") for w in body.split(",")] == [
        "Error", "Warning", "Info", "Debug"]


@pytest.mark.parametrize("level, seen", [
    ("Debug", {"error", "warning", "info", "debug"}),
    ("Info", {"error", "warning", "info"}),
    ("Warning", {"error", "warning"}),
    ("Error", {"error"})])
def test_log_level_decides_what_is_written(plugin, level, seen):
    boxed(plugin, LogLevel=Choice(level))
    plugin.api.Print.reset_mock()
    for name in ("Error", "Warning", "Info", "Debug"):
        plugin.log(name, name.lower())
    assert set(printed(plugin)) == seen


def test_a_quiet_level_hides_the_start_up_chatter(plugin):
    storage(plugin)
    give(plugin, LogLevel=Choice("Warning"))
    restart(plugin)
    text = "\n".join(printed(plugin))
    for chatter in ("starting", "Parameters read", "Colours", "chart(s)"):
        assert chatter not in text


def test_changing_the_level_takes_effect_while_running(plugin):
    bot = boxed(plugin, LogLevel=Choice("Error"))
    give(plugin, LogLevel=Choice("Debug"))
    plugin.api.Print.reset_mock()
    bot.check_parameters()
    assert any(t.startswith("Parameters changed") for t in printed(plugin))


def test_every_log_line_goes_through_the_level_filter():
    source = Path(__file__).parent.parent / "src"
    calls = [line.strip() for path in source.glob("*.py")
             for line in path.read_text(encoding="utf-8").splitlines()
             if "api.Print" in line]
    assert calls == ["api.Print(text)"]


def test_break_zone_is_a_setting(plugin):
    entry = ENTRIES["BreakZoneHours"]
    assert (entry["Type"], entry["DefaultValue"]) == ("Double", 2.5)
    assert boxed(plugin, BreakZoneHours=4.0).guard.break_hours == 4.0


def test_news_settings(plugin):
    minutes = ENTRIES["NewsMinutesBefore"]
    assert (minutes["DefaultValue"], minutes["MinValue"]) == (5, 2.5)
    assert ENTRIES["CloseBeforeNews"]["DefaultValue"] is True
    choice = ENTRIES["LossHitDuringNews"]
    assert (choice["Type"], choice["DefaultValue"]) == ("Enum", "Wait")
    assert choice["EnumTypeFullName"] == "cAlgo.Plugins.FtmoNewsLossAction"
    assert "public enum FtmoNewsLossAction" in CS
    guard = boxed(plugin, CloseBeforeNews=False, NewsMinutesBefore=8.0,
                  LossHitDuringNews=Choice("Close")).guard
    assert (guard.close_before_news, guard.news_minutes, guard.loss_in_news) == (
        False, 8.0, "Close")


def test_target_and_notification_settings(plugin):
    wanted = {"FundedTargetAmount": 0, "FundedTargetInDollars": True,
              "CloseAtFundedTarget": False, "DailyTargetAmount": 0,
              "DailyTargetInDollars": True, "CloseAtDailyTargetChallenge": True,
              "CloseAtDailyTargetFunded": False, "PopupOn": True}
    assert {name: ENTRIES[name]["DefaultValue"] for name in wanted} == wanted
    assert not [name for name in ENTRIES if name.startswith("Email")]


def test_account_type_help_matches_what_funded_does(plugin):
    text = ENTRIES["AccountType"]["Description"]
    assert "yet" not in text and "news and market break" in text
