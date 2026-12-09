# FTMO Guardian for cTrader. Built by build.py from src - do not edit here.
import clr

clr.AddReference("cAlgo.API")

from cAlgo.API import *
from System import TimeSpan

BUILD = "1c3637"

# ---- ftmo_rules ----
"""FTMO 1-Step rule maths. Pure Python, no cTrader imports.

All datetimes are naive UTC.
"""

# cTrader's plugin Python cannot load standard library files, so only the
# built-in _datetime is used: no datetime, dataclasses or typing.
from _datetime import date, datetime, time, timedelta


def _last_sunday(year: int, month: int) -> date:
    """Last Sunday of a 31-day month (March and October are the ones used)."""
    last = date(year, month, 31)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def cet_offset(utc: datetime) -> timedelta:
    """Offset of CE(S)T from UTC under the EU summer-time rule."""
    start = datetime.combine(_last_sunday(utc.year, 3), time(1))
    end = datetime.combine(_last_sunday(utc.year, 10), time(1))
    return timedelta(hours=2 if start <= utc < end else 1)


def trading_day(utc: datetime) -> date:
    """The CE(S)T calendar day that a UTC instant belongs to."""
    return (utc + cet_offset(utc)).date()


def day_start_utc(day: date) -> datetime:
    """The UTC instant of 00:00 CE(S)T on the given day."""
    midnight = datetime.combine(day, time(0))
    # The clocks change at 02:00/03:00 local, so the offset two hours
    # before local midnight is the offset in force at midnight.
    return midnight - cet_offset(midnight - timedelta(hours=2))


class ClosedTrade:
    def __init__(self, closed_utc, net_profit, balance_after):
        self.closed_utc = closed_utc
        self.net_profit = net_profit
        self.balance_after = balance_after


def day_reference(isc: float, current_balance: float,
                  trades, now_utc: datetime,
                  withdrawal_utc=None) -> float:
    """Balance the daily loss limit is measured from.

    Current balance less what was closed since 00:00 CE(S)T, or since a
    withdrawal made later than that. On day one this works out to ISC.
    """
    since = day_start_utc(trading_day(now_utc))
    if withdrawal_utc is not None and withdrawal_utc > since:
        since = withdrawal_utc
    return current_balance - sum(t.net_profit for t in trades
                                 if t.closed_utc >= since)


def _last_closed(trades) -> ClosedTrade:
    """The trade that closed last, even when several share its timestamp.

    Among those, the last one is the trade whose resulting balance is not
    the starting balance of another.
    """
    latest = max(t.closed_utc for t in trades)
    tied = [t for t in trades if t.closed_utc == latest]
    for i, t in enumerate(tied):
        followed = any(
            abs(other.balance_after - other.net_profit - t.balance_after) < 0.005
            for j, other in enumerate(tied) if j != i)
        if not followed:
            return t
    return tied[-1]


def highest_midnight_balance(isc: float, trades,
                             now_utc: datetime,
                             withdrawal_utc=None) -> float:
    """Highest balance at any 00:00 CE(S)T so far, never below ISC."""
    today = trading_day(now_utc)
    days = {}  # trading day -> trades closed on it
    for t in trades:
        if withdrawal_utc is not None and t.closed_utc < withdrawal_utc:
            continue
        day = trading_day(t.closed_utc)
        if day < today:
            days.setdefault(day, []).append(t)
    return max([isc, *(_last_closed(d).balance_after for d in days.values())])


def history_is_complete(isc: float, current_balance: float,
                        trades, withdrawn: float = 0.0,
                        tolerance: float = 0.01) -> bool:
    """Whether the history accounts for the balance, from ISC to now."""
    expected = isc + sum(t.net_profit for t in trades) - withdrawn
    return abs(expected - current_balance) <= tolerance


# FTMO's hard rules, as percentages of Initial Simulated Capital.
DAILY_LOSS_PCT = 3
MAX_LOSS_PCT = 10


class OpenPosition:
    def __init__(self, gross_pnl, swap, commission_due):
        self.gross_pnl = gross_pnl
        self.swap = swap
        self.commission_due = commission_due  # positive; not yet charged


def equity(balance: float, positions) -> float:
    """Equity as FTMO defines it. cTrader's own figure is not used."""
    return balance + sum(p.gross_pnl + p.swap - p.commission_due
                         for p in positions)


def daily_floor(day_ref: float, isc: float) -> float:
    return day_ref - isc * DAILY_LOSS_PCT / 100


def max_loss_floor(high: float, isc: float) -> float:
    return max(isc, high) - isc * MAX_LOSS_PCT / 100


class LossState:
    def __init__(self, **values):
        self.__dict__.update(values)


def check_losses(equity_now: float, isc: float, day_ref: float, high: float,
                 margin_pct: float = 0.5, warn_pct: float = 80.0) -> LossState:
    """Where the account stands against both loss limits.

    A limit counts as hit once equity is within the safety margin of its
    floor, so the bot acts before FTMO's level.
    """
    margin = isc * margin_pct / 100
    d_floor = daily_floor(day_ref, isc)
    m_floor = max_loss_floor(high, isc)
    d_limit = isc * DAILY_LOSS_PCT / 100
    m_limit = isc * MAX_LOSS_PCT / 100
    d_used = max(0.0, day_ref - equity_now)
    m_used = max(0.0, max(isc, high) - equity_now)
    return LossState(
        daily_floor=d_floor,
        max_floor=m_floor,
        daily_used=d_used,
        daily_limit=d_limit,
        max_used=m_used,
        max_limit=m_limit,
        daily_hit=equity_now <= d_floor + margin,
        max_hit=equity_now <= m_floor + margin,
        daily_warn=d_used * 100 >= warn_pct * d_limit,
        max_warn=m_used * 100 >= warn_pct * m_limit,
    )


PROFIT_TARGET_PCT = 10
BEST_DAY_PCT = 50  # best day may be at most this share of total profit


def required_profit(isc: float, trades,
                    now_utc: datetime, open_pnl: float) -> float:
    """Profit needed to pass: the target, raised to meet the consistency rule."""
    days = {trading_day(now_utc): open_pnl}
    for t in trades:
        day = trading_day(t.closed_utc)
        days[day] = days.get(day, 0.0) + t.net_profit
    best = max(days.values())
    return max(isc * PROFIT_TARGET_PCT / 100, best * 100 / BEST_DAY_PCT)

# ---- panel_logic ----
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

# ---- guard_logic ----
"""Guard decisions. Pure Python, no cTrader imports."""


DEFAULT_MARGIN_PCT = 0.5  # of capital: act this far above FTMO's floor
DEFAULT_WARN_PCT = 80.0  # of a limit: warn from here
TICKS_PER_SECOND = 4
DEFAULT_BUFFER_PCT = 0.5  # of capital, above the profit target
DEFAULT_CAP_PCT = 50.0  # of the profit target, for one day
BUFFER_UNITS = ("%", "$")
LOCK_TEXT = {"daily": "Daily loss limit: until 00:00 CE(S)T",
             "max": "Max loss limit",
             "target": "Profit target reached",
             "cap": "Daily profit cap: until 00:00 CE(S)T",
             "daygoal": "Daily target reached: until 00:00 CE(S)T",
             "hwm": "Funded target reached: until 00:00 CE(S)T"}
# the same, as the two lines under the chart numbers
LOCK_LINES = {"daily": (("Limit", "Daily loss"), ("Until", "00:00 CE(S)T")),
              "max": (("Limit", "Max loss"), ("Until", "no reset")),
              "target": (("Limit", "Target"), ("Until", "no reset")),
              "cap": (("Limit", "Daily cap"), ("Until", "00:00 CE(S)T")),
              "daygoal": (("Limit", "Day target"), ("Until", "00:00 CE(S)T")),
              "hwm": (("Limit", "HWM target"), ("Until", "00:00 CE(S)T"))}
PHASES = ("Challenge", "Funded")


def _number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def parse_margin(text):
    """A safety margin: from 0 to just under the daily limit, else None."""
    value = _number(text)
    return value if value is not None and 0 <= value < DAILY_LOSS_PCT else None


def parse_warning(text):
    value = _number(text)
    return value if value is not None and 1 <= value <= 100 else None


def lock_after(kind, day, today, daily_hit, max_hit, target_hit=False,
               cap_hit=False, day_goal_hit=False, hwm_hit=False):
    """(kind, day) of the lock now.

    kind is "", "max", "daily", "target", "cap", "daygoal" or "hwm". Max loss
    and profit target locks stay. The others stay for the day they were set
    on, whatever equity does afterwards. A loss limit comes before a profit
    lock.
    """
    if kind == "max" or max_hit:
        return "max", ""
    if kind == "target":
        return kind, day
    if kind in ("daily", "cap", "daygoal", "hwm") and day == today:
        return kind, day
    if daily_hit:
        return "daily", today
    if target_hit:
        return "target", ""
    if cap_hit:
        return "cap", today
    if day_goal_hit:
        return "daygoal", today
    if hwm_hit:
        return "hwm", today
    return "", ""


def parse_buffer(text):
    value = _number(text)
    return value if value is not None and 0 <= value < 1e12 else None


def parse_cap(text):
    value = _number(text)
    return value if value is not None and 0 < value <= 100 else None


def buffer_amount(unit, amount, capital):
    return capital * amount / 100 if unit == "%" else amount


def cap_level(cap_pct, capital):
    return capital * PROFIT_TARGET_PCT / 100 * cap_pct / 100


def consistency_pending(profit, required, capital):
    """Past the plain target, but one day is still too big a share."""
    return capital * PROFIT_TARGET_PCT / 100 <= profit < required


def retry_ticks(attempts):
    """Timer ticks to wait after the given number of earlier attempts.

    Backs off to a minute, to stay far below FTMO's daily request limit.
    """
    return min(2 ** (attempts + 1), 60) * TICKS_PER_SECOND

# ---- break_logic ----
"""Market breaks from a symbol's weekly sessions. Pure Python.

All datetimes are naive UTC. cTrader's session times are taken to be UTC.
"""

from _datetime import datetime, time, timedelta

LONG_BREAK = timedelta(hours=2)  # FTMO: nothing may be held through a longer one
JOINED = timedelta(minutes=1)  # sessions this close are one session
DAY_NAMES = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
             "Saturday")


def day_number(day):
    """0 for Sunday, from cTrader's day name or number."""
    text = str(day)
    return DAY_NAMES.index(text) if text in DAY_NAMES else int(text)


def open_periods(sessions, holidays, now):
    """Sorted (start, end) times the market is open, from a week back.

    sessions: (start day, start seconds, end day, end seconds), days from
    Sunday = 0. holidays: (start, end, repeats every year).
    """
    sunday = (datetime.combine(now.date(), time(0))
              - timedelta(days=(now.weekday() + 1) % 7))
    periods = []
    for week in range(-1, 4):
        base = sunday + timedelta(weeks=week)
        for start_day, start_seconds, end_day, end_seconds in sessions:
            start = base + timedelta(days=start_day, seconds=start_seconds)
            end = base + timedelta(days=end_day, seconds=end_seconds)
            if end <= start:
                end += timedelta(weeks=1)
            periods.append((start, end))
    merged = []
    for start, end in sorted(periods):
        if merged and start - merged[-1][1] <= JOINED:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    for start, end, repeats in holidays:
        for years in ((-1, 0, 1) if repeats else (None,)):
            if years is None:
                merged = _without(merged, start, end)
            else:
                try:
                    moved = start.replace(year=now.year + years)
                except ValueError:  # 29 February
                    continue
                merged = _without(merged, moved, moved + (end - start))
    return merged


def _without(periods, start, end):
    """The periods with the time from start to end taken out."""
    left = []
    for opens, closes in periods:
        if end <= opens or start >= closes:
            left.append((opens, closes))
            continue
        if opens < start:
            left.append((opens, start))
        if end < closes:
            left.append((end, closes))
    return left


def next_break(periods, now):
    """(start, end) of the next break over two hours yet to begin, or None."""
    for (_, closes), (opens, _) in zip(periods, periods[1:]):
        if closes > now and opens - closes > LONG_BREAK:
            return closes, opens
    return None


def in_zone(break_start, now, hours):
    return break_start - timedelta(hours=hours) <= now < break_start


def countdown(left):
    seconds = int(left.total_seconds())
    hours, minutes = seconds // 3600, seconds % 3600 // 60
    return "%dh %02dm" % (hours, minutes) if hours else "%dm" % minutes

