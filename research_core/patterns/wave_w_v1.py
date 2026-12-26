"""Double bottoms by size, path and background (`wave-w.v1`).

A W completes on the day the close first exceeds the neck, a past close that had a higher
close before it. The lowest closes on either side of the neck are the two feet. The size is the
rise from the shallower foot to the neck, in ATR14 of the neck day, with no limit on the days.
Rules follow `tasks/20261105-pattern-stops-high-multiples/cards/wave-w.md`:

- `wv1` medium W: both feet at least 2 ATR14 below the neck, at most 20% apart in depth;
- `wv2` wv1, and each of its three legs still moves the same way without its two biggest days;
- `wv3` / `wv4` wv2 while the large wave is still falling / already rising;
- `wv5` wv2 with a smaller W (at least 1 ATR14) completed inside the right foot.

Volume and volume by price take no part. Pure functions over one stock: every value is known at
that day's close, and no reader, event selection or future return lives here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.typing import NDArray

DEFINITION_ID = "wave-w.v1"
FLAGS = ("wv1", "wv2", "wv3", "wv4", "wv5")
SMALL_DEPTH = 1.0
MEDIUM_DEPTH = 2.0
MAX_GAP = 0.2
MIN_PUSH = 1.0
DROPPED_DAYS = 2
FAST, SLOW = 32, 128
TREND = 1.0
EPS = 1e-10

_Floats = NDArray[np.float64]


@dataclass(frozen=True)
class DoubleBottom:
    """Row positions of one W; `day` is the first close above the neck."""

    prior: int
    left: int
    neck: int
    right: int
    day: int
    depth: float


def double_bottoms(close: _Floats, atr14: _Floats, min_depth: float = SMALL_DEPTH) -> list[DoubleBottom]:
    """Every W of one gap-free stretch, at most one a day (the deepest; ties keep the latest neck).

    The stack holds past closes not yet exceeded, highest first, so the entry under a neck is the
    nearest higher close before it. Equal closes keep the earliest.
    """
    waiting: list[int] = []
    found: list[DoubleBottom] = []
    for day, price in enumerate(close):
        best: DoubleBottom | None = None
        margin = EPS * abs(price)
        while waiting and price > close[waiting[-1]] + margin:
            neck = waiting.pop()
            if not waiting or day - neck < 2 or neck - waiting[-1] < 2 or not atr14[neck] > 0:
                continue
            prior = waiting[-1]
            right = neck + 1 + int(close[neck + 1 : day].argmin())
            left = prior + 1 + int(close[prior + 1 : neck].argmin())
            rises = close[neck] - close[left], close[neck] - close[right]
            depth = float(min(rises) / atr14[neck])
            if depth < min_depth - EPS or abs(rises[0] - rises[1]) > (MAX_GAP + EPS) * max(rises):
                continue
            if best is None or depth > best.depth + EPS:
                best = DoubleBottom(prior, left, neck, right, day, depth)
        if best is not None:
            found.append(best)
        if not waiting or price < close[waiting[-1]] - margin:
            waiting.append(day)
    return found


def push(close: _Floats, start: int, end: int) -> float:
    """How steadily a leg still moves towards its end without its two biggest such days.

    The remaining net move divided by the root of the summed squares of the remaining steps;
    0 for a leg of fewer than four steps or one that does not move otherwise. It says nothing
    about how far the remaining days go: tiny steps all in one direction still score high.
    """
    leg = close[start : end + 1]
    steps = np.diff(leg) * np.sign(leg[-1] - leg[0])
    if len(steps) < DROPPED_DAYS + 2:
        return 0.0
    rest = np.sort(steps)[:-DROPPED_DAYS]
    square = float(rest @ rest)
    return float(rest.sum()) / math.sqrt(square) if square > 0 else 0.0


def keeps_moving(close: _Floats, w: DoubleBottom) -> bool:
    """All three legs (left foot to neck, neck to right foot, right foot to crossing) pass `push`."""
    return all(push(close, start, end) > MIN_PUSH + 1e-9 for start, end in ((w.left, w.neck), (w.neck, w.right), (w.right, w.day)))


def _ema(close: _Floats, n: int) -> _Floats:
    """EMA seeded with the mean of the first n closes."""
    result = np.full(len(close), np.nan)
    if len(close) >= n:
        result[n - 1] = close[:n].mean()
        alpha = 2 / (n + 1)
        for i in range(n, len(close)):
            result[i] = alpha * close[i] + (1 - alpha) * result[i - 1]
    return result


def large_wave(close: _Floats, atr14: _Floats) -> _Floats:
    """EMA32 minus EMA128 in ATR14; NaN before 128 closes. Above 1 is rising, below -1 falling."""
    return (_ema(close, FAST) - _ema(close, SLOW)) / np.where(atr14 > 0, atr14, np.nan)


def _has_inner(w: DoubleBottom, earlier: list[DoubleBottom]) -> bool:
    for small in reversed(earlier):
        if small.day <= w.neck:
            return False
        if small.left > w.neck and small.depth < w.depth - EPS:
            return True
    return False


def wave_w(prepared: pd.DataFrame, atr14: pd.Series) -> pd.DataFrame:
    """`wv1`..`wv5` per row: 1 completed today, 0 not, -1 unknown.

    `prepared` is one stock of `reference_factor_adjusted`, rows neither dropped nor filled;
    `atr14` is its ATR14 (`technical-daily.v1`) on the same rows and price basis. An invalid row
    ends a stretch: no W spans it and the warm-up starts again. All flags are unknown without an
    ATR14, `wv3` and `wv4` also before 128 closes.
    """
    missing = [name for name in ("Close", "Quality") if name not in prepared]
    if missing:
        raise ValueError(f"missing columns: {missing}")
    if not prepared.index.equals(atr14.index):
        raise ValueError("atr14 must have the same rows as prepared")
    closes = prepared["Close"].to_numpy(dtype=np.float64, na_value=np.nan)
    ranges = atr14.to_numpy(dtype=np.float64, na_value=np.nan)
    valid = prepared["Quality"].eq(True).fillna(False).to_numpy(dtype=bool) & np.isfinite(closes) & (closes > 0)
    flags = {name: np.full(len(closes), -1, dtype=np.int8) for name in FLAGS}
    edges = np.flatnonzero(np.diff(np.r_[False, valid, False].astype(np.int8)))
    for start, stop in zip(edges[::2], edges[1::2], strict=True):
        close, atr = closes[start:stop], ranges[start:stop]
        large = large_wave(close, atr)
        hit = {name: np.zeros(len(close), dtype=bool) for name in FLAGS}
        earlier: list[DoubleBottom] = []
        for w in double_bottoms(close, atr):
            if w.depth >= MEDIUM_DEPTH - EPS:
                moving = keeps_moving(close, w)
                hit["wv1"][w.day] = True
                hit["wv2"][w.day] = moving
                hit["wv3"][w.day] = moving and large[w.day] < -TREND
                hit["wv4"][w.day] = moving and large[w.day] > TREND
                hit["wv5"][w.day] = moving and _has_inner(w, earlier)
            earlier.append(w)
        for name in FLAGS:
            known = np.isfinite(large) if name in ("wv3", "wv4") else atr > 0
            flags[name][start:stop] = np.where(known, hit[name], -1)
    return pd.DataFrame(flags, index=prepared.index)
