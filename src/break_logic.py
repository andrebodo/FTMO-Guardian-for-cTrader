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
