"""Squeeze-breakout detectors, cards SQ-W (laowang), SQ-L (leigong), SQ-F (folk), v0.1 defaults.

All three: the lines are tight on each of t-3, t-2, t-1; the day t close is above the highest
line and the t-1 close was not above the t-1 highest line (first breakout). Differences:

  SQ-W  SMA5/10/20/60, spread/SMA20 <= 3%, long red candle
  SQ-L  SMA+EMA 20/60/120, spread/SMA60 <= 6%, no candle or volume rule
  SQ-F  SMA5/20/60, spread/SMA20 <= 3%, long red candle, volume >= 1.5x the previous 20 sessions

Long red: (Close - Open)/previous Close >= 4% and Close >= 98% of High. Rules are evaluated
independently (`tight`, `long_red`, `volume`, `breakout`); an event needs all, a near miss has
breakout true and exactly one other rule false but within twice the tolerance (tight: spread
<= 2x, long red: body >= 2%, volume: ratio >= 1.0). Raw events, no cooldown.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan, finish_scan, prior_mean

TIGHT_SESSIONS = 3
LONG_RED_GAIN = 0.04
LONG_RED_CLOSE_TO_HIGH = 0.98
NEAR_RED_GAIN = 0.02
VOLUME_RATIO = 1.5
NEAR_VOLUME_RATIO = 1.0
VOLUME_SESSIONS = 20


@dataclass(frozen=True)
class Variant:
    pattern_id: str
    lines: tuple[str, ...]
    base: str
    tight: float
    long_red: bool
    volume: bool


VARIANTS = {
    "SQ-W": Variant("SQ_W", ("SMA5", "SMA10", "SMA20", "SMA60"), "SMA20", 0.03, True, False),
    "SQ-L": Variant("SQ_L", ("SMA20", "SMA60", "SMA120", "EMA20", "EMA60", "EMA120"), "SMA60", 0.06, False, False),
    "SQ-F": Variant("SQ_F", ("SMA5", "SMA20", "SMA60"), "SMA20", 0.03, True, True),
}


def _rule_arrays(bars: Bars, v: Variant) -> dict[str, np.ndarray]:
    o, h, c = (bars.values(name) for name in ("Open", "High", "Close"))
    lines = np.vstack([bars.values(name) for name in v.lines])
    top, bottom = lines.max(axis=0), lines.min(axis=0)
    spread = (top - bottom) / bars.values(v.base)
    n = len(bars)
    prev_c = np.concatenate(([np.nan], c[:-1]))
    gain = (c - o) / prev_c
    vol = bars.values("Volume")
    avg = prior_mean(vol, VOLUME_SESSIONS)
    ratio = vol / avg
    tight_max = np.full(n, np.nan)
    for t in range(TIGHT_SESSIONS, n):
        window = spread[t - TIGHT_SESSIONS : t]  # t-3..t-1
        tight_max[t] = window.max() if np.isfinite(window).all() else np.nan
    prev_top = np.concatenate(([np.nan], top[:-1]))
    breakout = (c > top) & (np.concatenate(([np.nan], c[:-1])) <= prev_top)
    return {"top": top, "spread": tight_max, "gain": gain, "close_high": c / h, "ratio": ratio, "breakout": breakout, "line_ok": np.isfinite(top)}


def _candidate_valid(bars: Bars, t: int) -> bool:
    return t >= TIGHT_SESSIONS + 1 and bars.complete(t - TIGHT_SESSIONS - 1, t)


def _events_and_misses(bars: Bars, key: str) -> tuple[list[DetectorEvent], list[NearMiss]]:
    v = VARIANTS[key]
    a = _rule_arrays(bars, v)
    events: list[DetectorEvent] = []
    misses: list[NearMiss] = []
    for t in range(len(bars)):
        if not (a["breakout"][t] and np.isfinite(a["spread"][t]) and _candidate_valid(bars, t)):
            continue
        tight = bool(a["spread"][t] <= v.tight)
        near_tight = bool(a["spread"][t] <= 2 * v.tight)
        red = bool(a["gain"][t] >= LONG_RED_GAIN and a["close_high"][t] >= LONG_RED_CLOSE_TO_HIGH) if v.long_red else True
        near_red = bool(a["gain"][t] >= NEAR_RED_GAIN) if v.long_red else True
        has_vol = bool(a["ratio"][t] >= VOLUME_RATIO) if v.volume else True
        near_vol = bool(a["ratio"][t] >= NEAR_VOLUME_RATIO) if v.volume else True
        if v.volume and not np.isfinite(a["ratio"][t]):
            continue
        details = (
            ("spread", round(float(a["spread"][t]), 4)),
            ("top_line", float(a["top"][t])),
            ("gain", round(float(a["gain"][t]), 4)),
            ("volume_ratio", None if not np.isfinite(a["ratio"][t]) else round(float(a["ratio"][t]), 3)),
            ("breakout", t),
        )
        start = t - TIGHT_SESSIONS - 1
        if tight and red and has_vol:
            events.append(DetectorEvent(v.pattern_id, key, t, start, float(a["top"][t]), None, None, details))
            continue
        failed = [name for name, ok, near in (("tight", tight, near_tight), ("long_red", red, near_red), ("volume", has_vol, near_vol)) if not ok]
        near_ok = {"tight": near_tight, "long_red": near_red, "volume": near_vol}
        if len(failed) == 1 and near_ok[failed[0]]:
            misses.append(NearMiss(v.pattern_id, key, t, failed[0], start, details))
    return events, misses


def scan(bars: Bars, key: str) -> DetectorScan:
    events, _ = _events_and_misses(bars, key)
    states = np.zeros((len(bars), 1), dtype=np.int8)
    for event in events:
        states[event.t0, 0] = 1
    return finish_scan(VARIANTS[key].pattern_id, (key,), states, events, [])


def near_misses(bars: Bars, key: str) -> list[NearMiss]:
    return _events_and_misses(bars, key)[1]


def line_names(key: str) -> Sequence[str]:
    return VARIANTS[key].lines
