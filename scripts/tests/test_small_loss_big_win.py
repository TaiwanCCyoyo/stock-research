"""The weekly pullback rule: every step by hand, the shared landmark, no look into the future, and the agreed words. Invented prices only."""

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
from research_core.kit import bars, compare, market, stops, trades, turnover
from research_core.patterns.lei_v1 import structure
from research_core.studies.small_loss_big_win import purchases, rules, summary

ROOT = Path(__file__).resolve().parents[2]
WEEKS = 160
DAYS = pd.bdate_range("2016-01-04", periods=WEEKS * 5)  # Mondays to Fridays
N = len(DAYS)
FLAT = np.full(N, 100.0)
Values = np.ndarray[Any, np.dtype[np.float64]]


def frame(close: Any, opened: Any = None, *, volume: Any = 5000.0, one_price: Any = (), gone: Any = (), jump: Any = (), spread: float = 0.01) -> pd.DataFrame:
    c = np.broadcast_to(np.asarray(close, dtype=np.float64), N).copy()
    o = c.copy() if opened is None else np.asarray(opened, dtype=np.float64)
    table = pd.DataFrame({"Open": o, "High": np.maximum(o, c) * (1 + spread), "Low": np.minimum(o, c) * (1 - spread), "Close": c}, index=DAYS)
    table.iloc[list(one_price), :4] = c[list(one_price)][:, None]
    table.iloc[list(gone), :4] = np.nan
    reason = pd.Series(None, index=DAYS, dtype=object)
    reason.iloc[list(jump)] = "unexplained_adjusted_jump"
    return table.assign(VolumeLots=volume, RawClose=c, Quality=~np.isin(np.arange(N), list(gone)), quality_reason=reason)


def stock(table: pd.DataFrame, code: str = "1101", factor: Any = 1.0, shares: Any = None) -> rules.Stock:
    counts = {year: 50_000_000 for year in range(2010, 2030)} if shares is None else shares
    return rules.read_bars(code, table, np.broadcast_to(np.asarray(factor, dtype=np.float64), N).copy(), counts, DAYS)


FUND = trades.fund_prices(frame(50.0))


# --- the calendar and the landmark ------------------------------------------------------------------------------------


def test_a_week_ends_on_its_last_session_and_the_last_week_is_not_over() -> None:
    days = pd.DatetimeIndex(["2020-12-30", "2020-12-31", "2021-01-04", "2021-01-08", "2021-01-11", "2021-02-17", "2021-02-22"])
    assert bars.week_ends(days).tolist() == [False, True, False, True, True, True, False]


def test_the_pullback_low_is_the_shared_landmark() -> None:
    rng = np.random.default_rng(5)
    middle = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, 900)))
    high, low = (
        np.asarray(np.round(middle * np.exp(sign * np.abs(rng.normal(0, 0.03, 900))), 0), dtype=np.float64) for sign in (1, -1)
    )  # whole numbers: many equal bars
    confirmed, _, _ = structure._walk(high, low, np.ones(900, dtype=np.bool_))
    want = {z: low[x] for side, _, x, z, _ in confirmed if side == "bottom"}
    found = bars.pullback_lows(high, low)
    assert len(want) > 100 and {int(bar): found[bar] for bar in np.flatnonzero(np.isfinite(found))} == want


# --- steps 2 to 4 on hand-made weeks ----------------------------------------------------------------------------------


def weeks(last_close: float, last_high: float = 106.0, low: float = 88.0, volume: Any = 100.0) -> pd.DataFrame:
    """A slow rise with weeks 8 wide, then a week down to `low` and one week back up."""
    close = np.append(np.linspace(80, 97, 58), [93.0, last_close])
    high, bottom = close + 4, close - 4
    high[-2:], bottom[-2:] = (98.0, last_high), (low, low + 2)
    return pd.DataFrame({"high": high, "low": bottom, "close": close, "volume": np.broadcast_to(volume, 60)})


def last(table: pd.DataFrame) -> Any:
    return rules._study(table, rules.WEEKLY).iloc[-1]


