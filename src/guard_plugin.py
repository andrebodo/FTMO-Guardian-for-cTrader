"""The Guard: locks the account out before an FTMO loss limit is reached.

It only ever closes positions and cancels pending orders. It never opens one.
"""

from _datetime import timedelta

from ftmo_rules import trading_day
from break_logic import countdown, day_number, in_zone, next_break, open_periods
from news_logic import WINDOW, calendar_url, closing_news, lead_minutes, may_close, news_zone, read_events
from guard_logic import BUFFER_UNITS, DEFAULT_BUFFER_PCT, DEFAULT_CAP_PCT, DEFAULT_MARGIN_PCT, DEFAULT_WARN_PCT, LOCK_LINES, LOCK_TEXT, PHASES, buffer_amount, cap_level, consistency_pending, lock_after, parse_buffer, parse_cap, parse_margin, parse_warning, retry_ticks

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
