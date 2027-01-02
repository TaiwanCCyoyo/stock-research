"""Had the institutions been buying a stock on the 60 sessions before a day? The producer's daily reports, on the study's calendar.

`read` puts the reports, the official quotes and the known changes of the share count on grids of stock by session;
`judge` gives every alignment one of five states. A stock the report does not list did nothing that day (zero) only when
the whole report is there, the stock was quoted in that market, and the version of the report passed `months.compare`;
in every other case the state is unknown, never "not buying". No price is read: shares traded are the official raw ones.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from sqlite3 import Connection
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.institutional_flow_v1 import assert_institutional_idle
from research_core.kit import market
from research_core.kit.market import Bools, Floats
from research_core.live_producer import ProducerChangedError, readonly_sqlite, stat_identity
from research_core.study_steps_v1 import StudyStop
from StockProject.engine.data_loader import SHARE_COUNT_EVENTS

WINDOW, BUY_DAYS, SHARE = 60, 36, 0.05  # sessions before t0; of them bought on balance; bought on balance over shares traded
MARKETS = ("TWSE", "TPEx")  # 1 and 2 on the grids; 0 is none, 3 both
START = {"TWSE": "2012-05-02", "TPEx": "2014-12-01"}  # the first report of each market
VERSIONS = {"TWSE": ("twse-12-a", "twse-16-b", "twse-19-c"), "TPEx": ("tpex-16-old", "tpex-24-current")}
NETS = {"all": "three_institutions_net", "foreign": "foreign_total_net", "trust": "trust_net"}
OUTSIDE, UNVERIFIED, UNKNOWN, NOT_BUYING, BUYING = "outside", "unverified", "unknown", "not_buying", "buying"
STATES = (OUTSIDE, UNVERIFIED, UNKNOWN, NOT_BUYING, BUYING)
WHY = (
    "no quote in one market on every day",
    "no whole report on a day",
    "a row from the other market",
    "the share count changed",
    "no volume",
    "an empty total",
)
CHUNK = 500_000

Marks = NDArray[np.int8]


@dataclass(frozen=True, eq=False)
class Reports:
    """Per market and session: is the whole report there, and which version is it (by its place in `VERSIONS`, -1 none)?"""

    days: pd.DatetimeIndex
    whole: Mapping[str, Bools]
    version: Mapping[str, Marks]

    def era(self, name: str) -> Marks:
        """The version in force on each session: a session without a whole report belongs to the version before it."""
        known = pd.Series(self.version[name]).where(lambda values: values >= 0)
        return known.ffill().bfill().fillna(-1).to_numpy(dtype=np.int8)

    def missing(self, name: str) -> list[str]:
        """Sessions since the market's first report without a whole one."""
        return [str(day)[:10] for day in self.days[~self.whole[name] & (self.days >= pd.Timestamp(START[name]))]]


@dataclass(frozen=True, eq=False)
class Flows:
    """Stock by session. `quoted` and `listed`: the market of the official quote and of the report's row. `changed`: the share count did."""

    codes: tuple[str, ...]
    quoted: Marks
    volume: Floats
    listed: Marks
    nets: Mapping[str, Floats]
    changed: Bools


# --- who was buying ---------------------------------------------------------------------------------------------------


