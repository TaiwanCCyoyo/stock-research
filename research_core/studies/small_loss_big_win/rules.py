"""The rule of `tasks/20261231-small-loss-big-win`: what a stock shows at the end of each bar, and what one purchase makes.

`read_bars` works on one stock and reads nothing after the bar it describes. `play` buys and sells one signal and is the
only place that reads later prices. Fills and costs are those of `research_core.kit.trades`.

A result counts in planned losses. The shares are (the loss planned for) / (the signal's close - the pullback low), so
one planned loss buys 1 / (close - low) shares and puts `open * (1 + slippage) * (1 + fee) / (close - low)` in; the fund
gets the same money on the same days.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core.kit import market
from research_core.kit.bars import DOWN, OUTSIDE, UP, step_kind
from research_core.kit.market import Bools, Floats, Prices
from research_core.kit.trades import ENTRY_WAIT, EXIT_WAIT, FEE, FUND_TAX, SLIPPAGE, growth

FLOOR = 30_000.0  # thousand TWD a day, average of the 20 sessions before
MIN_RISK = 0.05  # of the close
TREND, NOISE = 20, 14  # bars
HOLD = 52  # weeks: how long P4 holds, and how far before the cutoff the last signal is

# What happened to a signal. The first three have no purchase, the last three have a result.
CANCELLED, NO_BUY, JUMPED = "cancelled", "no_buy", "jump"
SOLD, HELD, GONE = "sold", "still_held", "stopped_trading"
FATES = (CANCELLED, NO_BUY, JUMPED, SOLD, HELD, GONE)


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


def week_ends(days: pd.DatetimeIndex) -> Bools:
    """Last session of each calendar week, also of a short one. The last week of `days` may not be over, so it has none."""
    weeks = np.asarray(days.isocalendar()["year"] * 100 + days.isocalendar()["week"], dtype=np.int64)
    return np.append(weeks[1:] != weeks[:-1], False)


def read_bars(code: str, reference: pd.DataFrame, factor: Floats, shares: Mapping[int, int], days: pd.DatetimeIndex) -> Stock:
    """`factor`: the split and capital-reduction factor of each session. `shares`: year -> shares issued on its last session."""
    prices = market.prices(reference)
    lots, raw = (reference[name].to_numpy(dtype=np.float64, na_value=np.nan) for name in ("VolumeLots", "RawClose"))
    value = pd.Series(np.where(np.isfinite(raw) & (raw > 0) & (lots >= 0), raw * lots, np.nan))
    before = _mean(value, 20).shift(1).to_numpy(dtype=np.float64)
    with np.errstate(invalid="ignore"):
        liquid = market.eligible(reference) & (before >= FLOOR)
        turnover = before * 1000 / market_value(raw, factor, shares, days)
        volume = np.where(np.isfinite(raw), np.where(lots >= 0, lots / factor, np.nan), 0.0)  # in shares of the last day: a split is not a busy week
    # A session without a quote traded nothing; a quote without a known volume or factor leaves its week, and every average over it, unknown.
    ends = {WEEKLY.name: week_ends(days), DAILY.name: np.ones(len(days), dtype=np.bool_)}
    bars, below = {}, {}
    for speed in (WEEKLY, DAILY):
        bars[speed.name], below[speed.name] = _bars(prices, volume, ends[speed.name], speed, liquid, turnover)
    return Stock(code, prices, below, bars)


def market_value(raw: Floats, factor: Floats, shares: Mapping[int, int], days: pd.DatetimeIndex) -> Floats:
    """TWD: the close times the shares of the last finished year's end, restated for splits and reductions since then."""
    years = market.years(days)
    out = np.full(len(days), np.nan)
    for year, count in shares.items():
        known = np.flatnonzero(years == year)
        if len(known):
            now = years == year + 1
            out[now] = raw[now] * count * factor[now] / factor[known[-1]]
    return out


