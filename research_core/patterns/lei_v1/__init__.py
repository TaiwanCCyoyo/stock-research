"""Lei (老雷) pattern detectors, definition cards LS / LW / 2B v0.1 (agent defaults)."""

from __future__ import annotations

import numpy as np

from research_core.patterns.lei_v1.structure import PATTERN_ID, Structure, StructureSet, find_structures
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan, finish_scan

SUBTYPES = ("LS_bottom", "LS_top")


def structure_event(s: Structure) -> DetectorEvent:
    pivot, support = (s.extent, s.level) if s.side == "bottom" else (s.level, s.extent)
    details = (("x", s.x), ("y", s.y), ("z", s.z), ("level", s.level), ("extent", s.extent), ("size_atr", round(s.size_atr, 3)), ("atr", s.atr))
    return DetectorEvent(PATTERN_ID, f"LS_{s.side}", s.z, s.x, pivot, support, s.level if s.side == "bottom" else support, details)


def scan(bars: Bars, structures: StructureSet | None = None) -> DetectorScan:
    """Raw LS events, one per confirmed structure on its confirmation day (no cooldown)."""
    found = find_structures(bars) if structures is None else structures
    states = np.zeros((len(bars), len(SUBTYPES)), dtype=np.int8)
    events = []
    for s in (*found.bottoms, *found.tops):
        states[s.z, SUBTYPES.index(f"LS_{s.side}")] = 1
        events.append(structure_event(s))
    return finish_scan(PATTERN_ID, SUBTYPES, states, events, [])
