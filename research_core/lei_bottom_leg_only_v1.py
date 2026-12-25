"""D1 of the Lei bottom study: events, controls and counts of the leg-only 2B, never an outcome.

D1 is the bottom 2B main version with one change (mission V6, card `two-b-definition-lock.md`): B is a reverse
structure only once a complete leg from A was confirmed before the cross; a lone landmark no longer rejects it.
Universe, eligibility, sample, cooldown and matching are WP1's. D1 only describes: it has no p, no verdict and
no place in any Holm family, and WP1's P1 events and pairs are read, never changed.

- `stock_days`, one stock: D1's state on the days of WP1's saved panel and its events after the cooldown. The
  main version is scanned again on the same bars and must equal the panel's `B`, which proves both use one input.
- `pool`, all stocks: WP1's `add_ranks` and `match` with D1's own column, after rebuilding P1's pairs from the
  same panels and comparing them with WP1's file.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, cast

import numpy as np
import pandas as pd

from research_core import lei_bottom_counts_v1 as wp1
from research_core import lei_bottom_scoring_v1 as scoring
from research_core import lei_bottom_v1 as lei
from research_core import technical_daily_v1 as tech
from research_core.ma_bull_terrain_counts_v1 import prepared_valid
from research_core.patterns.lei_v1 import two_b_source
from research_core.patterns.lei_v1.legs import Legs
from research_core.patterns.lei_v1.structure import find_structures

NAME = "D1"
DEFINITION_ID = f"{lei.DEFINITION_ID}/d1-leg-only-counts"
MATCHING = wp1.Matching(NAME, NAME)


def stock_days(code: str, reference: pd.DataFrame, panel: pd.DataFrame, period: wp1.Period) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """(D1 on every day of `panel`, D1's events, tallies) of one stock; `panel` is WP1's saved table of eligible days."""
    if period.last != len(reference) - 1:
        raise ValueError(f"{code}: the prices must have the calendar's length")
    masked, _ = prepared_valid(reference)
    daily, _ = tech.compute_technical(code, masked)
    detector, _ = wp1.detector_bars(masked, daily.set_index("Date"))
    structures = find_structures(detector)
    legs = Legs(detector, structures)
    main = two_b_source.scan(detector, "bottom", structures, legs)
    leg_only = two_b_source.scan_leg_only(detector, "bottom", structures, legs)
    days = panel["t"].to_numpy(dtype=np.int64)
    b = main.states[days, main.subtype_ids.index("2BS_bottom_main")]
    if not np.array_equal(b, panel["B"].to_numpy()):
        raise AssertionError(f"{code}: the main 2B differs from WP1's panel; stop, these are not WP1's inputs")
    state = leg_only.states[:, 0]
    d1 = state[days]
    if ((b == 1) & (d1 != 1)).any():
        raise AssertionError(f"{code}: a main 2B is missing from the leg-only version")
    eligible = np.zeros(len(reference), dtype=bool)
    eligible[days] = True
    found = {(e.subtype_id, e.t0): e for e in leg_only.events}
    dates = cast(pd.DatetimeIndex, reference.index)
    rows = []
    for t0 in lei.select_events(state, eligible, period.first, period.stop):
        at = cast(pd.Timestamp, dates[t0])
        details = wp1.event_details((two_b_source.leg_subtype_id("bottom"),), t0, found)
        rows.append({"comparison": NAME, "code": code, "t0": t0, "year": at.year, "half": int(at.month > 6), **details})
    events = pd.DataFrame(rows, columns=pd.Index(wp1.EVENT_COLUMNS)) if rows else wp1.empty_events()
    added = days[(d1 == 1) & (b != 1)]
    shapes = [str(dict(found[(two_b_source.leg_subtype_id("bottom"), int(day))].details)["b_state"]) for day in added]
    tally = {
        "added_true_days": len(added),
        "added_b_states": {s: shapes.count(s) for s in sorted(set(shapes))},
        "added_unknown_days": int(((d1 == -1) & (b == 0)).sum()),
    }
    return pd.DataFrame({"code": code, "t": panel["t"], NAME: d1}), events, tally


class Pooled(NamedTuple):
    ranked: pd.DataFrame
    events: pd.DataFrame
    status: pd.DataFrame
    pairs: pd.DataFrame


def pool(panels: pd.DataFrame, events: pd.DataFrame, wp1_events: pd.DataFrame, wp1_pairs: pd.DataFrame) -> Pooled:
    """D1's events, status and pairs. `panels` is WP1's panels of all stocks with D1's column added."""
    ranked = wp1.add_ranks(panels)
    _, again = wp1.match(ranked, wp1_events, (wp1.Matching("P1", "P1"),))
    saved = wp1_pairs.loc[wp1_pairs["matching"].eq("P1"), again.columns].reset_index(drop=True)
    pd.testing.assert_frame_equal(again.reset_index(drop=True), saved, check_exact=True, check_dtype=False, obj="WP1's P1 pairs")
    numbered = wp1.number_events(events, ranked, (NAME,), first_id=int(wp1_events["event_id"].max()) + 1 if len(wp1_events) else 0)
    status, pairs = wp1.match(ranked, numbered, (MATCHING,), variants=(NAME,))
    return Pooled(ranked, numbered, status, pairs)


def summarize(pooled: Pooled, wp1_events: pd.DataFrame, tallies: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """D1's counts beside P1's; `closed` are the reasons known before any outcome (V2, V5)."""
    unknown = wp1.unknown_rates(pooled.ranked, pooled.status, (NAME,))[NAME]
    quality = wp1.matching_quality(NAME, pooled.events, pooled.status, pooled.pairs)
    p1 = wp1_events.loc[wp1_events["comparison"].eq("P1"), ["code", "t0"]]
    same = pooled.events[["code", "t0"]].merge(p1, on=["code", "t0"])
    shapes: dict[str, int] = {}
    for tally in tallies:
        for shape, count in tally["added_b_states"].items():
            shapes[shape] = shapes.get(shape, 0) + int(count)
    reasons = {
        "unknown_over_limit": bool(unknown["over_limit"]),
        "not_comparable": quality["comparability"] == "not_comparable",
        "below_minimum": not (quality["event"]["enough"] and quality["control"]["enough"]),
    }
    return {
        "definition": DEFINITION_ID,
        "outcome_read": False,
        "p1_pairs_rebuilt_equal": True,  # `pool` stops otherwise
        "unknown": unknown,
        "matching": quality,
        "against_p1": {
            "p1_events": len(p1),
            "d1_events": len(pooled.events),
            "same_stock_and_day": len(same),
            "p1_events_not_in_d1": len(p1) - len(same),  # an earlier added event used the cooldown
            "d1_events_not_in_p1": len(pooled.events) - len(same),
            "added_true_days": sum(int(t["added_true_days"]) for t in tallies),
            "added_true_days_by_b_state": shapes,
            "added_unknown_days": sum(int(t["added_unknown_days"]) for t in tallies),
        },
        "prior_length_groups": {str(k): int(v) for k, v in pooled.events["prior_sessions"].map(scoring.prior_group).value_counts().items()},
        "smallest_visible_difference": {f"x{k}": scoring.smallest_visible_difference(quality["event"]["count"], k) for k in (1, 2, 4)},
        "closed": [name for name, bad in reasons.items() if bad],
    }
