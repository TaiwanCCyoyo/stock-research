"""7A. Causal stage, local action and filter are separate. No backdating."""

import numpy as np
import pandas as pd

HERE_FIELDS = (
    "trend",
    "short",
    "background",
    "stage",
    "route",
    "shock",
    "age",
    "position",
    "near",
    "move",
    "far",
    "level",
    "linear",
    "quick",
    "line",
    "sma9",
    "instant",
)
TOL = 1e-9


def lag(x: np.ndarray, k: int):
    out = np.full(len(x), np.nan)
    out[k:] = x[:-k]
    return out


def blocks(s: pd.Series, a: np.ndarray, w: int):
    last = s.rolling(w).median().to_numpy()
    mid = lag(last, w)
    first = lag(last, 2 * w)
    return (last - first) / a, (mid - first) / a, (last - mid) / a, (last + mid + first) / 3


def ordered(values: tuple[np.ndarray, ...], minimum: float, part: float):
    d, x, y, _ = values
    sign = np.sign(d)
    return np.where((abs(d) >= minimum - TOL) & (sign * x >= part - TOL) & (sign * y >= part - TOL), sign, 0).astype(int)


def stages(valid: np.ndarray, initial: np.ndarray, move: np.ndarray, end: np.ndarray):
    direction = previous = days = 0
    state = np.zeros(len(valid), int)
    age = state.copy()
    for i, ok in enumerate(valid):
        if not ok:
            direction = previous = days = 0
            continue
        enter = int(initial[i])
        desired = enter
        if direction and direction * move[i] >= 0.75 - TOL and direction * end[i] >= -0.75 - TOL:
            desired = direction
        if desired == previous and direction != desired:
            direction = desired
            days = 0
        previous = desired
        days += 1
        state[i] = direction
        age[i] = days
    return state, age


def model(close: np.ndarray, atr: np.ndarray):
    c = np.asarray(close, float)
    a = np.asarray(atr, float)
    if c.shape != a.shape or c.ndim != 1:
        raise ValueError("unaligned inputs")
    good = (a > 0) & (c > 0) & np.isfinite(c) & np.isfinite(a)
    s = pd.Series(np.where(good, c, np.nan))
    a = np.where(good, a, np.nan)
    window = s.rolling(64)
    minimum = window.min().to_numpy()
    span = window.max().to_numpy() - minimum
    valid = np.isfinite(span)
    pos = np.divide(c - minimum, span, out=np.full_like(a, 0.5), where=span > TOL * c)
    fast, middle, slow = (blocks(s, a, w) for w in (3, 5, 13))
    impulse = ordered(fast, 1.0, 0.1)
    initial = ordered(middle, 1.5, 0.2)
    background = ordered(slow, 1.5, 0.2)
    trend, age = stages(valid, initial, middle[0], middle[2])
    shock = abs(c - lag(c, 1)) > (2 + TOL) * lag(a, 1)
    # 0 balance/undecided, +/-1 test, +/-2 tracking, +/-3 pause, +/-4 counter-move.
    stage = np.where(trend == 0, impulse, trend * np.where(impulse == trend, 2, np.where(impulse == 0, 3, 4)))
    route = np.where(shock | (impulse != 0), 2, (trend != 0).astype(int))
    bucket = s.rolling(7)
    level = np.asarray(bucket.sum() - bucket.min() - bucket.max()) / 5
    # Last three medians are centered at -7,-4,-1. Project their fit four steps from -4.
    linear = fast[3] + (2 / 3) * fast[0] * a
    quick = s.rolling(3).median().to_numpy()
    line = np.choose(route, [level, linear, quick])
    raw = (
        trend,
        impulse,
        background,
        stage,
        route,
        shock,
        age,
        pos,
        fast[0],
        middle[0],
        slow[0],
        level,
        linear,
        quick,
        line,
        np.asarray(s.rolling(9).mean()),
        initial,
    )
    return {key: np.where(valid, val, np.nan) for key, val in zip(HERE_FIELDS, raw, strict=True)}


def compute(job: tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]):
    from wave6_input import restore

    c, _ = restore(job)
    return job[0], np.stack(list(model(c, job[3]).values()))
