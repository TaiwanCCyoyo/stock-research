"""Lei 2B (card 2B v0.1): break of a confirmed structure's extreme and a quick reclaim.

Bottom view (the top 2B is the exact mirror, with highs and lows swapped):
  A = a confirmed bottom structure's level (X's Low), known at its `z`.
  C = the first bar after A's `z` whose Low is below A's level (an intraday break is enough;
      A is not invalidated by C's own close).
  B = the bar with the highest High from A.z+1 to C-1 (after A's confirmation; latest on ties).
  Rules: rebound B.High - A >= 1.5 * ATR14 at A.x, measured only over those later bars (`rebound`); C within n_BC bars of B
  (`bc_window`, n_BC in 3/5/10); the first close above A within C+1..C+n_CA (`reclaim_window`,
  n_CA in 2/3/5), where every bar from C+1 up to the reclaim (or up to the deadline when there is none)
  must be valid: a missing or invalid bar there makes the case unknown (state -1), never stitched over;
  B is not a structure: strict = no confirmed top structure inside A..C
  (`b_is_structure`), loose = the rebound A.x -> B spans at most 8 kept bars (`bounce_too_long`).
  Event day = the reclaim close. Bottom variants also have a deviation flavor: the close at C
  is at most 0.5 * SMA240 (`deviation`). When several A's give the same subtype/day the most
  recent A wins. An unknown (missing bar after C) is written on the first missing bar itself, a date fixed
  as soon as that bar exists, so adding later bars never moves or rewrites an already decided day.
  A near miss is a candidate with exactly one rule false (decision day = the
  reclaim close, or C + n_CA when there is none).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from research_core.patterns.lei_v1.structure import Structure, StructureSet, find_structures
from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan, finish_scan

REBOUND_ATR = 1.5
LOOSE_MAX_KEPT_BARS = 8
DEVIATION_MAX_RATIO = 0.5
BC_GRID = (3, 5, 10)
CA_GRID = (2, 3, 5)
MODES = ("strict", "loose")
_GAP = -3


def subtype_id(side: str, mode: str, n_bc: int, n_ca: int, deviation: bool = False) -> str:
    return f"2B_{side}_{mode}_bc{n_bc}_ca{n_ca}" + ("_dev" if deviation else "")


def subtype_ids(side: str) -> tuple[str, ...]:
    flavors = (False, True) if side == "bottom" else (False,)
    return tuple(subtype_id(side, m, bc, ca, dev) for m in MODES for bc in BC_GRID for ca in CA_GRID for dev in flavors)


def pattern_id(side: str) -> str:
    return f"LEI_2B_{side.upper()}"


@dataclass(frozen=True)
class _Base:
    a: Structure
    c: int
    b: int
    rebound_atr: float
    top_inside: bool
    kept_bounce: int
    recover: tuple[int, ...]  # reclaim close for n_CA = 2, 3, 5 (-1 none within n_CA; -2 not decidable yet; -3 a bar is missing first)
    gap_day: tuple[int, ...]  # for -3 only: the first missing bar after C, the day the unknown is written on (else -1)
    deviation: bool


def _views(bars: Bars, side: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    h, low, c = (bars.values(name) for name in ("High", "Low", "Close"))
    return (h, low, c) if side == "bottom" else (-low, -h, -c)


def _bases(bars: Bars, ss: StructureSet, side: str) -> list[_Base]:
    hi, lo, cl = _views(bars, side)
    n = len(bars)
    sma240 = bars.values("SMA240")
    own = ss.bottoms if side == "bottom" else ss.tops
    other = ss.tops if side == "bottom" else ss.bottoms
    sign = 1.0 if side == "bottom" else -1.0
    result: list[_Base] = []
    for a in own:
        level = sign * a.level
        beyond = np.flatnonzero(lo[a.z + 1 :] < level)
        if not beyond.size:
            continue
        c = a.z + 1 + int(beyond[0])
        if c - a.x < 2 or not bars.complete(a.x, c):
            continue
        window = hi[a.z + 1 : c]  # only bars after A's confirmation: the structure's own range is not a rebound
        if not len(window):
            continue
        b = a.z + 1 + int(len(window) - 1 - np.argmax(window[::-1]))
        recover = []
        gap_day = []
        for n_ca in CA_GRID:
            stop = min(c + n_ca, n - 1)
            hits = np.flatnonzero(cl[c + 1 : stop + 1] > level)
            reclaim = c + 1 + int(hits[0]) if hits.size else None
            # every bar after C up to the reclaim (or the whole available deadline window) must be valid
            last_needed = reclaim if reclaim is not None else stop
            if last_needed > c and not bars.complete(c + 1, last_needed):
                recover.append(_GAP)
                prefix = bars.invalid_prefix
                gap_day.append(int(np.searchsorted(prefix, prefix[c + 1], side="right")) - 1)  # first missing bar from C+1
                continue
            gap_day.append(-1)
            if reclaim is not None:
                recover.append(reclaim)
            else:
                recover.append(-1 if c + n_ca <= n - 1 else -2)  # -2: not decidable yet
        top_inside = any(s.x > a.x and s.z < c for s in other)
        deviation = side == "bottom" and bool(np.isfinite(sma240[c]) and bars.values("Close")[c] <= DEVIATION_MAX_RATIO * sma240[c])
        result.append(
            _Base(a, c, b, (float(hi[b]) - level) / a.atr, top_inside, int(ss.kept_rank[b] - ss.kept_rank[a.x]), tuple(recover), tuple(gap_day), deviation)
        )
    return result


def _rules(base: _Base, mode: str, n_bc: int, i_ca: int) -> dict[str, bool]:
    shape = {"strict": ("b_is_structure", not base.top_inside), "loose": ("bounce_too_long", base.kept_bounce <= LOOSE_MAX_KEPT_BARS)}[mode]
    return {
        "rebound": base.rebound_atr >= REBOUND_ATR,
        "bc_window": base.c - base.b <= n_bc,
        "reclaim_window": base.recover[i_ca] >= 0,
        shape[0]: shape[1],
    }


def _event(side: str, sid: str, base: _Base, day: int, bars: Bars) -> DetectorEvent:
    a = base.a
    hi, lo, _ = _views(bars, side)
    sign = 1.0 if side == "bottom" else -1.0
    level = a.level
    details = (
        ("a_x", a.x), ("a_z", a.z), ("a_level", level), ("b", base.b), ("b_price", sign * float(hi[base.b])), ("c", base.c),
        ("c_price", sign * float(lo[base.c])), ("rebound_atr", round(base.rebound_atr, 3)), ("kept_bounce", base.kept_bounce),
        ("top_inside" if side == "bottom" else "bottom_inside", base.top_inside), ("reclaim", day),
    )  # fmt: skip
    extreme = sign * float(hi[base.b])
    c_price = sign * float(lo[base.c])
    return DetectorEvent(pattern_id(side), sid, day, a.x, level, c_price if side == "bottom" else extreme, c_price, details)


def scan(bars: Bars, side: str = "bottom", structures: StructureSet | None = None) -> DetectorScan:
    ss = find_structures(bars) if structures is None else structures
    ids = subtype_ids(side)
    states = np.zeros((len(bars), len(ids)), dtype=np.int8)
    best: dict[tuple[str, int], tuple[int, DetectorEvent]] = {}
    for base in _bases(bars, ss, side):
        for mode in MODES:
            for n_bc in BC_GRID:
                for i_ca, n_ca in enumerate(CA_GRID):
                    if not all(_rules(base, mode, n_bc, i_ca).values()):
                        continue
                    day = base.recover[i_ca]
                    for dev in (False, True) if side == "bottom" else (False,):
                        if dev and not base.deviation:
                            continue
                        sid = subtype_id(side, mode, n_bc, n_ca, dev)
                        key = (sid, day)
                        if key not in best or best[key][0] < base.a.z:
                            best[key] = (base.a.z, _event(side, sid, base, day, bars))
    events = []
    for (sid, day), (_, event) in best.items():
        states[day, ids.index(sid)] = 1
        events.append(event)
    unknown: list[tuple[str, int, str]] = []
    for base in _bases(bars, ss, side):
        for i_ca, n_ca in enumerate(CA_GRID):
            if base.recover[i_ca] != _GAP:
                continue
            day = base.gap_day[i_ca]  # the first missing bar: fixed once seen, so later data never moves it
            for mode in MODES:
                for n_bc in BC_GRID:
                    others = {k: v for k, v in _rules(base, mode, n_bc, i_ca).items() if k != "reclaim_window"}
                    if not all(others.values()):
                        continue  # already false whatever the missing bar was
                    for dev in (False, True) if side == "bottom" else (False,):
                        sid = subtype_id(side, mode, n_bc, n_ca, dev)
                        if (dev and not base.deviation) or states[day, ids.index(sid)] != 0:
                            continue
                        states[day, ids.index(sid)] = -1
                        unknown.append((sid, day, "missing_or_invalid_bar_between_c_and_reclaim"))
    return finish_scan(pattern_id(side), ids, states, events, unknown)


def near_misses(bars: Bars, side: str = "bottom", structures: StructureSet | None = None, *, n_bc: int = 5, n_ca: int = 3) -> list[NearMiss]:
    """Exactly-one-rule failures for one grid cell (default 5/3), strict and loose, plain flavor."""
    ss = find_structures(bars) if structures is None else structures
    i_ca = CA_GRID.index(n_ca)
    out: list[NearMiss] = []
    for base in _bases(bars, ss, side):
        if base.recover[i_ca] in (-2, _GAP):  # not decidable yet, or a missing bar: never a negative example
            continue
        for mode in MODES:
            rules = _rules(base, mode, n_bc, i_ca)
            failed = [name for name, ok in rules.items() if not ok]
            if len(failed) != 1:
                continue
            day = base.c + n_ca if failed[0] == "reclaim_window" else base.recover[i_ca]
            sid = subtype_id(side, mode, n_bc, n_ca)
            out.append(NearMiss(pattern_id(side), sid, day, failed[0], base.a.x, _event(side, sid, base, day, bars).details))
    return sorted(out, key=lambda m: (m.decision_day, m.subtype_id))
