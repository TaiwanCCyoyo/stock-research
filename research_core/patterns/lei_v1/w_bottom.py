"""Lei W bottom (card LW v0.2), a combination pattern built from landmarks: bottom L1, top T, bottom L2.

Source (老雷〈頂底構造〉11:31-12:13 and 15:07-15:16, per the 12/22 hand-over; not re-opened here):
two landmarks of opposite direction joined into a wave share no bar, so the simplest wave is six bars,
three per landmark; the gap between the two extreme days is not a rule. A W needs a complete wave
between the two bottoms (that is what separates it from a 2B), the second bottom may be lower than
the first (a variant, kept as its own column), and the neckline break must still be confirmed.

Rules (raw landmarks from `structure.py`):

- `separate`: T.start > L1.z and L2.start > T.z (each pair of landmarks shares no bar).
- wave connection (this revision's reading of "the extremes joined into a wave", not a number from
  the video): Low[L1.x] is the lowest Low and High[T.x] the highest High of L1.x..T.x; High[T.x] is
  the highest High and Low[L2.x] the lowest Low of T.x..L2.x.
- `undercut`: no Low from L1.z + 1 to the breakout is below the lower of the two bottom levels.
- breakout d = first close above the neckline (T's level) after T.z on a valid bar; L2.z < d <= L2.z + 60.

Proxies (kept from v0.1, not claimed as the video's rules): close breakout, the 60-session limit,
one event per column and day, and the choice when several chains complete (for each column on its
own: most recent T, then L2, then L1).
Columns: `LW` (second bottom not lower) and `LW_lower_second` (second bottom lower).

Every bar from L1's low X to the breakout (or to the deadline of a no-breakout near miss) must be
valid: a chain that would complete only by stitching over a missing bar is unknown (state -1,
reason `missing_or_invalid_bar_in_pattern`), never an event and never a near miss. Near misses
(`shares_bars`, `undercut`, `no_breakout_in_60`) are chains where exactly that rule fails.
"""

from __future__ import annotations

import numpy as np

from research_core.patterns.lei_v1.structure import Structure, StructureSet, find_structures
from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan, finish_scan

PATTERN_ID = "LEI_W_BOTTOM"
SUBTYPES = ("LW", "LW_lower_second")
WAIT_SESSIONS = 60
MAX_L2_TRIED = 10


def subtype_of(l1: Structure, l2: Structure) -> str:
    return "LW" if l2.level >= l1.level else "LW_lower_second"


# Missing or invalid rows are masked out (`_masked`) before any wave or undercut comparison, so a
# bad row's prices never decide a rule; a chain with such a row is caught by the completeness check
# and becomes unknown, never an event or a near miss.


def _masked(bars: Bars) -> tuple[np.ndarray, np.ndarray]:
    valid = np.diff(bars.invalid_prefix) == 0  # same per-row validity as `Bars.complete(i, i)`
    return np.where(valid, bars.values("High"), np.nan), np.where(valid, bars.values("Low"), np.nan)


def _up_wave(hi: np.ndarray, lo: np.ndarray, low_at: int, high_at: int) -> bool:
    return bool(lo[low_at] <= np.nanmin(lo[low_at : high_at + 1]) and hi[high_at] >= np.nanmax(hi[low_at : high_at + 1]))


def _down_wave(hi: np.ndarray, lo: np.ndarray, high_at: int, low_at: int) -> bool:
    return bool(hi[high_at] >= np.nanmax(hi[high_at : low_at + 1]) and lo[low_at] <= np.nanmin(lo[high_at : low_at + 1]))


def _lefts(hi: np.ndarray, lo: np.ndarray, ss: StructureSet, t: Structure) -> list[Structure]:
    """Bottoms before T joined to it by an up wave, most recent first, until a higher high than T."""
    out: list[Structure] = []
    for l1 in sorted((s for s in ss.bottoms if s.x < t.x), key=lambda s: -s.x):
        if np.nanmax(hi[l1.x : t.x + 1]) > hi[t.x]:
            break  # a higher high between: no earlier bottom can join T either
        if _up_wave(hi, lo, l1.x, t.x):
            out.append(l1)
    return out


def _rights(hi: np.ndarray, lo: np.ndarray, ss: StructureSet, t: Structure) -> list[Structure]:
    """Bottoms after T joined to it by a down wave, in time order, until a higher high than T."""
    out: list[Structure] = []
    for l2 in sorted((s for s in ss.bottoms if s.x > t.x), key=lambda s: s.x):
        if np.nanmax(hi[t.x : l2.x + 1]) > hi[t.x]:
            break
        if _down_wave(hi, lo, t.x, l2.x):
            out.append(l2)
    return out


def _flags(lo: np.ndarray, l1: Structure, t: Structure, l2: Structure, until: int) -> tuple[bool, bool]:
    separate = t.start > l1.z and l2.start > t.z
    floor = min(l1.level, l2.level)
    undercut_free = bool(np.nanmin(lo[l1.z + 1 : until + 1]) >= floor) if until > l1.z else True
    return separate, undercut_free


