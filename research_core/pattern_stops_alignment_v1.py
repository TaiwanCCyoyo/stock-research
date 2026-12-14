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


def label_mismatches(graded: Graded, close: NDArray[np.float64], positions: Sequence[int]) -> list[tuple[int, float, str, str]]:
    """Compare a stock's grade at `positions` with `outcomes_for_targets` at H504; (index, target, new, old) per difference.

    Only graded cells are compared; an ungraded event has no cell to disagree with.
    """
    frames = outcomes_for_targets(np.asarray(close, dtype=float), 504, TARGETS)
    problems: list[tuple[int, float, str, str]] = []
    for position in positions:
        code = int(graded.cell[position])
        for target in TARGETS:
            old = str(frames[target]["label"].iloc[position])
            new = expected_label(code, target)
            if new is None:
                continue
            if new == "hit" and old != "hit":
                problems.append((position, target, new, old))
            elif new == "no-hit" and old == "hit":
                problems.append((position, target, new, old))
            elif code == 7 and target == 2.0 and old != "flat-win":
                problems.append((position, target, "flat-win", old))
            elif code == 8 and target == 2.0 and old != "loss":
                problems.append((position, target, "loss", old))
    return problems
