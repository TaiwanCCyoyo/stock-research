"""The first bounce from a dense volume zone: the draft's example, no look into the future, the look-alikes and the agreed words. Invented prices only."""

from __future__ import annotations

import importlib.util
import json
import math
import sqlite3
import subprocess
import sys
from contextlib import closing
from functools import partial
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import study_steps_v1 as steps
from research_core.kit import bars, market, stops, trades
from research_core.studies.dense_zone_entry import purchases, rules, summary

ROOT = Path(__file__).resolve().parents[2]
N = 700
DAYS = pd.bdate_range("2016-01-04", periods=N)  # Mondays to Fridays
T0 = 362  # a Wednesday: the day the example bounces
LOW = T0 - 1
ISSUED = {year: 50_000_000 for year in range(2010, 2030)}
IN, OUT = 1.001 * 1.001425, 0.999 * (1 - 0.001425 - 0.003)
Values = np.ndarray[Any, np.dtype[np.float64]]


def table(high: Any, low: Any, close: Any, volume: Any = 5000.0) -> pd.DataFrame:
    frame = pd.DataFrame({"Open": close, "High": high, "Low": low, "Close": close}, index=DAYS).astype(float)
    return frame.assign(VolumeLots=volume, RawClose=frame["Close"], Quality=True, quality_reason=pd.Series(None, index=DAYS, dtype=object))


def example(**changes: float) -> pd.DataFrame:
    """A year's rise to 95, 100 sessions between 95 and 100, ten quiet ones up to 110, down to a low of 97, and one day back up to 101."""
    close = np.concatenate([np.linspace(60, 95, 250), 97.5 + np.sin(np.arange(100)), np.linspace(101, 109, 6), [107.0, 105.0, 102.0, 101.0, 100.0, 98.0]])
    close = np.append(close, np.full(N - len(close), 101.0))
    high, low = close + 1.5, close - 1.5
    high[250:350], low[250:350] = 100.0, 95.0
    volume = np.full(N, 5000.0)
    volume[250:350] = 20_000.0
    high[LOW], low[LOW] = 99.5, changes.get("low", 97.0)
    close[T0], high[T0], low[T0] = changes.get("close", 101.0), changes.get("high", 101.5), 98.5
    volume[LOW] = changes.get("volume", 5000.0)
    return table(high, low, close, volume)


def stock(frame: pd.DataFrame, code: str = "1101", factor: Any = 1.0, issued: Any = None) -> rules.Stock:
    return rules.read(code, frame, np.broadcast_to(np.asarray(factor, dtype=np.float64), N).copy(), ISSUED if issued is None else issued, DAYS)


def signal(frame: pd.DataFrame, day: int = T0, **options: Any) -> Any:
    found = stock(frame, **options).bounces
    rows = found.loc[found["day"].eq(day)]
    return rows.iloc[0] if len(rows) else None


FUND = trades.fund_prices(table(50.5, 49.5, np.full(N, 50.0)))


# --- the rule on one stock ----------------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _short_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rules, "HOLD", 40)


def test_the_draft_example_is_bought_and_a_step_outside_is_not() -> None:
    row = signal(example())
    assert row["place"] == rules.ZONE and row["event"] and row["low_day"] == LOW and row["low"] == 97.0
    assert 94 < row["lower"] < 96 and 99.5 < row["upper"] < 101
    assert row["move"] * 101 == pytest.approx(3.3, abs=0.4)
    inside = signal(example(close=99.4))  # bounced, but still in the zone
    assert inside["place"] == rules.ZONE and not inside["event"]
    assert not signal(example(close=105.0, high=105.5))["event"]  # more than a usual day above it
    assert signal(example(close=99.2, high=99.4)) is None  # its high is not above the day before: nothing confirmed
    below = signal(example(low=90.0))
    assert below["place"] == rules.FREE and not below["event"] and math.isnan(below["lower"])


def test_the_volume_of_the_lows_own_day_makes_no_zone() -> None:
    usual, heavy = signal(example()), signal(example(volume=5_000_000.0))
    assert (usual["lower"], usual["upper"], usual["event"]) == (heavy["lower"], heavy["upper"], heavy["event"])


def test_a_stop_closer_than_five_percent_is_not_bought(monkeypatch: pytest.MonkeyPatch) -> None:
    row = signal(example())
    monkeypatch.setattr(rules, "MIN_RISK", 1 - row["lower"] / row["close"] + 1e-6)
    assert not signal(example())["event"]