def _event(l1: Structure, t: Structure, l2: Structure, day: int) -> DetectorEvent:
    details = (
        ("l1_x", l1.x), ("l1_z", l1.z), ("l1_start", l1.start), ("l1_level", l1.level), ("t_x", t.x), ("t_z", t.z), ("t_start", t.start),
        ("neckline", t.level), ("l2_x", l2.x), ("l2_z", l2.z), ("l2_start", l2.start), ("l2_level", l2.level),
        ("second_lower", l2.level < l1.level), ("breakout", day),
    )  # fmt: skip
    return DetectorEvent(PATTERN_ID, subtype_of(l1, l2), day, l1.start, t.level, l2.level, min(l1.level, l2.level), details)


def _candidates(bars: Bars, ss: StructureSet) -> tuple[list[DetectorEvent], list[NearMiss], list[tuple[str, int]]]:
    events: list[DetectorEvent] = []
    misses: list[NearMiss] = []
    unknown: list[tuple[str, int]] = []
    used: set[tuple[str, int]] = set()
    n = len(bars)
    hi, lo = _masked(bars)
    for t in sorted(ss.tops, key=lambda s: -s.z):
        tb = t.invalid_seen_at  # first close above the neckline on a valid bar; a missing bar before it is caught below
        lefts = _lefts(hi, lo, ss, t)
        separate = [l1 for l1 in lefts if t.start > l1.z]
        rights = _rights(hi, lo, ss, t)
        if tb is not None:
            l2s = [s for s in rights if s.z < tb and tb - s.z <= WAIT_SESSIONS]
            # One event per column and day: each column takes its own first complete chain (most recent L2, then L1).
            chosen: dict[str, tuple[Structure, Structure]] = {}
            gapped: set[str] = set()
            for l2 in sorted(l2s, key=lambda s: -s.z):
                for l1 in separate:
                    sid = subtype_of(l1, l2)
                    if sid in chosen or (sid, tb) in used or not all(_flags(lo, l1, t, l2, tb)):
                        continue
                    if bars.complete(l1.x, tb):
                        chosen[sid] = (l1, l2)
                    else:
                        gapped.add(sid)  # this qualifying chain is only broken by a missing bar
            for sid, (l1, l2) in chosen.items():
                used.add((sid, tb))
                events.append(_event(l1, t, l2, tb))
            unknown.extend((sid, tb) for sid in sorted(gapped - set(chosen)))
            if not chosen and not gapped and l2s and lefts:
                # Near miss: most recent L2 and joined L1 with exactly one failed rule, decided at the breakout.
                l2 = max(l2s, key=lambda s: s.z)
                base = separate[0] if separate else lefts[0]
                flags = _flags(lo, base, t, l2, tb)
                if sum(not f for f in flags) == 1 and bars.complete(base.x, tb):
                    rule = ("shares_bars", "undercut")[flags.index(False)]
                    misses.append(NearMiss(PATTERN_ID, subtype_of(base, l2), tb, rule, base.start, _event(base, t, l2, tb).details))
        # Near miss: valid chain, but no close above the neckline in the 60 sessions after L2
        # (one per T, using the first L2 after it that completes a chain; at most 10 tried).
        if not separate:
            continue
        l1 = separate[0]
        for l2 in rights[:MAX_L2_TRIED]:
            deadline = l2.z + WAIT_SESSIONS
            if deadline >= n or (tb is not None and tb <= deadline):
                continue
            if not all(_flags(lo, l1, t, l2, deadline)):
                continue
            if not bars.complete(l1.x, deadline):
                unknown.append((subtype_of(l1, l2), deadline))  # a missing bar may hide the breakout: not a proven negative
                continue
            misses.append(NearMiss(PATTERN_ID, subtype_of(l1, l2), deadline, "no_breakout_in_60", l1.start, _event(l1, t, l2, deadline).details))
            break
    return events, misses, unknown


def scan(bars: Bars, structures: StructureSet | None = None) -> DetectorScan:
    ss = find_structures(bars) if structures is None else structures
    events, _, unknown = _candidates(bars, ss)
    states = np.zeros((len(bars), len(SUBTYPES)), dtype=np.int8)
    for event in events:
        states[event.t0, SUBTYPES.index(event.subtype_id)] = 1
    reasons = []
    for sid, day in unknown:
        col = SUBTYPES.index(sid)
        if states[day, col] == 0:
            states[day, col] = -1
            reasons.append((sid, day, "missing_or_invalid_bar_in_pattern"))
    return finish_scan(PATTERN_ID, SUBTYPES, states, events, reasons)


def near_misses(bars: Bars, structures: StructureSet | None = None) -> list[NearMiss]:
    ss = find_structures(bars) if structures is None else structures
    return sorted(_candidates(bars, ss)[1], key=lambda m: (m.decision_day, m.subtype_id))
