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
