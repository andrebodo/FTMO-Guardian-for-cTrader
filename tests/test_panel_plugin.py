"""Runs the built plugin against stand-ins for cTrader.

This checks the plugin's own logic, not that cTrader behaves this way.
"""

import ast
import sys
import types
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from build import build  # noqa: E402
from panel_logic import BOX_HEIGHT, PANEL_WIDTH, PANEL_Y, panel_left  # noqa: E402

LEFT = panel_left(1000)
PAD = "\u00a0\u00a0"


def rgb(r, g, b):
    return types.SimpleNamespace(A=255, R=r, G=g, B=b)


ASK, BID = rgb(0, 112, 192), rgb(240, 90, 34)
BUY_ORDER, SELL_ORDER = rgb(0, 100, 200), rgb(112, 48, 160)


def template(**changes):
    colors = dict(ForegroundColor=rgb(0, 0, 0), AskPriceLineColor=ASK,
                  BidPriceLineColor=BID, BuyColor=BUY_ORDER,
                  SellColor=SELL_ORDER)
    colors.update(changes)
    return types.SimpleNamespace(**colors)


class Event:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def __isub__(self, handler):
        self.handlers.remove(handler)
        return self


class ChartFrame:
    def __init__(self, chart):
        self.Chart = chart


def fake_time(value):
    ticks = int((value - datetime(1, 1, 1)).total_seconds() * 10000000)
    return types.SimpleNamespace(
        Year=value.year, Month=value.month, Day=value.day, Hour=value.hour,
        Minute=value.minute, Second=value.second, Ticks=ticks)


@pytest.fixture
def plugin(monkeypatch):
    names = ["Color", "TextBlock", "Button", "StackPanel", "Orientation", "Border",
             "Thickness", "TextBox", "HorizontalAlignment", "VerticalAlignment",
             "TextAlignment", "TextWrapping", "FontWeight", "CornerRadius", "Image", "SvgIcon", "Grid", "ComboBox", "CheckBox", "ScrollViewer",
             "ScrollBarVisibility", "TransactionType", "PopupNotificationState", "LocalStorageScope", "TradeType"]
    api_module = types.ModuleType("cAlgo.API")
    for name in names:
        mock = MagicMock(name=name)
        if name in ("TextBlock", "Button", "StackPanel", "Border", "TextBox", "Image", "Grid", "ComboBox", "CheckBox", "ScrollViewer"):
            mock.side_effect = lambda *a: MagicMock()
        if name == "Color":
            mock.FromArgb.side_effect = lambda *argb: argb  # colours stay distinct
        setattr(api_module, name, mock)
    api_module.ChartFrame = ChartFrame
    api_module.__all__ = names + ["ChartFrame"]
    clr = types.ModuleType("clr")
    clr.AddReference = lambda *a: None
    system = types.ModuleType("System")
    system.TimeSpan = MagicMock()
    for name, module in (("clr", clr), ("cAlgo", types.ModuleType("cAlgo")),
                         ("cAlgo.API", api_module), ("System", system)):
        monkeypatch.setitem(sys.modules, name, module)

    symbol = MagicMock(Bid=1.1000, Ask=1.1002, Digits=5, LotSize=100000,
                       VolumeInUnitsStep=1000, VolumeInUnitsMin=1000,
                       VolumeInUnitsMax=10000000,
                       PipSize=0.0001)
    symbol.QuantityToVolumeInUnits.side_effect = lambda lots: lots * 100000
    symbol.NormalizeVolumeInUnits.side_effect = lambda units: units
    symbol.Sentiment.SellPercentage = 43
    symbol.Sentiment.BuyPercentage = 57
    chart = MagicMock(SymbolName="EURUSD", TimeFrame="Minute", Id="chart-1",
                      Width=1000)
    chart.Bars.OpenTimes.Count = 0
    chart.ColorSettings = template()
    chart.ColorsChanged = Event()
    chart.MouseLeave = Event()
    api = MagicMock()
    api.Symbols.GetSymbol.return_value = symbol
    api.ChartManager = [ChartFrame(chart)]
    api.LocalStorage.GetString.side_effect = (
        lambda key, scope: "1.0" if key.startswith("ftmo size") else None)
    api.Account.Number = 1234
    api.PendingOrders = []
    api.Server.TimeInUtc = fake_time(datetime(2026, 12, 8, 12))
    api.Server.Time = fake_time(datetime(2026, 12, 8, 12))
    api.Transactions = [types.SimpleNamespace(
        Type=api_module.TransactionType.Deposit, Amount=100000,
        Time=fake_time(datetime(2026, 12, 1)))]
    api.History = []
    api.Watchlists = [
        types.SimpleNamespace(Name="Majors", SymbolNames=["EURUSD", "GBPUSD"]),
        types.SimpleNamespace(Name="Indices", SymbolNames=["US30.cash"])]
    api.Positions = []
    api.Account.Balance = 100000

    namespace = {"api": api}
    exec(compile(build(), "FTMOGuardian_main.py", "exec"), namespace)
    bot = namespace["FTMOGuardian"]()
    bot.on_start()
    # most tests use the panel with the pointer on it, so it is expanded
    bot.panels["chart-1"].on_mouse_move(types.SimpleNamespace(
        MouseX=LEFT + 10, MouseY=PANEL_Y + 5, YValue=1.1))
    bot.panels["chart-1"].close_ticks = 0  # collapse at once; delay has own tests
    return types.SimpleNamespace(bot=bot, api=api, chart=chart,
                                 log=namespace.get("log"),
                                 panel=bot.panels["chart-1"],
                                 trade_type=api_module.TradeType,
                                 red=api_module.Color.Red,
                                 right=api_module.HorizontalAlignment.Right,
                                 stretch=api_module.HorizontalAlignment.Stretch,
                                 align_left=api_module.TextAlignment.Left,
                                 align_right=api_module.TextAlignment.Right,
                                 no_wrap=api_module.TextWrapping.NoWrap,
                                 transparent=api_module.Color.Transparent,
                                 svg_icon=api_module.SvgIcon,
                                 bold=api_module.FontWeight.Bold)


