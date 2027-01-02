"""The institutional study on invented reports: who was buying, when a missing row is zero, the agreed words, and the runner from start to end."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import math
import sqlite3
import subprocess
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import institutional_flow_v1
from research_core import study_steps_v1 as steps
from research_core.kit import alignments, compare, market
from research_core.studies.institutional_buying import flows, months, summary
from research_core.studies.institutional_buying.summary import STUDY

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "tasks/20261228-institutional-flow-condition/run.py"
DAYS = market.calendar()
T0 = list(DAYS).index(pd.Timestamp("2016-06-01"))
KEEPS = 0.999 / 1.001

# --- was it being bought? ---------------------------------------------------------------------------------------------


def one_stock(bought_days: int = 36, each: float = 50.0, traded: float = 600.0) -> tuple[flows.Flows, flows.Reports]:
    """A listed stock quoted every day; on the last `bought_days` of the 60 before T0 all three bought `each` shares, on the others nothing."""
    size = (1, len(DAYS))
    net = np.zeros(size)
    net[0, T0 - bought_days : T0] = each
    grid = flows.Flows(
        ("1101",),
        np.ones(size, dtype=np.int8),
        np.full(size, traded),
        np.ones(size, dtype=np.int8),
        {name: net.copy() for name in flows.NETS},
        np.zeros(size, dtype=np.bool_),
    )
    version = {name: np.where(DAYS >= pd.Timestamp(flows.START[name]), 1, -1).astype(np.int8) for name in flows.MARKETS}
    return grid, flows.Reports(DAYS, {name: known >= 0 for name, known in version.items()}, version)


def state(grid: flows.Flows, reports: flows.Reports, day: int = T0, passed: tuple[str, ...] = ("twse-16-b", "tpex-24-current")) -> pd.Series:
    return flows.judge(grid, reports, ["1101"], np.array([day]), passed).iloc[0]


def test_thirty_six_days_and_five_percent_are_enough_and_less_is_not() -> None:
    assert state(*one_stock())["state"] == "buying"  # 36 x 50 is exactly 5% of 60 x 600
    assert state(*one_stock(bought_days=35, each=1000.0))["state"] == "not_buying"
    assert state(*one_stock(each=49.9))["state"] == "not_buying"
    assert tuple(state(*one_stock())[["foreign", "trust", "filled"]]) == (1, 1, 0)


def test_the_day_itself_and_later_days_are_never_read() -> None:
    grid, reports = one_stock()
    for values in (*grid.nets.values(), grid.volume):
        values[0, T0:] = -1e9
    grid.changed[0, T0:] = True
    reports.whole["TWSE"][T0:] = False
    assert state(grid, reports)["state"] == "buying"
    grid.nets["all"][0, : T0 - 60] = 1e9  # nor anything before the window
    assert state(grid, reports)["state"] == "buying"


def test_a_missing_row_is_zero_only_when_everything_says_so() -> None:
    grid, reports = one_stock(bought_days=36)
    gone = (0, slice(T0 - 60, T0 - 36))  # the 24 days nothing was bought
    grid.listed[gone] = 0
    for values in grid.nets.values():
        values[gone] = np.nan
    found = state(grid, reports)
    assert (found["state"], found["filled"]) == ("buying", 24)
    assert state(grid, reports, passed=("tpex-24-current",))["state"] == "unverified"
    grid.listed[0, T0 - 1] = 0  # one of the buying days is gone: taken as zero, so 35 are left
    assert state(grid, reports)["state"] == "not_buying"


@pytest.mark.parametrize(
    ("what", "why"),
    [
        ("no quote", "no quote in one market on every day"),
        ("moved", "no quote in one market on every day"),
        ("both markets", "no quote in one market on every day"),
        ("not quoted on the day", "no quote in one market on every day"),
        ("report", "no whole report on a day"),
        ("other market's row", "a row from the other market"),
        ("split", "the share count changed"),
        ("volume", "no volume"),
        ("empty total", "an empty total"),
    ],
)
def test_one_bad_day_in_the_window_is_unknown_never_not_buying(what: str, why: str) -> None:
    grid, reports = one_stock()
    bad = T0 - 59
    if what in ("no quote", "moved", "both markets"):
        grid.quoted[0, bad] = {"no quote": 0, "moved": 2, "both markets": 3}[what]
    elif what == "not quoted on the day":
        grid.quoted[0, T0] = 0
    elif what == "report":
        reports.whole["TWSE"][bad], reports.version["TWSE"][bad] = False, -1
    elif what == "other market's row":
        grid.listed[0, bad] = 2
    elif what == "split":
        grid.changed[0, bad] = True
    elif what == "volume":
        grid.volume[0, bad] = np.nan
    else:
        grid.nets["all"][0, bad] = np.nan
    found = state(grid, reports)
    assert (found["state"], found["why"]) == ("unknown", why)
    assert found["foreign"] == found["trust"] == (1 if what == "empty total" else -1)


def test_a_split_on_the_first_day_of_the_window_changes_nothing_inside_it() -> None:
    grid, reports = one_stock()
    grid.changed[0, T0 - 60] = True
    assert state(grid, reports)["state"] == "buying"


def test_before_the_first_report_is_outside_not_unknown() -> None:
    grid, reports = one_stock()
    first = list(DAYS).index(pd.Timestamp("2012-05-02"))
    assert state(grid, reports, first + 59)["state"] == state(grid, reports, 10)["state"] == "outside"
    assert state(grid, reports, first + 60)["state"] == "not_buying"
    grid.quoted[:] = 2  # the same stock over the counter: its reports start in December 2014
    grid.listed[:] = 2
    assert state(grid, reports, first + 60)["state"] == "outside"


# --- a small producer -------------------------------------------------------------------------------------------------

LISTED, COUNTER = ("1101", "1102", "1103"), ("5201", "5202")
EVERY_DAY = {"TWSE": "2330", "TPEx": "6488"}  # in every report, so that every report has a row; not a stock of the study
ERAS = {
    "TWSE": (("2012-05-02", "twse-12-a"), ("2014-12-01", "twse-16-b"), ("2017-12-18", "twse-19-c")),
    "TPEx": (("2014-12-01", "tpex-16-old"), ("2019-01-02", "tpex-24-current")),
}
PARTS = ("foreign_excl_dealer", "foreign_dealer", "trust", "dealer_self", "dealer_hedge")
SUMS = {"foreign_total": PARTS[:2], "dealer_total": PARTS[3:]}
SHARES = [f"{part}_{side}" for part in (*PARTS, *SUMS) for side in ("buy", "sell", "net")]
THREE = "three_institutions_net"


def listed(who: str, part: str, tail: str = "") -> list[tuple[str, str]]:
    """Three columns as the listed market names them, and the stored column behind each."""
    return [(f"{who}{what}股數{tail}", f"{part}_{side}") for what, side in (("買進", "buy"), ("賣出", "sell"), ("買賣超", "net"))]


def older_counter(who: str, part: str) -> list[tuple[str, str]]:
    return [(f"{who}{what}股數", f"{part}_{side}") for what, side in (("買", "buy"), ("賣", "sell"), ("淨買", "net"))]


TWO_DEALERS = [*listed("自營商", "dealer_self", "(自行買賣)"), *listed("自營商", "dealer_hedge", "(避險)")]
COLUMNS: dict[str, list[tuple[str, str]]] = {
    "twse-12-a": [*listed("外資", "foreign_total"), *listed("投信", "trust"), *listed("自營商", "dealer_total")],
    "twse-16-b": [*listed("外資", "foreign_total"), *listed("投信", "trust"), ("自營商買賣超股數", "dealer_total_net"), *TWO_DEALERS],
    "twse-19-c": [
        *listed("外陸資", "foreign_excl_dealer", "(不含外資自營商)"),
        *listed("外資自營商", "foreign_dealer"),
        *listed("投信", "trust"),
        ("自營商買賣超股數", "dealer_total_net"),
        *TWO_DEALERS,
    ],
    "tpex-16-old": [
        *older_counter("外資及陸資", "foreign_total"),
        *[("投信買進股數", "trust_buy"), ("投信賣股數", "trust_sell"), ("投信淨買股數", "trust_net"), ("自營淨買股數", "dealer_total_net")],
        *older_counter("自營商(自行買賣)", "dealer_self"),
        *older_counter("自營商(避險)", "dealer_hedge"),
    ],
    "tpex-24-current": [
        pair
        for part in ("foreign_excl_dealer", "foreign_dealer", "foreign_total", "trust", "dealer_self", "dealer_hedge", "dealer_total")
        for pair in listed("", part)
    ],
}


def amounts(rng: np.random.Generator, n: int, lean: int) -> pd.DataFrame:
    """What each group bought and sold; the parts add up as the exchanges say."""
    rows: dict[str, Any] = {}
    for part in PARTS:
        rows[f"{part}_buy"], rows[f"{part}_sell"] = rng.integers(201, 1000, n) + lean, rng.integers(1, 1000, n)
    for whole, parts in SUMS.items():
        for side in ("buy", "sell"):
            rows[f"{whole}_{side}"] = sum(rows[f"{part}_{side}"] for part in parts)
    for part in (*PARTS, *SUMS):
        rows[f"{part}_net"] = rows[f"{part}_buy"] - rows[f"{part}_sell"]
    return pd.DataFrame(rows).assign(**{THREE: rows["foreign_excl_dealer_net"] + rows["trust_net"] + rows["dealer_total_net"]})


def as_report(version: str, rows: pd.DataFrame) -> dict[str, Any]:
    """A payload in the exchange's own shape from rows with the stored columns."""
    first, last = ("證券代號", "證券名稱"), "三大法人買賣超股數"
    if version.startswith("tpex"):
        first, last = ("代號", "名稱"), "三大法人買賣超股數合計" if version == "tpex-24-current" else last
    fields = [*first, *(name for name, _ in COLUMNS[version]), last]
    data = [[row["code"], "名稱 ", *(f"{int(row[name]):,}" for name in (*(stored for _, stored in COLUMNS[version]), THREE))] for _, row in rows.iterrows()]
    return {"stat": "OK", "fields": fields, "data": data} if version.startswith("twse") else {"stat": "ok", "tables": [{}, {"fields": fields, "data": data}]}


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A producer folder and `months/`, the monthly reports of the true amounts. A stock is missing from a report on the days it did nothing."""
    root = tmp_path_factory.mktemp("producer")
    parts, quotes = [], []
    for k, code in enumerate((*LISTED, *COUNTER, *EVERY_DAY.values())):
        name = "TWSE" if code in (*LISTED, EVERY_DAY["TWSE"]) else "TPEx"
        days = DAYS[DAYS >= pd.Timestamp(flows.START[name])]
        rng = np.random.default_rng(k)
        frame = amounts(rng, len(days), lean=100 if k % 2 else -200).assign(market=name, code=code, date=days.strftime("%Y-%m-%d"))
        for start, version in ERAS[name]:
            frame.loc[frame["date"] >= start, "schema_signature"] = version
        parts.append(frame if code in EVERY_DAY.values() else frame.loc[rng.random(len(days)) > 0.1])
        quotes.append(pd.DataFrame({"market": name, "code": code, "date": DAYS.strftime("%Y-%m-%d"), "volume": 20_000, "close_missing": 0}))
    rows = pd.concat(parts, ignore_index=True)
    log = rows.groupby(["market", "date"]).agg(row_count=("code", "size"), schema_signature=("schema_signature", "first")).reset_index()
    with sqlite3.connect(root / "institutional.sqlite") as connection:
        rows.to_sql("institutional_daily", connection, index=False)
        log.assign(status="ok", raw_path="raw/" + log["market"] + "_" + log["date"] + ".json").to_sql("institutional_fetch_log", connection, index=False)
    with sqlite3.connect(root / "official_daily.sqlite") as connection:
        pd.concat([*quotes, quotes[0].assign(code="0050")]).to_sql("official_daily_price", connection, index=False)
    with sqlite3.connect(root / "corporate_actions.sqlite") as connection:
        kinds = ["CASH_DIVIDEND", "CAPITAL_REDUCTION", "ETF_SPLIT"]
        events = {"code": ["1103", "1103", "9999"], "ex_date": ["2016-05-02", "2016-05-10", "2016-05-02"], "event_type": kinds}
        pd.DataFrame(events).to_sql("corporate_actions", connection, index=False)
    (root / "months").mkdir()
    (root / "raw").mkdir()
    with sqlite3.connect(root / "institutional.sqlite") as connection:
        reports = flows.read_reports(connection, DAYS)
    for version, month in months.chosen(reports).items():
        assert month is not None
        whole = rows.loc[rows["schema_signature"].eq(version) & rows["date"].str.startswith(f"{month:%Y-%m}")]
        summed = whole.groupby("code")[[*SHARES, THREE]].sum().reset_index()
        (root / "months" / months.file_name(version, month)).write_text(json.dumps(as_report(version, summed), ensure_ascii=False), encoding="utf-8")
        for day, part in whole.groupby("date"):
            (root / "raw" / f"{part['market'].iloc[0]}_{day}.json").write_text(json.dumps(as_report(version, part)), encoding="utf-8")
    return root


def read(root: Path) -> tuple[flows.Flows, flows.Reports]:
    def both(institutional: Any, official: Any, actions: Any) -> tuple[flows.Flows, flows.Reports]:
        return flows.read_flows(institutional, official, actions, (*LISTED, *COUNTER), DAYS), flows.read_reports(institutional, DAYS)

    return flows.read_only([root / name for name in ("institutional.sqlite", "official_daily.sqlite", "corporate_actions.sqlite")], both, idle=lambda: None)


def checked(root: Path, version: str, change: Any = None, folder: Path | None = None) -> dict[str, Any]:
    """`months.compare` on the saved month of `version`, after `change(payload)`."""
    grid, reports = read(root)
    month = months.chosen(reports)[version]
    assert month is not None and folder is not None
    payload = json.loads((root / "months" / months.file_name(version, month)).read_text(encoding="utf-8"))
    if change is not None:
        change(payload if version.startswith("twse") else payload["tables"][1])
    (folder / months.file_name(version, month)).write_text(json.dumps(payload), encoding="utf-8")
    with sqlite3.connect(root / "institutional.sqlite") as connection:
        return months.compare(version, month, folder, connection, grid, reports, root)


def test_the_producer_lands_on_the_grid_as_it_was_written(made: Path) -> None:
    grid, reports = read(made)
    assert [str(one)[:10] if one is not None else None for one in months.chosen(reports).values()] == [
        "2012-06-01", "2015-01-01", "2018-02-01", "2015-01-01", "2019-02-01",
    ]  # fmt: skip
    assert reports.missing("TWSE") == reports.missing("TPEx") == [] and grid.quoted[0, T0] == 1 and grid.quoted[3, T0] == 2
    changed = np.argwhere(grid.changed)
    assert [(grid.codes[row], str(DAYS[day])[:10]) for row, day in changed] == [("1103", "2016-05-10")]  # a cash dividend changes no share count
    with sqlite3.connect(made / "institutional.sqlite") as connection:
        kept = connection.execute("SELECT date, three_institutions_net FROM institutional_daily WHERE code = '5201'").fetchall()
    places = DAYS.get_indexer(pd.DatetimeIndex([day for day, _ in kept]))
    assert (grid.nets["all"][3, places] == [net for _, net in kept]).all() and (grid.listed[3] == 2).sum() == len(kept)


def test_a_report_is_whole_only_when_its_checkpoint_and_rows_agree(made: Path, tmp_path: Path) -> None:
    with sqlite3.connect(tmp_path / "copy.sqlite") as copy, sqlite3.connect(made / "institutional.sqlite") as source:
        source.backup(copy)
        copy.execute("UPDATE institutional_fetch_log SET status = 'partial' WHERE date = '2013-03-01'")
        copy.execute("UPDATE institutional_fetch_log SET row_count = row_count + 1 WHERE date = '2013-03-04'")
        copy.execute("DELETE FROM institutional_fetch_log WHERE date = '2013-03-05'")
        copy.execute("UPDATE institutional_daily SET schema_signature = 'twse-16-b' WHERE date = '2013-03-06' AND code = '1101'")
        reports = flows.read_reports(copy, DAYS)
        lost = ["2013-03-01", "2013-03-04", "2013-03-05", "2013-03-06"]
        assert reports.missing("TWSE") == lost and (reports.era("TWSE")[DAYS.get_indexer(pd.DatetimeIndex(lost))] == 0).all()
        copy.execute("UPDATE institutional_fetch_log SET status = 'partial' WHERE date = '2012-06-04'")
        assert str(months.chosen(flows.read_reports(copy, DAYS))["twse-12-a"])[:7] == "2012-07"  # June is no longer whole
        copy.execute("UPDATE institutional_daily SET schema_signature = 'twse-20-d' WHERE date = '2020-03-06'")
        with pytest.raises(steps.StudyStop, match="twse-20-d"):
            flows.read_reports(copy, DAYS)


def plainly(root: Path, code: str, day: int, passed: tuple[str, ...]) -> str:
    """The same question in the slow way, straight from the draft: one stock, one day, sixty look-ups."""
    name, window = "TWSE" if code in LISTED else "TPEx", [str(one)[:10] for one in DAYS[max(day - 60, 0) : day]]
    if day < 60 or window[0] < flows.START[name]:
        return "outside"
    with sqlite3.connect(root / "institutional.sqlite") as connection:
        ask = "SELECT date, three_institutions_net FROM institutional_daily WHERE code = ? AND date BETWEEN ? AND ?"
        net = dict(connection.execute(ask, (code, window[0], window[-1])).fetchall())
    if any(max((start, version) for start, version in ERAS[name] if start <= one)[1] not in passed for one in window):
        return "unverified"
    if code == "1103" and window[0] < "2016-05-10" <= window[-1]:
        return "unknown"
    bought = [net.get(one, 0) for one in window]
    return "buying" if sum(one > 0 for one in bought) >= 36 and sum(bought) >= 0.05 * 60 * 20_000 else "not_buying"


def test_a_slow_second_program_gives_every_alignment_the_same_state(made: Path) -> None:
    grid, reports = read(made)
    passed = ("twse-12-a", "twse-16-b", "tpex-16-old", "tpex-24-current")
    asked = [(code, day) for code in (*LISTED, *COUNTER) for day in (*range(40, 4100, 60), *range(T0 - 30, T0 + 60, 4))]
    found = flows.judge(grid, reports, [code for code, _ in asked], np.array([day for _, day in asked]), passed)
    assert found["state"].tolist() == [plainly(made, code, day, passed) for code, day in asked]
    assert set(found["state"]) == set(flows.STATES)


def test_with_every_row_there_it_is_the_earlier_definition(made: Path) -> None:
    """`INST` of `institutional-flow.v1`, whose program this study does not change."""
    with sqlite3.connect(made / "institutional.sqlite") as connection:
        rows = pd.read_sql_query("SELECT * FROM institutional_daily WHERE code = '2330'", connection).assign(source="s")
        official = sqlite3.connect(made / "official_daily.sqlite")
        none = sqlite3.connect(made / "corporate_actions.sqlite")
        grid, reports = flows.read_flows(connection, official, none, ["2330"], DAYS), flows.read_reports(connection, DAYS)
        official.close()
        none.close()
    grid = dataclasses.replace(grid, volume=np.full(grid.volume.shape, 16_000.0))
    theirs = institutional_flow_v1.institutional_daily(
        rows, DAYS, "2330", "TWSE", pd.Series(16_000.0, index=DAYS), {"TWSE": {"from": "2012-05-02", "to": "2026-10-12", "source": "s"}}
    )
    days = np.arange(60, len(DAYS))
    ours = flows.judge(grid, reports, ["2330"] * len(days), days, list(COLUMNS))
    assert [{"outside": -1, "not_buying": 0, "buying": 1}[one] for one in ours["state"]] == theirs["INST"].iloc[60:].tolist()
    inside = ours["state"].ne("outside").to_numpy()
    assert (ours.loc[inside, "trust"].to_numpy() == theirs["trust_net_state"].iloc[60:].to_numpy()[inside]).all()
    assert set(ours["state"]) == {"outside", "not_buying", "buying"}


@pytest.mark.parametrize("version", list(COLUMNS))
def test_every_version_of_the_report_is_read_and_equal_sums_pass(made: Path, tmp_path: Path, version: str) -> None:
    found = checked(made, version, folder=tmp_path)
    assert found["passed"] and found["share"] == 1 and found["stocks"] >= 1 and found["different"] == []
    example = found["examples"][0]
    assert example["missing_days"] and set(example["shares_traded_then"]) == {20_000} and example["in_the_raw_file_of_the_first_one"] is False
    assert example["daily"] == example["monthly"] and min(example["daily"].values()) > 0


def test_equal_net_amounts_alone_do_not_pass(made: Path, tmp_path: Path) -> None:
    def hide(table: Any) -> None:  # a day bought and a day sold were left out: the net is the same
        row = table["data"][0]
        row[2], row[3] = (f"{int(row[k].replace(',', '')) + 1000:,}" for k in (2, 3))

    found = checked(made, "twse-12-a", hide, tmp_path)
    assert not found["passed"] and found["share"] < 0.99 and [one["code"] for one in found["different"]] == ["1101"]


@pytest.mark.parametrize("amount", ["", " ", "-5", "--"])
def test_an_amount_that_is_not_written_is_no_zero(made: Path, tmp_path: Path, amount: str) -> None:
    """One of the two dealer columns says 0 in every daily row, so a blank read as zero would pass."""
    with sqlite3.connect(tmp_path / "institutional.sqlite") as copy, sqlite3.connect(made / "institutional.sqlite") as source:
        source.backup(copy)
        copy.execute("UPDATE institutional_daily SET dealer_hedge_buy = 0 WHERE code = '1101' AND date LIKE '2015-01%'")
        copy.commit()
        grid, reports = read(made)
        payload = json.loads((made / "months" / "twse-16-b_2015-01.json").read_text(encoding="utf-8"))
        place = payload["fields"].index("自營商買進股數(避險)")
        for written, passed in (("0", True), (amount, False)):
            payload["data"][0][place] = written
            (tmp_path / "twse-16-b_2015-01.json").write_text(json.dumps(payload), encoding="utf-8")
            found = months.compare("twse-16-b", months.chosen(reports)["twse-16-b"], tmp_path, copy, grid, reports, made)
            assert found["passed"] is passed
        assert [(one["code"], one["monthly"]["dealer_buy"]) for one in found["different"]] == [("1101", None)]


def test_what_cannot_be_checked_is_not_passed_and_what_is_not_understood_stops(made: Path, tmp_path: Path) -> None:
    def net_only(table: Any) -> None:
        keep = [k for k, name in enumerate(table["fields"]) if k < 2 or "買賣超" in name]
        table["fields"], table["data"] = [table["fields"][k] for k in keep], [[row[k] for k in keep] for row in table["data"]]

    assert checked(made, "twse-16-b", net_only, tmp_path) == {"month": "2015-01", "passed": False, "because": "only net amounts"}
    with pytest.raises(steps.StudyStop, match="cannot tell which columns hold"):
        checked(made, "twse-16-b", lambda table: table["fields"].__setitem__(5, "基金買進"), tmp_path)
    with pytest.raises(steps.StudyStop, match="has no rows"):
        checked(made, "twse-16-b", lambda table: table["data"].clear(), tmp_path)
    grid, reports = read(made)
    with sqlite3.connect(made / "institutional.sqlite") as connection, pytest.raises(steps.StudyStop, match="--unavailable twse-12-a"):
        months.compare("twse-12-a", months.chosen(reports)["twse-12-a"], tmp_path / "nowhere", connection, grid, reports, made)


def test_the_official_total_leaves_out_the_foreign_dealers(made: Path) -> None:
    _, reports = read(made)
    with sqlite3.connect(made / "institutional.sqlite") as connection:
        found = months.total_is(connection, reports)
    assert list(found) == list(COLUMNS) and list(found["twse-12-a"])[0] == "2012-05-02"
    assert all(day["adds_up_with"]["foreign_excl_dealer_net"] == 1 for day in found["twse-19-c"].values())


# --- the numbers and the words ----------------------------------------------------------------------------------------


def many(picked: float, others: float, noise: float = 0.02, per_month: int = 6, years: int = 10, seed: int = 0, liquid: int = 2) -> pd.DataFrame:
    """Every month of `years`: purchases bought by the institutions and others, in both size classes, with these average gaps to 0050 in points."""
    rng, rows = np.random.default_rng(seed), []
    for name, mean in (("buying", picked), ("not_buying", others)):
        when = [(2013 + k // 12, 1 + k % 12) for k in range(12 * years) for _ in range(per_month)]
        error = rng.normal(0, noise, len(when))
        gap = mean + 100 * (error - error.mean())
        rows += [
            {"code": str(1101 + k % 80), "year": y, "month": 100 * y + m, "state": name, "net": gap[k], "gap": gap[k], "gap_fund_costs": gap[k] + 0.4,
             "liquid": k % liquid == 0, "foreign": int(name == "buying"), "trust": 0}
            for k, (y, m) in enumerate(when)
        ]  # fmt: skip
    return pd.DataFrame(rows).assign(fate="compared", market="TWSE", why="", filled=3, holding=18)


def test_the_three_answers_in_the_agreed_words() -> None:
    good = summary.summarize(many(2.0, 0.0))
    text = good["headline"]["text"]
    assert good["headline"]["answer"] == "worth_confirming" and good["P1"]["beside_fund"]["mean"] == pytest.approx(2.0)
    assert text.startswith("均線轉多頭排列、而且法人前 60 天一直在買，隔天買，過去平均每筆淨報酬 +2.00%，比同期 0050 多 2.00 個百分點（範圍 ")
    assert "比同月其他多頭排列多 2.00" in text and "還不能照著買。" in text and text.endswith("只算上市 2013 到 2022 年。")
    bad = summary.summarize(many(-0.65, 0.0))["headline"]
    assert bad["answer"] == "short_of_useful" and "沒有贏到有用的程度：平均每筆比同期 0050 差 −0.65 個百分點" in bad["text"] and "不是沒用" not in bad["text"]
    small = summary.summarize(many(0.5, 0.0, noise=0.005))["headline"]
    assert small["answer"] == "short_of_useful" and "不是沒用" in small["text"]
    wide = summary.summarize(many(0.9, 0.0, noise=0.3))["headline"]
    assert wide["answer"] == "cannot_tell" and "分不出來：平均每筆" in wide["text"] and "，範圍太寬／估計不到 1 點；" in wide["text"]
    worse = summary.summarize(many(2.0, 3.0))["headline"]
    assert worse["reasons"] == ["同月沒有比較好"]
    json.dumps(good, allow_nan=False)


def test_too_little_to_compare_or_too_many_unknown_cannot_be_told() -> None:
    table = many(-1.0, 0.0)
    thin = table.loc[table["state"].eq("buying") | (table["month"] % 100).eq(1)]
    assert summary.summarize(thin)["headline"]["reasons"] == ["同月能比的太少"]  # this draft asks for the same month, even to say "no"
    unknown = table.iloc[: len(table) // 8].assign(state="unknown")
    told = summary.summarize(pd.concat([table, unknown]))
    assert told["headline"]["answer"] == "cannot_tell" and told["headline"]["reasons"] == ["判不出來的太多"] and told["P1"]["unknown"]["trades"] == len(unknown)
    fine = summary.summarize(pd.concat([table, unknown.assign(state="outside"), unknown.assign(state="unverified")]))
    assert fine["headline"]["answer"] == "short_of_useful"  # outside the data is no unknown
    assert summary.summarize(table.iloc[:0])["headline"]["reasons"] == ["符合的太少"]


def test_the_same_month_is_compared_inside_a_size_class() -> None:
    table = many(1.5, 0.0, noise=0.0)
    large = table["liquid"]
    table.loc[large, "gap"] += 5.0  # large stocks did better, whoever bought them
    keep = large | table["state"].eq("not_buying") | (table.index % 6 == 1)  # and the institutions mostly bought large ones
    found = summary.summarize(table.loc[keep])
    assert found["P2"]["gap"] == pytest.approx(1.5) and found["P1"]["beside_fund"]["mean"] > 5
    assert found["P2"]["by_size"]["less"]["buying"]["gap_mean"] == pytest.approx(1.5)


def test_foreign_and_trust_are_only_described_and_only_where_the_main_answer_is_known() -> None:
    table = many(0.0, 0.0)
    table.loc[table.index[:10], ["state", "foreign"]] = ["unknown", 1]
    found = summary.summarize(table)
    assert found["P4"]["foreign"]["trades"] == 710 and found["P4"]["trust"] == {
        "beside_fund": {"mean": None, "low": None, "high": None},
        "trades": 0,
        "stocks": 0,
        "years": 0,
    }


def test_every_reason_has_words_and_every_named_file_exists() -> None:
    source = (REPO / "research_core/kit/compare.py").read_text(encoding="utf-8")
    assert all(name in (summary.TOO_MANY_UNKNOWN, compare.THIN_MONTH) or f'"{name}"' in source for name in summary.REASONS)
    assert all((REPO / path).is_file() for path in (STUDY.registration, *STUDY.programs))
    assert alignments.SHA256 in (REPO / "tasks/20261221-ma-bull-terrain/wp2.md").read_text(encoding="utf-8")


# --- the runner -------------------------------------------------------------------------------------------------------


def _git(root: Path, *args: str) -> None:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
    subprocess.run(["git", *who, *args], cwd=root, check=True, capture_output=True)


def _commit(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "x")


def saved() -> pd.DataFrame:
    """An alignment of every invented stock every 25 sessions; by default settled and comparable."""
    rows = [{"code": code, "t0": day, "date": DAYS[day]} for code in (*LISTED, *COUNTER) for day in range(100, 4000, 25)]
    table = pd.DataFrame(rows)
    rng = np.random.default_rng(3)
    net, bench = rng.normal(0, 0.05, len(table)), rng.normal(0, 0.02, len(table))
    table = table.assign(
        year=table["date"].dt.year, group="G0", liq=20.0, trade="settled", net=net, bench=bench, excess=net - bench, comparable=True, holding=18
    )
    table.loc[0, ["trade", "comparable"]] = ["no_entry", False]
    table.loc[0, ["net", "bench", "excess"]] = math.nan
    return table


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, made: Path) -> Any:
    spec = importlib.util.spec_from_file_location("institutional_run", RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    table = saved()
    table.assign(y=1).to_parquet(tmp_path / "outcomes.parquet", index=False)  # the real file has more columns
    groups = {"G0": {"comparable": len(table) - 1, "excess_mean": float(table["excess"].mean())}}
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "task")
    empty = {"schema_version": "research-registry.v1", "history_complete": False, "events": []}
    files = {name: name for name in (STUDY.registration, *STUDY.programs)}
    _commit(root, {**files, steps.REGISTRY: json.dumps(empty), alignments.PUBLISHED: json.dumps({"V6": {"all": {"per_group": groups}}})})
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.setattr(module, "REPO_ROOT", root)
    monkeypatch.setattr(module, "SOURCES", [root / name for name in STUDY.programs[1:5]])
    monkeypatch.setattr(alignments, "SHA256", alignments.hashlib.sha256((tmp_path / "outcomes.parquet").read_bytes()).hexdigest())
    monkeypatch.setattr(alignments, "ALIGNMENTS", len(table))
    monkeypatch.setattr(module, "producer_data_root", lambda: made)
    monkeypatch.setattr(market, "codes", lambda: (*LISTED, *COUNTER))
    monkeypatch.setattr(flows, "read_only", partial(flows.read_only, idle=lambda: None))
    monkeypatch.setattr("research_core.run_receipt.assert_producer_idle", lambda *_, **__: None)
    monkeypatch.setenv("STOCK_PRODUCER_DATA_ROOT", str(made))
    monkeypatch.setattr(module.steps, "merged_commits", partial(steps.merged_commits, fetch=False))
    return module


def test_from_check_to_the_result(runner: Any, tmp_path: Path, made: Path) -> None:
    root, outcomes, out, run_id = runner.REPO_ROOT, tmp_path / "outcomes.parquet", tmp_path / "result", "institutional-20270102"
    first = runner.run_check(outcomes)
    assert first["alignments"] == len(saved()) and first["sessions_without_a_whole_report"] == {"TWSE": [], "TPEx": []}
    assert {one["save_as"] for one in first["save_these_monthly_reports"]} == {path.name for path in (made / "months").iterdir()}
    assert "date=20120601&" in first["save_these_monthly_reports"][0]["url"] and "date=2015/01/01&" in first["save_these_monthly_reports"][3]["url"]
    assert all(verdict["passed"] for verdict in runner.run_verify(made / "months", []).values())
    with pytest.raises(steps.StudyStop, match="commit it before the returns are read"):
        runner.run_study(outcomes, made / "months", [], run_id, out)
    registry = json.loads((root / steps.REGISTRY).read_text(encoding="utf-8"))
    registry["events"].append(runner.run_exposure(run_id))
    (root / steps.REGISTRY).write_text(json.dumps(registry), encoding="utf-8")
    with pytest.raises(steps.StudyStop, match="uncommitted changes"):
        runner.run_study(outcomes, made / "months", [], run_id, out)
    _commit(root, {})
    assert not out.exists()
    found = runner.run_study(outcomes, made / "months", ["tpex-16-old"], run_id, out)
    kept = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert kept["headline"] == found["headline"] and kept["headline"]["answer"] == "cannot_tell" and kept["run_id"] == run_id
    states = kept["counts"]["states"]
    assert sum(size["alignments"] for size in states.values()) == len(saved()) and min(size["alignments"] for size in states.values()) > 0
    assert kept["counts"]["years"]["TPEx"] == [2019, 2026] and kept["counts"]["why_unknown"]["the share count changed"] > 0  # the withdrawn version is out
    assert sum(size["alignments"] for size in kept["fates"].values()) == len(saved())
    judged = pd.read_parquet(out / "states.parquet")
    assert len(judged) == len(saved()) and not {"net", "gap"} & set(judged.columns)
    receipt = json.loads((out / "run_receipt.json").read_text(encoding="utf-8"))
    assert sorted(receipt["results"]) == ["states", "summary"] and "code_drift" not in receipt and "inputs_changed_during_run" not in receipt
    with pytest.raises(steps.RedoStep, match="new folder"):
        runner.run_study(outcomes, made / "months", [], run_id, out)


def test_no_return_is_read_when_no_version_passes(runner: Any, tmp_path: Path, made: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, outcomes, run_id = runner.REPO_ROOT, tmp_path / "outcomes.parquet", "r1"
    registry = json.loads((root / steps.REGISTRY).read_text(encoding="utf-8"))
    registry["events"].append(runner.run_exposure(run_id))
    _commit(root, {steps.REGISTRY: json.dumps(registry)})
    monkeypatch.setattr(alignments, "purchases", lambda *_: pytest.fail("a return was read"))
    with pytest.raises(steps.StudyStop, match="no return is read"):
        runner.run_study(outcomes, made / "months", list(COLUMNS), run_id, tmp_path / "result")
    with pytest.raises(steps.StudyStop, match="no such version"):
        runner.run_verify(made / "months", ["twse-12"])


def test_another_file_or_a_missing_table_stops(runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes = tmp_path / "outcomes.parquet"
    monkeypatch.setattr(runner, "producer_data_root", lambda: tmp_path)
    with pytest.raises(steps.StudyStop, match="institutional.sqlite"):
        runner.run_check(outcomes)
    outcomes.write_bytes(outcomes.read_bytes() + b" ")
    with pytest.raises(steps.StudyStop, match="is not the published"):
        runner.run_check(outcomes)
