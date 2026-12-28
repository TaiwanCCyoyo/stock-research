"""What the CORE entry study says once the money is joined: averages beside 0050, what a few trades make, and the headline.

Registration `tasks/20261228-core-entry-conditions/mission.md`. Input is the table of `core_entry_conditions_v1` with the
finished study's `hold` and `fund` (what 1 becomes after costs, over the same two days). Every figure is percent of the
money put in, or percentage points against 0050. An exploratory comparison: no test and no interval. `luck` is what
`what_would_show.py` finds on invented prices with the real shares of trades; it is printed beside a gap and never
decides the headline.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.core_entry_conditions_v1 import CONDITIONS, STATES, group, shared_months

TOP = 10
QUANTILES = {"p10": 0.10, "median": 0.50, "p90": 0.90}
PASS, FAIL, UNDECIDED = "成立", "不成立", "分不出來"

_Floats = NDArray[np.float64]


def _mean(values: _Floats) -> float | None:
    return float(values.mean()) if len(values) else None


def _values(frame: pd.DataFrame, column: str) -> _Floats:
    return frame[column].to_numpy(dtype=np.float64)


def join_money(table: pd.DataFrame, trades: pd.DataFrame) -> pd.DataFrame:
    """The comparable events with `net` (percent) and `excess` (points over 0050). `trades`: the main rules, one row an event."""
    both = table.merge(trades[["code", "t0", "hold", "fund"]], on=["code", "t0"], how="outer", validate="one_to_one", indicator=True)
    if not both["_merge"].eq("both").to_numpy().all():
        raise ValueError("the saved trades are not exactly the counted events")
    found = cast(pd.DataFrame, both.loc[both["comparable"].astype(bool)].drop(columns="_merge").reset_index(drop=True))
    if found[["hold", "fund"]].isna().to_numpy().any():
        raise ValueError("a comparable event has no result")
    return found.assign(net=(found["hold"] - 1) * 100, excess=(found["hold"] - found["fund"]) * 100)


# --- one group ------------------------------------------------------------------------------------------------------------------


def without_the_best(part: pd.DataFrame) -> dict[str, Any]:
    """The average excess left without the year that adds the most in total, and without the ten highest trades; each alone."""
    if part.empty:
        return {"year": None, "without_year": None, "without_ten": None}
    excess = _values(part, "excess")
    years, row = np.unique(part["year"].to_numpy(dtype=np.int64), return_inverse=True)
    best = int(np.argmax(np.bincount(row, weights=excess)))
    return {"year": int(years[best]), "without_year": _mean(excess[row != best]), "without_ten": _mean(np.sort(excess)[:-TOP])}


def describe(part: pd.DataFrame) -> dict[str, Any]:
    """P1 to P4 of one group. `top_ten_share`: of everything the winning trades made, how much the ten largest made."""
    net, excess = _values(part, "net"), _values(part, "excess")
    if part.empty:
        return {"trades": 0}
    gains = np.sort(net[net > 0])[::-1]
    years = {
        int(cast(Any, year)): {"trades": len(rows), "excess_mean": _mean(_values(rows, "excess")), "net_mean": _mean(_values(rows, "net"))}
        for year, rows in part.groupby("year")
    }
    return {
        "trades": len(part), "stocks": int(part["code"].nunique()), "years": int(part["year"].nunique()),
        "excess_mean": _mean(excess), "excess_median": float(np.median(excess)), "share_above_fund": 100 * float((excess > 0).mean()),
        "net": {
            "mean": _mean(net), **{name: float(np.quantile(net, q)) for name, q in QUANTILES.items()}, "share_above_zero": 100 * float((net > 0).mean()),
            "top_ten_share": 100 * float(gains[:TOP].sum() / gains.sum()) if len(gains) else None,
        },
        "few_trades": without_the_best(part), "by_year": years,
    }  # fmt: skip


def same_month(comparable: pd.DataFrame) -> float | None:
    """`on` minus `off` inside each month that has both, weighted by the `on` trades of the month."""
    on, off = shared_months(comparable)
    if on.empty:
        return None
    months, row = np.unique(_values(on, "month"), return_inverse=True)
    other = np.searchsorted(months, _values(off, "month"))
    inside, outside = np.bincount(row), np.bincount(other)
    gap = np.bincount(row, weights=_values(on, "excess")) / inside - np.bincount(other, weights=_values(off, "excess")) / outside
    return float(np.average(gap, weights=inside))


# --- the agreed rule and words -----------------------------------------------------------------------------------------------------


def judge(known: Mapping[str, Any], on: Mapping[str, Any], month_gap: float | None) -> tuple[str, list[str]]:
    """C3 of the direction draft, for the industry condition only: the branch of the headline and why, in the agreed order."""
    hot = known["hot"]
    reasons = [] if hot["on"]["comparable"]["enough"] and hot["off"]["comparable"]["enough"] else ["筆數不夠"]
    if not hot["unknown_within_limit"]:
        reasons.append("判不出來的太多")
    if reasons:
        return UNDECIDED, reasons
    if on["excess_mean"] <= 0:
        return FAIL, []
    few = on["few_trades"]
    if few["without_year"] is None or few["without_year"] <= 0:
        reasons.append("拿掉最好的一年就沒有贏 0050")
    if few["without_ten"] is None or few["without_ten"] <= 0:
        reasons.append(f"拿掉最賺的 {TOP} 筆就沒有贏 0050")
    if not hot["same_month"]["enough"]:
        reasons.append("能同月比的太少")
    elif month_gap is None or month_gap <= 0:
        reasons.append("同一個月裡沒有比較好")
    return (UNDECIDED, reasons) if reasons else (PASS, [])


def _against_fund(item: Mapping[str, Any]) -> str:
    value = item.get("excess_mean")
    return "算不出來" if value is None else f"{'多' if value > 0 else '少'} {abs(value):.1f} 個百分點"


def headline(branch: str, reasons: list[str], groups: Mapping[str, Mapping[str, Any]]) -> str:
    """The direction draft's sentence of that branch with the numbers filled in."""
    hot, up = groups["hot"], groups["up"]
    on, off = _against_fund(hot["on"]), _against_fund(hot["off"])
    market = f"大盤多頭時買的{_against_fund(up['on'])}，不是多頭時買的{_against_fund(up['off'])}。"
    if branch == PASS:
        return (
            f"同業一起強的時候買強勢股，抱一年平均每筆比同期 0050 {on}（其他強勢股{off}），拿掉最好的一年、最賺的 {TOP} 筆也還是多。"
            f"值得等新資料確認，還不能照著買。{market}"
        )
    if branch == FAIL:
        return (
            f"在這段歷史、抱一年，依這兩個固定條件沒有找到值得未來確認的買法。同業一起強的時候買強勢股，平均每筆還是比同期 0050 {on}"
            f"（其他強勢股{off}）。{market}"
        )
    return f"同業一起強的時候買強勢股，值不值得未來確認分不出來（{'、'.join(reasons)}）：平均每筆比同期 0050 {on}，其他強勢股{off}。{market}"


