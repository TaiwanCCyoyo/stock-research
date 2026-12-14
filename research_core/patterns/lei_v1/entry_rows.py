"""Lei bottom-structure entry rows LS (after a decline) and LP (uptrend pullback), owner split 2026-12-15.

A thin layer over the trend-agnostic bottom structure of `structure.py`, which stays the
"turning low" used by LW, 2B, S09, S13 and K3. For a bottom structure confirmed at t0 = Z with
its low bar X, the two entry rows are mutually exclusive:

- `LS_bottom_after_decline`: Low[X] is the lowest Low of the 60 sessions ending at X (X inclusive).
- `LP_uptrend_pullback` (proxy): Low[X] is not that 60-session lowest, Close[t0] > SMA60[t0] and
  SMA60[t0] > SMA60[t0 - 20].

Only values at or before t0 are read (the 60-session window ends at X <= t0). A structure whose
X has fewer than 59 earlier sessions has no verdict and yields neither an event nor a near miss;
invalid (NaN) rows inside the window are ignored by the minimum. Near misses fail exactly one
rule: LS `not_lowest_in_60`; LP `close_below_sma60` or `sma60_not_rising` (with the structure
low not the 60-session lowest).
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


def lowest_in_window(bars: Bars, s: Structure) -> tuple[bool, float] | None:
    """(is the structure low the lowest Low of the 60 sessions ending at X, that window's minimum); None if unknown."""
    if s.x < LOW_SESSIONS - 1:
        return None
    window_min = float(np.nanmin(bars.values("Low")[s.x - LOW_SESSIONS + 1 : s.x + 1]))
    return s.level <= window_min, window_min


def _trend(bars: Bars, t0: int) -> tuple[bool, bool] | None:
    """(close above SMA60, SMA60 above its value 20 sessions earlier) at t0; None if unknown."""
    if t0 < TREND_LAG:
        return None
    sma, close = bars.values("SMA60"), bars.values("Close")
    now, before = float(sma[t0]), float(sma[t0 - TREND_LAG])
    if not (np.isfinite(now) and np.isfinite(before) and np.isfinite(close[t0])):
        return None
    return bool(close[t0] > now), now > before


def _details(s: Structure, window_min: float, trend: tuple[bool, bool] | None) -> tuple[tuple[str, float | int | bool | None], ...]:
    base: tuple[tuple[str, float | int | bool | None], ...] = (
        ("x", s.x), ("y", s.y), ("z", s.z), ("level", s.level), ("extent", s.extent), ("size_atr", round(s.size_atr, 3)),
        ("atr", s.atr), ("low60", window_min),
    )  # fmt: skip
    if trend is None:
        return base
    return (*base, ("close_above_sma60", trend[0]), ("sma60_rising", trend[1]))


def _event(s: Structure, subtype: str, window_min: float, trend: tuple[bool, bool] | None) -> DetectorEvent:
    return DetectorEvent(PATTERN_ID, subtype, s.z, s.x, s.extent, s.level, s.level, _details(s, window_min, trend))


def scan(bars: Bars, structures: StructureSet | None = None) -> DetectorScan:
    """Raw LS-after-decline and LP events on each structure's confirmation day (no cooldown)."""
    found = find_structures(bars) if structures is None else structures
    states = np.zeros((len(bars), len(SUBTYPES)), dtype=np.int8)
    events: list[DetectorEvent] = []
    for s in found.bottoms:
        verdict = lowest_in_window(bars, s)
        if verdict is None:
            continue
        lowest, window_min = verdict
        trend = _trend(bars, s.z)
        if lowest:
            states[s.z, 0] = 1
            events.append(_event(s, LS_ID, window_min, trend))
        elif trend is not None and trend[0] and trend[1]:
            states[s.z, 1] = 1
            events.append(_event(s, LP_ID, window_min, trend))
    return finish_scan(PATTERN_ID, SUBTYPES, states, events, [])


def near_misses(bars: Bars, structures: StructureSet | None = None) -> list[NearMiss]:
    """Structures that fail exactly one rule of LS (not the 60-session lowest) or of LP (trend)."""
    found = find_structures(bars) if structures is None else structures
    misses: list[NearMiss] = []
    for s in found.bottoms:
        verdict = lowest_in_window(bars, s)
        if verdict is None or verdict[0]:
            continue
        window_min = verdict[1]
        trend = _trend(bars, s.z)
        misses.append(NearMiss(PATTERN_ID, LS_ID, s.z, "not_lowest_in_60", s.x, _details(s, window_min, trend)))
        if trend is not None and trend[0] != trend[1]:
            rule = "sma60_not_rising" if trend[0] else "close_below_sma60"
            misses.append(NearMiss(PATTERN_ID, LP_ID, s.z, rule, s.x, _details(s, window_min, trend)))
    misses.sort(key=lambda m: (m.decision_day, m.subtype_id))
    return misses
