"""Two same-side landmarks with a complete opposite wave between them: W bottom and its mirror, M top.

One implementation serves both so that the M top is the exact mirror of the W bottom: a side's prices
are read through `Legs.toward`, in which that side's landmarks are minima. The rule text is in
`w_bottom.py` and `m_top.py`; the legs come from the shared record in `legs.py`.

`after_breakout` describes what happens to the neckline after an event. It is a separate record:
an event itself never carries anything later than its own day.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from research_core.patterns.lei_v1.legs import Legs
from research_core.patterns.lei_v1.structure import Structure, StructureSet, find_structures, first_break
from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan, FloatArray, finish_scan

WAIT_SESSIONS = 60
MAX_SECOND_TRIED = 10


@dataclass(frozen=True)
class Shape:
    """Names of one side: the first and second turn (`first`, `second` prefixes) around the middle landmark `t`."""

    side: str  # side of the two outer landmarks: "bottom" for W, "top" for M
    pattern_id: str
    subtypes: tuple[str, str]  # (second turn not beyond the first, second turn beyond it)
    first: str
    second: str
    beyond_key: str
    breakout_key: str

    @property
    def sign(self) -> float:
        return 1.0 if self.side == "bottom" else -1.0

    def beyond(self, one: Structure, two: Structure) -> bool:
        return self.sign * two.level < self.sign * one.level

    def subtype_of(self, one: Structure, two: Structure) -> str:
        return self.subtypes[int(self.beyond(one, two))]


def _flags(near: FloatArray, one: Structure, t: Structure, two: Structure, until: int) -> tuple[bool, bool]:
    separate = t.start > one.z and two.start > t.z
    floor = min(near[one.x], near[two.x])
    undercut_free = bool(np.nanmin(near[one.z + 1 : until + 1]) >= floor) if until > one.z else True
    return separate, undercut_free


def _event(shape: Shape, one: Structure, t: Structure, two: Structure, day: int) -> DetectorEvent:
    p, q = shape.first, shape.second
    details = (
        (f"{p}_x", one.x), (f"{p}_z", one.z), (f"{p}_start", one.start), (f"{p}_level", one.level), ("t_x", t.x), ("t_z", t.z), ("t_start", t.start),
        ("neckline", t.level), (f"{q}_x", two.x), (f"{q}_z", two.z), (f"{q}_start", two.start), (f"{q}_level", two.level),
        (shape.beyond_key, shape.beyond(one, two)), (shape.breakout_key, day),
    )  # fmt: skip
    far = min(one.level, two.level) if shape.side == "bottom" else max(one.level, two.level)
    # pivot, support and lower keep their roles on both sides: broken neckline, second turn, the price that breaks the pattern
    return DetectorEvent(shape.pattern_id, shape.subtype_of(one, two), day, one.start, t.level, two.level, far, details)


def _candidates(bars: Bars, ss: StructureSet, legs: Legs, shape: Shape) -> tuple[list[DetectorEvent], list[NearMiss], list[tuple[str, int]]]:
    events: list[DetectorEvent] = []
    misses: list[NearMiss] = []
    unknown: list[tuple[str, int]] = []
    used: set[tuple[str, int]] = set()
    n = len(bars)
    near, _ = legs.toward(shape.side)
    middles = ss.tops if shape.side == "bottom" else ss.bottoms
    for t in sorted(middles, key=lambda s: -s.z):
        tb = t.invalid_seen_at  # first close beyond the neckline on a valid bar; a missing bar before it is caught below
        lefts = [leg.start for leg in legs.into(t)]
        separate = [one for one in lefts if t.start > one.z]
        rights = [leg.end for leg in legs.out_of(t)]
        if tb is not None:
            seconds = [s for s in rights if s.z < tb and tb - s.z <= WAIT_SESSIONS]
            # One event per column and day: each column takes its own first complete chain (most recent second turn, then first).
            chosen: dict[str, tuple[Structure, Structure]] = {}
            gapped: set[str] = set()
            for two in sorted(seconds, key=lambda s: -s.z):
                for one in separate:
                    sid = shape.subtype_of(one, two)
                    if sid in chosen or (sid, tb) in used or not all(_flags(near, one, t, two, tb)):
                        continue
                    if bars.complete(one.x, tb):
                        chosen[sid] = (one, two)
                    else:
                        gapped.add(sid)  # this qualifying chain is only broken by a missing bar
            for sid, (one, two) in chosen.items():
                used.add((sid, tb))
                events.append(_event(shape, one, t, two, tb))
            unknown.extend((sid, tb) for sid in sorted(gapped - set(chosen)))
            if not chosen and not gapped and seconds and lefts:
                # Near miss: most recent second turn and joined first turn with exactly one failed rule, decided at the breakout.
                two = max(seconds, key=lambda s: s.z)
                base = separate[0] if separate else lefts[0]
                flags = _flags(near, base, t, two, tb)
                if sum(not f for f in flags) == 1 and bars.complete(base.x, tb):
                    rule = ("shares_bars", "undercut")[flags.index(False)]
                    misses.append(NearMiss(shape.pattern_id, shape.subtype_of(base, two), tb, rule, base.start, _event(shape, base, t, two, tb).details))
        # Near miss: valid chain, but no close beyond the neckline in the 60 sessions after the second turn
        # (one per T, using the first second turn that completes a chain; at most 10 tried).
        if not separate:
            continue
        one = separate[0]
        for two in rights[:MAX_SECOND_TRIED]:
            deadline = two.z + WAIT_SESSIONS
            if deadline >= n or (tb is not None and tb <= deadline):
                continue
            if not all(_flags(near, one, t, two, deadline)):
                continue
            if not bars.complete(one.x, deadline):
                unknown.append((shape.subtype_of(one, two), deadline))  # a missing bar may hide the breakout: not a proven negative
                continue
            details = _event(shape, one, t, two, deadline).details
            misses.append(NearMiss(shape.pattern_id, shape.subtype_of(one, two), deadline, "no_breakout_in_60", one.start, details))
            break
    return events, misses, unknown


def scan(bars: Bars, shape: Shape, structures: StructureSet | None = None, legs: Legs | None = None) -> DetectorScan:
    ss = find_structures(bars) if structures is None else structures
    events, _, unknown = _candidates(bars, ss, legs or Legs(bars, ss), shape)
    states = np.zeros((len(bars), len(shape.subtypes)), dtype=np.int8)
    for event in events:
        states[event.t0, shape.subtypes.index(event.subtype_id)] = 1
    reasons = []
    for sid, day in unknown:
        col = shape.subtypes.index(sid)
        if states[day, col] == 0:
            states[day, col] = -1
            reasons.append((sid, day, "missing_or_invalid_bar_in_pattern"))
    return finish_scan(shape.pattern_id, shape.subtypes, states, events, reasons)


def near_misses(bars: Bars, shape: Shape, structures: StructureSet | None = None, legs: Legs | None = None) -> list[NearMiss]:
    ss = find_structures(bars) if structures is None else structures
    return sorted(_candidates(bars, ss, legs or Legs(bars, ss), shape)[1], key=lambda m: (m.decision_day, m.subtype_id))


@dataclass(frozen=True)
class NecklineState:
    """What later closes did to a broken neckline; every field is dated and used only as `<= t` (research proxy)."""

    breakout: int
    neckline: float
    far: float  # W: the lower of the two bottoms; M: the higher of the two tops
    failed_at: int | None  # first later close back across the neckline; None when a missing bar comes first
    failed_seen_at: int | None  # the same among valid bars only (first observable)
    broken_at: int | None  # first later close beyond `far`
    broken_seen_at: int | None
    gap_at: int | None  # first missing or invalid bar after the breakout

    def state_at(self, t: int) -> str:
        if t < self.breakout:
            return "none"
        if self.broken_seen_at is not None and self.broken_seen_at <= t:
            return "pattern_broken"
        if self.failed_seen_at is not None and self.failed_seen_at <= t:
            return "neckline_failed"
        if self.gap_at is not None and self.gap_at <= t:
            return "unknown"
        return "neckline_held"


def after_breakout(bars: Bars, event: DetectorEvent, shape: Shape) -> NecklineState:
    """Neckline failure and pattern break of one event, both on closes. Not a trading rule and not an outcome label."""
    if event.pattern_id != shape.pattern_id or event.pivot is None or event.lower is None:
        raise ValueError("the event does not belong to this shape")
    valid = np.diff(bars.invalid_prefix) == 0
    close, below = bars.values("Close"), shape.side == "bottom"
    failed, gap, failed_seen = first_break(close, valid, event.t0 + 1, event.pivot, below)
    broken, _, broken_seen = first_break(close, valid, event.t0 + 1, event.lower, below)
    return NecklineState(event.t0, event.pivot, event.lower, failed, failed_seen, broken, broken_seen, gap)
