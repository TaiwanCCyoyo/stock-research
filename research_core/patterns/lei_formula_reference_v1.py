"""`lei-formula-reference.v1`: research-only diagnostic restatement of the Lei formulas.

NOT a detector. It is not registered with any detector registry, does not replace
`research_core.patterns.lei_v1`, and must not feed a study, a gallery or a stop. It exists so
that the numbered rules in
`tasks/20261105-pattern-stops-high-multiples/exploration/lei-measure/formulas.md` have one
literal, slow implementation that a check can hold #177's detectors against
(`tasks/20261105-pattern-stops-high-multiples/evidence/lei-measure/measure.py`) and that CI can
hold the hand cases against (`scripts/tests/test_lei_measure_reference.py`). Every rule is a
separate loop or test so a reader can line it up with that page; the comments carry the rule
numbers. Rules T8, T10, W8 and W9 write down #177's own choices, so matching them shows
consistency, not that the choices are right.

Inputs are numpy arrays of one symbol's High, Low, Close, ATR14 (and SMA60, SMA240) and a
validity mask, all bars kept in position; indexes are bar positions. Only numpy is imported, so
the check can load this file by path next to #177's pinned tree without importing
`research_core`.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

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
    """E1-E3: 'LS', 'LP', 'none', 'unknown_both' (E1 window) or 'unknown_lp' (E3 inputs) for one bottom structure."""
    if s.x < LOW_WINDOW - 1 or not all_valid(valid, s.x - LOW_WINDOW + 1, s.x):
        return "unknown_both"
    if s.level <= float(np.min(lo[s.x - LOW_WINDOW + 1 : s.x + 1])):
        return "LS"
    z = s.z
    if z < TREND_LAG or not (np.isfinite(sma60[z]) and np.isfinite(sma60[z - TREND_LAG]) and np.isfinite(c[z])):
        return "unknown_lp"
    return "LP" if c[z] > sma60[z] and sma60[z] > sma60[z - TREND_LAG] else "none"


Key = tuple[str, int]  # (subtype, day)


def two_b(
    side: str,
    h: F,
    lo: F,
    c: F,
    atr: F,
    sma240: F,
    valid: B,
    bots: list[Struct],
    tps: list[Struct],
    rank: NDArray[np.int64],
    stats: Counter[str] | None = None,
) -> tuple[dict[Key, tuple[float, ...]], set[Key]]:
    """T1-T10 for one side: events (subtype, day) -> chosen anchors, and unknown (subtype, day).

    Anchors are (A.x, A.z, A level, B, B price, C, C price) in real prices. The top side is
    the bottom rules on (-Low, -High, -Close) with the bottom structures as "other".
    """
    sign = 1.0 if side == "bottom" else -1.0
    hi, lw, cl = (h, lo, c) if side == "bottom" else (-lo, -h, -c)
    own, other = (bots, tps) if side == "bottom" else (tps, bots)
    n = len(c)
    chosen: dict[Key, tuple[int, tuple[float, ...]]] = {}
    unknown: set[Key] = set()
    contested: set[Key] = set()
    for a in own:
        level = sign * a.level
        cbar = first_low_below(lw, a.z + 1, level)  # T2
        if cbar is None or cbar - a.x < 2 or cbar <= a.z + 1 or not all_valid(valid, a.x, cbar):
            continue
        seg = hi[a.z + 1 : cbar]
        b = a.z + 1 + max(range(len(seg)), key=lambda k: (seg[k], k))  # T3
        rebound = (float(hi[b]) - level) / float(atr[a.x]) >= REBOUND_ATR  # T4
        inside = any(t.x > a.x and t.z < cbar for t in other)  # T7 strict
        loose_ok = int(rank[b] - rank[a.x]) <= LOOSE_MAX_KEPT  # T7 loose
        dev = side == "bottom" and bool(np.isfinite(sma240[cbar]) and c[cbar] <= 0.5 * sma240[cbar])  # T9
        anchors = (float(a.x), float(a.z), a.level, float(b), sign * float(hi[b]), float(cbar), sign * float(lw[cbar]))
        for n_ca in CA_GRID:
            status, day = "pending", -1  # T6
            for t in range(cbar + 1, min(cbar + n_ca, n - 1) + 1):
                if not valid[t]:
                    status, day = "gap", t
                    break
                if cl[t] > level:
                    status, day = "ok", t
                    break
            else:
                if cbar + n_ca <= n - 1:
                    status = "none"
            for n_bc in BC_GRID:
                for mode, shape in (("strict", not inside), ("loose", loose_ok)):
                    if not (rebound and cbar - b <= n_bc and shape) or status not in ("ok", "gap"):  # T5
                        continue
                    for flavor in ("", "_dev") if dev else ("",):
                        sid = f"2B_{side}_{mode}_bc{n_bc}_ca{n_ca}{flavor}"
                        if status == "ok":
                            key = (sid, day)
                            if key in chosen:
                                contested.add(key)
                            if key not in chosen or chosen[key][0] < a.z:  # T8: the most recently confirmed A
                                chosen[key] = (a.z, (*anchors, float(day)))
                        else:
                            unknown.add((sid, day))  # T10
    events = {k: v[1] for k, v in chosen.items()}
    if stats is not None:
        stats[f"2B_{side}_days_with_several_A"] += len(contested)
    return events, {k for k in unknown if k not in events}


def _breakout(c: F, t: Struct) -> int | None:
    return first_close_beyond(c, t.z + 1, t.level, below=False)  # W5


def _chain_ok(lo: F, rank: NDArray[np.int64], l1: Struct, t: Struct, l2: Struct, d: int) -> bool:
    if not (l1.z < t.x and t.z < l2.x and l2.z < d <= l2.z + WAIT):  # W2, W6
        return False
    if int(rank[t.x] - rank[l1.x]) < LEG_KEPT or int(rank[l2.x] - rank[t.x]) < LEG_KEPT:  # W3
        return False
    pierce = first_low_below(lo, l1.z + 1, l1.level)
    return l2.level >= l1.level and (pierce is None or pierce > d)  # W4


def _legs_and_level(lo: F, rank: NDArray[np.int64], l1: Struct, t: Struct, l2: Struct, until: int) -> bool:
    """W3 and W4 up to ``until`` (W9 checks these without a breakout day)."""
    if int(rank[t.x] - rank[l1.x]) < LEG_KEPT or int(rank[l2.x] - rank[t.x]) < LEG_KEPT:
        return False
    pierce = first_low_below(lo, l1.z + 1, l1.level)
    return l2.level >= l1.level and (pierce is None or pierce > until)


def w_bottom(
    lo: F, c: F, valid: B, bots: list[Struct], tps: list[Struct], rank: NDArray[np.int64], stats: Counter[str] | None = None
) -> tuple[dict[int, tuple[float, ...]], set[int], set[int]]:
    """W1-W9: events day -> (L1.x, L1.z, T.x, T.z, L2.x, L2.z, neckline); unknown days (W7, W9); all breakout days.

    W8: on a day with several chains, the T confirmed last wins, then the L2 confirmed last,
    then the L1 confirmed last, among chains whose bars are all valid (W7).
    """
    events: dict[int, tuple[float, ...]] = {}
    gapped: set[int] = set()
    breakouts: set[int] = set()
    settled: set[int] = set()  # T (by z) that produced an event or a W7 unknown on its breakout day
    for t in sorted(tps, key=lambda s: -s.z):
        d = _breakout(c, t)
        if d is None:
            continue
        breakouts.add(d)
        if d in events:
            continue
        found_gap = False
        for l2 in sorted(bots, key=lambda s: -s.z):
            for l1 in sorted(bots, key=lambda s: -s.z):
                if not _chain_ok(lo, rank, l1, t, l2, d):
                    continue
                if all_valid(valid, l1.x, d):
                    events[d] = (float(l1.x), float(l1.z), float(t.x), float(t.z), float(l2.x), float(l2.z), t.level)
                    break
                found_gap = True
            if d in events:
                break
        if d in events or found_gap:
            settled.add(t.z)
            if d not in events:
                gapped.add(d)
    deadline_unknown: set[int] = set()
    n = len(c)
    for t in tps:  # W9: a chain that reached its 60-session deadline with no breakout but has a missing bar
        if t.z in settled:
            continue
        d = _breakout(c, t)
        l1s = sorted((s for s in bots if s.z < t.x), key=lambda s: -s.z)
        for l2 in [s for s in bots if s.x > t.z][:10]:
            deadline = l2.z + WAIT
            if deadline >= n or (d is not None and d <= deadline):
                continue
            hit = next((l1 for l1 in l1s if _legs_and_level(lo, rank, l1, t, l2, deadline)), None)
            if hit is None:
                continue
            if not all_valid(valid, hit.x, deadline):
                deadline_unknown.add(deadline)
                continue
            break
    if stats is not None:  # how often W8 had to choose: days with more than one complete chain
        for d in events:
            chains = sum(
                1 for t in tps if _breakout(c, t) == d for l2 in bots for l1 in bots if _chain_ok(lo, rank, l1, t, l2, d) and all_valid(valid, l1.x, d)
            )
            stats["LW_days_with_several_chains"] += chains > 1
    return events, (gapped | deadline_unknown) - set(events), breakouts


LS_ID = "LS_bottom_after_decline"
LP_ID = "LP_uptrend_pullback"


def view(h: F, lo: F, c: F, atr: F, sma60: F, sma240: F, valid: B) -> dict[str, Any]:
    """Everything the formulas decide for one symbol, in the shape measure.py compares."""
    bots = bottoms(h, lo, atr, valid)
    tps = tops(h, lo, atr, valid)
    rank = kept_rank(kept_mask(h, lo, valid))
    kinds = {s.z: ls_lp(s, lo, c, sma60, valid) for s in bots}
    two: dict[Key, tuple[float, ...]] = {}
    two_unknown: set[Key] = set()
    stats: Counter[str] = Counter()
    for side in ("bottom", "top"):
        ev, unk = two_b(side, h, lo, c, atr, sma240, valid, bots, tps, rank, stats)
        two.update(ev)
        two_unknown |= unk
    lw, lw_unknown, _ = w_bottom(lo, c, valid, bots, tps, rank, stats)
    return {
        "bottoms": {(s.x, s.y, s.z, s.level) for s in bots},
        "tops": {(s.x, s.y, s.z, s.level) for s in tps},
        "invalid": {
            **{("bottom", s.z): first_close_beyond(c, s.z + 1, s.level, True) for s in bots},
            **{("top", s.z): first_close_beyond(c, s.z + 1, s.level, False) for s in tps},
        },
        "ls": {z for z, k in kinds.items() if k == "LS"},
        "lp": {z for z, k in kinds.items() if k == "LP"},
        "rows_unknown": {(LS_ID, z) for z, k in kinds.items() if k == "unknown_both"}
        | {(LP_ID, z) for z, k in kinds.items() if k in ("unknown_both", "unknown_lp")},
        "two_b": two,
        "two_b_unknown": two_unknown,
        "lw": lw,
        "lw_unknown": lw_unknown,
        "stats": stats,
    }