# ---- news_logic ----
"""FTMO's restricted news. Pure Python, no cTrader imports.

All datetimes are naive UTC. The plugin's Python cannot load the standard
library, so the calendar's JSON is read here.
"""

from _datetime import datetime, timedelta

CALENDAR_URL = "https://gw2.ftmo.com/public-api/v1/economic-calendar"
# FTMO: no order execution from 2 minutes before to 2 minutes after
WINDOW = timedelta(minutes=2)
# stop sending closes a little earlier, so none arrives inside the window
LAST_CLOSE = WINDOW + timedelta(seconds=10)
MIN_LEAD = 2.5  # minutes before a release; nothing lower is accepted
SHOWN_LEAD = 5.0  # the zone is always marked at least this long before

CURRENCIES = ("USD", "EUR", "GBP", "JPY", "CAD", "AUD", "NZD", "CHF", "SEK",
              "NOK", "DKK", "PLN", "HUF", "CZK", "MXN", "ZAR", "SGD", "HKD",
              "CNH", "ILS", "TRY")
US_INDICES = ("US2000", "US500", "US100", "US30")
OIL = ("USOIL", "UKOIL")


class News():
    def __init__(self, time, title, instrument):
        self.time, self.title, self.instrument = time, title, instrument

    def __eq__(self, other):
        return isinstance(other, News) and (
            (self.time, self.title, self.instrument)
            == (other.time, other.title, other.instrument))

    def __hash__(self):
        return hash((self.time, self.title, self.instrument))


# ---- reading the calendar ----

def parse_json(text):
    value, at = _value(text, _skip(text, 0))
    if _skip(text, at) != len(text):
        raise ValueError("text after the end")
    return value


def _skip(text, at):
    while at < len(text) and text[at] in " \t\r\n":
        at += 1
    return at


def _value(text, at):
    head = text[at:at + 1]
    if head == '"':
        return _string(text, at)
    if head in ("{", "["):
        closing = "}" if head == "{" else "]"
        found = {} if head == "{" else []
        at = _skip(text, at + 1)
        while text[at:at + 1] != closing:
            if head == "{":
                key, at = _string(text, at)
                at = _skip(text, at)
                if text[at:at + 1] != ":":
                    raise ValueError("expected :")
                found[key], at = _value(text, _skip(text, at + 1))
            else:
                item, at = _value(text, at)
                found.append(item)
            at = _skip(text, at)
            if text[at:at + 1] == ",":
                at = _skip(text, at + 1)
            elif text[at:at + 1] != closing:
                raise ValueError("expected , or " + closing)
        return found, at + 1
    for word, value in (("true", True), ("false", False), ("null", None)):
        if text.startswith(word, at):
            return value, at + len(word)
    end = at
    while end < len(text) and text[end] in "+-.eE0123456789":
        end += 1
    return float(text[at:end]), end


def _string(text, at):
    if text[at:at + 1] != '"':
        raise ValueError("expected a string")
    parts = []
    at += 1
    while at < len(text):
        char = text[at]
        if char == '"':
            return "".join(parts), at + 1
        if char == "\\":
            code = text[at + 1:at + 2]
            if code == "u":
                parts.append(chr(int(text[at + 2:at + 6], 16)))
                at += 6
                continue
            parts.append({"n": "\n", "t": "\t", "r": "\r", "b": "\b",
                          "f": "\f"}.get(code, code))
            at += 2
            continue
        parts.append(char)
        at += 1
    raise ValueError("string not closed")


def utc_time(text):
    """"2026-12-09T20:00:00+01:00" as naive UTC."""
    local = datetime(int(text[:4]), int(text[5:7]), int(text[8:10]),
                     int(text[11:13]), int(text[14:16]), int(text[17:19]))
    zone = text[19:].strip()
    if zone[:1] not in ("+", "-"):
        if zone[-1:] != "Z":
            raise ValueError("no time zone: " + text)
        return local
    zone = zone[zone.rfind(zone[0]):]
    offset = timedelta(hours=int(zone[1:3]), minutes=int(zone[-2:]))
    return local - offset if zone[0] == "+" else local + offset


def read_events(body):
    """The restricted releases in the calendar's reply."""
    data = parse_json(body)
    if not isinstance(data, dict) or "items" not in data:
        raise ValueError("no items in the reply")
    return [News(utc_time(item["date"]), str(item["title"]),
                 str(item["instrument"]))
            for item in data["items"] if item.get("restriction") is True]


def calendar_url(now):
    first, last = now - timedelta(days=1), now + timedelta(days=8)
    day = "%04d-%02d-%02d"
    return (CALENDAR_URL + "?dateFrom=" + day % (first.year, first.month, first.day)
            + "T00:00:00%2B01:00&dateTo=" + day % (last.year, last.month, last.day)
            + "T23:59:59%2B01:00&timezone=Europe%2FPrague")


# ---- which symbols, and when ----

def affects(instrument, symbol):
    """Does a release for this instrument restrict this symbol?"""
    base = symbol.split(".")[0].upper()
    forex = (len(base) == 6 and base[:3] in CURRENCIES
             and base[3:] in CURRENCIES)
    for token in (part.strip().upper() for part in instrument.split("+")):
        if token in CURRENCIES:
            if forex and token in (base[:3], base[3:]):
                return True
            if token == "USD" and base in US_INDICES + ("XAUUSD", "DXY"):
                return True
        elif token == "US INDICES":
            if base in US_INDICES:
                return True
        elif "OIL" in token:
            if base in OIL:
                return True
        elif token == base:
            return True
    return False


def lead_minutes(value):
    try:
        return max(MIN_LEAD, float(value))
    except (TypeError, ValueError):
        return SHOWN_LEAD


def closing_news(events, now, minutes):
    """The release everything is being closed for right now, or None."""
    lead = timedelta(minutes=lead_minutes(minutes))
    for event in sorted(events, key=lambda e: e.time):
        if event.time - lead <= now < event.time - LAST_CLOSE:
            return event
    return None


def may_close(events, symbol, now):
    """False while a close on this symbol would be inside FTMO's window."""
    return not any(event.time - LAST_CLOSE <= now <= event.time + WINDOW
                   and affects(event.instrument, symbol) for event in events)


def news_zone(events, symbol, now, minutes, close_all):
    """(zone start, zone end, release) while this symbol is off limits."""
    minutes = lead_minutes(minutes)
    shown = timedelta(minutes=max(minutes, SHOWN_LEAD))
    for event in sorted(events, key=lambda e: e.time):
        if (affects(event.instrument, symbol)
                and event.time - shown <= now <= event.time + WINDOW):
            return event.time - shown, event.time + WINDOW, event
    if close_all:  # every symbol is being cleared ahead of the release
        for event in sorted(events, key=lambda e: e.time):
            lead = timedelta(minutes=minutes)
            if event.time - lead <= now < event.time - WINDOW:
                return event.time - lead, event.time - WINDOW, event
    return None

# ---- guard_plugin ----
"""The Guard: locks the account out before an FTMO loss limit is reached.

It only ever closes positions and cancels pending orders. It never opens one.
"""

from _datetime import timedelta


LOG_LEVELS = ("Error", "Warning", "Info", "Debug")  # as in the .cs file
LOG = {"level": "Debug"}
# 5 s with nothing open before the balance is trusted after a close
SETTLE_TICKS = 20


def set_log_level(name):
    LOG["level"] = name if name in LOG_LEVELS else "Debug"


def log(level, text):
    """Write to cTrader's log if the chosen level includes this one."""
    if LOG_LEVELS.index(level) <= LOG_LEVELS.index(LOG["level"]):
        api.Print(text)


class Markets():
    """Each symbol's open times, from cTrader's weekly sessions and holidays."""

    def __init__(self):
        self.cache = {}  # symbol -> (read at, open periods)
        self.noted = set()
        self.unknown = set()

    def next_break(self, name, now):
        """(start, end) of the next break over two hours, or None."""
        read = self.cache.get(name)
        if read is None or abs((now - read[0]).total_seconds()) >= 60:
            read = self.cache[name] = (now, self.read(name, now))
        return next_break(read[1], now) if read[1] else None

    def read(self, name, now):
        try:
            hours = api.Symbols.GetSymbol(name).MarketHours
            sessions = [(day_number(s.StartDay), s.StartTime.TotalSeconds,
                         day_number(s.EndDay), s.EndTime.TotalSeconds)
                        for s in hours.Sessions]
        except Exception as error:
            log("Error", "ERROR market hours %s: %s" % (name, error))
            sessions = []
        if not sessions:
            if name not in self.unknown:
                self.unknown.add(name)
                log("Warning", "Market hours unknown for %s: no break protection" % name)
            return []
        try:
            holidays = [(to_datetime(h.StartTime), to_datetime(h.EndTime),
                         bool(h.IsRecurring)) for h in hours.Holidays]
        except Exception as error:
            holidays = []
            if name not in self.unknown:
                self.unknown.add(name)
                log("Warning", "Holidays unknown for %s: %s" % (name, error))
        periods = open_periods(sessions, holidays, now)
        if name not in self.noted:
            self.noted.add(name)
            self.compare(name, hours, periods, now, len(sessions), len(holidays))
        return periods

    def compare(self, name, hours, periods, now, sessions, holidays):
        """One line to check our reading of the hours against cTrader's."""
        try:
            opened = bool(hours.IsOpened())
            theirs = hours.TimeTillClose().TotalSeconds
            ours = next((end - now for start, end in periods
                         if start <= now < end), None)
            coming = next_break(periods, now)
            log("Debug", "Market %s: open %s, cTrader closes in %s, sessions say "
                "%s, next break over 2h %s, %d sessions, %d holidays" % (
                    name, opened, countdown(timedelta(seconds=theirs)),
                    "closed" if ours is None else countdown(ours),
                    "none" if coming is None else "%s to %s UTC" % tuple(
                        "%s %d %02d:%02d" % (
                            ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat",
                             "Sun")[t.weekday()], t.day, t.hour, t.minute)
                        for t in coming),
                    sessions, holidays))
            if opened and (ours is None or abs(ours.total_seconds() - theirs) > 180):
                log("Warning", "Market %s: session times do not match cTrader" % name)
        except Exception as error:
            log("Error", "ERROR comparing hours %s: %s" % (name, error))


class NewsFeed():
    """The restricted releases from FTMO's calendar, refreshed now and then."""

    def __init__(self):
        self.events = []
        self.fetched = self.tried = None
        self.failed = False

    def refresh(self, now, popup):
        """Ask every 15 minutes; after a failure, again in a minute."""
        if self.fetched and now - self.fetched < timedelta(minutes=15):
            return
        if self.tried and now - self.tried < timedelta(minutes=1):
            return
        self.tried = now
        try:
            response = api.Http.Get(calendar_url(now))
            if not response.IsSuccessful:
                raise ValueError("status %s" % response.StatusCode)
            events = read_events(str(response.Body))
        except Exception as error:
            if not self.failed:
                log("Error", "ERROR news calendar: %s" % error)
            # releases already known stay in force for a day
            if not self.fetched or now - self.fetched > timedelta(hours=24):
                self.events, self.fetched = [], None
                if not self.failed:
                    popup("News calendar unreachable: no news protection")
            self.failed = True
            return
        if events != self.events or not self.fetched:
            coming = sorted((e for e in events if e.time > now),
                            key=lambda e: e.time)
            log("Debug", "Calendar: %d restricted releases, next %s" % (
                len(events), "none" if not coming else "%s at %s UTC (%s)" % (
                    coming[0].title, coming[0].time, coming[0].instrument)))
        self.events, self.fetched, self.failed = events, now, False


