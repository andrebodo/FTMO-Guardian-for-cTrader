import pytest
from datetime import datetime

from ftmo_rules import ClosedTrade, required_profit
from panel_logic import (BOX_HEIGHT, GAP, HANDLE_HEIGHT, PANEL_WIDTH, PANEL_Y,
                         bar_period, format_countdown, handle_at, over_panel,
                         panel_left, parse_lots, pending_kind, size_for,
                         lots_text, split_price,
                         handle_font_size, handle_text,
                         element_rects,
                         l_shape_svg,
                         default_size, size_options, list_text, sentiment_widths,
                         storage_key, used_of_limit)

NOW = datetime(2026, 12, 8, 12, 0)


def trade(day, net):
    return ClosedTrade(datetime(2026, 12, day, 10, 0), net, 0.0)


def test_required_profit_is_ten_percent_without_a_big_day():
    assert required_profit(100000, [], NOW, 0.0) == 10000


def test_required_profit_is_twice_a_big_day():
    assert required_profit(100000, [trade(2, 4000), trade(2, 2000)], NOW, 0.0) == 12000


def test_open_profit_counts_towards_today():
    assert required_profit(100000, [trade(8, 3000)], NOW, 2500) == 11000


def test_size_is_a_share_of_default_rounded_down_to_the_lot_step():
    assert size_for(1.0, 25, 0.01, 0.01) == 0.25
    assert size_for(0.05, 50, 0.01, 0.01) == 0.02
    assert size_for(2.0, 100, 0.01, 0.01) == 2.0


def test_size_below_the_minimum_is_zero():
    assert size_for(0.02, 25, 0.01, 0.01) == 0.0


def test_typed_size_is_read():
    assert parse_lots("1.00", 0.01, 0.01) == 1.0
    assert parse_lots(" 0,5 ", 0.01, 0.01) == 0.5
    assert parse_lots("0.29", 0.01, 0.01) == 0.29


def test_bad_typed_size_is_rejected_not_rounded():
    for text in ("", "abc", "0", "-1", "0.001", "nan", "inf", "1.2222", "0.129"):
        assert parse_lots(text, 0.01, 0.01) is None, text


def test_size_above_the_maximum_is_rejected():
    assert parse_lots("50", 0.01, 0.01, 50) == 50
    assert parse_lots("50.01", 0.01, 0.01, 50) is None


def test_lots_are_written_in_full():
    assert lots_text(333330.01) == "333330.01"
    assert lots_text(0.1 + 0.2) == "0.3"
    assert lots_text(2.0) == "2"


def test_drop_side_decides_stop_or_limit():
    assert pending_kind("buy", 1.1010, 1.1000, 1.1002) == "stop"
    assert pending_kind("buy", 1.0990, 1.1000, 1.1002) == "limit"
    assert pending_kind("sell", 1.1010, 1.1000, 1.1002) == "limit"
    assert pending_kind("sell", 1.0990, 1.1000, 1.1002) == "stop"


def test_panel_is_centred_on_the_chart():
    assert panel_left(1000) == (1000 - PANEL_WIDTH) // 2
    assert panel_left(0) == 0


def test_handles_sit_under_the_box_sell_left_buy_right():
    left = 400
    y = PANEL_Y + BOX_HEIGHT + HANDLE_HEIGHT / 2
    assert handle_at(left + 10, y, left) == "sell"
    assert handle_at(left + PANEL_WIDTH - 10, y, left) == "buy"
    assert handle_at(left + PANEL_WIDTH + 10, y, left) is None
    assert handle_at(left - 10, y, left) is None
    assert handle_at(left + 10, PANEL_Y + 10, left) is None
    assert handle_at(left + PANEL_WIDTH / 2, y, left) is None  # the gap
    assert GAP > 0


def test_over_panel_covers_box_and_handles_only():
    assert over_panel(410, PANEL_Y + 10, 400)
    assert over_panel(410, PANEL_Y + BOX_HEIGHT + 5, 400)
    assert not over_panel(400 + PANEL_WIDTH + 50, PANEL_Y + 10, 400)
    assert not over_panel(410, 300, 400)


def test_countdown_reads_like_a_clock():
    assert format_countdown(35) == "00:35"
    assert format_countdown(3725) == "1:02:05"
    assert format_countdown(2 * 86400 + 3 * 3600) == "2d 3h"
    assert format_countdown(-1) == "00:00"


def test_bar_period_ignores_gaps():
    assert bar_period([0, 60, 120, 600, 660]) == 60
    assert bar_period([0]) is None


def test_used_of_limit_has_no_decimals():
    assert used_of_limit(194.4, 10000) == "194 / 10,000"


def test_storage_key_keeps_only_safe_characters():
    assert storage_key("US30.cash") == "ftmo size US30 cash"


def test_sentiment_splits_the_bar():
    assert sentiment_widths(57, 43, 100) == (43, 57)


def test_sentiment_without_data_is_not_shown_as_all_buyers():
    assert sentiment_widths(0, 0, 100) is None


def test_trader_lands_on_whole_pixels():
    # half pixels blur text
    for width in (999, 1000, 1001.5):
        assert panel_left(width) == int(panel_left(width))
    assert (PANEL_WIDTH - 2 * GAP) % 3 == 0
    assert (PANEL_WIDTH - GAP) % 2 == 0


def test_digits_past_the_pip_are_the_small_ones():
    # taken from cTrader's own panel
    assert split_price(160.777, 3, 0.01) == ("160.77", "7")   # USDJPY
    assert split_price(1.08662, 5, 0.0001) == ("1.0866", "2")  # EURUSD
    assert split_price(50707.0, 2, 1.0) == ("50707.", "00")    # BTCUSD


