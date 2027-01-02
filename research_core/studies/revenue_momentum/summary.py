"""From the lists to the numbers and the headline of the revenue momentum study.

One number answers: the average of (portfolio month minus 0050 month) times 12, in points a year. Its range takes each six
months as one independent piece, 95%. Everything else describes, and cannot change that answer.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

import numpy as np
import pandas as pd

from research_core.kit.alignments import plain, signed
from research_core.kit.market import Floats, Prices, years
from research_core.kit.trades import FEE
from research_core.studies.revenue_momentum import portfolio, revenue, rules
from research_core.studies.revenue_momentum.portfolio import Played, Rules
from research_core.study_steps_v1 import Study

_HERE, _CODE = "tasks/20270102-revenue-momentum", "research_core/studies/revenue_momentum"
STUDY = Study(
    task="20270102-revenue-momentum",
    definition="revenue-momentum.v1",
    registration=f"{_HERE}/direction-draft.md",
    counting=(),
    labelling=(),
    programs=(
        f"{_HERE}/runbook.md",
        f"{_HERE}/run.py",
        *(f"{_CODE}/{name}.py" for name in ("rules", "revenue", "portfolio", "summary")),
        "research_core/kit/market.py",
        "research_core/kit/trades.py",
    ),
    comparisons=("P1",),
    window={"start": "2013-01-01", "end": "2026-10-12"},
    cutoff="2026-10-12",
)
USEFUL, CLAIM = 5.0, 13.0  # points a year
BLOCK, T_95 = 6, 2.074  # months in a piece; Student t for 23 pieces
PIECES = 23
PUBLISHED = pd.Timestamp("2025-02-23")
YES, NO, CANNOT_TELL = "worth_confirming", "short_of_useful", "cannot_tell"
SENSITIVE = "這個答案對營收哪天公布很敏感，還不算驗證過。"
AT_THE_CLOSE = "這個答案也對收盤買不買得到很敏感：收在漲跌停就不成交的話，答案會不同。"


# --- one comparison ---------------------------------------------------------------------------------------------------


def range_of(gaps: Floats) -> dict[str, float]:
    """`gaps`: one a month, as shares. The last piece also holds the month left over."""
    if len(gaps) // BLOCK != PIECES:
        raise ValueError(f"the range is fixed for {PIECES} pieces of {BLOCK} months")
    yearly = 1200 * gaps
    pieces = np.array([yearly[k * BLOCK : (k + 1) * BLOCK if k < PIECES - 1 else None].mean() for k in range(PIECES)])
    mean, half = float(yearly.mean()), T_95 * float(pieces.std(ddof=1)) / PIECES**0.5
    return {"mean": mean, "low": mean - half, "high": mean + half}


def reading(known: Mapping[str, float]) -> str:
    if known["high"] < USEFUL:
        return NO
    return YES if known["mean"] >= USEFUL and known["low"] > 0 else CANNOT_TELL


def size(known: Mapping[str, float]) -> str:
    """Beside the source's own lead, as an order of size only."""
    return "比原文小" if known["high"] < CLAIM else "大小和原文相容"


def fund_months(fund: Prices, trade: rules.Ints, slippage: float) -> tuple[Floats, Floats]:
    """0050 bought once at the first change of the list and kept: its months, and its value each day. A day without a price keeps the last one."""
    close = pd.Series(fund.close).ffill().to_numpy(dtype=np.float64)[trade[0] : trade[-1] + 1]
    value = close / close[0]
    at = trade - trade[0]
    months = value[at[1:]] / value[at[:-1]] - 1
    months[0] = (1 + months[0]) / ((1 + slippage) * (1 + FEE)) - 1
    paid = value / ((1 + slippage) * (1 + FEE))
    paid[0] = 1.0
    return months, paid


# --- everything the report may use ------------------------------------------------------------------------------------


