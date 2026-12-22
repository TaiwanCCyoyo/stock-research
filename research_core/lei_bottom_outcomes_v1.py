"""WP2 labels of the Lei bottom study, computed once for every stock-day WP1 fixed, behind an `OutcomePermit`.

`label_stock` reads prices after t0. WP2 calls it for all stock-days of all pairs in one pass, saves the
table with its SHA-256, and then publishes only `first_step`: denominators, unknown rates and reasons. The
differences (`lei_bottom_scoring_v1`) read the same table afterwards and never relabel.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

import pandas as pd

from research_core import lei_bottom_scoring_v1 as scoring
from research_core import lei_bottom_v1 as lei
from research_core import ma_bull_terrain_v1 as mbt
from research_core.lei_bottom_run_v1 import OutcomePermit

DEFINITION_ID = f"{lei.DEFINITION_ID}/wp2-labels"
OMA_KINDS = {"up": lei.UP, "down": lei.DOWN, "undecided": lei.UNDECIDED, "stopped": lei.UNDECIDED}
LABEL_COLUMNS = (
    "code", "t", "kind", "reason", "day", "kind_skip", "full", "kind20", "reason20", "kind_oma", "lower_unreachable", "ret20", "ret60", "ret120",
)  # fmt: skip


def label_stock(permit: OutcomePermit, code: str, bars: mbt.Bars, days: Iterable[tuple[int, float]], last: int) -> pd.DataFrame:
    """Every outcome of one stock's (t, ATR14) days: main, S3, S4, O20 and OMA, and the later returns."""
    if not isinstance(permit, OutcomePermit):
        raise PermissionError("outcomes stay closed until open_outcomes() has checked the exposure event")
    close, valid = bars.close, bars.valid
    average = mbt.outcome_average(close, valid)
    rows: list[dict[str, Any]] = []
    for t, atr0 in sorted(set(days)):
        main = lei.race(close, valid, t, atr0, last)
        short = lei.race(close, valid, t, atr0, last, lei.SHORT_HORIZON)
        rows.append({
            "code": code,
            "t": t,
            "kind": main.kind,
            "reason": _reason(bars, t, main, last),
            "day": -1 if main.day is None else main.day,
            "kind_skip": lei.race(close, valid, t, atr0, last, skip_missing=True).kind,
            "full": bool(valid[t + 1 : t + 1 + lei.HORIZON].all()),
            "kind20": short.kind,
            "reason20": _reason(bars, t, short, last),
            "kind_oma": OMA_KINDS[mbt.label_outcome(bars, t, atr0, last, average).kind],
            "lower_unreachable": main.lower_unreachable,
            **{f"ret{k}": lei.later_return(close, valid, t, k, last) for k in (20, 60, 120)},
        })
    return pd.DataFrame(rows, columns=pd.Index(LABEL_COLUMNS))


def _reason(bars: mbt.Bars, t: int, result: lei.Race, last: int) -> str:
    return lei.unknown_reason(bars.status, t + result.day, last) if result.kind == lei.UNKNOWN and result.day is not None else ""


def attach(labels: pd.DataFrame, events: pd.DataFrame, pairs: pd.DataFrame, status: pd.DataFrame, matching: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(matched events, their pairs) of one matching with the saved labels joined; a missing label is an error."""
    own = status.loc[status["matching"].eq(matching) & status["status"].eq("matched"), "event_id"]
    kept = events.loc[events["event_id"].isin(own)].merge(labels.rename(columns={"t": "t0"}), on=["code", "t0"], how="left", validate="many_to_one")
    mine = pairs.loc[pairs["matching"].eq(matching)].merge(labels, on=["code", "t"], how="left", validate="many_to_one")
    if len(kept) != len(own) or kept["kind"].isna().any() or mine["kind"].isna().any() or set(mine["event_id"]) != set(own):
        raise ValueError(f"{matching}: the saved labels do not cover WP1's events and pairs")
    return kept, mine


def first_step(labels: pd.DataFrame, events: pd.DataFrame, pairs: pd.DataFrame, status: pd.DataFrame, matchings: Sequence[str]) -> dict[str, Any]:
    """V0 gate 2's only output: unknown rates of every matching (and of O20), never how the known ones ended.

    `stop` lists the main comparisons over 10%: report the reasons before any difference is computed. The
    others only close their own column.
    """
    gates: dict[str, Any] = {}
    for name in matchings:
        kept, mine = attach(labels, events, pairs, status, name)
        gates[name] = scoring.unknown_gate(kept, mine)
        if name in ("P1", "P2"):
            short = [f.assign(kind=f["kind20"], reason=f["reason20"]) for f in (kept, mine)]
            gates[f"O20:{name}"] = scoring.unknown_gate(*short)
    main = [name for name in ("P1", "P2") if name in gates]
    return {"definition": DEFINITION_ID, "gates": gates, "stop": [name for name in main if gates[name]["stop"]]}
