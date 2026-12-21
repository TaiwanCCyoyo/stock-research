"""Adaptive recursive filter. All alignments run forward from a known initial value."""

import numpy as np
import pandas as pd
from wave7 import HERE_FIELDS, lag, model

EXTRA = ("ratio", "gain", "drift", "estimate", "neutral", "ema3")
FIELDS = HERE_FIELDS + EXTRA


def track(c: np.ndarray, seed: np.ndarray, alpha: np.ndarray, drift: np.ndarray):
    active = np.flatnonzero(np.isfinite(seed))
    out = np.full(len(c), np.nan)
    y = np.nan
    prev = -2
    for i in active:
        if i != prev + 1:
            y = seed[i]
        else:
            p = y + drift[i]
            y = p + alpha[i] * (c[i] - p)
        out[i] = y
        prev = i
    return out


def controls(trend: np.ndarray, short: np.ndarray, shock: np.ndarray, v: np.ndarray, base: np.ndarray):
    target = np.where(short != 0, short, trend)
    inertia = np.where((trend == short) & (short != 0), 0.5, 0.25)
    drift = np.where((v * target > 0) & ~shock, inertia * v, 0.0)
    gain = np.minimum(0.9, base + 0.1 * (short != 0))
    return np.where(shock, np.minimum(gain, 0.35), gain), drift


def continuous(c: np.ndarray, a: np.ndarray, extras: bool = False):
    x = model(c, a)
    active = np.isfinite(x["trend"])
    s = pd.Series(c)

    def movement(h: int):
        return s.diff(h).abs().rolling(32).median().shift().to_numpy()

    bot = np.maximum(movement(1), 0.05 * lag(a, 1))
    ratio = np.divide(movement(4), bot, out=np.full_like(c, np.nan, dtype=float), where=bot > 0)
    base = 0.25 + 0.55 * np.clip((ratio - 1) / 2, 0, 1)
    last = s.rolling(3).median().to_numpy()
    v = np.clip((last - lag(last, 3)) / 3, -0.6 * a, 0.6 * a)
    shock = x["shock"] == 1
    gain, drift = controls(x["trend"], x["short"], shock, v, base)
    zero = np.zeros(len(c))
    seed = x["quick"]
    estimate = track(c, seed, gain, drift)
    neutral = track(c, seed, np.where(shock, np.minimum(base, 0.35), base), zero)
    # EMA3 is seeded at the arithmetic mean of the first three valid closes.
    # Restart it at gaps independently of the longer stage warm-up.
    valid = (a > 0) & (c > 0) & np.isfinite(c) & np.isfinite(a)
    e3 = track(c, np.asarray(pd.Series(np.where(valid, c, np.nan)).rolling(3).mean()), np.full(len(c), 0.5), zero)
    for k, val in zip(EXTRA, (ratio, gain, drift, estimate, neutral, e3), strict=True):
        x[k] = np.where(active, val, np.nan)
    if extras:
        for n in (1, 16):
            t, q = lag(x["trend"], n), lag(x["short"], n)
            h, r = controls(np.nan_to_num(t), np.nan_to_num(q), shock, v, base)
            x["shift" + str(n)] = track(c, np.where(np.isfinite(t), seed, np.nan), h, r)
        x["no_drift"] = track(c, seed, gain, zero)
        for alpha in (0.25, 0.8):
            x["fixed" + str(alpha)] = track(c, seed, np.full(len(c), alpha), zero)
    return x


def compute(job: tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]):
    from wave6_input import restore

    c, _ = restore(job)
    return job[0], np.stack(list(continuous(c, job[3]).values()))
