"""What is known about one LP landmark at its confirmation close: two rulers and the baseline (`lp-support.v1`).

Rules follow the preregistration `tasks/20261226-lp-support-resistance/mission.md`, M1 and M2. The event is
`entry_rows`' `LP_uptrend_pullback`, unchanged; t0 is the confirmation day. Both rulers answer the same three questions:
how far is the resistance above, how far is the support below, and did the pullback stand on support.

- `price_ruler`: the turning points of the pattern itself (`structure.py` landmarks that pass the size filter);
- `volume_ruler`: the heavy bands of `volume-by-price.v1`;
- `baseline_inputs`: the eight inputs both rulers must add something to.

"No resistance" and "no support" are known answers with a cell of their own; unknown is only for a missing price that
could have changed the answer. Pure functions over arrays the caller has read; nothing after t0 is used.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from research_core import lei_bottom_v1 as lei
from research_core import ma_bull_terrain_v1 as mbt
from research_core.patterns.lei_v1.structure import Structure, StructureSet
from research_core.patterns.scan_contract_v1 import Bars as ScanBars

LOOKBACK = 120  # turning points count when their extreme lies in the 120 sessions before the pullback low
DISTANCE_EDGES = (1.0, 2.0, 4.0)  # in ATR14 of t0; a distance on an edge belongs to the nearer cell
NONE_CELL = 4  # known: nothing there
UNKNOWN_CELL = -1
NEAR_ATR = 1.0

_Floats = NDArray[np.float64]


@dataclass(frozen=True)
class Ruler:
    """Cells of one ruler: `up` and `down` 0..3 by distance or 4 for none, `on` 0 or 1; all -1 when `unknown` names why."""

    up: int
    down: int
    on: int
    unknown: str | None = None


def _unknown(reason: str) -> Ruler:
    return Ruler(UNKNOWN_CELL, UNKNOWN_CELL, UNKNOWN_CELL, reason)


def distance_cell(distance: float | None) -> int:
    """0: up to 1 ATR, 1: up to 2, 2: up to 4, 3: farther, 4: None (nothing there)."""
    if distance is None:
        return NONE_CELL
    if not math.isfinite(distance) or distance < 0:
        raise ValueError(f"a distance must be known and not negative: {distance}")
    return int(np.searchsorted(np.asarray(DISTANCE_EDGES) * (1 + mbt.REL_TOL), distance, side="left"))


def _usable(atr0: float) -> bool:
    return math.isfinite(atr0) and atr0 > 0


def price_ruler(bars: ScanBars, structures: StructureSet, low: Structure, atr0: float) -> Ruler:
    """The pattern's own prices around the pullback low `low` (a bottom landmark confirmed at t0 = `low.z`).

    Only landmarks that pass the size filter, whose extreme lies in the 120 sessions before `low.x` and which were
    confirmed by t0. Above: the last top before the low, none once t0's close is beyond it. Below: the last bottom
    before the low, none once t0's close is under it. On support: the low is less than 1 ATR from that bottom, or from
    the last top that a close had already passed before the low (resistance turned support). A missing day from the
    start of the look-back to t0 could hide a landmark, so the whole ruler is unknown.
    """
    t0, x, first = low.z, low.x, low.x - LOOKBACK
    if not _usable(atr0):
        return _unknown("atr")
    if first < 0:
        return _unknown("history")
    if not bars.complete(first, t0):
        return _unknown("gap")
    closes = bars.values("Close")
    close = float(closes[t0])
    tops = [s for s in structures.scaled("top") if first <= s.x < x and s.z <= t0]
    bottoms = [s for s in structures.scaled("bottom") if first <= s.x < x and s.z <= t0]
    passed = [s for s in tops if any(mbt.below(s.level, float(c)) for c in closes[s.z + 1 : x])]
    top, bottom, turned = (max(group, key=lambda s: s.x, default=None) for group in (tops, bottoms, passed))
    above = None if top is None or mbt.below(top.level, close) else max(0.0, top.level - close) / atr0
    below = None if bottom is None or mbt.below(close, bottom.level) else max(0.0, close - bottom.level) / atr0
    near = [abs(low.level - s.level) / atr0 for s in (bottom, turned) if s is not None]
    return Ruler(distance_cell(above), distance_cell(below), int(any(d < NEAR_ATR * (1 - mbt.REL_TOL) for d in near)))


def volume_ruler(bars: mbt.Bars, bands: mbt.BandSource, t0: int, atr0: float) -> Ruler:
    """The heavy bands around t0's close: to the near edge above and below, and `lei_bottom_v1.condition_support`."""
    if not _usable(atr0):
        return _unknown("atr")
    view, on = bands(t0), lei.condition_support(bars, bands, t0)
    if not view.known:
        return _unknown("bands")
    if on < 0:
        return _unknown("support_window")
    close = float(bars.close[t0])
    above = None if view.above is None else max(0.0, view.above.low - close) / atr0
    below = None if view.below is None else max(0.0, close - view.below.high) / atr0
    return Ruler(distance_cell(above), distance_cell(below), on)


def past_return(close: _Floats, valid: NDArray[np.bool_], sessions: int) -> _Floats:
    """Close over the close `sessions` rows earlier, minus 1; NaN when either day is not valid (0050's `mkt60`)."""
    c = np.where(valid, close, np.nan)
    out = np.full(len(c), np.nan)
    out[sessions:] = c[sessions:] / c[:-sessions] - 1
    return out


def baseline_inputs(inputs: dict[str, _Floats], close: _Floats, sma60: _Floats, atr: _Floats, market60: _Floats, low: Structure) -> dict[str, float]:
    """The eight baseline inputs of one event at t0 = `low.z`, NaN where unknown; `inputs` is `lei_bottom_v1.covariates`."""
    t0 = low.z
    atr0 = float(atr[t0])
    return {
        **{name: float(inputs[name][t0]) for name in ("ret20", "ret60", "dd120", "atrp", "liq")},
        "dist60": (float(close[t0]) - float(sma60[t0])) / atr0 if _usable(atr0) else math.nan,
        "size_atr": low.size_atr,
        "mkt60": float(market60[t0]),
    }
