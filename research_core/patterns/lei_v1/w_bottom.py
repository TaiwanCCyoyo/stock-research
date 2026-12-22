"""Lei W bottom (card LW v0.2), a combination pattern built from landmarks: bottom L1, top T, bottom L2.

Source (老雷〈頂底構造〉11:31-12:13 and 15:07-15:16, per the 12/22 hand-over; not re-opened here):
two landmarks of opposite direction joined into a wave share no bar, so the simplest wave is six bars,
three per landmark; the gap between the two extreme days is not a rule. A W needs a complete wave
between the two bottoms (that is what separates it from a 2B), the second bottom may be lower than
the first (a variant, kept as its own column), and the neckline break must still be confirmed.

Rules (raw landmarks from `structure.py`):

- `separate`: T.start > L1.z and L2.start > T.z (each pair of landmarks shares no bar).
- wave connection (our reading of "the extremes joined into a wave", not a number from the video;
  since v0.3 it is the shared leg record in `legs.py`, with the same rule): Low[L1.x] is the
  lowest Low and High[T.x] the highest High of L1.x..T.x; High[T.x] is the highest High and
  Low[L2.x] the lowest Low of T.x..L2.x.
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

The implementation is `double_turns.py`, shared with the mirror-image M top (`m_top.py`).
"""

from __future__ import annotations

from research_core.patterns.lei_v1 import double_turns
from research_core.patterns.lei_v1.legs import Legs
from research_core.patterns.lei_v1.structure import StructureSet
from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan

PATTERN_ID = "LEI_W_BOTTOM"
SUBTYPES = ("LW", "LW_lower_second")
WAIT_SESSIONS = double_turns.WAIT_SESSIONS
SHAPE = double_turns.Shape("bottom", PATTERN_ID, SUBTYPES, "l1", "l2", "second_lower", "breakout")


def scan(bars: Bars, structures: StructureSet | None = None, legs: Legs | None = None) -> DetectorScan:
    return double_turns.scan(bars, SHAPE, structures, legs)


def near_misses(bars: Bars, structures: StructureSet | None = None, legs: Legs | None = None) -> list[NearMiss]:
    return double_turns.near_misses(bars, SHAPE, structures, legs)


def after_breakout(bars: Bars, event: DetectorEvent) -> double_turns.NecklineState:
    """First later close back below the neckline, and first later close below the lower bottom."""
    return double_turns.after_breakout(bars, event, SHAPE)
