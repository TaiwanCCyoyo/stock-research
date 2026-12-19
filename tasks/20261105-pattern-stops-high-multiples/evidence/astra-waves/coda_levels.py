"""Swings found by one rule applied to itself (exploration). Level 1 reads bars, level k+1 reads level-k turns.

A turn keeps the day it happened, the day it became known and the day it was broken. `sign` is +1 for a high, -1 for a low.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray


@dataclass(eq=False)
class Turn:
    sign: int
    day: int
    price: float
    known: int
    dead: int | None = None
    level: int = 1
    at: int = field(init=False, default=0, repr=False)


def beyond(a: float, b: float, sign: int) -> bool:
    """a is strictly past b in the direction of sign; a lost last digit counts as equal."""
    return sign * (a - b) > 1e-9 * max(abs(a), abs(b), 1e-12)


@dataclass
class BarLevel:
    """Lei's structure: inside bars dropped; new extreme, failure to extend, then a break the other way."""

    turns: list[Turn] = field(default_factory=list)  # alternating and alive
    log: list[Turn] = field(default_factory=list)
    bars: list[tuple[int, float, float]] = field(default_factory=list)  # retained (day, high, low)
    since: int = 0  # first retained bar usable by the next structure
    wick_from: int = 0  # first retained bar whose extreme may be the turn itself

    def extreme(self, sign: int, start: int) -> int:
        k = 1 if sign > 0 else 2
        best = start
        for i in range(start + 1, len(self.bars)):
            if beyond(self.bars[i][k], self.bars[best][k], sign):
                best = i
        return best

    def structure(self, sign: int) -> bool:
        """The newest retained bar completes a structure made only of bars from `since` on."""
        n = len(self.bars)
        if n - self.since < 3:
            return False
        x = self.extreme(sign, self.since)
        if n - 1 - x < 2:
            return False
        k = 2 if sign > 0 else 1
        edge = self.bars[x + 1][k]
        for i in range(x + 2, n - 1):
            edge = min(edge, self.bars[i][k]) if sign > 0 else max(edge, self.bars[i][k])
        return beyond(self.bars[-1][k], edge, -sign)

    def step(self, day: int, high: float, low: float, close: float) -> None:
        last = self.turns[-1] if self.turns else None
        if last and beyond(high if last.sign > 0 else low, last.price, last.sign):
            last.dead = day  # the structure is broken; the same side is searched again from the old one on
            self.turns.pop()
            self.since = self.wick_from = getattr(last, "at", 0)
        if self.bars and not beyond(high, self.bars[-1][1], 1) and not beyond(low, self.bars[-1][2], -1):
            return
        self.bars.append((day, high, low))
        sides = (-self.turns[-1].sign,) if self.turns else (1, -1)
        for sign in sides:
            if self.structure(sign):
                x = self.extreme(sign, min(self.wick_from, self.since))
                new = Turn(sign, self.bars[x][0], self.bars[x][1 if sign > 0 else 2], day)
                new.at = x
                self.turns.append(new)
                self.log.append(new)
                self.wick_from = len(self.bars) - 1
                self.since = len(self.bars)
                break


@dataclass
class TurnLevel:
    """The same sentence one level up: the best child turn is kept once a close passes the counter-turn after it."""

    level: int
    turns: list[Turn] = field(default_factory=list)
    log: list[Turn] = field(default_factory=list)

    def step(self, day: int, close: float, child: list[Turn]) -> None:
        if self.turns and beyond(close, self.turns[-1].price, self.turns[-1].sign):
            self.turns.pop().dead = day
        for sign in (-self.turns[-1].sign,) if self.turns else (1, -1):
            start = self.turns[-1].day if self.turns else -1
            part = [t for t in child if t.day > start]
            same = [t for t in part if t.sign == sign]
            if not same:
                continue
            top = same[0]
            for t in same[1:]:
                if beyond(t.price, top.price, sign):
                    top = t
            after = [t for t in part if t.day > top.day]
            if not any(t.sign == sign for t in after):
                continue
            last_same = max(t.day for t in after if t.sign == sign)
            counter = [t.price for t in after if t.sign == -sign and t.day < last_same]
            if not counter:
                continue
            edge = min(counter) if sign > 0 else max(counter)
            if beyond(close, edge, -sign):
                new = Turn(sign, top.day, top.price, day, level=self.level)
                self.turns.append(new)
                self.log.append(new)
                break