def _bars(prices: Prices, volume: Floats, ends: Bools, speed: Speed, liquid: Bools, turnover: Floats) -> tuple[Bars, Bools]:
    """Periods without a usable day are left out, as on a chart; a change of price level starts the chart anew."""
    count = len(ends)
    period = np.concatenate([[0], np.cumsum(ends)[:-1]])
    level = np.cumsum(prices.jumps)
    whole = period < (period[-1] if not ends[-1] else count)  # the unfinished last period is no bar
    last_level = pd.Series(level).groupby(period).transform("last").to_numpy()
    same = whole & (level == last_level)
    use = np.flatnonzero(prices.valid & same)
    table: Any = pd.DataFrame({
        "period": period[use], "level": level[use], "high": prices.high[use], "low": prices.low[use], "close": prices.close[use]
    }).groupby("period").agg({"level": "last", "high": "max", "low": "min", "close": "last"})  # fmt: skip
    table["volume"] = np.bincount(period[same], weights=volume[same], minlength=int(period[-1]) + 1)[table.index.to_numpy()]
    parts = [_study(part, speed) for _, part in table.groupby("level", sort=True)]
    found = pd.concat(parts) if parts else _study(table, speed)
    end = np.flatnonzero(ends)[found.index.to_numpy(dtype=np.int64)]
    at = prices.valid[end]  # a stock without a price on the last session is not judged that week, neither to buy nor to sell
    found, end = found.loc[at], end[at]
    below = np.zeros(count, dtype=np.bool_)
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
    close, before = bars["close"], bars["close"].shift(1)
    average = _mean(close, TREND)
    span = bars["high"].where(bars["high"] >= before, before) - bars["low"].where(bars["low"] <= before, before)  # gaps included; NaN on the first bar
    with np.errstate(divide="ignore", invalid="ignore"):
        quiet = np.sqrt(_mean(bars["volume"], speed.year) / _mean(bars["volume"], speed.month)).clip(1, 2)
    noise = speed.noise * _mean(span, NOISE) * quiet
    stop = pd.Series(pullback_lows(bars["high"].to_numpy(dtype=np.float64), bars["low"].to_numpy(dtype=np.float64)), index=bars.index)
    away = close - stop
    trend = (close > average) & (average > average.shift(1)) & noise.notna()
    event = trend & (away >= noise) & (away <= 2 * noise) & (away >= MIN_RISK * close)
    return pd.DataFrame({"close": close, "trend": trend, "event": event, "stop": stop.where(event), "noise": noise, "under": close < average})


def _mean(values: pd.Series, size: int) -> pd.Series:
    return cast(pd.Series, values.rolling(size).mean())


def pullback_lows(high: Floats, low: Floats) -> Floats:
    """The low of the shared three-bar bottom landmark, on the bar that confirms it; NaN elsewhere.

    As in `research_core.patterns.lei_v1.structure`: bars inside the kept one are skipped; a step down or outside, then a step up.
    """
    out = np.full(len(high), np.nan)
    kept, falling = 0, False
    for bar in range(1, len(high)):
        step = step_kind(high, low, kept, bar)
        if step is None:
            continue
        if step == UP and falling:
            out[bar] = low[kept]
        kept, falling = bar, step in (DOWN, OUTSIDE)
    return out


# --- one purchase -----------------------------------------------------------------------------------------------------


def play(stock: Stock, fund: Prices, t0: int, low: float, speed: Speed = WEEKLY, *, sell_after: int | None = None) -> dict[str, Any]:
    """One signal of session `t0` with its stop at `low`, bought and sold; amounts in planned losses, NaN where unknown.

    `gain`: its own net result; `ahead`: `gain` minus what the same money made in the fund; `points`: the same per 100 put in.
    `sell_after`: no stop and no average; the sale is decided at that session's close (P4).
    `free`: the first session whose close may give this stock a new signal.
    `still_held` and `stopped_trading` are priced at the last usable close, the fund on that same day.
    """
    prices, last = stock.prices, len(stock.prices.close) - 1
    planned = float(prices.close[t0]) - low
    row: dict[str, Any] = {"t0": t0, "entry": -1, "exit": -1, "gain": math.nan, "ahead": math.nan, "points": math.nan, "room": math.nan, "zero": math.nan}
    entry, fate = _buy(prices, t0, low)
    if fate is not None:
        return row | {"fate": fate, "free": entry}
    out = prices.close < low if sell_after is None else np.zeros(last + 1, dtype=np.bool_)  # NaN is not below
    out = out | stock.below[speed.name] if sell_after is None else out
    if sell_after is not None:
        out[sell_after] = True
    decided = _first(out, entry, last)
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
        "room": 1 - low / bought, "zero": -money * beside if fate == GONE else money * (net - beside),
    }  # fmt: skip


def _buy(prices: Prices, t0: int, low: float) -> tuple[int, str | None]:
    """The session bought at its open, or the session the waiting ended and why."""
    for day in range(t0 + 1, t0 + ENTRY_WAIT + 1):
        if prices.jumps[day]:
            return day, JUMPED
        if prices.tradable[day]:
            return (day, CANCELLED) if prices.open[day] < low else (day, None)
        if prices.close[day] < low:
            return day, CANCELLED
    return t0 + ENTRY_WAIT, NO_BUY


def _first(mask: Bools, start: int, stop: int) -> int | None:
    found = np.flatnonzero(mask[start : stop + 1]) if start <= stop else np.empty(0, dtype=np.int64)
    return start + int(found[0]) if len(found) else None
