"""What the CORE stop study says about its finished trades: counts and unknowns, then money. Describes; tests nothing.

Registration `tasks/20261228-core-stop-net-return/mission.md`. Input is the table `core_stop_trades_v1.trade_stock`
makes, with `year`. Every figure of money is percent of the money put in, already net of costs. There is no interval:
drawing whole years again held the true average in only 85-87% of invented worlds where it should hold it in 95%
(`detectable_difference.py --interval`), so the registration leaves it out instead of printing one that is too narrow.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.core_stop_trades_v1 import CHECKS, HELD, SOLD, STOPS, UNKNOWN

ARMS = ("hold", *STOPS)
NAMES = {"S02": "跌一成", "S05": "跌破季線", "S11": "從高點回落兩成"}
NOT_KNOWN = ("jump", "unsettled", "undecided")
MAX_NOT_KNOWN = 0.10
IN_TEXT = 1.0  # points: a check that moves a group's average by more is told in the report's text
TOP = 10
QUANTILES = {"p10": 0.10, "p25": 0.25, "median": 0.50, "p75": 0.75, "p90": 0.90}

_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]


def _net(frame: pd.DataFrame, column: str) -> _Floats:
    return (frame[column].to_numpy(dtype=np.float64) - 1) * 100


def _mean(values: _Floats) -> float | None:
    return float(values.mean()) if len(values) else None


def _percent(mask: _Bools) -> float | None:
    return 100 * float(mask.mean()) if len(mask) else None


def _spread(values: _Floats) -> dict[str, Any]:
    if not len(values):
        return {"n": 0}
    return {"n": len(values), "mean": float(values.mean()), **{name: float(np.quantile(values, q)) for name, q in QUANTILES.items()}}


def _tally(values: pd.Series) -> dict[str, int]:
    return {str(k): int(v) for k, v in values.value_counts().sort_index().items()}


# --- first: how much is known; says nothing about money -----------------------------------------------------------------------


def known_report(main: pd.DataFrame) -> dict[str, Any]:
    """Every cooled event in one row of the fixed denominator, and what is known per group when the hold is not."""
    status = main["status"]
    bought = main["entry"].ge(0)
    late = bought & main["entry"].gt(main["t0"] + 1)
    not_known = int(status.isin(NOT_KNOWN).sum())
    share = not_known / len(main) if len(main) else 1.0
    known = {"hold": main["exit"].ge(0), **{stop: main[f"{stop}_state"].isin((HELD, SOLD)) for stop in STOPS}}
    words = {True: "known", False: "unknown"}

    def together(stop: str, hold: bool, ok: bool) -> int:
        return int((bought & known["hold"].eq(hold) & known[stop].eq(ok)).sum())

    return {
        "events": len(main),
        "stocks": int(main["code"].nunique()),
        "rows": {name: int(status.eq(name).sum()) for name in ("no_buy", *NOT_KNOWN, "complete")},
        "not_known": {"events": not_known, "share": share, "limit": MAX_NOT_KNOWN, "within_limit": share <= MAX_NOT_KNOWN},
        "no_buy_first_open": _tally(main.loc[status.eq("no_buy"), "first_block"]),
        "bought_late": {"events": int(late.sum()), "first_open": _tally(main.loc[late, "first_block"])},
        "last_sale_late": _tally(main.loc[main["final_block"].ne(""), "final_block"]),
        "stop_unknown": {stop: int(main[f"{stop}_state"].eq(UNKNOWN).sum()) for stop in STOPS},
        "hold_and_stop_known": {stop: {f"hold {words[hold]}, stop {words[ok]}": together(stop, hold, ok) for hold in words for ok in words} for stop in STOPS},
        "complete_by_year": _tally(main.loc[status.eq("complete"), "year"]),
        "complete_without_fund_open": int((status.eq("complete") & main["fund"].isna()).sum()),
    }


# --- then: the money --------------------------------------------------------------------------------------------------------


def groups(common: pd.DataFrame) -> dict[str, Any]:
    """P1: each group's own result and, on the events where 0050 can be compared, its distance from 0050."""
    with_fund = common.loc[common["fund"].notna()]
    fund = _net(with_fund, "fund")
    found: dict[str, Any] = {"fund": _spread(fund)}
    for arm in ARMS:
        days = common["exit"] if arm == "hold" else common[f"{arm}_day"]
        here = _net(with_fund, arm)
        found[arm] = {
            **_spread(_net(common, arm)), "share_above_zero": _percent(_net(common, arm) > 0),
            "days_held_median": float((days - common["entry"]).median()),
            "same_events_as_fund": {"n": len(here), "mean": _mean(here), "mean_minus_fund": _mean(here - fund)},
        }  # fmt: skip
        if arm != "hold":
            moved = common.loc[common[f"{arm}_fund"].notna()]
            found[f"{arm}_then_fund"] = {**_spread(_net(moved, f"{arm}_fund")), "mean_minus_hold": _mean(_net(moved, f"{arm}_fund") - _net(moved, "hold"))}
    return found