class Levels:
    def __init__(self, depth: int = 4) -> None:
        self.first = BarLevel()
        self.upper = [TurnLevel(k) for k in range(2, depth + 1)]
        self.day = -1

    def step(self, high: float, low: float, close: float) -> None:
        self.day += 1
        self.first.step(self.day, high, low, close)
        child = self.first.turns
        for lv in self.upper:
            lv.step(self.day, close, child)
            child = lv.turns

    def alive(self, level: int) -> list[Turn]:
        return self.first.turns if level == 1 else self.upper[level - 2].turns

    def log(self, level: int) -> list[Turn]:
        return self.first.log if level == 1 else self.upper[level - 2].log


def prepare(b: NDArray[np.float64], body: bool) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    o, h, low, c = (np.asarray(x, float) for x in b)
    return (np.maximum(o, c), np.minimum(o, c), c) if body else (h, low, c)


def state(turns: list[Turn], close: float, same: float) -> dict | None:
    """Read the last two highs and lows of one level against today's close."""
    if len(turns) < 4:
        return None
    last = turns[-4:]
    hs, ls = [t.price for t in last if t.sign > 0], [t.price for t in last if t.sign < 0]
    size = max(hs) - min(ls)
    dh, dl = (hs[1] - hs[0]) / size, (ls[1] - ls[0]) / size
    name = "向上" if dh > same and dl > same else "向下" if dh < -same and dl < -same else "區間"
    return dict(
        name=name,
        dh=dh,
        dl=dl,
        top=max(hs),
        bottom=min(ls),
        last_high=hs[1],
        last_low=ls[1],
        out=1 if beyond(close, max(hs), 1) else -1 if beyond(close, min(ls), -1) else 0,
        broke=beyond(close, hs[1], 1),
    )


class Patterns:
    """W, M and 2B on every level, each reported once on the close that completes it."""

    def __init__(self, same: float, depth: int = 4) -> None:
        self.same, self.depth = same, depth
        self.done: set = set()
        self.events: list[dict] = []
        self.pierced: dict[tuple[int, int], dict] = {}
        self.seen = {k: 0 for k in range(1, depth + 1)}

    def step(self, lv: Levels, high: float, low: float, close: float) -> None:
        t = lv.day
        for k in range(1, self.depth + 1):
            turns = lv.alive(k)
            if len(turns) >= 4:
                p0, a, n, c = turns[-4:]
                s = n.sign
                height = abs(n.price - (min(a.price, c.price) if s > 0 else max(a.price, c.price)))
                key = (k, n.day, c.day)
                if (
                    beyond(p0.price, n.price, s)
                    and height > 0
                    and abs(a.price - c.price) <= self.same * height
                    and beyond(close, n.price, s)
                    and key not in self.done
                ):
                    self.done.add(key)
                    self.events.append(dict(kind="W底" if s > 0 else "M頭", level=k, t=t, points=[(q.day, q.price) for q in (p0, a, n, c)]))
            # 2B: a turn that has just died was passed with no same-level counter-turn in between.
            for q in lv.log(k):
                if q.dead == t:
                    self.pierced[(k, q.day)] = dict(a=q, c=(t, low if q.sign < 0 else high), start=t)
            for pierced_key, item in list(self.pierced.items()):
                if pierced_key[0] != k:
                    continue
                a = item["a"]
                price = low if a.sign < 0 else high
                if beyond(price, item["c"][1], a.sign):
                    item["c"] = (t, price)
                replaced = any(q.sign == a.sign and q.known >= item["start"] and q.known < t for q in turns)
                if replaced:
                    del self.pierced[pierced_key]
                elif beyond(close, a.price, -a.sign):
                    self.events.append(dict(kind="底2B" if a.sign < 0 else "頂2B", level=k, t=t, points=[(a.day, a.price), item["c"]]))
                    del self.pierced[pierced_key]


def run(b: NDArray[np.float64], body: bool, same: float, depth: int = 4) -> tuple[Levels, Patterns]:
    h, low, c = prepare(b, body)
    lv, pt = Levels(depth), Patterns(same, depth)
    for i in range(len(c)):
        lv.step(h[i], low[i], c[i])
        pt.step(lv, h[i], low[i], c[i])
    return lv, pt