def summarize(
    stocks: Sequence[rules.Stock], known: revenue.Revenue, when: rules.Dates, fund: Prices, days: pd.DatetimeIndex
) -> tuple[dict[str, Any], pd.DataFrame]:
    """The numbers, and the main list with what each name was picked on."""
    grids, base, months = portfolio.market_of(stocks), Rules(), range(len(when.months))
    main = revenue.lists(stocks, known, when)
    held = days[when.trade[0] : when.trade[-1] + 1]

    def told(lists: Sequence[Sequence[int]], how: Rules = base) -> tuple[Played, dict[str, Any]]:
        played = portfolio.play(grids, when.trade, lists, how)
        bench = fund_months(fund, when.trade, how.slippage)[0]
        return played, {"ahead": range_of(played.months - bench), **_describe(played, held)}

    own, first = told(main)
    bench, bench_value = fund_months(fund, when.trade, base.slippage)
    gaps = own.months - bench
    no_revenue, without = told([rules.strongest(stocks, k, None) for k in months])
    everything, liquid = told([rules.all_liquid(stocks, k) for k in months], replace(base, stop=None))
    _, late = told(revenue.lists(stocks, known, when, late=1))
    _, strict = told(main, replace(base, at_limit=True))
    answer, other, closed = (reading(one["ahead"]) for one in (first, late, strict))
    warnings = (SENSITIVE if other != answer else "") + (AT_THE_CLOSE if closed != answer else "")
    fund_told = {"yearly": portfolio.yearly(bench_value, held), "deepest": portfolio.deepest(bench_value)}
    bought = days[when.trade[:-1]]
    summary = {
        "headline": {"answer": answer, "size": size(first["ahead"]), "text": headline(answer, first, fund_told) + warnings},
        "P1": {
            **first, "fund": fund_told, "tally": own.tally,
            "hidden_changes": [{"code": code, "day": str(days[day])[:10]} for code, day in own.hidden],
            "months": [
                {"month": str(month), "bought": str(bought[k])[:10], "names": own.names[k], "own": 100 * float(own.months[k]), "fund": 100 * float(bench[k])}
                for k, month in enumerate(when.months)
            ],
        },
        "P2": {
            "no_revenue": {**without, "revenue_adds": range_of(own.months - no_revenue.months)},
            "all_liquid": {**liquid, "the_picking_adds": range_of(own.months - everything.months)},
        },
        "P3": {
            "source_costs": told(main, replace(base, slippage=0.0))[1],
            "slippage_0.3%": told(main, replace(base, slippage=0.003))[1],
            "everything_trades": told(main, replace(base, fill=True))[1],
            "no_trade_at_the_limit": {**strict, "answer": closed, "same_answer": closed == answer},
            **_spans(gaps, bought),
        },
        "P4": {**late, "answer": other, "same_answer": other == answer},
    }  # fmt: skip
    return summary, _picks(stocks, main, when, days)


def headline(answer: str, own: Mapping[str, Any], fund: Mapping[str, float]) -> str:
    """The direction draft's sentence of that answer, with the numbers filled in."""
    ahead = own["ahead"]
    start = "營收在成長、股價也強的 40 檔，每月換一次，扣成本後"
    width = f"（範圍 {signed(ahead['low'])} 到 {signed(ahead['high'])}）"
    middle = {
        YES: f"平均一年比 0050 多 {plain(ahead['mean'])} 個百分點{width}，{size(ahead)}。",
        NO: f"沒有贏到有用的程度：平均一年和 0050 差 {signed(ahead['mean'])} 個百分點{width}，{size(ahead)}。",
        CANNOT_TELL: f"平均一年和 0050 差 {signed(ahead['mean'])} 個百分點{width}，贏不贏分不出來；{size(ahead)}。",
    }[answer]
    both = f"年化 {signed(own['yearly'])}%，0050 是 {signed(fund['yearly'])}%；最多跌過 {plain(-own['deepest'])}%，0050 是 {plain(-fund['deepest'])}%。"
    return start + middle + both + ("這是看過的歷史，還不能照著買。" if answer == YES else "")


# --- helpers ----------------------------------------------------------------------------------------------------------


def _describe(played: Played, held: pd.DatetimeIndex) -> dict[str, float]:
    count = len(played.months) / 12
    return {
        "yearly": portfolio.yearly(played.value, held), "deepest": portfolio.deepest(played.value), "names": float(np.mean(played.names)),
        "sold_a_year": played.traded / count, "cost_a_year": 100 * played.cost / count,
    }  # fmt: skip


def _spans(gaps: Floats, bought: pd.DatetimeIndex) -> dict[str, Any]:
    """Points ahead by year of purchase (the sum of its months), the lead a year without the best year, and since the article."""
    points, year = 100 * gaps, years(bought)
    by_year = {int(one): {"months": int((year == one).sum()), "ahead": float(points[year == one].sum())} for one in np.unique(year)}
    best = max(by_year, key=lambda one: by_year[one]["ahead"])
    since = np.asarray(bought > PUBLISHED)
    return {
        "by_year": by_year,
        "without_the_best_year": {"year": best, "ahead": 12 * float(points[year != best].mean())},
        "since_the_article": {"months": int(since.sum()), "ahead": 12 * float(points[since].mean())},
    }


def _picks(stocks: Sequence[rules.Stock], main: Sequence[Sequence[int]], when: rules.Dates, days: pd.DatetimeIndex) -> pd.DataFrame:
    return pd.DataFrame([
        {"month": str(when.months[k]), "decided": days[when.decide[k]], "rank": rank, "code": stocks[i].code,
         "five_day": float(stocks[i].strength[k]), "turnover": float(stocks[i].turnover[k])}
        for k, one in enumerate(main) for rank, i in enumerate(one, 1)
    ], columns=pd.Index(["month", "decided", "rank", "code", "five_day", "turnover"]))  # fmt: skip
