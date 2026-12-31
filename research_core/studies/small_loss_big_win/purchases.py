"""Every purchase of the study: which signals are bought, in which turnover third, and the look-alikes beside them.

Input is one `rules.Stock` per stock. Each table has one row per signal, also when nothing was bought, so no signal
disappears. All ties go to the smaller code.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core.kit import market
from research_core.kit.market import Prices
from research_core.studies.small_loss_big_win.rules import DAILY, HOLD, WEEKLY, Speed, Stock, play, week_ends

COLD, MIDDLE, HOT, UNKNOWN, ALL = "cold", "middle", "hot", "unknown", "all"
SKIPPED = "already_held"
PICKS, FEWEST = 5, 3  # look-alikes of one purchase, and how many must have a known result
COLUMNS = ("code", "tier", "risk", "year", "month", "t0", "entry", "exit", "fate", "gain", "ahead", "points", "room", "zero", "free")


def last_signal(days: pd.DatetimeIndex) -> int:
    """The latest week end that has `HOLD` whole weeks and a session after it."""
    ends = np.flatnonzero(week_ends(days))
    return int(ends[-1 - HOLD])


def liquid_rows(stocks: Mapping[str, Stock], speed: Speed, last: int) -> pd.DataFrame:
    """Every stock at the close of every bar where enough of it trades: what step 1 ranks and the look-alikes come from."""
    parts = []
    for code, stock in sorted(stocks.items()):
        bars = stock.bars[speed.name]
        use = bars.liquid & (bars.day <= last)
        parts.append(
            pd.DataFrame({name: getattr(bars, name)[use] for name in ("day", "trend", "event", "close", "low", "noise", "turnover")}).assign(code=code)
        )
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def add_thirds(rows: pd.DataFrame, use_turnover: bool) -> pd.DataFrame:
    """`tier` by traded over market value among the liquid stocks of that day; `all` when the shares issued cannot be had."""
    if not use_turnover:
        return rows.assign(tier=ALL)
    ordered = rows.sort_values(["day", "turnover", "code"], kind="stable")
    known = ordered["turnover"].notna()
    place = ordered.groupby("day").cumcount()  # unknown ones sort last
    size = known.groupby(ordered["day"]).transform("sum")
    tier = np.select([~known, place * 3 < size, place * 3 >= 2 * size], [UNKNOWN, COLD, HOT], MIDDLE)
    return cast(pd.DataFrame, ordered.assign(tier=tier).sort_index())


def bought(rows: pd.DataFrame, stocks: Mapping[str, Stock], fund: Prices, days: pd.DatetimeIndex, tiers: Sequence[str], speed: Speed = WEEKLY) -> pd.DataFrame:
    """The signals of `tiers` in order of time; one while the stock is held, or its purchase is still waited for, is passed over."""
    signals = cast(pd.DataFrame, rows.loc[rows["event"] & rows["tier"].isin(tiers)]).sort_values(["day", "code"])
    free: dict[str, int] = {}
    years, months = market.years(days), np.asarray(pd.Series(days).dt.month, dtype=np.int64)
    told = []
    for code, day, low, close, tier in zip(*(signals[name] for name in ("code", "day", "low", "close", "tier")), strict=True):
        if int(day) < free.get(code, 0):
            found: dict[str, Any] = {"t0": int(day), "fate": SKIPPED}
        else:
            found = play(stocks[code], fund, int(day), float(low), speed)
            free[code] = found["free"]
        told.append({
            "code": code,
            "tier": tier,
            "risk": 1 - float(low) / float(close),
            "year": int(years[day]),
            "month": int(years[day] * 100 + months[day]),
            **found,
        })
    return pd.DataFrame(told, columns=pd.Index(COLUMNS))


def look_alikes(main: pd.DataFrame, rows: pd.DataFrame, stocks: Mapping[str, Stock], fund: Prices, tiers: Sequence[str]) -> pd.Series:
    """For each purchase of `main` with a result: the mean `ahead` of the five stocks of that week closest in wiggle over price.

    They pass steps 1 and 2 and have no signal that week. Each gets its stop the same share below its own close and then
    its own way out. NaN when fewer than three have a known result.
    """
    pool = {day: part for day, part in rows.loc[rows["trend"] & ~rows["event"] & rows["tier"].isin(tiers)].groupby("day")}
    wiggle = rows.set_index(["day", "code"])["noise"]
    out = pd.Series(np.nan, index=main.index)
    for row in main.loc[main["ahead"].notna()].itertuples():
        near = pool.get(row.t0)
        if near is None:
            continue
        far = (near["noise"] - wiggle.loc[(row.t0, row.code)]).abs()
        picked = near.assign(far=far).sort_values(["far", "code"]).head(PICKS)
        known = [
            made for code, close in zip(picked["code"], picked["close"], strict=True)
            if np.isfinite(made := play(stocks[code], fund, cast(int, row.t0), close * (1 - cast(float, row.risk)))["ahead"])
        ]  # fmt: skip
        if len(known) >= FEWEST:
            out[row.Index] = float(np.mean(known))
    return out


def held_a_year(main: pd.DataFrame, rows: pd.DataFrame, stocks: Mapping[str, Stock], fund: Prices, days: pd.DatetimeIndex) -> pd.Series:
    """The same purchases without a stop, sold after the close `HOLD` weeks later: their `ahead`."""
    ends = np.flatnonzero(week_ends(days))
    low = rows.set_index(["day", "code"])["low"]
    out = pd.Series(np.nan, index=main.index)
    for row in main.loc[main["ahead"].notna()].itertuples():
        until = int(ends[np.searchsorted(ends, cast(int, row.t0)) + HOLD])
        out[row.Index] = play(stocks[cast(str, row.code)], fund, cast(int, row.t0), float(low.loc[(row.t0, row.code)]), sell_after=until)["ahead"]
    return out


def everything(stocks: Mapping[str, Stock], fund: Prices, days: pd.DatetimeIndex, use_turnover: bool) -> dict[str, Any]:
    """The tables the summary needs: `main` with its two comparisons, the thirds, the daily version, and what was not bought."""
    tiers = (MIDDLE, HOT) if use_turnover else (ALL,)
    last = last_signal(days)
    weekly = add_thirds(liquid_rows(stocks, WEEKLY, last), use_turnover)
    main = bought(weekly, stocks, fund, days, tiers)
    main = main.assign(beside=look_alikes(main, weekly, stocks, fund, tiers), held=held_a_year(main, weekly, stocks, fund, days))
    daily = add_thirds(liquid_rows(stocks, DAILY, last), use_turnover)
    unknown = weekly.loc[weekly["tier"].eq(UNKNOWN)]
    return {
        "main": main,
        "thirds": pd.concat([bought(weekly, stocks, fund, days, (tier,)) for tier in (COLD, MIDDLE, HOT)], ignore_index=True) if use_turnover else None,
        "daily": bought(daily, stocks, fund, days, tiers, DAILY),
        "liquid_stock_weeks": len(weekly),
        "without_share_count": {"stock_weeks": len(unknown), "signals": int(unknown["event"].sum())},
    }
