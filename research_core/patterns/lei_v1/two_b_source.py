"""2B closest to the video (card v0.3): one fixed main version, three fixed alternatives and the near-A variant.

Source (老雷〈2B結構〉 02:14-08:17 and 〈頂底構造〉 16:31-17:12, per the 12/22 hand-over; the videos were
not re-opened here): a large or accelerating move, a pullback, a new extreme and a quick turn back;
A and C are both landmarks and B does not form a complete reverse structure; the 2B is much smaller than
the move before it ("about a fifth" is a loose reference). `two_b.py` (v0.2) keeps the older columns,
which record the move before A without using it; they stay as the comparison.

Bottom view (the top 2B is the exact mirror). A, B, C, the reclaim and C's landmark are the v0.2 ones
(`two_b.find_candidates`), read at one fixed cell: C - B <= 5 sessions, reclaim and C's landmark
within C + 3. The event day is the later of the reclaim close and C's landmark confirmation.

Shape of the bounce (`b_state`, known before C) keeps three things apart:
  `complete_leg`      a complete leg (`legs.py`) runs from A up to a top confirmed before C: that is
                      W territory, not a 2B;
  `landmark_only`     a top landmark that shares no bar with A but is not joined to A by a leg;
  `shares_bars`       only top landmarks that share a bar with A;
  `none`              no top landmark confirmed before C.
The main version rejects the first two, exactly the v0.2 strict rule.

The move before A (`prior_move`): among the complete down legs into A (`legs.py`), the one that starts
highest and is still one trend, meaning that no rise inside it (a Low to a later High, between its top and
A) is larger than 1/3 of its height. The same 1/3 then asks whether the 2B's own bounce r = High[B] - Low[A]
is as small as those: a 2B that is only one more small counter-move of the trend passes, a bounce that
would have ended the trend does not. A leg into A never reaches past a Low below A's. The search uses no
day after A and no lookback length. This selection is our reading: the video does not say where "the move
before" starts, and a long flat stretch before A can still belong to it (`accel` is the check for that).
  none         the bars back to the last Low below A's were all observed and no such leg exists (a
               proven "no valid prior move").
  open-ended   the search met a missing bar or the first bar of the data. More history could only add
               a higher start, so the ratios below are upper bounds: a ratio that already passes is
               proven, one that fails is unknown.

Columns per side (all need the shape above, bounce >= 1.5 x ATR14 at A):
  `main`   swing ratio r / height of the prior leg <= 1/3
  `amp5`   swing ratio <= 1/5
  `time3`  main, and sessions A..C <= 1/3 of the sessions of the prior leg
  `accel`  main, and more than half of the prior leg's height came after its middle session
           (the close of the middle session has not covered half of it)
  `near`   the near-A variant (C stays within 0.5 x ATR14 of A without crossing it) with the main ratio
1/3, 1/5, 5, 3, 1.5 and 0.5 are research proxies, fixed before any market result was read. There is no separate "large move" number: bounce and
ratio together already force the prior leg to at least 4.5 ATR.

States: 1 true, 0 proven false, -1 unknown with its reason. When several A's give one column and day,
a true one wins over an unknown one, then the most recent A.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from research_core.patterns.lei_v1 import two_b
from research_core.patterns.lei_v1.legs import Leg, Legs
from research_core.patterns.lei_v1.structure import Structure, StructureSet, find_structures
from research_core.patterns.lei_v1.two_b import Candidate2B
from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan, FloatArray, finish_scan

N_BC = 5
N_CA = 3
MAIN_RATIO = 1 / 3
SMALL_RATIO = 1 / 5
TIME_RATIO = 1 / 3
VERSIONS = ("main", "amp5", "time3", "accel", "near")
GATES = {"main": ("swing",), "amp5": ("swing5",), "time3": ("swing", "time"), "accel": ("swing", "accel"), "near": ("swing",)}
OPEN_ENDED = ("missing_bar", "data_start")
_I_CA = two_b.CA_GRID.index(N_CA)


def subtype_id(side: str, version: str) -> str:
    return f"2BS_{side}_{version}"


def subtype_ids(side: str) -> tuple[str, ...]:
    return tuple(subtype_id(side, version) for version in VERSIONS)


def pattern_id(side: str) -> str:
    return f"LEI_2B_SOURCE_{side.upper()}"


@dataclass(frozen=True)
class PriorMove:
    leg: Leg | None
    stop: str  # why the search back ended: "lower_low", "missing_bar", "data_start"
    accelerated: bool | None

    @property
    def open_ended(self) -> bool:
        return self.stop in OPEN_ENDED


def prior_move(bars: Bars, legs: Legs, a: Structure) -> PriorMove:
    """The highest-starting complete leg into A with no counter-move over 1/3 of its height; reads no bar after A."""
    near, far = legs.toward(a.side)
    before = near[: a.x]
    ends = np.flatnonzero(~(before >= near[a.x]))  # a lower low, or a missing bar (nan compares false)
    first = int(ends[-1]) + 1 if ends.size else 0
    stop = "data_start" if not ends.size else "missing_bar" if np.isnan(before[ends[-1]]) else "lower_low"
    # counter[k]: the largest rise from the near side of a bar i >= first + k to the far side of a later bar, up to A
    later = np.maximum.accumulate(far[first + 1 : a.x + 1][::-1])
    counter = np.maximum.accumulate(later - near[first : a.x][::-1])[::-1]
    best: Leg | None = None
    for leg in legs.into(a):  # most recent start first
        if leg.start.x < first:
            break
        if not leg.complete:
            continue
        inside = counter[leg.start.x + 1 - first]  # the start bar's own near side is not a counter-move
        if inside <= MAIN_RATIO * leg.height and (best is None or leg.height > best.height):
            best = leg
    return PriorMove(best, stop, None if best is None else _accelerated(bars, best, far, near))


def _accelerated(bars: Bars, leg: Leg, far: FloatArray, near: FloatArray) -> bool:
    close = bars.values("Close")[(leg.first_bar + leg.last_bar) // 2]
    middle = close if leg.end.side == "bottom" else -close
    return bool(middle > (far[leg.first_bar] + near[leg.last_bar]) / 2)


@dataclass(frozen=True)
class _Measured:
    base: Candidate2B
    prior: PriorMove
    b_state: str
    bounce: float

    @property
    def swing_ratio(self) -> float | None:
        return None if self.prior.leg is None else self.bounce / self.prior.leg.height

    @property
    def time_ratio(self) -> float | None:
        return None if self.prior.leg is None else (self.base.c - self.base.a.x) / self.prior.leg.sessions

    def gate(self, name: str) -> bool | None:
        """True or False when proven, None when more history could change the answer."""
        if self.prior.leg is None:
            return None if self.prior.open_ended else False
        if name == "accel":
            return None if self.prior.open_ended else self.prior.accelerated
        ratio, limit = {"swing": (self.swing_ratio, MAIN_RATIO), "swing5": (self.swing_ratio, SMALL_RATIO), "time": (self.time_ratio, TIME_RATIO)}[name]
        assert ratio is not None
        if ratio <= limit:
            return True
        return None if self.prior.open_ended else False

    def shape_rules(self) -> dict[str, bool | None]:
        """The rules on A, B and C known at C, before the reclaim."""
        rebound = self.base.rebound_atr
        return {
            "rebound": bool(rebound >= two_b.REBOUND_ATR) if np.isfinite(rebound) else None,
            "bc_window": self.base.c - self.base.b <= N_BC,
            "b_reverse_wave": self.b_state not in ("complete_leg", "landmark_only"),
        }


def bounce_state(ss: StructureSet, legs: Legs, a: Structure, c: int) -> str:
    others = [s for s in (ss.tops if a.side == "bottom" else ss.bottoms) if s.x > a.x and s.z < c]
    if any(leg.complete for leg in legs.out_of(a, before=c)):
        return "complete_leg"
    if any(s.start > a.z for s in others):
        return "landmark_only"
    return "shares_bars" if others else "none"


def _measure(bars: Bars, ss: StructureSet, legs: Legs, side: str) -> list[_Measured]:
    out = []
    moves: dict[int, PriorMove] = {}
    for base in two_b.find_candidates(bars, ss, side, keep_unknown=True):
        near, far = legs.toward(side)
        bounce = float(far[base.b] - near[base.a.x])
        if base.a.x not in moves:
            moves[base.a.x] = prior_move(bars, legs, base.a)
        out.append(_Measured(base, moves[base.a.x], bounce_state(ss, legs, base.a, base.c), bounce))
    return out


def _details(m: _Measured, day: int, legs: Legs) -> tuple[tuple[str, float | int | bool | str | None], ...]:
    base, a, prior = m.base, m.base.a, m.prior.leg
    side_far, side_near = (legs.high, legs.low) if a.side == "bottom" else (legs.low, legs.high)
    mark = base.c_mark if base.c_mark is not None and base.c_mark.z <= day else None  # never a confirmation that comes later
    reclaim = base.recover[_I_CA] if not base.near else -1
    return (
        ("a_x", a.x), ("a_z", a.z), ("a_level", a.level), ("b", base.b), ("b_price", float(side_far[base.b])), ("b_state", m.b_state),
        ("c", base.c), ("c_price", float(side_near[base.c])), ("c_mark_x", mark.x if mark else None), ("c_mark_z", mark.z if mark else None),
        ("variant", "near_a" if base.near else "cross"), ("reclaim", reclaim if 0 <= reclaim <= day else None),
        ("rebound_atr", round(base.rebound_atr, 3) if np.isfinite(base.rebound_atr) else None),
        ("prior_x", prior.start.x if prior else None), ("prior_z", prior.start.z if prior else None), ("prior_level", prior.start.level if prior else None),
        ("prior_atr", round(prior.height / a.atr, 3) if prior and a.atr > 0 else None), ("prior_sessions", prior.sessions if prior else None),
        ("swing_ratio", round(m.swing_ratio, 4) if m.swing_ratio is not None else None),
        ("time_ratio", round(m.time_ratio, 4) if m.time_ratio is not None else None),
        ("prior_accelerated", m.prior.accelerated), ("prior_stop", m.prior.stop), ("prior_open_ended", m.prior.open_ended),
    )  # fmt: skip


def _event(side: str, version: str, m: _Measured, day: int, legs: Legs) -> DetectorEvent:
    details = _details(m, day, legs)
    d = dict(details)
    b_price, c_price = float(str(d["b_price"])), float(str(d["c_price"]))
    # same roles as in `two_b`: pivot = A, support = the low edge of the pattern on that day, lower = C
    return DetectorEvent(
        pattern_id(side), subtype_id(side, version), day, m.base.a.start, m.base.a.level, c_price if side == "bottom" else b_price, c_price, details
    )


def _decision(m: _Measured) -> tuple[int, int]:
    """(event day or a negative code of `two_b`, first missing bar for the gap code) of the crossing or near-A candidate."""
    if m.base.near:
        assert m.base.c_mark is not None
        return m.base.c_mark.z, -1
    return m.base.cmark[_I_CA], m.base.cmark_gap[_I_CA]


def scan(bars: Bars, side: str = "bottom", structures: StructureSet | None = None, legs: Legs | None = None) -> DetectorScan:
    ss = find_structures(bars) if structures is None else structures
    book = legs or Legs(bars, ss)
    ids = subtype_ids(side)
    states = np.zeros((len(bars), len(ids)), dtype=np.int8)
    best: dict[tuple[str, int], tuple[int, str]] = {}
    chosen: dict[tuple[str, int], _Measured] = {}
    unknown: dict[tuple[str, int], str] = {}
    for m in _measure(bars, ss, book, side):
        shape = m.shape_rules()
        day, gap_day = _decision(m)
        if any(v is False for v in shape.values()) or (day < 0 and day != two_b.GAP):
            continue
        for version in VERSIONS:
            if (version == "near") != m.base.near:
                continue
            gates = [m.gate(name) for name in GATES[version]]
            if any(g is False for g in gates):
                continue
            sid = subtype_id(side, version)
            if day == two_b.GAP:
                unknown.setdefault((sid, gap_day), "missing_or_invalid_bar_between_c_and_reclaim")
            elif m.base.gapped:
                unknown.setdefault((sid, day), "missing_or_invalid_bar_between_a_and_c")
            elif shape["rebound"] is None:
                unknown.setdefault((sid, day), "atr14_missing_at_a")
            elif any(g is None for g in gates):
                unknown.setdefault((sid, day), f"prior_move_open_ended_{m.prior.stop}")
            elif (sid, day) not in best or best[(sid, day)][0] < m.base.a.z:
                best[(sid, day)] = (m.base.a.z, version)
                chosen[(sid, day)] = m
    events = []
    for (sid, day), m in chosen.items():
        states[day, ids.index(sid)] = 1
        events.append(_event(side, best[(sid, day)][1], m, day, book))
    reasons = []
    for (sid, day), reason in unknown.items():
        if states[day, ids.index(sid)] == 0:
            states[day, ids.index(sid)] = -1
            reasons.append((sid, day, reason))
    return finish_scan(pattern_id(side), ids, states, events, reasons)


def near_misses(bars: Bars, side: str = "bottom", structures: StructureSet | None = None, legs: Legs | None = None) -> list[NearMiss]:
    """Candidates of the main version and of the near-A variant where exactly one rule is proven false and none is unknown.

    `no_prior_move` (no valid move before A) and `swing_too_large` (there is one, but the 2B is not
    small against it) are separate rules. A candidate with a missing bar or an open-ended failure is never listed.
    """
    ss = find_structures(bars) if structures is None else structures
    book = legs or Legs(bars, ss)
    out: list[NearMiss] = []
    for m in _measure(bars, ss, book, side):
        base = m.base
        rules: dict[str, bool | None] = dict(m.shape_rules())
        rules["no_prior_move" if m.prior.leg is None else "swing_too_large"] = m.gate("swing")
        if base.near:
            assert base.c_mark is not None
            day, version = base.c_mark.z, "near"
        else:
            version = "main"
            if base.recover[_I_CA] in (two_b.GAP, two_b.UNDECIDED) or base.cmark[_I_CA] in (two_b.GAP, two_b.UNDECIDED):
                continue
            rules["reclaim_window"] = base.recover[_I_CA] >= 0
            rules["c_not_landmark"] = base.c_mark is not None and base.c_mark.z <= base.c + N_CA
            both = rules["reclaim_window"] and rules["c_not_landmark"]
            day = base.cmark[_I_CA] if both else base.c + N_CA
        failed = [name for name, ok in rules.items() if ok is False]
        if len(failed) != 1 or base.gapped or any(ok is None for ok in rules.values()):
            continue
        out.append(NearMiss(pattern_id(side), subtype_id(side, version), day, failed[0], base.a.start, _details(m, day, book)))
    return sorted(out, key=lambda miss: (miss.decision_day, miss.subtype_id))