def errors(plugin):
    return [c.args[0] for c in plugin.api.Print.call_args_list
            if c.args[0].startswith("ERROR")]


def mouse(x, y, price=1.1):
    return types.SimpleNamespace(MouseX=x, MouseY=y, YValue=price)


def test_starts_on_each_chart_and_shows_numbers(plugin):
    assert errors(plugin) == []
    assert plugin.panel.values["daily"].Text == "0 / 3,000"
    assert plugin.panel.values["max"].Text == "0 / 10,000"
    assert plugin.panel.values["target"].Text == "0 / 10,000"


def test_nothing_is_sent_without_a_click_or_drop(plugin):
    plugin.bot.on_timer()
    plugin.api.ExecuteMarketOrder.assert_not_called()
    plugin.api.PlaceLimitOrder.assert_not_called()
    plugin.api.PlaceStopOrder.assert_not_called()


def test_buy_click_sends_the_typed_size(plugin):
    plugin.panel.use_percent(25)
    plugin.panel.market_order("buy")
    plugin.api.ExecuteMarketOrder.assert_called_once_with(
        plugin.trade_type.Buy, "EURUSD", 25000, "FTMO Guardian")


def test_bad_size_sends_nothing(plugin):
    plugin.panel.size_box.Text = "abc"
    plugin.panel.market_order("sell")
    plugin.api.ExecuteMarketOrder.assert_not_called()


def test_dropping_buy_below_price_places_a_buy_limit(plugin):
    handle_y = PANEL_Y + BOX_HEIGHT + 5
    plugin.panel.on_mouse_down(mouse(LEFT + PANEL_WIDTH - 10, handle_y))
    plugin.panel.on_mouse_move(mouse(600, 500, 1.0950))
    plugin.panel.on_mouse_up(mouse(600, 500, 1.0950))
    plugin.panel.on_mouse_up(mouse(600, 500, 1.0950))
    plugin.api.PlaceLimitOrder.assert_called_once_with(
        plugin.trade_type.Buy, "EURUSD", 100000, 1.095, "FTMO Guardian")
    plugin.api.PlaceStopOrder.assert_not_called()


def test_letting_go_on_the_panel_places_nothing(plugin):
    handle_y = PANEL_Y + BOX_HEIGHT + 5
    plugin.panel.on_mouse_down(mouse(LEFT + 20, handle_y))
    plugin.panel.on_mouse_move(mouse(600, 500, 1.0950))
    plugin.panel.on_mouse_up(mouse(LEFT + 20, handle_y))
    plugin.api.PlaceLimitOrder.assert_not_called()
    plugin.api.PlaceStopOrder.assert_not_called()


def test_dragging_the_chart_itself_places_nothing(plugin):
    plugin.panel.on_mouse_down(mouse(600, 500))
    plugin.panel.on_mouse_move(mouse(700, 400))
    plugin.panel.on_mouse_up(mouse(700, 400))
    plugin.api.PlaceLimitOrder.assert_not_called()
    plugin.api.PlaceStopOrder.assert_not_called()


def test_a_lost_release_cannot_turn_a_later_click_into_an_order(plugin):
    handle_y = PANEL_Y + BOX_HEIGHT + 5
    plugin.panel.on_mouse_down(mouse(LEFT + PANEL_WIDTH - 10, handle_y))
    plugin.panel.on_mouse_move(mouse(600, 500, 1.0950))
    # the release is never reported; the user then clicks on the chart
    plugin.panel.on_mouse_down(mouse(600, 500, 1.0950))
    plugin.panel.on_mouse_up(mouse(600, 500, 1.0950))
    plugin.api.PlaceLimitOrder.assert_not_called()
    plugin.api.PlaceStopOrder.assert_not_called()
    assert plugin.chart.IsScrollingEnabled is not False


