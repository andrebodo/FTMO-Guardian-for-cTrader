# FTMO Guardian for cTrader

> **Beta. Not finished.** Try it on a demo account before trusting it with a real one.
>
> Not yet proven on the platform: the profit target, the daily profit cap, the funded target above the highest balance, market holidays, and behaviour during a real news release. Found a problem? Open an issue.

A cTrader plugin, written in Python, that gives you a compact trading panel on the chart and watches the FTMO 1-Step rules for you. When a rule says stop, it closes trades, cancels pending orders and locks.

It never opens a trade on its own. Orders come only from your click or drop on the panel.

![Chart with the trading panel open and the Guard active](images/panel.png)

## Trading panel

<img src="images/panel-closeup.png" alt="The open trading panel: Sell and Buy, size, percent buttons and drag handles" width="286">

- Sell and Buy with live prices, in your chart's own colours. The panel shrinks to just those two when the pointer leaves it.
- Lot size box with minus and plus, and 25% / 50% / 100% of your saved size for the symbol.
- Drag a handle onto the chart to place a pending order. Where you drop it decides stop or limit.
- Side panel: pick a watchlist and save a size per symbol, with the value of each size shown. Type one value and "Apply to all" sets every symbol to the closest lot.
- Bar close countdown.

<img src="images/sidepanel.png" alt="Side panel with a watchlist, position sizes and their values" width="300">

## Rule guard

Choose **OneStepChallenge** or **OneStepFunded** in the Parameters box. Starting capital is read from the account.

| Rule | Challenge | Funded | What happens |
|---|---|---|---|
| Daily loss: 3% from the 00:00 CE(S)T balance | yes | yes | Close all, lock until 00:00 CE(S)T |
| Max loss: 10% below the highest 00:00 CE(S)T balance, never counted from less than starting capital | yes | yes | Close all, lock |
| Profit target 10%, raised so that the best day is at most half the profit | yes | no | Close all, lock (or allow trading again, your choice) |
| Daily profit cap (optional) | yes | no | Close all, lock for the day |
| Market break longer than 2 hours | no | yes | Close and cancel on that symbol beforehand |
| Restricted news (FTMO's calendar) | no | yes | Close before, or only block new orders; nothing is sent inside FTMO's 2 minute window unless you ask for it on a loss limit |
| Your own daily target (optional) | yes | yes | Popup, or close all and lock for the day |
| Your own target above the highest balance (optional) | no | yes | Popup, or close all and lock for the day |

Loss limits are acted on early, by a safety margin you set.

A chart that is in a no-trade zone shows **NO TRADE ZONE** in red, with shading on low timeframes. The numbers at the top left show how much of each limit is used.

A locked Guard cannot be switched off until the lock ends.

![Chart locked after a daily target, with a news no-trade zone](images/locked-news.png)

*Locked after a daily target, with a news release marked as a no-trade zone.*

## Install

1. In cTrader (Windows desktop), open **Algo** and create a new **Plugin**, language **Python**, named `FTMOGuardian`.
2. Replace the generated files with the ones in [`dist`](dist):
   - `FTMOGuardian_main.py`
   - `FTMOGuardian.cs`
   - `config.json`
3. Click **Build**.
4. Turn the plugin on.

## Set up

1. Open the plugin's **Parameters**.
2. Set **AccountType**.
3. Set **GuardOn** to Yes. It is **off** until you do.
4. Adjust the rest. Each setting has a tooltip.

Changing a setting restarts the plugin.

| | |
|---|---|
| <img src="images/parameters1.png" alt="Parameters: panel, account, loss protection" width="380"> | <img src="images/parameters2.png" alt="Parameters: profit target, daily cap, market break" width="380"> |
| <img src="images/parameters3.png" alt="Parameters: news and custom targets" width="380"> | <img src="images/parameters4.png" alt="Parameters: custom targets, notifications, logging" width="380"> |

## Know before you rely on it

- It works only while cTrader is running and connected on your computer. It is not a stop loss held by the broker.
- Closing at market can slip past a level.
- If FTMO's news calendar cannot be reached, you get a popup and there is no news protection.
- FTMO's rules can change. Check them yourself; you remain responsible for your account.
- Try it on a demo account first.

## For developers

The plugin is one file, built from `src`:

```
python build.py
```

```
python -m pytest
```
