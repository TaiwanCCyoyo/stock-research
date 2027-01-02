"""Which stocks are on the list each month: the dates, the price and volume conditions of one stock, and the 40 strongest.

The deadline is the first session on or after the 10th; the close of the next session decides; the close after that trades.
Conditions follow the source's own program: raw closes, only splits and capital reductions taken out; averages need half
their days (its `average`), the five daily changes need all of theirs. Nothing after the deciding close is read for a list.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import NamedTuple, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.kit import market
from research_core.kit.market import Bools, Floats

FIRST, LAST = "2015-02", "2026-08"  # months bought
AVERAGES = (20, 60, 120)
LOTS, LOT_DAYS, STRONG_DAYS, SIZE = 500, 20, 5, 40
LIMITS = (("2015-06-01", 0.065), ("2100-01-01", 0.095))  # a close this far from the last one, before that day, is taken as the price limit (7%, then 10%)
Ints = NDArray[np.int64]


class Dates(NamedTuple):
    """Places on the calendar. One more `trade` than `decide`: the last month ends at the next change of the list."""

    months: pd.PeriodIndex
    decide: Ints
    trade: Ints


def dates(days: pd.DatetimeIndex) -> Dates:
    months = pd.period_range(FIRST, LAST, freq="M")
    tenths = pd.DatetimeIndex([f"{month}-10" for month in [*months, months[-1] + 1]])
    deadline = np.asarray(days.searchsorted(tenths), dtype=np.int64)
    if deadline[-1] + 2 >= len(days):
        raise ValueError("the calendar ends before the last month does")
    return Dates(months, deadline[:-1] + 1, deadline + 2)


class Stock(NamedTuple):
    """One stock. By session: `level`, its value with dividends, carried over days without a price; by month: what the deciding close shows.

    `level` takes an unexplained change of price level (`kit.market.Prices.jumps`) as no change; `hidden` says what was taken out.
    """

    code: str
    level: Floats
    valid: Bools
    tradable: Bools
    limit_up: Bools  # closed at the day's high, at the price limit: a buyer at the close may get nothing
    limit_down: Bools
    hidden: Mapping[int, float]
    trend: Bools
    liquid: Bools
    strength: Floats  # NaN where one of the last five changes is unknown
    turnover: Floats  # TWD a day over the last 20
    measurable: Bools  # the return can be followed from here, and no unexplained change sits inside the averages


def read(code: str, reference: pd.DataFrame, factors: Mapping[pd.Timestamp, float], days: pd.DatetimeIndex, when: Dates) -> Stock:
    """`reference`: the stock's `reference_factor_adjusted` rows on `days`. `factors`: day -> price factor of its splits and capital reductions."""
    prices = market.prices(reference)
    before = pd.Series(prices.close).ffill().shift(1).to_numpy(dtype=np.float64)
    with np.errstate(invalid="ignore"):
        change = np.where(prices.valid & np.isfinite(before), prices.close / before, 1.0)
        limit = np.select([days < pd.Timestamp(day) for day, _ in LIMITS], [size for _, size in LIMITS])
        up = prices.valid & (prices.close >= prices.high * (1 - market.REL_TOL)) & (change - 1 >= limit)
        down = prices.valid & (prices.close <= prices.low * (1 + market.REL_TOL)) & (change - 1 <= -limit)
    hidden = {int(day): float(change[day]) for day in np.flatnonzero(prices.jumps & (change != 1.0))}
    level: Floats = np.cumprod(np.where(prices.jumps, 1.0, change), dtype=np.float64)

    close = pd.Series(reference["RawClose"].to_numpy(dtype=np.float64, na_value=np.nan)).where(lambda values: values > 0)
    lots = pd.Series(reference["VolumeLots"].to_numpy(dtype=np.float64, na_value=np.nan))
    plain = close * unsplit(factors, days)
    trend = np.logical_and.reduce([(plain > _mean(plain, n)).to_numpy() for n in AVERAGES])
    strength = cast(pd.Series, (plain / plain.shift(1) - 1).rolling(STRONG_DAYS).mean()).to_numpy(dtype=np.float64)
    steady = cast(pd.Series, pd.Series(prices.jumps).rolling(max(AVERAGES), min_periods=1).sum()).eq(0).to_numpy()
    at = when.decide
    return Stock(
        code, level, prices.valid, prices.tradable, up, down, hidden,
        trend[at], (_mean(lots, LOT_DAYS) > LOTS).to_numpy()[at], strength[at], (1000 * _mean(close * lots, LOT_DAYS)).to_numpy()[at],
        (prices.valid & steady)[at],
    )  # fmt: skip


def unsplit(factors: Mapping[pd.Timestamp, float], days: pd.DatetimeIndex) -> Floats:
    """What a raw close is multiplied by, so that closes before and after a split or a capital reduction compare. Dividends stay in."""
    scale = np.ones(len(days))
    for day, factor in factors.items():
        scale[days < day] *= factor
    return scale


def _mean(values: pd.Series, n: int) -> pd.Series:
    """Over the last n sessions; unknown when more than half of them are."""
    return cast(pd.Series, values.rolling(n, min_periods=n // 2).mean())


def strongest(stocks: Sequence[Stock], month: int, passes: Bools | None) -> list[int]:
    """Places of the month's list, the strongest first; of equals the smaller code. `passes`: the revenue condition, or None to leave it out."""
    rows = [
        (-float(stock.strength[month]), stock.code, place)
        for place, stock in enumerate(stocks)
        if stock.trend[month] and stock.liquid[month] and stock.measurable[month] and np.isfinite(stock.strength[month]) and (passes is None or passes[place])
    ]
    return [place for _, _, place in sorted(rows)[:SIZE]]


def all_liquid(stocks: Sequence[Stock], month: int) -> list[int]:
    """Every stock that passes the volume condition alone."""
    return [place for place, stock in enumerate(stocks) if stock.liquid[month] and stock.measurable[month]]