def test_price_with_nothing_past_the_pip_has_no_small_part():
    assert split_price(1234.5, 1, 0.1) == ("1234.5", "")


def test_drag_button_writes_size_like_ctrader():
    assert handle_text(1000.0, "1000", 0.01) == "1 000.00 Lots"
    assert handle_text(1.0, "1", 0.01) == "1.00 Lots"
    assert handle_text(3.0, "3", 1.0) == "3 Lots"


def test_drag_button_shows_a_bad_size_as_typed():
    assert handle_text(None, "1.2222", 0.01) == "1.2222 Lots"


def test_long_sizes_get_smaller_text():
    assert handle_font_size("1 000.00 Lots") == 10
    assert handle_font_size("100 000.00 Lots") == 9
    assert handle_font_size("10 000 000.00 Lots") == 8


def test_every_element_has_a_place_inside_the_trader():
    rects = element_rects()
    assert len(rects) == 12  # 2 prices, 2 legs, 3 size row, 3 percents, 2 handles
    for x, y, width, height in rects:
        assert 0 <= x and x + width <= PANEL_WIDTH
        assert 0 <= y and y + height <= BOX_HEIGHT + HANDLE_HEIGHT
    assert rects[-1] == ((PANEL_WIDTH + GAP) // 2, BOX_HEIGHT,
                         (PANEL_WIDTH - GAP) // 2, HANDLE_HEIGHT)


def test_sell_and_buy_wrap_round_the_size_row():
    top_sell, top_buy, leg_sell, leg_buy, minus, box, plus = element_rects()[:7]
    # each leg hangs from its price tile, at the outer edge
    assert leg_sell[:2] == (0, top_sell[3])
    assert leg_buy[0] + leg_buy[2] == PANEL_WIDTH and leg_buy[1] == top_buy[3]
    # - size + sit between the legs
    assert leg_sell[2] < minus[0] < box[0] < plus[0] < leg_buy[0]
    assert plus[0] + plus[2] < leg_buy[0]
    assert box[2] < 60


def path_points(svg):
    path = svg.split(' d="')[1].split('"')[0]
    return [tuple(map(float, token.split(","))) for token in path.split()
            if "," in token]


def test_l_shape_is_one_closed_path_with_the_leg_on_the_left():
    svg = l_shape_svg(77, 24, 30, 48, 4, "#E0434F")
    assert svg.startswith("<svg") and 'fill="#E0434F"' in svg
    assert ' Z"' in svg
    points = path_points(svg)
    assert (30, 24) in points          # the inside corner is curved
    assert max(x for x, y in points if y == 48) <= 30  # only the leg reaches down


def test_buy_shape_is_the_mirror_image():
    left = path_points(l_shape_svg(77, 24, 30, 48, 4, "#000000"))
    right = path_points(l_shape_svg(77, 24, 30, 48, 4, "#000000", mirrored=True))
    assert right == [(77 - x, y) for x, y in left]


def test_size_defaults_to_a_tenth_of_a_lot():
    assert default_size(0.01, 0.01, 100) == 0.1


def test_default_size_stays_inside_what_the_symbol_allows():
    assert default_size(1.0, 1.0, 100) == 1.0
    assert default_size(0.01, 0.01, 0.05) == 0.05


def test_size_list_is_the_one_asked_for():
    assert size_options(0.01, 0.01, 1000) == [
        0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1,
        2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 30, 40, 50, 100, 250, 500, 1000]


def test_size_list_stops_at_what_the_symbol_allows():
    options = size_options(0.1, 0.1, 5)
    assert options[0] == 0.1 and options[-1] == 5
    assert 0.05 not in options


def test_size_list_always_holds_the_lowest_size():
    assert size_options(0.01, 0.02, 1)[0] == 0.02


@pytest.mark.parametrize("lots, shown", [
    (0.01, "0.01"), (0.05, "0.05"), (0.1, "0.1"), (1, "1.0"), (2.0, "2.0"),
    (9, "9.0"), (2.5, "2.5"), (10, "10"), (250, "250"), (1000, "1000")])
def test_single_digit_lots_show_one_decimal_in_the_list(lots, shown):
    assert list_text(lots) == shown



# ---- size from a value ----

@pytest.mark.parametrize("target, per_lot, lots", [
    (5000, 26550, 0.19),    # 0.188 -> closest is 0.19
    (5000, 130150, 0.04),   # 0.038
    (5000, 375190, 0.01),   # 0.0133 -> closest is 0.01
    (100, 375190, 0.01),    # under the smallest: the smallest
    (10 ** 9, 26550, 100),  # over the largest: the largest
])
def test_lots_closest_to_a_value(target, per_lot, lots):
    from panel_logic import lots_for_value
    assert lots_for_value(target, per_lot, 0.01, 0.01, 100) == lots


def test_lots_keep_to_the_instruments_own_step():
    from panel_logic import lots_for_value
    assert lots_for_value(5000, 1000, 1, 1, 100) == 5
    assert lots_for_value(5400, 10000, 0.1, 0.1, 100) == 0.5


@pytest.mark.parametrize("text, value", [
    ("5000", 5000), (" 5,000 ", 5000), ("2500.5", 2500.5),
    ("", None), ("abc", None), ("0", None), ("-5", None), ("1e99", None),
    ("nan", None), (None, None)])
def test_a_typed_value(text, value):
    from panel_logic import parse_value
    assert parse_value(text) == value
