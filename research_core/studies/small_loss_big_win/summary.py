"""From the purchases to the numbers and the headline of the report, in planned losses ("1 元" of risk).

The main number is the average of `ahead`, with the 99% range of `research_core.kit.compare` (the year of the signal is the
only independent piece). It explores history already seen: no test, no proof.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core.kit import compare
from research_core.kit.stops import FATES, PRICED
from research_core.studies.small_loss_big_win.purchases import COLD, HOT, MIDDLE, SKIPPED
from research_core.study_steps_v1 import Study

STUDY = Study(
    task="20261231-small-loss-big-win",
    definition="small-loss-big-win.v1",
    registration="tasks/20261231-small-loss-big-win/mission.md",
    counting=(),
    labelling=(),
    programs=(
        "tasks/20261231-small-loss-big-win/direction-draft.md",
        "tasks/20261231-small-loss-big-win/run.py",
        "research_core/studies/small_loss_big_win/rules.py",
        "research_core/studies/small_loss_big_win/purchases.py",
        "research_core/studies/small_loss_big_win/summary.py",
        "research_core/kit/market.py",
        "research_core/kit/trades.py",
        "research_core/kit/compare.py",
        "research_core/kit/bars.py",
        "research_core/kit/stops.py",
        "research_core/kit/turnover.py",
    ),
    comparisons=("P1",),
    window={"start": "2010-01-04", "end": "2026-10-12"},
    cutoff="2026-10-12",
)
USEFUL = 0.1  # planned losses a trade
MATCHED = 0.5  # of the compared purchases, how many need look-alikes before "holds" may be said
FUND_MISSING, COMPARED = "fund_missing", "compared"
EDGES = tuple(round(-3 + 0.25 * step, 2) for step in range(53))  # -3 to 10
HOLDS, FAILS, UNCLEAR = "成立", "不成立", "分不出來"
FEW, WIDE, SMALL, NO_BETTER, THIN = "買賣太少", "範圍太寬", "估計不到 0.1 元", "買點沒有比較好", "長得像的配不到一半"


def summarize(found: Mapping[str, Any]) -> dict[str, Any]:
    """Everything the report may use, from `purchases.everything`."""
    main = cast(pd.DataFrame, found["main"])
    rows = compared(main)
    beside, entry = _average(rows, "ahead"), entry_points(rows)
    answer, reasons = reading(rows)
    shape = payoff(rows)
    return {
        "headline": {"answer": answer, "reasons": list(reasons), "text": headline(answer, reasons, beside, shape, entry)},
        "liquid_stock_weeks": found["liquid_stock_weeks"],
        "without_share_count": found["without_share_count"],
        "P1": {
            "fates": fates(main), "ahead": beside, "median": _median(rows, "ahead"), "per_100_put_in": _average(rows, "points"),
            "if_stopped_trading_is_worth_nothing": _average(rows, "zero"), "histogram": _histogram(rows, "ahead"),
        },
        "P2": {
            **shape, "by_year": compare.by_year(_gap(rows, "ahead")), "without_the_best": compare.without_the_best(_gap(rows, "ahead")),
            "own_without_the_best": compare.without_the_best(_gap(rows, "gain")), "histogram": _histogram(rows, "gain"),
        },
        "P3": entry,
        "P4": held_a_year(rows),
        "P5": None if found["thirds"] is None else thirds(found["thirds"]),
        "P6": _group(found["daily"]),
    }  # fmt: skip


def compared(table: pd.DataFrame) -> pd.DataFrame:
    """Purchases with a price at both ends, the fund's included."""
    return cast(pd.DataFrame, table.loc[table["ahead"].notna()])


def fates(table: pd.DataFrame) -> dict[str, int]:
    """Where every signal ended. `already_held` to `stopped_trading` add up to `signals`; so do the rows without a price and `compared`."""
    told = {name: int(table["fate"].eq(name).sum()) for name in (SKIPPED, *FATES)}
    priced = table["fate"].isin(PRICED)
    return {"signals": len(table), **told, FUND_MISSING: int((priced & table["ahead"].isna()).sum()), COMPARED: len(compared(table))}


