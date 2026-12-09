"""The Guard inside the built plugin, against stand-ins for cTrader."""

import types
from datetime import datetime

import pytest

from test_panel_plugin import (LEFT, errors, fake_time, mouse, plugin,  # noqa: F401
                               storage)
from panel_logic import BOX_HEIGHT, PANEL_Y

RED_FIELD = (255, 160, 62, 66)
NORMAL_FIELD = (255, 31, 41, 55)


def position(loss, number=1):
    return types.SimpleNamespace(Id=number, SymbolName="EURUSD",
                                 GrossProfit=-loss, Swap=0, Commissions=0)


def order(number=7):
    return types.SimpleNamespace(Id=number, SymbolName="EURUSD")


def closes(plugin):
    return plugin.api.ClosePosition.call_args_list


def run(plugin, times=1):
    for _ in range(times):
        plugin.bot.on_timer()


@pytest.fixture
def guard(plugin):
    plugin.store = storage(plugin)
    plugin.bot.guard.set_enabled(True)
    return plugin


def status(plugin):
    return plugin.panel.status.Text


def lock_lines(plugin):
    return [(name.Text, value.Text) for line, name, value in plugin.panel.lock_rows
            if line.IsVisible]


def popups(plugin):
    return [c.args[1] for c in plugin.api.Notifications.ShowPopup.call_args_list]


def test_guard_is_off_until_ticked_and_touches_nothing(plugin):
    plugin.api.Positions = [position(5000)]
    plugin.api.PendingOrders = [order()]
    run(plugin, 8)
    plugin.api.ClosePosition.assert_not_called()
    plugin.api.CancelPendingOrder.assert_not_called()
    assert status(plugin) == "INACTIVE"


def test_ticked_and_within_limits_it_is_active_and_touches_nothing(guard):
    guard.api.Positions = [position(2400)]  # floor 97,000 + margin 500
    run(guard, 4)
    guard.api.ClosePosition.assert_not_called()
    assert status(guard) == "ACTIVE"
    assert lock_lines(guard) == []


def test_reaching_the_margin_closes_everything_and_locks(guard):
    guard.api.Positions = [position(1500, 1), position(1100, 2)]
    guard.api.PendingOrders = [order()]
    run(guard)
    assert [c.args[0].Id for c in closes(guard)] == [1, 2]
    assert guard.api.CancelPendingOrder.call_args.args[0].Id == 7
    assert status(guard) == "LOCKED"
    assert lock_lines(guard) == [("Limit", "Daily loss"),
                                 ("Until", "00:00 CE(S)T")]
    assert popups(guard) == ["Daily loss limit: until 00:00 CE(S)T"]
    assert errors(guard) == []


def test_max_loss_locks_and_says_so(guard):
    guard.api.Account.Balance = 100000
    guard.api.Positions = [position(9600)]
    run(guard)
    assert lock_lines(guard) == [("Limit", "Max loss"), ("Until", "no reset")]


def test_locked_the_panel_sends_nothing(guard):
    guard.api.Positions = [position(2600)]
    run(guard)
    panel = guard.panel
    assert panel.buy.IsEnabled is False and panel.sell_leg.IsEnabled is False
    assert panel.size_field.BackgroundColor == NORMAL_FIELD  # size is fine
    panel.market_order("buy")
    panel.pending_order("sell", 1.2)
    panel.on_mouse_down(mouse(LEFT + 10, PANEL_Y + BOX_HEIGHT + 5))
    assert panel.drag_side is None
    guard.api.ExecuteMarketOrder.assert_not_called()
    guard.api.PlaceLimitOrder.assert_not_called()
    assert panel.message.Text == "LOCKED: order not sent"


def test_anything_opened_while_locked_is_closed(guard):
    guard.api.Positions = [position(2600, 1)]
    run(guard)
    guard.api.ClosePosition.reset_mock()
    guard.api.Positions = [position(0, 9)]
    run(guard)
    assert [c.args[0].Id for c in closes(guard)] == [9]