def test_a_window_that_cannot_be_read_is_unknown_and_a_halt_is_not() -> None:
    bad, price, jump, halt = (example() for _ in range(4))
    bad.iloc[LOW - 110, bad.columns.get_loc("VolumeLots")] = np.nan  # quoted, volume unknown
    price.iloc[LOW - 110, price.columns.get_loc("Quality")] = False  # quoted, price unusable
    jump.iloc[LOW - 90, jump.columns.get_loc("quality_reason")] = "unexplained_adjusted_jump"
    halt.iloc[LOW - 110 : LOW - 105, :4] = np.nan
    halt.iloc[LOW - 110 : LOW - 105, halt.columns.get_loc("RawClose")] = np.nan
    halt.loc[halt["Close"].isna(), "Quality"] = False
    halt.loc[halt["Close"].isna(), "VolumeLots"] = np.nan
    assert signal(bad)["place"] == signal(price)["place"] == rules.UNKNOWN and not signal(bad)["event"]
    assert signal(halt)["event"]
    assert signal(jump) is None  # the weeks start anew too, so there is no average yet
    found = rules._zone_around(market.prices(jump), jump["VolumeLots"].to_numpy(float), np.ones(N, dtype=np.bool_), LOW, T0, 97.0)
    assert found[0] == rules.UNKNOWN
    assert rules._zone_around(market.prices(example()), np.ones(N), np.arange(N) > LOW - 120, LOW, T0, 97.0)[0] == rules.UNKNOWN  # listed too late


def test_the_week_trend_is_that_of_the_last_finished_week() -> None:
    frame = example()
    close, ends = frame["Close"].to_numpy(), np.flatnonzero(bars.week_ends(DAYS))
    average, under = rules._weeks(market.prices(frame), np.ones(N), bars.week_ends(DAYS))
    last = np.searchsorted(ends, T0, side="right")
    assert average[T0] == pytest.approx(close[ends[last - 20 : last]].mean()) == average[ends[last - 1]]
    assert average[ends[last]] == pytest.approx(close[ends[last - 19 : last + 1]].mean())  # on a Friday its own week is over
    fallen = frame.copy()
    fallen.iloc[ends[last - 1], :4] = 80.0
    average, below = rules._weeks(market.prices(fallen), np.ones(N), bars.week_ends(DAYS))
    assert math.isnan(average[T0]) and below[ends[last - 1]] and not under[ends[last - 1]] and not below[~bars.week_ends(DAYS)].any()


def path(seed: int, vol: float = 0.02, drift: float = 0.001) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(drift, vol, N)))
    opened = close * np.exp(rng.normal(0, 0.004, N))
    high, low = np.maximum(opened, close) * (1 + rng.uniform(0, 0.012, N)), np.minimum(opened, close) * (1 - rng.uniform(0, 0.012, N))
    return table(high, low, close, rng.lognormal(8, 0.4, N)).assign(Open=opened)


def test_nothing_after_a_day_changes_it() -> None:
    cut, seen = 520, 0
    for seed in range(8):
        frame = path(seed)
        other = pd.concat([frame.iloc[:cut], path(seed + 50).iloc[cut:]])
        one, two = (stock(given).bounces for given in (frame, other))
        early = one.loc[one["day"] < cut].reset_index(drop=True)
        pd.testing.assert_frame_equal(early, two.loc[two["day"] < cut].reset_index(drop=True))
        seen += int(early["event"].sum())
    assert seen > 5


def test_a_split_changes_nothing() -> None:
    frame, after = path(3), np.arange(N) >= 400
    issued = {year: 50_000_000 if year < market.years(DAYS)[400] else 200_000_000 for year in range(2015, 2020)}
    cut = frame.assign(RawClose=np.where(after, frame["Close"] / 4, frame["Close"]), VolumeLots=np.where(after, 4.0, 1.0) * frame["VolumeLots"])
    plain, split = stock(frame), stock(cut, factor=np.where(after, 1.0, 0.25), issued=issued)
    pd.testing.assert_frame_equal(plain.bounces, split.bounces)
    np.testing.assert_allclose(plain.rate[plain.liquid], split.rate[plain.liquid])


