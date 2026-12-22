"""Lei M top (card v0.3), the exact mirror of the W bottom: top H1, bottom T, top H2.

Source (老雷〈頂底構造〉, per the notes on card LW and the 12/22 hand-over; the video was not re-opened here): W and M
are described together as one pattern in two directions. The video shows the varied W whose second
bottom is lower; the M whose second top is higher is its mirror and is our inference.

Rules (raw landmarks and the shared leg record, mirrored from `w_bottom.py`):

- `separate`: T.start > H1.z and H2.start > T.z (each pair of landmarks shares no bar).
- legs H1 -> T and T -> H2 are joined: High[H1.x] is the highest High and Low[T.x] the lowest Low of
  H1.x..T.x; Low[T.x] is the lowest Low and High[H2.x] the highest High of T.x..H2.x.
- `undercut` (rule id shared with the W; here it reads "overshoot"): no High from H1.z + 1 to the
  breakdown is above the higher of the two top levels.
- breakdown d = first close below the neckline (T's level) after T.z on a valid bar; H2.z < d <= H2.z + 60.

Columns: `LM` (second top not higher) and `LM_higher_second` (second top higher). The close-based
break, the 60-session limit, the one-event-per-day choice and the unknown handling are the same
research proxies as in the W bottom. This module only measures a shape: it defines no short trade and
is not part of any registered market run.
"""

from __future__ import annotations

from research_core.patterns.lei_v1 import double_turns
from research_core.patterns.lei_v1.legs import Legs
from research_core.patterns.lei_v1.structure import StructureSet
from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan

PATTERN_ID = "LEI_M_TOP"
SUBTYPES = ("LM", "LM_higher_second")
SHAPE = double_turns.Shape("top", PATTERN_ID, SUBTYPES, "h1", "h2", "second_higher", "breakdown")


def scan(bars: Bars, structures: StructureSet | None = None, legs: Legs | None = None) -> DetectorScan:
    return double_turns.scan(bars, SHAPE, structures, legs)


def near_misses(bars: Bars, structures: StructureSet | None = None, legs: Legs | None = None) -> list[NearMiss]:
    return double_turns.near_misses(bars, SHAPE, structures, legs)


def after_breakout(bars: Bars, event: DetectorEvent) -> double_turns.NecklineState:
    """First later close back above the neckline, and first later close above the higher top."""
    return double_turns.after_breakout(bars, event, SHAPE)