def test_a_close_that_does_not_happen_is_retried_with_back_off(guard):
    guard.api.Positions = [position(2600)]
    run(guard)
    assert len(closes(guard)) == 1
    run(guard, 7)
    assert len(closes(guard)) == 1  # nothing again within two seconds
    run(guard, 1)
    assert len(closes(guard)) == 2
    run(guard, 15)
    assert len(closes(guard)) == 2  # now four seconds apart


def test_lock_survives_a_restart(guard):
    guard.api.Positions = [position(2600)]
    run(guard)
    guard.api.Positions = []
    guard.bot.on_stop()
    guard.bot.on_start()
    assert guard.bot.guard.locked
    assert guard.bot.panels["chart-1"].status.Text == "LOCKED"


def test_daily_lock_ends_the_next_day(guard):
    guard.api.Positions = [position(2600)]
    run(guard)
    guard.api.Positions = []
    run(guard)
    assert guard.bot.guard.locked
    next_day = fake_time(datetime(2026, 12, 9, 12))
    guard.api.Server.TimeInUtc = guard.api.Server.Time = next_day
    run(guard, 4)
    assert not guard.bot.guard.locked
    assert status(guard) == "ACTIVE"
    assert guard.panel.buy.IsEnabled is True


def test_a_daily_lock_cannot_be_turned_off_until_the_reset(guard):
    guard.api.Positions = [position(2600)]
    run(guard)
    assert guard.bot.guard.set_enabled(False) is False
    assert guard.bot.guard.locked and guard.store["ftmo guard 1234 on"] == "1"
    run(guard)
    guard.api.ClosePosition.reset_mock()
    guard.api.Positions = [position(0, 9)]
    run(guard)
    assert closes(guard)  # still enforcing
    guard.api.Positions = []
    next_day = fake_time(datetime(2026, 12, 9, 12))
    guard.api.Server.TimeInUtc = guard.api.Server.Time = next_day
    run(guard, 4)
    assert guard.bot.guard.set_enabled(False) is True
    run(guard)
    assert status(guard) == "INACTIVE"


def test_a_max_loss_lock_cannot_be_turned_off(guard):
    guard.api.Positions = [position(9600)]
    run(guard)
    assert guard.bot.guard.set_enabled(False) is False


def test_guard_can_be_turned_off_while_nothing_is_violated(guard):
    run(guard, 4)
    assert guard.bot.guard.set_enabled(False) is True
    run(guard)
    assert status(guard) == "INACTIVE"


def test_warns_once_at_eighty_percent_of_a_limit(guard):
    guard.api.Positions = [position(2400)]
    run(guard, 8)
    assert popups(guard) == ["Daily loss at 2,400 of 3,000"]


def test_without_complete_history_it_says_so_and_closes_nothing(plugin):
    storage(plugin)
    plugin.api.Account.Balance = 90000  # history cannot explain this
    plugin.bot.account.floors = None
    plugin.bot.guard.set_enabled(True)
    run(plugin, 4)
    assert status(plugin) == "NO DATA"
    assert lock_lines(plugin) == [("Data", "see log")]
    plugin.api.ClosePosition.assert_not_called()


def test_status_word_ends_where_the_numbers_end(plugin):
    panel = plugin.panel
    assert panel.status_name.Text == "FTMO Guardian:"
    assert panel.status_name.Width + panel.status.Width == 52 + 98
    assert panel.status.TextAlignment is plugin.align_right


def test_account_number_is_never_logged(guard):
    guard.api.Positions = [position(2600)]
    run(guard)
    assert not any("1234" in c.args[0] for c in guard.api.Print.call_args_list)


# ---- side panel ----

def test_funded_hides_the_target_line(guard):
    assert guard.panel.target_row.IsVisible is True
    save_settings(guard, phase="Funded")
    run(guard)
    assert guard.panel.target_row.IsVisible is False
    assert guard.store["ftmo guard 1234 phase"] == "Funded"


def test_switching_account_never_carries_the_lock_or_the_switch_over(guard):
    guard.api.Positions = [position(2600)]
    run(guard)
    guard.api.ClosePosition.reset_mock()
    guard.api.Account.Number = 5678  # nothing saved for this one
    run(guard)
    guard.api.ClosePosition.assert_not_called()
    assert status(guard) == "INACTIVE"
    guard.api.Account.Number = 1234
    run(guard)
    assert status(guard) == "LOCKED"


