"""Every purchase of the study, and beside each the stocks that bounced in the same week from a low in no dense zone.

One row per signal, also when nothing was bought. All ties go to the smaller code.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, NamedTuple, cast

import numpy as np
import pandas as pd

from research_core.kit import market, stops
from research_core.kit.bars import week_ends
from research_core.kit.market import Prices
from research_core.kit.turnover import HOT, MIDDLE, UNKNOWN, add_thirds
from research_core.studies.dense_zone_entry.rules import FREE, Stock

SKIPPED = "already_held"
PICKS, FEWEST = 5, 3  # look-alikes of one purchase, and how many must have a known result
ALIKE = ("above", "run", "move")
UP, DOWN, NEITHER = "up_first", "stop_first", "neither"
AFTER = 5  # sessions after the close below the stop
TOLD = ("fate", "t0", "entry", "exit", "gain", "ahead", "points", "cost", "room", "zero", "first", "after")


class Found(NamedTuple):
    """`main`: every signal; `others`: every look-alike played, `owner` is its row in `main`; `bounces`: all that passed steps 1 and 2."""

    main: pd.DataFrame
    others: pd.DataFrame
    bounces: pd.DataFrame
    without_share_count: int


def everything(stocks: Mapping[str, Stock], fund: Prices, days: pd.DatetimeIndex) -> Found:
    known = with_thirds(stocks)
    bounces = cast(pd.DataFrame, known.loc[known["tier"].isin((MIDDLE, HOT))]).reset_index(drop=True)
    bounces["week"] = np.searchsorted(np.flatnonzero(week_ends(days)), bounces["day"])
    main = bought(bounces, stocks, fund, days)
    others = look_alikes(main, bounces, stocks, fund)
    result = others.loc[others["ahead"].notna()].groupby("owner")["ahead"]
    main["beside"] = result.mean().where(result.size() >= FEWEST).reindex(main.index)
    return Found(main, others, bounces, int(known["tier"].eq(UNKNOWN).sum()))


def with_thirds(stocks: Mapping[str, Stock]) -> pd.DataFrame:
    """Every bounce with its third by traded over market value, among all stocks with enough traded value on that day."""
    sessions, bounces = [], []
    for code, stock in sorted(stocks.items()):
        day = np.flatnonzero(stock.liquid)
        sessions.append(pd.DataFrame({"day": day, "turnover": stock.rate[day]}).assign(code=code))
        bounces.append(stock.bounces.assign(code=code))
    tiers = add_thirds(pd.concat(sessions, ignore_index=True), True)
    return pd.concat(bounces, ignore_index=True).merge(tiers[["day", "code", "tier"]], on=["day", "code"], how="left", validate="one_to_one")


def bought(bounces: pd.DataFrame, stocks: Mapping[str, Stock], fund: Prices, days: pd.DatetimeIndex) -> pd.DataFrame:
    """The signals in order of time; one while the stock is held, or its purchase is still waited for, is passed over."""
    signals = bounces.loc[bounces["event"].astype(bool)].sort_values(["day", "code"]).reset_index(drop=True)
    free: dict[str, int] = {}
    told = []
    for code, day, stop in zip(signals["code"], signals["day"], signals["lower"], strict=True):
        if day < free.get(code, 0):
            told.append({"fate": SKIPPED, "t0": day})
            continue
        row = trade(stocks[code], fund, int(day), float(stop))
        free[code] = row["free"]
        told.append(row)
    day = signals["day"].to_numpy(dtype=np.int64)
    year, month = market.years(days)[day], np.asarray(pd.Series(days).dt.month, dtype=np.int64)[day]
    made = signals.assign(risk=1 - signals["lower"] / signals["close"], year=year, month=year * 100 + month)
    return pd.concat([made, pd.DataFrame(told, columns=pd.Index(TOLD))], axis=1)


def look_alikes(main: pd.DataFrame, bounces: pd.DataFrame, stocks: Mapping[str, Stock], fund: Prices) -> pd.DataFrame:
    """For each purchase of `main` with a result, the five nearest other stocks of that week whose low was in no zone.

    Near: the gaps in `ALIKE`, each over its standard deviation among all bounces of the week, added up. Each look-alike gets its stop the
    same share below its own close and then its own way out. A stock is taken once, on its nearest day.
    """
    weeks = {week: part for week, part in bounces.groupby("week")}
    told = []
    for row in cast(Any, main.loc[main["ahead"].notna()]).itertuples():
        week = weeks[row.week]
        pool = week.loc[week["place"].eq(FREE) & week["code"].ne(row.code)]
        apart = sum(((pool[name] - getattr(row, name)) / week[name].std(ddof=0)).abs() for name in ALIKE)
        near = pool.assign(apart=apart).dropna(subset=["apart"]).sort_values(["apart", "code", "day"]).drop_duplicates("code").head(PICKS)
        for other in near.itertuples():
            made = trade(stocks[other.code], fund, int(other.day), float(other.close) * (1 - row.risk))
            kept = {name: getattr(other, name) for name in ("code", "day", "close", *ALIKE, "slow", "apart")}
            told.append({"owner": row.Index, **kept, "risk": row.risk, **{name: made[name] for name in TOLD}})
    return pd.DataFrame(told, columns=pd.Index(("owner", "code", "day", "close", *ALIKE, "slow", "apart", "risk", *TOLD)))


def trade(stock: Stock, fund: Prices, day: int, stop: float) -> dict[str, Any]:
    """One purchase by the rule, with what the price did around the zone (P3).

    `first`: whether the close rose by one planned loss above the signal's close before it fell below the stop, or the stock was sold before
    either. `after`: percent from the first close below the stop to the close five sessions later, so the day that broke it does not count.
    """
    prices = stock.prices
    row = stops.play(prices, fund, day, stop, stock.under)
    row |= {"first": None, "after": math.nan}
    if row["fate"] not in stops.PRICED:
        return row
    held = prices.close[row["entry"] : row["exit"] + (row["fate"] != stops.SOLD)]
    fell = np.flatnonzero(held < stop)
    rose = np.flatnonzero(held >= 2 * float(prices.close[day]) - stop)
    if len(rose) and (not len(fell) or rose[0] < fell[0]):
        row["first"] = UP
    else:
        row["first"] = DOWN if len(fell) else NEITHER
    if len(fell):
        broke = row["entry"] + int(fell[0])
        later = slice(broke + 1, broke + 1 + AFTER)
        closes = prices.close[later][prices.valid[later]]
        if broke + AFTER < len(prices.close) and len(closes) and not prices.jumps[later].any():
            row["after"] = 100 * (float(closes[-1]) / float(prices.close[broke]) - 1)
    return row
