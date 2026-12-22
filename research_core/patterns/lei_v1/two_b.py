"""Lei 2B (card 2B v0.2), a combination pattern built from landmarks; the top 2B is the exact mirror.

Source (老雷〈2B結構〉 02:14-08:17 and 〈頂底構造〉 16:31-17:12, per the 12/22 hand-over; the videos
were not re-opened here): after a move, a pullback, a new extreme past landmark A and a quick turn
back; A and C both need a landmark, and the bounce B must not form a complete reverse landmark. A
variant comes close to A without crossing it. The 2B is small relative to the move before it.

Bottom view:
  A = a confirmed bottom landmark (raw), level a = Low[A.x], known at A.z.
  Crossing (typical) case: C = the first bar after A.z whose Low is below a (intraday is enough).
  Near-A variant: no bar below a yet, and C = the first later bottom landmark whose level is in
  [a, a + 0.5 x ATR14(A.x)] (the 0.5 is a proxy); the event is that landmark's confirmation.
  B = the bar with the highest High from A.z+1 to C-1 (latest on ties).
  Rules: `rebound` B.High - a >= 1.5 x ATR14(A.x) (proxy); `bc_window` C - B <= n_BC in 3/5/10
  sessions (proxy for the video's "quick"); shape `b_reverse_wave` (strict: no top landmark that
  shares no bar with A, `start > A.z`, is confirmed before C) or `bounce_too_long` (loose: A.x -> B
  spans at most 8 kept bars, proxy). Crossing only: `reclaim_window`, the first close above a
  within C+1..C+n_CA, n_CA in 2/3/5 sessions (proxy, the fast reclaim).
Flavors recorded as separate columns: `_cmark` also needs C's own bottom landmark (the first one
whose extreme is at or after C) confirmed by C + n_CA, the event day being the later of the
reclaim and that confirmation; `_dev` needs Close[C] <= 0.5 x SMA240[C] (a second-hand rule, not the
video's). Every event also records the move before A (`prior_move_atr`: highest High of the 60
sessions ending at A.x minus a, in ATR) and `swing_ratio` = rebound / that move; the video's "about a
fifth" is a loose reference, so it is recorded, not gated.

A missing or invalid bar from C+1 up to the decision (reclaim, landmark confirmation or deadline)
makes the case unknown (state -1) on the first missing bar itself, never stitched over; a missing
bar between A.x and C drops the case. When several A's give the same subtype and day the most
recent A wins (proxy). A near miss is a crossing candidate with exactly one rule false (decision day
= the reclaim close, or C + n_CA when there is none).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from research_core.patterns.lei_v1.structure import Structure, StructureSet, find_structures
from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan, finish_scan

REBOUND_ATR = 1.5
NEAR_A_ATR = 0.5
LOOSE_MAX_KEPT_BARS = 8
DEVIATION_MAX_RATIO = 0.5
PRIOR_SESSIONS = 60
BC_GRID = (3, 5, 10)
CA_GRID = (2, 3, 5)
MODES = ("strict", "loose")
GAP = -3  # a decision code: a bar is missing before the decision
UNDECIDED = -2  # a decision code: the data ends before the deadline


def subtype_id(side: str, mode: str, n_bc: int, n_ca: int, deviation: bool = False, cmark: bool = False) -> str:
    return f"2B_{side}_{mode}_bc{n_bc}_ca{n_ca}" + ("_dev" if deviation else "") + ("_cmark" if cmark else "")


def near_subtype_id(side: str, mode: str, n_bc: int) -> str:
    return f"2B_{side}_near_{mode}_bc{n_bc}"


def _flavors(side: str) -> tuple[tuple[bool, bool], ...]:
    return ((False, False), (False, True), (True, False), (True, True)) if side == "bottom" else ((False, False), (False, True))


def subtype_ids(side: str) -> tuple[str, ...]:
    cross = tuple(subtype_id(side, m, bc, ca, dev, cm) for m in MODES for bc in BC_GRID for ca in CA_GRID for dev, cm in _flavors(side))
    return cross + tuple(near_subtype_id(side, m, bc) for m in MODES for bc in BC_GRID)


def pattern_id(side: str) -> str:
    return f"LEI_2B_{side.upper()}"


@dataclass(frozen=True)
class Candidate2B:
    a: Structure
    near: bool  # True: the near-A variant (C is a landmark that did not cross A)
    c: int
    b: int
    rebound_atr: float
    reverse_wave: bool
    kept_bounce: int
    recover: tuple[int, ...]  # crossing only, per n_CA = 2, 3, 5: reclaim close (-1 none in window; -2 not decidable yet; -3 a bar is missing first)
    gap_day: tuple[int, ...]  # for -3 only: the first missing bar after C, the day the unknown is written on (else -1)
    cmark: tuple[int, ...]  # same codes for the `_cmark` flavor: the event day when C's landmark is also confirmed in time
    cmark_gap: tuple[int, ...]
    c_mark: Structure | None  # C's own landmark (the first own-side landmark whose extreme is at or after C)
    deviation: bool
    prior_move_atr: float | None
    gapped: bool = False  # only with `keep_unknown`: a missing bar lies between A and C


def _views(bars: Bars, side: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(far, near, close) seen from `side`; missing or invalid rows are masked, so a bad row's prices decide nothing."""
    valid = np.diff(bars.invalid_prefix) == 0
    h, low, c = (np.where(valid, bars.values(name), np.nan) for name in ("High", "Low", "Close"))
    return (h, low, c) if side == "bottom" else (-low, -h, -c)


