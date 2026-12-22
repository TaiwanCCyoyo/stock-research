"""Lei bottom-structure entry rows LS (after a decline) and LP (uptrend pullback), owner split 2026-12-15.

A thin layer over the bottom landmarks of `structure.py` (card LS v0.2). The rows use only the
landmarks that pass the research size filter (range >= 1.5 x ATR14, a proxy kept from v0.1); W
bottom and 2B use the raw landmarks. For a bottom landmark confirmed at t0 = Z with its low bar X,
both rows share ONE window: the 60 sessions ending at and including X. The two
rows are mutually exclusive:

- `LS_bottom_after_decline` (id kept from the mission; read it as "bottom landmark at a 60-session
  low", a proxy filter that does not prove a decline came before): Low[X] is the lowest Low of that window.
- `LP_uptrend_pullback` (proxy): Low[X] is not that window's lowest, Close[t0] > SMA60[t0] and
  SMA60[t0] > SMA60[t0 - 20].

Only values at or before t0 are read. State 1 = rule proven true, 0 = proven false, -1 = not
determinable (with a reason): the window must be 60 complete valid sessions (no missing or
invalid bar, no `nanmin` skipping), so X with fewer than 59 earlier sessions or any bad bar in
the window is -1 for both rows; when the window is fine but LP's SMA60 values at t0 or t0 - 20
(or the Close) are missing, LS keeps its verdict and LP is -1. Both rows emit on t0 = Z.
Near misses are proven negatives only (never an undeterminable case): LS `not_lowest_in_60`; LP
`close_below_sma60` or `sma60_not_rising` (with the structure low not the window's lowest).
"""

from __future__ import annotations

import numpy as np

from research_core.patterns.lei_v1.structure import PATTERN_ID, Structure, StructureSet, find_structures
from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan, finish_scan

LS_ID = "LS_bottom_after_decline"
LP_ID = "LP_uptrend_pullback"
SUBTYPES = (LS_ID, LP_ID)
LOW_SESSIONS = 60
TREND_LAG = 20


UNKNOWN_SHORT = "history_under_60_sessions"
UNKNOWN_GAP = "missing_or_invalid_bar_in_60_window"
UNKNOWN_SMA = "sma60_missing"


def lowest_in_window(bars: Bars, s: Structure) -> tuple[bool, float] | tuple[None, str]:
    """(is the structure low the lowest Low of the 60 sessions ending at X, that window's minimum), or (None, reason)."""
    if s.x < LOW_SESSIONS - 1:
        return None, UNKNOWN_SHORT
    first = s.x - LOW_SESSIONS + 1
    if not bars.complete(first, s.x):
        return None, UNKNOWN_GAP
    window_min = float(bars.values("Low")[first : s.x + 1].min())
    return s.level <= window_min, window_min


def _trend(bars: Bars, t0: int) -> tuple[bool, bool] | None:
    """(close above SMA60, SMA60 above its value 20 sessions earlier) at t0; None if any input is missing."""
    if t0 < TREND_LAG:
        return None
    sma, close = bars.values("SMA60"), bars.values("Close")
    now, before = float(sma[t0]), float(sma[t0 - TREND_LAG])
    if not (np.isfinite(now) and np.isfinite(before) and np.isfinite(close[t0])):
        return None
    return bool(close[t0] > now), now > before


def _details(s: Structure, window_min: float, trend: tuple[bool, bool] | None) -> tuple[tuple[str, float | int | bool | str | None], ...]:
    base: tuple[tuple[str, float | int | bool | str | None], ...] = (
        ("start", s.start), ("x", s.x), ("z", s.z), ("kind", s.kind), ("level", s.level), ("extent", s.extent), ("size_atr", round(s.size_atr, 3)),
        ("atr", s.atr), ("low60", window_min),
    )  # fmt: skip
    if trend is None:
        return base
    return (*base, ("close_above_sma60", trend[0]), ("sma60_rising", trend[1]))


def _event(s: Structure, subtype: str, window_min: float, trend: tuple[bool, bool] | None) -> DetectorEvent:
    return DetectorEvent(PATTERN_ID, subtype, s.z, s.start, s.extent, s.level, s.level, _details(s, window_min, trend))


def scan(bars: Bars, structures: StructureSet | None = None) -> DetectorScan:
    """Raw LS-after-decline and LP events on each structure's confirmation day (no cooldown); -1 where undeterminable."""
    found = find_structures(bars) if structures is None else structures
    states = np.zeros((len(bars), len(SUBTYPES)), dtype=np.int8)
    events: list[DetectorEvent] = []
    unknown: list[tuple[str, int, str]] = []
    for s in found.scaled("bottom"):
        lowest, window_min = lowest_in_window(bars, s)
        if lowest is None:
            for col, sid in enumerate(SUBTYPES):
                states[s.z, col] = -1
                unknown.append((sid, s.z, str(window_min)))
            continue
        trend = _trend(bars, s.z)
        if lowest:
            states[s.z, 0] = 1
            events.append(_event(s, LS_ID, float(window_min), trend))
        elif trend is None:
            states[s.z, 1] = -1
            unknown.append((LP_ID, s.z, UNKNOWN_SMA))
        elif trend[0] and trend[1]:
            states[s.z, 1] = 1
            events.append(_event(s, LP_ID, float(window_min), trend))
    return finish_scan(PATTERN_ID, SUBTYPES, states, events, unknown)


def near_misses(bars: Bars, structures: StructureSet | None = None) -> list[NearMiss]:
    """Proven single-rule failures of LS (not the 60-session lowest) or of LP (trend); undeterminable cases are excluded."""
    found = find_structures(bars) if structures is None else structures
    misses: list[NearMiss] = []
    for s in found.scaled("bottom"):
        lowest, window_min = lowest_in_window(bars, s)
        if lowest is None or lowest:
            continue
        trend = _trend(bars, s.z)
        misses.append(NearMiss(PATTERN_ID, LS_ID, s.z, "not_lowest_in_60", s.start, _details(s, float(window_min), trend)))
        if trend is not None and trend[0] != trend[1]:
            rule = "sma60_not_rising" if trend[0] else "close_below_sma60"
            misses.append(NearMiss(PATTERN_ID, LP_ID, s.z, rule, s.start, _details(s, float(window_min), trend)))
    misses.sort(key=lambda m: (m.decision_day, m.subtype_id))
    return misses