class Guard():
    break_hours = 2.5  # no-trade zone before a market break (funded)
    close_before_news = True
    news_minutes = 5.0
    loss_in_news = "Wait"  # or "Close": a loss limit hit inside the window
    # custom targets: an amount of 0 means none
    funded_target = day_target = 0.0
    funded_target_dollars = day_target_dollars = True
    close_at_funded_target = False
    close_at_day_target_challenge = True
    close_at_day_target_funded = False
    popup_on = True
    goals = ()  # (what, label, made, goal) to show on the chart

    def __init__(self, account):
        self.account = account
        self.markets = Markets()
        self.break_told = set()  # (symbol, break start) already announced
        self.feed = NewsFeed()
        self.news_told = set()
        self.load()

    def load(self):
        """Everything saved for the account cTrader is on now."""
        self.number = int(api.Account.Number)
        self.key = "ftmo guard %d " % self.number
        self.enabled = read_setting(self.key + "on") == "1"
        margin = parse_margin(read_setting(self.key + "margin"))
        warning = parse_warning(read_setting(self.key + "warning"))
        self.margin = DEFAULT_MARGIN_PCT if margin is None else margin
        self.warning = DEFAULT_WARN_PCT if warning is None else warning
        phase = read_setting(self.key + "phase")
        self.phase = phase if phase in PHASES else PHASES[0]
        unit = read_setting(self.key + "buffer unit")
        self.buffer_unit = unit if unit in BUFFER_UNITS else BUFFER_UNITS[0]
        buffer = parse_buffer(read_setting(self.key + "buffer"))
        self.buffer = DEFAULT_BUFFER_PCT if buffer is None else buffer
        self.stay_locked = read_setting(self.key + "stay locked") != "0"
        self.cap_on = read_setting(self.key + "cap on") == "1"
        cap = parse_cap(read_setting(self.key + "cap"))
        self.cap = DEFAULT_CAP_PCT if cap is None else cap
        # the target has already closed everything once, without staying locked
        self.target_done = read_setting(self.key + "target done") == "1"
        kind = read_setting(self.key + "lock")
        self.kind = kind if kind in LOCK_TEXT else ""
        self.day = read_setting(self.key + "lock day") or ""
        self.ticks = 0
        self.tries = {}  # position or order -> (attempts, tick of the next)
        self.warned = set()
        self.no_data = False
        self.flat = 0  # ticks with a target lock and nothing open

    refused = False  # "off" was asked for while locked, already logged

    def settings_now(self):
        return (self.enabled, self.phase, self.margin, self.warning,
                self.buffer_unit, self.buffer, self.stay_locked,
                self.cap_on, self.cap)

    def apply(self, box):
        """Take over what the Parameters box holds. True if anything changed.

        A name missing from the box leaves that setting as it is. A locked
        Guard stays on, whatever the box says.
        """
        before = self.settings_now()
        hours = box.get("BreakZoneHours")
        if hours is not None and 0 < float(hours) <= 168:
            self.break_hours = float(hours)
        if "CloseBeforeNews" in box:
            self.close_before_news = bool(box["CloseBeforeNews"])
        if "NewsMinutesBefore" in box:
            self.news_minutes = lead_minutes(box["NewsMinutesBefore"])
        if box.get("LossHitDuringNews") in ("Wait", "Close"):
            self.loss_in_news = box["LossHitDuringNews"]
        for name, attribute in (
                ("FundedTargetInDollars", "funded_target_dollars"),
                ("CloseAtFundedTarget", "close_at_funded_target"),
                ("DailyTargetInDollars", "day_target_dollars"),
                ("CloseAtDailyTargetChallenge", "close_at_day_target_challenge"),
                ("CloseAtDailyTargetFunded", "close_at_day_target_funded"),
                ("PopupOn", "popup_on")):
            if name in box:
                setattr(self, attribute, bool(box[name]))
        for name, attribute in (("FundedTargetAmount", "funded_target"),
                                ("DailyTargetAmount", "day_target")):
            amount = parse_buffer(box.get(name))
            if amount is not None:
                setattr(self, attribute, amount)
        on = box.get("GuardOn")
        if on is not None and bool(on) != self.enabled:
            if self.set_enabled(bool(on)):
                log("Info", "Guard " + ("on" if on else "off"))
            elif not self.refused:
                self.refused = True
                log("Warning", "Guard is locked: it cannot be turned off before the reset")
        else:
            self.refused = False
        if "AccountType" in box:
            phase = PHASES[1] if box["AccountType"] == "OneStepFunded" else PHASES[0]
            if phase != self.phase:
                self.set_phase(phase)
        margin = parse_margin(box.get("SafetyMarginPercent"))
        if margin is not None and margin != self.margin:
            self.set_margin(margin)
        warning = parse_warning(box.get("WarningPercent"))
        if warning is not None and warning != self.warning:
            self.set_warning(warning)

        unit = self.buffer_unit
        if "BufferInDollars" in box:
            unit = BUFFER_UNITS[1] if box["BufferInDollars"] else BUFFER_UNITS[0]
        buffer = parse_buffer(box.get("BufferAmount"))
        cap = parse_cap(box.get("DailyCapPercent"))
        rules = (unit,
                 self.buffer if buffer is None else buffer,
                 bool(box.get("StayLockedAfterTarget", self.stay_locked)),
                 bool(box.get("DailyCapOn", self.cap_on)),
                 self.cap if cap is None else cap)
        if rules != (self.buffer_unit, self.buffer, self.stay_locked,
                     self.cap_on, self.cap):
            self.set_profit_rules(*rules)
        return self.settings_now() != before

    @property
    def locked(self):
        return self.enabled and self.kind != ""

    # ---- settings ----

    def set_enabled(self, on):
        """Turn the Guard on or off. A locked Guard cannot be turned off."""
        if not on and self.locked:
            return False
        self.enabled = on
        write_setting(self.key + "on", "1" if on else "0")
        if not on:
            self.tries = {}
            self.warned = set()
        return True

    def set_phase(self, phase):
        self.phase = phase
        write_setting(self.key + "phase", phase)

    def set_margin(self, value):
        self.margin = value
        write_setting(self.key + "margin", "%g" % value)

    def set_warning(self, value):
        self.warning = value
        self.warned = set()
        write_setting(self.key + "warning", "%g" % value)

    def set_profit_rules(self, unit, buffer, stay_locked, cap_on, cap):
        self.buffer_unit, self.buffer = unit, buffer
        self.stay_locked, self.cap_on, self.cap = stay_locked, cap_on, cap
        write_setting(self.key + "buffer unit", unit)
        write_setting(self.key + "buffer", "%.10g" % buffer)
        write_setting(self.key + "stay locked", "1" if stay_locked else "0")
        write_setting(self.key + "cap on", "1" if cap_on else "0")
        write_setting(self.key + "cap", "%.10g" % cap)

    def set_target_done(self, done):
        if done != self.target_done:
            self.target_done = done
            write_setting(self.key + "target done", "1" if done else "0")

    def save_lock(self, kind, day):
        self.kind, self.day = kind, day
        write_setting(self.key + "lock", kind)
        write_setting(self.key + "lock day", day)

    # ---- every timer tick ----

    def tick(self):
        if int(api.Account.Number) != self.number:
            self.load()  # one account's lock must never close another's trades
        self.ticks += 1
        today = str(trading_day(to_datetime(api.Server.TimeInUtc)))
        state = self.account.loss_state(self.margin, self.warning)
        self.goals = self.read_goals(state)  # shown with the Guard off too
        if not self.enabled:
            return
        self.no_data = state is None
        funded = self.phase == "Funded"
        if funded:
            now = to_datetime(api.Server.TimeInUtc)
            self.feed.refresh(now, self.popup)
            self.notice_news(now)
        self.release_target(state)
        target_hit = cap_hit = False
        if state is not None:
            if state.profit < state.required:
                self.set_target_done(False)  # below it again: armed again
            if self.phase == "Challenge":
                extra = buffer_amount(self.buffer_unit, self.buffer, state.capital)
                target_hit = (not self.target_done
                              and state.profit >= state.required + extra)
                cap_hit = (self.cap_on and state.day_profit
                           >= cap_level(self.cap, state.capital))
        reached = {what: self.reached(what, label, made, goal, today)
                   for what, label, made, goal in self.goals}
        kind, day = lock_after(self.kind, self.day, today,
                               state is not None and state.daily_hit,
                               state is not None and state.max_hit,
                               target_hit, cap_hit,
                               reached.get("daygoal", False),
                               reached.get("hwm", False))
        if kind == "target" and self.kind != "target":
            # decided now, so changing the setting later cannot unlock
            day = "stay" if self.stay_locked else "once"
        if (kind, day) != (self.kind, self.day):
            self.save_lock(kind, day)
            self.tries = {}
            if kind:
                log("Warning", "Guard LOCKED: " + LOCK_TEXT[kind])
                self.popup(LOCK_TEXT[kind])
            else:
                log("Info", "Guard unlocked for the new day")
        if self.kind:
            self.close_everything()
        else:
            if state is not None:
                self.warn(state, today)
            if self.phase == "Funded":
                self.close_zones()

    # ---- custom targets ----

    def read_goals(self, state):
        if state is None:
            return ()
        found = []
        if self.day_target > 0:
            found.append(("daygoal", "Day goal", state.day_profit,
                          self.amount(self.day_target, self.day_target_dollars,
                                      state.capital)))
        if self.phase == "Funded" and self.funded_target > 0:
            # from the highest balance as the day opened
            found.append(("hwm", "HWM goal",
                          state.capital + state.profit - state.high,
                          self.amount(self.funded_target,
                                      self.funded_target_dollars, state.capital)))
        return tuple(found)

    def amount(self, value, in_dollars, capital):
        return buffer_amount("$" if in_dollars else "%", value, capital)

    def reached(self, what, label, made, goal, today):
        """True if this goal is hit and set to close out. Else say it once."""
        if made < goal:
            return False
        if what == "hwm":
            close = self.close_at_funded_target
        elif self.phase == "Funded":
            close = self.close_at_day_target_funded
        else:
            close = self.close_at_day_target_challenge
        if not close and not self.kind and (what, today) not in self.warned:
            self.warned.add((what, today))
            self.popup("%s target reached: %s of %s" % (
                "Daily" if what == "daygoal" else "Funded",
                "{:,.0f}".format(made), "{:,.0f}".format(goal)))
        return close

    # ---- funded: market breaks and news ----

    def releases(self):
        """Restricted news that applies to this account right now."""
        if not self.enabled or self.phase != "Funded":
            return []
        return self.feed.events

    def held(self, name):
        """True while closing this symbol would be inside FTMO's window."""
        return not may_close(self.releases(), name,
                             to_datetime(api.Server.TimeInUtc))

    def break_zone(self, name):
        """(break start, time now) while the symbol is due a market break."""
        if not self.enabled or self.phase != "Funded":
            return None
        now = to_datetime(api.Server.TimeInUtc)
        coming = self.markets.next_break(name, now)
        if coming and in_zone(coming[0], now, self.break_hours):
            return coming[0], now
        return None

    def zone(self, name):
        """(zone start, zone end, what, its time, time now) or None."""
        due = self.break_zone(name)
        if due:
            return (due[0] - timedelta(hours=self.break_hours), due[0],
                    "market break", due[0], due[1])
        now = to_datetime(api.Server.TimeInUtc)
        found = news_zone(self.releases(), name, now, self.news_minutes,
                          self.close_before_news)
        if found:
            starts, ends, event = found
            return starts, ends, "news: " + self.named(event), event.time, now
        return None

    def named(self, event):
        return "%s %s" % (event.instrument.split("+")[0].strip(), event.title)

    def notice_news(self, now):
        """One popup per release time, when its lead time starts."""
        lead = timedelta(minutes=self.news_minutes)
        together = {}  # time -> releases, in the calendar's order
        for event in self.releases():
            if event.time - lead <= now < event.time - WINDOW:
                together.setdefault(event.time, []).append(event)
        for time in sorted(together):
            if time in self.news_told:
                continue
            self.news_told.add(time)
            events = together[time]
            text = "News in %s: %s%s, %s" % (
                countdown(time - now), self.named(events[0]),
                " +%d more" % (len(events) - 1) if len(events) > 1 else "",
                "closing all trades" if self.close_before_news
                else "no new orders on affected symbols")
            log("Warning", "Guard: " + text)
            self.popup(text)

    def close_zones(self):
        """Clear what a coming market break or release says must go."""
        news = (closing_news(self.releases(), to_datetime(api.Server.TimeInUtc),
                             self.news_minutes)
                if self.close_before_news else None)
        present = set()
        for key, what, item, action in (
                [("p%s" % p.Id, "close", p, api.ClosePosition)
                 for p in api.Positions]
                + [("o%s" % o.Id, "cancel", o, api.CancelPendingOrder)
                   for o in api.PendingOrders]):
            name = str(item.SymbolName)
            due = self.break_zone(name)
            if due is None and news is None:
                continue
            present.add(key)
            if what == "close" and self.held(name):
                continue  # a close now would itself break the news rule
            if due and (name, due[0]) not in self.break_told:
                self.break_told.add((name, due[0]))
                text = "%s: market break in %s, closing" % (
                    name, countdown(due[0] - due[1]))
                log("Warning", "Guard " + text)
                self.popup(text)
            self.attempt(key, "%s %s" % (what, name),
                         lambda a=action, i=item: a(i))
        for key in list(self.tries):
            if key not in present:
                del self.tries[key]


    def release_target(self, state):
        """End the target lock once all is closed, if it should end.

        Without "stay locked" it always does. With it, only when what was
        booked is short of the target after all (slippage).
        """
        nothing_open = not (list(api.Positions) or list(api.PendingOrders))
        if self.kind != "target" or not nothing_open or state is None:
            self.flat = 0
            return
        if self.day == "once":
            self.set_target_done(True)
            self.save_lock("", "")
            log("Info", "Guard: target reached and all closed, trading allowed again")
            return
        self.flat += 1
        if self.flat < SETTLE_TICKS or state.profit >= state.required:
            return
        self.save_lock("", "")
        self.flat = 0
        text = "Closed short of the target: trading allowed again"
        log("Warning", "Guard: " + text)
        self.popup(text)

    def warn(self, state, today):
        for limit, name, near, used, allowed in (
                ("daily", "Daily", state.daily_warn, state.daily_used,
                 state.daily_limit),
                ("max", "Max", state.max_warn, state.max_used, state.max_limit)):
            seen = (limit, today)
            if near and seen not in self.warned:
                self.warned.add(seen)
                self.popup("%s loss at %s of %s" % (
                    name, "{:,.0f}".format(used), "{:,.0f}".format(allowed)))
        seen = ("consistency", today)
        if (self.phase == "Challenge" and seen not in self.warned
                and consistency_pending(state.profit, state.required,
                                        state.capital)):
            self.warned.add(seen)
            self.popup("10%% reached, best day rule not met: need %s, have %s" % (
                "{:,.0f}".format(state.required), "{:,.0f}".format(state.profit)))

    def popup(self, text):
        if not self.popup_on:
            return
        try:
            api.Notifications.ShowPopup("FTMO Guardian", text,
                                        PopupNotificationState.Information)
        except Exception as error:
            log("Error", "ERROR popup: %s" % error)

    def close_everything(self):
        present = set()
        # a loss limit may close inside the news window only if asked to
        at_once = (self.kind in ("daily", "max") and not self.close_before_news
                   and self.loss_in_news == "Close")
        for position in list(api.Positions):
            present.add("p%s" % position.Id)
            if not at_once and self.held(str(position.SymbolName)):
                continue  # closed as soon as the window ends
            self.attempt("p%s" % position.Id, "close %s" % position.SymbolName,
                         lambda p=position: api.ClosePosition(p))
        for pending in list(api.PendingOrders):
            present.add("o%s" % pending.Id)
            self.attempt("o%s" % pending.Id, "cancel %s" % pending.SymbolName,
                         lambda o=pending: api.CancelPendingOrder(o))
        for key in list(self.tries):
            if key not in present:
                del self.tries[key]

    def attempt(self, key, what, action):
        attempts, due = self.tries.get(key, (0, 0))
        if self.ticks < due:
            return
        self.tries[key] = (attempts + 1, self.ticks + retry_ticks(attempts))
        try:
            result = action()
            log("Warning" if result.IsSuccessful else "Error", "Guard %s -> %s" % (
                what, "ok" if result.IsSuccessful else result.Error))
        except Exception as error:
            log("Error", "ERROR guard %s: %s" % (what, error))

    # ---- what the chart shows ----

    def status(self):
        """(word, the lines to show under the numbers)."""
        if not self.enabled:
            return "INACTIVE", ()
        if self.kind:
            return "LOCKED", LOCK_LINES[self.kind]
        if self.no_data:
            return "NO DATA", (("Data", "see log"),)
        if self.phase == "Funded" and self.feed.failed and not self.feed.fetched:
            return "ACTIVE", (("News", "unknown"),)
        return "ACTIVE", ()