def judge(flows: Flows, reports: Reports, code: Sequence[str], day: NDArray[np.int64], passed: Collection[str]) -> pd.DataFrame:
    """One row per alignment (`code`, `day` of t0 on the calendar). `passed`: versions of the report where a missing row is zero.

    `state` by all three institutions; `foreign` and `trust` the same rule on one of them, 1, 0, or -1 when it is not known.
    `why`: the first reason of an unknown state. `filled`: days of the window taken as zero.
    """
    row = pd.Index(flows.codes).get_indexer(pd.Index(list(code)))
    if (row < 0).any():
        raise StudyStop("an alignment of a stock outside the universe")
    window = np.clip(day[:, None] + np.arange(-WINDOW, 0), 0, None)
    here = row[:, None]
    now = flows.quoted[row, day]
    first = np.array([int((reports.days < pd.Timestamp(START[name])).sum()) for name in MARKETS])
    own = np.isin(now, (1, 2))
    place = np.where(own, now, 1) - 1
    outside = day - WINDOW < np.where(own, first[place], first.min())
    allowed = np.stack([np.isin(reports.era(name), [k for k, one in enumerate(VERSIONS[name]) if one in passed]) for name in MARKETS])
    unverified = own & ~allowed[place[:, None], window].all(axis=1)
    whole = np.stack([reports.whole[name] for name in MARKETS])
    quoted, listed, volume = flows.quoted[here, window], flows.listed[here, window], flows.volume[here, window]
    fails = [
        ~own | (quoted != now[:, None]).any(axis=1),
        ~whole[place[:, None], window].all(axis=1),
        ((listed != 0) & (listed != now[:, None])).any(axis=1),
        flows.changed[here, window[:, 1:]].any(axis=1),
        ~np.isfinite(volume).all(axis=1) | ~(volume.sum(axis=1) > 0),
    ]
    known, answers = ~np.any(fails, axis=0), {}
    for name, grid in flows.nets.items():
        net = np.where(listed == 0, 0.0, grid[here, window])
        full = np.isfinite(net).all(axis=1)
        buying = ((net > 0).sum(axis=1) >= BUY_DAYS) & (net.sum(axis=1) >= SHARE * volume.sum(axis=1))
        answers[name] = np.where(known & full, buying, -1).astype(np.int8)
        if name == "all":
            fails.append(~full)
    main = answers["all"]
    state = np.select([outside, unverified, main < 0, main == 1], [OUTSIDE, UNVERIFIED, UNKNOWN, BUYING], NOT_BUYING)
    inside = np.isin(state, (UNKNOWN, NOT_BUYING, BUYING))
    return pd.DataFrame({
        "code": list(code),
        "day": day,
        "market": np.where(own, np.array(MARKETS, dtype=object)[place], ""),
        "state": state,
        "why": np.where(state == UNKNOWN, np.select(fails, WHY, ""), ""),
        "foreign": np.where(inside, answers["foreign"], -1),
        "trust": np.where(inside, answers["trust"], -1),
        "filled": (listed == 0).sum(axis=1),
    })


# --- reading ----------------------------------------------------------------------------------------------------------


def read_reports(connection: Connection, days: pd.DatetimeIndex) -> Reports:
    """A report is whole when its checkpoint says `ok`, counts the rows that are there, and all rows are of one known version."""
    last = str(days[-1])[:10]
    log = pd.read_sql_query("SELECT market, date, status, row_count, schema_signature FROM institutional_fetch_log WHERE date <= ?", connection, params=[last])
    rows = pd.read_sql_query(
        "SELECT market, date, COUNT(*) AS n, MIN(schema_signature) AS low, MAX(schema_signature) AS high FROM institutional_daily "
        "WHERE date <= ? GROUP BY market, date",
        connection,
        params=[last],
    )
    if strange := sorted({*rows["low"], *rows["high"]} - {name for names in VERSIONS.values() for name in names}):
        raise StudyStop(f"versions of the report this study was not registered for: {strange}")
    both = log.merge(rows, on=["market", "date"], validate="one_to_one")
    fine = both["status"].eq("ok") & both["row_count"].eq(both["n"]) & both["low"].eq(both["high"]) & both["low"].eq(both["schema_signature"])
    both = both.loc[fine]
    whole, version = {}, {}
    for name in MARKETS:
        place = days.get_indexer(pd.DatetimeIndex(pd.to_datetime(both.loc[both["market"].eq(name), "date"])))
        kind = both.loc[both["market"].eq(name), "low"].map({one: k for k, one in enumerate(VERSIONS[name])})
        if kind.isna().any():
            raise StudyStop(f"{name} has a report in the other market's version")
        known = np.full(len(days), -1, dtype=np.int8)
        known[place[place >= 0]] = kind.to_numpy(dtype=np.int8)[place >= 0]
        whole[name], version[name] = known >= 0, known
    return Reports(days, whole, version)


