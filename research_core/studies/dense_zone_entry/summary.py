"""From the purchases to the numbers and the headline of the report, in planned losses ("1 元" of risk).

P2, the money beside 0050, is told first; P1, purchase minus look-alikes, each minus 0050 over its own days, answers whether the
place helps. The 99% range is `research_core.kit.compare`'s: the signal's year is the only independent piece. History already
seen, so no test and no proof.
"""

from __future__ import annotations

from typing import Any, cast

import numpy as np
import pandas as pd

from research_core.kit import compare, stops
from research_core.studies.dense_zone_entry.purchases import DOWN, NEITHER, SKIPPED, UP, Found
from research_core.studies.dense_zone_entry.rules import FREE, UNKNOWN, ZONE
from research_core.study_steps_v1 import Study

STUDY = Study(
    task="20270101-dense-zone-entry",
    definition="dense-zone-entry.v1",
    registration="tasks/20270101-dense-zone-entry/direction-draft.md",
    counting=(),
    labelling=(),
    programs=(
        "tasks/20270101-dense-zone-entry/runbook.md",
        "tasks/20270101-dense-zone-entry/run.py",
        "research_core/studies/dense_zone_entry/rules.py",
        "research_core/studies/dense_zone_entry/purchases.py",
        "research_core/studies/dense_zone_entry/summary.py",
        "research_core/kit/bars.py",
        "research_core/kit/compare.py",
        "research_core/kit/market.py",
        "research_core/kit/stops.py",
        "research_core/kit/trades.py",
        "research_core/kit/turnover.py",
        "research_core/kit/volume.py",
    ),
    comparisons=("P1",),
    window={"start": "2010-01-04", "end": "2026-10-12"},
    cutoff="2026-10-12",
)
USEFUL, BEATS = 0.15, 0.1  # planned losses a trade: the place, and beside 0050
MATCHED = 0.5  # of the compared purchases, how many need look-alikes before "holds" may be said
EDGES = tuple(round(-3 + 0.25 * step, 2) for step in range(53))  # -3 to 10
HOLDS, FAILS, UNCLEAR = "成立", "不成立", "分不出來"
WIDE, THIN, SMALL = "範圍太寬", "配不到一半", "估計不到 0.15 元"
CANDIDATE, PLACE_OPEN, NOT_YET = "有候選優勢", "贏 0050，但位置沒有證實", "還沒贏 0050"

Numbers = dict[str, float | None]


def summarize(found: Found) -> dict[str, Any]:
    """Everything the report may use."""
    main, bounces = found.main, found.bounces
    rows = cast(pd.DataFrame, main.loc[main["ahead"].notna()])
    pairs = cast(pd.DataFrame, rows.loc[rows["beside"].notna()]).assign(more=lambda table: table["ahead"] - table["beside"])
    place, money = _average(pairs, "more"), _average(rows, "ahead")
    cover = len(pairs) / len(rows) if len(rows) else 0.0
    answer, reasons = reading(place, cover)
    won = (money["mean"] or 0) >= BEATS and (money["low"] or 0) > 0
    beats = (CANDIDATE if answer == HOLDS else PLACE_OPEN) if won else NOT_YET  # a candidate needs both
    own = payoff(rows)
    return {
        "headline": {"answer": answer, "reasons": list(reasons), "beside_0050": beats, "text": headline(answer, reasons, beats, place, money, own)},
        "bounces": {
            "all": len(bounces), **{name: int(bounces["place"].eq(name).sum()) for name in (ZONE, FREE, UNKNOWN)}, "signals": len(main),
            "without_share_count": found.without_share_count,
        },
        "P1": {
            "pairs": len(pairs), "cover": cover, "difference": place, "median": _median(pairs, "more"),
            "zone": _average(pairs, "ahead")["mean"], "look_alikes": _average(pairs, "beside")["mean"], **_shape(pairs, "more"),
        },
        "P2": {
            "fates": fates(main), "ahead": money, "beats_0050": won, "median": _median(rows, "ahead"), "per_100_put_in": _average(rows, "points"),
            "if_stopped_trading_is_worth_nothing": _average(rows, "zero"), **_shape(rows, "ahead"), "own": own,
        },
        "P3": springs(pairs, cast(pd.DataFrame, found.others.loc[found.others["owner"].isin(list(pairs.index)) & found.others["ahead"].notna()])),
    }  # fmt: skip


def reading(place: Numbers, cover: float) -> tuple[str, tuple[str, ...]]:
    """One of the three answers of the draft, from unrounded numbers, and why when it cannot be told."""
    mean, low, high = place["mean"], place["low"], place["high"]
    if mean is None or low is None or high is None:
        return UNCLEAR, (WIDE,)
    if high < USEFUL:
        return FAILS, ()
    reasons = tuple(name for name, holds in {WIDE: low <= 0, SMALL: mean < USEFUL, THIN: cover < MATCHED}.items() if holds)
    return (UNCLEAR, reasons) if reasons else (HOLDS, ())