def test_the_draft_example_is_bought_and_a_step_outside_is_not() -> None:
    row = last(weeks(100.0))
    assert row["event"] and row["stop"] == 88.0 and row["noise"] == pytest.approx((12 * 8 + 10.0 + 16.0) / 14, abs=0.3)
    assert not last(weeks(95.0))["event"]  # 7 from the low: inside the usual wiggle
    assert not last(weeks(106.0, 107.0))["event"]  # 18 from the low: more than two of them
    assert not last(weeks(100.0, 97.0))["event"]  # its high is not above the week before: contained, nothing confirmed
    assert not last(weeks(100.0).assign(close=lambda t: t["close"].where(t.index > 57, 120.0)))["event"]  # below the average


def test_a_quiet_month_widens_the_wiggle_up_to_twice() -> None:
    steady = last(weeks(100.0))["noise"]
    for level, times in ((400.0, 1.0), (50.0, None), (1.0, 2.0)):
        volume = np.append(np.full(56, 100.0), np.full(4, level))
        want = times or math.sqrt((48 * 100 + 4 * level) / 52 / level)
        assert last(weeks(100.0, volume=volume))["noise"] == pytest.approx(steady * want)
    assert not last(weeks(100.0, volume=np.append(np.full(56, 100.0), np.full(4, 25.0))))["event"]  # needs twice the distance now


def test_a_low_closer_than_five_percent_is_not_bought() -> None:
    table = weeks(100.0)
    calm = table.assign(high=100 + (table["high"] - 100) / 10, low=100 + (table["low"] - 100) / 10, close=100 + (table["close"] - 100) / 10)
    assert not last(calm)["event"] and np.isfinite(last(calm)["noise"])


# --- one stock ----------------------------------------------------------------------------------------------------------


def path(seed: int, vol: float = 0.02, drift: float = 0.001) -> Values:
    return 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(drift, vol, N)))


def test_nothing_after_a_bar_changes_it() -> None:
    for seed in range(6):
        close = path(seed)
        changed = close.copy()
        cut = 600
        changed[cut:] = close[cut - 1] * np.exp(np.cumsum(np.random.default_rng(99).normal(0, 0.05, N - cut)))
        for speed in ("weekly", "daily"):
            one, other = (stock(frame(values, volume=1000.0)).bars[speed] for values in (close, changed))
            early = one.day < cut
            for name in ("day", "trend", "event", "low", "noise", "liquid", "turnover"):
                np.testing.assert_array_equal(getattr(one, name)[early], getattr(other, name)[other.day < cut])


def test_a_split_changes_neither_volume_nor_market_value() -> None:
    close, split = path(3), 500
    after = np.arange(N) >= split
    plain = stock(frame(close, volume=1000.0))
    cut = frame(close, volume=np.where(after, 4000.0, 1000.0)).assign(RawClose=np.where(after, close / 4, close))
    whole = stock(cut, factor=np.where(after, 1.0, 0.25), shares={2015: 50_000_000, 2016: 50_000_000, 2017: 200_000_000, 2018: 200_000_000})
    assert market.years(DAYS)[split] == 2017
    for name in ("noise", "turnover", "event", "liquid"):
        np.testing.assert_allclose(getattr(whole.bars["weekly"], name), getattr(plain.bars["weekly"], name))
    year = market.years(DAYS)
    value = turnover.market_value(np.where(after, close / 4, close), np.where(after, 1.0, 0.25), {2016: 1_000_000}, DAYS)
    assert np.isnan(value[year != 2017]).all() and np.allclose(value[year == 2017], close[year == 2017] * 1_000_000)


def test_what_a_stock_must_trade() -> None:
    enough, short = (stock(frame(100.0, volume=lots)).bars["weekly"].liquid for lots in (300.0, 299.0))  # 30 million TWD a day
    assert enough[20:].all() and not enough[:11].any() and not short.any()
    assert np.isnan(stock(frame(100.0), shares={}).bars["weekly"].turnover).all()


def test_a_new_price_level_starts_the_chart_anew() -> None:
    found = stock(frame(path(4), jump=[402])).bars["weekly"]
    quiet = (found.day > 402) & (found.day < 402 + 52 * 5 - 5)
    assert np.isfinite(found.noise[found.day < 402]).any() and np.isnan(found.noise[quiet]).all()


