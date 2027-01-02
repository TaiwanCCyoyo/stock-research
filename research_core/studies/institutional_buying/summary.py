"""From who was buying and the saved purchases to the numbers and the headline of the institutional study.

`join` puts the state of `flows.judge` beside each saved purchase; `summarize` compares the purchases the institutions
had been buying with 0050 and with the other bull alignments of the same month and size, by `research_core.kit.compare`.
All amounts are percent of the money put in, or points against 0050.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

from research_core.kit import compare
from research_core.kit.alignments import EDGES, compared, describe, fates, histograms, plain, signed, spread, still_losing, support
from research_core.studies.institutional_buying.flows import BUYING, MARKETS, NOT_BUYING, STATES, UNKNOWN, WHY
from research_core.study_steps_v1 import Study, StudyStop

STUDY = Study(
    task="20261228-institutional-flow-condition",
    definition="institutional-buying.v1",
    registration="tasks/20261228-institutional-flow-condition/direction-draft.md",
    counting=(),
    labelling=(),
    programs=(
        "tasks/20261228-institutional-flow-condition/runbook.md",
        "tasks/20261228-institutional-flow-condition/run.py",
        "research_core/studies/institutional_buying/flows.py",
        "research_core/studies/institutional_buying/months.py",
        "research_core/studies/institutional_buying/summary.py",
        "research_core/kit/alignments.py",
        "research_core/kit/compare.py",
        "research_core/kit/trades.py",
    ),
    comparisons=("P1",),
    window={"start": "2010-01-04", "end": "2026-10-12"},
    cutoff="2026-10-12",
)
MAIN = (UNKNOWN, NOT_BUYING, BUYING)  # the main period: inside the data, in versions of the report that passed
WITHIN = ("month", "liquid")  # institutions buy large stocks: compare inside a size class too
UNKNOWN_LIMIT = 0.10
TOO_MANY_UNKNOWN = "too many unknown"
REASONS = {
    TOO_MANY_UNKNOWN: "判不出來的太多",
    "too few purchases": "符合的太少",
    "the range holds zero": "範圍太寬",
    "the average is below the useful gap": "估計不到 1 點",
    compare.THIN_MONTH: "同月能比的太少",
    "not better than the rest of its month": "同月沒有比較好",
}
NAMES = {"TWSE": "上市", "TPEx": "上櫃"}


def join(table: pd.DataFrame, judged: pd.DataFrame) -> pd.DataFrame:
    """`kit.alignments.purchases` beside `flows.judge`; both are in the order of the saved table."""
    if len(table) != len(judged) or not (table["code"].to_numpy() == judged["code"].to_numpy()).all():
        raise StudyStop("the states are not those of the saved purchases")
    return table.assign(**{name: judged[name].to_numpy() for name in ("market", "state", "why", "foreign", "trust", "filled")})


def counts(judged: pd.DataFrame) -> dict[str, Any]:
    """How many alignments are in each state, before any return is read."""
    main = judged.loc[judged["state"].isin(MAIN)]
    known = main.loc[main["state"].ne(UNKNOWN)]
    return {
        "states": {name: _size(judged.loc[judged["state"].eq(name)]) for name in STATES},
        "unknown_share": _unknown_share(judged),
        "why_unknown": {why: int(judged["why"].eq(why).sum()) for why in WHY},
        "years": {name: _years(main.loc[main["market"].eq(name)]) for name in MARKETS},
        "by_year": {int(str(year)): {name: int(part["state"].eq(name).sum()) for name in STATES} for year, part in judged.groupby("year")},
        "days_taken_as_zero": {
            "share_of_known_days": float(known["filled"].mean() / 60) if len(known) else None,
            "alignments_with_none": int(known["filled"].eq(0).sum()),
            "share_of_buying_days": float(known.loc[known["state"].eq(BUYING), "filled"].mean() / 60) if known["state"].eq(BUYING).any() else None,
        },
    }


def summarize(table: pd.DataFrame) -> dict[str, Any]:
    """Everything the report may use about money."""
    rows = compared(table)
    picked, others = (rows.loc[rows["state"].eq(name)] for name in (BUYING, NOT_BUYING))
    month = compare.same_month(picked, others, WITHIN)
    answer, reasons = compare.reading(picked, others, within=WITHIN, month_needed=True)
    if (_unknown_share(table) or 0.0) > UNKNOWN_LIMIT:
        answer, reasons = compare.CANNOT_TELL, (TOO_MANY_UNKNOWN, *reasons)
    beside, group = compare.average(picked), describe(picked)
    main = table.loc[table["state"].isin(MAIN)]
    years = {name: _years(main.loc[main["market"].eq(name)]) for name in MARKETS}
    alone = {name: rows.loc[rows["state"].isin((BUYING, NOT_BUYING)) & rows[name].eq(1)] for name in ("foreign", "trust")}
    return {
        "headline": {"answer": answer, "reasons": [REASONS[name] for name in reasons], "text": headline(answer, reasons, group, beside, month) + covers(years)},
        "fates": {name: fates(table.loc[table["state"].eq(name)]) for name in STATES},
        "P1": {
            "beside_fund": spread(beside), "beside_fund_with_its_costs": spread(compare.average(picked.assign(gap=picked["gap_fund_costs"]))),
            "buying": group, "not_buying": describe(others), "unknown": describe(rows.loc[rows["state"].eq(UNKNOWN)]),
            "distribution": {"edges": list(EDGES), "buying": histograms(picked), "not_buying": histograms(others)},
        },
        "P2": {
            "gap": month.gap, "cover": month.cover, "enough": month.enough, "buying": support(month.picked), "not_buying": support(month.others),
            "by_size": {name: {"buying": describe(picked.loc[picked["liquid"].eq(large)]), "not_buying": describe(others.loc[others["liquid"].eq(large)])}
                        for name, large in (("30_million_or_more", True), ("less", False))},
        },
        "P3": {"by_year": {"buying": compare.by_year(picked), "not_buying": compare.by_year(others)}, "without_the_best": compare.without_the_best(picked)},
        "P4": {name: {"beside_fund": spread(compare.average(part)), **describe(part)} for name, part in alone.items()},
    }  # fmt: skip


# --- the agreed words -------------------------------------------------------------------------------------------------


def headline(answer: str, reasons: Sequence[str], group: Mapping[str, Any], beside: compare.Average, month: compare.SameMonth) -> str:
    """The direction draft's sentence of that answer, with the numbers filled in."""
    middle = f"中位數 {signed(group.get('net_median'))}%，賠錢的占 {plain(group.get('losing_share'))}%"
    width = f"（範圍 {signed(beside.low)} 到 {signed(beside.high)}）"
    if answer == compare.WORTH_CONFIRMING:
        text = (
            f"均線轉多頭排列、而且法人前 60 天一直在買，隔天買，過去平均每筆淨報酬 {signed(group['net_mean'])}%，"
            f"比同期 0050 多 {plain(beside.mean)} 個百分點{width}，"
            f"比同月其他多頭排列多 {plain(month.gap)}；{middle}。這是看過的歷史，值得等新資料確認，還不能照著買。"
        )
        return text + still_losing(group["net_mean"], group["net_median"])
    if answer == compare.SHORT_OF_USEFUL:
        assert beside.low is not None
        small = "範圍整段都在 0 以上：有贏一點點，只是沒到 1 個百分點，不是沒用。" if beside.low > 0 else ""
        return (
            f"在這段歷史、照這個買賣方法，加上法人持續買沒有贏到有用的程度：平均每筆比同期 0050 差 {signed(beside.mean)} 個百分點{width}，"
            f"比同月其他多頭排列差 {signed(month.gap)}；{middle}。{small}"
        )
    why = "／".join(REASONS[name] for name in reasons)
    return f"均線多頭排列加上法人持續買，有沒有贏分不出來：平均每筆比同期 0050 差 {signed(beside.mean)} 個百分點{width}，{why}；{middle}。"


def covers(years: Mapping[str, Sequence[int] | None]) -> str:
    """Which market and years the answer is about."""
    parts = [f"{NAMES[name]} {span[0]} 到 {span[1]} 年" for name, span in years.items() if span]
    return f"只算{'、'.join(parts)}。" if parts else ""


# --- helpers ----------------------------------------------------------------------------------------------------------


def _unknown_share(rows: pd.DataFrame) -> float | None:
    """Of the alignments in the main period, how many have no known state."""
    main = rows.loc[rows["state"].isin(MAIN), "state"]
    return float(main.eq(UNKNOWN).mean()) if len(main) else None


def _size(rows: pd.DataFrame) -> dict[str, int]:
    return {"alignments": len(rows), "stocks": int(rows["code"].nunique()), "years": int(rows["year"].nunique())}


def _years(rows: pd.DataFrame) -> list[int] | None:
    return [int(rows["year"].min()), int(rows["year"].max())] if len(rows) else None