def load(file: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"{file.parent.name}_{file.stem}".replace("-", "_"), file)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_same_signals_as_the_sizing_program(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its daily signals were written apart from these, on weeks of five days and without any bad row."""
    sizing = load(ROOT / "tasks/20270101-dense-zone-entry/what_would_show.py")
    base = sizing.base
    monkeypatch.setattr(base, "STOCKS", 12)
    monkeypatch.setattr(base, "YEARS", 4)
    past = base.market(np.random.default_rng(8), *base.SHARED["smaller shared drift"], 0.4)
    days = pd.bdate_range("2016-01-04", periods=len(past.close))
    weekly, daily = base.signals(past, base.WEEKLY), base.signals(past, sizing.DAILY, blur=False)
    last, events = rules.last_signal(days), 0
    for one in range(12):
        frame = pd.DataFrame({name.capitalize(): getattr(past, name)[:, one] for name in ("open", "high", "low", "close")}, index=days)
        frame = frame.assign(VolumeLots=past.volume[:, one] * 1e6, RawClose=frame["Close"], Quality=True, quality_reason=None)
        found = rules.read(str(one), frame, np.ones(len(days)), {}, days).bounces
        found = found.loc[found["day"] >= 300].reset_index(drop=True)  # the sizing program also waits for a year of volume
        day = np.arange(300, last + 1)
        week = (day + 1) // base.WEEK - 1
        above = (weekly.average[week, one] > weekly.average[week - 1, one]) & (past.close[(week + 1) * base.WEEK - 1, one] > weekly.average[week, one])
        day = day[above & (past.close[day, one] > weekly.average[week, one]) & np.isfinite(daily.stop[day, one])]
        assert found["day"].tolist() == day.tolist()
        np.testing.assert_allclose(found["low"], daily.stop[day, one])
        np.testing.assert_allclose(found["move"], daily.noise[day, one])
        lower, upper = sizing.edges(past, found["low_day"], np.full(len(day), one), found["low"], sizing.WINDOW, sizing.BANDS)
        np.testing.assert_allclose(found["lower"], lower)
        close = past.close[day, one]
        want = (close > upper) & (close - upper <= daily.noise[day, one] * close) & (close - lower >= base.MIN_RISK * close)
        assert found["event"].tolist() == want.tolist()
        events += int(want.sum())
    assert events > 20


# --- one purchase -------------------------------------------------------------------------------------------------------


def traded(changes: dict[int, float], stop: float = 90.0, leave: tuple[int, ...] = ()) -> dict[str, Any]:
    close = np.full(N, 100.0)
    for day, value in sorted(changes.items()):
        close[day:] = value
    made = market.prices(table(close * 1.01, close * 0.99, close))
    under = np.isin(np.arange(N), leave)
    return purchases.trade(rules.Stock("1", made, under, close, under, pd.DataFrame()), FUND, T0, stop)


def test_a_purchase_by_hand() -> None:
    row = traded({T0 + 8: 89.0, T0 + 9: 80.0, T0 + 13: 75.0})  # planned to lose 10 a share; bought at 100, sold at 80
    assert (row["fate"], row["entry"], row["exit"]) == (stops.SOLD, T0 + 1, T0 + 9)
    assert row["gain"] == pytest.approx((80 * OUT - 100 * IN) / 10) and row["cost"] == pytest.approx(-2 - row["gain"]) and row["cost"] > 0
    assert row["first"] == purchases.DOWN and row["after"] == pytest.approx(100 * (75 / 89 - 1))  # from the close that broke it
    assert traded({T0 + 8: 90.0})["fate"] == stops.HELD  # on the edge is not below it
    assert math.isnan(traded({T0 + 8: 89.0, T0 + 13: np.nan, T0 + 14: 75.0})["after"])  # no fourth day in place of the fifth


def test_which_came_first() -> None:
    risen = traded({T0 + 3: 110.0, T0 + 8: 80.0})
    assert risen["first"] == purchases.UP and risen["after"] == 0.0  # broke later, then lay still
    assert traded({T0 + 3: 109.0}, leave=(T0 + 5,))["first"] == purchases.NEITHER
    never = traded({T0 + 1: 85.0})
    assert never["fate"] == stops.CANCELLED and never["first"] is None and math.isnan(never["after"])


# --- across stocks ------------------------------------------------------------------------------------------------------


def bounce(code: str, place: str, day: int = T0, **more: Any) -> dict[str, Any]:
    given = {"code": code, "day": day, "week": 72 + (day - 360) // 5, "place": place, "event": place == rules.ZONE, "close": 100.0, "lower": 90.0}
    return given | {"above": 0.1, "run": 0.2, "move": 0.03, "slow": 0.8, "tier": "hot"} | more


def flat(code: str, after: float = 100.0, day: int = T0) -> rules.Stock:
    close = np.where(np.arange(N) > day + 2, after, 100.0)
    made = market.prices(table(close * 1.01, close * 0.99, close))
    return rules.Stock(code, made, np.zeros(N, dtype=np.bool_), close, np.zeros(N, dtype=np.bool_), pd.DataFrame())


def test_a_stock_held_is_not_bought_again() -> None:
    stocks = {"1": flat("1", 80.0), "2": flat("2")}  # the first is sold at the open of T0 + 4
    rows = pd.DataFrame([bounce("1", rules.ZONE, day) for day in (T0, T0 + 3, T0 + 4)] + [bounce("2", rules.ZONE, T0 + 1), bounce("2", rules.FREE, T0 + 5)])
    made = purchases.bought(rows, stocks, FUND, DAYS)
    assert made[["code", "fate"]].to_numpy().tolist() == [["1", "sold"], ["2", "still_held"], ["1", "already_held"], ["1", "cancelled"]]
    assert made["t0"].tolist() == made["day"].tolist() and made["risk"].iloc[0] == pytest.approx(0.1) and made["month"].iloc[0] == 201705


def test_look_alikes_are_the_nearest_of_the_week_and_go_their_own_way() -> None:
    given = [bounce("1", rules.ZONE), bounce("2", rules.FREE, run=0.21), bounce("3", rules.FREE, T0 + 1, run=0.19), bounce("3", rules.FREE, run=0.9)]
    given += [bounce("4", rules.FREE, run=0.23), bounce("5", rules.FREE, run=0.25), bounce("6", rules.FREE, run=0.25), bounce("7", rules.FREE, run=0.25)]
    given += [bounce("8", rules.FREE, T0 + 5), bounce("9", rules.ZONE, event=False), bounce("A", rules.UNKNOWN), bounce("B", rules.FREE, run=np.nan)]
    given += [bounce("1", rules.FREE, T0 + 1)]  # never its own
    rows = pd.DataFrame(given)
    rows.loc[rows["code"].eq("9"), ["above", "move"]] = (0.2, 0.05)  # so that no measure is the same all week
    stocks = {code: flat(code, 85.0 if code == "4" else 100.0) for code in "123456789AB"}
    main = purchases.bought(rows, stocks, FUND, DAYS)
    others = purchases.look_alikes(main, rows, stocks, FUND)
    assert others["code"].tolist() == ["2", "3", "4", "5", "6"] and others["day"].tolist() == [T0, T0 + 1, T0, T0, T0]  # not 7: equally far, larger code
    assert others["fate"].tolist() == ["still_held", "still_held", "sold", "still_held", "still_held"] and (others["risk"] == main["risk"].iloc[0]).all()


def market_of(count: int = 60) -> dict[str, rules.Stock]:
    return {str(1000 + seed): stock(path(seed, 0.018, 0.0015), str(1000 + seed), issued={} if seed == 0 else ISSUED) for seed in range(count)}


def test_a_whole_invented_market_adds_up() -> None:
    fund = trades.fund_prices(path(900, 0.008, 0.0003))
    stocks = market_of()
    found = purchases.everything(stocks, fund, DAYS)
    told, main = summary.summarize(found), found.main
    fates = told["P2"]["fates"]
    assert fates["signals"] == len(main) == sum(fates[name] for name in (purchases.SKIPPED, *stops.FATES)) > 30
    assert fates["compared"] + fates["fund_missing"] == sum(fates[name] for name in stops.PRICED)
    assert told["bounces"]["all"] == sum(told["bounces"][name] for name in (rules.ZONE, rules.FREE, rules.UNKNOWN))
    assert "1000" not in set(main["code"]) and told["bounces"]["without_share_count"] > 0 and set(found.bounces["tier"]) == {"middle", "hot"}
    known = found.others.loc[found.others["ahead"].notna()].groupby("owner")["ahead"]
    want = known.mean()[known.size() >= 3]
    assert len(want) == told["P1"]["pairs"] > 0 and told["P1"]["look_alikes"] == pytest.approx(float(want.mean()))
    assert told["P1"]["difference"]["mean"] == pytest.approx(told["P1"]["zone"] - told["P1"]["look_alikes"])
    assert not found.others.duplicated(["owner", "code"]).any()
    sides = told["P3"]
    assert sides[rules.ZONE]["rows"] == told["P1"]["pairs"]
    assert all(sum(side[name] for name in (purchases.UP, purchases.DOWN, purchases.NEITHER)) == pytest.approx(100) for side in sides.values())
    json.dumps(told, allow_nan=False)


# --- the agreed words -----------------------------------------------------------------------------------------------------


def numbers(mean: float, low: float, high: float) -> summary.Numbers:
    return {"mean": mean, "low": low, "high": high}


def test_the_three_answers() -> None:
    assert summary.reading(numbers(0.2, 0.01, 0.4), 0.5) == (summary.HOLDS, ())
    assert summary.reading(numbers(0.15, 0.1, 0.2), 1.0) == (summary.HOLDS, ())
    assert summary.reading(numbers(0.05, -0.04, 0.149), 0.1) == (summary.FAILS, ())
    assert summary.reading(numbers(0.2, 0.0, 0.4), 1.0) == (summary.UNCLEAR, (summary.WIDE,))
    assert summary.reading(numbers(0.14, 0.1, 0.18), 1.0) == (summary.UNCLEAR, (summary.SMALL,))
    assert summary.reading(numbers(0.2, 0.1, 0.3), 0.49) == (summary.UNCLEAR, (summary.THIN,))
    assert summary.reading({"mean": None, "low": None, "high": None}, 0.0) == (summary.UNCLEAR, (summary.WIDE,))


def made_up(ahead: float, beside: float, spread: float = 0.0) -> purchases.Found:
    size = 1200
    year = 2011 + np.arange(size) % 12
    moved = np.where(year % 2, spread, -spread)
    main = pd.DataFrame({
        "code": [str(k % 90) for k in range(size)], "year": year, "month": year * 100 + 1, "entry": 1, "exit": 11, "fate": stops.SOLD, "gain": ahead + 0.1,
        "ahead": ahead + moved, "beside": beside, "points": 1.0, "cost": 0.06, "zero": ahead, "room": 0.15, "risk": 0.14, "first": purchases.UP,
        "after": np.nan, "slow": 1.0, "above": 0.1, "run": 0.1, "move": 0.03,
    })  # fmt: skip
    return purchases.Found(main, main.assign(owner=main.index), pd.DataFrame({"place": [rules.ZONE]}), 0)


def test_the_headlines_open_with_0050() -> None:
    holds = summary.summarize(made_up(0.3, 0.1))["headline"]
    assert holds["text"] == (
        "在成交密集區反彈的第一天買，每冒 1 元，扣成本後比同期 0050 差 +0.30 元（範圍 +0.30 到 +0.30），有候選優勢；"
        "位置有用：比同一週不在密集區的反彈多 0.20 元（範圍 +0.20 到 +0.20）。自己平均賺賠 +0.40 元，其中成本 0.06 元。這是看過的歷史，還不能照著買。"
    )
    behind = summary.summarize(made_up(-0.1, -0.4))["headline"]  # the place helps, the whole still loses to 0050
    assert behind["answer"] == summary.HOLDS and "差 −0.10 元（範圍 −0.10 到 −0.10），還沒贏 0050；位置有用" in behind["text"]
    assert summary.summarize(made_up(0.0, 0.1))["headline"]["text"] == (
        "在成交密集區買反彈，每冒 1 元，扣成本後比同期 0050 差 +0.00 元（範圍 +0.00 到 +0.00）；"
        "位置沒有好到有用的程度：比不在密集區的差 −0.10 元（範圍 −0.10 到 −0.10）。自己平均賺賠 +0.10 元，其中成本 0.06 元。"
    )
    wide = summary.summarize(made_up(0.2, 0.0, 0.5))["headline"]
    assert wide["reasons"] == [summary.WIDE] and "；位置有沒有用分不出來：範圍太寬，比不在密集區的差 +0.20 元（範圍 −" in wide["text"]
    assert wide["beside_0050"] == summary.NOT_YET
    for found in (made_up(0.25, 0.23), made_up(0.25, math.nan)):  # beats 0050, while the place does not help or is not paired
        told = summary.summarize(found)
        assert told["P2"]["beats_0050"] and told["headline"]["answer"] != summary.HOLDS and told["headline"]["beside_0050"] == summary.PLACE_OPEN


# --- the runner -----------------------------------------------------------------------------------------------------------


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """The runner on a repository, a calendar and twelve stocks of its own."""
    module = load(ROOT / "tasks/20270101-dense-zone-entry/run.py")
    root = tmp_path / "repo"
    for name in (summary.STUDY.registration, *summary.STUDY.programs, steps.REGISTRY):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(name, encoding="utf-8")
    (root / steps.REGISTRY).write_text(json.dumps({"schema_version": "research-registry.v1", "history_complete": False, "events": []}), encoding="utf-8")
    _git(root, "init", "-b", "task")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "merged")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    codes = [str(1000 + seed) for seed in range(12)]

    def read(code: str, basis: str, generation: str, cutoff: str, days: pd.DatetimeIndex) -> tuple[pd.DataFrame, dict[str, Any]]:
        assert (generation, cutoff) == ("g1", "2026-10-12") and days.equals(DAYS)
        frame = path(900, 0.008, 0.0003) if code == "0050" else path(int(code), 0.018, 0.0015)
        return frame.assign(restatement_factor=1.0), {"generation": generation, "basis": basis}

    with closing(sqlite3.connect(tmp_path / "issued_shares.sqlite")) as conn, conn:
        conn.execute("CREATE TABLE issued_shares (market TEXT, code TEXT, date TEXT, name TEXT, shares INTEGER, source TEXT, fetched_at TEXT)")
        for year in (2016,):
            for k, code in enumerate(codes):
                conn.execute("INSERT INTO issued_shares VALUES (?, ?, ?, '', ?, '', '')", ("TWSE" if k % 2 else "TPEx", code, f"{year}-12-31", 10**7 * (k + 1)))
    monkeypatch.setattr(module, "REPO_ROOT", root)
    monkeypatch.setattr(module, "SCRIPT", root / summary.STUDY.programs[1])
    monkeypatch.setattr(module, "_days", lambda: DAYS)
    monkeypatch.setattr(module, "shares_file", lambda: tmp_path / "issued_shares.sqlite")
    monkeypatch.setattr(module, "assert_producer_idle", lambda: None)
    monkeypatch.setattr(module, "current_generation", lambda: {"generation": "g1", "asof": "2026-12-30"})
    monkeypatch.setattr(module.market, "codes", lambda: tuple(codes))
    monkeypatch.setattr(module.shared, "read_on_calendar", read)
    monkeypatch.setattr(module.steps, "merged_commits", partial(steps.merged_commits, fetch=False))
    for part, name in zip((rules, purchases, summary), summary.STUDY.programs[2:5], strict=True):
        monkeypatch.setattr(part, "__file__", str(root / name))
    return module


def test_from_check_to_the_result(runner: Any, tmp_path: Path) -> None:
    root, out = runner.REPO_ROOT, tmp_path / "result"
    assert runner.run_check()["stocks_of_the_universe_with_a_count"] == 12
    with pytest.raises(steps.StudyStop, match="before the results are made"):
        runner.run_study("g1", "one", 1, out)
    registry = json.loads((root / steps.REGISTRY).read_text(encoding="utf-8"))
    registry["events"].append(runner.run_exposure("g1", "one"))
    (root / steps.REGISTRY).write_text(json.dumps(registry), encoding="utf-8")
    with pytest.raises(steps.StudyStop, match="uncommitted changes"):
        runner.run_study("g1", "one", 1, out)
    _git(root, "commit", "-am", "exposure")
    with pytest.raises(steps.StudyStop, match="before the results are made"):
        runner.run_study("g1", "two", 1, out)
    found = runner.run_study("g1", "one", 1, out)
    kept = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert kept["headline"] == found["headline"] and kept["stocks_read"] == 12 and {"P1", "P2", "P3"} <= set(kept)
    receipt = json.loads((out / "run_receipt.json").read_text(encoding="utf-8"))
    assert set(receipt["results"]) == {"summary", "main", "others", "bounces"} and "code_drift" not in receipt
    assert len(pd.read_parquet(out / "main.parquet")) == kept["bounces"]["signals"] > 0
    with pytest.raises(steps.RedoStep, match="new folder"):
        runner.run_study("g1", "one", 1, out)


def test_a_missing_market_year_stops_it(runner: Any, tmp_path: Path) -> None:
    with closing(sqlite3.connect(tmp_path / "issued_shares.sqlite")) as conn, conn:
        conn.execute("DELETE FROM issued_shares WHERE market = 'TWSE'")
    with pytest.raises(steps.StudyStop, match="TWSE 2016"):
        runner.run_check()


def test_no_step_reads_the_producer_while_it_writes(runner: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    def busy() -> None:
        raise RuntimeError("writing")

    monkeypatch.setattr(runner, "assert_producer_idle", busy)
    for step in (runner.run_check, partial(runner.run_exposure, "g1", "one")):
        with pytest.raises(RuntimeError, match="writing"):
            step()


def test_the_registration_names_files_that_exist() -> None:
    assert all((ROOT / name).is_file() for name in (summary.STUDY.registration, *summary.STUDY.programs))