def test_a_week_without_a_friday_price_sells_nothing() -> None:
    close = np.append(np.linspace(50, 100, 404), np.full(N - 404, 80.0))  # from Friday 404 on far below the average
    whole, short = (stock(frame(close, gone=gone)) for gone in ([], [404, 409]))
    assert whole.below["weekly"][[404, 409, 414]].all() and whole.below["weekly"].sum() < 60
    assert not short.below["weekly"][[404, 409]].any() and short.below["weekly"][414]
    assert not np.isin([404, 409], short.bars["weekly"].day).any()


def test_volume_before_a_new_level_or_unknown_is_never_a_quiet_or_busy_week() -> None:
    prices, ends = market.prices(frame(FLAT, jump=[402])), bars.week_ends(DAYS)  # a Wednesday
    seen: list[Any] = []
    volume = np.where(np.arange(N) < 402, 1000.0, 1.0)
    unknown = volume.copy()
    unknown[450] = np.nan
    keep = rules._study

    def study(bars: Any, speed: rules.Speed) -> pd.DataFrame:
        seen.append(bars)
        return keep(bars, speed)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(rules, "_study", study)
        for given in (volume, unknown):
            rules._bars(prices, given, ends, rules.WEEKLY, np.ones(N, dtype=np.bool_), np.ones(N))
    assert [part["volume"].iloc[0] for part in seen] == [5000.0, 3.0, 5000.0, 3.0]  # the new level's first week holds its own three days only
    assert seen[1]["volume"].notna().all() and seen[3]["volume"].isna().sum() == 1
    lots = np.full(N, 1000.0)
    lots[100] = np.nan  # a quote whose volume is not known: no wiggle, so no signal, while an average still holds that week
    noise = stock(frame(path(4), volume=lots)).bars["weekly"]
    assert np.isnan(noise.noise[(noise.day >= 104) & (noise.day < 104 + 52 * 5)]).all() and np.isfinite(noise.noise[noise.day >= 104 + 52 * 5]).all()
    still = stock(frame(path(4), volume=np.where(np.arange(N) == 100, np.nan, 1000.0), gone=[100]).assign(RawClose=lambda t: t["Close"]))
    assert np.isfinite(still.bars["weekly"].noise[still.bars["weekly"].day > 260]).all()  # no quote at all: a session without trades


# --- one purchase -------------------------------------------------------------------------------------------------------

T0 = 404  # a Friday
IN, OUT = 1.001 * 1.001425, 0.999 * (1 - 0.001425 - 0.003)
FUND_TRIP = 0.999 * (1 - 0.001425 - 0.001) / IN


def shaped(changes: dict[int, float]) -> Values:
    values = FLAT.copy()
    for day, value in sorted(changes.items()):
        values[day:] = value
    return values


def bought(table: pd.DataFrame, low: float = 90.0, fund: market.Prices = FUND, **options: Any) -> dict[str, Any]:
    made = stock(table)
    return rules.play(rules.Stock(made.code, made.prices, {name: np.zeros(N, dtype=np.bool_) for name in made.below}, made.bars), fund, T0, low, **options)


def test_a_stop_by_hand_in_planned_losses() -> None:
    close = shaped({T0 + 1: 105.0, T0 + 8: 89.0, T0 + 9: 80.0})
    row = bought(frame(close))  # planned to lose 10 a share; bought at 105, the close of T0+8 is below 90, sold at 80
    assert (row["fate"], row["entry"], row["exit"], row["free"]) == (stops.SOLD, T0 + 1, T0 + 9, T0 + 9)
    put_in = 105 * IN / 10
    assert row["gain"] == pytest.approx((80 * OUT - 105 * IN) / 10)  # money lost by 1/10 of a share for each unit planned
    assert row["ahead"] == pytest.approx(row["gain"] - put_in * (FUND_TRIP - 1))
    assert row["points"] == pytest.approx(100 * (80 * OUT / (105 * IN) - FUND_TRIP)) and row["room"] == pytest.approx(15 / 105)


def test_touching_the_low_is_not_below_it_and_the_day_low_does_not_count() -> None:
    assert bought(frame(shaped({T0 + 8: 90.0}), spread=0.2))["fate"] == stops.HELD


