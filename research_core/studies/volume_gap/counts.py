"""How many events there are, in which third, and whether they are enough to compare (V5 and V7 of the registration)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from typing import Any, NamedTuple, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.kit.compare import support
from research_core.studies.volume_gap import gap as gaps
from research_core.studies.volume_gap import rules
from research_core.studies.volume_gap.gap import EMPTIEST, FULLEST, MIDDLE
from research_core.study_steps_v1 import Study

TASK_ID = "20261228-volume-gap-target"
CUTOFF = "2026-10-12"
COMPARISON = "reaches_the_next_zone_first"
GROUPS = {EMPTIEST: "emptiest", MIDDLE: "middle", FULLEST: "fullest"}
SIDES = (GROUPS[EMPTIEST], GROUPS[FULLEST])
THIRDS = {"group": "fill", "distance_third": "distance", "gain_third": "gain"}

EARLIER = 100  # events of earlier years before a year gets its cuts
LEAST_IN_THIRD, LEAST_IN_YEAR = 30, 10  # of each group, or the distance third, gain third or year is left out
LEAST_KEPT = 0.5  # of each group after that
LEAST_IN_HALF = 100  # of each group
HALVES = {"2014-2019": (2014, 2019), "2020-2025": (2020, 2025)}
MOST_UNKNOWN = 0.10
VISIBLE = 10.0  # points: C4 of the direction draft

_FOLDER = "research_core/studies/volume_gap"
STUDY = Study(
    task=TASK_ID,
    definition=rules.DEFINITION_ID,
    registration=f"tasks/{TASK_ID}/mission.md",
    counting=(
        *(f"{_FOLDER}/{name}.py" for name in ("rules", "gap", "counts")),
        "research_core/kit/market.py",
        "research_core/kit/compare.py",
        "research_core/volume_by_price_v1.py",
        "research_core/study_counting_v1.py",
        f"tasks/{TASK_ID}/run.py",
    ),
    labelling=(),
    programs=(),  # no comparison program yet: `study_steps_v1.open_outcomes` refuses this study
    comparisons=(COMPARISON,),
    window={"start": "2013-01-02", "end": CUTOFF},
    cutoff=CUTOFF,
    sides=SIDES,
    unknown_limit=MOST_UNKNOWN,
)


def with_dates(events: pd.DataFrame, calendar: pd.DatetimeIndex) -> pd.DataFrame:
    """Adds `year` and `month` (such as 201503) of the day itself."""
    days = calendar[events["t0"].to_numpy(dtype=np.int64)]
    month = np.asarray(days.strftime("%Y%m"), dtype=np.int64)
    return events.assign(year=month // 100, month=month)


# --- thirds ---------------------------------------------------------------------------------------------------------------------


def with_thirds(events: pd.DataFrame) -> pd.DataFrame:
    """The usable events with `group`, `distance_third` and `gain_third`: 0, 1, 2 from low to high, -1 while there are no cuts.

    A year's cuts are the thirds of all usable events of earlier years, whether or not their time after can be followed. A value
    at a cut belongs to the lower third.
    """
    usable = cast(pd.DataFrame, events.loc[events["state"].eq(rules.USABLE)].reset_index(drop=True))
    years = usable["year"].to_numpy(dtype=np.int64)
    thirds = {name: np.full(len(usable), -1, dtype=np.int64) for name in THIRDS}
    for year in np.unique(years):
        earlier, now = years < year, years == year
        if earlier.sum() < EARLIER:
            continue
        for name, column in THIRDS.items():
            values = usable[column].to_numpy(dtype=np.float64)
            thirds[name][now] = np.digitize(values[now], np.quantile(values[earlier], [1 / 3, 2 / 3]), right=True)
    return usable.assign(**thirds)


class Compared(NamedTuple):
    """`rows`: the two outer thirds where both are found. `left_out`: how many events each empty corner cost, per group."""

    rows: pd.DataFrame
    left_out: list[dict[str, Any]]


def common_support(outer: pd.DataFrame) -> Compared:
    """Leaves out each distance third, gain third and year in which one of the two groups is missing or nearly so.

    Taking one out can thin another, so it goes round until nothing changes, distance first.
    """
    rows, left_out = outer, []
    changed = True
    while changed:
        changed = False
        for name, least in (("distance_third", LEAST_IN_THIRD), ("gain_third", LEAST_IN_THIRD), ("year", LEAST_IN_YEAR)):
            for value in sorted(set(rows[name])):
                part = rows.loc[rows[name].eq(value)]
                have = _by_group(part)
                if min(have.values()) < least:
                    left_out.append({"by": name, "value": int(value), **have})
                    rows = cast(pd.DataFrame, rows.loc[rows[name].ne(value)])
                    changed = True
    return Compared(rows.reset_index(drop=True), left_out)


# --- enough? ---------------------------------------------------------------------------------------------------------------------


def judge(events: pd.DataFrame, days: Mapping[str, int]) -> dict[str, Any]:
    """Every gate of V7 with its numbers; `problems` names those that failed. `events` are dated and hold every breakdown."""
    usable = with_thirds(events)
    outer = cast(pd.DataFrame, usable.loc[usable["group"].isin([EMPTIEST, FULLEST])])
    can_follow = outer["path"].isin(list(rules.FOLLOWED))
    kept, left_out = common_support(cast(pd.DataFrame, outer.loc[can_follow]))
    problems: list[str] = []

    unknown = {
        "days": _share(sum(days[name] for name in rules.BROKEN), days["looked_at"]),
        "inputs": _share(int(events["state"].eq(rules.UNKNOWN).sum()), int(events["state"].isin([rules.UNKNOWN, rules.USABLE]).sum())),
        **{f"path_{GROUPS[g]}": _share(int((~can_follow & outer["group"].eq(g)).sum()), int(outer["group"].eq(g).sum())) for g in (EMPTIEST, FULLEST)},
    }
    problems += [f"unknown {name}: {item['part']} of {item['of']}" for name, item in unknown.items() if item["share"] is None or item["share"] > MOST_UNKNOWN]

    followed, have = _by_group(cast(pd.DataFrame, outer.loc[can_follow])), _by_group(kept)
    share_kept = {name: have[name] / followed[name] if followed[name] else 0.0 for name in SIDES}
    problems += [f"{name}: only {share:.0%} left where both groups are found" for name, share in share_kept.items() if share < LEAST_KEPT]

    sizes = {GROUPS[g]: support(cast(pd.DataFrame, kept.loc[kept["group"].eq(g)])) for g in (EMPTIEST, FULLEST)}
    problems += [f"{name}: {size}" for name, size in sizes.items() if not size.enough]
    halves = {label: _by_group(cast(pd.DataFrame, kept.loc[kept["year"].between(*span)])) for label, span in HALVES.items()}
    problems += [f"{label} {name}: {n} events" for label, part in halves.items() for name, n in part.items() if n < LEAST_IN_HALF]

    visible = gaps.smallest_visible(kept) if min(have.values()) and kept["year"].nunique() > 1 else None
    if visible is None or visible["smallest_visible"] > VISIBLE:
        told = "cannot be worked out" if visible is None else f"{visible['smallest_visible']:.2f} points"
        problems.append(f"smallest visible difference: {told}, at most {VISIBLE:g}")
    return {
        "unknown": unknown,
        "outer_thirds": _by_group(outer),
        "followed": followed,
        "left_out": left_out,
        "compared": have,
        "share_kept": share_kept,
        "sizes": {name: asdict(size) for name, size in sizes.items()},
        "halves": halves,
        "visible": visible,
        "problems": problems,
    }


def planned(events: pd.DataFrame) -> pd.DataFrame:
    """The rows a later comparison is about: both outer thirds where both are found, also those that cannot be followed.

    Which distance thirds, gain thirds and years are left out is settled on the events that can be followed.
    """
    usable = with_thirds(events)
    outer = cast(pd.DataFrame, usable.loc[usable["group"].isin([EMPTIEST, FULLEST])])
    kept = common_support(cast(pd.DataFrame, outer.loc[outer["path"].isin(list(rules.FOLLOWED))])).rows
    stays = np.logical_and.reduce([outer[name].isin(list(set(kept[name]))) for name in ("distance_third", "gain_third", "year")])
    rows = cast(pd.DataFrame, outer.loc[stays].reset_index(drop=True))
    side = pd.Series([GROUPS[int(g)] for g in rows["group"]], index=rows.index, dtype=object)
    return rows.assign(comparison=COMPARISON, side=side, weight=1.0)


def describe(events: pd.DataFrame, days: Mapping[str, int]) -> dict[str, Any]:
    """Counts only. Nothing here says, or can be used to work out, where a price went."""
    usable = with_thirds(events)
    grouped = {GROUPS[g]: usable.loc[usable["group"].eq(g)] for g in GROUPS}
    outer = usable.loc[usable["group"].isin([EMPTIEST, FULLEST])]
    month = outer["month"].value_counts()
    return {
        "days": dict(days),
        "breakdowns": len(events),
        "states": _tally(cast(pd.Series, events["state"]), rules.STATES),
        "usable": {"events": len(usable), "stocks": int(usable["code"].nunique()), "without_cuts_yet": int(usable["group"].eq(-1).sum())},
        "by_year": {
            year: {"usable": int(usable["year"].eq(year).sum()), **{GROUPS[g]: int((usable["year"].eq(year) & usable["group"].eq(g)).sum()) for g in GROUPS}}
            for year in sorted(set(usable["year"].tolist()))
        },
        "busiest_months": {int(name): int(n) for name, n in month.head(10).items()},
        "share_in_ten_busiest_months": _share(int(month.head(10).sum()), len(outer)),
        "groups": {
            name: {
                "events": len(part),
                "path": _tally(part["path"], rules.PATHS),
                **{column: _spread(part[column]) for column in ("fill", "distance", "gain")},
                "fill_at_most_half": int(part["fill"].le(0.5).sum()),
                "distance_thirds": _tally(part["distance_third"], (0, 1, 2)),
                "gain_thirds": _tally(part["gain_third"], (0, 1, 2)),
            }
            for name, part in grouped.items()
        },
        "days_without_quote_in_window": _spread(cast(pd.Series, usable["days_without_quote"])),
    }


def affected_stocks(marks: Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
    """Stocks whose adjusted price changes level without a known reason, with the dates: listed before anything is counted."""
    return {code: list(dates) for code, dates in sorted(marks.items()) if dates}


def level_change_dates(one: rules.Stock, calendar: pd.DatetimeIndex, last: int) -> list[str]:
    return [str(calendar[day])[:10] for day in np.flatnonzero(one.jumps[: last + 1])]


def _by_group(rows: pd.DataFrame) -> dict[str, int]:
    return {GROUPS[g]: int(rows["group"].eq(g).sum()) for g in (EMPTIEST, FULLEST)}


def _share(part: int, whole: int) -> dict[str, Any]:
    return {"part": part, "of": whole, "share": part / whole if whole else None}


def _tally(column: pd.Series, values: Sequence[Any]) -> dict[str, int]:
    return {str(value): int(column.eq(value).sum()) for value in values}


def _spread(column: pd.Series) -> dict[str, float] | None:
    values: NDArray[np.float64] = column.to_numpy(dtype=np.float64)
    if not len(values):
        return None
    return {name: round(float(np.quantile(values, q)), 4) for name, q in (("p10", 0.1), ("median", 0.5), ("p90", 0.9))}
