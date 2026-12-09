"""Panel maths and layout. Pure Python, no cTrader imports."""

import math

# Fixed layout of the trader, in chart pixels, so a mouse position can be
# matched to a drag handle. It sits at the top centre of the chart.
PANEL_Y = 4
PANEL_WIDTH = 158  # splits into whole pixels by 2 and by 3
GAP = 4  # white space between rows and between neighbouring buttons
BOX_HEIGHT = 74  # price 24, size row 24, gap, percent 18, gap
TOP_HEIGHT = 24  # price tile
LEG_WIDTH = 30  # the part of Sell / Buy that wraps down beside the size
LEG_HEIGHT = 24
STEP_WIDTH = 18  # - and +
SIZE_WIDTH = 48
HANDLE_HEIGHT = 18


def element_rects():
    """(x, y, width, height) of each button, relative to the trader's corner."""
    half = (PANEL_WIDTH - GAP) // 2
    third = (PANEL_WIDTH - 2 * GAP) // 3
    right = half + GAP
    row_y = TOP_HEIGHT + GAP
    minus_x = LEG_WIDTH + GAP
    box_x = minus_x + STEP_WIDTH + 3
    plus_x = box_x + SIZE_WIDTH + 3
    percent_y = TOP_HEIGHT + LEG_HEIGHT + GAP
    return ([(0, 0, half, TOP_HEIGHT), (right, 0, half, TOP_HEIGHT),
             (0, TOP_HEIGHT, LEG_WIDTH, LEG_HEIGHT),
             (PANEL_WIDTH - LEG_WIDTH, TOP_HEIGHT, LEG_WIDTH, LEG_HEIGHT),
             (minus_x, row_y, STEP_WIDTH, 20), (box_x, row_y, SIZE_WIDTH, 20),
             (plus_x, row_y, STEP_WIDTH, 20)]
            + [(i * (third + GAP), percent_y, third, 18) for i in range(3)]
            + [(0, BOX_HEIGHT, half, HANDLE_HEIGHT),
               (right, BOX_HEIGHT, half, HANDLE_HEIGHT)])


def l_shape_svg(width, top, leg, height, radius, color, mirrored=False):
    """An L: a price tile with a leg down one side, all corners rounded."""
    def at(x, y):
        return "%g,%g" % (width - x if mirrored else x, y)

    r = radius
    path = " ".join([
        "M", at(r, 0), "L", at(width - r, 0),
        "Q", at(width, 0), at(width, r), "L", at(width, top - r),
        "Q", at(width, top), at(width - r, top), "L", at(leg + r, top),
        "Q", at(leg, top), at(leg, top + r), "L", at(leg, height - r),  # inside
        "Q", at(leg, height), at(leg - r, height), "L", at(r, height),
        "Q", at(0, height), at(0, height - r), "L", at(0, r),
        "Q", at(0, 0), at(r, 0), "Z"])
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%g" height="%g" '
            'viewBox="0 0 %g %g"><path d="%s" fill="%s"/></svg>'
            % (width, height, width, height, path, color))


def _floor_to_step(value, step):
    return round(math.floor(value / step + 1e-9) * step, 8)


def size_for(default_lots, percent, step, minimum):
    """A share of the default size, rounded down; 0.0 if below the minimum."""
    size = _floor_to_step(default_lots * percent / 100, step)
    return size if size >= minimum else 0.0


def parse_lots(text, step, minimum, maximum=float("inf")):
    """The typed size in lots, or None if it cannot be traded as typed."""
    try:
        value = float(str(text).strip().replace(",", "."))
    except ValueError:
        return None
    if not math.isfinite(value) or not minimum <= value <= maximum:
        return None
    steps = value / step
    if value <= 0 or abs(steps - round(steps)) > 1e-6:
        return None
    return round(value, 8)


def parse_value(text):
    """A typed amount of money, commas allowed, or None."""
    try:
        value = float(str(text).strip().replace(",", ""))
    except ValueError:
        return None
    return value if 0 < value < 1e12 else None


def lots_for_value(target, per_lot, step, minimum, maximum):
    """The tradable size whose value is closest to the target."""
    lots = math.floor(target / per_lot / step + 0.5) * step
    return round(min(max(lots, minimum), maximum), 8)


def lots_text(lots):
    """A size written out in full, without trailing zeros."""
    return ("%.8f" % lots).rstrip("0").rstrip(".")


