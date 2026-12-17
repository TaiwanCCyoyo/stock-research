"""Row-for-row comparison of `pattern-state.v1` with PR17's stored per-stock detector parts.

PR17 stored, per stock, `pattern_states`, `detector_unknowns` and `raw_events` for all 12
detectors. This module recomputes a stock from the same pinned prices and compares:

- every state column on the rows this family stores, and that PR17 has no true state outside them
  (calendar padding before the first and after the last quote is not stored);
- the unknown reasons, expanded from spans to one row per unknown session;
- the raw events: session, subtype, window start, pivot/support/lower (exact floats),
  `details_json`, and both cooldown flags.

Not compared, because they are PR17 run identity or an overlay and not detector output:
`event_id`, `definition_id`, `input_id`, `base_eligible`, `eligibility_reason`, the cohort
columns. Nothing here reads outcome labels (`base_labels` is never opened).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core.pattern_state_v1 import StockResult

LOGGER = logging.getLogger(__name__)


@dataclass
class Comparison:
    code: str
    problems: list[str] = field(default_factory=list)
    states_compared: int = 0
    unknown_rows: int = 0
    events: int = 0

    @property
    def equal(self) -> bool:
        return not self.problems


def part_directories(parts_root: Path, codes: Iterable[str]) -> dict[str, Path]:
    """Map code -> PR17 part directory by reading each part's `security_id` column only."""
    wanted = {f"TW:{code}" for code in codes}
    found: dict[str, Path] = {}
    for directory in sorted(parts_root.iterdir()):
        if len(found) == len(wanted):
            break
        states = directory / "pattern_states.parquet"
        if not states.is_file():
            continue
        security = pd.read_parquet(states, columns=["security_id"])["security_id"].iloc[0]
        if security in wanted:
            found[security[3:]] = directory
    missing = sorted(wanted - {f"TW:{code}" for code in found})
    if missing:
        raise FileNotFoundError(f"no PR17 part for {missing}")
    return found


def _same_floats(left: pd.Series, right: pd.Series) -> bool:
    a, b = left.to_numpy(dtype=float, na_value=np.nan), right.to_numpy(dtype=float, na_value=np.nan)
    return bool(np.array_equal(a, b, equal_nan=True))


def compare_stock(result: StockResult, part: Path) -> Comparison:
    """Compare one recomputed stock with its PR17 part; `result` must carry `detail`."""
    comparison = Comparison(result.code)
    problems = comparison.problems
    if result.detail is None:
        raise ValueError("compare needs compute_stock(..., detail=True)")
    columns = [name for name in result.daily.columns if name not in ("Code", "Date")]
    states = pd.read_parquet(part / "pattern_states.parquet")
    states.index = pd.DatetimeIndex(states["t0"])
    mine = pd.DatetimeIndex(result.daily["Date"])
    if set(columns) - set(states.columns):
        problems.append(f"PR17 lacks columns {sorted(set(columns) - set(states.columns))}")
        return comparison
    stored = states.loc[mine, columns].reset_index(drop=True)
    for name in columns:
        if not np.array_equal(stored[name].to_numpy(), result.daily[name].to_numpy()):
            problems.append(f"state {name} differs on {int((stored[name].to_numpy() != result.daily[name].to_numpy()).sum())} rows")
    comparison.states_compared = len(mine) * len(columns)
    outside = states.loc[~states.index.isin(list(mine))][columns]
    # Detectors may report a known 0 on a calendar row that has no quote at all; it is never a
    # true state, and such rows are not stored (first to last official quote only).
    if len(outside) and bool((outside == 1).any().any()):
        problems.append("PR17 has a true state outside the observed quote span")
    calendar = pd.DatetimeIndex(states["t0"])
    unknowns = pd.read_parquet(part / "detector_unknowns.parquet", columns=["pattern_id", "subtype_id", "calendar_index", "reason"])
    unknowns["Date"] = calendar[unknowns["calendar_index"].to_numpy()]
    unknowns = unknowns[unknowns["Date"].isin(list(mine))]
    spans: list[tuple[Any, ...]] = []
    positions = {day: i for i, day in enumerate(calendar)}
    for row in result.unknowns.to_dict("records"):
        first, last = positions[row["start_date"]], positions[row["end_date"]]
        spans.extend((row["pattern_id"], row["subtype_id"], int(index), row["reason"]) for index in range(first, last + 1))
    mine_unknown = pd.DataFrame(spans, columns=pd.Index(["pattern_id", "subtype_id", "calendar_index", "reason"]))
    key = ["pattern_id", "subtype_id", "calendar_index"]
    left = cast(pd.DataFrame, mine_unknown).sort_values(by=key, ignore_index=True)
    right = cast(pd.DataFrame, unknowns[[*key, "reason"]]).sort_values(by=key, ignore_index=True)
    if not left.equals(right):
        problems.append(f"unknown reasons differ ({len(left)} vs {len(right)} rows)")
    comparison.unknown_rows = len(right)
    events = pd.read_parquet(part / "raw_events.parquet")
    events = events[events["t0"].isin(list(mine.strftime("%Y-%m-%d")))]
    audit = result.detail
    if len(events) != len(audit):
        problems.append(f"event count {len(audit)} vs PR17 {len(events)}")
    else:
        order = ["pattern_id", "subtype_id", "calendar_index"]
        theirs = cast(pd.DataFrame, events).sort_values(by=order, ignore_index=True)
        ours = audit.rename(columns={"t0_index": "calendar_index"}).sort_values(by=order, ignore_index=True)
        for name in ("pattern_id", "subtype_id", "calendar_index", "details_json", "subtype_retained", "union_day_retained"):
            if not (theirs[name].to_numpy() == ours[name].to_numpy()).all():
                problems.append(f"event column {name} differs")
        if not (theirs["window_start"].to_numpy() == ours["window_start_index"].to_numpy()).all():
            problems.append("event window_start differs")
        for name in ("pivot", "support", "lower"):
            if not _same_floats(cast(pd.Series, theirs[name]), cast(pd.Series, ours[name])):
                problems.append(f"event column {name} differs")
    comparison.events = len(events)
    return comparison


