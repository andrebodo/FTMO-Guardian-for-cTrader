from datetime import datetime, timedelta

import pytest

from news_logic import (News, affects, calendar_url, lead_minutes, may_close,
                        news_zone, parse_json, read_events, utc_time, closing_news)

T = datetime(2026, 12, 9, 19)
EVENT = News(T, "Federal Funds Rate", "USD + US Indices + XAUUSD + DXY")
S = timedelta(seconds=1)
M = timedelta(minutes=1)

BODY = ('{"view":{"displayActualValue":false},"items":['
        '{"title":"Federal Funds Rate","impact":"high","instrument":'
        '"USD + US Indices + XAUUSD + DXY","restriction":true,'
        '"date":"2026-12-09T20:00:00+01:00","actual":null,"forecast":"4.25 %"},'
        '{"title":"Quiet \\"one\\" \\u00e9","instrument":"EUR","restriction":false,'
        '"date":"2026-12-09T10:00:00+01:00","n":-1.5e3,"x":[1,2,{}]}]}')


def test_json_is_read_without_the_standard_library():
    data = parse_json(BODY)
    assert data["view"] == {"displayActualValue": False}
    second = data["items"][1]
    assert second["title"] == 'Quiet "one" é'
    assert second["n"] == -1500 and second["x"] == [1, 2, {}]


@pytest.mark.parametrize("bad", ["", "<html>", '{"items":[', '{"a":1} x'])
def test_a_broken_reply_is_refused(bad):
    with pytest.raises(ValueError):
        parse_json(bad)


def test_only_restricted_events_with_their_time_in_utc():
    assert read_events(BODY) == [EVENT]


def test_a_reply_without_items_is_refused():
    with pytest.raises(ValueError):
        read_events('{"error":"nope"}')


@pytest.mark.parametrize("text, utc", [
    ("2026-12-09T20:00:00+01:00", datetime(2026, 12, 9, 19)),
    ("2026-07-09T00:30:00+02:00", datetime(2026, 7, 8, 22, 30)),
    ("2026-12-09T20:00:00Z", datetime(2026, 12, 9, 20)),
    ("2026-12-09T08:00:00-05:00", datetime(2026, 12, 9, 13))])
def test_event_times(text, utc):
    assert utc_time(text) == utc


def test_the_url_asks_from_yesterday_to_a_week_ahead():
    url = calendar_url(datetime(2026, 12, 8, 23, 30))
    assert "dateFrom=2026-12-07T00:00:00%2B01:00" in url
    assert "dateTo=2026-12-16T23:59:59%2B01:00" in url


@pytest.mark.parametrize("symbol", [
    "EURUSD", "USDJPY", "XAUUSD", "US30.cash", "US100.cash", "US500.cash",
    "US2000.cash", "DXY.cash"])
def test_symbols_a_usd_release_restricts(symbol):
    assert affects(EVENT.instrument, symbol)
    assert affects("USD", symbol)


@pytest.mark.parametrize("symbol", [
    "EURGBP", "GER40.cash", "UK100.cash", "BTCUSD", "XAGUSD", "USOIL.cash"])
def test_symbols_it_does_not(symbol):
    assert not affects(EVENT.instrument, symbol)


def test_other_currencies_restrict_their_forex_pairs_only():
    assert affects("EUR", "EURUSD") and affects("EUR", "EURJPY")
    assert not affects("EUR", "GER40.cash") and not affects("EUR", "GBPUSD")


def test_crude_oil_inventories():
    assert affects("Crude Oil", "USOIL.cash") and affects("Crude Oil", "UKOIL.cash")
    assert not affects("Crude Oil", "EURUSD")


def test_lead_time_is_never_under_two_and_a_half_minutes():
    assert [lead_minutes(v) for v in (1, 2.5, 5, "x", None)] == [2.5, 2.5, 5, 5, 5]


def test_closing_happens_before_the_window_never_inside_it():
    for when, closing in ((T - 5 * M - S, None), (T - 5 * M, EVENT),
                          (T - 131 * S, EVENT), (T - 130 * S, None),
                          (T, None), (T + 3 * M, None)):
        assert closing_news([EVENT], when, 5) == closing, when


def test_affected_symbols_may_not_be_closed_inside_the_window():
    for when, allowed in ((T - 131 * S, True), (T - 130 * S, False), (T, False),
                          (T + 2 * M, False), (T + 2 * M + S, True)):
        assert may_close([EVENT], "EURUSD", when) is allowed, when
    assert may_close([EVENT], "GER40.cash", T) is True


def test_zone_of_an_affected_symbol_runs_to_two_minutes_after():
    for when, zoned in ((T - 5 * M - S, False), (T - 5 * M, True), (T, True),
                        (T + 2 * M, True), (T + 2 * M + S, False)):
        assert bool(news_zone([EVENT], "EURUSD", when, 5, True)) is zoned, when
    assert news_zone([EVENT], "EURUSD", T, 5, True) == (T - 5 * M, T + 2 * M, EVENT)


def test_zone_is_shown_at_least_five_minutes_ahead():
    assert news_zone([EVENT], "EURUSD", T - 5 * M, 3, True)
    assert news_zone([EVENT], "EURUSD", T - 6 * M, 8, True)


def test_close_all_zones_every_symbol_until_the_window():
    assert news_zone([EVENT], "GER40.cash", T - 4 * M, 5, True)
    assert not news_zone([EVENT], "GER40.cash", T - M, 5, True)
    assert not news_zone([EVENT], "GER40.cash", T - 4 * M, 5, False)
