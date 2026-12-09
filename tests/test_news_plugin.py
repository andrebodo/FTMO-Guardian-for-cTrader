"""News protection inside the built plugin (funded accounts)."""

import types
from datetime import datetime, timedelta

import pytest

from test_break_plugin import at
from test_guard_plugin import closes, lock_lines, order, popups, position, run, status
from test_panel_plugin import errors, fake_time, plugin, storage  # noqa: F401

T = datetime(2026, 12, 8, 15)  # 15:00 UTC = 16:00 CE(S)T
M = timedelta(minutes=1)
S = timedelta(seconds=1)

BODY = ('{"items":[{"title":"CPI","instrument":"USD + US Indices + XAUUSD + DXY",'
        '"restriction":true,"date":"2026-12-08T16:00:00+01:00"}]}')


def reply(body, ok=True):
    return types.SimpleNamespace(IsSuccessful=ok, StatusCode=200 if ok else 503,
                                 Body=body)


@pytest.fixture
def news(plugin):
    plugin.store = storage(plugin)
    plugin.api.Http.Get.return_value = reply(BODY)
    plugin.bot.guard.apply({"GuardOn": True, "AccountType": "OneStepFunded",
                            "CloseBeforeNews": True, "NewsMinutesBefore": 5.0,
                            "LossHitDuringNews": "Wait"})
    at(plugin, datetime(2026, 12, 8, 12))
    plugin.api.Positions = [position(10)]
    plugin.api.PendingOrders = [order()]
    return plugin


def other_symbol(number=5, name="GER40.cash", loss=10):
    p = position(loss, number)
    p.SymbolName = name
    return p


def test_nothing_before_the_lead_time(news):
    at(news, T - 5 * M - S)
    news.api.ClosePosition.assert_not_called()
    assert news.panel.zone_top.IsVisible is False


def test_all_trades_and_orders_are_closed_before_the_release(news):
    news.api.Positions = [position(10), other_symbol()]
    at(news, T - 5 * M)
    assert len(closes(news)) == 2 and news.api.CancelPendingOrder.called
    assert popups(news) == ["News in 5m: USD CPI, closing all trades"]


@pytest.mark.parametrize("when", [T - 130 * S, T - M, T, T + 2 * M])
def test_nothing_affected_is_closed_inside_the_window(news, when):
    at(news, when)
    news.api.ClosePosition.assert_not_called()


def test_close_all_off_closes_nothing_but_still_blocks(news):
    news.bot.guard.apply({"CloseBeforeNews": False})
    at(news, T - 4 * M)
    news.api.ClosePosition.assert_not_called()
    assert news.panel.buy.IsEnabled is False
    assert popups(news) == ["News in 4m: USD CPI, no new orders on affected symbols"]


def test_minutes_below_the_minimum_are_raised(news):
    news.bot.guard.apply({"NewsMinutesBefore": 1.0})
    assert news.bot.guard.news_minutes == 2.5


def test_the_chart_names_the_release_and_counts_down(news):
    news.api.Positions = news.api.PendingOrders = []
    news.chart.TimeFrame = "Minute5"
    at(news, T - 4 * M)
    text = "NO TRADE ZONE  news: USD CPI Tue 16:00 CE(S)T, in 4m"
    assert news.panel.zone_top.Text == text == news.panel.zone_bottom.Text
    assert news.chart.DrawRectangle.called
    at(news, T + M)
    assert news.panel.zone_top.Text == (
        "NO TRADE ZONE  news: USD CPI Tue 16:00 CE(S)T, clear in 1m")
    at(news, T + 2 * M + S)
    assert news.panel.zone_top.IsVisible is False
    assert news.panel.buy.IsEnabled is True


@pytest.mark.parametrize("frame", ["Minute15", "Hour", "Tick100"])
def test_news_shading_only_up_to_five_minutes(news, frame):
    news.chart.TimeFrame = frame
    news.api.Positions = news.api.PendingOrders = []
    at(news, T - 4 * M)
    assert news.panel.zone_top.IsVisible is True
    news.chart.DrawRectangle.assert_not_called()


def losing_in_window(news, **box):
    """A trade is on inside the window and the daily limit is reached."""
    news.bot.guard.apply(box)
    news.api.Positions, news.api.PendingOrders = [], []
    at(news, T - M)
    news.api.Positions = [position(2600)]
    run(news, 4)
    assert status(news) == "LOCKED"