def test_figures_of_another_account_are_not_used(guard):
    run(guard, 4)
    guard.api.Account.Number = 5678
    assert guard.bot.account.loss_state(0.5, 80) is None


def test_daily_number_follows_an_open_trade(guard):
    for loss, shown in ((100, "100 / 3,000"), (250, "250 / 3,000")):
        guard.api.Positions = [position(loss)]
        run(guard, 4)
        assert guard.panel.values["daily"].Text == shown


# ---- step 2: profit target and daily cap (Challenge) ----

def earlier_days(plugin, *profits):
    """Closed trades on days before today, and the balance they leave."""
    balance, trades = 100000, []
    for day, profit in enumerate(profits, start=2):
        balance += profit
        trades.append(types.SimpleNamespace(
            ClosingTime=fake_time(datetime(2026, 12, day, 12)),
            NetProfit=profit, Balance=balance))
    plugin.api.History = trades
    plugin.api.Account.Balance = balance
    run(plugin, 4)


def save_settings(plugin, phase=None, buffer=None, unit=None, stay=None,
                  cap=None, level=None):
    """Change settings the way the Parameters box does."""
    box = {}
    if phase:
        box["AccountType"] = "OneStep" + phase
    if unit:
        box["BufferInDollars"] = unit == "$"
    if buffer is not None:
        box["BufferAmount"] = float(buffer)
    if stay is not None:
        box["StayLockedAfterTarget"] = stay
    if cap is not None:
        box["DailyCapOn"] = cap
    if level is not None:
        box["DailyCapPercent"] = float(level)
    plugin.bot.guard.apply(box)


def gain(amount, number=1):
    return position(-amount, number)


def booked(plugin, profit):
    """The close has happened: its profit is now in the balance."""
    balance = plugin.api.Account.Balance + profit
    plugin.api.History = plugin.api.History + [types.SimpleNamespace(
        ClosingTime=fake_time(datetime(2026, 12, 8, 11)),
        NetProfit=profit, Balance=balance)]
    plugin.api.Account.Balance = balance
    plugin.api.Positions, plugin.api.PendingOrders = [], []


def test_target_plus_buffer_closes_everything_and_stays_locked(guard):
    earlier_days(guard, 3000, 3000, 3000)
    guard.api.Positions = [gain(1400)]  # 10,400: short of 10,000 + 500
    run(guard)
    guard.api.ClosePosition.assert_not_called()
    guard.api.Positions = [gain(1500)]
    guard.api.PendingOrders = [order()]
    run(guard)
    assert closes(guard) and guard.api.CancelPendingOrder.called
    assert lock_lines(guard) == [("Limit", "Target"), ("Until", "no reset")]
    assert popups(guard)[-1] == "Profit target reached"
    booked(guard, 1500)
    run(guard, 60)
    assert status(guard) == "LOCKED"
    assert guard.bot.guard.set_enabled(False) is False


def locked_at_target(guard):
    earlier_days(guard, 3000, 3000, 3000)
    guard.api.Positions = [gain(1500)]
    run(guard)
    assert status(guard) == "LOCKED"


def test_a_close_that_ends_short_of_the_target_unlocks(guard):
    locked_at_target(guard)
    booked(guard, 900)  # slippage: 9,900 of 10,000
    run(guard, 19)
    assert status(guard) == "LOCKED"  # the balance gets time to settle
    run(guard, 4)
    assert status(guard) == "ACTIVE"
    assert popups(guard)[-1] == "Closed short of the target: trading allowed again"
    guard.api.ClosePosition.reset_mock()
    guard.api.Positions = [gain(600, 2)]  # 10,500: target plus buffer again
    run(guard)
    assert closes(guard) and status(guard) == "LOCKED"


def test_short_of_the_buffer_only_is_not_short_of_the_target(guard):
    locked_at_target(guard)
    booked(guard, 1100)  # 10,100: passed, though under 10,500
    run(guard, 60)
    assert status(guard) == "LOCKED"


