"""Learn a local smoothing time from historical reversal amplitudes.
All decisions are emitted when the last sample used is visible, never at a retrospective center.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from wave6_scales import EPS, FIXED, Bools, Floats, Turn, measure, thresholds, turns

RADII = (1, 2, 4, 8, 16)


def trailing(c: Floats, w: int) -> Floats:
    return np.asarray(pd.Series(c).rolling(2 * w + 1, min_periods=2 * w + 1).mean())


def learn(c: Floats, sc: Mapping[str, Floats]):
    curves = np.array([trailing(c, w) for w in RADII])
    amplitude = np.array([measure(curve, sc["atr"], 16)[1] for curve in curves])
    ok = np.isfinite(amplitude).all(axis=0) & (sc["q16"] > 0)
    qualified = amplitude <= 0.5 * sc["q16"][None, :] + EPS
    idx = np.where(qualified.any(axis=0), qualified.argmax(axis=0), len(RADII) - 1)
    w = np.where(ok, np.array(RADII)[idx], -1)
    return curves, w, np.where(ok, qualified.any(axis=0).astype(int), -1)


@dataclass(frozen=True)
class SmoothTurn:
    peak: int
    decision: int
    sign: int
    distance: float
    center: int
    radius: int
    level: float


def smooth(curves: Floats, width: NDArray[np.int_], level: Floats, common: Bools) -> list[SmoothTurn]:
    n = len(width)
    first = np.flatnonzero(common[:-1] & (width[:-1] > 0))
    if not len(first):
        return []
    events = []
    prev = -1
    hi = lo = None
    direction = 0
    rows = {w: i for i, w in enumerate(RADII)}
    for i in range(int(first[0]) + 1, n):
        w = int(width[i - 1])
        if w <= 0 or not common[i - 1] or not level[i - 1] > 0:
            hi = lo = None
            direction = 0
            continue
        available = i + w
        if available >= n:
            break
        prev = max(prev, available)
        z = float(curves[rows[w], available])
        if not np.isfinite(z):
            raise ValueError("invalid center")
        point = (z, i, w, float(level[i - 1]))
        tol = EPS * abs(z)
        if hi is None or lo is None:
            hi = lo = point
            continue
        if z > hi[0] + tol:
            hi = point
        if z < lo[0] - tol:
            lo = point
        if direction == 0:
            # Until direction is known the most recent extremum determines the first reversal.
            if hi[1] > lo[1]:
                side = -1
            elif hi[1] < lo[1]:
                side = 1
            else:
                continue
        else:
            side = direction
        ref = hi if side == 1 else lo
        threshold = max(ref[3], point[3])
        if ref[1] < i and side * (ref[0] - z) + tol >= threshold:
            events.append(SmoothTurn(ref[1], prev, side, threshold, i, ref[2], ref[0]))
            hi = lo = point
            direction = -side
    return events


def methods(b: Floats):
    c = b[3]
    sc = thresholds(b)
    curves, w, attained = learn(c, sc)
    ok = (w > 0) & (sc["main"] > 0) & (sc["small"] > 0) & (sc["large"] > 0)
    fixed = np.full(len(c), 4, int)
    result: dict[str, Sequence[Turn | SmoothTurn]] = {k: turns(c, sc["atr"] * v, ok) for k, v in FIXED.items()}
    result.update(
        main=turns(c, sc["main"], ok),
        time=smooth(curves, w, sc["main"], ok),
        radius4=smooth(curves, fixed, sc["main"], ok),
        both_fixed=smooth(curves, fixed, sc["atr"] * 2, ok),
    )
    return {**sc, "w": w, "attained": attained}, result