def test_built_file_needs_no_standard_library_files():
    # cTrader's plugin Python could not load "dataclasses" (2026-12-08), so
    # only modules built into the interpreter itself are allowed.
    allowed = {"clr", "cAlgo.API", "System", "_datetime", "math", "sys"}
    used = set()
    for node in ast.walk(ast.parse(build())):
        if isinstance(node, ast.Import):
            used.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            used.add(node.module)
    assert used - allowed == set()


def test_class_is_named_like_the_users_plugin():
    assert "\nclass FTMOGuardian():" in build()


def test_orders_do_not_depend_on_normalize_volume(plugin):
    # Real cTrader (2026-12-08): "No method matches given arguments for
    # Symbol.NormalizeVolumeInUnits: (<class 'float'>)".
    plugin.panel.symbol.NormalizeVolumeInUnits.side_effect = TypeError("no match")
    plugin.panel.size_box.Text = "0.02"
    plugin.panel.market_order("buy")
    plugin.api.ExecuteMarketOrder.assert_called_once_with(
        plugin.trade_type.Buy, "EURUSD", 2000, "FTMO Guardian")


def test_a_failed_order_is_shown_on_the_panel(plugin):
    plugin.api.ExecuteMarketOrder.side_effect = TypeError("boom")
    plugin.panel.size_box.Text = "0.02"
    plugin.panel.guarded_order(lambda: plugin.panel.market_order("buy"))
    assert plugin.panel.message.Text == "FAILED, see plugin log"


def test_plus_and_minus_move_size_by_one_lot_step(plugin):
    plugin.panel.size_box.Text = "0.02"
    plugin.panel.nudge(1)
    assert plugin.panel.size_box.Text == "0.03"
    plugin.panel.nudge(-1)
    plugin.panel.nudge(-1)
    plugin.panel.nudge(-1)
    assert plugin.panel.size_box.Text == "0.01"


def test_trader_stays_centred_when_the_chart_is_resized(plugin):
    plugin.chart.Width = 600
    plugin.bot.on_timer()
    assert plugin.panel.left == panel_left(600)
    y = PANEL_Y + BOX_HEIGHT + 5
    plugin.panel.on_mouse_down(mouse(panel_left(600) + 10, y))
    assert plugin.panel.drag_side == "sell"


def test_drag_handles_show_the_size(plugin):
    plugin.panel.size_box.Text = "0.07"
    plugin.panel.update()
    assert [h.Text for h in plugin.panel.handle_labels] == ["0.07 Lots"] * 2
    assert [g.Text for g in plugin.panel.grips] == [chr(0x283F)] * 2


def test_chart_has_no_save_button_and_no_background_box(plugin):
    assert not hasattr(plugin.panel, "save_default")
    assert "SAVE" not in build().split("class ChartPanel")[1].split("class FTMOGuardian")[0]
    assert "BOX_COLOR" not in build()


def test_a_successful_order_leaves_no_text_on_the_chart(plugin):
    plugin.api.ExecuteMarketOrder.return_value.IsSuccessful = True
    plugin.panel.market_order("buy")
    assert plugin.panel.message.Text == ""


def test_bar_close_is_bold_red_and_apart_from_the_numbers(plugin):
    namespace_color = plugin.panel.values["bar"].ForegroundColor
    assert namespace_color is plugin.red
    assert plugin.panel.values["bar"].FontWeight is plugin.bold
    numbers = [c.args[0] for c in plugin.panel.numbers.AddChild.call_args_list]
    assert len(numbers) == 8  # status, Daily, Max, Target, two goals, two lock lines
    added = [c.args[0] for c in plugin.chart.AddControl.call_args_list]
    assert plugin.panel.bar_line in added


def test_too_many_decimals_turns_the_box_red_and_stops_trading(plugin):
    panel = plugin.panel
    panel.size_box.Text = "1.2222"
    panel.check_size()
    assert panel.size_box.Text == "1.2222"  # left as typed
    assert panel.size_field.BackgroundColor == (255, 160, 62, 66)
    assert panel.sell.IsEnabled is False and panel.buy.IsEnabled is False
    assert panel.handles.Opacity < 1
    panel.on_mouse_down(mouse(panel.left + 10, PANEL_Y + BOX_HEIGHT + 5))
    assert panel.drag_side is None
    panel.market_order("buy")
    plugin.api.ExecuteMarketOrder.assert_not_called()


