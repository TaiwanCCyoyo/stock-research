"""Was a stock's revenue growing, and can the stored figures carry the question? The producer's `monthly_revenue`, before any return is read.

The table holds the latest version of each month, without announcement days. A later correction is looked for in the file
of the same month one year on, which repeats last year's figure: `counts` picks every list again with those and says how
many of the 40 change. `lines` are the draft's stop lines.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from sqlite3 import Connection
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core.kit.market import Bools, Floats
from research_core.studies.revenue_momentum import rules
from research_core.studies.revenue_momentum.rules import Dates, Stock

SHORT, LONG = 3, 12
SWAPPED, COMPARABLE, THIN_MONTHS, ABSENT = 2.0, 0.90, 0.10, 0.10  # the stop lines: 5% of 40; nine in ten; a tenth; a tenth
FIRST_SEEN = "FIRST_OBSERVED"
STILL_FILING = "2026-09"
ORDINARY = re.compile(r"(?!91)[1-9]\d{3}")  # four digits; 91xx are depositary receipts
COLUMNS = "market, code, revenue_month, current_revenue_k_twd AS own, prior_year_month_revenue_k_twd AS last_year, source_report_date, availability_kind"


@dataclass(frozen=True, eq=False)
class Revenue:
    """Code by month. `own`: as stored. `later`: what the file of one year on says of the month; NaN where there is none."""

    codes: tuple[str, ...]
    months: pd.PeriodIndex
    own: Floats
    later: Floats
    two_figures: int  # code months the two markets give different figures for: unknown


def read_table(connection: Connection) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The current rows, and every version of the rows that were ever changed."""
    rows = pd.read_sql_query(f"SELECT {COLUMNS} FROM monthly_revenue_current", connection)  # noqa: S608
    versions = pd.read_sql_query(
        "SELECT market, code, revenue_month, revision_no, current_revenue_k_twd AS own FROM monthly_revenue_revisions WHERE (market, code, revenue_month) IN "
        "(SELECT market, code, revenue_month FROM monthly_revenue_revisions WHERE revision_no > 1) ORDER BY market, code, revenue_month, revision_no",
        connection,
    )
    for frame in (rows, versions):
        frame["month"] = pd.PeriodIndex(frame["revenue_month"], freq="M")
    return rows, versions


def grids(rows: pd.DataFrame, codes: Sequence[str]) -> Revenue:
    months = pd.period_range(rows["month"].min(), rows["month"].max(), freq="M")
    mine = rows.loc[rows["code"].isin(list(codes))]
    place = pd.Index(list(codes)).get_indexer(pd.Index(mine["code"]))
    at = months.get_indexer(pd.PeriodIndex(mine["month"]))
    size = (len(codes), len(months))
    own, doubled = _put(size, place, at, mine["own"])
    later, _ = _put(size, place, at - LONG, mine["last_year"])
    later[(later == 0) & (own != 0)] = np.nan  # an empty cell of last year, not a correction to nothing
    return Revenue(tuple(codes), months, own, later, doubled)


def growing(revenue: Revenue, last: pd.Period, *, corrected: bool = False) -> tuple[Bools, Bools]:
    """(the average of the 3 months to `last` is above that of the 12, all 12 are known). `corrected`: by the later figures."""
    end = int(revenue.months.get_indexer(pd.PeriodIndex([last]))[0])
    if end < LONG - 1:
        raise ValueError(f"no twelve months of revenue up to {last}")
    window = (revenue.later if corrected else revenue.own)[:, end - LONG + 1 : end + 1]
    known = np.isfinite(window).all(axis=1)
    above = np.asarray(window[:, -SHORT:].mean(axis=1) > window.mean(axis=1), dtype=np.bool_)
    return np.asarray(known & above, dtype=np.bool_), np.asarray(known, dtype=np.bool_)


def lists(stocks: Sequence[Stock], revenue: Revenue, when: Dates, *, late: int = 0) -> list[list[int]]:
    """The 40 of every month; `late`: months the revenue is used later than the deadline allows."""
    return [rules.strongest(stocks, k, growing(revenue, month - 1 - late)[0]) for k, month in enumerate(when.months)]


# --- the counts that come before any return ---------------------------------------------------------------------------


