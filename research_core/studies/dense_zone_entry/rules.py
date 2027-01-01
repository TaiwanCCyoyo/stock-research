"""The rule of `tasks/20270101-dense-zone-entry`: each day a stock bounces in a rising week trend, and where its low lies.

`read` works on one stock and reads nothing after the close of the day it describes. The trades are made by
`research_core.kit.stops`, which `purchases` calls.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core.kit import market, turnover
from research_core.kit.bars import bottoms, into_bars, spans, week_ends
from research_core.kit.market import Bools, Floats, Prices
from research_core.kit.volume import BANDS, build_profile, zones

FLOOR = 30_000.0  # thousand TWD a day, average of the 20 sessions before
TREND = 20  # weeks
MOVE = 14  # sessions of the usual daily move
WINDOW = 120  # sessions of volume by price, and of the past gain
MIN_RISK = 0.05  # of the close
FALL, BEFORE = 5, 20  # sessions to the low, and before those, whose ranges are compared
HOLD = 52  # whole weeks after the last signal, as in the small-loss study

ZONE, FREE, UNKNOWN = "zone", "no_zone", "unknown"


@dataclass(frozen=True, eq=False)
class Stock:
    """`bounces`: one row per day that passes the traded value and both trends of step 1, and step 2; see `_bounces`.

    `liquid` and `rate` of every session: what the thirds of a day are made of. `under`: last sessions of a week that closed below its average.
    """

    code: str
    prices: Prices
    liquid: Bools
    rate: Floats
    under: Bools
    bounces: pd.DataFrame


def last_signal(days: pd.DatetimeIndex) -> int:
    """The latest week end that has `HOLD` whole weeks and a session after it."""
    return int(np.flatnonzero(week_ends(days))[-1 - HOLD])


def read(code: str, reference: pd.DataFrame, factor: Floats, issued: Mapping[int, int], days: pd.DatetimeIndex) -> Stock:
    """`factor`: the split and capital-reduction factor of each session. `issued`: year -> shares issued on its last session."""
    prices, traded = market.prices(reference), turnover.activity(reference, factor, issued, days)
    with np.errstate(invalid="ignore"):
        liquid = market.eligible(reference) & (traded.before >= FLOOR)
    liquid[last_signal(days) + 1 :] = False
    average, under = _weeks(prices, traded.shares, week_ends(days))
    with np.errstate(invalid="ignore"):
        allowed = liquid & (prices.close > average)
    quoted = np.asarray(reference["RawClose"].to_numpy(dtype=np.float64, na_value=np.nan) > 0)
    bounces = _bounces(prices, traded.shares, quoted, average, allowed)
    return Stock(code, prices, liquid, traded.rate, under, bounces)


def _weeks(prices: Prices, shares: Floats, ends: Bools) -> tuple[Floats, Bools]:
    """For each session the 20-week average of the last finished week, NaN unless it rose and that week closed above it; and `under`."""
    average, under = np.full(len(ends), np.nan), np.zeros(len(ends), dtype=np.bool_)
    for _, part in into_bars(prices, shares, ends).groupby("level"):
        mean = _mean(cast(pd.Series, part["close"]), TREND)
        end, use = part["end"].to_numpy(), prices.valid[part["end"]]  # a week without a price on its last session is not judged
        average[end[use]] = mean.where((mean > mean.shift(1)) & (part["close"] > mean)).to_numpy(dtype=np.float64)[use]
        under[end[use]] = (part["close"] < mean).to_numpy(dtype=bool)[use]
    week = np.maximum.accumulate(np.where(ends, np.arange(len(ends)), 0))  # the last finished week, today's own when it ends today
    level = np.cumsum(prices.jumps)
    return np.where(level == level[week], average[week], np.nan), under


def _bounces(prices: Prices, shares: Floats, quoted: Bools, average: Floats, allowed: Bools) -> pd.DataFrame:
    """`day` confirms a three-bar bottom whose low was on `low_day`; `place` says whether that low lies in a dense zone, `lower` to `upper`.

    `event`: steps 3 and 4 hold too. `above`, `run` and `move` (over the average, over 120 sessions ago, the usual day over the close; the first
    two in logs) choose the look-alikes. `slow`: the average range of the five sessions to the low over that of the twenty before.
    """
    rows: list[dict[str, Any]] = []
    past = pd.Series(prices.close).ffill().to_numpy(dtype=np.float64)
    for _, part in into_bars(prices, shares, np.ones(len(quoted), dtype=np.bool_)).groupby("level"):
        high, low, close, day = (part[name].to_numpy() for name in ("high", "low", "close", "end"))
        move = _mean(spans(part), MOVE).to_numpy(dtype=np.float64)
        size = pd.Series(high - low)
        slow = (_mean(size, FALL) / _mean(size, BEFORE).shift(FALL)).to_numpy(dtype=np.float64)
        bottom = bottoms(high, low)
        for bar in np.flatnonzero((bottom >= 0) & allowed[day]):
            kept, now = int(bottom[bar]), int(day[bar])
            place, lower, upper = _zone_around(prices, shares, quoted, int(day[kept]), now, float(low[kept]))
            away = close[bar] - upper
            rows.append({
                "day": now, "low_day": int(day[kept]), "low": low[kept], "close": close[bar], "place": place, "lower": lower, "upper": upper,
                "event": bool(0 < away <= move[bar] and close[bar] - lower >= MIN_RISK * close[bar]),  # NaN is neither
                "above": np.log(close[bar] / average[now]), "run": np.log(close[bar] / past[now - WINDOW]) if now >= WINDOW else np.nan,
                "move": move[bar] / close[bar], "slow": slow[kept],
            })  # fmt: skip
    return pd.DataFrame(rows, columns=pd.Index(COLUMNS))


COLUMNS = ("day", "low_day", "low", "close", "place", "lower", "upper", "event", "above", "run", "move", "slow")


def _zone_around(prices: Prices, shares: Floats, quoted: Bools, low_day: int, now: int, low: float) -> tuple[str, float, float]:
    """The dense zone that holds `low`, from the 120 sessions before `low_day`: the fall's last day cannot make its own support.

    Unknown when the stock was not quoted that long, its price level changes between the window and `now`, or a quoted day has no usable
    price or volume. A session without a quote adds nothing.
    """
    first, unknown = low_day - WINDOW, (UNKNOWN, np.nan, np.nan)
    if first < 0 or not quoted[: first + 1].any() or prices.jumps[first + 1 : now + 1].any():
        return unknown
    use = first + np.flatnonzero(quoted[first:low_day])
    profile = build_profile(prices.high[use], prices.low[use], shares[use], BANDS)
    if profile is None:
        return unknown
    for zone in zones(profile.volume):
        lower, upper = float(profile.edges[zone.first]), float(profile.edges[zone.stop])
        if lower <= low <= upper:
            return ZONE, lower, upper
    return FREE, np.nan, np.nan


def _mean(values: pd.Series, size: int) -> pd.Series:
    return cast(pd.Series, values.rolling(size).mean())
