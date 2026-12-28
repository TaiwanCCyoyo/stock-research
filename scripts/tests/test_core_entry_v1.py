"""The two conditions, the counts, the fixed rule and the runner of the CORE entry study; invented prices only."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import core_entry_conditions_v1 as entry
from research_core import core_entry_summary_v1 as report
from research_core import momentum_only_v1 as mo
from research_core import study_steps_v1 as steps
from research_core.core_entry_conditions_v1 import STUDY
from research_core.core_stop_study_v1 import STUDY as SAVED_STUDY
from research_core.core_stop_trades_v1 import core_events

REPO = Path(__file__).resolve().parents[2]
LONG = pd.bdate_range("2010-01-04", periods=1500)


def frame(close: np.ndarray, *, gone: tuple[int, ...] = (), calendar: pd.DatetimeIndex = LONG) -> pd.DataFrame:
    table = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close}, index=calendar)
    table = table.assign(VolumeLots=5000.0, RawClose=close, Turnover=close * 5000.0, Quality=True, quality_reason=None)
    table["quality_reason"] = table["quality_reason"].astype(object)
    for day in gone:
        table.iloc[day, table.columns.get_indexer(["Open", "High", "Low", "Close"])] = np.nan
        table.iloc[day, table.columns.get_loc("Quality")] = False
        table.iloc[day, table.columns.get_loc("quality_reason")] = "missing_official_quote"
    return table


def strong(seed: int) -> pd.DataFrame:
    """Runs up fast now and then, so that CORE days exist."""
    rng, n = np.random.default_rng(seed), len(LONG)
    drift = np.where((np.arange(n) // 120) % 3 == 1, 0.012, -0.004)
    return frame(50 * np.exp(np.cumsum(drift + rng.normal(0, 0.02, n))))


# --- one stock ----------------------------------------------------------------------------------------------------------------------


def test_one_stock_is_read_as_the_earlier_studies_read_it_and_knows_no_future() -> None:
    stock = strong(3)
    events, _ = core_events("1101", stock)
    t0 = events["t0"].to_numpy()
    assert len(t0) > 3
    days = entry.stock_days("1101", stock, t0)
    daily = mo.stock_daily("1101", stock)
    np.testing.assert_array_equal(days.eligible, daily.eligible)
    np.testing.assert_array_equal(days.ret120, daily.ret120)
    assert days.close0.tolist() == events["close0"].tolist() and days.core.all()
    later = stock.copy()
    later.iloc[t0[1] + 1 :, :4] *= 0.5
    again = entry.stock_days("1101", later, t0)
    until = slice(0, t0[1] + 1)
    np.testing.assert_array_equal(again.ret120[until], days.ret120[until])
    np.testing.assert_array_equal(again.eligible[until], days.eligible[until])
    assert not entry.stock_days("1101", stock, t0 - 200).core.all()  # a day that is not CORE says so


# --- the industry condition ----------------------------------------------------------------------------------------------------------


def _slow_hot(stocks: list[entry.StockDays], industries: dict[str, str], code: str, day: int) -> int:
    """The definition read aloud: rank the whole market, then ask the other stocks of the industry."""
    pool = {s.code: s.ret120[day] for s in stocks if s.eligible[day] and np.isfinite(s.ret120[day])}
    me = next(s for s in stocks if s.code == code)
    peers = [c for c in pool if c != code and industries[c] == industries[code]]
    if industries[code] == "unknown" or not me.eligible[day] or len(peers) < 5:
        return -1

    def top(c: str) -> bool:
        lower, same = sum(v < pool[c] for v in pool.values()), sum(v == pool[c] for v in pool.values())
        return (lower + (same + 1) / 2) / len(pool) * 100 >= 90

    return int(sum(top(c) for c in peers) / len(peers) >= 0.25)


def test_the_industry_condition_agrees_with_the_slow_reading_on_random_markets() -> None:
    rng, n = np.random.default_rng(5), 12
    calendar = pd.bdate_range("2020-01-01", periods=n)
    codes = [str(1101 + i) for i in range(90)]
    industries = {code: ("unknown" if i % 30 == 0 else f"industry {i % 9 if i < 80 else 9}") for i, code in enumerate(codes)}
    theme = {name: rng.normal(0, 0.5, n) for name in set(industries.values())}
    stocks = []
    for c in codes:
        past = np.round(theme[industries[c]] + rng.normal(0, 0.3, n), 1)  # rounded, so that ranks tie
        past[rng.random(n) < 0.1] = np.nan
        stocks.append(entry.StockDays(c, rng.random(n) < 0.85, past, np.empty(0), np.empty(0, dtype=bool)))
    strength = entry.industry_strength(stocks, calendar, industries)
    seen = set()
    for code in codes:
        for day in range(n):
            want = _slow_hot(stocks, industries, code, day)
            assert strength.hot[code].iloc[day] == want, (code, day)
            seen.add(want)
    assert seen == {-1, 0, 1}


def _market(n: int, own: float, peers: list[float], others: int) -> tuple[list[entry.StockDays], dict[str, str]]:
    values = {"SELF": own, **{f"P{i}": v for i, v in enumerate(peers)}, **{f"O{i:03d}": -i / 1000 for i in range(others)}}
    stocks = [entry.StockDays(c, np.ones(n, bool), np.full(n, v), np.array([10.0]), np.array([True])) for c, v in values.items()]
    return stocks, {c: "steel" if c[0] in "SP" else "other" for c in values}


def test_the_stock_itself_does_not_count_and_a_quarter_is_enough() -> None:
    calendar = pd.bdate_range("2020-01-01", periods=2)
    alone, names = _market(2, 9.0, [-0.5] * 8, 91)
    assert entry.industry_strength(alone, calendar, names).hot["SELF"].tolist() == [0, 0]  # the only strong one is itself
    two, names = _market(2, 9.0, [2.0, 1.0, *[-0.5] * 6], 91)
    assert entry.industry_strength(two, calendar, names).hot["SELF"].tolist() == [1, 1]  # 2 of 8
    assert entry.industry_strength(two, calendar, names).hot["P0"].tolist() == [1, 1]  # itself out, the subject in: 2 of 8
    few, names = _market(2, 9.0, [2.0] * 4, 91)
    assert entry.industry_strength(few, calendar, names).hot["SELF"].tolist() == [-1, -1]


# --- the market condition --------------------------------------------------------------------------------------------------------------


def test_the_market_condition_needs_200_quotes_and_a_split_price() -> None:
    close = np.concatenate([np.full(300, 50.0), np.full(300, 60.0), np.full(900, 55.0)])
    states = entry.market_states(frame(close, gone=(700,)), [198, 250, 300, 620, 700, 701, 899, 900])
    assert states == {198: -1, 250: 0, 300: 1, 620: 0, 700: -1, 701: -1, 899: -1, 900: 0}
    with pytest.raises(ValueError, match="split is not in these prices"):
        entry.market_states(frame(np.concatenate([np.full(700, 200.0), np.full(800, 50.0)])), [900])


# --- the events with their conditions -----------------------------------------------------------------------------------------------------


def test_an_event_that_no_longer_matches_is_unknown_and_keeps_its_place() -> None:
    calendar = pd.bdate_range("2020-01-30", periods=3)
    stocks, names = _market(3, 9.0, [2.0, 1.0, *[-0.5] * 6], 91)
    names |= {"O001": "unknown"}
    changed = {"P0": {"close0": np.array([20.0])}, "P1": {"core": np.array([False])}}
    stocks = [replace(s, **changed.get(s.code, {})) for s in stocks]  # type: ignore[arg-type]
    events = pd.DataFrame({"code": ["SELF", "P2", "P1", "P0", "O001"], "t0": [2, 0, 1, 1, 1], "year": 2020, "close0": 10.0 * (1 + 1e-12)})
    table = entry.with_conditions(events, stocks, entry.industry_strength(stocks, calendar, names), names, {0: 1, 1: 0, 2: -1}, calendar)
    got = {r["code"]: (r["hot"], r["hot_reason"], r["up"], r["up_reason"]) for r in table.to_dict("records")}
    assert got == {
        "SELF": (1, "", -1, "fund_no_quote"), "P2": (1, "", 1, ""), "O001": (-1, "industry_unclassified", 0, ""),
        "P0": (-1, "event_differs", -1, "event_differs"), "P1": (-1, "event_differs", -1, "event_differs"),
    }  # fmt: skip
    assert table.set_index("code")["month"].to_dict() == {"P2": 2020 * 12, **dict.fromkeys(("O001", "P0", "P1"), 2020 * 12), "SELF": 2020 * 12 + 1}
    with pytest.raises(steps.RedoStep, match="count again"):
        entry.with_conditions(
            pd.concat([events, events.iloc[:1].assign(t0=0)]), stocks, entry.industry_strength(stocks, calendar, names), names, {0: 1, 1: 0, 2: -1}, calendar
        )


def purchases(rows: list[tuple[int, int, int, float]]) -> pd.DataFrame:
    """`(hot, year, month, excess in points)`; 0050 stands still, so excess is also the net result."""
    table = pd.DataFrame(rows, columns=pd.Index(["hot", "year", "month", "points"]))
    table = table.assign(code=[str(1101 + i % 61) for i in range(len(table))], t0=range(len(table)), up=table["hot"], comparable=True, industry="steel")
    return table.assign(
        month=table["year"] * 12 + table["month"],
        hot_reason=np.where(table["hot"] == -1, "few_peers", ""),
        up_reason="",
        hold=1 + table["points"] / 100,
        fund=1.0,
    )


def spread_out(on: float, off: float, *, each: int = 60) -> pd.DataFrame:
    """Five years, five months a year: `on` and `off` trades in every month."""
    return purchases([(hot, 2015 + y, 1 + i % 5, on if hot else off) for y in range(5) for hot in (1, 0) for i in range(each)])


def told(table: pd.DataFrame, luck: float = 5.0) -> tuple[dict[str, Any], dict[str, Any]]:
    known = entry.known_report(table)
    both = [-luck, luck]
    chance = {"hot": {"on_minus_off": both, "same_month": both}, "up": {"on_minus_off": both}}
    return known, report.summarize(table.drop(columns=["hold", "fund"]), known, table, chance)


def test_the_counts_say_how_many_and_nothing_about_money() -> None:
    table = pd.concat([spread_out(1, 2), purchases([(-1, 2016, 3, 0.0)] * 40)], ignore_index=True).assign(t0=range(640))
    table.loc[[0, 1], "comparable"] = False
    known = entry.known_report(table)
    hot = known["hot"]
    assert (known["events"], known["comparable"]) == (640, 638)
    assert hot["on"]["events"] == 300 and hot["on"]["comparable"] == {"trades": 298, "stocks": 61, "years": 5, "enough": False}
    assert hot["off"]["comparable"]["enough"] and hot["off"]["comparable_by_year"] == {str(y): 60 for y in range(2015, 2020)}
    assert hot["unknown"]["share_of_events"] == 40 / 640 and hot["unknown_within_limit"] and hot["unknown_reasons"] == {"few_peers": 40}
    assert hot["same_month"]["months"] == 25 and hot["same_month"]["share_of_on_covered"] == 1.0 and not hot["same_month"]["enough"]
    assert not any(word in json.dumps(known) for word in ("mean", "median", "net", "excess"))


def test_a_few_shared_months_do_not_stand_for_the_group() -> None:
    apart = purchases(
        [(1, 2015 + y, 1 + i % 12, 3.0) for y in range(5) for i in range(180)] + [(0, 2015 + y, 1 + i % 5, 1.0) for y in range(5) for i in range(60)]
    )
    months = entry.known_report(apart)["hot"]["same_month"]
    assert months["on"]["enough"] and months["off"]["enough"] and months["share_of_on_covered"] == pytest.approx(5 / 12) and not months["enough"]
    assert told(apart)[1]["headline"]["reasons"] == ["能同月比的太少"]


# --- the money and the rule -------------------------------------------------------------------------------------------------------------------


def test_each_branch_of_the_agreed_rule() -> None:
    def outcome(table: pd.DataFrame) -> tuple[str, list[str]]:
        found = told(table)[1]["headline"]
        return found["branch"], found["reasons"]

    assert outcome(spread_out(3, 1)) == ("成立", [])
    assert outcome(spread_out(-1, -9)) == ("不成立", [])
    assert outcome(spread_out(3, 4)) == ("分不出來", ["同一個月裡沒有比較好"])
    assert outcome(spread_out(3, 1, each=59)) == ("分不出來", ["筆數不夠"])
    assert outcome(spread_out(-3, 1, each=59)) == ("分不出來", ["筆數不夠"])  # too few comes before the average
    many = pd.concat([spread_out(3, 1), purchases([(-1, 2016, 3, 0.0)] * 67)], ignore_index=True).assign(t0=range(667))
    assert outcome(many) == ("分不出來", ["判不出來的太多"])
    one_year = spread_out(-1, -3)
    one_year.loc[one_year["hot"].eq(1) & one_year["year"].eq(2017), ["hold"]] = 1.10
    assert outcome(one_year) == ("分不出來", ["拿掉最好的一年就沒有贏 0050"])
    ten = spread_out(-1, -3)
    ten.loc[ten.index[ten["hot"].eq(1)][::30], "hold"] = 2.0  # two in each year
    assert ten["hold"].eq(2.0).sum() == 10 and outcome(ten) == ("分不出來", ["拿掉最賺的 10 筆就沒有贏 0050"])


def test_the_best_year_is_the_one_that_adds_the_most_in_total() -> None:
    part = pd.DataFrame({"year": [2015] * 2 + [2016] * 30, "excess": [30.0, 30.0] + [4.0] * 30})
    found = report.without_the_best(part)  # 2015 has the higher average, 2016 the larger sum
    assert (found["year"], found["without_year"]) == (2016, 30.0) and found["without_ten"] == pytest.approx(22 * 4 / 22)


def test_the_numbers_of_a_group_and_the_gap_inside_a_month_by_hand() -> None:
    rows = [
        (1, 2015, 1, 10.0),
        (1, 2015, 1, 20.0),
        (0, 2015, 1, 5.0),
        (1, 2015, 2, -30.0),
        (0, 2015, 2, 0.0),
        (0, 2015, 2, 10.0),
        (1, 2015, 3, 99.0),
        (0, 2015, 4, 50.0),
    ]
    known, found = told(purchases(rows))
    on = found["groups"]["hot"]["on"]
    assert on["excess_mean"] == pytest.approx(99 / 4) and on["net"]["median"] == pytest.approx(15) and on["share_above_fund"] == 75.0
    assert on["net"]["top_ten_share"] == pytest.approx(100.0) and on["by_year"][2015]["trades"] == 4
    assert found["gaps"]["hot"]["same_month"] == pytest.approx((2 * (15 - 5) + 1 * (-30 - 5)) / 3)
    assert known["hot"]["same_month"]["share_of_on_covered"] == 0.75
    assert found["gaps"]["hot"]["on_minus_off"] == pytest.approx(99 / 4 - 65 / 4) and found["all"]["trades"] == 8


def test_a_large_gap_that_still_trails_the_fund_is_kept_as_a_clue_only() -> None:
    known, found = told(spread_out(-1, -9))
    assert found["headline"]["branch"] == "不成立" and found["clue_kept_not_a_candidate"]
    assert not told(spread_out(-1, -5))[1]["clue_kept_not_a_candidate"] and not told(spread_out(3, -9))[1]["clue_kept_not_a_candidate"]


def test_the_headlines_are_the_agreed_sentences() -> None:
    market = "大盤多頭時買的{}，不是多頭時買的{}。"
    assert told(spread_out(3, -1.26))[1]["headline"]["text"] == (
        "同業一起強的時候買強勢股，抱一年平均每筆比同期 0050 多 3.0 個百分點（其他強勢股少 1.3 個百分點），拿掉最好的一年、最賺的 10 筆也還是多。"
        "值得等新資料確認，還不能照著買。" + market.format("多 3.0 個百分點", "少 1.3 個百分點")
    )
    assert told(spread_out(-4, -12))[1]["headline"]["text"] == (
        "在這段歷史、抱一年，依這兩個固定條件沒有找到值得未來確認的買法。同業一起強的時候買強勢股，平均每筆還是比同期 0050 少 4.0 個百分點"
        "（其他強勢股少 12.0 個百分點）。" + market.format("少 4.0 個百分點", "少 12.0 個百分點")
    )
    assert "分不出來（同一個月裡沒有比較好）：平均每筆比同期 0050 多 3.0 個百分點，其他強勢股多 4.0 個百分點。" in told(spread_out(3, 4))[1]["headline"]["text"]


def test_the_money_must_be_that_of_exactly_the_counted_events() -> None:
    table = spread_out(3, 1)
    bare = table.drop(columns=["hold", "fund"])
    with pytest.raises(ValueError, match="not exactly the counted events"):
        report.join_money(bare, table.iloc[1:])
    with pytest.raises(ValueError, match="has no result"):
        report.join_money(bare, table.assign(fund=table["fund"].where(table["t0"].ne(4))))
    assert len(report.join_money(bare.assign(comparable=bare["t0"].ne(4)), table.assign(fund=table["fund"].where(table["t0"].ne(4))))) == len(table) - 1


# --- luck with the real shares, and the runner -------------------------------------------------------------------------------------------------


def _load(name: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    spec = importlib.util.spec_from_file_location(f"core_entry_{name}", REPO / "tasks" / STUDY.task / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def test_luck_takes_the_real_number_and_share_of_every_year(monkeypatch: pytest.MonkeyPatch) -> None:
    show = _load("what_would_show", monkeypatch)
    year, value = np.repeat([0, 1, 2], [10, 4, 5]), np.arange(19.0)
    state = show.split(np.random.default_rng(0), value, year, np.array([[3, 7, 0], [0, 0, 4], [1, 2, 2]]))
    assert np.flatnonzero(state[:14] == 1).tolist() == [7, 8, 9] and (state[10:14] == -1).all()  # a year that cannot be told is not "off"
    last = state[14:]
    assert [int((last == s).sum()) for s in (1, 0, -1)] == [1, 2, 2] and value[14:][last == 1].min() > value[14:][last == 0].max()

    def counts(on: int, off: int, unknown: int = 0) -> dict[str, Any]:
        years = [str(y) for y in range(2011, 2026)]
        return {name: {"comparable_by_year": dict.fromkeys(years, n)} for name, n in (("on", on), ("off", off), ("unknown", unknown))}

    found = show.luck_alone({"hot": counts(12, 28), "up": counts(20, 10, 10)}, worlds=4)
    assert found["comparable_trades"] == 15 * 40 and set(found["hot"]) == {"on_minus_off", "same_month"} and set(found["up"]) == {"on_minus_off"}
    assert all(low < high for low, high in found["hot"].values()) and set(found["rule_passes_with_a_true_gap_of"]) == set(show.SCENARIOS)
    with pytest.raises(ValueError, match="not about the same trades"):
        show.luck_alone({"hot": counts(12, 28), "up": counts(20, 10)}, worlds=1)
    with pytest.raises(ValueError, match="outside 2011 to 2025"):
        show.luck_alone({"hot": {k: {"comparable_by_year": {"2026": 1}} for k in ("on", "off", "unknown")}, "up": counts(1, 1)}, worlds=1)


@pytest.mark.parametrize("rows", [[(-1, 1.0), (-1, 2.0)], [(1, 1.0), (1, 2.0)], [(0, 1.0), (-1, 2.0)], [(1, 1.0), (0, 2.0)]])
def test_groups_that_cannot_be_compared_are_described_and_stop_nothing(rows: list[tuple[int, float]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """All unknown, one group empty, or both groups but never in the same month."""
    show = _load("what_would_show", monkeypatch)
    table = purchases([(hot, 2015, 1 + i, points) for i, (hot, points) in enumerate(rows)])
    known = entry.known_report(table)
    (tmp_path / "counts.json").write_text(json.dumps({"run_id": "r", "known": known}), encoding="utf-8")
    monkeypatch.setattr(show, "luck_alone", partial(show.luck_alone, worlds=3))
    show.with_real_shares(tmp_path / "counts.json", tmp_path / "luck.json")
    chance = json.loads((tmp_path / "luck.json").read_text(encoding="utf-8"))
    states = {hot for hot, _ in rows}
    assert (chance["hot"]["on_minus_off"] is not None) == ({0, 1} <= states)
    found = report.summarize(table.drop(columns=["hold", "fund"]), known, table, chance)
    assert found["headline"]["branch"] == "分不出來" and "筆數不夠" in found["headline"]["reasons"] and not found["clue_kept_not_a_candidate"]
    assert found["gaps"]["hot"]["same_month"] is None and found["all"]["trades"] == 2
    json.dumps(found, allow_nan=False)
    assert show.same_month(np.array([1.0, 2.0]), np.array([0, 1]), np.array([True, False])) is None
    enough = {**known, "hot": {**known["hot"], "same_month": {**known["hot"]["same_month"], "enough": True}}}
    assert not report.summarize(table.drop(columns=["hold", "fund"]), enough, table, {**chance, "hot": {**chance["hot"], "same_month": None}})[
        "clue_kept_not_a_candidate"
    ]


STOCKS = {**{str(1101 + i): strong(i) for i in range(8)}, "0050": frame(np.full(len(LONG), 50.0))}
CODES = [code for code in STOCKS if code != "0050"]
SMALL = replace(STUDY, counting=STUDY.counting[-1:], programs=STUDY.programs[:1])  # every reviewed file costs Git calls


def _git(root: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
    return subprocess.run(["git", *who, *args], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def _commit(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "x")


def _save_the_finished_study(folder: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    events = pd.concat([core_events(code, STOCKS[code])[0] for code in CODES], ignore_index=True)
    rng = np.random.default_rng(1)
    trades = events[["code", "t0", "year"]].assign(rules="main", status="complete", hold=rng.uniform(0.5, 1.8, len(events)), fund=1.1)
    trades.loc[0, "fund"] = np.nan
    trades = pd.concat([trades, trades.assign(rules="slippage_high", hold=9.0)], ignore_index=True)
    about = steps.about(SAVED_STUDY, run_id="core-20261228", generation="G0")
    for name, tables in ((steps.COUNTS, {"events": (events, ("code", "t0"))}), (steps.LABELS, {"trades": (trades, ("rules", "code", "t0"))})):
        where = folder / f"{'counts' if name == steps.COUNTS else 'trades'}-core-20261228"
        steps.start_step(where, name, about, commit="0" * 40)
        steps.finish_step(where, tables)
    return events, trades.loc[trades["rules"].eq("main")]


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    module = _load("run", monkeypatch)
    events, trades = _save_the_finished_study(tmp_path / "saved")
    known = trades.loc[trades["fund"].notna()]
    published = {"n": len(known), "mean_minus_fund": float((known["hold"] - known["fund"]).mean() * 100)}
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "task")
    empty = {"schema_version": "research-registry.v1", "history_complete": False, "events": []}
    files = {name: name for name in (SMALL.registration, *SMALL.counting, *SMALL.programs)}
    _commit(root, {**files, steps.REGISTRY: json.dumps(empty), module.PUBLISHED: json.dumps({"groups": {"hold": {"same_events_as_fund": published}}})})
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    changes = {
        "STUDY": SMALL, "REPO_ROOT": root, "SCRIPT": root / SMALL.counting[-1], "CAL": LONG, "WORKER_COUNTS": (1,), "assert_producer_idle": lambda: None,
        "_read": lambda code, generation: (STOCKS[code], {"family": "synthetic", "generation": generation}), "representative_codes": lambda codes: codes[:2],
        "EVENTS": len(events), "COMPARABLE": len(known), "current_generation": lambda: {"generation": "G1", "asof": "2026-12-28"},
    }  # fmt: skip
    for name, value in changes.items():
        monkeypatch.setattr(module, name, value)
    for name in ("merged_commits", "open_outcomes"):
        monkeypatch.setattr(module.steps, name, partial(getattr(steps, name), fetch=False))
    monkeypatch.setattr(module.mo, "pr17_codes", lambda: CODES)
    monkeypatch.setattr(module.shared, "read_industries", lambda: {code: "steel" for code in CODES[:-1]} | {CODES[-1]: None, "9999": "steel"})
    return module


def test_the_whole_order_ends_in_one_result(runner: Any, tmp_path: Path) -> None:
    root, saved, counts, luck, out = runner.REPO_ROOT, tmp_path / "saved", tmp_path / "counts", tmp_path / "luck.json", tmp_path / "result"
    assert runner.run_check(saved)["saved_events"] == runner.EVENTS
    assert runner.run_probe(saved, "G1")["equal_with_every_worker_count"]
    counted = runner.run_count(saved, "G1", "entry-20990101", counts, 1)
    known = counted["known"]
    assert known["events"] == runner.EVENTS and known["comparable"] == runner.COMPARABLE == runner.EVENTS - 1
    assert known["hot"]["unknown_reasons"] == {"industry_unclassified": known["hot"]["unknown"]["events"]} and counted["stocks_without_industry"] == 1
    both = [-5.0, 5.0]
    chance = {"run_id": "entry-20990101", "hot": {"on_minus_off": both, "same_month": both}, "up": {"on_minus_off": both}}
    luck.write_text(json.dumps(chance), encoding="utf-8")
    with pytest.raises(steps.StudyStop, match="commit it before any outcome"):
        runner.run_summary(counts, saved, luck, out)
    registry = json.loads((root / steps.REGISTRY).read_text(encoding="utf-8"))
    registry["events"].append(runner.run_exposure(counts))
    _commit(root, {steps.REGISTRY: json.dumps(registry)})
    luck.write_text(json.dumps({**chance, "run_id": "other"}), encoding="utf-8")
    with pytest.raises(steps.RedoStep, match="what_would_show"):
        runner.run_summary(counts, saved, luck, out)
    luck.write_text(json.dumps(chance), encoding="utf-8")
    assert not out.exists()
    found = runner.run_summary(counts, saved, luck, out)
    told_ = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert told_["headline"] == found["headline"] and told_["headline"]["branch"] == "分不出來" and "筆數不夠" in told_["headline"]["reasons"]
    assert told_["all"]["trades"] == runner.COMPARABLE and told_["saved"]["run_id"] == "core-20261228" and told_["generation"] == "G1"
    assert list(json.loads((out / "run_receipt.json").read_text(encoding="utf-8"))["results"]) == ["summary"]
    with pytest.raises(steps.RedoStep, match="new folder"):
        runner.run_summary(counts, saved, luck, out)


def test_the_saved_results_must_be_the_published_ones(runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "COMPARABLE", runner.COMPARABLE - 1)
    with pytest.raises(steps.StudyStop, match="the report published"):
        runner.run_check(tmp_path / "saved")


def test_the_registration_names_files_that_exist() -> None:
    assert all((REPO / path).is_file() for path in (STUDY.registration, *STUDY.counting, *STUDY.programs))