def counts(stocks: Sequence[Stock], revenue: Revenue, rows: pd.DataFrame, versions: pd.DataFrame, when: Dates) -> dict[str, Any]:
    main = lists(stocks, revenue, when)
    found = {
        "1_corrections": corrections(stocks, revenue, main, when),
        "2_seen_corrections": seen(versions, revenue),
        "3_enough_names": names(stocks, revenue, main, when),
        "4_missing_companies": missing(rows, revenue.codes, when),
        "5_file_dates": file_dates(rows),
        "two_markets_two_figures": revenue.two_figures,
        "picked_below_30_million_a_day": float(np.mean([stocks[i].turnover[k] < 30e6 for k, one in enumerate(main) for i in one])) if any(main) else None,
    }
    return {"stop": lines(found), **found}


def lines(found: Mapping[str, Any]) -> list[str]:
    """Which of the draft's stop lines are crossed; empty when returns may be read."""
    first, third, fourth = found["1_corrections"], found["3_enough_names"], found["4_missing_companies"]
    crossed = {
        f"corrections change more than {SWAPPED:g} of the 40 a month": max(first["in_a_month"], first["out_a_month"]) > SWAPPED,
        f"less than {COMPARABLE:.0%} can be compared with a later figure": first["comparable_share"] < COMPARABLE,
        f"{THIN_MONTHS:.0%} of the months or more have fewer than {rules.SIZE} names": third["thin_share"] >= THIN_MONTHS,
        f"more than {ABSENT:.0%} of a year's companies are not among our stocks": any(one["share"] > ABSENT for one in fourth["by_year"].values()),
    }
    return [name for name, holds in crossed.items() if holds]


def corrections(stocks: Sequence[Stock], revenue: Revenue, main: Sequence[Sequence[int]], when: Dates) -> dict[str, Any]:
    """Every list again with the later figures; a stock without all twelve of them keeps its stored answer."""
    last = revenue.months[-1] - LONG
    came: list[int] = []
    went: list[int] = []
    by_year: dict[int, list[int]] = {}
    who: dict[str, int] = {}
    passing, comparable, no_own, turned = 0, 0, 0, 0
    for k, month in enumerate(when.months):
        if month - 1 > last:
            continue
        (old, known), (new, later) = growing(revenue, month - 1), growing(revenue, month - 1, corrected=True)
        both = known & later
        again = set(rules.strongest(stocks, k, np.where(both, new, old)))
        strong = np.array([stock.trend[k] and stock.liquid[k] for stock in stocks])
        passing, comparable, no_own = passing + int(strong.sum()), comparable + int((strong & both).sum()), no_own + int((strong & ~known).sum())
        turned += int((strong & both & (old != new)).sum())
        enter, leave = again - set(main[k]), set(main[k]) - again
        came.append(len(enter))
        went.append(len(leave))
        by_year.setdefault(month.year, []).append(max(len(enter), len(leave)))
        for place in enter | leave:
            who[stocks[place].code] = who.get(stocks[place].code, 0) + 1
    return {
        "months": len(came), "in_a_month": _average(came), "out_a_month": _average(went), "most_in_one_month": max([*came, *went], default=0),
        "passed_price_and_volume": passing, "comparable": comparable, "comparable_share": comparable / passing if passing else 0.0,
        "without_twelve_stored_months": no_own, "answer_turned": turned, "by_year": {year: _average(part) for year, part in by_year.items()},
        "most_often": dict(sorted(who.items(), key=lambda one: (-one[1], one[0]))[:20]),
    }  # fmt: skip


def seen(versions: pd.DataFrame, revenue: Revenue) -> dict[str, Any]:
    """Figures the producer saw change since it began to look: does the answer of that very month turn when the first one is put back?"""
    place = {code: k for k, code in enumerate(revenue.codes)}
    changed, ours, turned = 0, 0, 0
    for key, part in versions.groupby(["market", "code", "revenue_month"]):
        code = str(cast(tuple[Any, ...], key)[1])
        first, now = float(part["own"].iloc[0]), float(part["own"].iloc[-1])
        end = int(revenue.months.get_indexer(pd.PeriodIndex([part["month"].iloc[0]]))[0])
        changed += first != now
        if first == now or code not in place or end < LONG - 1:
            continue
        window = revenue.own[place[code], end - LONG + 1 : end + 1]
        ours += 1
        turned += _above([*window[:-1], first]) != _above([*window[:-1], now])
    return {"changed_figures": int(changed), "of_our_stocks": ours, "answer_turned": int(turned)}


