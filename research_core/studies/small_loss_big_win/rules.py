"""The rule of `tasks/20261231-small-loss-big-win`: what a stock shows at the end of each bar, and what one purchase makes.

`read_bars` works on one stock and reads nothing after the bar it describes. `play` buys and sells one signal by
`research_core.kit.stops`, the only place that reads later prices, with the stop at the pullback low.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core.kit import market, stops, turnover
from research_core.kit.bars import into_bars, pullback_lows, spans, week_ends
from research_core.kit.market import Bools, Floats, Prices

FLOOR = 30_000.0  # thousand TWD a day, average of the 20 sessions before
MIN_RISK = 0.05  # of the close
TREND, NOISE = 20, 14  # bars
HOLD = 52  # weeks: how long P4 holds, and how far before the cutoff the last signal is


@dataclass(frozen=True)
class Speed:
    """`noise`: how many average bar ranges count as the usual wiggle. `year`, `month`: bars of volume compared for quiet times."""

    name: str
    noise: float
    year: int
    month: int


WEEKLY = Speed("weekly", 1.0, 52, 4)
DAILY = Speed("daily", 1.5, 260, 20)  # as in the draft's what_would_show.py


@dataclass(frozen=True)
class Bars:
    """One row per bar that ends on its period's last session; `day` is that session. Values are known at its close."""

    day: np.ndarray[Any, np.dtype[np.int64]]
    trend: Bools  # above a rising average
    event: Bools  # steps 2, 3 and 4 hold: trend, landmark confirmed by this very bar, distance to its low
    close: Floats
    low: Floats  # the pullback low, NaN without an event
    noise: Floats  # the usual wiggle, widened in quiet times, over the close
    liquid: Bools  # may be studied, and at least FLOOR a day
    turnover: Floats  # average traded value over market value; NaN where the shares issued are unknown


@dataclass(frozen=True)
class Stock:
    """What the comparison across stocks and the purchases need; one per stock, small enough to keep all of them."""

    code: str
    prices: Prices
    below: Mapping[str, Bools]  # speed -> sessions whose close ends a bar below the average
    bars: Mapping[str, Bars]


def read_bars(code: str, reference: pd.DataFrame, factor: Floats, shares: Mapping[int, int], days: pd.DatetimeIndex) -> Stock:
    """`factor`: the split and capital-reduction factor of each session. `shares`: year -> shares issued on its last session."""
    prices = market.prices(reference)
    traded = turnover.activity(reference, factor, shares, days)
    with np.errstate(invalid="ignore"):
        liquid = market.eligible(reference) & (traded.before >= FLOOR)
    ends = {WEEKLY.name: week_ends(days), DAILY.name: np.ones(len(days), dtype=np.bool_)}
    bars, below = {}, {}
    for speed in (WEEKLY, DAILY):
        bars[speed.name], below[speed.name] = _bars(prices, traded.shares, ends[speed.name], speed, liquid, traded.rate)
    return Stock(code, prices, below, bars)


def _bars(prices: Prices, volume: Floats, ends: Bools, speed: Speed, liquid: Bools, turnover: Floats) -> tuple[Bars, Bools]:
    """Periods without a usable day are left out, as on a chart; a change of price level starts the chart anew."""
    table = into_bars(prices, volume, ends)
    parts = [_study(part, speed) for _, part in table.groupby("level", sort=True)]
    found = pd.concat(parts) if parts else _study(table, speed)
    end = table["end"].to_numpy(dtype=np.int64)
    at = prices.valid[end]  # a stock without a price on the last session is not judged that week, neither to buy nor to sell
    found, end = found.loc[at], end[at]
    below = np.zeros(len(ends), dtype=np.bool_)
    below[end[found["under"].to_numpy(dtype=bool)]] = True
    return (
        Bars(
            day=end, trend=found["trend"].to_numpy(dtype=bool), event=found["event"].to_numpy(dtype=bool), close=found["close"].to_numpy(dtype=np.float64),
            low=found["stop"].to_numpy(dtype=np.float64), noise=found["noise"].to_numpy(dtype=np.float64) / found["close"].to_numpy(dtype=np.float64),
            liquid=liquid[end], turnover=turnover[end],
        ),
        below,
    )  # fmt: skip


def _study(bars: Any, speed: Speed) -> pd.DataFrame:
    """Steps 2 to 4 on consecutive bars of one price level."""
    close = bars["close"]
    average = _mean(close, TREND)
    with np.errstate(divide="ignore", invalid="ignore"):
        quiet = np.sqrt(_mean(bars["volume"], speed.year) / _mean(bars["volume"], speed.month)).clip(1, 2)
    noise = speed.noise * _mean(spans(bars), NOISE) * quiet
    stop = pd.Series(pullback_lows(bars["high"].to_numpy(dtype=np.float64), bars["low"].to_numpy(dtype=np.float64)), index=bars.index)
    away = close - stop
    trend = (close > average) & (average > average.shift(1)) & noise.notna()
    event = trend & (away >= noise) & (away <= 2 * noise) & (away >= MIN_RISK * close)
    return pd.DataFrame({"close": close, "trend": trend, "event": event, "stop": stop.where(event), "noise": noise, "under": close < average})


def _mean(values: pd.Series, size: int) -> pd.Series:
    return cast(pd.Series, values.rolling(size).mean())


def play(stock: Stock, fund: Prices, t0: int, low: float, speed: Speed = WEEKLY, *, sell_after: int | None = None) -> dict[str, Any]:
    """`kit.stops.play` with the stop at `low` and the sale at the average. `sell_after`: neither; sold after that session's close (P4)."""
    if sell_after is None:
        return stops.play(stock.prices, fund, t0, low, stock.below[speed.name])
    return stops.play(stock.prices, fund, t0, low, np.arange(len(stock.prices.close)) == sell_after, stopped=False)
