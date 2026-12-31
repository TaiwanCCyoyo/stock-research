"""Outcome labels of the LP x support/resistance study: the first code of it that reads prices after t0 (`lp-support.v1`).

Preregistration `tasks/20261226-lp-support-resistance/mission.md`, M1 (outcome), M8 (unknown first) and M10 (R3). Every
planned event of the counts gets one row, the unknown ones with their reason; nothing here says how the known ones
ended. `lp_support_model_v1` and `lp_support_report_v1` compare afterwards.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core import lei_bottom_v1 as lei
from research_core import lp_support_model_v1 as model
from research_core import technical_daily_v1 as tech
from research_core.ma_bull_terrain_counts_v1 import prepared_valid
from research_core.ma_bull_terrain_wp2_v1 import day_status
from research_core.study_steps_v1 import OutcomePermit, RedoStep

LABEL_COLUMNS = ("code", "t0", "kind", "unknown_reason", "day", "kind_skip")


def label_stock(permit: OutcomePermit, code: str, reference: pd.DataFrame, days: Sequence[tuple[int, float]]) -> pd.DataFrame:
    """One row per (t0, ATR14 the counts saved) of one stock: the outcome, why it is unknown, and R3's outcome.

    `reference` is the stock as the counts read it. A day t0 that is not valid any more, or an ATR14 that is not the one
    the counts saved, means that these are other prices, and stops the step. `day` is the sessions from t0 to the deciding or unknown day, -1 without one.
    """
    if not isinstance(permit, OutcomePermit):
        raise PermissionError("outcomes stay closed until study_steps_v1.open_outcomes has checked the counts and the exposure event")
    masked, _ = prepared_valid(reference)
    daily, _ = tech.compute_technical(code, masked)
    atr = daily.set_index("Date")["ATR14"].reindex(masked.index).to_numpy(dtype=np.float64, na_value=np.nan)
    close = masked["Close"].to_numpy(dtype=np.float64, na_value=np.nan)
    valid, status, last = masked["Quality"].to_numpy(dtype=bool), day_status(reference, masked), len(masked) - 1
    rows: list[dict[str, Any]] = []
    for t0, atr0 in days:
        if not valid[t0] or atr[t0] != atr0:
            raise RedoStep(f"{code} at {t0}: the counts saw ATR14 {atr0!r}, these prices give {atr[t0]!r}; count again on the current generation")
        found = lei.race(close, valid, t0, atr0, last)
        unknown = found.kind == lei.UNKNOWN and found.day is not None
        rows.append({
            "code": code,
            "t0": t0,
            "kind": found.kind,
            "unknown_reason": lei.unknown_reason(status, t0 + cast(int, found.day), last) if unknown else None,
            "day": -1 if found.day is None else found.day,
            "kind_skip": lei.race(close, valid, t0, atr0, last, skip_missing=True).kind,
        })
    return label_table(rows)


def label_table(rows: Sequence[dict[str, Any]]) -> pd.DataFrame:
    """The label table with fixed columns and types, also when it has no row."""
    frame = pd.DataFrame(list(rows), columns=pd.Index(LABEL_COLUMNS))
    return frame.astype({c: object if c in ("code", "unknown_reason") else np.int64 for c in LABEL_COLUMNS})


def planned_labels(permit: OutcomePermit, labels: pd.DataFrame) -> pd.DataFrame:
    """The labels on the key of the planned rows: an event that two comparisons share appears once for each."""
    rows = permit.planned[list(permit.key)].merge(labels, on=["code", "t0"], how="left", validate="many_to_one")
    if rows["kind"].isna().to_numpy().any() or len(labels) != len(permit.planned.drop_duplicates(["code", "t0"])):
        raise RedoStep("the labels do not cover exactly the planned events; label again")
    return rows


def labelled_events(permit: OutcomePermit, events: pd.DataFrame, labels: pd.DataFrame) -> pd.DataFrame:
    """The sample that every open comparison shares, with what the counts knew at t0 and the outcome columns.

    `labels` has the planned key, as `planned_labels` and `study_steps_v1.comparable_labels` give it.
    """
    parts = [labels.loc[labels["comparison"].eq(name), list(LABEL_COLUMNS)].sort_values(["code", "t0"]).reset_index(drop=True) for name in permit.comparisons]
    for other in parts[1:]:
        if not other.equals(parts[0]):
            raise RedoStep("the open comparisons are not about the same events; count again")
    joined = parts[0].merge(events, on=["code", "t0"], how="left", validate="one_to_one", indicator=True)
    if not joined["_merge"].eq("both").all():
        raise RedoStep("planned events are missing from the counts' event table; count again")
    if wrong := label_problems(joined):
        raise RedoStep(f"labels that `label_stock` cannot have made: {wrong}; label again")
    return joined.drop(columns="_merge").astype({c: np.int64 for c in ("kind", "day", "kind_skip")})


def label_problems(table: pd.DataFrame) -> dict[str, int]:
    """Rows by what is impossible in them, so that a damaged table never reads as undecided or "not up"."""
    # as numbers with their fractions: a cast would turn 1.5 into an outcome before anyone looks at it
    kind, again, day = (np.asarray(pd.to_numeric(table[c], errors="coerce"), dtype=np.float64) for c in ("kind", "kind_skip", "day"))
    unknown, undecided = kind == lei.UNKNOWN, kind == lei.UNDECIDED
    decided_day = (day >= 1) & (day <= lei.HORIZON)
    found = {
        "a day that is not a whole number": day != np.floor(day),
        "no such outcome": ~np.isin(kind, (lei.UP, lei.DOWN, lei.UNDECIDED, lei.UNKNOWN)),
        "no such outcome with missing days stepped over": ~np.isin(again, (lei.UP, lei.DOWN, lei.UNDECIDED)),
        "a known outcome that changes without a missing day": ~unknown & (again != kind),
        "a day outside the window, or none where one decided": np.where(undecided, day != -1, ~decided_day),
        "an unknown outcome without its reason": unknown & ~table["unknown_reason"].isin(lei.UNKNOWN_REASONS).to_numpy(dtype=bool),
        "a reason on a known outcome": ~unknown & table["unknown_reason"].notna().to_numpy(dtype=bool),
    }
    return {what: int(rows.sum()) for what, rows in found.items() if rows.any()}


def unknown_report(permit: OutcomePermit, sample: pd.DataFrame) -> dict[str, Any]:
    """M8 after the labels, before anything is learned: events, unknown outcomes, shares and reasons; never how the known ones ended.

    `stop` names the fixed groups over the limit; one is enough to compare nothing.
    """
    groups = model.unknown_groups(sample, permit.comparisons)
    lost = sample.loc[sample["unknown_reason"].notna()]
    return {
        "definition": f"{model.DEFINITION_ID}/unknown",
        "limit": model.MAX_UNKNOWN,
        "groups": {name: {**g, "share": None if math.isnan(g["share"]) else g["share"]} for name, g in groups.items()},
        "reasons": {str(k): int(v) for k, v in sorted(lost["unknown_reason"].value_counts().items())},
        "unknown_by_year": {int(cast(Any, k)): int(v) for k, v in lost.groupby("year").size().items()},
        "stop": [name for name, g in groups.items() if not g["passes"]],
    }