def _first_missing(bars: Bars, start: int) -> int:
    prefix = bars.invalid_prefix
    return int(np.searchsorted(prefix, prefix[start], side="right")) - 1


def _decide(bars: Bars, c: int, n_ca: int, hit: int | None) -> tuple[int, int]:
    """(code, gap day) for a decision that needs bars C+1..hit valid, or C+1..C+n_CA when hit is None."""
    n = len(bars)
    stop = min(c + n_ca, n - 1)
    last_needed = hit if hit is not None else stop
    if last_needed > c and not bars.complete(c + 1, last_needed):
        return GAP, _first_missing(bars, c + 1)
    if hit is not None:
        return hit, -1
    return (-1 if c + n_ca <= n - 1 else UNDECIDED), -1


def _common(bars: Bars, ss: StructureSet, side: str, a: Structure, c: int) -> tuple[int, float, bool, int, float | None] | None:
    hi, lo, _ = _views(bars, side)
    sign = 1.0 if side == "bottom" else -1.0
    level = sign * a.level
    window = hi[a.z + 1 : c]  # only bars after A's confirmation: the landmark's own range is not a rebound
    if not np.isfinite(window).any():
        return None
    b = a.z + 1 + int(len(window) - 1 - np.nanargmax(window[::-1]))
    atr = a.atr if a.atr > 0 else float("nan")  # without ATR14 the rebound is unknown, not zero
    other = ss.tops if side == "bottom" else ss.bottoms
    reverse_wave = any(s.start > a.z and s.z < c for s in other)
    first = a.x - PRIOR_SESSIONS + 1
    prior = None
    if first >= 0 and bars.complete(first, a.x):
        prior = round(float(hi[first : a.x + 1].max() - level) / atr, 3) if np.isfinite(atr) else None
    return b, (float(hi[b]) - level) / atr, reverse_wave, int(ss.kept_rank[b] - ss.kept_rank[a.x]), prior