def payoff(rows: pd.DataFrame) -> dict[str, Any]:
    """How the purchases themselves paid: a win is a net gain above zero."""
    if rows.empty:
        return {"trades": 0}
    gain = rows["gain"].to_numpy(dtype=np.float64)
    won, lost = gain[gain > 0], gain[gain <= 0]
    tenth = np.sort(gain)[: max(1, len(gain) // 10)]
    return {
        "trades": len(gain), "stocks": len(set(rows["code"])), "years": len(set(rows["year"])),
        "mean": float(gain.mean()), "median": float(np.median(gain)), "win_share": 100 * len(won) / len(gain),
        "won_mean": float(won.mean()) if len(won) else None, "lost_mean": float(lost.mean()) if len(lost) else None,
        "beyond_one_share": 100 * float((gain < -1).mean()), "worst_tenth_mean": float(tenth.mean()),
        "room_median": 100 * float(rows["room"].median()), "planned_room_median": 100 * float(rows["risk"].median()),
        "sessions_held": float((rows["exit"] - rows["entry"]).mean()),
    }  # fmt: skip


def entry_points(rows: pd.DataFrame) -> dict[str, Any]:
    """P3: each purchase minus the mean of its look-alikes, over the purchases that have them."""
    pairs = rows.loc[rows["beside"].notna()]
    cover = len(pairs) / len(rows) if len(rows) else 0.0
    return {
        "cover": cover, "enough": cover >= MATCHED, "pairs": len(pairs), "difference": _average(pairs.assign(more=pairs["ahead"] - pairs["beside"]), "more"),
        "signals": _average(pairs, "ahead")["mean"], "look_alikes": _average(pairs, "beside")["mean"],
    }  # fmt: skip


def held_a_year(rows: pd.DataFrame) -> dict[str, Any]:
    """P4: the same purchases kept 52 weeks without a stop; described only."""
    both = rows.loc[rows["held"].notna()]
    return {"pairs": len(both), "rule": _average(both, "ahead"), "held": _average(both, "held")}


def thirds(table: pd.DataFrame) -> dict[str, Any]:
    """P5: the same rule in each third by traded over market value, and hot minus cold with a range made the same way."""
    groups = {tier: compared(cast(pd.DataFrame, table.loc[table["tier"].eq(tier)])) for tier in (COLD, MIDDLE, HOT)}
    told: dict[str, Any] = {tier: _group(cast(pd.DataFrame, table.loc[table["tier"].eq(tier)])) for tier in groups}
    gap = difference(groups[HOT], groups[COLD])
    enough = all(compare.support(groups[tier]).enough for tier in (HOT, COLD))
    return told | {"hot_minus_cold": gap, "cold_is_worse": enough and (gap["mean"] or 0) >= USEFUL and (gap["low"] or 0) > 0}


def difference(one: pd.DataFrame, other: pd.DataFrame) -> dict[str, float | None]:
    """The mean of `one` minus the mean of `other`. A year moves both means at once, so its two pulls are added before they are squared."""
    if one.empty or other.empty:
        return {"mean": None, "low": None, "high": None}
    size = len(one) + len(other)
    gap = float(one["ahead"].mean() - other["ahead"].mean())
    pulls = [gap + sign * (part["ahead"] - part["ahead"].mean()) * size / len(part) for sign, part in ((1, one), (-1, other))]
    return _average(pd.concat([one, other], ignore_index=True).assign(pull=np.concatenate(pulls)), "pull")


# --- the agreed words -------------------------------------------------------------------------------------------------


def reading(rows: pd.DataFrame) -> tuple[str, tuple[str, ...]]:
    """One of the three answers of the draft, from unrounded numbers, and why when it cannot be told."""
    if not compare.support(rows).enough:
        return UNCLEAR, (FEW,)
    beside, entry = _average(rows, "ahead"), entry_points(rows)
    assert beside["mean"] is not None and beside["low"] is not None and beside["high"] is not None  # five years or more
    if beside["high"] < USEFUL:
        return FAILS, ()
    more = entry["difference"]["mean"]
    failed = {
        WIDE: beside["low"] <= 0,
        SMALL: beside["mean"] < USEFUL,
        THIN: not entry["enough"],
        NO_BETTER: entry["enough"] and (more is None or more <= 0),
    }
    reasons = tuple(name for name, holds in failed.items() if holds)
    return (UNCLEAR, reasons) if reasons else (HOLDS, ())


def headline(answer: str, reasons: tuple[str, ...], beside: Mapping[str, float | None], shape: Mapping[str, Any], entry: Mapping[str, Any]) -> str:
    """The draft's sentence of that answer, with the numbers filled in."""
    spread = f"（範圍 {_signed(beside['low'])} 到 {_signed(beside['high'])}）"
    share = shape.get("win_share")
    often = "一次都沒賺" if share == 0 else f"{_plain(100 / share if share else None, 1)} 次賺一次"
    own = f"自己平均賺賠 {_signed(shape.get('mean'))} 元，{often}，賺的平均 {_signed(shape.get('won_mean'))} 元、賠的平均 {_signed(shape.get('lost_mean'))} 元"
    if answer == HOLDS:
        return (
            f"週線回檔站回就買、停在回檔低點、跌破 20 週均線才賣，過去每冒 1 元，扣成本後比同期 0050 多拿 {_plain(beside['mean'])} 元{spread}，"
            f"比同一週長得像的股票多 {_plain(entry['difference']['mean'])} 元；{own}。這是看過的歷史，值得等新資料確認，還不能照著買。"
        )
    if answer == FAILS:
        return f"照這套規則買賣，沒有贏到有用的程度：每冒 1 元，扣成本後比同期 0050 差 {_signed(beside['mean'])} 元{spread}；{own}。"
    return f"分不出來：每冒 1 元比同期 0050 差 {_signed(beside['mean'])} 元{spread}，{'／'.join(reasons)}；{own}。"


def _signed(value: float | None) -> str:
    return "算不出來" if value is None else f"{value:+.2f}".replace("-", "−")


def _plain(value: float | None, digits: int = 2) -> str:
    return "算不出來" if value is None else f"{value:.{digits}f}"


# --- helpers ----------------------------------------------------------------------------------------------------------


def _group(table: pd.DataFrame) -> dict[str, Any]:
    rows = compared(table)
    return {"fates": fates(table), "ahead": _average(rows, "ahead"), "own": payoff(rows)}


def _gap(rows: pd.DataFrame, name: str) -> pd.DataFrame:
    return rows[["code", "year", "month"]].assign(gap=rows[name])


def _average(rows: pd.DataFrame, name: str) -> dict[str, float | None]:
    known = compare.average(_gap(rows, name))
    return {"mean": known.mean, "low": known.low, "high": known.high}


def _median(rows: pd.DataFrame, name: str) -> float | None:
    return float(rows[name].median()) if len(rows) else None


def _histogram(rows: pd.DataFrame, name: str) -> dict[str, list[float] | list[int]]:
    """Counts below the first edge, between each two edges, and from the last edge up."""
    place = np.searchsorted(np.array(EDGES), rows[name].to_numpy(dtype=np.float64), side="right")
    return {"edges": list(EDGES), "counts": [int(count) for count in np.bincount(place, minlength=len(EDGES) + 1)]}
