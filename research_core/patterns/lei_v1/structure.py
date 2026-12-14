"""Lei (老雷) top/bottom structure engine, card LS v0.1 (agent defaults).

Kept-bar series: a bar whose High <= the last kept bar's High and Low >= its Low is treated
as nonexistent (equality counts as contained, card 4.2). Bottom structure: X is a kept bar
whose Low is below the previous kept bar's Low; Y is the kept bar just before Z with a Low
above X's Low; Z is a later kept bar with High above Y's High and Low not below X's Low.
Level = X's Low. Z is known at its close (`confirmed_at = z`). The structure counts only when
(highest High over X..Z) - level >= 1.5 * ATR14 at X; a smaller shape is a near miss
(`too_small`, range >= 1.0 ATR) and the search continues with Z as the new Y. A bar with a Low
below X's Low ends that X candidate. Top structures are the mirror image (levels from High).
Several candidates confirming on the same Z keep only the most extreme level.
`invalid_at` (first later close beyond the level) is retrospective: use it only as
"invalid_at <= t" on day t. Missing/invalid rows reset the series.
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


@dataclass(frozen=True)
class Structure:
    side: str  # "bottom" or "top"
    x: int
    y: int
    z: int
    level: float
    extent: float  # bottom: highest High over x..z; top: lowest Low over x..z
    atr: float
    invalid_at: int | None
    pierced_at: int | None  # first later bar whose Low (top: High) crosses the level; retrospective

    @property
    def confirmed_at(self) -> int:
        return self.z

    @property
    def size_atr(self) -> float:
        return abs(self.extent - self.level) / self.atr


@dataclass(frozen=True)
class StructureSet:
    bottoms: tuple[Structure, ...]
    tops: tuple[Structure, ...]
    near_misses: tuple[NearMiss, ...]
    kept_rank: NDArray[np.int64]  # kept bars up to and including each position

    def known_at(self, side: str, t: int) -> list[Structure]:
        return [s for s in (self.bottoms if side == "bottom" else self.tops) if s.z <= t]


def _find(
    hi: NDArray[np.float64], lo: NDArray[np.float64], atr: NDArray[np.float64], valid: NDArray[np.bool_]
) -> tuple[list[tuple[int, int, int, float]], list[tuple[int, int, int, float]], NDArray[np.int64]]:
    """Bottom structures of the (hi, lo) view: (x, y, z, highest hi over x..z) and too-small shapes."""
    n = len(hi)
    found: list[tuple[int, int, int, float]] = []
    small: list[tuple[int, int, int, float]] = []
    rank = np.zeros(n, dtype=np.int64)
    ref, count = -1, 0
    active: list[list[int]] = []  # [x, y] with y = -1 until set
    small_seen: set[int] = set()
    for i in range(n):
        if not valid[i]:
            ref, active = -1, []
            rank[i] = count
            continue
        if ref >= 0 and hi[i] <= hi[ref] and lo[i] >= lo[ref]:
            rank[i] = count
            continue
        count += 1
        rank[i] = count
        confirmed_here: list[tuple[int, int, int, float]] = []
        survivors: list[list[int]] = []
        for cand in active:
            x, y = cand
            if lo[i] < lo[x]:
                continue
            if y < 0:
                if lo[i] > lo[x]:
                    cand[1] = i
                survivors.append(cand)
                continue
            if hi[i] > hi[y]:
                extent = float(hi[x : i + 1].max())
                span = extent - float(lo[x])
                if np.isfinite(atr[x]) and span >= SCALE_ATR * atr[x]:
                    confirmed_here.append((x, y, i, extent))
                    continue
                if np.isfinite(atr[x]) and span >= NEAR_SCALE_ATR * atr[x] and x not in small_seen:
                    small_seen.add(x)
                    small.append((x, y, i, extent))
            if lo[i] > lo[x]:
                cand[1] = i
            survivors.append(cand)
        active = survivors
        if confirmed_here:
            found.append(min(confirmed_here, key=lambda item: (lo[item[0]], item[0])))
        if ref >= 0 and lo[i] < lo[ref]:
            active.append([i, -1])
        ref = i
    return found, small, rank


def _first_beyond(series: NDArray[np.float64], start: int, level: float, below: bool) -> int | None:
    segment = series[start:]
    hit = np.flatnonzero((segment < level) if below else (segment > level))
    return int(start + hit[0]) if hit.size else None


def find_structures(bars: Bars) -> StructureSet:
    h, low, c, atr = (bars.values(name) for name in ("High", "Low", "Close", "ATR14"))
    valid = np.array([bars.complete(i, i) for i in range(len(bars))], dtype=bool)
    bottoms, small_bottoms, rank = _find(h, low, atr, valid)
    tops_raw, small_tops, _ = _find(-low, -h, atr, valid)
    result_b = tuple(
        Structure(
            "bottom",
            x,
            y,
            z,
            float(low[x]),
            extent,
            float(atr[x]),
            _first_beyond(c, z + 1, float(low[x]), True),
            _first_beyond(low, z + 1, float(low[x]), True),
        )
        for x, y, z, extent in bottoms
    )
    result_t = tuple(
        Structure("top", x, y, z, float(h[x]), -extent, float(atr[x]), _first_beyond(c, z + 1, float(h[x]), False), _first_beyond(h, z + 1, float(h[x]), False))
        for x, y, z, extent in tops_raw
    )
    misses: list[NearMiss] = []
    for side, items in (("bottom", small_bottoms), ("top", small_tops)):
        for x, y, z, extent in items:
            level = float(low[x]) if side == "bottom" else float(h[x])
            span = extent - level if side == "bottom" else extent + level  # top view is negated
            misses.append(
                NearMiss(
                    PATTERN_ID,
                    f"LS_{side}",
                    z,
                    "too_small",
                    x,
                    (("x", x), ("y", y), ("z", z), ("level", level), ("size_atr", round(span / float(atr[x]), 3)), ("atr", float(atr[x]))),
                )
            )
    misses.sort(key=lambda m: (m.decision_day, m.subtype_id))
    return StructureSet(result_b, result_t, tuple(misses), rank)
