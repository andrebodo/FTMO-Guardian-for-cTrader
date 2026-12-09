"""Guard decisions. Pure Python, no cTrader imports."""

from ftmo_rules import DAILY_LOSS_PCT, PROFIT_TARGET_PCT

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