def find_candidates(bars: Bars, ss: StructureSet, side: str, *, keep_unknown: bool = False) -> list[Candidate2B]:
    """Every A-B-C candidate of one side, before the rules are applied.

    `keep_unknown` also returns the candidates whose rules cannot all be measured, for a caller that
    reports them as unknown: A without ATR14 (`rebound_atr` is nan) and a missing bar between A and C
    (`gapped`). `scan` below keeps leaving them out, so its columns are unchanged.
    """
    hi, lo, cl = _views(bars, side)
    sma240 = bars.values("SMA240")
    own = ss.bottoms if side == "bottom" else ss.tops
    by_x = sorted(own, key=lambda s: s.x)
    sign = 1.0 if side == "bottom" else -1.0
    result: list[Candidate2B] = []
    for a in own:
        has_atr = bool(np.isfinite(a.atr) and a.atr > 0)
        if not has_atr and not keep_unknown:
            continue  # no ATR14 yet: the rebound cannot be measured
        level = sign * a.level
        beyond = np.flatnonzero(lo[a.z + 1 :] < level)
        cross = a.z + 1 + int(beyond[0]) if beyond.size else None
        # Near-A variant: the first later own landmark inside [a, a + 0.5 ATR], before any bar crosses a.
        for mark in by_x:
            if mark.x <= a.z or (cross is not None and mark.x >= cross):
                continue
            gap = sign * mark.level - level
            gapped = not bars.complete(a.x, mark.z)
            if gap >= 0 and (not has_atr or gap <= NEAR_A_ATR * a.atr) and (keep_unknown or not gapped):
                common = _common(bars, ss, side, a, mark.x)
                if common is not None:
                    b, rebound, reverse, kept, prior = common
                    result.append(Candidate2B(a, True, mark.x, b, rebound, reverse, kept, (), (), (), (), mark, False, prior, gapped))
                break
        if cross is None:
            continue
        c = cross
        gapped = not bars.complete(a.x, c)
        if c - a.x < 2 or (gapped and not keep_unknown):
            continue
        common = _common(bars, ss, side, a, c)
        if common is None:
            continue
        b, rebound, reverse, kept, prior = common
        c_mark = next((s for s in by_x if s.x >= c), None)
        if c_mark is not None and not sign * c_mark.level < level:
            c_mark = None
        recover, gap_day, cmark, cmark_gap = [], [], [], []
        for n_ca in CA_GRID:
            stop = min(c + n_ca, len(bars) - 1)
            hits = np.flatnonzero(cl[c + 1 : stop + 1] > level)
            code, gap = _decide(bars, c, n_ca, c + 1 + int(hits[0]) if hits.size else None)
            recover.append(code)
            gap_day.append(gap)
            if code < 0:
                cmark.append(code)
                cmark_gap.append(gap)
                continue
            in_time = c_mark is not None and c_mark.z <= c + n_ca
            code2, gap2 = _decide(bars, c, n_ca, max(code, c_mark.z) if in_time and c_mark is not None else None)
            cmark.append(code2)
            cmark_gap.append(gap2)
        deviation = side == "bottom" and bool(np.isfinite(sma240[c]) and bars.values("Close")[c] <= DEVIATION_MAX_RATIO * sma240[c])
        result.append(
            Candidate2B(
                a, False, c, b, rebound, reverse, kept, tuple(recover), tuple(gap_day), tuple(cmark), tuple(cmark_gap), c_mark, deviation, prior, gapped
            )
        )
    return result


def _rules(base: Candidate2B, mode: str, n_bc: int, i_ca: int | None) -> dict[str, bool]:
    shape = {"strict": ("b_reverse_wave", not base.reverse_wave), "loose": ("bounce_too_long", base.kept_bounce <= LOOSE_MAX_KEPT_BARS)}[mode]
    rules = {"rebound": base.rebound_atr >= REBOUND_ATR, "bc_window": base.c - base.b <= n_bc, shape[0]: shape[1]}
    if i_ca is not None:
        rules["reclaim_window"] = base.recover[i_ca] >= 0
    return rules


def _event(side: str, sid: str, base: Candidate2B, day: int, bars: Bars) -> DetectorEvent:
    a = base.a
    hi, lo, _ = _views(bars, side)
    sign = 1.0 if side == "bottom" else -1.0
    extreme = sign * float(hi[base.b])
    c_price = sign * float(lo[base.c])
    prior = base.prior_move_atr
    mark = base.c_mark if base.c_mark is not None and base.c_mark.z <= day else None  # never a confirmation that comes later
    details = (
        ("a_x", a.x), ("a_z", a.z), ("a_level", a.level), ("b", base.b), ("b_price", extreme), ("c", base.c), ("c_price", c_price),
        ("variant", "near_a" if base.near else "cross"), ("rebound_atr", round(base.rebound_atr, 3)), ("kept_bounce", base.kept_bounce),
        ("reverse_wave", base.reverse_wave), ("c_mark_x", mark.x if mark else None), ("c_mark_z", mark.z if mark else None),
        ("prior_move_atr", prior), ("swing_ratio", round(base.rebound_atr / prior, 3) if prior else None), ("reclaim", day),
    )  # fmt: skip
    return DetectorEvent(pattern_id(side), sid, day, a.start, a.level, c_price if side == "bottom" else extreme, c_price, details)