# ---- panel_plugin ----
"""FTMO Guardian: the cTrader layer. One panel on every open chart.

Orders are sent only when the user clicks SELL or BUY, or drops a handle.
Local imports below are removed by build.py, which makes the single file.
"""


ORDER_LABEL = "FTMO Guardian"
NEUTRAL_COLOR = Color.FromArgb(255, 55, 65, 81)
FIELD_COLOR = Color.FromArgb(255, 31, 41, 55)
INVALID_COLOR = Color.FromArgb(255, 160, 62, 66)  # size cannot be traded
MUTED_COLOR = Color.FromArgb(255, 128, 136, 150)
FONT = "Tahoma"  # sharp when small; digits are one width, so columns line up
FONT_SIZE = 11
ROUND = 4
LINE_COLOR = Color.FromArgb(70, 160, 170, 185)  # table rules
EDGE_COLOR = Color.FromArgb(255, 100, 112, 130)  # input outlines
PAD = "\u00a0\u00a0"  # dropdowns ignore padding, so text carries it
ACTIVE_COLOR = Color.FromArgb(255, 22, 163, 108)
MESSAGE_WIDTH = 420  # wider than the trader, so a message stays on one line
# (offset down and right, colour): a near, darker edge and a farther, faint one
SHADOW_LAYERS = ((3, 22), (1, 48))  # offset, darkness out of 255
GRIP = "\u283f"  # the dotted drag mark


def to_datetime(value):
    return datetime(value.Year, value.Month, value.Day,
                    value.Hour, value.Minute, value.Second)


def text_block(width, alignment, color=None, height=16):
    block = TextBlock()
    block.Width = width
    block.Height = height
    block.FontFamily = FONT
    block.FontSize = FONT_SIZE
    block.ForegroundColor = color or Color.White
    block.TextAlignment = alignment
    block.IsHitTestVisible = False
    return block


def button(text, width, height, color, on_click):
    control = Button()
    control.Text = text
    control.Width = width
    control.Height = height
    control.MinHeight = 0
    control.MinWidth = 0
    control.Margin = Thickness(0)
    control.Padding = Thickness(0)
    control.FontFamily = FONT
    control.FontSize = FONT_SIZE
    control.CornerRadius = CornerRadius(ROUND)
    control.BackgroundColor = color
    control.ForegroundColor = Color.White

    def clicked(args):
        try:
            on_click()
        except Exception as error:
            log("Error", "ERROR button %s: %s" % (text, error))

    control.Click += clicked
    return control


def corners(top_left, top_right, bottom_right, bottom_left):
    """Different radius per corner; square if cTrader will not take four."""
    try:
        return CornerRadius(top_left, top_right, bottom_right, bottom_left)
    except Exception:
        return CornerRadius(0)


def hex_color(color):
    """A chart colour written the way the SVG shapes need it."""
    return "#%02X%02X%02X" % (int(color.R), int(color.G), int(color.B))


def price_face(control):
    """Put a price with small last digits inside a button.

    Returns the two text blocks that take the price.
    """
    big = TextBlock()
    big.FontSize = 14
    big.FontWeight = FontWeight.Bold
    small = TextBlock()
    small.FontSize = 10
    small.Margin = Thickness(0, 4, 0, 0)  # sits on the same line as the rest
    for block in (big, small):
        block.FontFamily = FONT
        block.ForegroundColor = Color.White
        block.IsHitTestVisible = False
    face = row(big, small)
    face.HorizontalAlignment = HorizontalAlignment.Center
    face.IsHitTestVisible = False
    control.Content = face
    return big, small


def row(*controls):
    panel = StackPanel()
    panel.Orientation = Orientation.Horizontal
    for control in controls:
        panel.AddChild(control)
    return panel


def block_color(width, height, color):
    border = Border()
    border.Width = width
    border.Height = height
    border.BackgroundColor = color
    border.CornerRadius = CornerRadius(2)
    return border


# The names in config.json: cTrader's Parameters box
PARAMETERS = ("ShowBarClose", "CloseDelayMs", "AccountType", "GuardOn",
              "SafetyMarginPercent", "WarningPercent", "BufferInDollars",
              "BufferAmount", "StayLockedAfterTarget", "DailyCapOn",
              "DailyCapPercent", "BreakZoneHours", "CloseBeforeNews", "NewsMinutesBefore",
              "LossHitDuringNews", "DailyTargetAmount", "DailyTargetInDollars",
              "CloseAtDailyTargetChallenge", "CloseAtDailyTargetFunded",
              "FundedTargetAmount", "FundedTargetInDollars",
              "CloseAtFundedTarget", "PopupOn", "LogLevel")


def parameter_values():
    """What the Parameters box holds; names it does not have are left out."""
    values = {}
    for name in PARAMETERS:
        try:
            value = getattr(api, name)
        except Exception:
            continue
        if name in LISTS:  # a .NET list value: take its name
            value = str(value)
            if value not in LISTS[name]:
                if len(value) < 40:
                    log("Warning", name + " not recognised: " + value)
                continue
        if isinstance(value, (bool, int, float, str)):
            values[name] = value
    return values


def parameters_line(values):
    return ", ".join("%s=%s" % (name, values.get(name, "missing"))
                     for name in PARAMETERS)


ACCOUNT_TYPES = ("OneStepChallenge", "OneStepFunded")  # as in the .cs file
# lists in the Parameters box, and what each may hold
LISTS = {"AccountType": ACCOUNT_TYPES, "LogLevel": LOG_LEVELS,
         "LossHitDuringNews": ("Wait", "Close")}


class AccountNumbers():
    """The numbers shown on every panel, worked out from the account."""

    def __init__(self):
        self.lines = {"daily": "?", "max": "?", "target": "?"}
        self.problem = None
        self.floors = None  # (account, day, capital, day reference, highest)

    def refresh(self):
        items = list(api.Transactions)
        deposits = sorted((t for t in items if t.Type == TransactionType.Deposit),
                          key=lambda t: t.Time.Ticks)
        if not deposits:
            return self.unknown("no deposit found")
        isc = float(deposits[0].Amount)
        now_utc = to_datetime(api.Server.TimeInUtc)
        offset = timedelta(minutes=round(
            (to_datetime(api.Server.Time) - now_utc).total_seconds() / 60))
        withdrawals = [t for t in items if t.Type == TransactionType.Withdrawal]
        withdrawn = sum(abs(float(t.Amount)) for t in withdrawals)
        withdrawal_utc = max((to_datetime(t.Time) - offset for t in withdrawals),
                             default=None)
        trades = [ClosedTrade(to_datetime(t.ClosingTime) - offset,
                              float(t.NetProfit), float(t.Balance))
                  for t in api.History]
        balance = float(api.Account.Balance)
        if not history_is_complete(isc, balance, trades, withdrawn):
            return self.unknown("history does not add up to the balance")
        now_equity = equity(balance, self.open_positions())
        day_ref = day_reference(isc, balance, trades, now_utc, withdrawal_utc)
        high = self.kept_high(
            highest_midnight_balance(isc, trades, now_utc, withdrawal_utc),
            str(withdrawal_utc))
        self.floors = (int(api.Account.Number), trading_day(now_utc),
                       isc, day_ref, high, trades)
        state = check_losses(now_equity, isc, day_ref, high)
        needed = required_profit(isc, trades, now_utc, now_equity - balance)
        self.lines = {
            "daily": used_of_limit(state.daily_used, state.daily_limit),
            "max": used_of_limit(state.max_used, state.max_limit),
            "target": used_of_limit(now_equity - isc, needed),
        }
        self.problem = None

    def kept_high(self, high, since):
        """The highest midnight balance is saved and never moves down.

        A withdrawal starts it afresh.
        """
        key = "ftmo guard %d high" % int(api.Account.Number)
        saved = (read_setting(key) or "").split("|")
        stamp = "".join(c for c in since if c.isalnum())
        try:
            if saved[1] == stamp:
                high = max(high, float(saved[0]))
        except (IndexError, ValueError):
            pass
        value = "%.2f|%s" % (high, stamp)
        if "|".join(saved) != value:
            write_setting(key, value)
        return high

    def loss_state(self, margin_pct, warn_pct):
        """Where the account stands right now, or None if it is not known."""
        now_utc = to_datetime(api.Server.TimeInUtc)
        current = (int(api.Account.Number), trading_day(now_utc))
        if self.floors is None or self.floors[:2] != current:
            return None
        isc, day_ref, high, trades = self.floors[2:]
        balance = float(api.Account.Balance)
        now_equity = equity(balance, self.open_positions())
        state = check_losses(now_equity, isc, day_ref, high, margin_pct, warn_pct)
        state.capital = isc
        state.high = high
        state.profit = now_equity - isc
        state.day_profit = now_equity - day_ref  # closed today plus open
        state.required = required_profit(isc, trades, now_utc,
                                         now_equity - balance)
        return state

    def open_positions(self):
        return [OpenPosition(float(p.GrossProfit), float(p.Swap),
                             2 * abs(float(p.Commissions)))
                for p in api.Positions]

    def unknown(self, reason):
        if reason != self.problem:
            log("Warning", "Numbers unknown: " + reason)
        self.problem = reason
        self.lines = {"daily": "?", "max": "?", "target": "?"}


