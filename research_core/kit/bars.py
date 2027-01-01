"""Bars: days into weeks, how far a bar reached, and the three-bar bottom.

`step_kind` comes unchanged from `research_core.patterns.lei_v1.structure`, which still offers it to the earlier studies;
`week_ends`, `into_bars`, `spans` and the bottom come unchanged from the small-loss study (`small-loss-big-win.v1`).
"""

from __future__ import annotations

from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.kit.market import Bools, Floats, Prices

UP, DOWN, OUTSIDE = "up", "down", "outside"


def step_kind(hi: NDArray[np.float64], lo: NDArray[np.float64], r: int, i: int) -> str | None:
    """Step between kept bars r -> i, or None when i is contained in r."""
    higher, lower = hi[i] > hi[r], lo[i] < lo[r]
    if higher and lower:
        return OUTSIDE
    if higher:
        return UP
    if lower:
        return DOWN
    return None


def bottoms(high: Floats, low: Floats) -> NDArray[np.int64]:
    """On each bar that confirms a three-bar bottom, the bar of its low; -1 elsewhere.

    As in `research_core.patterns.lei_v1.structure`: bars inside the kept one are skipped; a step down or outside, then a step up.
    """
    out = np.full(len(high), -1, dtype=np.int64)
    kept, falling = 0, False
    for bar in range(1, len(high)):
        step = step_kind(high, low, kept, bar)
        if step is None:
            continue
        if step == UP and falling:
            out[bar] = kept
        kept, falling = bar, step in (DOWN, OUTSIDE)
    return out


def pullback_lows(high: Floats, low: Floats) -> Floats:
    """The low of that bottom, on the bar that confirms it; NaN elsewhere."""
    where = bottoms(high, low)
    return np.where(where >= 0, low[where], np.nan)


def week_ends(days: pd.DatetimeIndex) -> Bools:
    """Last session of each calendar week, also of a short one. The last week of `days` may not be over, so it has none."""
    weeks = np.asarray(days.isocalendar()["year"] * 100 + days.isocalendar()["week"], dtype=np.int64)
    return np.append(weeks[1:] != weeks[:-1], False)


def into_bars(prices: Prices, volume: Floats, ends: Bools) -> pd.DataFrame:
    """One row per period that ends on a session of `ends`, with `end`, `level`, `high`, `low`, `close` and `volume`.

    Periods without a usable day are left out, as on a chart. A bar holds the days of one price level, the last of its period,
    and `level` counts the changes before it: averages must not run across two levels. The unfinished last period is no bar.
    """
    period = np.concatenate([[0], np.cumsum(ends)[:-1]])
    level = np.cumsum(prices.jumps)
    whole = period < (period[-1] if not ends[-1] else len(ends))
    same = whole & (level == pd.Series(level).groupby(period).transform("last").to_numpy())
    use = np.flatnonzero(prices.valid & same)
    table: Any = pd.DataFrame({
        "period": period[use], "level": level[use], "high": prices.high[use], "low": prices.low[use], "close": prices.close[use]
    }).groupby("period").agg({"level": "last", "high": "max", "low": "min", "close": "last"})  # fmt: skip
    table["volume"] = np.bincount(period[same], weights=volume[same], minlength=int(period[-1]) + 1)[table.index.to_numpy()]
    table["end"] = np.flatnonzero(ends)[table.index.to_numpy(dtype=np.int64)]
    return table


def spans(bars: pd.DataFrame) -> pd.Series:
    """How far each bar reached, the gap from the close before included; NaN on the first bar. For bars of one price level."""
    before = bars["close"].shift(1)
    return cast(pd.Series, bars["high"].where(bars["high"] >= before, before) - bars["low"].where(bars["low"] <= before, before))