def headline(answer: str, reasons: tuple[str, ...], beats: str, place: Numbers, money: Numbers, own: dict[str, Any]) -> str:
    """The draft's sentence of that answer, with the numbers filled in."""
    first = f"每冒 1 元，扣成本後比同期 0050 差 {_signed(money['mean'])} 元{_range(money)}"
    last = f"自己平均賺賠 {_signed(own.get('mean'))} 元，其中成本 {_plain(own.get('cost'))} 元。"
    if answer == HOLDS:
        useful = f"位置有用：比同一週不在密集區的反彈多 {_plain(place['mean'])} 元{_range(place)}"
        return f"在成交密集區反彈的第一天買，{first}，{beats}；{useful}。{last}這是看過的歷史，還不能照著買。"
    gap = f"比不在密集區的差 {_signed(place['mean'])} 元{_range(place)}"
    told = "位置沒有好到有用的程度：" if answer == FAILS else f"位置有沒有用分不出來：{'／'.join(reasons)}，"
    return f"在成交密集區買反彈，{first}；{told}{gap}。{last}"


def fates(table: pd.DataFrame) -> dict[str, int]:
    """Where every signal ended. `already_held` to `stopped_trading` add up to `signals`; so do the rows without a price and `compared`."""
    priced, known = table["fate"].isin(stops.PRICED), table["ahead"].notna()
    return {
        "signals": len(table), **{name: int(table["fate"].eq(name).sum()) for name in (SKIPPED, *stops.FATES)},
        "fund_missing": int((priced & ~known).sum()), "compared": int(known.sum()),
    }  # fmt: skip


def payoff(rows: pd.DataFrame) -> dict[str, Any]:
    """How the purchases themselves paid: a win is a net gain above zero."""
    gain = rows["gain"].to_numpy(dtype=np.float64)
    if not len(gain):
        return {"trades": 0}
    won, lost = gain[gain > 0], gain[gain <= 0]
    return {
        "trades": len(gain), "stocks": len(set(rows["code"])), "years": len(set(rows["year"])),
        "mean": float(gain.mean()), "median": float(np.median(gain)), "cost": float(rows["cost"].mean()), "win_share": 100 * len(won) / len(gain),
        "won_mean": float(won.mean()) if len(won) else None, "lost_mean": float(lost.mean()) if len(lost) else None,
        "room_median": 100 * float(rows["room"].median()), "planned_room_median": 100 * float(rows["risk"].median()),
        "sessions_held": float((rows["exit"] - rows["entry"]).mean()), "without_the_best": compare.without_the_best(_gap(rows, "gain")),
    }  # fmt: skip


def springs(pairs: pd.DataFrame, others: pd.DataFrame) -> dict[str, Any]:
    """P3, described only: the same purchases and every look-alike they were compared with, one row each."""
    told = {}
    for name, rows in ((ZONE, pairs), (FREE, others)):
        told[name] = {
            "rows": len(rows), "slow_median": _median(rows, "slow"),
            **{kind: 100 * float(rows["first"].eq(kind).mean()) if len(rows) else None for kind in (UP, DOWN, NEITHER)},
            "after_break_rows": int(rows["after"].notna().sum()), "after_break_mean": _mean(rows, "after"), "after_break_median": _median(rows, "after"),
            "above_average_median": _median(rows, "above"), "past_gain_median": _median(rows, "run"), "usual_day_median": _median(rows, "move"),
        }  # fmt: skip
    return told


# --- helpers ----------------------------------------------------------------------------------------------------------


def _gap(rows: pd.DataFrame, name: str) -> pd.DataFrame:
    return rows[["code", "year", "month"]].assign(gap=rows[name])


def _average(rows: pd.DataFrame, name: str) -> Numbers:
    known = compare.average(_gap(rows, name))
    return {"mean": known.mean, "low": known.low, "high": known.high}


def _shape(rows: pd.DataFrame, name: str) -> dict[str, Any]:
    """By year, without the best, and counts below the first edge, between each two edges, and from the last edge up."""
    place = np.searchsorted(np.array(EDGES), rows[name].to_numpy(dtype=np.float64), side="right")
    counts = [int(count) for count in np.bincount(place, minlength=len(EDGES) + 1)]
    gap = _gap(rows, name)
    return {"by_year": compare.by_year(gap), "without_the_best": compare.without_the_best(gap), "histogram": {"edges": list(EDGES), "counts": counts}}


def _median(rows: pd.DataFrame, name: str) -> float | None:
    known = rows[name].to_numpy(dtype=np.float64)
    return float(np.nanmedian(known)) if np.isfinite(known).any() else None


def _mean(rows: pd.DataFrame, name: str) -> float | None:
    known = rows[name].to_numpy(dtype=np.float64)
    return float(np.nanmean(known)) if np.isfinite(known).any() else None


def _range(numbers: Numbers) -> str:
    return f"（範圍 {_signed(numbers['low'])} 到 {_signed(numbers['high'])}）"


def _signed(value: float | None) -> str:
    return "算不出來" if value is None else f"{value:+.2f}".replace("-", "−")


def _plain(value: float | None) -> str:
    return "算不出來" if value is None else f"{value:.2f}"
