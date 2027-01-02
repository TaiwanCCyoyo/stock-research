"""A list of stocks each month, equal money in each: what it made day by day after the costs of what was really traded.

Everything trades at a close. At each change of the list, money is spread evenly over the names: a kept name is topped up
or trimmed, and only that difference pays fees, tax and slippage (`kit.trades`). A name that closes 10% below its close at
the last change is sold at the next close, its money waits for the next change, and that change does not buy it back.
What cannot be bought leaves its money in cash; what cannot be sold is sold on the first day it can.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from research_core.kit.market import REL_TOL, Bools, Floats
from research_core.kit.trades import FEE, SLIPPAGE, TAX
from research_core.studies.revenue_momentum.rules import Ints, Stock

STOP = 0.10
TALLY = ("bought", "stopped", "could_not_buy", "could_not_sell", "no_longer_traded", "bought_at_limit_up")


@dataclass(frozen=True, eq=False)
class Market:
    """Stock by session, in the order of `codes`. `last`: each stock's last session with a price."""

    codes: tuple[str, ...]
    level: Floats
    tradable: Bools
    limit_up: Bools
    limit_down: Bools
    hidden: Bools
    last: Ints


def market_of(stocks: Sequence[Stock]) -> Market:
    valid = np.stack([stock.valid for stock in stocks])
    hidden = np.zeros(valid.shape, dtype=np.bool_)
    for place, stock in enumerate(stocks):
        hidden[place, list(stock.hidden)] = True
    last = np.where(valid.any(axis=1), valid.shape[1] - 1 - valid[:, ::-1].argmax(axis=1), -1).astype(np.int64)
    level, tradable, up, down = (np.stack([getattr(stock, name) for stock in stocks]) for name in ("level", "tradable", "limit_up", "limit_down"))
    return Market(tuple(stock.code for stock in stocks), level, tradable, up, down, hidden, last)


@dataclass(frozen=True)
class Rules:
    """`fill`: also trade what is locked all day or has no price. `at_limit`: a close at the limit does not trade against the crowd either."""

    stop: float | None = STOP
    slippage: float = SLIPPAGE
    fill: bool = False
    at_limit: bool = False


@dataclass(eq=False)
class Played:
    """`value`: what 1 is worth at each close from the first change to the last, before that day's change of the list. `months`: its steps."""

    value: Floats
    months: Floats
    names: list[int] = field(default_factory=list)
    traded: float = 0.0  # sold, as a share of the money there was
    cost: float = 0.0
    tally: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TALLY, 0))
    hidden: list[tuple[str, int]] = field(default_factory=list)  # held over a change of price level taken as none