def test_a_corrected_size_restores_trading(plugin):
    panel = plugin.panel
    for text in ("1.2222", "1.22"):
        panel.size_box.Text = text
        panel.check_size()
    assert panel.size_field.BackgroundColor == (255, 31, 41, 55)
    assert panel.sell.IsEnabled is True and panel.buy.IsEnabled is True
    assert panel.handles.Opacity == 1


def test_plus_recovers_from_a_bad_size(plugin):
    plugin.panel.size_box.Text = "1.2222"
    plugin.panel.nudge(1)
    assert plugin.panel.size_box.Text == "1.23"


def test_missing_sentiment_hides_the_colours(plugin):
    plugin.panel.symbol.Sentiment.SellPercentage = 0
    plugin.panel.symbol.Sentiment.BuyPercentage = 0
    plugin.panel.update()
    assert plugin.panel.sell_bar.IsVisible is False
    assert plugin.panel.buy_bar.IsVisible is False


def test_price_buttons_show_the_last_digit_small(plugin):
    sell_big, sell_small = plugin.panel.sell_price
    buy_big, buy_small = plugin.panel.buy_price
    assert (sell_big.Text, sell_small.Text) == ("1.1000", "0")
    assert (buy_big.Text, buy_small.Text) == ("1.1002", "0")
    assert sell_big.FontSize > sell_small.FontSize


def test_big_size_on_the_drag_buttons(plugin):
    plugin.panel.size_box.Text = "100"
    plugin.panel.update()
    assert [h.Text for h in plugin.panel.handle_labels] == ["100.00 Lots"] * 2
    assert [h.FontSize for h in plugin.panel.handle_labels] == [10, 10]


def test_shadows_sit_behind_the_trader_and_follow_it(plugin):
    panel = plugin.panel
    added = [c.args[0] for c in plugin.chart.AddControl.call_args_list]
    assert len(panel.shadows) == 24  # 2 layers: 2 Ls, 8 boxes, 2 closed tiles
    first_shadow = min(added.index(s[0]) for s in panel.shadows)
    assert added.index(panel.box) > first_shadow
    assert all(s[0].IsHitTestVisible is False for s in panel.shadows)
    before = [s[0].Margin for s in panel.shadows]
    plugin.chart.Width = 600
    panel.update()
    assert len(before) == len([s[0].Margin for s in panel.shadows])


def test_bar_close_label_is_in_capitals():
    assert 'name.Text = "BAR CLOSE"' in build()


def test_checking_the_size_leaves_the_text_box_alone(plugin):
    # recolouring or rewriting the box while typing may move the cursor
    box = plugin.panel.size_box
    box.Text = "0.01"
    before = (box.BackgroundColor, box.MaxLength)
    for text in ("0.015", "0.0155", "0.01"):
        box.Text = text
        plugin.panel.check_size()
        plugin.panel.update()
        assert box.Text == text
        assert (box.BackgroundColor, box.MaxLength) == before


def test_legs_trade_and_fade_with_their_buttons(plugin):
    panel = plugin.panel
    panel.size_box.Text = "1.2222"
    panel.check_size()
    assert panel.sell_leg.IsEnabled is False and panel.buy_leg.IsEnabled is False


def test_one_l_shape_per_side_sits_under_see_through_buttons(plugin):
    panel = plugin.panel
    added = [c.args[0] for c in plugin.chart.AddControl.call_args_list]
    assert len(panel.shapes) == 2
    for image, at in panel.shapes:
        assert added.index(image) < added.index(panel.box)
        assert image.IsHitTestVisible is False
    for control in (panel.sell, panel.sell_leg, panel.buy, panel.buy_leg):
        assert control.BackgroundColor is plugin.transparent
    panel.size_box.Text = "1.2222"
    panel.check_size()
    assert all(image.Opacity < 1 for image, at in panel.shapes)



def test_sell_and_buy_cast_an_l_shaped_shadow(plugin):
    sources = [shape.Source for shape, at in plugin.panel.shadows
               if shape.Source is plugin.svg_icon.return_value]
    assert len(sources) == 4  # one L per side, per layer
    svgs = [c.args[0] for c in plugin.svg_icon.call_args_list]
    assert sum('fill="#000000"' in svg for svg in svgs) == 4


def test_typing_is_no_longer_logged():
    assert "size box typed" not in build()


def storage(plugin):
    """Make saved settings behave like a real store, starting empty."""
    store = {}
    plugin.api.LocalStorage.SetString.side_effect = lambda k, v, scope: store.__setitem__(k, v)
    plugin.api.LocalStorage.GetString.side_effect = lambda k, scope: store.get(k)
    return store


def added_items(combo):
    return [c.args[0] for c in combo.AddItem.call_args_list]


