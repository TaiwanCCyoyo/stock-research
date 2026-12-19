"""Lei W bottom (card LW v0.1): bottom structure L1, top structure T, bottom structure L2.

T and L2 share no bar with their predecessor (`T.x > L1.z`, `L2.x > T.z`); each leg
(L1.x -> T.x, T.x -> L2.x) spans at least 6 kept bars; L2's level is not below L1's and no Low
between L1's confirmation and the breakout is below it. Neckline = T's level (its High).
The event is the first close above the neckline (that close is also what invalidates T), on a
day after L2's confirmation and at most 60 sessions after it. Most recent T, then L2, then L1
are tried first. Near misses (`second_bottom_lower`, `leg_too_short`, `no_breakout_in_60`) are
chains where exactly that rule fails.

Every bar from L1's low X to the breakout (or to the 60-session deadline of a no-breakout near
miss) must be valid: each structure is internally gap-free, but the stretches between them are
not, so a chain that would complete only by stitching over a missing bar is unknown (state -1,
reason `missing_or_invalid_bar_in_pattern`), never an event and never a near miss. The same holds
when the 60-session deadline is reached with no visible breakout but the chain contains a missing
bar (written on the deadline day): only a fully observed chain without a breakout is a 0.
"""

from __future__ import annotations

import numpy as np

from research_core.patterns.lei_v1.structure import Structure, StructureSet, find_structures
from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan, finish_scan

PATTERN_ID = "LEI_W_BOTTOM"
SUBTYPES = ("LW",)
MIN_LEG_KEPT_BARS = 5  # 6 kept bars inclusive
WAIT_SESSIONS = 60


def _legs_ok(rank: np.ndarray, first: Structure, second: Structure) -> bool:
    return int(rank[second.x] - rank[first.x]) >= MIN_LEG_KEPT_BARS


def _chain_flags(ss: StructureSet, l1: Structure, t: Structure, l2: Structure, until: int) -> tuple[bool, bool, bool]:
    leg1 = _legs_ok(ss.kept_rank, l1, t)
    leg2 = _legs_ok(ss.kept_rank, t, l2)
    level_ok = l2.level >= l1.level and (l1.pierced_at is None or l1.pierced_at > until)
    return leg1, leg2, level_ok


def _event(l1: Structure, t: Structure, l2: Structure, day: int) -> DetectorEvent:
    details = (
        ("l1_x", l1.x), ("l1_z", l1.z), ("l1_level", l1.level), ("t_x", t.x), ("t_z", t.z), ("neckline", t.level),
        ("l2_x", l2.x), ("l2_z", l2.z), ("l2_level", l2.level), ("breakout", day),
    )  # fmt: skip
    return DetectorEvent(PATTERN_ID, "LW", day, l1.x, t.level, l2.level, l1.level, details)


def _candidates(bars: Bars, ss: StructureSet) -> tuple[list[DetectorEvent], list[NearMiss], list[int]]:
    events: list[DetectorEvent] = []
    misses: list[NearMiss] = []
    unknown: list[int] = []
    used: set[int] = set()
    n = len(bars)
    for t in sorted(ss.tops, key=lambda s: -s.z):
        tb = t.invalid_at
        # Events: breakout day tb with a valid chain.
        if tb is not None and tb not in used:
            l2s = [s for s in ss.bottoms if s.x > t.z and s.z < tb and tb - s.z <= WAIT_SESSIONS]
            chosen = None
            gapped = False
            for l2 in sorted(l2s, key=lambda s: -s.z):
                for l1 in sorted((s for s in ss.bottoms if s.z < t.x), key=lambda s: -s.z):
                    if all(_chain_flags(ss, l1, t, l2, tb)):
                        if bars.complete(l1.x, tb):
                            chosen = (l1, l2)
                            break
                        gapped = True
                if chosen:
                    break
            if chosen:
                used.add(tb)
                events.append(_event(chosen[0], t, chosen[1], tb))
                continue
            if gapped:
                unknown.append(tb)
                continue
            # Near miss: most recent L2 and L1 with exactly one failed rule, decided at the breakout.
            if l2s:
                l2 = max(l2s, key=lambda s: s.z)
                l1s = [s for s in ss.bottoms if s.z < t.x]
                if l1s:
                    l1 = max(l1s, key=lambda s: s.z)
                    flags = _chain_flags(ss, l1, t, l2, tb)
                    if sum(not f for f in flags) == 1 and bars.complete(l1.x, tb):
                        rule = ("leg_too_short", "leg_too_short", "second_bottom_lower")[flags.index(False)]
                        misses.append(NearMiss(PATTERN_ID, "LW", tb, rule, l1.x, _event(l1, t, l2, tb).details))
        # Near miss: valid chain, but no close above the neckline in the 60 sessions after L2
        # (one per T, using the first L2 after it that completes a chain; at most 10 tried).
        l1s = sorted((s for s in ss.bottoms if s.z < t.x), key=lambda s: -s.z)
        for l2 in [s for s in ss.bottoms if s.x > t.z][:10]:
            deadline = l2.z + WAIT_SESSIONS
            if deadline >= n or (tb is not None and tb <= deadline):
                continue
            hit = next((l1 for l1 in l1s if all(_chain_flags(ss, l1, t, l2, deadline))), None)
            if hit is None:
                continue
            if not bars.complete(hit.x, deadline):
                unknown.append(deadline)  # a missing bar may hide the breakout: not a proven negative
                continue
            misses.append(NearMiss(PATTERN_ID, "LW", deadline, "no_breakout_in_60", hit.x, _event(hit, t, l2, deadline).details))
            break
    return events, misses, unknown


def scan(bars: Bars, structures: StructureSet | None = None) -> DetectorScan:
    ss = find_structures(bars) if structures is None else structures
    events, _, unknown = _candidates(bars, ss)
    states = np.zeros((len(bars), 1), dtype=np.int8)
    for event in events:
        states[event.t0, 0] = 1
    reasons = []
    for day in unknown:
        if states[day, 0] == 0:
            states[day, 0] = -1
            reasons.append(("LW", day, "missing_or_invalid_bar_in_pattern"))
    return finish_scan(PATTERN_ID, SUBTYPES, states, events, reasons)


def near_misses(bars: Bars, structures: StructureSet | None = None) -> list[NearMiss]:
    ss = find_structures(bars) if structures is None else structures
    return sorted(_candidates(bars, ss)[1], key=lambda m: m.decision_day)