def pairs(common: pd.DataFrame) -> dict[str, Any]:
    """P2: stop minus hold of the same purchase."""
    found: dict[str, Any] = {}
    for stop in STOPS:
        gap = _net(common, stop) - _net(common, "hold")
        shares = {name: _percent(mask) for name, mask in (("stop_better", gap > 0), ("same", gap == 0), ("stop_worse", gap < 0))}
        found[stop] = {**_spread(gap), "share": {**shares, "sold_by_stop": _percent(common[f"{stop}_state"].eq(SOLD).to_numpy(dtype=bool))}}
    return found


def early_sales(table: pd.DataFrame) -> dict[str, Any]:
    """P3: of the purchases whose close doubled within the year, how many each stop sold on or before that day."""
    bought = table["entry"].ge(0)
    doubled = table.loc[bought & table["doubled"].ge(table["entry"])]
    before = bought & table["doubled"].ge(0) & table["doubled"].lt(table["entry"])
    found: dict[str, Any] = {"doubled": len(doubled), "doubled_before_purchase": int(before.sum())}
    for stop in STOPS:
        value = doubled[f"{stop}_early"]
        sold, unknown = int(value.eq(1).sum()), int(value.isna().sum())
        low, high = (100 * k / len(doubled) if len(doubled) else None for k in (sold, sold + unknown))
        found[stop] = {"sold_early": sold, "unknown": unknown, "share_if_unknown_were_not": low, "share_if_unknown_were": high}
    return found


