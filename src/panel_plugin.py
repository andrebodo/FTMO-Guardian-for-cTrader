"""FTMO Guardian: the cTrader layer. One panel on every open chart.

Orders are sent only when the user clicks SELL or BUY, or drops a handle.
Local imports below are removed by build.py, which makes the single file.
"""

from ftmo_rules import ClosedTrade, OpenPosition, check_losses, day_reference, equity, highest_midnight_balance, history_is_complete, required_profit
from break_logic import countdown
from ftmo_rules import cet_offset
from panel_logic import lots_for_value, parse_value, list_text, hover_area, default_size, size_options, l_shape_svg, LEG_HEIGHT, LEG_WIDTH, SIZE_WIDTH, STEP_WIDTH, TOP_HEIGHT, element_rects, handle_font_size, handle_text, split_price, lots_text, nudged, sentiment_widths, BOX_HEIGHT, GAP, HANDLE_HEIGHT, PANEL_WIDTH, PANEL_Y, bar_period, format_countdown, handle_at, over_panel, panel_left, parse_lots, pending_kind, size_for, storage_key, used_of_limit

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
