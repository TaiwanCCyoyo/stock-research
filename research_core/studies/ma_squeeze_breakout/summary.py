"""From the saved purchases to the numbers and the headline of the squeeze study.

`purchases` checks the saved table and puts every row in one group and one fate; `summarize` compares the squeezed
group with 0050 and with the other alignments of its month, by `research_core.kit.compare`. All amounts are percent of
the money put in, or points against 0050.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.kit import compare
from research_core.kit.trades import FUND_TAX, SLIPPAGE, growth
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
FUND_MISSING, COMPARED = "fund_missing", "compared"
NOT_SETTLED = ("no_entry", "decided_before_entry", "unsettled")
FATES = (*NOT_SETTLED, FUND_MISSING, COMPARED)
LIQUID = math.log1p(30_000_000.0)  # the saved `liq` is log(1 + mean turnover of the 20 days before, TWD)
EDGES = tuple(range(-30, 42, 2))  # percent; the first and last count of a histogram are everything outside
REASONS = {
    "too few purchases": "能比的買賣太少",
    "the range holds zero": "範圍太寬",
    "the average is below the useful gap": "估計不到 1 點",
    compare.THIN_MONTH: "同月能比的太少",
    "not better than the rest of its month": "同一個月裡沒有比較好",
}


def purchases(saved: pd.DataFrame) -> pd.DataFrame:
    """One row per saved alignment: `picked` (its group), `fate`, and for the compared ones `net`, `gap` and `gap_fund_costs`.

    `net` takes the registered slippage off the saved net return, which already paid fees and tax. `gap` is `net` minus
    0050 before any cost; `gap_fund_costs` lets 0050 pay fees, tax and slippage too.
    """
    if saved.duplicated(["code", "t0"]).any():
        raise StudyStop("the saved table repeats an alignment")
    if strange := sorted(set(saved["w1"]) - set(GROUPS)) + sorted(set(saved["trade"]) - {*NOT_SETTLED, "settled"}):
        raise StudyStop(f"the saved table has values this study does not know: {strange}")
    date = cast(pd.Series, pd.to_datetime(saved["date"]))
    if not date.dt.year.eq(saved["year"]).all():
        raise StudyStop("a saved year is not the year of its date")
    settled, beside = saved["trade"].eq("settled"), saved["comparable"].astype(bool)
    compared = settled & beside
    if (beside & ~settled).any() or not np.isfinite(saved.loc[compared, ["net", "bench", "excess"]].to_numpy(dtype=np.float64)).all():
        raise StudyStop("a purchase said to be comparable has no result")
    if not np.allclose(saved.loc[compared, "net"] - saved.loc[compared, "bench"], saved.loc[compared, "excess"], rtol=0, atol=1e-12):
        raise StudyStop("a saved excess is not the net return minus 0050")
    fate = saved["trade"].where(~settled, FUND_MISSING).where(~compared, COMPARED)
    net = 100 * ((1 + saved["net"]) * (1 - SLIPPAGE) / (1 + SLIPPAGE) - 1)
    costs = growth(1.0, 1.0, tax=FUND_TAX)
    table = pd.DataFrame({
        "code": saved["code"].astype(str),
        "year": date.dt.year,
        "month": date.dt.year * 100 + date.dt.month,
        "group": saved["group"],
        "picked": [GROUPS[int(flag)] for flag in saved["w1"]],
        "fate": fate,
        "liquid": saved["liq"] >= LIQUID,
        "holding": saved["holding"],
        "net": net,
        "gap": net - 100 * saved["bench"],
        "gap_fund_costs": net - 100 * ((1 + saved["bench"]) * costs - 1),
        "saved_excess": saved["excess"],
    })
    return table.reset_index(drop=True)


def require_published(table: pd.DataFrame, published: Mapping[str, Mapping[str, Any]]) -> None:
    """Stop unless each published group of the saved study has the same comparable purchases and average as its own summary."""
    rows = _compared(table)
    have = {str(name): (len(part), float(part["saved_excess"].mean())) for name, part in rows.groupby("group")}
    want = {name: (int(group["comparable"]), float(group["excess_mean"])) for name, group in published.items() if group["comparable"]}
    wrong = sorted(name for name in {*have, *want} if name not in have or name not in want or not _same(have[name], want[name]))
    if wrong:
        raise StudyStop(f"groups {wrong} differ from the published summary: {have} against {want}")


def summarize(table: pd.DataFrame) -> dict[str, Any]:
    """Everything the report may use."""
    rows = _compared(table)
    picked, others = (rows.loc[rows["picked"].eq(name)] for name in (SQUEEZED, OTHERS))
    month = compare.same_month(picked, others)
    answer, reasons = compare.reading(picked, others)
    beside, group = compare.average(picked), describe(picked)
    return {
        "headline": {"answer": answer, "reasons": [REASONS[name] for name in reasons], "text": headline(answer, reasons, group, beside, month)},
        "fates": {name: fates(table.loc[table["picked"].eq(name)]) for name in GROUPS.values()},
        "beside_fund": _range(beside),
        "beside_fund_with_its_costs": _range(compare.average(picked.assign(gap=picked["gap_fund_costs"]))),
        "same_month": {
            "gap": month.gap, "cover": month.cover, "enough": month.enough,
            "squeezed": _support(month.picked), "others": _support(month.others),
        },
        "without_the_best": compare.without_the_best(picked),
        "by_year": {"squeezed": compare.by_year(picked), "others": compare.by_year(others)},
        "liquid": {**_range(compare.average(picked.loc[picked["liquid"]])), "squeezed": describe(picked.loc[picked["liquid"]])},
        "groups": {SQUEEZED: group, OTHERS: describe(others), UNKNOWN: describe(rows.loc[rows["picked"].eq(UNKNOWN)])},
        "distribution": {"edges": list(EDGES), SQUEEZED: _histograms(picked), OTHERS: _histograms(others)},
    }  # fmt: skip


def fates(part: pd.DataFrame) -> dict[str, int]:
    """Where every alignment of a group ended; the fates add up to `alignments`."""
    return {"alignments": len(part), **{name: int(part["fate"].eq(name).sum()) for name in FATES}}


def describe(rows: pd.DataFrame) -> dict[str, Any]:
    """The compared purchases of a group: what they made, and against 0050. A purchase loses when its net return is below zero."""
    size = _support(compare.support(rows))
    if rows.empty:
        return size
    net, gap = (rows[name].to_numpy(dtype=np.float64) for name in ("net", "gap"))
    return {
        **size,
        "net_mean": float(net.mean()), "net_median": float(np.median(net)), "losing_share": 100 * float((net < 0).mean()),
        "gap_mean": float(gap.mean()), "gap_median": float(np.median(gap)), "ahead_share": 100 * float((gap > 0).mean()),
        "sessions_held": float(rows["holding"].to_numpy(dtype=np.float64).mean()),
    }  # fmt: skip


# --- the agreed words -------------------------------------------------------------------------------------------------


def headline(answer: str, reasons: tuple[str, ...], group: Mapping[str, Any], beside: compare.Average, month: compare.SameMonth) -> str:
    """The direction draft's sentence of that answer, with the numbers filled in."""
    middle = f"淨報酬中位數 {_signed(group.get('net_median'))}%，賠錢的占 {_plain(group.get('losing_share'))}%"
    spread = f"（範圍 {_signed(beside.low)} 到 {_signed(beside.high)}）"
    if answer == compare.WORTH_CONFIRMING:
        text = (
            f"均線糾結後轉成多頭排列，隔天買，過去平均每筆淨報酬 {_signed(group['net_mean'])}%，比同期 0050 多 {_plain(beside.mean)} 個百分點{spread}，"
            f"比同月其他多頭排列多 {_plain(month.gap)}；{middle}。這是看過的歷史，值得等新資料確認，還不能照著買。"
        )
        return text + _still_losing(group["net_mean"], group["net_median"])
    if answer == compare.SHORT_OF_USEFUL:
        assert beside.low is not None
        inside = "同月沒有其他多頭排列可以比" if month.gap is None else f"比同月其他多頭排列差 {_signed(month.gap)}"
        thin = "（同月能比的太少，只供參考）" if month.gap is not None and not month.enough else ""
        small = "範圍整段都在 0 以上：有贏一點點，只是沒到 1 個百分點，不是沒用。" if beside.low > 0 else ""
        return (
            f"在這段歷史、照這個買賣方法，均線糾結後轉成多頭排列沒有贏到有用的程度：平均每筆比同期 0050 差 {_signed(beside.mean)} 個百分點{spread}，"
            f"{inside}{thin}；{middle}。{small}"
        )
    why = "／".join(REASONS[name] for name in reasons)
    return f"均線糾結後轉成多頭排列，照著買有沒有贏分不出來：平均每筆比同期 0050 差 {_signed(beside.mean)} 個百分點{spread}，{why}；{middle}。"