def test_with_nothing_saved_every_symbol_starts_at_a_tenth(plugin):
    storage(plugin)
    plugin.panel.reload_size()
    assert plugin.panel.size_box.Text == "0.1"
    plugin.panel.use_percent(50)
    assert plugin.panel.size_box.Text == "0.05"


def test_settings_list_the_chosen_watchlist_with_dropdowns(plugin):
    storage(plugin)
    settings = plugin.bot.settings
    settings.symbols = None
    settings.refresh()
    # cTrader ignores padding on a dropdown, so the names carry their own
    assert added_items(settings.watchlist) == [PAD + "Majors", PAD + "Indices"]
    assert settings.watchlist.SelectedItem == PAD + "Majors"
    assert sorted(settings.pickers) == ["EURUSD", "GBPUSD"]
    assert settings.pickers["GBPUSD"].box.Text == "0.1"


def test_picking_another_watchlist_changes_the_rows_and_is_remembered(plugin):
    store = storage(plugin)
    settings = plugin.bot.settings
    settings.pick_watchlist("Indices")
    settings.refresh()
    assert list(settings.pickers) == ["US30.cash"]
    assert store["ftmo watchlist"] == "Indices"


def test_picking_a_size_saves_it_and_updates_the_chart(plugin):
    store = storage(plugin)
    plugin.bot.settings.pick_size("EURUSD", "0.4")
    assert store["ftmo size EURUSD"] == "0.4"
    assert plugin.panel.size_box.Text == "0.4"
    plugin.panel.use_percent(25)
    assert plugin.panel.size_box.Text == "0.1"


def test_the_side_panel_holds_only_watchlist_and_sizes(plugin):
    storage(plugin)
    size_field(plugin)
    block = plugin.bot.settings
    for gone in ("tabs", "pages", "guard_check", "margin", "delay",
                 "bar_close_check", "save", "info"):
        assert not hasattr(block, gone), gone
    assert block.watchlist is not None and "EURUSD" in block.pickers


def test_without_any_watchlist_the_open_charts_are_listed(plugin):
    storage(plugin)
    plugin.api.Watchlists = []
    plugin.bot.settings.symbols = None
    plugin.bot.settings.refresh()
    assert list(plugin.bot.settings.pickers) == ["EURUSD"]


def handle_colors(panel):
    return [part.BackgroundColor for part in panel.handle_boxes]


def test_buy_takes_the_ask_line_colour_and_sell_the_bid_line_colour(plugin):
    panel = plugin.panel
    assert (panel.sell_bar.BackgroundColor, panel.buy_bar.BackgroundColor) == (BID, ASK)
    drawn = [c.args[0] for c in plugin.svg_icon.call_args_list]
    assert any('#F05A22' in svg for svg in drawn)
    assert any('#0070C0' in svg for svg in drawn)


def test_drag_boxes_take_the_order_colours(plugin):
    assert handle_colors(plugin.panel) == [SELL_ORDER, BUY_ORDER]


def test_drag_line_uses_the_order_colour(plugin):
    plugin.panel.drag_side = "buy"
    plugin.panel.on_mouse_move(mouse(5, 400, 1.2))
    assert plugin.chart.DrawHorizontalLine.call_args.args[2] is BUY_ORDER


def test_panel_follows_a_change_of_chart_colours(plugin):
    new_ask, new_sell, new_text = rgb(1, 2, 3), rgb(4, 5, 6), rgb(7, 8, 9)
    plugin.chart.ColorSettings = template(
        AskPriceLineColor=new_ask, SellColor=new_sell, ForegroundColor=new_text)
    plugin.svg_icon.reset_mock()
    assert len(plugin.chart.ColorsChanged.handlers) == 1
    plugin.chart.ColorsChanged.handlers[0](None)
    panel = plugin.panel
    assert panel.buy_bar.BackgroundColor is new_ask
    assert handle_colors(panel)[0] is new_sell
    assert any('#010203' in c.args[0] for c in plugin.svg_icon.call_args_list)
    assert panel.values["daily"].ForegroundColor is new_text
    assert panel.message.ForegroundColor is new_text
    assert errors(plugin) == []


def test_closing_a_panel_stops_watching_colours(plugin):
    plugin.panel.remove()
    assert plugin.chart.ColorsChanged.handlers == []


def test_without_shapes_the_buttons_take_the_colours(plugin):
    panel = plugin.panel
    panel.shapes = []
    panel.apply_colors()
    assert (panel.sell.BackgroundColor, panel.sell_leg.BackgroundColor) == (BID, BID)
    assert (panel.buy.BackgroundColor, panel.buy_leg.BackgroundColor) == (ASK, ASK)



def colour_lines(plugin):
    return [c.args[0] for c in plugin.api.Print.call_args_list
            if c.args[0].startswith("Colours")]