def test_a_loss_limit_waits_for_the_window_to_end(news):
    losing_in_window(news, CloseBeforeNews=False)
    news.api.ClosePosition.assert_not_called()
    at(news, T + 2 * M + S)
    assert closes(news)


def test_a_loss_limit_can_close_at_once_when_asked(news):
    losing_in_window(news, CloseBeforeNews=False, LossHitDuringNews="Close")
    assert closes(news)


def test_with_close_all_on_a_trade_opened_in_the_window_is_left(news):
    losing_in_window(news, CloseBeforeNews=True, LossHitDuringNews="Close")
    news.api.ClosePosition.assert_not_called()


def test_an_unaffected_trade_is_closed_by_a_lock_at_once(news):
    news.api.Positions, news.api.PendingOrders = [], []
    at(news, T - M)
    news.api.Positions = [other_symbol(loss=2600)]
    run(news, 4)
    assert closes(news)


@pytest.mark.parametrize("box", [{"AccountType": "OneStepChallenge"},
                                 {"GuardOn": False}])
def test_only_funded_with_the_guard_on(news, box):
    news.bot.guard.apply(box)
    at(news, T - 4 * M)
    news.api.ClosePosition.assert_not_called()
    assert news.panel.zone_top.IsVisible is False


def test_the_calendar_is_not_asked_every_tick(news):
    news.api.Http.Get.reset_mock()
    run(news, 200)
    assert news.api.Http.Get.call_count == 0
    at(news, datetime(2026, 12, 8, 12, 16))
    run(news, 40)
    assert news.api.Http.Get.call_count == 1


def test_an_unreachable_calendar_is_said_and_losses_still_guarded(news):
    news.api.Http.Get.return_value = reply("", ok=False)
    news.bot.guard.feed.__init__()
    news.api.Positions, news.api.PendingOrders = [], []
    run(news, 8)
    assert popups(news) == ["News calendar unreachable: no news protection"]
    assert lock_lines(news) == [("News", "unknown")] and status(news) == "ACTIVE"
    news.api.Positions = [position(2600)]
    run(news)
    assert closes(news)


def test_a_short_outage_keeps_the_releases_already_known(news):
    news.api.Http.Get.return_value = reply("<html>", ok=True)
    at(news, T - 4 * M)
    assert closes(news)


def test_releases_at_the_same_time_give_one_popup(news):
    one = ('{"title":"%s","instrument":"NZD","restriction":true,'
           '"date":"2026-12-08T16:00:00+01:00"}')
    news.api.Http.Get.return_value = reply('{"items":[%s]}' % ",".join(
        one % title for title in ("Official Cash Rate", "Policy Statement",
                                  "Rate Statement")))
    news.bot.guard.feed.__init__()
    at(news, T - 4 * M)
    run(news, 20)
    assert popups(news) == [
        "News in 4m: NZD Official Cash Rate +2 more, closing all trades"]


def drawn(news):
    return [c.args[0] for c in news.api.Print.call_args_list
            if c.args[0].startswith("Shading")]


def test_shading_dropped_by_the_chart_is_drawn_again(news):
    news.api.Positions = news.api.PendingOrders = []
    news.chart.TimeFrame = "Minute5"
    news.chart.FindObject.return_value = None
    at(news, T - 4 * M)
    news.chart.DrawRectangle.reset_mock()
    run(news, 1)
    assert news.chart.DrawRectangle.call_count == 1
    news.chart.FindObject.return_value = object()  # it is there
    news.chart.DrawRectangle.reset_mock()
    run(news, 8)
    news.chart.DrawRectangle.assert_not_called()


def test_shading_says_what_it_did_once(news):
    news.api.Positions = news.api.PendingOrders = []
    news.chart.TimeFrame = "Minute5"
    news.chart.FindObject.return_value = None
    news.api.Print.reset_mock()
    at(news, T - 4 * M)
    run(news, 12)
    assert drawn(news) == [
        "Shading EURUSD Minute5: from 1 minutes ago to 6 minutes ahead"
        " (zone news: USD CPI)"]
    news.chart.TimeFrame = "Hour"
    news.api.Print.reset_mock()
    run(news, 12)
    assert drawn(news) == ["Shading EURUSD Hour: none, not on this timeframe"]
