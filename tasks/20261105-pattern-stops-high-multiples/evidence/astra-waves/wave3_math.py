"""A causal price-only experiment. No external market access. All event times are decisions."""

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

EPS = 1e-10
METHODS = ("raw", "ema3", "kalman", "adaptive")


Prices = NDArray[np.float64]


def atr(b: Prices) -> Prices:
    # Same Wilder kernel as the project's ATR14. The first 13 values stay unknown.
    from research_core.derived_features import _atr

    return _atr(b.T, np.ones(b.shape[1], bool))


def ema(c: Prices, n: int) -> Prices:
    out = np.full(len(c), np.nan)
    if len(c) < n:
        return out
    out[n - 1] = np.mean(c[:n])
    k = 2 / (n + 1)
    for t in range(n, len(c)):
        out[t] = k * c[t] + (1 - k) * out[t - 1]
    return out


def gains() -> tuple[float, ...]:
    F = np.array([[1.0, 1.0], [0, 1.0]])
    P = np.eye(2)
    q = 0.25**2 * np.outer([0.5, 1], [0.5, 1])
    k = np.empty(2)
    for _ in range(120):
        pred = F @ P @ F.T + q
        k = pred[:, 0] / (pred[0, 0] + 1)
        P = pred - np.outer(k, pred[0, :])
    return tuple(map(float, k))


GAIN = gains()


def filters(c: Prices) -> dict[str, Prices]:
    x = float(c[0])
    v = 0.0
    y = np.empty_like(c, dtype=float)
    z = np.full(len(c), np.nan)
    if len(c) > 9:
        z[9] = np.mean(c[:10])
    travel = np.r_[0.0, np.cumsum(abs(np.diff(c)))]
    for t, price in enumerate(c):
        x += v
        difference = price - x
        x += GAIN[0] * difference
        v += GAIN[1] * difference
        y[t] = x
        if t >= 10:
            d = travel[t] - travel[t - 10]
            e = abs(c[t] - c[t - 10]) / d if d > EPS * abs(c[t]) else 0.0
            z[t] = z[t - 1] + (2 / 31 + (2 / 3 - 2 / 31) * e) ** 2 * (price - z[t - 1])
    return dict(raw=c, ema3=ema(c, 3), kalman=y, adaptive=z)


@dataclass(frozen=True)
class Event:
    sign: int
    p: int
    left: int
    neck: int
    right: int
    t: int
    depth: float
    gap: float


def crossings(c: Prices, a: Prices, side: int = 1, depth: float = 1.0, gap: float = 0.2) -> list[Event]:
    """First strict crossing t of N. Positive = W. Negative = reflected M.

    Stack retains uncrossed levels in descending order. The remaining predecessor
    is the nearest strictly higher wall at N. Ties keep the earliest shelf.
    """
    x = c if side == 1 else -c
    stack: list[int] = []
    events = []
    for t, v in enumerate(x):
        if not np.isfinite(v):
            stack.clear()
            continue
        best = None
        tol = EPS * abs(v)
        while stack and v > x[stack[-1]] + tol:
            n = stack.pop()
            if not stack or t - n < 2 or not a[n] > 0:
                continue
            p = stack[-1]
            if n - p < 2:
                continue
            j = n + 1 + int(x[n + 1 : t].argmin())
            dr = x[n] - x[j]
            if dr < (depth - EPS) * a[n]:
                continue
            i = p + 1 + int(x[p + 1 : n].argmin())
            dl = x[n] - x[i]
            prominence = min(dl, dr) / a[n]
            if prominence < depth - EPS:
                continue
            mismatch = abs(dl - dr) / max(dl, dr)
            if mismatch <= gap + EPS and (best is None or prominence > best.depth + EPS):
                best = Event(side, p, i, n, j, t, float(prominence), float(mismatch))
        if best is not None:
            events.append(best)
        if not stack or v < x[stack[-1]] - tol:
            stack.append(t)
    return events


def rolling(x: Prices, n: int, op: Callable[..., Prices]) -> Prices:
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        out[n - 1 :] = op(np.lib.stride_tricks.sliding_window_view(x, n), axis=1)
    return out


def turn_context(b: Prices, a: Prices) -> dict[str, Prices]:
    """One complete, gap-free stock segment. Decomposition plus next close limits."""
    o, h, low, c = b
    safe = np.where(a > 0, a, np.nan)
    lines = {i: ema(c, i) for i in (2, 8, 20, 32, 128)}
    data = {"atr": a, "base": lines[128], "residual": c - lines[2]}
    for name, i, j in [("small", 2, 8), ("medium", 8, 32), ("large", 32, 128)]:
        data[name] = (lines[i] - lines[j]) / safe
    for n in (60, 250, 500):
        bottom = rolling(low, n, np.min)
        width = rolling(h, n, np.max) - bottom
        data[f"pos{n}"] = (c - bottom) / np.where(width > 0, width, np.nan)
    s = rolling(c, 20, np.mean)
    e = lines[20]
    drop = np.full(len(c), np.nan)
    drop[19:] = c[: len(drop[19:])]
    data.update(sma20=s, ema20=e, next_up=np.maximum(e, drop), next_down=np.minimum(e, drop), z60=(c - rolling(c, 60, np.mean)) / safe)
    prior = np.r_[np.nan, data["next_up"][:-1]]
    data["dual_up"] = np.where(np.isfinite(prior), (c > prior + EPS * abs(c)).astype(float), np.nan)
    return data


def joint(events: list[Event], fields: dict[str, Prices]) -> dict[str, NDArray[np.bool_]]:
    """Outputs for a single orientation. An inner double must be fully inside the confirming right leg."""
    n = len(fields["atr"])
    keys = ("all", "mid", "up", "down", "flat", "short_both", "inner", "three", "outer_inner")
    flags = {k: np.zeros(n, dtype=bool) for k in keys}
    last: list[Event] = []
    for e in events:
        t = e.t
        flags["all"][t] = True
        if e.depth >= 2 - EPS:
            flags["mid"][t] = True
            big = fields["large"][t] * e.sign
            if np.isfinite(big):
                flags["up" if big > 1 else "down" if big < -1 else "flat"][t] = True
            fast = fields["small"][t] * e.sign > 0 and fields["medium"][t] * e.sign > 0
            flags["short_both"][t] = fast
            flags["three"][t] = fast and big < -1
            for small in reversed(last):
                if small.t <= e.neck:
                    break
                if small.left > e.neck and small.depth < e.depth - EPS:
                    flags["inner"][t] = True
                    flags["outer_inner"][t] = big < -1
                    break
        last.append(e)
    return flags