def scan(bars: Bars, side: str = "bottom", structures: StructureSet | None = None) -> DetectorScan:
    ss = find_structures(bars) if structures is None else structures
    ids = subtype_ids(side)
    states = np.zeros((len(bars), len(ids)), dtype=np.int8)
    best: dict[tuple[str, int], tuple[int, DetectorEvent]] = {}
    bases = find_candidates(bars, ss, side)

    def keep(sid: str, day: int, base: Candidate2B) -> None:
        key = (sid, day)
        if key not in best or best[key][0] < base.a.z:
            best[key] = (base.a.z, _event(side, sid, base, day, bars))

    for base in bases:
        for mode in MODES:
            for n_bc in BC_GRID:
                if base.near:
                    if all(_rules(base, mode, n_bc, None).values()) and base.c_mark is not None:
                        keep(near_subtype_id(side, mode, n_bc), base.c_mark.z, base)
                    continue
                for i_ca, n_ca in enumerate(CA_GRID):
                    if not all(_rules(base, mode, n_bc, i_ca).values()):
                        continue
                    for dev, cm in _flavors(side):
                        if dev and not base.deviation:
                            continue
                        day = base.cmark[i_ca] if cm else base.recover[i_ca]
                        if day >= 0:
                            keep(subtype_id(side, mode, n_bc, n_ca, dev, cm), day, base)
    events = []
    for (sid, day), (_, event) in best.items():
        states[day, ids.index(sid)] = 1
        events.append(event)
    unknown: list[tuple[str, int, str]] = []
    for base in bases:
        if base.near:
            continue
        for i_ca, n_ca in enumerate(CA_GRID):
            for mode in MODES:
                for n_bc in BC_GRID:
                    others = {k: v for k, v in _rules(base, mode, n_bc, i_ca).items() if k != "reclaim_window"}
                    if not all(others.values()):
                        continue  # already false whatever the missing bar was
                    for dev, cm in _flavors(side):
                        code, day = (base.cmark[i_ca], base.cmark_gap[i_ca]) if cm else (base.recover[i_ca], base.gap_day[i_ca])
                        if code != GAP or (dev and not base.deviation):
                            continue
                        sid = subtype_id(side, mode, n_bc, n_ca, dev, cm)
                        if states[day, ids.index(sid)] != 0:
                            continue
                        states[day, ids.index(sid)] = -1
                        unknown.append((sid, day, "missing_or_invalid_bar_between_c_and_reclaim"))
    return finish_scan(pattern_id(side), ids, states, events, unknown)


def near_misses(bars: Bars, side: str = "bottom", structures: StructureSet | None = None, *, n_bc: int = 5, n_ca: int = 3) -> list[NearMiss]:
    """Exactly-one-rule failures of the crossing case for one grid cell (default 5/3), strict and loose, plain flavor."""
    ss = find_structures(bars) if structures is None else structures
    i_ca = CA_GRID.index(n_ca)
    out: list[NearMiss] = []
    for base in find_candidates(bars, ss, side):
        if base.near or base.recover[i_ca] in (UNDECIDED, GAP):  # not decidable yet, or a missing bar: never a negative example
            continue
        for mode in MODES:
            rules = _rules(base, mode, n_bc, i_ca)
            failed = [name for name, ok in rules.items() if not ok]
            if len(failed) != 1:
                continue
            day = base.c + n_ca if failed[0] == "reclaim_window" else base.recover[i_ca]
            sid = subtype_id(side, mode, n_bc, n_ca)
            out.append(NearMiss(pattern_id(side), sid, day, failed[0], base.a.start, _event(side, sid, base, day, bars).details))
    return sorted(out, key=lambda m: (m.decision_day, m.subtype_id))