def _still_losing(mean: float, median: float) -> str:
    """Ahead of 0050 is not a gain: say so when the average or most purchases lost. What a few gains add is P3's to tell."""
    if mean < 0:  # and 0050 fell more, or the group would not be ahead of it
        return f"{'多數單子虧損，' if median < 0 else ''}平均仍虧損，只是比 0050 少跌。"
    return "多數單子虧損，但平均為正。" if median < 0 < mean else ""


def _signed(value: float | None) -> str:
    return "算不出來" if value is None else f"{value:+.2f}".replace("-", "−")


def _plain(value: float | None) -> str:
    return "算不出來" if value is None else f"{value:.2f}"


# --- helpers ----------------------------------------------------------------------------------------------------------


def _compared(table: pd.DataFrame) -> pd.DataFrame:
    return cast(pd.DataFrame, table.loc[table["fate"].eq(COMPARED)])


def _same(have: tuple[int, float], want: tuple[int, float]) -> bool:
    return have[0] == want[0] and math.isclose(have[1], want[1], rel_tol=1e-9, abs_tol=1e-12)


def _range(known: compare.Average) -> dict[str, float | None]:
    return {"mean": known.mean, "low": known.low, "high": known.high}


def _support(found: compare.Support) -> dict[str, int]:
    return {"trades": found.trades, "stocks": found.stocks, "years": found.years}


def _histograms(rows: pd.DataFrame) -> dict[str, list[int]]:
    """Counts of `net` and `gap` below the first edge, between each two edges, and from the last edge up."""
    edges: NDArray[np.float64] = np.array(EDGES, dtype=np.float64)
    return {
        name: [int(count) for count in np.bincount(np.searchsorted(edges, rows[name].to_numpy(dtype=np.float64), side="right"), minlength=len(edges) + 1)]
        for name in ("net", "gap")
    }
