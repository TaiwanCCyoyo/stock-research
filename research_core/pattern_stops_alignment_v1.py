"""Alignment check against PR 61 (`pattern-stops-alignment.v1`); written now, run only after authorization.

Mission section C: before any result is read, this study's own code must reproduce PR 61's
`tasks/20261021-momentum-only-doubling/results/set_summary-all-full.parquet` counts for CORE
(`A1&A2:daily`) and `C-base-daily` (targets 2/3/5 x H252/H504; `known_n`, `hit_n`,
`loss_n`; split `all`, era `all`, row_kind `full`), and 200 CORE events drawn with seed
20261105 must carry the same labels as `multiple_outcomes_v1.outcomes_for_targets`.
Any difference stops the study; no rule is adjusted.

Nothing here reads a file of results or prices. `compare_with_set_summary` takes a frame
the caller loads, and the unit tests give it a synthetic one.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.momentum_only_v1 import BASELINE_LOOKBACK, quality_unknown
from research_core.multiple_outcomes_v1 import outcomes_for_targets
from research_core.pattern_stops_grades_v1 import Graded

LOGGER = logging.getLogger(__name__)
DEFINITION_ID = "pattern-stops-alignment.v1"
SAMPLE_SEED = 20261105
SAMPLE_SIZE = 200
TARGETS = (2.0, 3.0, 5.0)
HORIZONS = (252, 504)
GROUP_IDS = {"CORE": "A1&A2:daily", "C-base": "C-base-daily"}
COUNT_COLUMNS = ("known_n", "hit_n", "loss_n")
Key = tuple[str, int, float]  # (group_id, horizon, target_multiple)


def stock_counts(close: NDArray[np.float64], jump: NDArray[np.bool_], events: NDArray[np.bool_]) -> dict[tuple[int, float], tuple[int, int, int]]:
    """(known_n, hit_n, loss_n) of one stock's events per (horizon, target), PR 61's definition.

    known: main-eligible and no unexplained jump in the result window (lookback 0 for the
    daily groups). hit/loss: the label is `hit` / `loss` among known events.
    """
    close = np.asarray(close, dtype=float)
    result: dict[tuple[int, float], tuple[int, int, int]] = {}
    for horizon in HORIZONS:
        quality = quality_unknown(np.asarray(jump, dtype=bool), BASELINE_LOOKBACK["C-base-daily"], horizon)
        for target, frame in outcomes_for_targets(close, horizon, TARGETS).items():
            known = frame["main_eligible"].to_numpy(dtype=bool) & ~quality & events
            label = frame["label"].to_numpy(dtype=object)
            result[horizon, target] = (int(known.sum()), int((known & (label == "hit")).sum()), int((known & (label == "loss")).sum()))
    return result


def total_counts(per_stock: Sequence[Mapping[tuple[int, float], tuple[int, int, int]]]) -> dict[tuple[int, float], tuple[int, int, int]]:
    """Sum per-stock counts before any rate is formed."""
    total: dict[tuple[int, float], tuple[int, int, int]] = {}
    for counts in per_stock:
        for key, values in counts.items():
            previous = total.get(key, (0, 0, 0))
            total[key] = (previous[0] + values[0], previous[1] + values[1], previous[2] + values[2])
    return total


@dataclass(frozen=True)
class Mismatch:
    key: Key
    column: str
    expected: object
    actual: object


def compare_with_set_summary(summary: pd.DataFrame, computed: Mapping[str, Mapping[tuple[int, float], tuple[int, int, int]]]) -> list[Mismatch]:
    """Exact, entry-by-entry comparison with PR 61's frame; an empty list means aligned.

    `computed` maps `CORE` / `C-base` to `total_counts` output. A missing PR 61 row, a
    duplicated one or a missing group is itself a mismatch, never skipped.
    """
    needed = {"group_id", "horizon", "target_multiple", "split", "era", "row_kind", *COUNT_COLUMNS}
    if not needed <= set(summary.columns):
        raise ValueError(f"summary lacks columns {sorted(needed - set(summary.columns))}")
    selected = summary[(summary["split"] == "all") & (summary["era"] == "all") & (summary["row_kind"] == "full")]
    mismatches: list[Mismatch] = []
    for name, group_id in GROUP_IDS.items():
        if name not in computed:
            mismatches.append(Mismatch((group_id, 0, 0.0), "group", "present", "missing"))
            continue
        for horizon in HORIZONS:
            for target in TARGETS:
                key = (group_id, horizon, target)
                rows = pd.DataFrame(selected[(selected["group_id"] == group_id) & (selected["horizon"] == horizon) & (selected["target_multiple"] == target)])
                if len(rows) != 1:
                    mismatches.append(Mismatch(key, "rows", 1, len(rows)))
                    continue
                for column, actual in zip(COUNT_COLUMNS, computed[name][horizon, target], strict=True):
                    expected = int(rows[column].iloc[0])
                    if expected != int(actual):
                        mismatches.append(Mismatch(key, column, expected, int(actual)))
    return mismatches


def sample_events(events: Sequence[tuple[str, int]], *, size: int = SAMPLE_SIZE, seed: int = SAMPLE_SEED) -> list[tuple[str, int]]:
    """Seeded draw without replacement from (code, index) events; the pool is sorted first so order cannot matter."""
    pool = sorted(set(events))
    if len(pool) < size:
        raise ValueError(f"only {len(pool)} events, need {size}")
    chosen = np.random.default_rng(seed).choice(len(pool), size=size, replace=False)
    return [pool[int(i)] for i in np.sort(chosen)]


def expected_label(cell_code: int, target: float) -> str | None:
    """Label a graded cell implies for a target at H504; None for an ungraded cell.

    A cell reached the target when its multiple is at least `target` (cells 1-2: 5x, 3-4: 3x,
    5-6: 2x). Below 2x, the label is the 2x path's `flat-win` or `loss` and no higher target was hit.
    """
    if cell_code == 0:
        return None
    reached = {1: 5.0, 2: 5.0, 3: 3.0, 4: 3.0, 5: 2.0, 6: 2.0}.get(cell_code)
    if reached is not None:
        return "hit" if target <= reached else "no-hit"
    return "no-hit" if cell_code in (7, 8) else None


Status = str  # "valid" | "unknown" | "censored"


@dataclass(frozen=True)
class EventComparison:
    """One sampled event: new grade versus `outcomes_for_targets`, gradability included.

    `new_status` / `old_status` are `valid` (gets one of the 8 cells / all three old labels
    known on a complete calendar), `unknown` (data quality or unresolved path) or
    `censored` (calendar shorter than 504 sessions). `labels` holds (target, new, old) only
    for an event valid on both sides. `agrees` is true only when the statuses are equal and,
    for a valid event, every target agrees; two unknown or censored events agree on
    status alone and are never counted as a label match (`label_compared` is false).
    """

    position: int
    new_status: Status
    old_status: Status
    labels: tuple[tuple[float, str, str], ...]
    agrees: bool
    label_compared: bool


def _target_agrees(code: int, target: float, old: str) -> bool:
    new = expected_label(code, target)
    if new is None:
        return False
    if new == "hit":
        return old == "hit"
    if target == 2.0:
        return old == ("flat-win" if code == 7 else "loss" if code == 8 else "")
    return old in ("flat-win", "loss")  # a higher multiple's no-hit needs a known non-hit label, never unknown


def compare_events(graded: Graded, close: NDArray[np.float64], jump: NDArray[np.bool_], positions: Sequence[int]) -> list[EventComparison]:
    """One comparison row per sampled position at H504 (mission C, 200 events).

    Old gradability is PR 61's: complete calendar, no unexplained jump in the result window
    (lookback 0) and all three targets known. New gradability is a nonzero cell. A
    difference in gradability or status is a mismatch, whatever the labels say.
    """
    close = np.asarray(close, dtype=float)
    frames = outcomes_for_targets(close, 504, TARGETS)
    quality = quality_unknown(np.asarray(jump, dtype=bool), BASELINE_LOOKBACK["C-base-daily"], 504)
    full = frames[2.0]["calendar_full"].to_numpy(dtype=bool)
    eligible = np.logical_and.reduce([frames[t]["main_eligible"].to_numpy(dtype=bool) for t in TARGETS])
    rows: list[EventComparison] = []
    for position in positions:
        if not 0 <= position < len(close):
            raise ValueError(f"position {position} lies outside the calendar")
        code = int(graded.cell[position])
        new_status = "valid" if code else "censored" if graded.censored[position] else "unknown"
        old_status = "censored" if not full[position] else "unknown" if quality[position] or not eligible[position] else "valid"
        labels: tuple[tuple[float, str, str], ...] = ()
        agrees = new_status == old_status
        compared = False
        if new_status == "valid" and old_status == "valid":
            old_labels = {t: str(frames[t]["label"].iloc[position]) for t in TARGETS}
            labels = tuple((t, expected_label(code, t) or "", old_labels[t]) for t in TARGETS)
            agrees = all(_target_agrees(code, t, old_labels[t]) for t in TARGETS)
            compared = True
        rows.append(EventComparison(position, new_status, old_status, labels, agrees, compared))
    return rows


def label_mismatches(rows: Sequence[EventComparison]) -> list[EventComparison]:
    """The comparison rows that do not agree; an empty list means no difference; callers also need some `label_compared` row."""
    return [row for row in rows if not row.agrees]
