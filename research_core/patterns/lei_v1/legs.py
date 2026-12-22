"""Shared leg record (波段連接) between two opposite landmarks, used by W bottom, M top and 2B.

This is the wave rule that card v0.2 kept inside the W bottom (W2, W3), moved here unchanged so that
every combination pattern reads the same legs. It is not a new or larger structure.

A leg joins a landmark to a later landmark of the opposite side:

- `separate`: the two landmarks share no bar (`end.start > start.z`), so the simplest leg is six bars,
  three per landmark (老雷〈頂底構造〉11:31-12:13 per the 12/22 hand-over). The number of bars between
  the two extremes is not a rule. A joined and separate leg is the cards' complete wave (完整波段).
- `joined`: over the bars from one extreme to the other, each extreme is the most extreme price on
  its own side (up leg: lowest Low at the start, highest High at the end). This is our reading of
  "the extremes joined into a wave", not a formula from the video.

A leg keeps both extreme days and both first confirmation days; it is known at the close of
`known_at` = the end landmark's confirmation. Missing or invalid rows are masked out, so a bad
row's prices never decide a leg. A leg does not say whether its data are complete: each pattern checks
that itself with `Bars.complete(leg.first_bar, leg.last_bar)`.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from research_core.patterns.lei_v1.structure import Structure, StructureSet
from research_core.patterns.scan_contract_v1 import Bars, FloatArray


@dataclass(frozen=True)
class Leg:
    """Two opposite landmarks whose extremes are joined; `separate` when they also share no bar."""

    start: Structure
    end: Structure

    @property
    def direction(self) -> str:
        return "up" if self.start.side == "bottom" else "down"

    @property
    def separate(self) -> bool:
        return self.end.start > self.start.z

    @property
    def known_at(self) -> int:
        return self.end.z

    @property
    def first_bar(self) -> int:
        return self.start.x

    @property
    def last_bar(self) -> int:
        return self.end.x

    @property
    def sessions(self) -> int:
        return self.end.x - self.start.x

    @property
    def height(self) -> float:
        return abs(self.end.level - self.start.level)


class Legs:
    """Joined legs of one stock, looked up from either end."""

    def __init__(self, bars: Bars, structures: StructureSet) -> None:
        valid = np.diff(bars.invalid_prefix) == 0  # same per-row validity as `Bars.complete(i, i)`
        self.high: FloatArray = np.where(valid, bars.values("High"), np.nan)
        self.low: FloatArray = np.where(valid, bars.values("Low"), np.nan)
        self._by_x = {
            "bottom": sorted(structures.bottoms, key=lambda s: s.x),
            "top": sorted(structures.tops, key=lambda s: s.x),
        }
        self._xs = {side: np.array([s.x for s in marks], dtype=np.int64) for side, marks in self._by_x.items()}

    def toward(self, side: str) -> tuple[FloatArray, FloatArray]:
        """(near, far) price views in which a `side` landmark is a minimum of `near`; for tops both are negated."""
        return (self.low, self.high) if side == "bottom" else (-self.high, -self.low)

    def into(self, end: Structure) -> list[Leg]:
        """Legs that end at `end`, most recent start first, until a price beyond `end` appears."""
        near, far = self.toward(end.side)
        marks = self._by_x["top" if end.side == "bottom" else "bottom"]
        out: list[Leg] = []
        lowest, highest, done = near[end.x], far[end.x], end.x
        for k in range(int(np.searchsorted(self._xs[marks_side(end)], end.x)) - 1, -1, -1):
            start = marks[k]
            lowest = np.fmin(lowest, np.fmin.reduce(near[start.x : done]))
            highest = np.fmax(highest, np.fmax.reduce(far[start.x : done]))
            done = start.x
            if lowest < near[end.x]:
                break  # no earlier landmark can join `end` either
            if far[start.x] >= highest:
                out.append(Leg(start, end))
        return out

    def out_of(self, start: Structure, before: int | None = None) -> list[Leg]:
        """Legs that begin at `start`, in time order, until a price beyond `start` appears.

        With `before`, only legs already known before that day (`known_at < before`).
        """
        near, far = self.toward(start.side)
        side = marks_side(start)
        marks = self._by_x[side]
        out: list[Leg] = []
        lowest, highest, done = near[start.x], far[start.x], start.x
        for k in range(int(np.searchsorted(self._xs[side], start.x, side="right")), len(marks)):
            end = marks[k]
            if before is not None and end.z >= before:
                break  # confirmation days rise with the extreme days
            lowest = np.fmin(lowest, np.fmin.reduce(near[done + 1 : end.x + 1]))
            highest = np.fmax(highest, np.fmax.reduce(far[done + 1 : end.x + 1]))
            done = end.x
            if lowest < near[start.x]:
                break
            if far[end.x] >= highest:
                out.append(Leg(start, end))
        return out


def marks_side(landmark: Structure) -> str:
    """The side of the landmarks a leg can join to this one."""
    return "top" if landmark.side == "bottom" else "bottom"