def names(stocks: Sequence[Stock], revenue: Revenue, main: Sequence[Sequence[int]], when: Dates) -> dict[str, Any]:
    """How many pass each month, and how many the revenue or the price leaves unknown."""
    months = {}
    for k, month in enumerate(when.months):
        up, known = growing(revenue, month - 1)
        strong = np.array([stock.trend[k] and stock.liquid[k] for stock in stocks])
        priced = np.array([stock.measurable[k] and np.isfinite(stock.strength[k]) for stock in stocks])
        months[str(month)] = {
            "price_and_volume": int(strong.sum()), "and_revenue": int((strong & up & priced).sum()), "on_the_list": len(main[k]),
            "no_revenue_known": int((strong & ~known).sum()), "no_price_to_follow": int((strong & up & ~priced).sum()),
        }  # fmt: skip
    thin = [month for month, one in months.items() if one["and_revenue"] < rules.SIZE]
    return {"thin_share": len(thin) / len(months), "thin_months": thin, "by_month": months}


def missing(rows: pd.DataFrame, codes: Sequence[str], when: Dates) -> dict[str, Any]:
    """Companies that reported revenue but are not among our stocks, by year; and those that stopped reporting."""
    plain = cast(pd.DataFrame, rows.loc[rows["code"].map(lambda code: bool(ORDINARY.fullmatch(code)))])
    ours, by_year, year_of = set(codes), {}, plain["revenue_month"].str[:4].astype(int)
    for year in range(int(str(when.months[0])[:4]) - 1, int(str(when.months[-1])[:4]) + 1):
        there = set(plain.loc[year_of.eq(year), "code"])
        by_year[year] = {"companies": len(there), "not_ours": len(there - ours), "share": len(there - ours) / len(there) if there else 0.0}
    stopped = set(plain["code"]) - set(plain.loc[plain["revenue_month"].ge(STILL_FILING), "code"])
    return {"by_year": by_year, "stopped_reporting": {"ours": len(stopped & ours), "not_ours": len(stopped - ours)}}


def file_dates(rows: pd.DataFrame) -> dict[str, Any]:
    """Days from the end of the revenue month to the date printed on the file, of the months fetched in one go."""
    past = rows.loc[rows["availability_kind"].ne(FIRST_SEEN)]
    ends = pd.to_datetime(past["revenue_month"] + "-01") + pd.offsets.MonthEnd(0)
    days = cast(pd.Series, (pd.to_datetime(past["source_report_date"]) - ends).dt.days)
    told = days.dropna()
    spread = {f"{q:.0%}": float(told.quantile(q)) for q in (0.0, 0.1, 0.5, 0.9, 1.0)} if len(told) else {}
    return {"rows": len(past), "without_a_date": int(days.isna().sum()), "within_30_days": float(told.le(30).mean()) if len(told) else None, "days": spread}


# --- helpers ----------------------------------------------------------------------------------------------------------


def _put(size: tuple[int, int], place: Any, at: Any, values: pd.Series) -> tuple[Floats, int]:
    """The values on the grid. Two rows of one cell that differ make it unknown, and are counted."""
    cells = pd.DataFrame({"place": place, "at": at, "value": values.to_numpy(dtype=np.float64, na_value=np.nan)})
    cells = cells.loc[cells["at"].between(0, size[1] - 1)].dropna()
    spans = cells.groupby(["place", "at"])["value"].agg(["min", "max"])
    grid = np.full(size, np.nan)
    same = spans["min"].eq(spans["max"])
    spots = spans.index[same]
    grid[spots.get_level_values(0), spots.get_level_values(1)] = spans.loc[same, "min"]
    return grid, int((~same).sum())


def _above(window: Sequence[float]) -> bool | None:
    """None when a month is missing."""
    values = np.array(window, dtype=np.float64)
    return bool(values[-SHORT:].mean() > values.mean()) if np.isfinite(values).all() else None


def _average(values: Sequence[int]) -> float:
    return float(np.mean(values)) if values else 0.0
