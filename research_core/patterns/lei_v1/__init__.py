"""Lei (老雷) pattern detectors: top/bottom landmarks (LS, card v0.2), W bottom and 2B.

`scan` gives the raw landmark columns (`LS_bottom`, `LS_top`: every three-bar or outside-bar
landmark, on its confirmation day) and, separately, the research size filter (`LS_*_scaled`:
range >= 1.5 x ATR14, a proxy, not a rule from the video). A scaled column is -1 where ATR14 is
missing at the extreme bar.
"""

from __future__ import annotations

import numpy as np

from research_core.patterns.lei_v1.structure import PATTERN_ID, Structure, StructureSet, find_structures, structure_details
from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan, finish_scan

SUBTYPES = ("LS_bottom", "LS_top", "LS_bottom_scaled", "LS_top_scaled")


def structure_event(s: Structure, subtype: str | None = None) -> DetectorEvent:
    pivot, support = (s.extent, s.level) if s.side == "bottom" else (s.level, s.extent)
    return DetectorEvent(PATTERN_ID, subtype or f"LS_{s.side}", s.z, s.start, pivot, support, s.level if s.side == "bottom" else support, structure_details(s))


def scan(bars: Bars, structures: StructureSet | None = None) -> DetectorScan:
    """Raw and scaled landmark events, one per confirmed landmark on its confirmation day (no cooldown)."""
    found = find_structures(bars) if structures is None else structures
    states = np.zeros((len(bars), len(SUBTYPES)), dtype=np.int8)
    events = []
    unknown: list[tuple[str, int, str]] = []
    for s in (*found.bottoms, *found.tops):
        raw, scaled = f"LS_{s.side}", f"LS_{s.side}_scaled"
        states[s.z, SUBTYPES.index(raw)] = 1
        events.append(structure_event(s))
        col = SUBTYPES.index(scaled)
        if s.scale_ok:
            states[s.z, col] = 1
            events.append(structure_event(s, scaled))
        elif not np.isfinite(s.size_atr) and states[s.z, col] == 0:
            states[s.z, col] = -1
            unknown.append((scaled, s.z, "atr14_missing"))
    return finish_scan(PATTERN_ID, SUBTYPES, states, events, unknown)


def near_misses(bars: Bars, structures: StructureSet | None = None) -> list[NearMiss]:
    """Scaled columns: landmarks of 1.0 to 1.5 ATR (`too_small`). Raw columns: candidates cancelled by a further low/high (`superseded`)."""
    found = find_structures(bars) if structures is None else structures
    misses = list(found.near_misses)
    for cand in found.cancelled:
        if cand.reason != "more_extreme":
            continue
        details = (("start", cand.start), ("x", cand.x), ("kind", cand.kind), ("level", cand.level), ("cancelled_at", cand.cancelled_at))
        misses.append(NearMiss(PATTERN_ID, f"LS_{cand.side}", cand.cancelled_at, "superseded", cand.start, details))
    return sorted(misses, key=lambda m: (m.decision_day, m.subtype_id))