def test_the_average_sells_only_at_the_end_of_a_week() -> None:
    close = np.append(np.linspace(50, 100, T0 + 4), np.full(N - T0 - 4, 80.0))  # falls on a Wednesday, far above the stop
    made = stock(frame(close))
    row = rules.play(made, FUND, T0, 40.0)
    assert (row["fate"], row["exit"]) == (stops.SOLD, T0 + 6)  # decided at Friday's close
    daily = rules.play(made, FUND, T0, 40.0, rules.DAILY)
    assert daily["exit"] == T0 + 5


def test_waiting_for_a_purchase() -> None:
    locked = range(T0 + 1, T0 + 5)
    assert bought(frame(FLAT, one_price=locked))["entry"] == T0 + 5
    never = bought(frame(FLAT, one_price=range(T0 + 1, T0 + 6)))
    assert (never["fate"], never["free"]) == (stops.NO_BUY, T0 + 5) and math.isnan(never["ahead"])
    assert bought(frame(shaped({T0 + 2: 89.0}), one_price=locked))["fate"] == stops.CANCELLED  # closed below while waiting
    opened = FLAT.copy()
    opened[T0 + 1] = 89.9
    assert bought(frame(FLAT, opened))["fate"] == stops.CANCELLED  # opened below
    opened[T0 + 1] = 90.0
    assert bought(frame(FLAT, opened))["entry"] == T0 + 1


def test_a_sale_waits_for_the_first_open_that_trades() -> None:
    close = shaped({T0 + 8: 80.0})
    assert bought(frame(close, one_price=range(T0 + 9, T0 + 60)))["exit"] == T0 + 60


def test_prices_that_do_not_connect_have_no_result() -> None:
    assert bought(frame(FLAT, jump=[T0 + 1]))["fate"] == stops.JUMPED
    row = bought(frame(shaped({T0 + 8: 80.0}), one_price=[T0 + 9], jump=[T0 + 10]))
    assert (row["fate"], row["free"]) == (stops.JUMPED, T0 + 10) and math.isnan(row["gain"])


def test_what_is_still_held_and_what_stopped_trading() -> None:
    held = bought(frame(shaped({T0 + 20: 120.0})))
    assert (held["fate"], held["exit"], held["free"]) == (stops.HELD, N - 1, N) and held["gain"] == pytest.approx((120 * OUT - 100 * IN) / 10)
    gone = bought(frame(shaped({T0 + 20: 120.0}), gone=range(N - 30, N)))
    assert (gone["fate"], gone["exit"]) == (stops.GONE, N - 31) and gone["gain"] == pytest.approx(held["gain"])
    assert gone["zero"] == pytest.approx(-100 * IN / 10 * FUND_TRIP) and held["zero"] == held["ahead"]


def test_the_fund_without_a_price_leaves_the_result_unknown() -> None:
    fund = trades.fund_prices(frame(50.0, gone=[T0 + 9]))
    row = bought(frame(shaped({T0 + 8: 89.0})), fund=fund)
    assert row["fate"] == stops.SOLD and math.isnan(row["ahead"]) and np.isfinite(row["gain"])


def test_held_a_year_ignores_the_stop() -> None:
    row = bought(frame(shaped({T0 + 8: 70.0, T0 + 100: 95.0})), sell_after=T0 + 260)
    assert (row["fate"], row["exit"]) == (stops.SOLD, T0 + 261) and row["gain"] == pytest.approx((95 * OUT - 100 * IN) / 10)


# --- the sizing program of the draft finds the same signals and sales -------------------------------------------------