def test_no_unlock_while_something_is_still_open(guard):
    locked_at_target(guard)
    guard.api.Positions = [gain(200)]  # not closed yet and slipping
    run(guard, 60)
    assert status(guard) == "LOCKED"


def test_a_late_balance_does_not_unlock(guard):
    locked_at_target(guard)
    guard.api.Positions = []  # gone, balance not updated yet
    run(guard, 8)
    booked(guard, 1500)
    run(guard, 60)
    assert status(guard) == "LOCKED"


def test_buffer_in_dollars(guard):
    save_settings(guard, unit="$", buffer="100")
    earlier_days(guard, 3000, 3000, 3000)
    guard.api.Positions = [gain(1099)]
    run(guard)
    assert status(guard) == "ACTIVE"
    guard.api.Positions = [gain(1100)]
    run(guard)
    assert status(guard) == "LOCKED"
    assert guard.store["ftmo guard 1234 buffer unit"] == "$"


def test_without_stay_locked_it_closes_once_and_then_lets_you_trade(guard):
    save_settings(guard, stay=False)
    earlier_days(guard, 3000, 3000, 3000)
    guard.api.Positions = [gain(1500, 1)]
    run(guard)
    assert closes(guard) and status(guard) == "LOCKED"
    # the close happens: the profit is now in the balance
    guard.api.History = guard.api.History + [types.SimpleNamespace(
        ClosingTime=fake_time(datetime(2026, 12, 8, 11)),
        NetProfit=1500, Balance=110500)]
    guard.api.Account.Balance = 110500
    guard.api.Positions = []
    run(guard, 4)
    assert status(guard) == "ACTIVE"
    guard.api.ClosePosition.reset_mock()
    guard.api.Positions = [gain(0, 2)]
    run(guard, 8)
    guard.api.ClosePosition.assert_not_called()


def test_a_target_lock_keeps_the_choice_made_when_it_locked(guard):
    earlier_days(guard, 3000, 3000, 3000)
    guard.api.Positions = [gain(1500)]
    run(guard)
    booked(guard, 1500)
    save_settings(guard, stay=False)
    run(guard, 8)
    assert status(guard) == "LOCKED"


def test_ten_percent_without_consistency_only_warns(guard):
    earlier_days(guard, 8000)
    guard.api.Positions = [gain(2500)]  # 10,500 up, but 16,000 is needed
    run(guard, 8)
    guard.api.ClosePosition.assert_not_called()
    assert status(guard) == "ACTIVE"
    assert popups(guard) == [
        "10% reached, best day rule not met: need 16,000, have 10,500"]


def test_daily_cap_is_off_until_chosen(guard):
    run(guard, 4)
    guard.api.Positions = [gain(6000)]
    run(guard, 4)
    guard.api.ClosePosition.assert_not_called()


def test_daily_cap_triggers_at_exactly_half_the_target(guard):
    save_settings(guard, cap=True)
    run(guard, 4)
    guard.api.Positions = [gain(4999)]
    run(guard)
    assert status(guard) == "ACTIVE"
    guard.api.Positions = [gain(5000)]
    run(guard)
    assert closes(guard)
    assert lock_lines(guard) == [("Limit", "Daily cap"), ("Until", "00:00 CE(S)T")]
    assert guard.bot.guard.set_enabled(False) is False


def test_cap_level_can_be_changed(guard):
    save_settings(guard, cap=True, level="0.2")  # 0.2% of 10,000 = 20
    run(guard, 4)
    guard.api.Positions = [gain(20)]
    run(guard)
    assert status(guard) == "LOCKED"


def test_funded_has_no_target_or_cap(guard):
    save_settings(guard, phase="Funded", cap=True)
    earlier_days(guard, 3000, 3000, 3000)
    guard.api.Positions = [gain(6000)]
    run(guard, 4)
    guard.api.ClosePosition.assert_not_called()
    assert status(guard) == "ACTIVE"


def test_defaults_before_anything_is_chosen(guard):
    g = guard.bot.guard
    assert (g.margin, g.warning, g.phase) == (0.5, 80.0, "Challenge")
    assert (g.buffer_unit, g.buffer, g.stay_locked) == ("%", 0.5, True)
    assert (g.cap_on, g.cap) == (False, 50.0)


