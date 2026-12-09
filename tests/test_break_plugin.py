"""Market break protection inside the built plugin (funded accounts)."""

import types
from datetime import datetime, timedelta

import pytest

from test_guard_plugin import closes, order, popups, position, run, status
from test_panel_plugin import errors, fake_time, plugin, storage  # noqa: F401

DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
        "Saturday")
H = 3600


def session(start_day, start, end_day, end):
    span = lambda seconds: types.SimpleNamespace(TotalSeconds=seconds)
    return types.SimpleNamespace(StartDay=DAYS[start_day], StartTime=span(start),
                                 EndDay=DAYS[end_day], EndTime=span(end))


def at(plugin, when):
    """Move cTrader's clock; fake times can also be added to."""
    def timed(value):
        t = fake_time(value)
        t.AddSeconds = lambda s: timed(value + timedelta(seconds=s))
        return t
    plugin.api.Server.TimeInUtc = plugin.api.Server.Time = timed(when)
    run(plugin, 4)


FRIDAY_CLOSE = datetime(2026, 12, 11, 20, 55)


@pytest.fixture
def funded(plugin):
    plugin.store = storage(plugin)
    symbol = plugin.api.Symbols.GetSymbol.return_value
    symbol.MarketHours.Sessions = [
        session(d, 21 * H + 300, d + 1, 20 * H + 3300) for d in range(5)]
    symbol.MarketHours.Holidays = []
    symbol.MarketHours.IsOpened.return_value = True
    plugin.api.Http.Get.return_value = types.SimpleNamespace(
        IsSuccessful=True, StatusCode=200, Body='{"items":[]}')
    plugin.bot.guard.apply({"GuardOn": True, "AccountType": "OneStepFunded",
                            "BreakZoneHours": 2.5})
    at(plugin, datetime(2026, 12, 8, 12))
    plugin.api.Positions = [position(10)]
    plugin.api.PendingOrders = [order()]
    return plugin


def test_nothing_happens_before_the_zone(funded):
    at(funded, FRIDAY_CLOSE - timedelta(hours=2, minutes=31))
    funded.api.ClosePosition.assert_not_called()
    assert funded.panel.buy.IsEnabled is not False


def test_in_the_zone_trades_and_orders_are_closed(funded):
    at(funded, FRIDAY_CLOSE - timedelta(hours=2, minutes=30))
    assert closes(funded) and funded.api.CancelPendingOrder.called
    assert popups(funded) == ["EURUSD: market break in 2h 30m, closing"]
    assert status(funded) == "ACTIVE"  # one symbol is blocked, not the account


def test_new_ones_are_closed_too_and_the_popup_comes_once(funded):
    at(funded, FRIDAY_CLOSE - timedelta(hours=1))
    funded.api.ClosePosition.reset_mock()
    funded.api.Positions = [position(0, 2)]
    run(funded, 4)
    assert closes(funded) and len(popups(funded)) == 1


def test_another_symbol_is_left_alone(funded):
    quiet = types.SimpleNamespace(MarketHours=types.SimpleNamespace(
        Sessions=[session(d, 0, (d + 1) % 7, 0) for d in range(7)],
        Holidays=[], IsOpened=lambda: True))
    other = position(10, 5)
    other.SymbolName = "BTCUSD"
    usual = funded.api.Symbols.GetSymbol.return_value
    funded.api.Symbols.GetSymbol.side_effect = (
        lambda name: quiet if name == "BTCUSD" else usual)
    funded.api.Positions = [other]
    funded.api.PendingOrders = []
    at(funded, FRIDAY_CLOSE - timedelta(hours=1))
    funded.api.ClosePosition.assert_not_called()


def test_the_panel_sends_nothing_in_the_zone(funded):
    funded.api.Positions = funded.api.PendingOrders = []
    at(funded, FRIDAY_CLOSE - timedelta(hours=1))
    panel = funded.panel
    assert panel.buy.IsEnabled is False
    panel.market_order("buy")
    panel.pending_order("sell", 1.2)
    funded.api.ExecuteMarketOrder.assert_not_called()
    assert panel.message.Text == "NO TRADE ZONE: order not sent"


@pytest.mark.parametrize("box", [{"AccountType": "OneStepChallenge"},
                                 {"GuardOn": False}])
def test_only_a_funded_account_with_the_guard_on(funded, box):
    funded.bot.guard.apply(box)
    at(funded, FRIDAY_CLOSE - timedelta(hours=1))
    funded.api.ClosePosition.assert_not_called()
    assert funded.panel.buy.IsEnabled is True


def test_zone_hours_come_from_the_setting(funded):
    funded.bot.guard.apply({"BreakZoneHours": 100})
    run(funded, 4)
    assert closes(funded)


def test_the_chart_says_why_and_counts_down(funded):
    funded.api.Positions = funded.api.PendingOrders = []
    assert funded.panel.zone_top.IsVisible is False
    at(funded, FRIDAY_CLOSE - timedelta(hours=1, minutes=5))
    text = "NO TRADE ZONE  market break Fri 21:55 CE(S)T, in 1h 05m"
    for label in (funded.panel.zone_top, funded.panel.zone_bottom):
        assert label.IsVisible is True and label.Text == text
    assert funded.chart.DrawRectangle.call_count == 1  # shaded on a 1m chart
    at(funded, FRIDAY_CLOSE + timedelta(minutes=1))
    assert funded.panel.zone_top.IsVisible is False
    funded.chart.RemoveObject.assert_called_with("ftmo zone")


@pytest.mark.parametrize("frame, shaded", [
    ("Minute", True), ("Minute30", True), ("Hour", True), ("Hour4", False),
    ("Daily", False), ("Tick100", False), ("Renko10", False)])
def test_shading_only_on_low_timeframes(funded, frame, shaded):
    funded.chart.TimeFrame = frame
    funded.api.Positions = funded.api.PendingOrders = []
    at(funded, FRIDAY_CLOSE - timedelta(hours=1))
    assert funded.panel.zone_top.IsVisible is True
    assert funded.chart.DrawRectangle.called is shaded


def test_market_hours_that_cannot_be_read_are_said_not_guessed(funded):
    funded.api.Symbols.GetSymbol.return_value.MarketHours.Sessions = []
    funded.bot.guard.markets.cache.clear()
    funded.api.Print.reset_mock()
    at(funded, FRIDAY_CLOSE - timedelta(hours=1))
    funded.api.ClosePosition.assert_not_called()
    said = [c.args[0] for c in funded.api.Print.call_args_list
            if c.args[0].startswith("Market hours unknown")]
    assert said == ["Market hours unknown for EURUSD: no break protection"]


def test_one_log_line_compares_with_cTraders_own_countdown(funded):
    hours = funded.api.Symbols.GetSymbol.return_value.MarketHours
    hours.TimeTillClose.return_value = types.SimpleNamespace(
        TotalSeconds=8 * H + 3300)
    funded.bot.guard.markets.cache.clear()
    funded.bot.guard.markets.noted.clear()
    funded.api.Print.reset_mock()
    at(funded, datetime(2026, 12, 8, 12))
    run(funded, 20)
    said = [c.args[0] for c in funded.api.Print.call_args_list
            if c.args[0].startswith("Market EURUSD")]
    assert said == [
        "Market EURUSD: open True, cTrader closes in 8h 55m, sessions say "
        "8h 55m, next break over 2h Fri 11 20:55 to Sun 13 21:05 UTC, "
        "5 sessions, 0 holidays"]
