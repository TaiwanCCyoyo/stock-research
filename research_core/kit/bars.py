"""How one bar steps on from the last kept one: the three-bar landmark's only comparison.

Moved here unchanged from `research_core.patterns.lei_v1.structure`, which still offers the same objects to the earlier studies.
What is made of the steps, such as a landmark, belongs to the pattern or the study.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

UP, DOWN, OUTSIDE = "up", "down", "outside"


def step_kind(hi: NDArray[np.float64], lo: NDArray[np.float64], r: int, i: int) -> str | None:
    """Step between kept bars r -> i, or None when i is contained in r."""
    higher, lower = hi[i] > hi[r], lo[i] < lo[r]
    if higher and lower:
        return OUTSIDE
    if higher:
        return UP
    if lower:
        return DOWN
    return None