def load(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("name", ["weekly", "daily"])
def test_the_same_signals_and_sales_as_the_sizing_program(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    sizing = load(ROOT / "tasks/20261231-small-loss-big-win/what_would_show.py")
    monkeypatch.setattr(sizing, "STOCKS", 12)
    monkeypatch.setattr(sizing, "YEARS", 4)
    past = sizing.market(np.random.default_rng(8), 0.12, 0.25, 0.4)
    days = pd.bdate_range("2016-01-04", periods=len(past.close))
    speed, ours = (sizing.WEEKLY, rules.WEEKLY) if name == "weekly" else (sizing.DAILY, rules.DAILY)
    want = sizing.signals(past, speed)
    bar, code = np.nonzero(want.event)
    played = sizing.play(past, want, speed, bar, code, want.risk[bar, code])
    fund = market.Prices(*(past.fund_open, past.fund_close, past.fund_open, past.fund_close), *(np.full(len(days), flag) for flag in (True, True, False)))
    sold = 0
    for column in range(12):
        table = pd.DataFrame({key.capitalize(): getattr(past, key)[:, column] for key in ("open", "high", "low", "close")}, index=days)
        table = table.assign(VolumeLots=past.volume[:, column], RawClose=table["Close"], Quality=True, quality_reason=None)
        made = rules.read_bars(str(column), table, np.ones(len(days)), {}, days)
        bars = made.bars[name]
        ends = (bar[code == column] + 1) * speed.bar - 1
        assert bars.day[bars.event].tolist() == ends[ends < len(days) - 1].tolist()
        for start, end, risk in zip(played.start[played.stock == column], played.end[played.stock == column], played.risk[played.stock == column], strict=True):
            row = rules.play(made, fund, int(start) - 1, made.prices.close[start - 1] * (1 - risk), ours)
            if row["fate"] == stops.SOLD and row["entry"] == start:  # the sizing program buys at once and sells the last holdings at an open
                sold += 1
                assert row["exit"] == end
    assert sold > 20


# --- across stocks ------------------------------------------------------------------------------------------------------


def rows(*given: tuple[Any, ...]) -> pd.DataFrame:
    return pd.DataFrame(given, columns=pd.Index(["day", "code", "turnover", "trend", "event", "close", "low", "noise"]))


def test_thirds_are_made_each_day_and_an_unknown_one_is_in_none() -> None:
    told = purchases.add_thirds(
        rows(*((T0, str(code), rate, True, True, 100.0, 90.0, 0.1) for code, rate in zip("7654321", (1, 1, 2, 3, 4, 5, math.nan)))), True
    )
    assert dict(zip(told["code"], told["tier"], strict=True)) == {
        "7": "cold", "6": "cold", "5": "middle", "4": "middle", "3": "hot", "2": "hot", "1": "unknown",
    }  # fmt: skip
    five = purchases.add_thirds(rows(*((T0, str(code), 1.0, True, True, 100.0, 90.0, 0.1) for code in range(5))), True)
    assert five["tier"].tolist() == ["cold", "cold", "middle", "middle", "hot"]  # equal rates: the smaller code first
    assert set(purchases.add_thirds(five, False)["tier"]) == {"all"}


def world(tables: dict[str, pd.DataFrame]) -> dict[str, rules.Stock]:
    made = {code: stock(table, code) for code, table in tables.items()}
    return {code: rules.Stock(code, one.prices, {name: np.zeros(N, dtype=np.bool_) for name in one.below}, one.bars) for code, one in made.items()}


def test_a_stock_held_is_not_bought_again() -> None:
    stocks = world({"1": frame(shaped({T0 + 12: 80.0}))})  # sold at the open of T0+13
    signals = [(day, "1", 1.0, True, True, 100.0, 90.0, 0.1) for day in (T0, T0 + 5, T0 + 13)] + [(T0 + 13, "2", 1.0, True, True, 100.0, 90.0, 0.1)]
    table = purchases.bought(rows(*signals).assign(tier=["hot"] * 3 + ["cold"]), stocks, FUND, DAYS, ("hot",))
    assert table["fate"].tolist() == [stops.SOLD, purchases.SKIPPED, stops.CANCELLED]
    assert table["month"].tolist() == [201707, 201707, 201708] and table["risk"].iloc[0] == pytest.approx(0.1)


def test_look_alikes_are_the_nearest_and_go_their_own_way() -> None:
    falls = frame(shaped({T0 + 3: 85.0}))
    stocks = world({"1": frame(FLAT), "2": falls, "3": falls, "4": frame(FLAT), "5": falls, "6": falls, "7": frame(FLAT * 2), "8": falls, "9": frame(FLAT)})
    given = [(T0, "1", 1.0, True, True, 100.0, 90.0, 0.10)]
    given += [
        (T0, code, 1.0, True, False, 100.0, math.nan, noise) for code, noise in (("2", 0.11), ("3", 0.09), ("4", 0.12), ("5", 0.13), ("6", 0.13), ("8", 0.13))
    ]
    given += [(T0, "9", 1.0, False, False, 100.0, math.nan, 0.10), (T0, "7", 1.0, True, True, 200.0, 180.0, 0.10)]  # no trend; its own signal
    table = rows(*given).assign(tier="hot")
    main = purchases.bought(table.loc[table["code"].eq("1")], stocks, FUND, DAYS, ("hot",))
    beside = purchases.look_alikes(main, table, stocks, FUND, ("hot",))
    one, other = (rules.play(stocks[code], FUND, T0, 90.0)["ahead"] for code in ("2", "4"))
    assert beside.iloc[0] == pytest.approx((4 * one + other) / 5)  # 2, 3, 4, 5, 6: not 8, equally far with a larger code
    few = table.loc[table["code"].isin(["1", "2", "4", "9"])]
    assert np.isnan(purchases.look_alikes(main, few, stocks, FUND, ("hot",)).iloc[0])


def test_the_last_signal_has_a_year_of_weeks_after_it() -> None:
    ends = np.flatnonzero(bars.week_ends(DAYS))
    last = purchases.last_signal(DAYS)
    assert (ends > last).sum() == 52 and ends[np.searchsorted(ends, last) + 52] + 1 < N


def test_a_whole_invented_market_adds_up() -> None:
    fund = trades.fund_prices(frame(path(1, 0.008, 0.0003)))
    stocks = {}
    for seed in range(60):
        code = str(1000 + seed)
        table = frame(path(seed + 10, 0.018, 0.0015), volume=np.random.default_rng(seed).lognormal(7, 0.4, N))
        stocks[code] = stock(table, code, shares={} if seed == 0 else {year: 10_000_000 * (seed + 1) for year in range(2015, 2020)})
    found = purchases.everything(stocks, fund, DAYS, True)
    main, told = found["main"], summary.summarize(found)
    fates = told["P1"]["fates"]
    assert fates["signals"] == sum(fates[name] for name in (purchases.SKIPPED, *stops.FATES)) > 50
    assert fates["compared"] + fates["fund_missing"] == sum(fates[name] for name in stops.PRICED)
    assert "1000" not in set(main["code"]) and found["without_share_count"]["stock_weeks"] > 0 and set(main["tier"]) == {"middle", "hot"}
    assert main["beside"].notna().any() and main["held"].notna().any() and set(told["P5"]) >= {"cold", "middle", "hot"}
    assert told["headline"]["answer"] == summary.UNCLEAR and told["headline"]["reasons"] == [summary.FEW]
    simple = purchases.everything(stocks, fund, DAYS, False)
    assert simple["thirds"] is None and summary.summarize(simple)["P5"] is None and "1000" in set(simple["main"]["code"])


# --- the agreed words -----------------------------------------------------------------------------------------------------


def made_up(mean: float, spread: float, beside: float = 0.0, matched: float = 1.0) -> pd.DataFrame:
    """1,200 purchases over 12 years; every second year is `spread` above `mean`, the others below."""
    size = 1200
    year = 2011 + np.arange(size) % 12
    ahead = mean + np.where(year % 2, spread, -spread) + np.array([1.8, -0.6, -0.6, -0.6])[np.arange(size) // 12 % 4]
    return pd.DataFrame({
        "code": [str(k % 90) for k in range(size)], "year": year, "month": year * 100 + 1, "t0": 0, "entry": 1, "exit": 11, "fate": stops.SOLD,
        "gain": ahead, "ahead": ahead, "points": 15 * ahead, "zero": ahead, "room": 0.15, "risk": 0.14, "tier": "hot", "held": ahead - 0.1,
        "beside": np.where(np.arange(size) < matched * size, beside, np.nan),
    })  # fmt: skip


def test_the_three_answers() -> None:
    assert summary.reading(made_up(0.2, 0.05)) == (summary.HOLDS, ())
    assert summary.reading(made_up(-0.05, 0.05)) == (summary.FAILS, ())
    assert summary.reading(made_up(0.2, 0.5)) == (summary.UNCLEAR, (summary.WIDE,))
    assert summary.reading(made_up(0.08, 0.05)) == (summary.UNCLEAR, (summary.SMALL,))
    assert summary.reading(made_up(0.2, 0.05, beside=0.3)) == (summary.UNCLEAR, (summary.NO_BETTER,))
    assert summary.reading(made_up(0.2, 0.05, matched=0.49)) == (summary.UNCLEAR, (summary.THIN,))
    assert summary.reading(made_up(-0.05, 0.05, matched=0.1)) == (summary.FAILS, ())
    assert summary.reading(made_up(0.2, 0.05).head(299)) == (summary.UNCLEAR, (summary.FEW,))


def told(table: pd.DataFrame) -> dict[str, Any]:
    found = {"main": table, "thirds": None, "daily": table, "liquid_stock_weeks": 1, "without_share_count": {"stock_weeks": 0, "signals": 0}}
    return summary.summarize(found)


def test_the_headlines_carry_the_own_result_beside_the_fund() -> None:
    own = "，4.0 次賺一次，賺的平均 +2.00 元、賠的平均 −0.40 元"
    holds = told(made_up(0.2, 0.0))["headline"]["text"]
    assert holds.startswith("週線回檔站回就買、停在回檔低點、跌破 20 週均線才賣，過去每冒 1 元，扣成本後比同期 0050 多拿 0.20 元（範圍 +0.20 到 +0.20），")
    assert "比同一週長得像的股票多 0.20 元；自己平均賺賠 +0.20 元" + own in holds and holds.endswith("值得等新資料確認，還不能照著買。")
    losing = made_up(0.2, 0.0)
    losing["gain"] -= 0.5
    assert "多拿 0.20 元" in told(losing)["headline"]["text"] and "自己平均賺賠 −0.30 元" in told(losing)["headline"]["text"]
    assert told(made_up(-0.05, 0.05))["headline"]["text"].startswith("照這套規則買賣，沒有贏到有用的程度：每冒 1 元，扣成本後比同期 0050 差 −0.05 元")
    thin = told(made_up(0.2, 0.5, matched=0.1))["headline"]["text"]
    assert thin.startswith("分不出來：每冒 1 元比同期 0050 差 +0.20 元") and "，範圍太寬／長得像的配不到一半；自己平均" in thin


def test_a_range_of_two_groups_is_wider_when_a_year_moves_them_apart() -> None:
    hot, cold = made_up(0.3, 0.1), made_up(0.0, 0.1).assign(tier="cold")
    together = summary.difference(hot, cold)  # the same good and bad years in both: they cancel
    apart = summary.difference(hot, made_up(0.0, -0.1))
    assert together["mean"] == pytest.approx(0.3) == apart["mean"]
    assert together["low"] == pytest.approx(0.3) and apart["low"] is not None and apart["low"] < 0.2
    middle = made_up(0.1, 0.1).assign(tier="middle")
    assert summary.thirds(pd.concat([hot, middle, cold], ignore_index=True))["cold_is_worse"]
    assert not summary.thirds(pd.concat([hot, middle, cold.assign(ahead=cold["ahead"] + 0.25)], ignore_index=True))["cold_is_worse"]


def test_the_range_is_the_shared_one() -> None:
    table = made_up(0.2, 0.3)
    want = compare.average(table.assign(gap=table["ahead"]))
    assert told(table)["P1"]["ahead"] == {"mean": want.mean, "low": want.low, "high": want.high}


# --- the runner -----------------------------------------------------------------------------------------------------------


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args], cwd=root, check=True, capture_output=True)


def _shares_db(path: Path, codes: list[str], years: range, skip: str = "") -> None:
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE issued_shares (market TEXT, code TEXT, date TEXT, name TEXT, shares INTEGER, source TEXT, fetched_at TEXT)")
        for year in years:
            for k, code in enumerate(codes):
                place = "TWSE" if k % 2 else "TPEx"
                if f"{place} {year}" != skip:
                    conn.execute("INSERT INTO issued_shares VALUES (?, ?, ?, '', ?, '', '')", (place, code, f"{year}-12-31", 10_000_000 * (k + 1)))


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """The runner on a repository, a calendar and twelve stocks of its own."""
    module = load(ROOT / "tasks/20261231-small-loss-big-win/run.py")
    root = tmp_path / "repo"
    for name in (summary.STUDY.registration, *summary.STUDY.programs):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(name, encoding="utf-8")
    (root / steps.REGISTRY).parent.mkdir(parents=True, exist_ok=True)
    (root / steps.REGISTRY).write_text(json.dumps({"schema_version": "research-registry.v1", "history_complete": False, "events": []}), encoding="utf-8")
    _git(root, "init", "-b", "task")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "merged")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    codes = [str(1000 + seed) for seed in range(12)]

    def read(code: str, basis: str, generation: str, cutoff: str, days: pd.DatetimeIndex) -> tuple[pd.DataFrame, dict[str, Any]]:
        assert (generation, cutoff) == ("g1", "2026-10-12") and days.equals(DAYS)
        table = frame(path(1, 0.008, 0.0003)) if code == "0050" else frame(path(int(code), 0.018, 0.0015), volume=3000.0)
        return table.assign(restatement_factor=1.0), {"generation": generation, "basis": basis}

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


