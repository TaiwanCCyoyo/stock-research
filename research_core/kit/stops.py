"""One purchase with a stop, bought and sold, in planned losses: what 1 risked became, beside 0050 on the same days.

The shares are (the loss planned for) / (the signal's close - the stop), so one planned loss buys 1 / (close - stop) shares
and puts `open * (1 + slippage) * (1 + fee) / (close - stop)` in; the fund gets the same money on the same days. Fills and
costs are those of `research_core.kit.trades`. Moved here unchanged from the small-loss study (`small-loss-big-win.v1`),
which says itself when it leaves; only `cost` is new. This reads the prices after the signal.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from research_core.kit.market import Bools, Prices
from research_core.kit.trades import ENTRY_WAIT, EXIT_WAIT, FEE, FUND_TAX, SLIPPAGE, growth

# What happened to a signal. The first three have no purchase, the last three have a result.
CANCELLED, NO_BUY, JUMPED = "cancelled", "no_buy", "jump"
SOLD, HELD, GONE = "sold", "still_held", "stopped_trading"
FATES = (CANCELLED, NO_BUY, JUMPED, SOLD, HELD, GONE)
PRICED = (SOLD, HELD, GONE)


def play(prices: Prices, fund: Prices, t0: int, stop: float, leave: Bools, *, stopped: bool = True) -> dict[str, Any]:
    """One signal of session `t0`, bought at the next tradable open and sold at the one after a close below `stop` or a session of `leave`.

    `gain`: its own net result; `ahead`: `gain` minus what the same money made in the fund; `points`: the same per 100 put in;
    `cost`: what fees, tax and slippage took of `gain`; NaN where unknown.
    `stopped=False`: a close below `stop` does not sell. It still cancels a purchase that is waited for.
    `free`: the first session whose close may give this stock a new signal.
    `still_held` and `stopped_trading` are priced at the last usable close, the fund on that same day.
    """
    last, unknown = len(prices.close) - 1, dict.fromkeys(("gain", "ahead", "points", "cost", "room", "zero"), math.nan)
    planned = float(prices.close[t0]) - stop
    row: dict[str, Any] = {"t0": t0, "entry": -1, "exit": -1, **unknown}
    entry, fate = _buy(prices, t0, stop)
    if fate is not None:
        return row | {"fate": fate, "free": entry}
    decided = _first(leave | (prices.close < stop) if stopped else leave, entry, last)  # NaN is not below
    sale = None if decided is None else _first(prices.tradable, decided + 1, last)
    jump = _first(prices.jumps, entry + 1, last if sale is None else sale)
    if jump is not None:
        return row | {"fate": JUMPED, "entry": entry, "free": jump}
    if sale is None:
        end = int(np.flatnonzero(prices.valid)[-1])
        fate, sold, fund_sold = GONE if end < last - EXIT_WAIT else HELD, prices.close[end], fund.close[end]
    else:
        end, fate, sold, fund_sold = sale, SOLD, prices.open[sale], fund.open[sale]
    bought = float(prices.open[entry])
    money = bought * (1 + SLIPPAGE) * (1 + FEE) / planned
    net, beside = growth(bought, float(sold)), growth(float(fund.open[entry]), float(fund_sold), FUND_TAX)  # NaN where the fund has no price
    return row | {
        "fate": fate, "entry": entry, "exit": end, "free": end if sale is not None else last + 1,
        "gain": money * (net - 1), "ahead": money * (net - beside), "points": 100 * (net - beside),
        "cost": (float(sold) - bought) / planned - money * (net - 1), "room": 1 - stop / bought,
        "zero": -money * beside if fate == GONE else money * (net - beside),
    }  # fmt: skip


def _buy(prices: Prices, t0: int, stop: float) -> tuple[int, str | None]:
    """The session bought at its open, or the session the waiting ended and why."""
    for day in range(t0 + 1, t0 + ENTRY_WAIT + 1):
        if prices.jumps[day]:
            return day, JUMPED
        if prices.tradable[day]:
            return (day, CANCELLED) if prices.open[day] < stop else (day, None)
        if prices.close[day] < stop:
            return day, CANCELLED
    return t0 + ENTRY_WAIT, NO_BUY


def _first(mask: Bools, start: int, stop: int) -> int | None:
    found = np.flatnonzero(mask[start : stop + 1]) if start <= stop else np.empty(0, dtype=np.int64)
    return start + int(found[0]) if len(found) else None
