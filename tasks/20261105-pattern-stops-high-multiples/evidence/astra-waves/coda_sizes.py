"""Turns by size: level k confirms when price has come back k x ATR14 (of the extreme day). Exploration."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TypedDict

import coda_levels as L
import numpy as np
from numpy.typing import NDArray

Prices = NDArray[np.float64]
Extreme = tuple[int, float, float]


class Pattern(TypedDict):
    kind: str
    k: float
    t: int
    points: list[tuple[int, float]]


def atr14(h: Prices, low: Prices, c: Prices) -> Prices:
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - low, np.maximum(abs(h - pc), abs(low - pc)))
    out = np.empty(len(tr))
    for i in range(len(tr)):
        out[i] = tr[: i + 1].mean() if i < 14 else (out[i - 1] * 13 + tr[i]) / 14
    return out


class Size:
    """One causal zigzag. A bar first extends the running extreme, otherwise it may confirm it."""

    def __init__(self, k: float) -> None:
        self.k = k * (1 - 1e-9)
        self.turns: list[L.Turn] = []
        self.side = 0  # side of the running extreme being watched
        self.hi: Extreme | None = None
        self.lo: Extreme | None = None

    def step(self, t: int, high: float, low: float, a: float) -> L.Turn | None:
        if self.hi is None or self.lo is None:
            self.hi, self.lo = (t, high, a), (t, low, a)
            return None
        grew_hi = L.beyond(high, self.hi[1], 1)
        grew_lo = L.beyond(low, self.lo[1], -1)
        if grew_hi:
            self.hi = (t, high, a)
        if grew_lo:
            self.lo = (t, low, a)
        new = None
        if self.side >= 0 and not grew_hi and self.hi[0] < t and self.hi[1] - low >= self.k * self.hi[2]:
            new = L.Turn(1, self.hi[0], self.hi[1], t)
            self.side, self.lo = -1, self.after(t, low, a)
        elif self.side <= 0 and not grew_lo and self.lo[0] < t and high - self.lo[1] >= self.k * self.lo[2]:
            new = L.Turn(-1, self.lo[0], self.lo[1], t)
            self.side, self.hi = 1, self.after(t, high, a)
        if new:
            self.turns.append(new)
        return new

    @staticmethod
    def after(t: int, price: float, a: float) -> Extreme:
        return (t, price, a)


def run(b: Prices, body: bool = True, ks: Sequence[float] = (1, 2, 4, 8), same: float = 0.2) -> tuple[dict[float, Size], list[Pattern]]:
    b = np.asarray(b, float)
    a = atr14(b[1], b[2], b[3])
    h, low, c = L.prepare(b, body)
    levels = {k: Size(k) for k in ks}
    events: list[Pattern] = []
    done: set[tuple[float, int] | tuple[str, float, int]] = set()
    for t in range(len(c)):
        for k in ks:
            levels[k].step(t, h[t], low[t], a[t])
        for j, k in enumerate(ks):
            tr = levels[k].turns
            if len(tr) >= 4:
                p0, x, n, y = tr[-4:]
                s = n.sign
                height = abs(n.price - (min(x.price, y.price) if s > 0 else max(x.price, y.price)))
                key = (k, n.day)
                if L.beyond(p0.price, n.price, s) and abs(x.price - y.price) <= same * height * (1 + 1e-9) and L.beyond(c[t], n.price, s) and key not in done:
                    done.add(key)
                    events.append(Pattern(kind="W底" if s > 0 else "M頭", k=k, t=t, points=[(q.day, q.price) for q in (p0, x, n, y)]))
            if j == 0:
                continue
            # 2B at level k is read on the smaller level: A, B, then C past A, then a close back over A.
            small = levels[ks[j - 1]].turns
            if len(small) < 2:
                continue
            for x, n in ((small[-2], small[-1]),) + (((small[-3], small[-2]),) if len(small) > 2 and small[-1].sign == small[-3].sign else ()):
                s = x.sign
                key_2b = ("2B", k, x.day)
                big = levels[k].turns
                if key_2b in done or any(q.sign == -s and q.day >= x.day for q in big) or (big and big[-1].sign == s and big[-1].day >= x.day):
                    continue
                seg = (low if s < 0 else h)[n.day : t + 1]
                ext = seg.min() if s < 0 else seg.max()
                if L.beyond(ext, x.price, s) and L.beyond(c[t], x.price, -s):
                    cday = n.day + int(np.flatnonzero(np.abs(seg - ext) <= 1e-9 * abs(ext))[0])
                    before = [q for q in big if q.day < x.day]
                    came = before and before[-1].sign == -s  # the larger leg really ran into A
                    done.add(key_2b)
                    if came:
                        events.append(Pattern(kind="底2B" if s < 0 else "頂2B", k=k, t=t, points=[(x.day, x.price), (n.day, n.price), (cday, float(ext))]))
    return levels, events
