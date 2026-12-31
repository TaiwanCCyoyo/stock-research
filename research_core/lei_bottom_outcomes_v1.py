"""WP2 labels of the Lei bottom study, computed once for every stock-day WP1 fixed, behind an `OutcomePermit`.

`label_stock` reads prices after t0. WP2 calls it for all stock-days of all pairs in one pass, saves the
table with its SHA-256, and then publishes only `first_step`: denominators, unknown rates and reasons. The
differences (`lei_bottom_scoring_v1`) read the same table afterwards and never relabel.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

from research_core import lei_bottom_scoring_v1 as scoring
from research_core import lei_bottom_v1 as lei
from research_core import ma_bull_terrain_v1 as mbt
from research_core.lei_bottom_run_v1 import CONFIRMATION_LINK, OutcomePermit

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


MAIN = ("P1", "P2")
LEG_ONLY = "D1"  # the descriptive leg-only 2B (V6); it follows P1
# I family: the condition column and whether it uses the main pairs or its own (`resistance:P1`, ...).
CELL_CONDITIONS = {"electronics": False, "market_up": False, "resistance": True, "support": True}


def condition_gates(events: pd.DataFrame) -> dict[str, Any]:
    """V5 for the I family: how often the condition itself cannot be judged, per item (`market_up:P1`, ...).

    The denominator is every event of the pattern after the cooldown, before any grouping or exclusion. Over 10%
    closes that item alone (p = 1, still one of the eight in Holm). Fixed after WP1's unknown counts were seen and
    before any outcome was read. `events` is WP1's event table; no outcome is used. No event: no rate, nothing passes.
    """
    out: dict[str, Any] = {}
    for condition in CELL_CONDITIONS:
        for main in MAIN:
            own = events.loc[events["comparison"].eq(main)]
            state, year = own[condition].to_numpy(), own["year"].to_numpy()
            if not np.isin(state, (-1, 0, 1)).all():
                raise ValueError(f"{condition}: a condition must be 1, 0 or -1")
            unknown = state == -1
            rate = float(unknown.sum() / len(own)) if len(own) else float("nan")
            out[f"{condition}:{main}"] = {
                "events": len(own),
                "unknown": int(unknown.sum()),
                "unknown_rate": rate,
                "passes": bool(rate <= lei.MAX_UNKNOWN + scoring.EPS),
                "unknown_by_year": {int(y): int((unknown & (year == y)).sum()) for y in np.unique(year[unknown])},
            }
    return out


def first_step(labels: pd.DataFrame, events: pd.DataFrame, pairs: pd.DataFrame, status: pd.DataFrame, matchings: Sequence[str]) -> dict[str, Any]:
    """V0 gate 2's only output: unknown rates of every matching, of O20 and of every I-family cell, never how the known ones ended.

    `stop` lists the main comparisons over 10%. While it holds a name, `may_compare` closes everything until
    a reviewed record says the cause does not touch the rest. `conditions` are the I family's own gates.
    """
    gates: dict[str, Any] = {}
    for name in matchings:
        kept, mine = attach(labels, events, pairs, status, name)
        gates[name] = scoring.unknown_gate(kept, mine)
        if name in MAIN:
            gates[f"O20:{name}"] = scoring.unknown_gate(*(f.assign(kind=f["kind20"], reason=f["reason20"]) for f in (kept, mine)))
        for condition, own_pairs in CELL_CONDITIONS.items():
            item = name if own_pairs else f"{condition}:{name}"
            if name not in ((f"{condition}:P1", f"{condition}:P2") if own_pairs else MAIN):
                continue
            for value in (1, 0):
                cell = kept.loc[kept[condition].eq(value)]
                gates[f"{item}={value}"] = scoring.unknown_gate(cell, mine.loc[mine["event_id"].isin(cell["event_id"])])
    return {
        "definition": DEFINITION_ID,
        "gates": gates,
        "conditions": condition_gates(events),
        "stop": [name for name in MAIN if name in gates and gates[name]["stop"]],
    }


def may_compare(step: Mapping[str, Any], name: str, independence_record: str | None = None) -> bool:
    """Whether the difference of `name` (a gate of `first_step`) may be computed (V5).

    - any main comparison over 10% closes everything, until `independence_record` links the reviewed finding
      that its cause (source, generation, eligibility, matching) does not touch the rest;
    - the comparison over the limit stays closed whatever the record says, with its S7, S8, S10 and I-family
      items (S1-S6, S9, S11 and OMA use its own pairs, so they ask for its name);
    - an I-family item whose condition is unknown on over 10% of its pattern's events is closed (`condition_gates`);
    - the leg-only 2B (D1) follows P1 and its own gate, so it can never stand in for a closed P1;
    - the variants (A family) and O20 follow their own gate only.
    """
    if name not in step["gates"]:
        raise KeyError(name)
    if step["stop"] and not (independence_record and CONFIRMATION_LINK.fullmatch(independence_record)):
        return False
    prefix, _, main = name.partition(":")
    if prefix in ("S7", "S8", "S10", *CELL_CONDITIONS) and not step["gates"][main.partition("=")[0]]["passes"]:
        return False
    if prefix in CELL_CONDITIONS and not step["conditions"][name.partition("=")[0]]["passes"]:
        return False
    if name == LEG_ONLY and not step["gates"]["P1"]["passes"]:
        return False
    return bool(step["gates"][name]["passes"])