def read_setting(key):
    try:
        return api.LocalStorage.GetString(key, LocalStorageScope.Device)
    except Exception as error:
        log("Error", "ERROR reading setting %s: %s" % (key, error))
        return None


def write_setting(key, value):
    api.LocalStorage.SetString(key, value, LocalStorageScope.Device)
    api.LocalStorage.Flush(LocalStorageScope.Device)


class Sizes():
    """The 100% size per instrument, kept on this PC."""

    def get(self, symbol_name):
        saved = read_setting(storage_key(symbol_name))
        try:
            return float(saved) if saved else 0.0
        except ValueError:
            return 0.0

    def set(self, symbol_name, lots):
        write_setting(storage_key(symbol_name), lots_text(lots))


class SizeField():
    """One 100% size: type it, or pick it from the list.

    The list is cTrader's own dropdown, which floats over the rows below.
    The type-in box sits on top of it and leaves only its arrow showing.
    A size that cannot be traded turns the field red and the lowest size
    is saved instead. The typed text is never rewritten.
    """

    def __init__(self, text, limits, options, on_size):
        self.limits = limits  # (step, minimum, maximum) in lots
        self.options = options
        self.on_size = on_size

        self.list = ComboBox()
        self.list.Width = 70
        self.list.Height = 20
        self.list.MinHeight = 0
        self.list.MinWidth = 0
        self.list.FontFamily = FONT
        self.list.FontSize = FONT_SIZE
        self.list.HorizontalAlignment = HorizontalAlignment.Left
        for value in options:
            self.list.AddItem(value)
        if text in options:
            self.list.SelectedItem = text
        self.list.SelectedItemChanged += lambda args: self.picked(args.SelectedItem)

        self.box = TextBox()
        self.box.Width = 46
        self.box.Height = 20
        self.box.MinHeight = 0
        self.box.MinWidth = 0
        self.box.FontFamily = FONT
        self.box.FontSize = FONT_SIZE
        self.box.BackgroundColor = Color.Transparent
        self.box.BorderThickness = Thickness(0)
        self.box.ForegroundColor = Color.White
        self.box.Margin = Thickness(0)
        self.box.Padding = Thickness(0, 0, 6, 0)
        self.box.TextAlignment = TextAlignment.Right
        self.box.TextWrapping = TextWrapping.NoWrap
        self.box.Text = text
        self.box.TextChanged += lambda args: self.typed()

        self.field = Border()  # the box is never restyled, this is
        self.field.Child = self.box
        self.field.Width = 46
        self.field.Height = 20
        self.field.BackgroundColor = FIELD_COLOR
        self.field.HorizontalAlignment = HorizontalAlignment.Left

        self.control = Grid(1, 1)
        self.control.Width = 70
        self.control.Height = 20
        self.control.AddChild(self.list, 0, 0)
        self.control.AddChild(self.field, 0, 0)  # on top

    def typed(self):
        lots = parse_lots(self.box.Text, *self.limits)
        self.field.BackgroundColor = INVALID_COLOR if lots is None else FIELD_COLOR
        self.on_size(self.limits[1] if lots is None else lots)
        if self.list.SelectedItem not in (None, self.box.Text):
            try:  # so that choosing the old entry again still counts
                self.list.SelectedIndex = -1
            except Exception as error:
                log("Error", "ERROR clearing size list: %s" % error)

    def picked(self, value):
        if value:
            self.box.Text = str(value)
            self.typed()


def delay_ticks(ms):
    """Timer ticks that add up to at least the delay."""
    return ms // 250 + 1 if ms else 0


def positive(amount):
    """The amount as a number above zero, or None."""
    try:
        value = float(amount())
    except Exception:
        return None
    return value if 0 < value < 1e15 else None


TABLE_WIDTHS = (74, 74)  # instrument, size; the value column takes the rest


def size_limits(symbol):
    """(step, minimum, maximum) in lots."""
    lot = float(symbol.LotSize)
    return (symbol.VolumeInUnitsStep / lot, symbol.VolumeInUnitsMin / lot,
            symbol.VolumeInUnitsMax / lot)


class SettingsBlock():
    """Watchlist and position sizes in cTrader's side panel.

    Everything else is in the plugin's Parameters box.
    """

    def __init__(self, sizes, chart_symbols, on_size):
        self.sizes = sizes
        self.chart_symbols = chart_symbols
        self.on_size = on_size
        self.chosen = read_setting("ftmo watchlist")
        self.symbols = None
        self.names = []
        self.pickers = {}
        self.values = {}
        self.value_noted = set()
        self.block = api.Asp.SymbolTab.AddBlock("FTMO Guardian")
        self.block.IsExpanded = True
        self.block.Height = 460

    # ---- what to list ----

    def listing(self):
        """(watchlist names, the chosen one, its symbols)."""
        lists = {w.Name: w for w in api.Watchlists}
        names = list(lists)
        if not names:
            return names, None, self.chart_symbols()
        chosen = self.chosen if self.chosen in lists else names[0]
        return names, chosen, [str(n) for n in lists[chosen].SymbolNames]

    def refresh(self):
        """Redraw only when the watchlists or the symbols have changed."""
        names, chosen, symbols = self.listing()
        if (names, chosen, symbols) == (self.names, self.shown, self.symbols):
            return
        self.names, self.shown, self.symbols = names, chosen, symbols
        self.build(names, chosen, symbols)

    shown = None

    # ---- drawing ----

    def build(self, names, chosen, symbols):
        stack = StackPanel()
        stack.Margin = Thickness(10)
        stack.HorizontalAlignment = HorizontalAlignment.Stretch
        stack.AddChild(self.heading("Position size"))
        if names:
            self.watchlist = self.dropdown([PAD + n for n in names],
                                           PAD + chosen, None)
            self.watchlist.HorizontalAlignment = HorizontalAlignment.Stretch
            self.watchlist.SelectedItemChanged += (
                lambda args: self.pick_watchlist(args.SelectedItem))
            self.watchlist.Margin = Thickness(0, 0, 0, 8)
            stack.AddChild(self.watchlist)
        else:
            stack.AddChild(self.text("No watchlist found: open charts shown"))
        stack.AddChild(self.value_row())

        self.pickers = {}
        self.values = {}
        self.table = Grid(len(symbols) + 1, 3)
        self.columns(self.table)
        titles = ("Instrument", "100% size",
                  "Value %s" % api.Account.Asset.Name)
        for column, title in enumerate(titles):
            label = self.text(title)
            label.ForegroundColor = MUTED_COLOR
            if column == 2:
                self.value_heading = label
            if column:  # over the numbers
                label.HorizontalAlignment = HorizontalAlignment.Right
                label.Margin = Thickness(0, 0, 5, 0)
            self.cell(label, 0, column)
        for index, name in enumerate(symbols, start=1):
            self.cell(self.text(name), index, 0)
            picker = self.size_picker(name)
            if picker is not None:
                self.pickers[name] = picker
                self.cell(picker.control, index, 1)
                value = self.text("-")
                value.FontSize = FONT_SIZE - 1
                value.ForegroundColor = MUTED_COLOR
                value.HorizontalAlignment = HorizontalAlignment.Right
                self.values[name] = value
                self.cell(value, index, 2)
        stack.AddChild(self.table)
        self.update_values()

        scroll = ScrollViewer()
        scroll.Content = stack
        # sideways scrolling would give the table no width to fill
        scroll.HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled
        scroll.VerticalScrollBarVisibility = ScrollBarVisibility.Auto
        self.block.Child = scroll

    def columns(self, grid):
        """Instrument and size fixed, the third column fills the width."""
        for column, width in enumerate(TABLE_WIDTHS):
            grid.Columns[column].SetWidthInPixels(width)
        grid.Columns[len(TABLE_WIDTHS)].SetWidthInStars(1)
        grid.HorizontalAlignment = HorizontalAlignment.Stretch

    def size_picker(self, name):
        symbol = api.Symbols.GetSymbol(name)
        if symbol is None:
            return None
        limits = size_limits(symbol)
        saved = self.sizes.get(name)
        current = saved or default_size(*limits)
        options = [list_text(v) for v in size_options(*limits)]
        return SizeField(list_text(current), limits, options,
                         lambda lots, n=name: self.pick_size(n, lots))

    def update_values(self):
        """What each size is worth at the current price."""
        for name, label in self.values.items():
            label.Text = self.value_of(name)

    def value_of(self, name):
        symbol = api.Symbols.GetSymbol(name)
        lots = self.sizes.get(name) or default_size(*size_limits(symbol))
        value = self.worth(name, symbol, lots)
        return "-" if value is None else "{:,.0f}".format(value)

    def worth(self, name, symbol, lots):
        """What a size is worth now in the account's currency, or None.

        cTrader's own conversion first, else its tick value.
        """
        price = positive(lambda: symbol.Bid)
        if price is None:
            return None
        units = lots * float(symbol.LotSize)
        converted = positive(lambda: symbol.QuoteAsset.Convert(
            api.Account.Asset, units * price))
        by_tick = positive(lambda: units * price / symbol.TickSize
                           * symbol.TickValue)
        if name not in self.value_noted:
            self.value_noted.add(name)
            log("Debug", "Value %s: %.10g units at %.10g, converted %s, "
                "tick value %s" % (
                    name, units, price,
                    "failed" if converted is None else "%.0f" % converted,
                    "failed" if by_tick is None else "%.0f" % by_tick))
        return converted or by_tick

    # ---- one value for every size ----

    def value_row(self):
        label = self.text("Value %s" % api.Account.Asset.Name)
        self.value_box = TextBox()
        self.value_box.Width = 70
        self.value_box.Height = 20
        self.value_box.MinHeight = 0
        self.value_box.MinWidth = 0
        self.value_box.FontFamily = FONT
        self.value_box.FontSize = FONT_SIZE
        self.value_box.BackgroundColor = Color.Transparent
        self.value_box.BorderThickness = Thickness(0)
        self.value_box.ForegroundColor = Color.White
        self.value_box.Padding = Thickness(0, 0, 6, 0)
        self.value_box.TextAlignment = TextAlignment.Right
        self.value_box.Text = read_setting("ftmo value target") or ""
        self.value_field = Border()  # the box is never restyled, this is
        self.value_field.Child = self.value_box
        self.value_field.Width = 70
        self.value_field.Height = 20
        self.value_field.BackgroundColor = FIELD_COLOR
        apply = button("Apply to all", 76, 20, ACTIVE_COLOR, self.apply_value)
        apply.HorizontalAlignment = HorizontalAlignment.Right
        # the same columns as the table, so the box and button line up with it
        self.value_line = Grid(1, 3)
        self.columns(self.value_line)
        self.value_line.Margin = Thickness(0, 0, 0, 8)
        for column, part in enumerate((label, self.value_field, apply)):
            self.value_line.AddChild(part, 0, column)
        return self.value_line

    def apply_value(self):
        """Set every listed size to the lot closest to the typed value."""
        text = str(self.value_box.Text)
        target = parse_value(text)
        if target is None:
            self.value_field.BackgroundColor = INVALID_COLOR
            return
        write_setting("ftmo value target", text.strip())
        for name in list(self.pickers):
            symbol = api.Symbols.GetSymbol(name)
            per_lot = self.worth(name, symbol, 1.0)
            if per_lot is None:
                log("Warning", "No price for %s: size not changed" % name)
                continue
            lots = lots_for_value(target, per_lot, *size_limits(symbol))
            self.sizes.set(name, lots)
            self.on_size(name)
            log("Info", "Size %s set to %s for a value of %s" % (
                name, lots_text(lots), lots_text(target)))
        self.symbols = None  # redraw with the new sizes
        self.refresh()

    def dropdown(self, items, selected, width):
        combo = ComboBox()
        if width:
            combo.Width = width
        combo.Height = 22
        combo.FontFamily = FONT
        combo.FontSize = FONT_SIZE
        for item in items:
            combo.AddItem(item)
        combo.SelectedItem = selected
        return combo

    def heading(self, value):
        label = self.text(value)
        label.FontWeight = FontWeight.Bold
        label.Margin = Thickness(0, 0, 0, 6)
        return label

    def text(self, value):
        label = TextBlock()
        label.Text = value
        label.FontFamily = FONT
        label.FontSize = FONT_SIZE
        label.VerticalAlignment = VerticalAlignment.Center
        return label

    def cell(self, content, row_index, column):
        """One table cell, with a rule under it."""
        frame = Border()
        frame.Child = content
        if column < len(TABLE_WIDTHS):
            frame.Width = TABLE_WIDTHS[column]
        else:
            frame.HorizontalAlignment = HorizontalAlignment.Stretch
        frame.Height = 26
        frame.BorderColor = LINE_COLOR
        frame.BorderThickness = Thickness(0, 0, 0, 1)
        self.table.AddChild(frame, row_index, column)

    # ---- what the user picks (saved at once) ----

    def pick_watchlist(self, shown):
        name = str(shown).strip() if shown else None
        if name and name != self.chosen:
            self.chosen = name
            write_setting("ftmo watchlist", self.chosen)

    def pick_size(self, symbol_name, value):
        if not value:
            return
        lots = float(value)
        if lots != self.sizes.get(symbol_name):
            self.sizes.set(symbol_name, lots)
            self.on_size(symbol_name)
            self.update_values()


