"""Plain re-statement of the Lei formulas in exploration/lei-measure/formulas.md.

Written from that page, not from #177's code, and kept deliberately slow and literal: every
rule is a separate loop or test so a reader can line it up with the page. ``measure.py``
compares it with #177 ``44818a61`` on hand-made and random synthetic bars. Inputs are numpy
arrays of one symbol's High, Low, Close, ATR14 and a validity mask (all bars, missing rows
included); indexes are bar positions.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

F = NDArray[np.float64]
B = NDArray[np.bool_]

SCALE_ATR = 1.5
REBOUND_ATR = 1.5
LOOSE_MAX_KEPT = 8
BC_GRID = (3, 5, 10)
CA_GRID = (2, 3, 5)
LEG_KEPT = 5  # rank difference; "at least 6 kept bars" counting both ends
WAIT = 60
LOW_WINDOW = 60
TREND_LAG = 20


@dataclass(frozen=True)
class Struct:
    side: str
    x: int
    y: int
    z: int
    level: float


def kept_mask(h: F, lo: F, valid: B) -> B:
    """K1-K2: a valid bar is dropped when it lies inside the last kept bar of its segment (ties count as inside)."""
    kept = np.zeros(len(h), dtype=bool)
    last = -1
    for i in range(len(h)):
        if not valid[i]:
            last = -1
            continue
        if last >= 0 and h[i] <= h[last] and lo[i] >= lo[last]:
            continue
        kept[i] = True
        last = i
    return kept


def kept_rank(kept: B) -> NDArray[np.int64]:
    """R1: number of kept bars up to and including each position (never reset)."""
    return np.cumsum(kept).astype(np.int64)


def _segments(kept: B, valid: B) -> list[list[int]]:
    segs: list[list[int]] = []
    cur: list[int] = []
    for i in range(len(kept)):
        if not valid[i]:
            if cur:
                segs.append(cur)
            cur = []
        elif kept[i]:
            cur.append(i)
    if cur:
        segs.append(cur)
    return segs


def bottoms(h: F, lo: F, atr: F, valid: B, scale: float = SCALE_ATR) -> list[Struct]:
    """S1-S6 for bottoms. Tops: call with (-lo, -h) and negate levels (see ``tops``)."""
    kept = kept_mask(h, lo, valid)
    first: dict[int, tuple[int, int]] = {}  # x -> (y, z): S5, each X confirms at most once
    for seg in _segments(kept, valid):
        for k in range(1, len(seg)):
            x = seg[k]
            if not lo[x] < lo[seg[k - 1]]:  # S1: new low against the previous kept bar
                continue
            y = -1
            for j in seg[k + 1 :]:
                if lo[j] < lo[x]:  # S2: a lower low ends this X
                    break
                if y >= 0 and h[j] > h[y]:  # S3: Z's High above Y's High
                    span = float(np.max(h[x : j + 1])) - float(lo[x])
                    if np.isfinite(atr[x]) and span >= scale * float(atr[x]):  # S4
                        first[x] = (y, j)
                        break
                if lo[j] > lo[x]:  # S3: Y = last kept bar after X with a Low above X's Low
                    y = j
    by_z: dict[int, int] = {}
    for x, (_, z) in first.items():  # S6: one structure per Z, the lowest level (earliest X on ties)
        if z not in by_z or (lo[x], x) < (lo[by_z[z]], by_z[z]):
            by_z[z] = x
    return sorted((Struct("bottom", x, first[x][0], z, float(lo[x])) for z, x in by_z.items()), key=lambda s: s.z)


def tops(h: F, lo: F, atr: F, valid: B, scale: float = SCALE_ATR) -> list[Struct]:
    raw = bottoms(-lo, -h, atr, valid, scale)
    return [Struct("top", s.x, s.y, s.z, -s.level) for s in raw]


def first_close_beyond(c: F, start: int, level: float, below: bool) -> int | None:
    for t in range(start, len(c)):
        if np.isfinite(c[t]) and ((c[t] < level) if below else (c[t] > level)):
            return t
    return None


def first_low_below(lo: F, start: int, level: float) -> int | None:
    for t in range(start, len(lo)):
        if np.isfinite(lo[t]) and lo[t] < level:
            return t
    return None


def all_valid(valid: B, a: int, b: int) -> bool:
    return bool(valid[a : b + 1].all())


def ls_lp(s: Struct, lo: F, c: F, sma60: F, valid: B) -> str:
    """E1-E3: 'LS', 'LP', 'none' or 'unknown' for one bottom structure."""
    if s.x < LOW_WINDOW - 1 or not all_valid(valid, s.x - LOW_WINDOW + 1, s.x):
        return "unknown"
    if s.level <= float(np.min(lo[s.x - LOW_WINDOW + 1 : s.x + 1])):
        return "LS"
    z = s.z
    if z < TREND_LAG or not (np.isfinite(sma60[z]) and np.isfinite(sma60[z - TREND_LAG]) and np.isfinite(c[z])):
        return "unknown"
    return "LP" if c[z] > sma60[z] and sma60[z] > sma60[z - TREND_LAG] else "none"


def two_b_bottom_days(h: F, lo: F, c: F, atr: F, valid: B, bots: list[Struct], tps: list[Struct], rank: NDArray[np.int64]) -> dict[str, set[int]]:
    """T1-T8, bottom side, plain flavor: subtype -> set of event days."""
    out: dict[str, set[int]] = {}
    for a in bots:
        cbar = first_low_below(lo, a.z + 1, a.level)  # T2
        if cbar is None or cbar - a.x < 2 or not all_valid(valid, a.x, cbar) or cbar <= a.z + 1:
            continue
        seg = h[a.z + 1 : cbar]
        b = a.z + 1 + max(range(len(seg)), key=lambda k: (seg[k], k))  # T3: highest High, latest on ties
        rebound = (float(h[b]) - a.level) / float(atr[a.x]) >= REBOUND_ATR  # T4
        strict_ok = not any(t.x > a.x and t.z < cbar for t in tps)  # T7 strict
        loose_ok = int(rank[b] - rank[a.x]) <= LOOSE_MAX_KEPT  # T7 loose
        for n_bc in BC_GRID:
            for n_ca in CA_GRID:
                day = None
                for t in range(cbar + 1, min(cbar + n_ca, len(c) - 1) + 1):  # T6
                    if not valid[t]:
                        break
                    if c[t] > a.level:
                        day = t
                        break
                if day is None or not rebound or cbar - b > n_bc:  # T5
                    continue
                for mode, ok in (("strict", strict_ok), ("loose", loose_ok)):
                    if ok:
                        out.setdefault(f"2B_bottom_{mode}_bc{n_bc}_ca{n_ca}", set()).add(day)
    return out


def w_bottom_days(lo: F, c: F, valid: B, bots: list[Struct], tps: list[Struct], rank: NDArray[np.int64]) -> set[int]:
    """W1-W7: set of LW event days."""
    days: set[int] = set()
    for t in tps:
        d = first_close_beyond(c, t.z + 1, t.level, below=False)  # W5: breakout = first close above the neckline
        if d is None:
            continue
        for l2 in bots:
            if not (l2.x > t.z and l2.z < d <= l2.z + WAIT):  # W2, W6
                continue
            if int(rank[l2.x] - rank[t.x]) < LEG_KEPT:  # W3
                continue
            for l1 in bots:
                if not (l1.z < t.x and int(rank[t.x] - rank[l1.x]) >= LEG_KEPT):  # W2, W3
                    continue
                if l2.level < l1.level:  # W4
                    continue
                pierce = first_low_below(lo, l1.z + 1, l1.level)
                if pierce is not None and pierce <= d:  # W4: no Low below L1 through the breakout day
                    continue
                if all_valid(valid, l1.x, d):  # W7
                    days.add(d)
    return days
