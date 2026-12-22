"""Lei (老雷) top/bottom landmarks (頂/底路標, 老雷頂底構造), revision v0.2 of card LS.

A landmark is a local turning point made of three kept bars (老雷〈頂底構造〉, as checked against
the video by the 12/22 hand-over; the video was not re-opened for this revision). It can be broken
and rebuilt; it does not by itself mean a large trend reversal.

Kept bars (unchanged from v0.1): a bar whose High <= the last kept bar's High and Low >= its Low
is treated as nonexistent (equality counts as contained). A missing/invalid row ends the series;
the next valid bar starts a new one. Between two consecutive kept bars r -> i the step is exactly one
of (equalities decided as written):

- up:      High[i] > High[r] and Low[i] >= Low[r]
- down:    High[i] <= High[r] and Low[i] < Low[r]
- outside: High[i] > High[r] and Low[i] < Low[r]   (極端雙向 K: breaks both the prior high and low)

Bottom landmark with extreme bar X (top: mirror): the step into X is down (`three_bar`, A=(12,10),
B=(10,7), C=(11,9) in the hand-over) or outside (`outside_bar`), and the step out of X, to the next
kept bar Z, is up. It is confirmed at Z's close (`z`), on the bar that makes the higher high and
the higher low, not one bar later. An outside bar X is a candidate in both directions and Z's step
decides: up -> bottom, down -> top (A=(10,8), B=(12,7), C=(11,6) is an extreme top). No rule reads
the order of the outside bar's high and low inside the day.

Event states, each a separate field, all known at that day's close and used only as `<= t`:
candidate (`x`, the extreme bar that just made the new low), first confirmation (`z`), cancelled
candidate (the next kept bar goes further, or a missing row; `Candidate`), intraday break
(`pierced_at`: first later Low below the level) and close invalidation (`invalid_at`: first later
close below the level; a research proxy). Only valid bars can break a landmark. A missing or invalid
bar after z (`gap_at`) makes the first break date unknown: `pierced_at` / `invalid_at` stay None and
`pierced_seen_at` / `invalid_seen_at` give the first break observed on a valid bar (first observable,
not proven first). A confirmed landmark is never removed from history when
it is later broken; new landmarks keep being found after a break (rebuild). Parallel candidates
are not forbidden: an outside bar is a bottom and a top candidate at once.

Scale (`size_atr`, `scale_ok`): (highest High over X..Z) - level, in ATR14 at X, >= 1.5 is a research
size filter, not a rule from the video. Raw landmarks and the filtered set are separate columns.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars

SCALE_ATR = 1.5
NEAR_SCALE_ATR = 1.0
PATTERN_ID = "LEI_STRUCTURE"
UP, DOWN, OUTSIDE = "up", "down", "outside"


@dataclass(frozen=True)
class Structure:
    """One confirmed top or bottom landmark (頂/底路標)."""

    side: str  # "bottom" or "top"
    start: int  # the kept bar before X (A in the three bars)
    x: int  # the extreme bar (B): candidate day and extreme day
    z: int  # the confirming kept bar (C): first confirmation day
    kind: str  # "three_bar" or "outside_bar"
    level: float  # bottom: Low[x]; top: High[x]
    extent: float  # bottom: highest High over x..z; top: lowest Low over x..z
    atr: float  # ATR14 at x (nan when not available)
    invalid_at: int | None  # first later close beyond the level (close invalidation, proxy); None when a missing bar comes first
    pierced_at: int | None  # first later bar whose Low (top: High) crosses the level (intraday break); None when a missing bar comes first
    gap_at: int | None = None  # first missing/invalid bar after z: from it on, the FIRST break date is unknown
    invalid_seen_at: int | None = None  # first close beyond the level among valid bars, even after a missing bar (first observable)
    pierced_seen_at: int | None = None  # first intraday cross among valid bars, even after a missing bar (first observable)

    @property
    def confirmed_at(self) -> int:
        return self.z

    @property
    def candidate_at(self) -> int:
        return self.x

    @property
    def size_atr(self) -> float:
        return abs(self.extent - self.level) / self.atr if np.isfinite(self.atr) and self.atr > 0 else float("nan")

    @property
    def scale_ok(self) -> bool:
        return bool(self.size_atr >= SCALE_ATR)

    def state_at(self, t: int) -> str:
        """What is known at the close of day t, never filled back from later data.

        After a missing bar (`gap_at`) the first break date is unknown: the state is `break_unknown`
        until a break is observed on a valid bar, then the observed state (its date is only the
        first observable one).
        """
        if t < self.x:
            return "none"
        if t < self.z:
            return "candidate"
        if self.invalid_seen_at is not None and self.invalid_seen_at <= t:
            return "invalidated_close"
        if self.pierced_seen_at is not None and self.pierced_seen_at <= t:
            return "broken_intraday"
        if self.gap_at is not None and self.gap_at <= t:
            return "break_unknown"
        return "confirmed"


@dataclass(frozen=True)
class Candidate:
    """A candidate extreme that was cancelled before confirmation (`more_extreme` or `missing_bar`)."""

    side: str
    start: int
    x: int
    kind: str
    level: float
    cancelled_at: int
    reason: str


@dataclass(frozen=True)
class StructureSet:
    bottoms: tuple[Structure, ...]
    tops: tuple[Structure, ...]
    near_misses: tuple[NearMiss, ...]  # `too_small` for the scaled columns, decided at z
    kept_rank: NDArray[np.int64]  # kept bars up to and including each position
    cancelled: tuple[Candidate, ...] = ()

    def known_at(self, side: str, t: int) -> list[Structure]:
        return [s for s in (self.bottoms if side == "bottom" else self.tops) if s.z <= t]

    def scaled(self, side: str) -> tuple[Structure, ...]:
        return tuple(s for s in (self.bottoms if side == "bottom" else self.tops) if s.scale_ok)


def step_kind(hi: NDArray[np.float64], lo: NDArray[np.float64], r: int, i: int) -> str | None:
    """Step between kept bars r -> i, or None when i is contained in r."""
    higher, lower = hi[i] > hi[r], lo[i] < lo[r]
    if higher and lower:
        return OUTSIDE
    if higher:
        return UP
    if lower:
        return DOWN
    return None


def _walk(
    hi: NDArray[np.float64], lo: NDArray[np.float64], valid: NDArray[np.bool_]
) -> tuple[list[tuple[str, int, int, int, str]], list[tuple[str, int, int, str, int, str]], NDArray[np.int64]]:
    """Confirmed (side, start, x, z, kind) and cancelled (side, start, x, kind, day, reason) landmarks."""
    n = len(hi)
    confirmed: list[tuple[str, int, int, int, str]] = []
    cancelled: list[tuple[str, int, int, str, int, str]] = []
    rank = np.zeros(n, dtype=np.int64)
    ref, count = -1, 0
    pending: dict[str, tuple[int, int, str]] = {}  # side -> (start, x, kind); x is always `ref`
    for i in range(n):
        if not valid[i]:
            for side, (start, x, kind) in pending.items():
                cancelled.append((side, start, x, kind, i, "missing_bar"))
            pending, ref = {}, -1
            rank[i] = count
            continue
        step = step_kind(hi, lo, ref, i) if ref >= 0 else "first"
        if step is None:
            rank[i] = count
            continue
        count += 1
        rank[i] = count
        for side, (start, x, kind) in pending.items():
            if (side == "bottom" and step == UP) or (side == "top" and step == DOWN):
                confirmed.append((side, start, x, i, kind))
            else:
                cancelled.append((side, start, x, kind, i, "more_extreme"))
        pending = {}
        if step in (DOWN, OUTSIDE):
            pending["bottom"] = (ref, i, "three_bar" if step == DOWN else "outside_bar")
        if step in (UP, OUTSIDE):
            pending["top"] = (ref, i, "three_bar" if step == UP else "outside_bar")
        ref = i
    return confirmed, cancelled, rank


def first_break(series: NDArray[np.float64], valid: NDArray[np.bool_], start: int, level: float, below: bool) -> tuple[int | None, int | None, int | None]:
    """(first break with no missing bar before it, first missing bar, first break on a valid bar) from `start` on.

    Only valid bars are read: a missing or invalid row is never a break, and once one appears
    the first break date is unknown, so the first value stays None.
    """
    segment = series[start:]
    ok = valid[start:]
    hit = np.flatnonzero(ok & ((segment < level) if below else (segment > level)))
    seen = int(start + hit[0]) if hit.size else None
    missing = np.flatnonzero(~ok)
    gap = int(start + missing[0]) if missing.size else None
    first = seen if seen is not None and (gap is None or seen < gap) else None
    return first, gap, seen


def _landmark(
    side: str,
    start: int,
    x: int,
    z: int,
    kind: str,
    h: NDArray[np.float64],
    low: NDArray[np.float64],
    c: NDArray[np.float64],
    atr: NDArray[np.float64],
    valid: NDArray[np.bool_],
) -> Structure:
    bottom = side == "bottom"
    level = float(low[x] if bottom else h[x])
    extent = float(h[x : z + 1].max() if bottom else low[x : z + 1].min())
    inv, gap, inv_seen = first_break(c, valid, z + 1, level, bottom)
    pier, _, pier_seen = first_break(low if bottom else h, valid, z + 1, level, bottom)
    return Structure(side, start, x, z, kind, level, extent, float(atr[x]), inv, pier, gap, inv_seen, pier_seen)


def find_structures(bars: Bars) -> StructureSet:
    h, low, c, atr = (bars.values(name) for name in ("High", "Low", "Close", "ATR14"))
    valid = np.array([bars.complete(i, i) for i in range(len(bars))], dtype=bool)
    confirmed, cancelled, rank = _walk(h, low, valid)
    bottoms: list[Structure] = []
    tops: list[Structure] = []
    for side, start, x, z, kind in confirmed:
        (bottoms if side == "bottom" else tops).append(_landmark(side, start, x, z, kind, h, low, c, atr, valid))
    misses: list[NearMiss] = []
    for s in (*bottoms, *tops):
        if not s.scale_ok and s.size_atr >= NEAR_SCALE_ATR:
            misses.append(NearMiss(PATTERN_ID, f"LS_{s.side}_scaled", s.z, "too_small", s.x, structure_details(s)))
    misses.sort(key=lambda m: (m.decision_day, m.subtype_id))
    lost = tuple(Candidate(side, start, x, kind, float(low[x] if side == "bottom" else h[x]), day, reason) for side, start, x, kind, day, reason in cancelled)
    return StructureSet(tuple(bottoms), tuple(tops), tuple(misses), rank, lost)


def structure_details(s: Structure) -> tuple[tuple[str, float | int | bool | str | None], ...]:
    size = s.size_atr
    return (
        ("start", s.start), ("x", s.x), ("z", s.z), ("kind", s.kind), ("level", s.level), ("extent", s.extent),
        ("size_atr", round(size, 3) if np.isfinite(size) else None), ("scale_ok", s.scale_ok),
        ("atr", s.atr if np.isfinite(s.atr) else None),
    )  # fmt: skip