def losses(main: pd.DataFrame) -> dict[str, Any]:
    """P4: every sale a stop made, also where the hold itself has no last sale."""
    found: dict[str, Any] = {}
    for stop in STOPS:
        sold = main.loc[main[f"{stop}_state"].eq(SOLD)]
        net = np.sort(_net(sold, stop))
        worst = net[: max(1, len(net) // 10)] if len(net) else net
        days = sold[f"{stop}_day"] - sold["entry"]
        found[stop] = {
            **_spread(net), "share_below_zero": _percent(net < 0), "without_last_sale": int(sold["exit"].lt(0).sum()),
            "worst_tenth": {"from": float(worst[-1]) if len(worst) else None, "mean": _mean(worst)},
            "days_held": {name: float(days.quantile(q)) for name, q in QUANTILES.items()} if len(sold) else {},
            "first_open_after_signal": _tally(sold.loc[sold[f"{stop}_block"].ne(""), f"{stop}_block"]),
        }  # fmt: skip
    return found


def _left(values: pd.Series, best: Mapping[str, pd.Index]) -> dict[str, dict[str, Any]]:
    return {name: {"removed": len(gone), "mean": _mean(values.to_numpy(dtype=np.float64)[~values.index.isin(gone)])} for name, gone in best.items()}


def few_events(common: pd.DataFrame) -> dict[str, Any]:
    """P5: the average left after the ten best trades, the best stock or the best year, each by total profit.

    A group loses its own best. A gap loses the best of the hold, the same events for every stop; that choice helps the
    stops by construction, and says how much of the gap a few big winners make.
    """
    found: dict[str, Any] = {}
    for arm in ARMS:
        net = pd.Series(_net(common, arm), index=common.index)
        best = {
            "ten trades": net.nlargest(TOP).index,
            "stock": common.index[common["code"].eq(net.groupby(common["code"]).sum().idxmax())],
            "year": common.index[common["year"].eq(net.groupby(common["year"]).sum().idxmax())],
        }
        found[arm] = _left(net, best)
        found[arm]["year"]["which"] = int(common.loc[best["year"][0], "year"])
        if arm == "hold":
            for stop in STOPS:
                gap = pd.Series(_net(common, stop) - _net(common, "hold"), index=common.index)
                found[f"{stop} minus hold"] = _left(gap, best)
    found["by_year"] = {
        int(cast(Any, year)): {"n": len(part), **{arm: _mean(_net(part, arm)) for arm in ARMS}, "hold_median": float(np.median(_net(part, "hold")))}
        for year, part in common.groupby("year")
    }
    return found


def without_last_sale(main: pd.DataFrame, common: pd.DataFrame) -> dict[str, Any]:
    """Known money of the stops where the hold has no last sale, and two pictures of the average with those events added.

    The pictures put the last close, or nothing, in place of an unknown sale. They are no bounds.
    """
    lost = main.loc[main["status"].isin(("unsettled", "jump")) & main["entry"].ge(0)]
    can = main.loc[main["status"].eq("unsettled") & ~np.logical_or.reduce([main[f"{stop}_state"].eq(UNKNOWN) for stop in STOPS])]
    both = pd.concat([common, can])
    pictures = {
        name: {arm: _mean((both[arm].fillna(value) - 1).to_numpy(dtype=np.float64) * 100) for arm in ARMS}
        for name, value in (("at the last close", both["last_close"]), ("worth nothing", 0.0))
    }
    stops = {stop: _spread(_net(lost.loc[lost[stop].notna()], stop)) for stop in STOPS}
    return {"stops_with_known_money": stops, "added_events": len(can), "averages": pictures}


def checks(table: pd.DataFrame, main_means: Mapping[str, float | None]) -> dict[str, Any]:
    """The appendix: each rule changed once, on its own complete events. `in_text`: which averages moved by over a point."""
    found: dict[str, Any] = {}
    for name in CHECKS:
        rows = table.loc[table["rules"].eq(name)]
        common = rows.loc[rows["status"].eq("complete")]
        means = _means(common)
        change = {k: v - was for k, v in means.items() if v is not None and (was := main_means[k]) is not None}
        found[name] = {
            "complete": len(common), "mean": means, "change": change, "early": early_sales(rows),
            "in_text": sorted(k for k, v in change.items() if abs(v) > IN_TEXT),
        }  # fmt: skip
    return found


def _means(common: pd.DataFrame) -> dict[str, float | None]:
    moved = {f"{stop}_then_fund": _mean(_net(common.loc[common[f"{stop}_fund"].notna()], f"{stop}_fund")) for stop in STOPS}
    return {**{arm: _mean(_net(common, arm)) for arm in ARMS}, **moved}


def summarize(table: pd.DataFrame, calendar: pd.DatetimeIndex) -> dict[str, Any]:
    """Everything the report may use, from the trades of the main rules and of the checks."""
    main = table.loc[table["rules"].eq("main")].reset_index(drop=True)
    common = main.loc[main["status"].eq("complete")].reset_index(drop=True)
    known = known_report(main)
    if common.empty:
        return {"known": known, "headline": None}
    early = early_sales(main)
    p1 = groups(common)
    largest = common.nlargest(TOP, "hold")
    return {
        "known": known,
        "headline": headline(known, p1, early),
        "groups": p1,
        "pairs": pairs(common),
        "early_sales": early,
        "losses": losses(main),
        "few_events": few_events(common),
        "without_last_sale": without_last_sale(main, common),
        "checks": checks(table, _means(common)),
        "largest_holds": [
            {"code": r["code"], **{k: str(calendar[r[k]])[:10] for k in ("t0", "entry", "exit")}, "net": (r["hold"] - 1) * 100}
            for r in largest.to_dict("records")
        ],
    }


# --- the agreed words ---------------------------------------------------------------------------------------------------------


def _signed(value: float | None) -> str:
    return "沒有數字" if value is None else f"{value:+.1f}%"


def _share(item: Mapping[str, Any]) -> str:
    low, high = item["share_if_unknown_were_not"], item["share_if_unknown_were"]
    if low is None:
        return "沒有數字"
    return f"{low:.1f}%" if f"{low:.1f}" == f"{high:.1f}" else f"{low:.1f}% 到 {high:.1f}%"


def headline(known: Mapping[str, Any], p1: Mapping[str, Any], early: Mapping[str, Any]) -> dict[str, Any]:
    """The direction draft's sentence with the numbers filled in, always in the registered order and never ranked."""
    hold, fund = _signed(p1["hold"]["mean"]), _signed(p1["fund"].get("mean"))
    stops = "、".join(_signed(p1[stop]["mean"]) for stop in STOPS)
    names = "、".join(NAMES[stop] for stop in STOPS)
    rows, share = known["rows"], 100 * known["not_known"]["share"]
    sample = (
        f"冷卻後共 {known['events']:,} 筆，算得完整的 {rows['complete']:,} 筆；買不到 {rows['no_buy']:,}、判不出來 {rows['undecided']:,}、"
        f"價格接不起來 {rows['jump']:,}、沒結算 {rows['unsettled']:,}。"
    )
    same = p1["hold"]["same_events_as_fund"]
    beside = f"，同期 0050 是 {fund}"
    if same["n"] < rows["complete"]:  # the two averages would not be about the same trades
        beside = f"（0050 有報價可比的 {same['n']:,} 筆：抱滿一年 {_signed(same['mean'])}，同期 0050 {fund}）"
    if known["not_known"]["within_limit"]:
        text = (
            f"過去買進強勢股抱滿一年，平均每筆淨報酬 {hold}{beside}；{names}就賣的，各是 {stops}"
            f"（次要：一年內翻倍的，各有 {'、'.join(_share(early[stop]) for stop in STOPS)} 在翻倍前被賣掉）。這是過去的描述，沒有判斷哪種有用。"
        )
    else:
        text = f"{share:.1f}% 的事件算不出來，超過一成；算得出來的那些，抱滿一年平均 {hold}，三種停損（{names}）{stops}，不能代表全部強勢股。"
    return {"branch": "成立" if known["not_known"]["within_limit"] else "分不出來", "text": text, "sample": sample}