def test_log_says_which_colours_were_read(plugin):
    assert colour_lines(plugin) == [
        "Colours EURUSD (start): ask #0070C0 bid #F05A22 buy #0064C8 "
        "sell #7030A0 shapes 2"]
    plugin.chart.ColorsChanged.handlers[0](None)
    assert colour_lines(plugin)[-1].startswith("Colours EURUSD (changed):")


def test_a_colour_failure_is_logged_and_the_panel_still_opens(plugin):
    plugin.chart.ColorSettings = template(AskPriceLineColor=None)
    plugin.bot.panels.clear()
    plugin.bot.sync_charts()
    assert "chart-1" in plugin.bot.panels
    assert any(e.startswith("ERROR chart colours") for e in errors(plugin))


def test_log_names_the_build_that_is_running(plugin):
    stamp = build().split('BUILD = "')[1].split('"')[0]
    assert len(stamp) == 6
    printed = [c.args[0] for c in plugin.api.Print.call_args_list]
    assert "FTMO Guardian starting, build " + stamp in printed


def size_field(plugin, name="EURUSD"):
    settings = plugin.bot.settings
    settings.symbols = None
    settings.refresh()
    return settings.pickers[name]


def typed(field, text):
    field.box.Text = text
    field.typed()


def test_a_typed_size_is_saved_and_reaches_the_chart(plugin):
    store = storage(plugin)
    field = size_field(plugin)
    typed(field, "0.37")
    assert store["ftmo size EURUSD"] == "0.37"
    assert plugin.panel.size_box.Text == "0.37"
    assert field.field.BackgroundColor == (255, 31, 41, 55)


@pytest.mark.parametrize("bad", ["", "abc", "0.", "0", "0.015", "5000"])
def test_a_bad_typed_size_turns_red_and_falls_back_to_the_lowest(plugin, bad):
    store = storage(plugin)
    field = size_field(plugin)
    typed(field, "0.5")
    typed(field, bad)
    assert field.field.BackgroundColor == (255, 160, 62, 66)
    assert store["ftmo size EURUSD"] == "0.01"
    assert field.box.Text == bad  # never rewritten while typing


def test_sizes_are_right_aligned(plugin):
    storage(plugin)
    field = size_field(plugin)
    assert field.box.TextAlignment is not None
    headings = {c.args[0].Child.Text: c.args[0].Child
                for c in plugin.bot.settings.table.AddChild.call_args_list
                if c.args[1] == 0}
    assert headings["100% size"].HorizontalAlignment is plugin.right


def over_prices():
    return mouse(LEFT + 10, PANEL_Y + 5)


def away():
    return mouse(5, 400)


def parts_below(panel):
    return [panel.size_row, panel.percent_row, panel.handles, panel.bars]


def shows(panel):
    return {part.IsVisible for part in parts_below(panel)}


def test_only_sell_and_buy_show_until_the_pointer_is_on_them(plugin):
    panel = plugin.panel
    panel.on_mouse_move(away())
    assert shows(panel) == {False}
    assert [image.IsVisible for image, at in panel.shapes] == [False, False]
    assert (panel.sell.BackgroundColor, panel.buy.BackgroundColor) == (BID, ASK)
    # the tiles let the pointer through, so the chart can see it arrive
    assert panel.sell.IsHitTestVisible is False
    panel.on_mouse_move(over_prices())
    assert shows(panel) == {True}
    assert panel.sell.IsHitTestVisible is True
    assert panel.sell.BackgroundColor is plugin.transparent


def test_a_new_chart_starts_collapsed(plugin):
    plugin.bot.panels.clear()
    plugin.bot.sync_charts()
    assert shows(plugin.bot.panels["chart-1"]) == {False}


def test_stays_open_anywhere_inside_the_full_panel(plugin):
    panel = plugin.panel
    for y in (PANEL_Y + 40, PANEL_Y + BOX_HEIGHT + 5, PANEL_Y + BOX_HEIGHT + 22):
        panel.on_mouse_move(mouse(LEFT + 150, y))
        assert shows(panel) == {True}, y


def test_the_hidden_area_does_not_open_it(plugin):
    panel = plugin.panel
    panel.on_mouse_move(away())
    panel.on_mouse_move(mouse(LEFT + 10, PANEL_Y + BOX_HEIGHT + 5))
    assert shows(panel) == {False}
    panel.on_mouse_down(mouse(LEFT + 10, PANEL_Y + BOX_HEIGHT + 5))
    assert panel.drag_side is None


def test_stays_open_while_dragging_and_closes_after_the_drop(plugin):
    panel = plugin.panel
    panel.on_mouse_down(mouse(LEFT + 10, PANEL_Y + BOX_HEIGHT + 5))
    panel.on_mouse_move(away())
    assert shows(panel) == {True}
    panel.on_mouse_up(mouse(5, 400, 1.2))
    assert shows(panel) == {False}