def read_flows(institutional: Connection, official: Connection, actions: Connection, codes: Sequence[str], days: pd.DatetimeIndex) -> Flows:
    """Everything `judge` needs of `codes`, in pieces, so that the large tables never sit in memory."""
    if any(len(code) != 4 for code in codes):
        raise StudyStop("the queries below leave out every code that is not four characters, and a stock of the universe is one")
    size = (len(codes), len(days))
    index, span = pd.Index(list(codes)), [START["TWSE"], str(days[-1])[:10]]
    quoted, listed = np.zeros(size, dtype=np.int8), np.zeros(size, dtype=np.int8)
    volume, changed = np.full(size, np.nan), np.zeros(size, dtype=np.bool_)
    nets = {name: np.full(size, np.nan) for name in NETS}
    for part, row, day, mark in _pieces(
        institutional, f"SELECT market, date, code, {', '.join(NETS.values())} FROM institutional_daily WHERE date BETWEEN ? AND ?", span, index, days
    ):  # noqa: S608
        listed[row, day] = mark
        for name, column in NETS.items():
            nets[name][row, day] = _numbers(part, column)
    quotes = "SELECT market, date, code, volume FROM official_daily_price NOT INDEXED WHERE date BETWEEN ? AND ? AND LENGTH(code) = 4"
    for part, row, day, mark in _pieces(official, quotes, span, index, days):
        np.add.at(quoted, (row, day), mark)  # 1 and 2 together give 3: both markets, so neither
        volume[row, day] = _numbers(part, "volume")
    marks = ", ".join("?" * len(SHARE_COUNT_EVENTS))
    events = pd.read_sql_query(f"SELECT code, ex_date FROM corporate_actions WHERE event_type IN ({marks})", actions, params=sorted(SHARE_COUNT_EVENTS))  # noqa: S608
    row, day = index.get_indexer(pd.Index(events["code"].astype(str))), days.searchsorted(pd.DatetimeIndex(pd.to_datetime(events["ex_date"])))
    inside = (row >= 0) & (day < len(days))
    changed[row[inside], day[inside]] = True
    return Flows(tuple(codes), quoted, volume, listed, nets, changed)


def _pieces(connection: Connection, query: str, span: Sequence[str], index: pd.Index, days: pd.DatetimeIndex) -> Any:
    """The rows of the wanted stocks and sessions, with their places on the grid and the number of their market."""
    for part in pd.read_sql_query(query, connection, params=list(span), chunksize=CHUNK):
        row, day = index.get_indexer(pd.Index(part["code"])), days.get_indexer(pd.DatetimeIndex(pd.to_datetime(part["date"])))
        mark = (pd.Index(MARKETS).get_indexer(pd.Index(part["market"])) + 1).astype(np.int8)
        keep = (row >= 0) & (day >= 0) & (mark > 0)
        yield cast(pd.DataFrame, part.loc[keep]), row[keep], day[keep], mark[keep]


def _numbers(part: pd.DataFrame, column: str) -> Floats:
    """An empty cell is NaN, also in a piece where the whole column is empty."""
    return np.asarray(part[column].astype("float64"), dtype=np.float64)


def read_only(paths: Sequence[Path], read: Callable[..., Any], *, idle: Callable[[], None] = assert_institutional_idle) -> Any:
    """`read(*connections)` on the producer's files, refused while a writer may run and when one of them changed meanwhile."""
    idle()
    files = [path.with_name(path.name + end) for path in paths for end in ("", "-wal")]

    def seen() -> list[tuple[int, int] | None]:  # reading may itself create an empty -wal: that is no change
        return [stat_identity(path) if path.exists() and path.stat().st_size else None for path in files]

    before, connections = seen(), [readonly_sqlite(path) for path in paths]
    try:
        found = read(*connections)
    finally:
        for connection in connections:
            connection.close()
    if seen() != before:
        raise ProducerChangedError("the producer's files changed while they were read; wait for the writer and run the step again")
    idle()
    return found


def days_of(dates: Iterable[Any]) -> NDArray[np.int64]:
    """The place of each date on the calendar."""
    place = market.calendar().get_indexer(pd.DatetimeIndex(list(dates)))
    if (place < 0).any():
        raise StudyStop("an alignment on a day that is no session")
    return np.asarray(place, dtype=np.int64)