def test_from_check_to_the_result(runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, out = runner.REPO_ROOT, tmp_path / "result"
    assert list(runner.share_years()) == [2016, 2017]  # the last signal of these 160 weeks is early in 2018
    with pytest.raises(steps.StudyStop, match="--without-shares"):
        runner.run_exposure("g1", "one", False)
    _shares_db(tmp_path / "issued_shares.sqlite", list(runner.market.codes()), range(2016, 2018))
    checked = runner.run_check()
    assert checked["share_counts_missing"] == [] and checked["stocks_of_the_universe_with_a_count"] == {2016: 12, 2017: 12}
    with pytest.raises(steps.StudyStop, match="cannot be had"):
        runner.run_exposure("g1", "one", True)
    with pytest.raises(steps.StudyStop, match="before the results are made"):
        runner.run_study("g1", "one", 1, out, False)
    registry = json.loads((root / steps.REGISTRY).read_text(encoding="utf-8"))
    registry["events"].append(runner.run_exposure("g1", "one", False))
    (root / steps.REGISTRY).write_text(json.dumps(registry), encoding="utf-8")
    with pytest.raises(steps.StudyStop, match="uncommitted changes"):
        runner.run_study("g1", "one", 1, out, False)
    _git(root, "commit", "-am", "exposure")
    with pytest.raises(steps.StudyStop, match="before the results are made"):
        runner.run_study("g1", "two", 1, out, False)
    with monkeypatch.context() as patch:  # registered with share counts, the file then lost: the other population is not this run's
        patch.setattr(runner, "shares_file", lambda: tmp_path / "lost.sqlite")
        with pytest.raises(steps.StudyStop, match="for these options"):
            runner.run_study("g1", "one", 1, out, True)
    found = runner.run_study("g1", "one", 1, out, False)
    kept = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert kept["headline"] == found["headline"] and kept["turnover_used"] and kept["stocks_read"] == 12 and kept["P5"]
    receipt = json.loads((out / "run_receipt.json").read_text(encoding="utf-8"))
    assert set(receipt["results"]) == {"summary", "main", "thirds", "daily"} and "code_drift" not in receipt
    assert len(pd.read_parquet(out / "main.parquet")) == kept["P1"]["fates"]["signals"] > 0
    with pytest.raises(steps.RedoStep, match="new folder"):
        runner.run_study("g1", "one", 1, out, False)


def test_one_market_year_without_counts_is_the_fallback_and_is_said(runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _shares_db(tmp_path / "issued_shares.sqlite", list(runner.market.codes()), range(2016, 2018), skip="TWSE 2016")
    assert runner.run_check()["share_counts_missing"] == ["TWSE 2016"]
    event, registry = runner.run_exposure("g1", "one", True), runner.REPO_ROOT / steps.REGISTRY
    assert "P5 is not made" in event["note"]
    registry.write_text(json.dumps({**json.loads(registry.read_text(encoding="utf-8")), "events": [event]}), encoding="utf-8")
    _git(runner.REPO_ROOT, "commit", "-am", "exposure")
    with pytest.raises(steps.StudyStop, match="for these options"):  # the counts arrived later
        runner.run_study("g1", "one", 1, tmp_path / "result", False)
    assert runner.run_study("g1", "one", 1, tmp_path / "result", True)["headline"] and not (tmp_path / "result/thirds.parquet").exists()


def test_the_registration_names_files_that_exist() -> None:
    assert all((ROOT / name).is_file() for name in (summary.STUDY.registration, *summary.STUDY.programs))
