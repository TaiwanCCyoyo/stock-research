"""Price-only causal scales, v6. One symbol in full calendar order. Never reads future labels."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from wave3_math import atr

Floats = NDArray[np.float64]
Bools = NDArray[np.bool_]

HORIZONS = (4, 16, 64)
MEMORY = 128
QUANTILE = 0.90
BANDS = ("small", "main", "large")
FIXED = {"fixed15": 1.5, "fixed2": 2.0, "fixed4": 4.0}
EPS = 1e-10


def reverse_range(c: Floats, h: int) -> Floats:
    """Smaller of maximum rise and maximum fall over h steps, inclusive endpoints."""
    r = np.full(len(c), np.nan)
    if len(c) <= h:
        return r
    x = np.lib.stride_tricks.sliding_window_view(c, h + 1)
    up = (x - np.minimum.accumulate(x, axis=1)).max(axis=1)
    down = (np.maximum.accumulate(x, axis=1) - x).max(axis=1)
    r[h:] = np.minimum(up, down)
    return r


def measure(c: Floats, a: Floats, h: int) -> tuple[Floats, Floats]:
    rev = reverse_range(c, h)
    ratio = np.full(len(c), np.nan)
    if len(c) > h:
        np.divide(rev[h:], a[:-h], out=ratio[h:], where=(a[:-h] > 0))
    q = pd.Series(ratio).rolling(MEMORY, min_periods=MEMORY).quantile(QUANTILE).to_numpy()
    return ratio, q


def thresholds(b: Floats) -> dict[str, Floats]:
    a = atr(b)
    c = b[3]
    ratios, q = zip(*(measure(c, a, h) for h in HORIZONS))
    low, middle, high = q
    return dict(atr=a, y16=ratios[1], q4=low, q16=middle, q64=high, small=np.minimum(low, middle) * a, main=middle * a, large=np.maximum(high, middle) * a)


@dataclass(frozen=True)
class Turn:
    peak: int
    decision: int
    sign: int
    distance: float


def turns(c: Floats, scale: Floats, common: Bools | None = None) -> list[Turn]:
    """Scale[t-1] is the threshold locked on extreme t. Dates start at zero."""
    if len(c) != len(scale):
        raise ValueError("unaligned input")
    ok = np.isfinite(scale) & (scale > 0)
    if common is not None:
        ok &= common
    watch = 0
    high = low = -1
    result = []
    for i in range(1, len(c)):
        if not ok[i - 1] or not np.isfinite(c[i]):
            high = low = -1
            watch = 0
            continue
        if high < 0:
            high = low = i
            continue
        x = c[i]
        tol = EPS * abs(x)
        if x > c[high] + tol:
            high = i
        if x < c[low] - tol:
            low = i
        if watch >= 0 and i > high and c[high] - x + tol >= scale[high - 1]:
            result.append(Turn(high, i, 1, float(scale[high - 1])))
            watch = -1
            high = low = i
        elif watch <= 0 and i > low and x - c[low] + tol >= scale[low - 1]:
            result.append(Turn(low, i, -1, float(scale[low - 1])))
            watch = 1
            high = low = i
    return result


def models(b: Floats):
    sc = thresholds(b)
    ok = np.isfinite(sc["large"]) & (sc["large"] > 0) & (sc["small"] > 0) & (sc["main"] > 0)
    levels = {k: sc[k] for k in BANDS}
    levels.update({k: sc["atr"] * v for k, v in FIXED.items()})
    return sc, {k: turns(b[3], v, ok) for k, v in levels.items()}


def timestamps(c: Floats, sc: Mapping[str, Floats]):
    """Main layer alone may be known before the long layer has warmed up."""
    events = turns(c, sc["main"])
    n = len(c)
    known = np.zeros(n, bool)
    known[1:] = np.isfinite(sc["main"][:-1]) & (sc["main"][:-1] > 0)
    flag = np.where(known, 0, -2).astype(np.int8)
    anchor = np.full(n, -1, np.int32)
    lock = np.full(n, np.nan)
    span = np.full(n, np.nan)
    legs: list[int] = []
    prev = None
    for e in events:
        t = e.decision
        flag[t] = e.sign
        anchor[t] = e.peak
        lock[t] = e.distance
        if prev is not None and known[prev.decision : t + 1].all():
            legs.append(e.peak - prev.peak)
        else:
            legs = []
        if len(legs) >= 5:
            span[t] = np.median(legs[-5:])
        prev = e
    # Never carry a duration across a missing run or a zero threshold.
    last = np.maximum.accumulate(np.where(np.isfinite(span) | ~known, np.arange(n), 0))
    return flag, anchor, lock, span[last]