def nudged(text, direction, step, minimum):
    """The size one step up or down from what is typed, never below minimum."""
    try:
        value = float(str(text).strip().replace(",", "."))
        lots = _floor_to_step(value, step) + direction * step
    except (ValueError, OverflowError):
        return minimum
    return max(minimum, round(lots, 8))


def handle_text(lots, typed, step):
    """Drag button text, as cTrader writes it: "1 000.00 Lots".

    A size that cannot be traded (lots is None) is shown as typed.
    """
    if lots is None:
        return "%s Lots" % typed
    step_text = lots_text(step)
    decimals = len(step_text.partition(".")[2])
    return "{:,.{}f} Lots".format(lots, decimals).replace(",", " ")


def handle_font_size(text):
    if len(text) <= 13:
        return 10
    return 9 if len(text) <= 15 else 8


DEFAULT_LOTS = 0.1  # the 100% size until another is picked
SIZE_LADDER = (0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9,
               1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 30, 40, 50,
               100, 250, 500, 1000)


def default_size(step, minimum, maximum):
    """DEFAULT_LOTS, moved inside what the symbol allows."""
    lots = min(max(DEFAULT_LOTS, minimum), maximum)
    return max(minimum, _floor_to_step(lots, step))


def size_options(step, minimum, maximum):
    """The sizes a list offers for one symbol, smallest first."""
    wanted = SIZE_LADDER + (minimum,)
    tradable = {parse_lots(lots_text(v), step, minimum, maximum) for v in wanted}
    return sorted(tradable - {None})


def list_text(lots):
    """A size as the settings list shows it: single digits keep a decimal."""
    text = lots_text(lots)
    return text + ".0" if lots < 10 and "." not in text else text


def sentiment_widths(buy, sell, width):
    """(sell width, buy width), or None when there is no sentiment data."""
    total = buy + sell
    if total <= 0:
        return None
    sell_width = width * sell / total
    return sell_width, width - sell_width


def split_price(price, digits, pip_size):
    """The price in two parts: up to the pip, and the digits past the pip."""
    text = "%.*f" % (digits, price)
    pip_decimals = max(0, int(round(-math.log10(pip_size))))
    small = max(0, digits - pip_decimals)
    return (text[:-small], text[-small:]) if small else (text, "")


def pending_kind(side, price, bid, ask):
    """Whether an order dropped at this price is a stop or a limit order."""
    if side == "buy":
        return "stop" if price > ask else "limit"
    return "stop" if price < bid else "limit"


def panel_left(chart_width):
    return max(0, int(chart_width - PANEL_WIDTH) // 2)


def handle_at(x, y, left):
    """Which drag handle is at this chart position: "sell", "buy" or None."""
    top = PANEL_Y + BOX_HEIGHT
    if not (top <= y <= top + HANDLE_HEIGHT and left <= x <= left + PANEL_WIDTH):
        return None
    half = (PANEL_WIDTH - GAP) / 2
    if x <= left + half:
        return "sell"
    return "buy" if x >= left + half + GAP else None


def over_panel(x, y, left):
    return (left <= x <= left + PANEL_WIDTH
            and PANEL_Y <= y <= PANEL_Y + BOX_HEIGHT + HANDLE_HEIGHT)


def hover_area(x, y, left, is_open):
    """Is the pointer where the panel opens (closed) or stays open (open)?"""
    height = TOP_HEIGHT
    if is_open:  # down to the bottom of the sentiment bars
        height = BOX_HEIGHT + HANDLE_HEIGHT + GAP + 4
    return left <= x <= left + PANEL_WIDTH and PANEL_Y <= y <= PANEL_Y + height


def format_countdown(seconds):
    seconds = max(0, int(seconds))
    if seconds >= 86400:
        return "%dd %dh" % (seconds // 86400, seconds % 86400 // 3600)
    if seconds >= 3600:
        return "%d:%02d:%02d" % (seconds // 3600, seconds % 3600 // 60, seconds % 60)
    return "%02d:%02d" % (seconds // 60, seconds % 60)


def bar_period(open_seconds):
    """Length of one bar: the smallest gap between bar openings."""
    gaps = [b - a for a, b in zip(open_seconds, open_seconds[1:]) if b > a]
    return min(gaps) if gaps else None


def used_of_limit(used, limit):
    return "{:,.0f} / {:,.0f}".format(used, limit)


def storage_key(symbol_name):
    safe = "".join(c if c.isascii() and c.isalnum() else " " for c in symbol_name)
    return "ftmo size " + safe
