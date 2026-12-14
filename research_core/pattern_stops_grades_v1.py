"""Phase 2 of the pattern-stops study: the 8-cell grade and its integer counts (`pattern-stops-grades.v1`).

Mission M2. The anchor is the research close at t0 and the path is t0+1..t0+504. Labels
come from `multiple_outcomes_v1.outcomes_for_targets` at 2x, 3x and 5x, so a close equal to
k x anchor is a hit and a terminal close equal to the anchor counts as "closed higher".
PR 61's effective-label rule applies on top: an unexplained jump inside the result window
makes the event unknown. An event is graded only when all three targets are known on a
complete 504-session calendar; every other event is `unknown` (path or quality) or
`censored` (calendar incomplete) and is counted separately, never as a miss.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from research_core.momentum_only_v1 import BASELINE_LOOKBACK, quality_unknown
from research_core.multiple_outcomes_v1 import outcomes_for_targets

LOGGER = logging.getLogger(__name__)
DEFINITION_ID = "pattern-stops-grades.v1"
HORIZON = 504
YEAR_ONE = 252
TARGETS = (2.0, 3.0, 5.0)
# Daily groups use lookback 0 (C-base-daily); the result window is the only jump window used.
LOOKBACK = BASELINE_LOOKBACK["C-base-daily"]

CELLS = ("y1_5x", "y2_5x", "y1_3x", "y2_3x", "y1_2x", "y2_2x", "below2_close_ge_anchor", "below2_close_lt_anchor")
UNKNOWN = 0  # cell code 0; codes 1..8 index CELLS
CUMULATIVE = {"R2": 6, "R3": 4, "R5": 2}  # the first n cells
METRICS = ("event_n", "known_n", *CELLS, "unknown_n", "censored_n", "full_unknown_n")
CELL_METRIC_OFFSET = METRICS.index(CELLS[0])


@dataclass(frozen=True)
class Graded:
    """One stock's grade at every calendar position (not only events)."""

    cell: NDArray[np.int8]  # 0 unknown/censored, 1..8 index CELLS
    censored: NDArray[np.bool_]  # calendar window shorter than 504 sessions after t0
    day_2: NDArray[np.int64]  # first-hit offset in sessions, -1 when the hit is absent or unknown
    day_3: NDArray[np.int64]
    day_5: NDArray[np.int64]


def _offsets(frame_offsets: object) -> NDArray[np.int64]:
    values = np.asarray(frame_offsets, dtype=float)
    return np.where(np.isfinite(values), values, -1).astype(np.int64)


def grade_stock(close: NDArray[np.float64], jump: NDArray[np.bool_]) -> Graded:
    """Grade every position of one stock; `close` is the research close with NaN for invalid sessions."""
    close = np.asarray(close, dtype=float)
    jump = np.asarray(jump, dtype=bool)
    if close.ndim != 1 or close.shape != jump.shape:
        raise ValueError("close and jump must be one-dimensional arrays of equal length")
    frames = outcomes_for_targets(close, HORIZON, TARGETS)
    n = len(close)
    quality = quality_unknown(jump, LOOKBACK, HORIZON)
    full = frames[2.0]["calendar_full"].to_numpy(dtype=bool)
    known = ~quality
    label = {}
    for target, frame in frames.items():
        known &= frame["main_eligible"].to_numpy(dtype=bool)
        label[target] = frame["label"].to_numpy(dtype=object)
    day = {target: _offsets(frames[target]["first_hit_offset"].to_numpy(dtype=float, na_value=np.nan)) for target in TARGETS}
    cell = np.zeros(n, dtype=np.int8)
    assigned = np.zeros(n, dtype=bool)
    for target, first_year in ((5.0, 1), (3.0, 3), (2.0, 5)):
        hit = known & ~assigned & (label[target] == "hit")
        year_one = hit & (day[target] <= YEAR_ONE)
        cell[year_one] = first_year
        cell[hit & ~year_one] = first_year + 1
        assigned |= hit
    rest = known & ~assigned
    cell[rest & (label[2.0] == "flat-win")] = 7
    cell[rest & (label[2.0] == "loss")] = 8
    graded = cell != UNKNOWN
    return Graded(
        cell=cell,
        censored=~full,
        day_2=np.where(graded, day[2.0], -1),
        day_3=np.where(graded, day[3.0], -1),
        day_5=np.where(graded, day[5.0], -1),
    )


def event_counts(graded: Graded, events: NDArray[np.bool_], year_index: NDArray[np.intp], n_years: int) -> NDArray[np.int32]:
    """Integer counts `[year, metric]` of one stock's events (`METRICS`); years are t0 years.

    `known_n` is the number of graded events (sum of the 8 cells). `unknown_n` counts every
    ungraded event; `censored_n` those whose calendar is incomplete; `full_unknown_n` the
    ungraded events whose calendar is complete (PR 61's naming).
    """
    events = np.asarray(events, dtype=bool)
    counts = np.zeros((n_years, len(METRICS)), dtype=np.int32)
    if not events.any():
        return counts
    years = year_index[events]
    cell = graded.cell[events]
    censored = graded.censored[events]
    counts[:, 0] = np.bincount(years, minlength=n_years)
    counts[:, 1] = np.bincount(years[cell != UNKNOWN], minlength=n_years)
    for code in range(1, len(CELLS) + 1):
        counts[:, CELL_METRIC_OFFSET + code - 1] = np.bincount(years[cell == code], minlength=n_years)
    counts[:, METRICS.index("unknown_n")] = np.bincount(years[cell == UNKNOWN], minlength=n_years)
    counts[:, METRICS.index("censored_n")] = np.bincount(years[censored], minlength=n_years)
    counts[:, METRICS.index("full_unknown_n")] = np.bincount(years[(cell == UNKNOWN) & ~censored], minlength=n_years)
    return counts


def cumulative_counts(cube: NDArray[np.integer]) -> NDArray[np.int64]:
    """`[..., 4]` of known_n, R2 count, R3 count, R5 count from a `[..., metric]` cube.

    R2 is the sum of the first six cells (reached 2x within two years or better), R3 the
    first four, R5 the first two (M2).
    """
    cells = cube[..., CELL_METRIC_OFFSET : CELL_METRIC_OFFSET + len(CELLS)].astype(np.int64)
    return np.stack([cube[..., METRICS.index("known_n")].astype(np.int64), *(cells[..., :n].sum(axis=-1) for n in CUMULATIVE.values())], axis=-1)