def test_leaving_the_chart_closes_it(plugin):
    panel = plugin.panel
    leave = plugin.chart.MouseLeave.handlers[0]
    leave(over_prices())  # a leave reported from inside is ignored
    assert shows(panel) == {True}
    leave(mouse(LEFT + 10, -3))
    assert shows(panel) == {False}


def test_bar_close_and_numbers_are_left_alone(plugin):
    panel = plugin.panel
    before = (panel.bar_line.IsVisible, panel.numbers.IsVisible)
    panel.on_mouse_move(away())
    assert (panel.bar_line.IsVisible, panel.numbers.IsVisible) == before


def test_failure_message_stays_when_collapsed_on_one_line(plugin):
    panel = plugin.panel
    panel.say("REJECTED: not\nenough   money")
    panel.on_mouse_move(away())
    assert panel.message.Text == "REJECTED: not enough money"
    assert panel.footer.IsVisible is not False
    assert panel.message.IsVisible is not False


def test_message_is_left_aligned_with_the_panel(plugin):
    panel = plugin.panel
    assert panel.message.TextAlignment is plugin.align_left
    assert panel.message.TextWrapping is plugin.no_wrap
    assert panel.message.Width >= 400


def test_list_is_ctraders_own_dropdown_so_it_floats_over_the_rows(plugin):
    storage(plugin)
    field = size_field(plugin)
    assert added_items(field.list) == field.options
    assert "250" not in field.options  # EURUSD here stops at 100 lots
    # the type-in box covers the dropdown's text and leaves its arrow free
    assert field.field.Width < field.list.Width


def test_picking_from_the_list_fills_the_box(plugin):
    store = storage(plugin)
    field = size_field(plugin)
    assert "2.0" in field.options
    field.picked("2.0")
    assert field.box.Text == "2.0"
    assert store["ftmo size EURUSD"] == "2"


def test_a_typed_size_clears_the_list_choice_so_it_can_be_picked_again(plugin):
    storage(plugin)
    field = size_field(plugin)
    field.list.SelectedItem = "0.1"
    typed(field, "0.37")
    assert field.list.SelectedIndex == -1
    field.picked(None)  # what clearing the choice reports
    assert field.box.Text == "0.37"


def test_watchlist_name_is_padded_off_the_edge(plugin):
    storage(plugin)
    size_field(plugin)
    assert plugin.bot.settings.watchlist.Padding is not None


def test_picking_a_padded_watchlist_name_saves_the_real_name(plugin):
    store = storage(plugin)
    plugin.bot.settings.pick_watchlist(PAD + "Indices")
    assert store["ftmo watchlist"] == "Indices"


def test_a_saved_whole_lot_size_opens_with_one_decimal(plugin):
    store = storage(plugin)
    store["ftmo size EURUSD"] = "2"
    field = size_field(plugin)
    assert field.box.Text == "2.0"
    assert field.list.SelectedItem == "2.0"


def timer(plugin, times):
    for _ in range(times):
        plugin.bot.on_timer()


def test_collapse_waits_half_a_second_by_default(plugin):
    storage(plugin)
    plugin.bot.panels.clear()
    plugin.bot.sync_charts()
    panel = plugin.bot.panels["chart-1"]
    panel.on_mouse_move(over_prices())
    panel.on_mouse_move(away())
    timer(plugin, 2)
    assert shows(panel) == {True}
    timer(plugin, 1)
    assert shows(panel) == {False}


def test_coming_back_in_time_keeps_it_open(plugin):
    panel = plugin.panel
    panel.close_ticks = 3
    panel.on_mouse_move(away())
    timer(plugin, 2)
    panel.on_mouse_move(over_prices())
    timer(plugin, 10)
    assert shows(panel) == {True}


def test_moving_about_outside_does_not_put_off_the_collapse(plugin):
    panel = plugin.panel
    panel.close_ticks = 3
    for _ in range(3):
        panel.on_mouse_move(away())
        timer(plugin, 1)
    assert shows(panel) == {False}




# ---- what a size is worth ----

def valued(plugin, convert=None):
    """EURUSD at 1.1, a USD account, and a way to read the value column."""
    storage(plugin)
    symbol = plugin.api.Symbols.GetSymbol.return_value
    symbol.TickSize, symbol.TickValue = 0.00001, 0.00001
    symbol.QuoteAsset.Convert.side_effect = convert or (lambda to, amount: amount)
    plugin.api.Account.Asset.Name = "USD"
    plugin.bot.settings.value_noted.clear()  # forget the start-up stand-ins
    plugin.api.Print.reset_mock()
    size_field(plugin)
    return plugin.bot.settings


