"""How much a stock trades for its size: traded value, market value from the shares issued, and the thirds of a day.

Moved here unchanged from the small-loss study (`small-loss-big-win.v1`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from sqlite3 import Connection
from typing import NamedTuple, cast

import numpy as np
import pandas as pd

from research_core.kit import market
from research_core.kit.market import Floats

COLD, MIDDLE, HOT, UNKNOWN, ALL = "cold", "middle", "hot", "unknown", "all"
MARKETS = ("TWSE", "TPEx")


class Activity(NamedTuple):
    """`before`: thousand TWD a day, average of the 20 sessions before. `rate`: that over market value; NaN where the shares are unknown.

    `shares`: lots traded, in shares of the last day, so a split is not a busy week. A session without a quote traded nothing (0); a quote
    without a known volume or factor is NaN and leaves every sum that holds it unknown.
    """

    before: Floats
    rate: Floats
    shares: Floats


def activity(reference: pd.DataFrame, factor: Floats, issued: Mapping[int, int], days: pd.DatetimeIndex) -> Activity:
    """`factor`: the split and capital-reduction factor of each session. `issued`: year -> shares issued on its last session."""
    lots, raw = (reference[name].to_numpy(dtype=np.float64, na_value=np.nan) for name in ("VolumeLots", "RawClose"))
    value = pd.Series(np.where(np.isfinite(raw) & (raw > 0) & (lots >= 0), raw * lots, np.nan))
    before = cast(pd.Series, value.rolling(20).mean()).shift(1).to_numpy(dtype=np.float64)
    with np.errstate(invalid="ignore"):
        rate = before * 1000 / market_value(raw, factor, issued, days)
        shares = np.where(np.isfinite(raw), np.where(lots >= 0, lots / factor, np.nan), 0.0)
    return Activity(before, rate, shares)


def market_value(raw: Floats, factor: Floats, issued: Mapping[int, int], days: pd.DatetimeIndex) -> Floats:
    """TWD: the close times the shares of the last finished year's end, restated for splits and reductions since then."""
    years = market.years(days)
    out = np.full(len(days), np.nan)
    for year, count in issued.items():
        known = np.flatnonzero(years == year)
        if len(known):
            now = years == year + 1
            out[now] = raw[now] * count * factor[now] / factor[known[-1]]
    return out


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


def read_issued(connection: Connection, needed: Iterable[int]) -> tuple[dict[str, dict[int, int]], list[str]]:
    """From the producer's `issued_shares`: code -> year -> shares of the year's end, and the market-years of `needed` that are not there."""
    table = pd.read_sql_query("SELECT market, code, date, shares FROM issued_shares", connection)
    table = table.assign(year=table["date"].str[:4].astype(int))
    if table.duplicated(["code", "year"]).any():
        raise ValueError("a stock has two share counts for one year end")
    have = set(zip(table["market"], table["year"], strict=True))
    found: dict[str, dict[int, int]] = {}
    for code, year, count in zip(table["code"], table["year"], table["shares"], strict=True):
        found.setdefault(str(code), {})[int(year)] = int(count)
    return found, [f"{name} {year}" for year in needed for name in MARKETS if (name, year) not in have]