def summarize(table: pd.DataFrame, known: Mapping[str, Any], trades: pd.DataFrame, luck: Mapping[str, Any]) -> dict[str, Any]:
    """Everything the report may use. `luck[condition][gap]` is the middle nine tenths of worlds where the condition is worth nothing, or None."""
    comparable = join_money(table, trades)
    groups = {condition: {name: describe(group(comparable, condition, name)) for name in STATES} for condition in CONDITIONS}
    gaps: dict[str, Any] = {}
    for condition, found in groups.items():
        on, off = found["on"].get("excess_mean"), found["off"].get("excess_mean")
        gaps[condition] = {"on_minus_off": None if on is None or off is None else on - off, "luck_alone": luck[condition]}
    month_gap = same_month(comparable)
    gaps["hot"]["same_month"] = month_gap
    branch, reasons = judge(known, groups["hot"]["on"], month_gap)
    chance = luck["hot"]["same_month"]  # None where luck could not be estimated: then nothing is a clue
    clue = branch != PASS and known["hot"]["same_month"]["enough"] and chance is not None and month_gap is not None and month_gap > chance[1]
    return {
        "headline": {"branch": branch, "reasons": reasons, "text": headline(branch, reasons, groups)},
        "clue_kept_not_a_candidate": bool(clue),
        "all": describe(comparable),
        "groups": groups,
        "gaps": gaps,
    }
