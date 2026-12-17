"""Moving-average, KD and institutional entry rows of the pattern-stops study (`entry-states.v1`).

One column per registered M3 row, per stock and session, known at that day's close:
1 = the row's event starts today, 0 = it does not, -1 = it cannot be judged. The rules are the
cards `ma1-bull-alignment`, `ma2-above-monthly`, `ma3-leigong-dual`, `kd-high-passivation` and
`institutional-buy-streak` under `tasks/20261105-pattern-stops-high-multiples/cards/`:

- `ma1` first day of SMA5 > SMA10 > SMA20 > SMA60;
- `ma2` close above SMA20 after a close at or below it;
- `ma3` first day on which SMA20 and EMA20 both rise (SMA20 by its deduction price: the close is
  above the close 20 sessions ago);
- `kd`  third day in a row with K(9,3,3) above 80;
- `inst` fifth day in a row of net buying by the three institutions together.

Averages are the caller's `technical-daily.v1` columns. Pure functions over one stock: no
reader, no eligibility, no cooldown and no later price.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.typing import NDArray

DEFINITION_ID = "entry-states.v1"
COLUMNS = ("Close", "High", "Low", "Quality", "SMA5", "SMA10", "SMA20", "SMA60", "EMA20")
PRICE_ROWS = ("ma1", "ma2", "ma3", "kd")
EPS = 1e-9
DEDUCTION = 20
KD_WINDOW = 9
KD_SEED = 50.0
KD_WARMUP = 60
KD_HIGH = 80.0
KD_DAYS = 3
BUY_DAYS = 5

_Floats = NDArray[np.float64]
_States = NDArray[np.int8]


def _above(a: _Floats, b: _Floats) -> _States:
    """1 where a > b, 0 where it is not (equal up to rounding is not), -1 where either is missing."""
    known = np.isfinite(a) & np.isfinite(b)
    with np.errstate(invalid="ignore"):
        return np.where(known, (a > b + EPS * np.abs(b)).astype(np.int8), np.int8(-1)).astype(np.int8)


def _all(*states: _States) -> _States:
    """1 where every part holds; unknown where any part is unknown, even if another part fails,
    because a first day must follow a day known in full (card: any average warming up → unknown)."""
    stacked = np.vstack(states)
    return np.where((stacked == -1).any(axis=0), -1, np.where((stacked == 0).any(axis=0), 0, 1)).astype(np.int8)


def _lag(values: _Floats, days: int) -> _Floats:
    return np.concatenate((np.full(min(days, len(values)), np.nan), values[:-days]))


def _first_day(state: _States) -> _States:
    """1 on a day that holds after a day known not to hold; unknown when yesterday is unknown."""
    before = np.concatenate((np.array([-1], dtype=np.int8), state[:-1]))
    return np.where(state == 1, np.where(before == -1, -1, 1 - before), state).astype(np.int8)


def stochastic_k(high: _Floats, low: _Floats, close: _Floats) -> _Floats:
    """K of KD(9,3,3), seeded at 50 and restarted after every missing row.

    The first value is the ninth row of a run. When nine days share one price there is no range
    to place the close in, so K keeps yesterday's value."""
    out = np.full(len(close), np.nan)
    valid = np.isfinite(high) & np.isfinite(low) & np.isfinite(close)
    start, k = 0, KD_SEED
    for day in range(len(close)):
        if not valid[day]:
            start, k = day + 1, KD_SEED
            continue
        if day - start < KD_WINDOW - 1:
            continue
        bottom = float(low[day - KD_WINDOW + 1 : day + 1].min())
        spread = float(high[day - KD_WINDOW + 1 : day + 1].max()) - bottom
        if spread > 0:
            k = k * 2 / 3 + (float(close[day]) - bottom) / spread * 100 / 3
        out[day] = k
    return out


def _nth_day_in_a_row(holds: NDArray[np.bool_], days: int) -> NDArray[np.bool_]:
    """True only on the `days`-th day of each run of True."""
    index = np.arange(len(holds))
    last_break = np.maximum.accumulate(np.where(holds, -1, index))
    return index - last_break == days


def kd_state(high: _Floats, low: _Floats, close: _Floats) -> _States:
    """`kd`; unknown until a run of valid rows has 60 sessions behind it (the seed fades out)."""
    k = stochastic_k(high, low, close)
    valid = np.isfinite(high) & np.isfinite(low) & np.isfinite(close)
    index = np.arange(len(close))
    behind = index - np.maximum.accumulate(np.where(valid, -1, index)) - 1
    with np.errstate(invalid="ignore"):
        hit = _nth_day_in_a_row(np.isfinite(k) & (k > KD_HIGH), KD_DAYS)
    return np.where(valid & (behind >= KD_WARMUP), hit.astype(np.int8), np.int8(-1)).astype(np.int8)


def price_states(frame: pd.DataFrame) -> pd.DataFrame:
    """`ma1`, `ma2`, `ma3` and `kd` for one stock's rows, neither dropped nor filled."""
    missing = [name for name in COLUMNS if name not in frame]
    if missing:
        raise ValueError(f"missing columns: {missing}")
    valid = frame["Quality"].eq(True).fillna(False).to_numpy(dtype=bool)
    value = {name: np.where(valid, frame[name].to_numpy(dtype=np.float64, na_value=np.nan), np.nan) for name in COLUMNS if name != "Quality"}
    close, sma20, ema20 = value["Close"], value["SMA20"], value["EMA20"]
    aligned = _all(_above(value["SMA5"], value["SMA10"]), _above(value["SMA10"], sma20), _above(sma20, value["SMA60"]))
    # the deduction-price test needs the same 21 unbroken rows as two SMA20 values
    unbroken = np.where(np.isfinite(sma20) & np.isfinite(_lag(sma20, 1)), 1, -1).astype(np.int8)
    rising = _all(_above(close, _lag(close, DEDUCTION)), _above(ema20, _lag(ema20, 1)))
    states = {
        "ma1": _first_day(aligned),
        "ma2": _first_day(_above(close, sma20)),
        "ma3": _first_day(np.where(unbroken == 1, rising, -1).astype(np.int8)),
        "kd": kd_state(value["High"], value["Low"], close),
    }
    return pd.DataFrame(states, index=frame.index)


def buy_streak_state(net: pd.Series) -> pd.Series:
    """`inst` from one stock's daily net shares; NaN = no data or outside the market's coverage.

    A missing day ends a streak and is never read as zero. A day is unknown when fewer than five
    known days reach it and none of them is a day without net buying."""
    values = net.to_numpy(dtype=np.float64, na_value=np.nan)
    known = np.isfinite(values)
    with np.errstate(invalid="ignore"):
        buying = known & (values > 0)
    hit = _nth_day_in_a_row(buying, BUY_DAYS)
    index = np.arange(len(values))
    since_gap = index - np.maximum.accumulate(np.where(known, -1, index))
    since_stop = index - np.maximum.accumulate(np.where(known & ~buying, index, -1))
    decided = known & ((since_gap >= BUY_DAYS) | ((since_stop < since_gap) & (since_stop < BUY_DAYS)))
    return pd.Series(np.where(decided, hit.astype(np.int8), np.int8(-1)).astype(np.int8), index=net.index, name="inst")
