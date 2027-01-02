"""From the saved purchases to the numbers and the headline of the squeeze study.

`purchases` checks the saved table and puts every row in one group and one fate; `summarize` compares the squeezed
group with 0050 and with the other alignments of its month, by `research_core.kit.compare`. All amounts are percent of
the money put in, or points against 0050.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pandas as pd

from research_core.kit import alignments, compare
from research_core.kit.alignments import EDGES, compared, describe, fates, histograms, plain, signed, spread, still_losing, support
from research_core.study_steps_v1 import Study, StudyStop

STUDY = Study(
    task="20261228-ma-squeeze-breakout",
    definition="ma-squeeze-breakout.v1",
    registration="tasks/20261228-ma-squeeze-breakout/mission.md",
    counting=(),
    labelling=(),
    programs=(
        "tasks/20261228-ma-squeeze-breakout/direction-draft.md",
        "tasks/20261228-ma-squeeze-breakout/run.py",
        "research_core/studies/ma_squeeze_breakout/summary.py",
        "research_core/kit/alignments.py",
        "research_core/kit/compare.py",
        "research_core/kit/trades.py",
    ),
    comparisons=("P1",),
    window={"start": "2010-01-04", "end": "2026-10-12"},
    cutoff="2026-10-12",
)
COLUMNS = ("code", "t0", "date", "year", "group", "liq", "w1", "trade", "net", "bench", "excess", "comparable", "holding")
SQUEEZED, OTHERS, UNKNOWN = "squeezed", "others", "unknown"
GROUPS = {1: SQUEEZED, 0: OTHERS, -1: UNKNOWN}
REASONS = {
    "too few purchases": "能比的買賣太少",
    "the range holds zero": "範圍太寬",
    "the average is below the useful gap": "估計不到 1 點",
    compare.THIN_MONTH: "同月能比的太少",
    "not better than the rest of its month": "同一個月裡沒有比較好",
}


def purchases(saved: pd.DataFrame) -> pd.DataFrame:
    """`kit.alignments.purchases` with `picked`, the group of each row by W1."""
    if strange := sorted(set(saved["w1"]) - set(GROUPS)):
        raise StudyStop(f"the saved table has values this study does not know: {strange}")
    try:
        return alignments.purchases(saved).assign(picked=[GROUPS[int(flag)] for flag in saved["w1"]])
    except ValueError as error:
        raise StudyStop(str(error)) from error


def require_published(table: pd.DataFrame, published: Mapping[str, Mapping[str, Any]]) -> None:
    """`kit.alignments.require_published`, as a stop of this study."""
    try:
        alignments.require_published(table, published)
    except ValueError as error:
        raise StudyStop(str(error)) from error


def summarize(table: pd.DataFrame) -> dict[str, Any]:
    """Everything the report may use."""
    rows = compared(table)
    picked, others = (rows.loc[rows["picked"].eq(name)] for name in (SQUEEZED, OTHERS))
    month = compare.same_month(picked, others)
    answer, reasons = compare.reading(picked, others)
    beside, group = compare.average(picked), describe(picked)
    return {
        "headline": {"answer": answer, "reasons": [REASONS[name] for name in reasons], "text": headline(answer, reasons, group, beside, month)},
        "fates": {name: fates(table.loc[table["picked"].eq(name)]) for name in GROUPS.values()},
        "beside_fund": spread(beside),
        "beside_fund_with_its_costs": spread(compare.average(picked.assign(gap=picked["gap_fund_costs"]))),
        "same_month": {
            "gap": month.gap, "cover": month.cover, "enough": month.enough,
            "squeezed": support(month.picked), "others": support(month.others),
        },
        "without_the_best": compare.without_the_best(picked),
        "by_year": {"squeezed": compare.by_year(picked), "others": compare.by_year(others)},
        "liquid": {**spread(compare.average(picked.loc[picked["liquid"]])), "squeezed": describe(picked.loc[picked["liquid"]])},
        "groups": {SQUEEZED: group, OTHERS: describe(others), UNKNOWN: describe(rows.loc[rows["picked"].eq(UNKNOWN)])},
        "distribution": {"edges": list(EDGES), SQUEEZED: histograms(picked), OTHERS: histograms(others)},
    }  # fmt: skip


# --- the agreed words -------------------------------------------------------------------------------------------------


def headline(answer: str, reasons: tuple[str, ...], group: Mapping[str, Any], beside: compare.Average, month: compare.SameMonth) -> str:
    """The direction draft's sentence of that answer, with the numbers filled in."""
    middle = f"淨報酬中位數 {signed(group.get('net_median'))}%，賠錢的占 {plain(group.get('losing_share'))}%"
    width = f"（範圍 {signed(beside.low)} 到 {signed(beside.high)}）"
    if answer == compare.WORTH_CONFIRMING:
        text = (
            f"均線糾結後轉成多頭排列，隔天買，過去平均每筆淨報酬 {signed(group['net_mean'])}%，比同期 0050 多 {plain(beside.mean)} 個百分點{width}，"
            f"比同月其他多頭排列多 {plain(month.gap)}；{middle}。這是看過的歷史，值得等新資料確認，還不能照著買。"
        )
        return text + still_losing(group["net_mean"], group["net_median"])
    if answer == compare.SHORT_OF_USEFUL:
        assert beside.low is not None
        inside = "同月沒有其他多頭排列可以比" if month.gap is None else f"比同月其他多頭排列差 {signed(month.gap)}"
        thin = "（同月能比的太少，只供參考）" if month.gap is not None and not month.enough else ""
        small = "範圍整段都在 0 以上：有贏一點點，只是沒到 1 個百分點，不是沒用。" if beside.low > 0 else ""
        return (
            f"在這段歷史、照這個買賣方法，均線糾結後轉成多頭排列沒有贏到有用的程度：平均每筆比同期 0050 差 {signed(beside.mean)} 個百分點{width}，"
            f"{inside}{thin}；{middle}。{small}"
        )
    why = "／".join(REASONS[name] for name in reasons)
    return f"均線糾結後轉成多頭排列，照著買有沒有贏分不出來：平均每筆比同期 0050 差 {signed(beside.mean)} 個百分點{width}，{why}；{middle}。"
