"""Causal price-only diagnostics inspired by the Lei structure, W and 2B cards.

This interpretation has no ATR, volume, cooldown or deviation filter. A turn
uses exactly three retained bars. Two turns form a complete leg when their
three-bar windows are disjoint. The scan follows recent candidates only.
The windows, tie breaks and choice of a close to mark a break are diagnostic
conventions. This module does not implement the study's entry grid.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from numpy.typing import NDArray

BINARY: tuple[str, ...] = ("lei_bottom", "lei_top", "lei_w_breakout", "lei_w_right_lower", "lei_2b_reclaim", "lei_2b_confirmed")
_POINTS = ("lei_bottom", "lei_top", "lei_w_left", "lei_w_neck", "lei_w_right", "lei_2b_a", "lei_2b_b", "lei_2b_c")
_EXTRA_DATES = ("lei_w_right_confirmed_at", "lei_2b_a_confirmed_at", "lei_2b_reclaim_date", "lei_2b_c_confirmed_at")
_BC_SESSIONS = 5
_RECLAIM_SESSIONS = 3


class _Output:
    def __init__(self, index: pd.Index) -> None:
        self.index = index
        self.days = index.to_numpy(dtype="datetime64[ns]")
        self.flags: dict[str, NDArray[np.int8]] = {name: np.full(len(index), -1, dtype=np.int8) for name in BINARY}
        self.prices = {f"{key}_price": np.full(len(index), np.nan) for key in _POINTS}
        names = tuple(f"{key}_date" for key in _POINTS) + _EXTRA_DATES
        self.dates = {name: np.full(len(index), np.datetime64("NaT", "ns")) for name in names}

    def point(self, day: int, key: str, pivot: int, price: float) -> None:
        self.dates[f"{key}_date"][day] = self.days[pivot]
        self.prices[f"{key}_price"][day] = price

    def frame(self) -> pd.DataFrame:
        return pd.DataFrame({**self.flags, **self.prices, **self.dates}, index=self.index)


@dataclass(frozen=True, slots=True)
class _Bar:
    day: int
    high: float
    low: float


@dataclass(frozen=True, slots=True)
class _Turn:
    first: int
    pivot: int
    last: int
    price: float


@dataclass(slots=True)
class _WScan:
    # At most two recent confirmations can overlap the next three-bar top.
    bottoms: deque[_Turn] = field(default_factory=lambda: deque(maxlen=3))
    leg: tuple[_Turn, _Turn] | None = None
    ready: tuple[_Turn, _Turn, _Turn] | None = None

    def step(self, out: _Output, day: int, close: float, bottom: _Turn | None, top: _Turn | None) -> None:
        # A neckline that has already been crossed cannot be used at a later
        # confirmation. A close below the right bottom retires that setup.
        if self.ready is not None:
            left, neck, right = self.ready
            if close > neck.price:
                out.flags["lei_w_breakout"][day] = 1
                out.flags["lei_w_right_lower"][day] = int(right.price < left.price)
                for name, turn in (("lei_w_left", left), ("lei_w_neck", neck), ("lei_w_right", right)):
                    out.point(day, name, turn.pivot, turn.price)
                out.dates["lei_w_right_confirmed_at"][day] = out.days[right.last]
                self.ready = None
            elif close < right.price:
                self.ready = None
        if self.leg is not None and close > self.leg[1].price:
            self.leg = None
        if top is not None:
            left_match = next((turn for turn in reversed(self.bottoms) if turn.last < top.first), None)
            if left_match is not None:
                self.leg = (left_match, top)
        if bottom is not None:
            self.bottoms.append(bottom)
            if self.leg is not None and self.leg[1].last < bottom.first:
                self.ready = (*self.leg, bottom)


@dataclass(slots=True)
class _Pierce:
    a: _Turn
    b: _Bar
    c: _Bar
    reclaimed: int | None = None
    confirmed: int | None = None
    can_confirm: bool = True

    def advance(self, out: _Output, day: int, close: float, retained: bool, bottom: _Turn | None) -> bool:
        """Emit each milestone once. Return whether another milestone is possible."""
        if retained and self.confirmed is None:
            # Only the first retained bar after C can confirm C itself.
            if bottom is not None and bottom.pivot == self.c.day:
                self.confirmed = day
            else:
                self.can_confirm = False
        if self.reclaimed is None:
            if close <= self.a.price:
                return day - self.c.day < _RECLAIM_SESSIONS
            self.reclaimed = day
            out.flags["lei_2b_reclaim"][day] = 1
        if self.confirmed is not None:
            out.flags["lei_2b_confirmed"][day] = 1
            out.dates["lei_2b_c_confirmed_at"][day] = out.days[self.confirmed]
        elif self.reclaimed != day:
            return self.can_confirm
        out.point(day, "lei_2b_a", self.a.pivot, self.a.price)
        out.point(day, "lei_2b_b", self.b.day, self.b.high)
        out.point(day, "lei_2b_c", self.c.day, self.c.low)
        out.dates["lei_2b_a_confirmed_at"][day] = out.days[self.a.last]
        out.dates["lei_2b_reclaim_date"][day] = out.days[self.reclaimed]
        return self.can_confirm and self.confirmed is None


@dataclass(slots=True)
class _TwoBScan:
    a: _Turn | None = None
    b: _Bar | None = None
    pending: _Pierce | None = None

    def step(self, out: _Output, bar: _Bar, close: float, retained: bool, bottom: _Turn | None, top: _Turn | None) -> None:
        if self.pending is not None and not self.pending.advance(out, bar.day, close, retained, bottom):
            self.pending = None
        if self.a is not None:
            if top is not None and top.first > self.a.last:
                # A full, disjoint reverse leg, including one confirmed on C.
                self.a = self.b = None
            elif bar.low < self.a.price:
                if self.b is not None and bar.day - self.b.day <= _BC_SESSIONS:
                    self.pending = _Pierce(self.a, self.b, bar)
                self.a = self.b = None
            elif bar.high > self.a.price and (self.b is None or bar.high >= self.b.high):
                self.b = bar
        if bottom is not None:
            self.a, self.b = bottom, None


def compute_turns(prepared: pd.DataFrame) -> pd.DataFrame:
    """Scan a validated single-stock OHLC frame on a full, ordered daily calendar.

    Quality false or missing resets all state. Contained days still count for
    closes and elapsed sessions. Flags are int8 events on the first knowable
    day, with -1 until the minimum history for that event exists, then 0/1.
    Prices and dates describe events only. The row date gives the decision
    day, while point dates identify earlier extremes.

    W uses the latest disjoint bottom/top pair, then the latest disjoint
    right bottom. The newest complete setup supersedes its predecessor.
    A strict close above the intervening high must follow the right turn.
    A lower right bottom is allowed and tagged on the breakout day.

    Bottom 2B uses the latest A and the highest daily high strictly after
    A's confirmation and before the first pierce C, latest tie winning.
    A disjoint top by C ends the search. B to C takes at most five sessions.
    The first close above A in C+1..C+3 marks reclaim. The second event
    needs that reclaim and a turn at C itself, in either order. Containment
    can delay confirmation beyond C+3. Neither event rewrites earlier rows.
    """
    out = _Output(prepared.index)
    # Convert only usable prices. Masked rows may contain nonnumeric sentinels.
    highs, lows, closes = (prepared[key].to_numpy(copy=False) for key in ("High", "Low", "Close"))
    quality = prepared["Quality"].to_numpy(dtype=bool, na_value=False)
    kept: deque[_Bar] = deque(maxlen=3)
    count = 0
    third = -1
    w, two_b = _WScan(), _TwoBScan()
    for day, valid in enumerate(quality):
        if not valid:
            kept.clear()
            count = 0
            third = -1
            w, two_b = _WScan(), _TwoBScan()
            continue
        bar = _Bar(day, float(highs[day]), float(lows[day]))
        close = float(closes[day])
        if count >= 9:  # Three disjoint triples must already be knowable.
            out.flags["lei_w_breakout"][day] = out.flags["lei_w_right_lower"][day] = 0
        retained = not kept or bar.high > kept[-1].high or bar.low < kept[-1].low
        if retained:
            kept.append(bar)
            count += 1
            if count == 3:
                third = day
        if count < 3:
            continue
        out.flags["lei_bottom"][day] = out.flags["lei_top"][day] = 0
        if day >= third + 3 and count >= 4:  # A's confirmation, B, C, reclaim.
            out.flags["lei_2b_reclaim"][day] = 0
            if count >= 5:
                out.flags["lei_2b_confirmed"][day] = 0
        bottom = top = None
        if retained:
            left, mid, right = kept
            if mid.low < left.low and right.low > mid.low and right.high > mid.high:
                bottom = _Turn(left.day, mid.day, day, mid.low)
                out.flags["lei_bottom"][day] = 1
                out.point(day, "lei_bottom", mid.day, mid.low)
            if mid.high > left.high and right.high < mid.high and right.low < mid.low:
                top = _Turn(left.day, mid.day, day, mid.high)
                out.flags["lei_top"][day] = 1
                out.point(day, "lei_top", mid.day, mid.high)
        w.step(out, day, close, bottom, top)
        two_b.step(out, bar, close, retained, bottom, top)
    return out.frame()