def summarize(comparisons: Sequence[Comparison]) -> dict[str, object]:
    return {
        "stocks": len(comparisons),
        "equal_stocks": sum(c.equal for c in comparisons),
        "state_cells": sum(c.states_compared for c in comparisons),
        "unknown_rows": sum(c.unknown_rows for c in comparisons),
        "events": sum(c.events for c in comparisons),
        "problems": {c.code: c.problems for c in comparisons if c.problems},
    }


def tables_equal(left: Path, right: Path) -> dict[str, bool]:
    """Value equality of the three tables of two built directories (row order included)."""
    import pyarrow.parquet as pq

    from research_core.pattern_state_v1 import FILES

    return {name: bool(pq.read_table(left / file).equals(pq.read_table(right / file))) for name, file in FILES.items()}


def tail_check(code: str, prepared: pd.DataFrame, full: StockResult, *, sessions: int, last: int = 20) -> dict[str, object]:
    """Does recomputing only the last `sessions` rows reproduce the last `last` states of the full run?

    The answer is empirical: H1's detector walks a whole valid segment, so a short tail may not
    equal the full recompute. Every state column and every event in the compared window counts.
    """
    from research_core.pattern_state_v1 import compute_stock

    tail = compute_stock(code, prepared.iloc[-sessions:], detail=False)
    columns = [name for name in full.daily.columns if name not in ("Code", "Date")]
    dates = pd.DatetimeIndex(full.daily["Date"])
    window = dates[-last:]
    a = full.daily.set_index("Date").loc[window, columns]
    b = tail.daily.set_index("Date").reindex(window)[columns]
    differing = [name for name in columns if not np.array_equal(np.asarray(a[name]), np.asarray(b[name]), equal_nan=True)]
    ev_full = full.events[full.events["confirmed_at"].isin(list(window))].drop(columns=["window_start_date"])
    ev_tail = tail.events[tail.events["confirmed_at"].isin(list(window))].drop(columns=["window_start_date"])
    same_events = len(ev_full) == len(ev_tail) and ev_full.reset_index(drop=True).equals(ev_tail.reset_index(drop=True))
    return {"code": code, "sessions": sessions, "last": last, "differing_columns": differing, "events_equal": bool(same_events)}
