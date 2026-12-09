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