class ChartPanel():
    """The numbers (top left) and the trader (top centre) on one chart."""

    guard = None  # set by the plugin
    close_ticks = 3  # set by the plugin from the Panel tab
    closing = 0  # timer ticks left before the panel collapses

    def __init__(self, chart, account, sizes):
        self.chart = chart
        self.account = account
        self.sizes = sizes
        self.sentiment_noted = set()
        self.size_ok = None
        self.built = False
        self.symbol_name = None
        self.symbol = None
        self.left = panel_left(chart.Width)
        self.drag_side = None
        self.drag_price = None
        self.scrolling_before = True
        self.build_numbers()
        self.build_bar_close()
        self.build_shadows()  # first, so the buttons sit on top
        self.build_shapes()  # under the buttons
        self.build_trader()
        self.built = True
        self.set_open(False)
        self.load_colors("start")
        chart.ColorsChanged += self.on_colors_changed
        chart.MouseLeave += self.on_mouse_leave
        chart.MouseDown += self.on_mouse_down
        chart.MouseMove += self.on_mouse_move
        chart.MouseUp += self.on_mouse_up
        chart.Drag += self.on_mouse_move
        chart.DragEnd += self.on_mouse_up
        self.update()

    # ---- drawing ----

    def build_numbers(self):
        """Plain text over the chart: no background, in the chart's own colour."""
        color = self.chart.ColorSettings.ForegroundColor
        stack = StackPanel()
        self.names = []
        self.status_name = text_block(90, TextAlignment.Left, color)
        self.status_name.Text = "FTMO Guardian:"
        self.status = text_block(60, TextAlignment.Right, MUTED_COLOR)
        self.status.Text = "INACTIVE"
        stack.AddChild(row(self.status_name, self.status))
        self.lock_rows = []
        self.values = {}
        for key, label in (("daily", "Daily"), ("max", "Max"),
                           ("target", "Target")):
            name = text_block(52, TextAlignment.Left, color)
            name.Text = label
            self.names.append(name)
            value = text_block(98, TextAlignment.Right, color)
            self.values[key] = value
            line = row(name, value)
            if key == "target":
                self.target_row = line
            stack.AddChild(line)
        self.goal_rows = []
        for _ in range(2):  # custom targets, shown when set
            name = text_block(52, TextAlignment.Left, color)
            value = text_block(98, TextAlignment.Right, color)
            self.names.append(name)
            line = row(name, value)
            line.IsVisible = False
            self.goal_rows.append((line, name, value))
            stack.AddChild(line)
        for _ in range(2):  # shown only while there is something to say
            name = text_block(52, TextAlignment.Left, color)
            value = text_block(98, TextAlignment.Right, color)
            line = row(name, value)
            line.IsVisible = False
            self.lock_rows.append((line, name, value))
            stack.AddChild(line)
        stack.IsHitTestVisible = False
        self.numbers = stack
        self.place(stack, 8, 8)

    def build_bar_close(self):
        """The countdown, on its own at the top right: bold red."""
        name = text_block(84, TextAlignment.Left, Color.Red)
        name.Text = "BAR CLOSE"
        value = text_block(64, TextAlignment.Right, Color.Red)
        for part in (name, value):
            part.FontWeight = FontWeight.Bold
            part.FontSize = 13
            part.Height = 18
        self.values["bar"] = value
        self.bar_line = row(name, value)
        self.bar_line.IsHitTestVisible = False
        self.bar_line.HorizontalAlignment = HorizontalAlignment.Right
        self.bar_line.VerticalAlignment = VerticalAlignment.Top
        # clear of cTrader's own icon in the chart's top right corner
        self.bar_line.Margin = Thickness(0, 8, 40, 0)
        self.chart.AddControl(self.bar_line)
        self.build_zone()

    def build_zone(self):
        """NO TRADE ZONE, pinned at the top and bottom of the chart."""
        labels = []
        for side, margin in ((VerticalAlignment.Top, Thickness(0, 62, 0, 0)),
                             (VerticalAlignment.Bottom, Thickness(0, 0, 0, 28))):
            label = TextBlock()
            label.FontFamily = FONT
            label.FontSize = 13
            label.FontWeight = FontWeight.Bold
            label.ForegroundColor = Color.Red
            label.HorizontalAlignment = HorizontalAlignment.Center
            label.VerticalAlignment = side
            label.Margin = margin
            label.IsHitTestVisible = False
            label.IsVisible = False
            self.chart.AddControl(label)
            labels.append(label)
        self.zone_top, self.zone_bottom = labels

    def show_zone(self):
        self.in_zone = (self.guard.zone(self.symbol_name)
                        if self.guard is not None else None)
        text = ""
        if self.in_zone is not None:
            starts, ends, what, when, now = self.in_zone
            local = when + cet_offset(when)
            left = ("in %s" % countdown(when - now) if now < when
                    else "clear in %s" % countdown(ends - now))
            text = "NO TRADE ZONE  %s %s %02d:%02d CE(S)T, %s" % (
                what, ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat",
                       "Sun")[local.weekday()], local.hour, local.minute, left)
        for label in (self.zone_top, self.zone_bottom):
            label.Text = text
            label.IsVisible = self.in_zone is not None
        self.shade_zone()

    shaded = None  # what the shaded background was last drawn for

    def shade_zone(self):
        """A shaded stretch up to the break, on timeframes where it reads."""
        frame = str(self.chart.TimeFrame)
        wanted = None
        if self.in_zone is not None:
            starts, ends, what = self.in_zone[:3]
            # breaks read up to 1 hour charts, news only up to 5 minutes
            fits = (frame.startswith("Minute") or frame == "Hour"
                    if what == "market break" else
                    frame in ("Minute", "Minute2", "Minute3", "Minute4", "Minute5"))
            if fits:
                wanted = (self.symbol_name, frame, starts, ends)
        # cTrader may drop the drawing, so also look whether it is still there
        if wanted == self.shaded and (
                wanted is None or self.chart.FindObject("ftmo zone") is not None):
            return
        self.shaded = wanted
        if wanted is None:
            self.chart.RemoveObject("ftmo zone")
            if self.in_zone is not None:
                self.note_shading(frame, "none, not on this timeframe")
            return
        now = self.in_zone[4]
        server = api.Server.TimeInUtc
        area = self.chart.DrawRectangle(
            "ftmo zone", server.AddSeconds((starts - now).total_seconds()), 0.0,
            server.AddSeconds((ends - now).total_seconds()),
            float(self.symbol.Bid) * 10, Color.FromArgb(35, 220, 38, 38))
        area.IsFilled = True
        area.IsInteractive = False
        self.note_shading(frame, "from %d minutes ago to %d minutes ahead (zone %s)" % (
            (now - starts).total_seconds() // 60,
            (ends - now).total_seconds() // 60, self.in_zone[2]))

    shading_noted = None

    def note_shading(self, frame, text):
        """Log what was shaded, once per symbol, timeframe and zone."""
        key = (self.symbol_name, frame, self.in_zone[1])
        if key != self.shading_noted:
            self.shading_noted = key
            log("Debug", "Shading %s %s: %s" % (self.symbol_name, frame, text))

    def build_shadows(self):
        """cTrader has no shadow setting, so faint shapes sit behind each button.

        Sell and Buy cast one L-shaped shadow each, following their outline.
        """
        self.shadows = []
        half = (PANEL_WIDTH - GAP) // 2
        for offset, alpha in SHADOW_LAYERS:
            rects = element_rects()
            try:
                for x, mirrored in ((0, False), (half + GAP, True)):
                    image = self.l_image(half, "#000000", mirrored)
                    image.Opacity = alpha / 255
                    self.add_shadow(image, x + offset, PANEL_Y + offset)
                rects = rects[4:]  # the two price tiles and two legs are done
            except Exception as error:
                log("Error", "ERROR shadow shapes: %s" % error)
            for x, y, width, height in rects:
                box = block_color(width, height, Color.FromArgb(alpha, 0, 0, 0))
                box.CornerRadius = CornerRadius(ROUND + 1)
                self.add_shadow(box, x + offset, PANEL_Y + y + offset)

        self.closed_shadows = []
        for offset, alpha in SHADOW_LAYERS:
            for x in (0, half + GAP):
                box = block_color(half, TOP_HEIGHT, Color.FromArgb(alpha, 0, 0, 0))
                box.CornerRadius = CornerRadius(ROUND + 1)
                self.closed_shadows.append(box)
                self.add_shadow(box, x + offset, PANEL_Y + offset)

    def add_shadow(self, shape, x, y):
        shape.IsHitTestVisible = False
        self.shadows.append((shape, (x, y)))
        self.place(shape, self.left + x, y)

    def l_image(self, width, color, mirrored):
        image = Image()
        image.Source = SvgIcon(l_shape_svg(
            width, TOP_HEIGHT, LEG_WIDTH, TOP_HEIGHT + LEG_HEIGHT, ROUND,
            color, mirrored))
        image.Width = width
        image.Height = TOP_HEIGHT + LEG_HEIGHT
        image.IsHitTestVisible = False
        return image

    def build_shapes(self):
        """Sell and Buy as one L-shaped picture each, like cTrader's panel."""
        self.shapes = []
        half = (PANEL_WIDTH - GAP) // 2
        try:
            for x, mirrored in ((0, False), (half + GAP, True)):
                color = hex_color(self.side_color(mirrored))
                self.shapes.append((self.l_image(half, color, mirrored),
                                    (x, PANEL_Y)))
            for image, (x, y) in self.shapes:
                self.place(image, self.left + x, y)
        except Exception as error:
            self.shapes = []  # the buttons keep their own colour instead
            log("Error", "ERROR button shapes: %s" % error)

    def build_trader(self):
        self.open = True
        half = (PANEL_WIDTH - GAP) // 2
        under = Thickness(0, 0, 0, GAP)
        stack = StackPanel()

        def order(side):
            return lambda: self.guarded_order(lambda: self.market_order(side))

        # Sell and Buy are each a price tile plus a leg that wraps down beside
        # the size, as on cTrader's own panel.
        self.sell = button("Sell", half, TOP_HEIGHT, NEUTRAL_COLOR, order("sell"))
        self.buy = button("Buy", half, TOP_HEIGHT, NEUTRAL_COLOR, order("buy"))
        self.sell.CornerRadius = corners(ROUND, ROUND, ROUND, 0)
        self.buy.CornerRadius = corners(ROUND, ROUND, 0, ROUND)
        self.buy.Margin = Thickness(GAP, 0, 0, 0)
        self.sell_price = price_face(self.sell)
        self.buy_price = price_face(self.buy)
        stack.AddChild(row(self.sell, self.buy))

        self.sell_leg = button("Sell", LEG_WIDTH, LEG_HEIGHT, NEUTRAL_COLOR, order("sell"))
        self.buy_leg = button("Buy", LEG_WIDTH, LEG_HEIGHT, NEUTRAL_COLOR, order("buy"))
        for leg in (self.sell_leg, self.buy_leg):
            leg.CornerRadius = corners(0, 0, ROUND, ROUND)

        if self.shapes:
            for control in (self.sell, self.buy, self.sell_leg, self.buy_leg):
                control.BackgroundColor = Color.Transparent
                control.BorderThickness = Thickness(0)

        self.size_box = TextBox()
        self.size_box.Width = SIZE_WIDTH
        self.size_box.Height = 20
        self.size_box.MinHeight = 0
        self.size_box.MinWidth = 0
        self.size_box.FontFamily = FONT
        self.size_box.FontSize = FONT_SIZE
        # The box itself is never restyled; the field behind it turns red.
        self.size_box.BackgroundColor = Color.Transparent
        self.size_box.BorderThickness = Thickness(0)
        self.size_box.ForegroundColor = Color.White
        self.size_box.Margin = Thickness(0)
        self.size_box.Padding = Thickness(0)
        self.size_box.TextAlignment = TextAlignment.Center
        self.size_box.TextWrapping = TextWrapping.NoWrap
        self.size_box.AcceptsReturn = False
        self.size_box.TextChanged += lambda args: self.check_size()
        self.size_field = Border()
        self.size_field.Child = self.size_box
        self.size_field.Width = SIZE_WIDTH
        self.size_field.Height = 20
        self.size_field.CornerRadius = CornerRadius(ROUND)
        self.size_field.BackgroundColor = FIELD_COLOR

        minus = button("-", STEP_WIDTH, 20, NEUTRAL_COLOR, lambda: self.nudge(-1))
        plus = button("+", STEP_WIDTH, 20, NEUTRAL_COLOR, lambda: self.nudge(1))
        minus.Margin = Thickness(GAP, GAP, 0, 0)
        self.size_field.Margin = Thickness(3, GAP, 0, 0)
        plus.Margin = Thickness(3, GAP, GAP, 0)
        for control in (self.sell_leg, self.buy_leg):
            control.VerticalAlignment = VerticalAlignment.Top
        size_row = row(self.sell_leg, minus, self.size_field, plus, self.buy_leg)
        size_row.Margin = under
        self.size_row = size_row
        stack.AddChild(size_row)

        third = (PANEL_WIDTH - 2 * GAP) // 3
        percents = [button("%d%%" % percent, third, 18, NEUTRAL_COLOR,
                           lambda p=percent: self.use_percent(p))
                    for percent in (25, 50, 100)]
        for control in percents[1:]:
            control.Margin = Thickness(GAP, 0, 0, 0)
        percent_row = row(*percents)
        percent_row.Margin = under
        self.percent_row = percent_row
        stack.AddChild(percent_row)

        self.box = stack  # no background: the chart shows between the buttons
        self.box.Width = PANEL_WIDTH
        self.box.Height = BOX_HEIGHT

        # The handles ignore the mouse, so a press on them reaches the chart.
        parts = []
        self.grips = []
        self.handle_labels = []
        for side in ("sell", "buy"):
            grip = text_block(8, TextAlignment.Left)
            grip.Text = GRIP
            grip.Margin = Thickness(4, 2, 0, 0)
            label = text_block(half - 15, TextAlignment.Left)
            label.Margin = Thickness(3, 2, 0, 0)
            for text in (grip, label):
                text.VerticalAlignment = VerticalAlignment.Top
            self.grips.append(grip)
            self.handle_labels.append(label)
            inside = row(grip, label)
            inside.IsHitTestVisible = False
            part = Border()
            part.Child = inside
            part.Width = half
            part.Height = HANDLE_HEIGHT
            part.CornerRadius = CornerRadius(ROUND)
            part.IsHitTestVisible = False
            parts.append(part)
        self.handle_boxes = parts
        parts[1].Margin = Thickness(GAP, 0, 0, 0)
        self.handles = row(*parts)
        self.handles.IsHitTestVisible = False

        footer = StackPanel()
        self.size_ok = None
        self.sell_bar = block_color(half, 4, NEUTRAL_COLOR)
        self.buy_bar = block_color(half, 4, NEUTRAL_COLOR)
        self.buy_bar.Margin = Thickness(GAP, 0, 0, 0)
        bars = row(self.sell_bar, self.buy_bar)
        bars.Width = PANEL_WIDTH
        bars.HorizontalAlignment = HorizontalAlignment.Left
        self.bars = bars
        footer.AddChild(bars)
        footer.Width = MESSAGE_WIDTH
        # Only problems are written here, in the chart's own text colour.
        self.message = text_block(MESSAGE_WIDTH, TextAlignment.Left,
                                  self.chart.ColorSettings.ForegroundColor)
        self.message.TextWrapping = TextWrapping.NoWrap
        self.message.Margin = Thickness(0, GAP, 0, 0)
        footer.AddChild(self.message)
        footer.IsHitTestVisible = False
        self.footer = footer

        for control, y in self.trader_parts():
            self.place(control, self.left, y)

    def trader_parts(self):
        below_box = PANEL_Y + BOX_HEIGHT
        footer = below_box + HANDLE_HEIGHT + GAP if self.open \
            else PANEL_Y + TOP_HEIGHT + GAP
        return ((self.box, PANEL_Y), (self.handles, below_box),
                (self.footer, footer))

    def place(self, control, x, y):
        control.HorizontalAlignment = HorizontalAlignment.Left
        control.VerticalAlignment = VerticalAlignment.Top
        control.Margin = Thickness(x, y, 0, 0)
        self.chart.AddControl(control)

    def recentre(self):
        left = panel_left(self.chart.Width)
        if left != self.left:
            self.left = left
            for control, y in self.trader_parts():
                control.Margin = Thickness(self.left, y, 0, 0)
            for shape, (x, y) in self.shadows + self.shapes:
                shape.Margin = Thickness(left + x, y, 0, 0)

    # ---- collapsed to Sell and Buy until the pointer is on them ----

    def set_open(self, show):
        if show == self.open:
            return
        self.open = show
        for part in (self.size_row, self.percent_row, self.handles, self.bars):
            part.IsVisible = show
        self.box.Height = BOX_HEIGHT if show else TOP_HEIGHT
        for shadow, at in self.shadows:
            shadow.IsVisible = show != (shadow in self.closed_shadows)
        for image, at in self.shapes:
            image.IsVisible = show
        for tile, buy in ((self.sell, False), (self.buy, True)):
            # while closed the tiles let the pointer through to the chart
            tile.IsHitTestVisible = show
            if not show:
                tile.CornerRadius = CornerRadius(ROUND)
            else:
                tile.CornerRadius = corners(ROUND, ROUND, 0 if buy else ROUND,
                                            ROUND if buy else 0)
            if self.shapes:
                tile.BackgroundColor = Color.Transparent if show \
                    else self.side_color(buy)
        self.message.Margin = Thickness(0, GAP if show else 0, 0, 0)
        for control, y in self.trader_parts():
            control.Margin = Thickness(self.left, y, 0, 0)

    def hover(self, args):
        """Open at once; collapse only after the pointer has stayed away."""
        if hover_area(args.MouseX, args.MouseY, self.left, self.open):
            self.closing = 0
            self.set_open(True)
        elif self.open and not self.closing:
            self.closing = self.close_ticks
            if not self.closing:
                self.set_open(False)

    def tick_close(self):
        if self.closing:
            self.closing -= 1
            if not self.closing and not self.drag_side:
                self.set_open(False)

    def on_mouse_leave(self, args):
        try:
            if not self.drag_side:
                self.hover(args)
        except Exception as error:
            log("Error", "ERROR mouse leave: %s" % error)

    # ---- live values ----

    in_zone = None  # the guard's zone while this symbol is off limits

    def locked(self):
        """No orders: the account is locked or this symbol is in a zone."""
        return self.guard is not None and (self.guard.locked
                                           or self.in_zone is not None)

    def show_status(self):
        word, why = self.guard.status() if self.guard else ("INACTIVE", ())
        self.status.Text = word
        self.status.ForegroundColor = {
            "ACTIVE": ACTIVE_COLOR, "LOCKED": Color.Red,
            "NO DATA": Color.Red}.get(word, MUTED_COLOR)
        for index, (line, name, value) in enumerate(self.lock_rows):
            line.IsVisible = index < len(why)
            if index < len(why):
                name.Text, value.Text = why[index]
        goals = self.guard.goals if self.guard else ()
        for index, (line, name, value) in enumerate(self.goal_rows):
            line.IsVisible = index < len(goals)
            if index < len(goals):
                _, name.Text, made, goal = goals[index]
                value.Text = used_of_limit(made, goal)
        # there is no profit target on a funded account
        self.target_row.IsVisible = (self.guard is None
                                     or self.guard.phase == "Challenge")

    def update(self):
        self.show_status()
        if self.chart.SymbolName != self.symbol_name:
            self.load_symbol()
        self.recentre()
        self.show_zone()
        self.check_size()
        text = handle_text(self.valid_lots(), self.size_box.Text,
                           self.lot_limits()[0])
        for label in self.handle_labels:
            label.Text = text
            label.FontSize = handle_font_size(text)
        digits = self.symbol.Digits
        for (big, small), price in ((self.sell_price, self.symbol.Bid),
                                    (self.buy_price, self.symbol.Ask)):
            big.Text, small.Text = split_price(price, digits, self.symbol.PipSize)
        for key, text in self.account.lines.items():
            self.values[key].Text = text
        self.values["bar"].Text = self.bar_close()
        self.update_sentiment()

    def load_symbol(self):
        self.symbol_name = self.chart.SymbolName
        self.symbol = api.Symbols.GetSymbol(self.symbol_name)
        self.reload_size()

    def full_size(self):
        """The 100% size picked for this instrument, or the starting 0.1."""
        step, minimum = self.lot_limits()
        maximum = self.symbol.VolumeInUnitsMax / float(self.symbol.LotSize)
        return self.sizes.get(self.symbol_name) or default_size(step, minimum, maximum)

    def reload_size(self):
        self.size_box.Text = lots_text(self.full_size())
        self.say("")

    def lot_limits(self):
        lot = float(self.symbol.LotSize)
        return (self.symbol.VolumeInUnitsStep / lot,
                self.symbol.VolumeInUnitsMin / lot)

    def bar_close(self):
        frame = str(self.chart.TimeFrame)
        if any(word in frame for word in ("Tick", "Renko", "Range")):
            return "-"
        times = self.chart.Bars.OpenTimes
        count = times.Count
        if count < 2:
            return "-"
        last = [times[i] for i in range(max(0, count - 20), count)]
        seconds = [t.Ticks / 10000000 for t in last]
        period = bar_period(seconds)
        if period is None:
            return "-"
        return format_countdown(seconds[-1] + period
                                - api.Server.Time.Ticks / 10000000)

    def update_sentiment(self):
        buy = sell = 0.0
        try:
            sentiment = self.symbol.Sentiment
            buy = float(sentiment.BuyPercentage)
            sell = float(sentiment.SellPercentage)
        except Exception as error:
            self.note_sentiment("not readable: %s" % error)
        widths = sentiment_widths(buy, sell, PANEL_WIDTH - GAP)
        self.sell_bar.IsVisible = self.buy_bar.IsVisible = widths is not None
        if widths is None:
            self.note_sentiment("no data (buy %s, sell %s)" % (buy, sell))
        else:
            self.sell_bar.Width, self.buy_bar.Width = widths

    def note_sentiment(self, text):
        """Log a sentiment problem once per instrument."""
        if self.symbol_name not in self.sentiment_noted:
            self.sentiment_noted.add(self.symbol_name)
            log("Debug", "Sentiment %s: %s" % (self.symbol_name, text))

    # ---- colours, all from the chart's own Colour options ----

    def side_color(self, buy):
        """We buy at the ask and sell at the bid."""
        colors = self.chart.ColorSettings
        return colors.AskPriceLineColor if buy else colors.BidPriceLineColor

    def order_color(self, side):
        colors = self.chart.ColorSettings
        return colors.BuyColor if side == "buy" else colors.SellColor

    def apply_colors(self):
        sides = ((self.sell, self.sell_leg, self.sell_bar, False),
                 (self.buy, self.buy_leg, self.buy_bar, True))
        for tile, leg, bar, buy in sides:
            color = self.side_color(buy)
            bar.BackgroundColor = color
            if not self.shapes:
                tile.BackgroundColor = color
                leg.BackgroundColor = color
            elif not self.open:
                tile.BackgroundColor = color
        half = (PANEL_WIDTH - GAP) // 2
        for (image, at), buy in zip(self.shapes, (False, True)):
            image.Source = SvgIcon(l_shape_svg(
                half, TOP_HEIGHT, LEG_WIDTH, TOP_HEIGHT + LEG_HEIGHT, ROUND,
                hex_color(self.side_color(buy)), buy))
        for part, side in zip(self.handle_boxes, ("sell", "buy")):
            part.BackgroundColor = self.order_color(side)
        text = self.chart.ColorSettings.ForegroundColor
        lines = [block for line in self.lock_rows for block in line[1:]]
        for block in self.names + [self.status_name] + lines + [
                self.values[k] for k in ("daily", "max", "target")]:
            block.ForegroundColor = text
        self.message.ForegroundColor = text

    def on_colors_changed(self, args):
        self.load_colors("changed")

    def load_colors(self, when):
        """Apply the chart's colours and write down what was read."""
        try:
            self.apply_colors()
            found = (self.side_color(True), self.side_color(False),
                     self.order_color("buy"), self.order_color("sell"))
            log("Debug", "Colours %s (%s): ask %s bid %s buy %s sell %s shapes %d" % (
                (self.chart.SymbolName, when)
                + tuple(hex_color(c) for c in found) + (len(self.shapes),)))
        except Exception as error:
            log("Error", "ERROR chart colours: %s" % error)

    # ---- size ----

    def valid_lots(self):
        """The size in the box, or None if it cannot be traded."""
        step, minimum = self.lot_limits()
        maximum = self.symbol.VolumeInUnitsMax / float(self.symbol.LotSize)
        return parse_lots(self.size_box.Text, step, minimum, maximum)

    def check_size(self):
        """Like cTrader: a bad size turns the field red and stops trading."""
        if self.symbol is None or not self.built:
            return
        valid = self.valid_lots() is not None
        state = (valid, self.locked())
        if state == self.size_ok:
            return
        self.size_ok = state
        self.size_field.BackgroundColor = FIELD_COLOR if valid else INVALID_COLOR
        ok = valid and not self.locked()
        for control in (self.sell, self.buy, self.sell_leg, self.buy_leg):
            control.IsEnabled = ok
            control.Opacity = 1 if ok else 0.4
        self.handles.Opacity = 1 if ok else 0.4
        for image, at in self.shapes:
            image.Opacity = 1 if ok else 0.4

    def typed_lots(self):
        if self.locked():
            self.say("LOCKED: order not sent" if self.guard.locked
                     else "NO TRADE ZONE: order not sent")
            return None
        lots = self.valid_lots()
        if lots is None:
            self.say("size not valid")
        return lots

    def nudge(self, direction):
        step, minimum = self.lot_limits()
        self.set_size(nudged(self.size_box.Text, direction, step, minimum))

    def set_size(self, lots):
        self.size_box.Text = lots_text(lots)
        self.check_size()
        self.say("")

    def use_percent(self, percent):
        step, minimum = self.lot_limits()
        lots = size_for(self.full_size(), percent, step, minimum)
        if not lots:
            return self.say("%d%% is below min %g" % (percent, minimum))
        self.set_size(lots)

    # ---- orders (only ever from the user's click or drop) ----

    def volume(self, lots):
        # Lots are already on the lot step; this only removes float noise.
        # (Symbol.NormalizeVolumeInUnits cannot be called from the plugin.)
        step = self.symbol.VolumeInUnitsStep
        units = self.symbol.QuantityToVolumeInUnits(lots)
        return round(round(units / step) * step, 8)

    def guarded_order(self, send):
        try:
            send()
        except Exception as error:
            self.say("FAILED, see plugin log")
            log("Error", "ERROR order: %s" % error)

    def market_order(self, side):
        lots = self.typed_lots()
        if lots is None:
            return
        trade_type = TradeType.Buy if side == "buy" else TradeType.Sell
        result = api.ExecuteMarketOrder(trade_type, self.symbol_name,
                                        self.volume(lots), ORDER_LABEL)
        self.report(result, "%s %g %s" % (side.upper(), lots, self.symbol_name))

    def pending_order(self, side, price):
        lots = self.typed_lots()
        if lots is None:
            return
        price = round(price, self.symbol.Digits)
        kind = pending_kind(side, price, self.symbol.Bid, self.symbol.Ask)
        trade_type = TradeType.Buy if side == "buy" else TradeType.Sell
        place = api.PlaceStopOrder if kind == "stop" else api.PlaceLimitOrder
        result = place(trade_type, self.symbol_name, self.volume(lots),
                       price, ORDER_LABEL)
        self.report(result, "%s %s %g @ %.*f" % (
            side.upper(), kind.upper(), lots, self.symbol.Digits, price))

    def report(self, result, what):
        # A success needs no text: cTrader shows the order on the chart.
        self.say("" if result.IsSuccessful else "REJECTED: %s" % result.Error)
        log("Info" if result.IsSuccessful else "Error", "%s -> %s" % (what, "ok" if result.IsSuccessful else result.Error))

    def say(self, text):
        self.message.Text = " ".join(str(text).split())  # always one line

    # ---- drag a handle onto the chart ----

    def on_mouse_down(self, args):
        try:
            if self.drag_side:  # a release that was never reported
                self.end_drag()
            side = handle_at(args.MouseX, args.MouseY, self.left)
            if side and self.open and not self.locked() and self.valid_lots() is not None:
                self.drag_side = side
                self.drag_price = None
                self.closing = 0
                self.scrolling_before = self.chart.IsScrollingEnabled
                self.chart.IsScrollingEnabled = False
        except Exception as error:
            log("Error", "ERROR mouse down: %s" % error)

    def on_mouse_move(self, args):
        if not self.drag_side:
            try:
                self.hover(args)
            except Exception as error:
                log("Error", "ERROR hover: %s" % error)
            return
        try:
            if over_panel(args.MouseX, args.MouseY, self.left):
                self.drag_price = None
                self.clear_line()
                return
            self.drag_price = args.YValue
            kind = pending_kind(self.drag_side, self.drag_price,
                                self.symbol.Bid, self.symbol.Ask)
            color = self.order_color(self.drag_side)
            self.chart.DrawHorizontalLine("ftmo drag", self.drag_price, color)
            self.chart.DrawStaticText(
                "ftmo drag text", "\n\n%s %s %s @ %.*f" % (
                    self.drag_side.upper(), kind.upper(), self.size_box.Text,
                    self.symbol.Digits, self.drag_price),
                VerticalAlignment.Top, HorizontalAlignment.Right, color)
        except Exception as error:
            log("Error", "ERROR mouse move: %s" % error)

    def on_mouse_up(self, args):
        if not self.drag_side:
            return
        side = self.drag_side
        try:
            self.end_drag()
            self.hover(args)
            if self.drag_price is None or over_panel(args.MouseX, args.MouseY, self.left):
                return
            price = args.YValue
            self.guarded_order(lambda: self.pending_order(side, price))
        except Exception as error:
            log("Error", "ERROR mouse up: %s" % error)

    def end_drag(self):
        self.drag_side = None
        self.chart.IsScrollingEnabled = self.scrolling_before
        self.clear_line()

    def clear_line(self):
        self.chart.RemoveObject("ftmo drag")
        self.chart.RemoveObject("ftmo drag text")

    def remove(self):
        self.chart.ColorsChanged -= self.on_colors_changed
        self.chart.MouseLeave -= self.on_mouse_leave
        self.chart.MouseDown -= self.on_mouse_down
        self.chart.MouseMove -= self.on_mouse_move
        self.chart.MouseUp -= self.on_mouse_up
        self.chart.Drag -= self.on_mouse_move
        self.chart.DragEnd -= self.on_mouse_up
        self.clear_line()
        self.chart.RemoveObject("ftmo zone")
        for control in [self.zone_top, self.zone_bottom, self.numbers, self.bar_line, self.box, self.handles,
                        self.footer] + [shape for shape, at
                                       in self.shadows + self.shapes]:
            self.chart.RemoveControl(control)


class FTMOGuardian():
    def on_start(self):
        self.panels = {}
        self.account = AccountNumbers()
        self.sizes = Sizes()
        self.settings = None
        self.guard = None
        self.ticks = 0
        self.errors = set()
        self.box = parameter_values()
        set_log_level(self.box.get("LogLevel"))
        log("Info", "FTMO Guardian starting, build " + BUILD)
        log("Debug", "Parameters read: " + parameters_line(self.box))
        self.close_delay = 500  # until the Parameters box says otherwise
        self.bar_close = True
        try:
            permission = api.Permissions.TradingPermission
            if not permission.IsAllowed and not permission.Request():
                log("Error", "Trading permission denied: buttons cannot send orders")
        except Exception as error:
            log("Error", "ERROR trading permission: %s" % error)
        self.guarded("guard", self.add_guard)
        self.guarded("config panel", self.add_settings)
        self.guarded("parameters", self.apply_parameters)
        api.Timer.Start(TimeSpan.FromMilliseconds(250))
        self.on_timer()
        log("Info", "FTMO Guardian on %d chart(s)" % len(self.panels))

    def add_settings(self):
        self.settings = SettingsBlock(self.sizes, self.chart_symbols,
                                      self.size_saved)

    def set_close_delay(self, ms):
        for panel in self.panels.values():
            panel.close_ticks = delay_ticks(ms)

    def add_guard(self):
        self.guard = Guard(self.account)

    def chart_symbols(self):
        return sorted({p.symbol_name for p in self.panels.values()})

    def show_bar_close(self, show):
        for panel in self.panels.values():
            panel.bar_line.IsVisible = show

    def size_saved(self, symbol_name):
        for panel in self.panels.values():
            if panel.symbol_name == symbol_name:
                panel.reload_size()

    def check_parameters(self):
        now = parameter_values()
        if now != self.box:
            self.box = now
            set_log_level(now.get("LogLevel"))
            log("Info", "Parameters changed: " + parameters_line(now))
        self.apply_parameters()

    def apply_parameters(self):
        """The Parameters box is in control of everything it holds."""
        if self.guard:
            self.guard.apply(self.box)
        delay = self.box.get("CloseDelayMs")
        if delay is not None and delay != self.close_delay:
            self.close_delay = int(delay)
            self.set_close_delay(self.close_delay)
        show = self.box.get("ShowBarClose")
        if show is not None and bool(show) != self.bar_close:
            self.bar_close = bool(show)
            self.show_bar_close(self.bar_close)

    def on_timer(self):
        if self.ticks % 4 == 0:
            self.guarded("numbers", self.account.refresh)
            self.guarded("parameters", self.check_parameters)
            self.guarded("charts", self.sync_charts)
            if self.settings:
                self.guarded("size values", self.settings.update_values)
        self.ticks += 1
        if self.guard:
            self.guarded("guard", self.guard.tick)
        for panel in list(self.panels.values()):
            self.guarded("closing", panel.tick_close)
            self.guarded("update " + str(panel.symbol_name), panel.update)

    def guarded(self, what, action):
        """Run one step; log each distinct failure once and carry on."""
        try:
            action()
        except Exception as error:
            message = "ERROR %s: %s" % (what, error)
            if message not in self.errors:
                self.errors.add(message)
                log("Error", message)

    def new_panel(self, chart):
        panel = ChartPanel(chart, self.account, self.sizes)
        panel.guard = self.guard
        panel.close_ticks = delay_ticks(self.close_delay)
        panel.update()
        panel.bar_line.IsVisible = self.bar_close
        return panel

    def sync_charts(self):
        """Add a panel to each new chart and drop those of closed charts."""
        open_charts = {}
        for frame in api.ChartManager:
            implementation = getattr(frame, "__implementation__", frame)
            if isinstance(implementation, ChartFrame):
                chart = implementation.Chart
                open_charts[str(chart.Id)] = chart
        for key in list(self.panels):
            if key not in open_charts:
                panel = self.panels.pop(key)
                self.guarded("closing a panel", panel.remove)
        for key, chart in open_charts.items():
            if key not in self.panels:
                self.guarded("adding a panel", lambda: self.panels.__setitem__(
                    key, self.new_panel(chart)))

        if self.settings:
            self.guarded("settings list", self.settings.refresh)

    def on_stop(self):
        api.Timer.Stop()
        for panel in self.panels.values():
            self.guarded("removing a panel", panel.remove)
        self.panels = {}
        log("Info", "FTMO Guardian stopped")