def play(market: Market, trade: Ints, lists: Sequence[Sequence[int]], how: Rules = Rules()) -> Played:
    """`trade`: one more day than `lists`; the last one ends the last month and trades nothing."""
    buy_rate, sell_rate = (1 + how.slippage) * (1 + FEE), (1 - how.slippage) * (1 - FEE - TAX)
    size, start = len(market.codes), int(trade[0])
    worth, stopped, owed = np.zeros(size), np.zeros(size, dtype=np.bool_), np.zeros(size, dtype=np.bool_)  # `owed`: a sale that has not traded yet
    cash, out = 1.0, Played(np.ones(int(trade[-1]) - start + 1), np.zeros(len(lists)))
    for k, names in enumerate(lists):
        now, end = int(trade[k]), int(trade[k + 1])
        before = cash + float(worth.sum())
        wanted = np.zeros(size, dtype=np.bool_)
        wanted[list(names)] = True
        wanted &= ~stopped
        here = np.flatnonzero(wanted | (worth > 0))
        gone = market.last[here] < now
        may_buy, may_sell = (_may(market, here, now, now + 1, how, side)[:, 0] for side in ("buy", "sell"))
        may_buy, may_sell = may_buy & ~gone, may_sell | gone  # a stock that never trades again is sold at its last price
        wanted[here] &= ~owed[here] | may_sell  # still locked: the old sale stays, a new list does not call it back
        held, want = worth[here], wanted[here]
        aim = _spread(held, want, may_buy, may_sell, cash, buy_rate, sell_rate)
        up, down = np.maximum(aim - held, 0.0), np.maximum(held - aim, 0.0)
        cash += float(down.sum()) * sell_rate - float(up.sum()) * buy_rate
        out.traded += float(down.sum()) / before
        out.cost += float(up.sum() * (buy_rate - 1) + down.sum() * (1 - sell_rate)) / before
        out.names.append(int(want.sum()))
        new = want & (held == 0)
        out.tally["bought"] += int((new & (aim > 0)).sum())
        out.tally["bought_at_limit_up"] += int((new & (aim > 0) & market.limit_up[here, now]).sum())
        out.tally["could_not_buy"] += int((new & ~may_buy).sum())
        out.tally["could_not_sell"] += int((~want & ~may_sell).sum())
        out.tally["no_longer_traded"] += int((gone & (held > 0)).sum())
        worth[here], stopped[:], owed[:] = aim, False, False

        here = here[aim > 0]
        path = market.level[here, now : end + 1] / market.level[here, now][:, None]
        out.hidden += [(market.codes[here[row]], now + 1 + int(day)) for row, day in np.argwhere(market.hidden[here, now + 1 : end + 1])]
        may = _may(market, here, now, end, how, "sell")
        banked = np.zeros(end - now + 1)
        for row, place in enumerate(here):
            due = 1 if not wanted[place] else None  # the first day after `now` it may be sold on
            if due is None and how.stop is not None:
                fell = np.flatnonzero(path[row, 1:-1] <= (1 - how.stop) * (1 + REL_TOL))
                if len(fell):
                    due, stopped[place] = int(fell[0]) + 2, True
                    out.tally["stopped"] += 1
            if due is None:
                continue
            if not may[row, due:].any():
                owed[place] = True
                continue
            day = due + int(may[row, due:].argmax())
            money = worth[place] * path[row, day]
            banked[day:] += money * sell_rate
            out.traded += money / before
            out.cost += money * (1 - sell_rate) / before
            path[row, day:] = 0.0
        out.value[now - start + 1 : end - start + 1] = (cash + banked + worth[here] @ path)[1:]
        worth[here] *= path[:, -1]
        cash += float(banked[-1])
        out.months[k] = out.value[end - start] / before - 1
    return out


def _may(market: Market, here: Any, first: int, stop: int, how: Rules, side: str) -> Bools:
    """Stock by day of `first`..`stop - 1`: would an order at the close trade?"""
    if how.fill:
        return np.ones((len(here), stop - first), dtype=np.bool_)
    crowd = market.limit_up if side == "buy" else market.limit_down
    return market.tradable[here, first:stop] & ~(how.at_limit & crowd[here, first:stop])


def _spread(held: Floats, want: Bools, may_buy: Bools, may_sell: Bools, cash: float, buy_rate: float, sell_rate: float) -> Floats:
    """Equal money in every wanted name, as much as the cash and the sales pay for. The share of a name that cannot be bought stays in cash."""

    def aims(each: float) -> Floats:
        goal = np.where(want, each, 0.0)
        return np.where(np.where(goal > held, may_buy, may_sell), goal, held)

    def fits(each: float) -> bool:
        aim = aims(each)
        left = cash + float(np.maximum(held - aim, 0.0).sum()) * sell_rate - float(np.maximum(aim - held, 0.0).sum()) * buy_rate
        unfilled = float(np.maximum(each - aim[want], 0.0).sum())
        return left >= unfilled * buy_rate

    low, high = 0.0, cash + float(held.sum())
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if fits(middle) else (low, middle)
    return aims(low)


def yearly(value: Floats, days: pd.DatetimeIndex) -> float:
    """Percent a year, compounded."""
    return 100 * (float(value[-1] / value[0]) ** (365.25 / (days[-1] - days[0]).days) - 1)


def deepest(value: Floats) -> float:
    """The largest fall from a high, in percent; negative."""
    return 100 * float((value / np.maximum.accumulate(value) - 1).min())