def test_value_column_shows_what_the_size_is_worth_now(plugin):
    settings = valued(plugin)
    assert settings.value_heading.Text == "Value USD"
    assert settings.values["EURUSD"].Text == "11,000"  # 0.1 x 100,000 x 1.1


def test_value_follows_the_size_and_the_price(plugin):
    settings = valued(plugin)
    typed(settings.pickers["EURUSD"], "0.5")
    assert settings.values["EURUSD"].Text == "55,000"
    plugin.api.Symbols.GetSymbol.return_value.Bid = 1.2
    timer(plugin, 4)
    assert settings.values["EURUSD"].Text == "60,000"


def test_value_is_converted_to_the_account_currency(plugin):
    settings = valued(plugin, lambda to, amount: amount * 2)
    assert settings.values["EURUSD"].Text == "22,000"


def test_value_uses_the_tick_value_if_conversion_fails(plugin):
    def broken(to, amount):
        raise TypeError("not callable from Python")
    settings = valued(plugin, broken)
    assert settings.values["EURUSD"].Text == "11,000"


def test_no_price_shows_a_dash(plugin):
    settings = valued(plugin)
    plugin.api.Symbols.GetSymbol.return_value.Bid = 0
    timer(plugin, 4)
    assert settings.values["EURUSD"].Text == "-"


def test_how_each_value_was_worked_out_is_logged_once(plugin):
    valued(plugin)
    timer(plugin, 12)
    said = [c.args[0] for c in plugin.api.Print.call_args_list
            if c.args[0].startswith("Value EURUSD")]
    assert said == ["Value EURUSD: 10000 units at 1.1, converted 11000, "
                    "tick value 11000"]


def test_value_column_fills_the_width(plugin):
    storage(plugin)
    field = size_field(plugin)
    table = plugin.bot.settings.table
    column = table.Columns.__getitem__.return_value
    fixed = [c.args[0] for c in column.SetWidthInPixels.call_args_list][-2:]
    assert fixed == [74, 74]  # instrument and size
    assert column.SetWidthInStars.call_args.args == (1,)  # value takes the rest
    assert table.HorizontalAlignment is plugin.stretch
    assert field.control.Width == 70 <= fixed[1]  # the field and its arrow
    assert field.list.Width == 70 and field.field.Width == 46
    cells = {}
    for c in table.AddChild.call_args_list:
        cells.setdefault(c.args[2], c.args[0])
    assert (cells[0].Width, cells[1].Width) == (74, 74)
    assert cells[2].HorizontalAlignment is plugin.stretch


def test_the_value_row_lines_up_with_the_table(plugin):
    storage(plugin)
    size_field(plugin)
    block = plugin.bot.settings
    placed = {(c.args[1], c.args[2]): c.args[0]
              for c in block.value_line.AddChild.call_args_list}
    assert placed[(0, 1)] is block.value_field  # over the size column
    assert block.value_field.Width == 70  # as wide as a size field
    button = placed[(0, 2)]
    assert button.HorizontalAlignment is plugin.right  # table's right edge
    assert block.value_line.HorizontalAlignment is plugin.stretch


def apply_value(settings, text):
    settings.value_box.Text = text
    settings.apply_value()


def test_apply_to_all_sets_each_size_closest_to_the_value(plugin):
    settings = valued(plugin)  # 1 lot is 110,000
    store = plugin.bot.settings.sizes
    apply_value(settings, "5,000")  # 0.045 lots
    assert store.get("EURUSD") == 0.05 and store.get("GBPUSD") == 0.05
    assert plugin.panel.size_box.Text == "0.05"
    assert settings.pickers["EURUSD"].box.Text == "0.05"
    assert settings.values["EURUSD"].Text == "5,500"


def test_the_value_typed_is_remembered(plugin):
    settings = valued(plugin)
    apply_value(settings, "5000")
    settings.symbols = None
    settings.refresh()
    assert settings.value_box.Text == "5000"


def test_a_bad_value_turns_red_and_changes_nothing(plugin):
    settings = valued(plugin)
    typed(settings.pickers["EURUSD"], "0.3")
    apply_value(settings, "lots please")
    assert settings.value_field.BackgroundColor == (255, 160, 62, 66)
    assert settings.sizes.get("EURUSD") == 0.3


def test_without_a_price_the_size_is_left_alone(plugin):
    settings = valued(plugin)
    typed(settings.pickers["EURUSD"], "0.3")
    plugin.api.Symbols.GetSymbol.return_value.Bid = 0
    apply_value(settings, "5000")
    assert settings.sizes.get("EURUSD") == 0.3


def test_nothing_is_resized_until_apply_is_pressed(plugin):
    settings = valued(plugin)
    typed(settings.pickers["EURUSD"], "0.3")
    settings.value_box.Text = "5000"
    timer(plugin, 8)
    assert settings.sizes.get("EURUSD") == 0.3
