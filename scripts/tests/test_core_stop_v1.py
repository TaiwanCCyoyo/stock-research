"""Hand-made purchases, stops, blocked days, gaps and lost doublers of the CORE stop study; invented prices only."""

from __future__ import annotations

import importlib.util
import json
import math
import subprocess
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
import pytest

from research_core import core_stop_summary_v1 as report
from research_core import core_stop_trades_v1 as trades
from research_core import lei_bottom_v1 as lei
from research_core import momentum_only_v1 as mo
from research_core import study_steps_v1 as steps
from research_core.core_stop_study_v1 import STUDY

REPO = Path(__file__).resolve().parents[2]
N, T0 = 400, 80
CAL = pd.bdate_range("2016-01-04", periods=N)
E1, LAST = T0 + 1, T0 + 252  # the first open after t0, the last close watched
X = LAST + 1  # the usual last sale
ROUND_TRIP = (1 - 0.001) * (1 - 0.001425 - 0.003) / ((1 + 0.001) * (1 + 0.001425))
FUND_TRIP = (1 - 0.001) * (1 - 0.001425 - 0.001) / ((1 + 0.001) * (1 + 0.001425))

Days = dict[int, float]


def frame(
    close: Days | None = None, opened: Days | None = None, *, one_price: tuple[int, ...] = (), gone: tuple[int, ...] = (), flat: float = 100.0,
    reason: dict[int, str] | None = None, calendar: pd.DatetimeIndex = CAL,
) -> pd.DataFrame:  # fmt: skip
    """A stock that stands at `flat` except on the days given; an open equals its close unless given."""
    c = np.full(len(calendar), flat)
    for day, value in (close or {}).items():
        c[day] = value
    o = c.copy()
    for day, value in (opened or {}).items():
        o[day] = value
    table = pd.DataFrame({"Open": o, "High": np.maximum(o, c) * 1.01, "Low": np.minimum(o, c) * 0.99, "Close": c}, index=calendar)
    for day in one_price:
        table.iloc[day] = c[day]
    table = table.assign(VolumeLots=5000.0, RawClose=c, Turnover=c * 5000.0, Quality=True, quality_reason=None)
    table["quality_reason"] = table["quality_reason"].astype(object)
    for day in (*gone, *(reason or {})):
        table.iloc[day, table.columns.get_indexer(["Open", "High", "Low", "Close"])] = np.nan
        table.iloc[day, table.columns.get_loc("Quality")] = False
        table.iloc[day, table.columns.get_loc("quality_reason")] = (reason or {}).get(day, "missing_official_quote")
    return table


FUND = frame(flat=50.0)


def prices(stock: pd.DataFrame, fund: pd.DataFrame = FUND) -> trades.Prices:
    return trades.stock_prices("1101", stock, trades.fund_opens(fund))


def run(stock: pd.DataFrame, fund: pd.DataFrame = FUND, rules: trades.Rules = trades.MAIN) -> dict[str, Any]:
    return trades.evaluate(prices(stock, fund), T0, rules)


def span(start: int, stop: int, value: float) -> Days:
    return dict.fromkeys(range(start, stop + 1), value)


def climb(day: int, stop: int = N - 1) -> Days:
    """100 doubles at the close of `day` and stays; in steps no larger than what counts as an unexplained jump."""
    return {day - 2: 130.0, day - 1: 165.0, **span(day, stop, 200.0)}


# --- buying, holding, costs ---------------------------------------------------------------------------------------------------


def test_a_year_at_one_price_costs_one_round_trip_and_no_stop_acts() -> None:
    row = run(frame())
    assert (row["status"], row["entry"], row["exit"], row["doubled"]) == ("complete", E1, X, -1)
    assert row["hold"] == pytest.approx(ROUND_TRIP) and row["fund"] == pytest.approx(FUND_TRIP)
    assert ROUND_TRIP - 1 == pytest.approx(-0.00782, abs=1e-5) and FUND_TRIP - 1 == pytest.approx(-0.00583, abs=1e-5)
    for stop in trades.STOPS:
        assert (row[f"{stop}_state"], row[f"{stop}_day"], row[stop], row[f"{stop}_fund"]) == ("held", X, row["hold"], row["hold"])
    assert trades.growth(102.0, 89.0) - 1 == lei.net_return(102.0, 89.0)  # the costs of the study this one borrows from


def test_the_drafts_example_buys_at_102_sees_90_and_sells_at_89() -> None:
    row = run(frame({T0 + 9: 90.0}, {E1: 102.0, T0 + 10: 89.0}))
    assert (row["S02_state"], row["S02_signal"], row["S02_day"]) == ("sold", T0 + 9, T0 + 10)  # exactly a tenth below t0's close is enough
    assert row["S02"] == pytest.approx(89 / 102 * ROUND_TRIP) and row["hold"] == pytest.approx(100 / 102 * ROUND_TRIP)
    assert row["S02"] - 1 < -0.13  # the line is a signal, not the most that can be lost
    assert row["S11_state"] == "held"


def test_nothing_bought_in_five_sessions_is_no_trade_for_any_group() -> None:
    up = {T0 + k: 100 * 1.1**k for k in range(1, 6)}
    row = run(frame({**up, **span(T0 + 6, N - 1, up[T0 + 5])}, one_price=tuple(up)))
    assert row["status"] == "no_buy" and row["first_block"] == "limit_up"
    assert all(math.isnan(row[name]) for name in ("hold", "fund", *trades.STOPS)) and not any(row[f"{s}_state"] for s in trades.STOPS)
    late = run(frame({**{k: v for k, v in up.items() if k < T0 + 5}, **span(T0 + 5, N - 1, 150.0)}, one_price=tuple(up)[:4]))
    assert late["entry"] == T0 + 5 and late["exit"] == X and late["hold"] == pytest.approx(ROUND_TRIP)  # late, but the same last sale


def test_a_close_below_the_line_before_the_purchase_stops_nothing() -> None:
    early = run(frame({E1: 89.0}, one_price=(E1,)))  # no range on t0+1: bought on t0+2 at 100, closing at 100
    assert early["entry"] == T0 + 2 and early["S02_state"] == early["S05_state"] == "held"
    same_day = run(frame({E1: 89.0, T0 + 2: 89.0}, {T0 + 2: 95.0, T0 + 3: 88.0}, one_price=(E1,)))
    assert (same_day["entry"], same_day["S02_signal"], same_day["S02_day"]) == (T0 + 2, T0 + 2, T0 + 3)  # the day of the purchase counts
    assert same_day["S02"] == pytest.approx(88 / 95 * ROUND_TRIP)


# --- selling ------------------------------------------------------------------------------------------------------------------


def test_locked_days_after_a_signal_wait_for_the_first_day_with_a_range() -> None:
    fall = {T0 + 20: 90.0, T0 + 21: 81.0, T0 + 22: 72.9, T0 + 23: 66.0}
    row = run(frame({**fall, **span(T0 + 24, N - 1, 66.0)}, {T0 + 23: 65.7}, one_price=(T0 + 21, T0 + 22)))
    assert (row["S02_day"], row["S02_block"]) == (T0 + 23, "limit_down") and row["S02"] == pytest.approx(65.7 / 100 * ROUND_TRIP)
    assert (row["S11_signal"], row["S11_day"]) == (T0 + 22, T0 + 23)  # 81 is not a fifth below 100, 72.9 is


def test_a_stop_that_never_gets_out_before_the_last_day_is_the_hold() -> None:
    down = span(T0 + 20, LAST, 85.0)
    row = run(frame({**down, **span(X, N - 1, 80.0)}, one_price=tuple(range(T0 + 21, X))))
    assert (row["S02_state"], row["S02_signal"], row["S02_day"], row["S02"]) == ("held", T0 + 20, X, row["hold"])
    last_day = run(frame({LAST: 90.0}))
    assert last_day["S02_state"] == "held" and last_day["S02_signal"] == LAST  # its first open is the hold's own last sale


def test_a_hold_that_cannot_be_sold_keeps_the_known_money_of_an_early_stop() -> None:
    row = run(frame({T0 + 30: 89.0}, {T0 + 31: 88.0}, gone=tuple(range(X, N))))
    assert row["status"] == "unsettled" and math.isnan(row["hold"]) and row["exit"] == -1 and row["final_block"] == "no_quote"
    assert row["S02_state"] == "sold" and row["S02"] == pytest.approx(0.88 * ROUND_TRIP) and math.isnan(row["S02_fund"])
    assert row["S11_state"] == "unsettled" and math.isnan(row["S11"]) and row["last_close"] == pytest.approx(ROUND_TRIP)
    just = run(frame(gone=tuple(range(X, X + 19))))
    assert just["status"] == "complete" and just["exit"] == X + 19  # the twentieth session still counts
    assert run(frame(gone=tuple(range(X, X + 20))))["status"] == "unsettled"


# --- the lines ----------------------------------------------------------------------------------------------------------------


def test_each_stop_uses_its_own_line() -> None:
    slow = run(frame({T0 + 29: 125.0, **span(T0 + 30, T0 + 39, 150.0), T0 + 40: 121.0, T0 + 41: 120.0}, {T0 + 42: 119.0}))
    assert slow["S11_signal"] == T0 + 41 and slow["S11"] == pytest.approx(1.19 * ROUND_TRIP)  # 0.8 x 150, touched; a stop can win
    assert slow["S02_state"] == "held"
    average = (59 * 100 + 99) / 60
    dip = run(frame({T0 + 50: 99.0}))
    assert 99 < average and dip["S05_signal"] == T0 + 50 and dip["S02_state"] == dip["S11_state"] == "held"
    before = run(frame({E1: 130.0, T0 + 10: 103.9}, one_price=(E1,)))
    assert before["entry"] == T0 + 2 and before["S11_signal"] == T0 + 2  # the high of t0+1 counts, though it was before the purchase


def test_a_day_without_a_close_decides_nothing_and_unknown_averages_are_unknown() -> None:
    gap = frame({T0 + 41: 89.0}, gone=(T0 + 40,))
    row = run(gap)
    assert row["S02_signal"] == T0 + 41 and row["S05_state"] == "unknown" and row["status"] == "undecided" and math.isnan(row["S05"])
    assert row["hold"] == pytest.approx(ROUND_TRIP)
    assert run(frame({T0 + 30: 99.0}, gone=(T0 + 40,)))["status"] == "complete"  # S05 had sold before the gap
    strict = run(gap, rules=trades.CHECKS["missing_is_unknown"])
    assert strict["S02_state"] == strict["S11_state"] == "unknown"


# --- doubling -----------------------------------------------------------------------------------------------------------------


def test_a_sale_on_the_doubling_day_is_early_and_one_the_day_after_is_not() -> None:
    """The open comes before the close: sold in the morning, doubled in the afternoon."""
    hit = T0 + 60
    row = run(frame({**climb(hit), hit - 3: 95.0, hit - 4: 90.0}, {hit: 166.0}, one_price=(hit - 3, hit - 2, hit - 1)))
    assert (row["doubled"], row["S02_day"], row["S02_early"], row["S11_early"]) == (hit, hit, 1.0, 0.0)
    old = {**span(0, T0 - 1, 1000.0), T0: 100.0, **climb(T0 + 3)}
    both = run(frame(old, one_price=(E1, T0 + 2)))  # the close of T0+3 doubles and is below SMA60
    assert (both["doubled"], both["S05_signal"], both["S05_day"], both["S05_early"]) == (T0 + 3, T0 + 3, T0 + 4, 0.0)


def test_doubling_needs_the_purchase_and_the_year() -> None:
    before = run(frame(climb(T0 + 3), one_price=(T0 + 1, T0 + 2, T0 + 3)))
    assert before["doubled"] == T0 + 3 < before["entry"] and math.isnan(before["S02_early"])
    assert run(frame(climb(LAST)))["doubled"] == LAST and run(frame(climb(X)))["doubled"] == -1
    dear = frame(climb(T0 + 50), {E1: 110.0})
    assert run(dear)["doubled"] == T0 + 50 and run(dear, rules=trades.CHECKS["target_from_purchase"])["doubled"] == -1


def test_an_unknown_stop_is_no_lost_doubler_when_the_doubling_came_first() -> None:
    first = run(frame(climb(T0 + 30), gone=(T0 + 40,)))
    assert first["S05_state"] == "unknown" and first["S05_early"] == 0.0
    later = run(frame(climb(T0 + 50), gone=(T0 + 40,)))
    assert later["S05_state"] == "unknown" and math.isnan(later["S05_early"])


# --- price levels, limits, 0050 -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("marked", [True, False])
def test_an_unexplained_level_change_ends_what_can_be_known(marked: bool) -> None:
    """A missed capital change would otherwise read as a year's gain: marked by the shared check, or hidden behind a gap."""
    level = {T0 + 30: 89.0, **span(T0 + 101, N - 1, 1000.0)}
    row = run(frame(level, gone=() if marked else (T0 + 100,), reason={T0 + 100: "unexplained_adjusted_jump"} if marked else None))
    assert row["status"] == "jump" and math.isnan(row["hold"]) and row["doubled"] == -1
    assert row["S02_state"] == "sold" and row["S11_state"] == "unknown"
    after = run(frame(span(X + 2, N - 1, 1000.0)))
    assert after["status"] == "complete"  # after the last sale it does not matter
    assert run(frame(span(T0 + 2, N - 1, 1000.0), one_price=(E1,)))["status"] == "jump"  # before anything was bought


def test_blocked_days_are_named_by_the_limit_of_their_time() -> None:
    for start, step in (("2012-01-02", 1.07), ("2016-01-04", 1.10)):
        calendar = pd.bdate_range(start, periods=N)
        stock = frame({E1: 100 * step - 0.3, T0 + 2: 100.0}, one_price=(E1,), calendar=calendar)
        assert trades.stock_prices("1101", stock, trades.fund_opens(FUND)).blocked(E1) == "limit_up"
    assert prices(frame({E1: 107.0}, one_price=(E1,))).blocked(E1) == "one_price"
    assert prices(frame({E1: 90.1}, one_price=(E1,))).blocked(E1) == "limit_down"
    assert prices(frame(gone=(E1,))).blocked(E1) == "no_quote" and prices(frame()).blocked(E1) == ""


def test_money_moved_to_0050_pays_one_more_round_trip_and_waits_for_an_open() -> None:
    stock = frame({T0 + 30: 89.0}, {T0 + 31: 88.0})
    rising = {T0 + 31: 52.0, T0 + 32: 54.0, X: 60.0}
    row = run(stock, frame(rising, flat=50.0))
    assert row["S02_fund"] == pytest.approx(0.88 * ROUND_TRIP * 60 / 52 * FUND_TRIP) and row["fund"] == pytest.approx(60 / 50 * FUND_TRIP)
    waits = pytest.approx(0.88 * ROUND_TRIP * 60 / 54 * FUND_TRIP)
    assert run(stock, frame(rising, flat=50.0, gone=(T0 + 31,)))["S02_fund"] == waits
    assert run(stock, frame(rising, flat=50.0), trades.CHECKS["fund_next_open"])["S02_fund"] == waits
    for last in (X, X + 1):  # never moved: cash, also when 0050 has no open on the last day either
        assert run(stock, frame(rising, flat=50.0, gone=tuple(range(T0 + 31, last))))["S02_fund"] == row["S02"]
    assert math.isnan(run(stock, frame(rising, flat=50.0, gone=(X,)))["S02_fund"])  # bought, and its last open is unknown
    with pytest.raises(ValueError, match="split"):
        trades.fund_opens(frame(span(T0 + 50, N - 1, 12.5), flat=50.0, gone=tuple(range(T0 + 45, T0 + 50))))
    for missing in (E1, X):
        gap = run(stock, frame(flat=50.0, gone=(missing,)))
        assert gap["status"] == "complete" and math.isnan(gap["fund"])  # 0050's gaps never choose the sample


def test_the_checks_change_one_rule_each() -> None:
    locked = frame({T0 + 20: 90.0, T0 + 21: 81.0, **span(T0 + 22, N - 1, 81.0)}, one_price=(T0 + 21,))
    m7 = run(locked, rules=trades.CHECKS["m7_fills"])
    assert m7["S02_day"] == T0 + 21 and m7["S02"] == pytest.approx(0.81 * ROUND_TRIP)  # a locked day trades there
    waits = run(frame({T0 + 20: 90.0}, gone=tuple(range(T0 + 21, T0 + 26))), rules=trades.CHECKS["m7_fills"])
    assert waits["S02_state"] == "unknown" and waits["status"] == "undecided"  # and waiting ends after five sessions
    dearer = run(frame(), rules=trades.CHECKS["slippage_high"])
    assert dearer["hold"] == pytest.approx(ROUND_TRIP * (0.997 / 1.003) / (0.999 / 1.001))


# --- against a slow, separate reading of the registration -----------------------------------------------------------------------


def _slowly(p: trades.Prices, t0: int, stop: str) -> tuple[int, int, str, float]:
    """(purchase, last sale, how the stop ended, its money) by walking the calendar one day at a time."""
    o, c, last_day = p.bars.open, p.bars.close, t0 + 272
    for day in range(t0 + 1, t0 + 273):
        if p.jumps[day]:
            last_day = day - 1
            break
    trades_on = [d for d in range(t0 + 1, last_day + 1) if p.bars.valid[d] and p.bars.high[d] > p.bars.low[d]]
    entry = next((d for d in trades_on if d <= t0 + 5), -1)
    if entry < 0:
        return -1, -1, "", math.nan
    exit_ = next((d for d in trades_on if d > t0 + 252), -1)
    high, selling, state = c[t0], False, "waiting"
    for day in range(t0 + 1, last_day + 1):
        if day == exit_:
            return entry, exit_, "held", o[day] / o[entry] * ROUND_TRIP
        if selling and day in trades_on:
            return entry, exit_, "sold", o[day] / o[entry] * ROUND_TRIP
        if not p.bars.valid[day]:
            continue
        high = max(high, c[day])
        if day < entry or day > t0 + 252 or selling:
            continue
        if stop == "S05" and math.isnan(p.sma60[day]):
            return entry, exit_, "unknown", math.nan
        selling = {"S02": c[day] <= 0.9 * c[t0], "S05": c[day] < p.sma60[day], "S11": c[day] <= 0.8 * high}[stop]
        state = "waiting"
    assert state == "waiting" and exit_ < 0
    return entry, exit_, "unknown" if last_day < t0 + 272 else "unsettled", math.nan


def test_random_paths_agree_with_the_slow_reading() -> None:
    seen: dict[str, int] = {}
    for seed in range(120):
        rng = np.random.default_rng(seed)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.03, N)))
        stock = frame(dict(enumerate(close)), dict(enumerate(close * np.exp(rng.normal(0, 0.01, N)))), one_price=tuple(np.flatnonzero(rng.random(N) < 0.15)))
        lost = rng.random(N) < (0.004 if seed % 3 else 0.0)
        if seed % 5 == 0:
            lost[T0 + 240 :] |= rng.random(N - T0 - 240) < 0.9
        if seed % 7 == 0:
            stock.iloc[T0 + 100 + seed :, :4] *= 2
        lost[T0] = False
        stock.loc[lost, ["Open", "High", "Low", "Close"]] = np.nan
        p = prices(stock.assign(Quality=~lost))
        row = trades.evaluate(p, T0)
        for stop in trades.STOPS:
            entry, exit_, state, money = _slowly(p, T0, stop)
            assert (row["entry"], row["exit"], row[f"{stop}_state"]) == (entry, exit_, state), (seed, stop)
            assert row[stop] == pytest.approx(money, nan_ok=True)
        seen[row["status"]] = seen.get(row["status"], 0) + 1
    assert {"complete", "undecided", "unsettled", "jump"} <= set(seen)


# --- the events and the guard -----------------------------------------------------------------------------------------------------


def _strong(seed: int, calendar: pd.DatetimeIndex) -> pd.DataFrame:
    """A stock that runs up fast now and then, so that CORE days exist."""
    rng, n = np.random.default_rng(seed), len(calendar)
    drift = np.where((np.arange(n) // 120) % 3 == 1, 0.012, -0.004)
    close = 50 * np.exp(np.cumsum(drift + rng.normal(0, 0.02, n)))
    return frame(dict(enumerate(close)), dict(enumerate(close * np.exp(rng.normal(0, 0.005, n)))), calendar=calendar)


LONG = pd.bdate_range("2010-01-04", periods=1500)


def test_the_events_are_the_earlier_studys_cooled_core_days_and_know_no_future() -> None:
    first, last = trades.sample_days(LONG)
    assert mo.calendar_years(LONG)[first - 1 : first + 1].tolist() == [2010, 2011] and last + 272 == len(LONG) - 1
    stock = _strong(3, LONG)
    events, tally = trades.core_events("1101", stock)
    assert len(events) > 3 and tally["core_days"] >= len(events)
    close, t0 = stock["Close"], events["t0"].to_numpy()
    average, lowest = cast(pd.Series, close.rolling(240).mean()), cast(pd.Series, close.shift(1).rolling(250).min())
    assert (close.iloc[t0] >= 1.6 * average.iloc[t0]).all() and (close.iloc[t0] >= 2.5 * lowest.iloc[t0]).all()
    assert (np.diff(t0) > 20).all() and events["close0"].tolist() == close.iloc[t0].tolist()
    daily = mo.stock_daily("1101", stock)
    a, b = (daily.atoms[name] for name in trades.CORE)
    want = np.flatnonzero(mo.cooled(mo.set_members({"A1": a, "A2": b}, ("A1", "A2")), daily.eligible))
    assert t0.tolist() == [d for d in want if first <= d <= last]
    changed = stock.copy()
    changed.iloc[t0[2] + 1 :, :4] *= 0.5
    again, _ = trades.core_events("1101", changed)
    assert again["t0"].tolist()[:3] == t0.tolist()[:3]


def test_trades_need_the_permit_and_the_counted_prices() -> None:
    fund = trades.fund_opens(FUND)
    with pytest.raises(PermissionError):
        trades.trade_stock(cast(steps.OutcomePermit, None), "1101", frame(), [(T0, 100.0)], fund)
    permit = steps.OutcomePermit(STUDY, {}, (), pd.DataFrame(), (), REPO)
    with pytest.raises(steps.RedoStep, match="count again"):
        trades.trade_stock(permit, "1101", frame(), [(T0, 100.5)], fund)
    table = trades.trade_stock(permit, "1101", frame(), [(T0, 100.0)], fund)
    assert table["rules"].tolist() == ["main", *trades.CHECKS]


# --- what is told ------------------------------------------------------------------------------------------------------------------


def _told() -> pd.DataFrame:
    """Ten purchases: seven complete, one each unsettled, undecided and not bought."""
    fall = frame({T0 + 30: 89.0, **span(T0 + 31, N - 1, 88.0)})
    won = frame({T0 + 30: 89.0, **span(T0 + 31, T0 + 87, 88.0), T0 + 87: 110.0, **climb(T0 + 90)})  # stopped, then doubled
    kinds = {
        "1": frame(), "2": fall, "3": fall, "4": won, "5": won, "6": frame(span(T0 + 60, N - 1, 110.0)), "7": frame(),
        "8": frame({T0 + 30: 89.0}, gone=tuple(range(X, N))), "9": frame(gone=(T0 + 40,)), "10": frame(one_price=tuple(range(E1, T0 + 6))),
    }  # fmt: skip
    permit = steps.OutcomePermit(STUDY, {}, (), pd.DataFrame(), (), REPO)
    rows = [trades.trade_stock(permit, code, stock, [(T0, 100.0)], trades.fund_opens(FUND)) for code, stock in kinds.items()]
    return pd.concat(rows, ignore_index=True).assign(year=2016)


def test_every_event_has_one_line_and_unknown_ones_are_counted_once() -> None:
    table = _told()
    known = report.known_report(table.loc[table["rules"].eq("main")])
    assert known["rows"] == {"no_buy": 1, "jump": 0, "unsettled": 1, "undecided": 1, "complete": 7} and sum(known["rows"].values()) == known["events"] == 10
    assert known["not_known"] == {"events": 2, "share": 0.2, "limit": 0.1, "within_limit": False} and known["no_buy_first_open"] == {"one_price": 1}
    assert known["hold_and_stop_known"]["S02"]["hold unknown, stop known"] == 1 and known["hold_and_stop_known"]["S05"]["hold known, stop unknown"] == 1
    assert not any(word in json.dumps(known) for word in ("mean", "median", "net"))  # this part comes first and says nothing about money


def test_the_averages_by_hand() -> None:
    told = report.summarize(_told(), CAL)
    flat, low, high = (100 * (v * ROUND_TRIP - 1) for v in (1.0, 0.88, 2.0))
    hold = [flat, low, low, high, high, 100 * (1.1 * ROUND_TRIP - 1), flat]
    assert told["groups"]["hold"]["mean"] == pytest.approx(np.mean(hold)) and told["groups"]["hold"]["n"] == 7
    s02 = [flat, low, low, low, low, hold[5], flat]
    assert told["groups"]["S02"]["mean"] == pytest.approx(np.mean(s02)) and told["pairs"]["S02"]["mean"] == pytest.approx(np.mean(s02) - np.mean(hold))
    assert told["pairs"]["S02"]["share"]["stop_worse"] == pytest.approx(200 / 7) and told["pairs"]["S02"]["median"] == 0.0
    assert told["groups"]["hold"]["same_events_as_fund"]["mean_minus_fund"] == pytest.approx(np.mean(hold) - 100 * (FUND_TRIP - 1))
    assert told["early_sales"]["doubled"] == 2 and told["early_sales"]["S02"]["share_if_unknown_were_not"] == 100.0
    assert told["losses"]["S02"]["n"] == 5 and told["losses"]["S02"]["without_last_sale"] == 1 and told["losses"]["S02"]["share_below_zero"] == 100.0
    zero = told["without_last_sale"]["averages"]["worth nothing"]
    assert zero["hold"] == pytest.approx((sum(hold) - 100) / 8) and told["without_last_sale"]["added_events"] == 1
    assert told["few_events"]["hold"]["stock"]["mean"] == pytest.approx((sum(hold) - high) / 6)
    assert "超過一成" in told["headline"]["text"] and told["headline"]["branch"] == "分不出來" and "買不到 1、判不出來 1" in told["headline"]["sample"]
    assert told["checks"]["fund_next_open"]["change"]["hold"] == 0.0 and told["checks"]["slippage_high"]["change"]["hold"] < 0


def test_a_sample_that_is_known_well_enough_gets_the_agreed_sentence_and_never_a_ranking() -> None:
    table = _told()
    told = report.summarize(table.loc[~table["code"].isin(["8", "9"])], CAL)
    text = told["headline"]["text"]
    assert text.startswith("過去買進強勢股抱滿一年，平均每筆淨報酬 +") and text.endswith("沒有判斷哪種有用。")
    assert "跌一成、跌破季線、從高點回落兩成就賣的" in text
    assert "，同期 0050 是 -0.6%；" in text and "可比" not in text
    fewer = table.assign(fund=table["fund"].where(table["code"].ne("4")))  # 0050 has no quote for one of the two that doubled
    apart = report.summarize(fewer.loc[~fewer["code"].isin(["8", "9"])], CAL)
    assert apart["groups"]["hold"]["mean"] == told["groups"]["hold"]["mean"]
    same = apart["groups"]["hold"]["same_events_as_fund"]
    assert same["n"] == 6 and same["mean"] < told["groups"]["hold"]["mean"]
    assert f"（0050 有報價可比的 6 筆：抱滿一年 {same['mean']:+.1f}%，同期 0050 -0.6%）；" in apart["headline"]["text"]
    assert not any(word in json.dumps(told, ensure_ascii=False) for word in ("最好", "有幫助", "候選", "p_value"))


# --- the runner -----------------------------------------------------------------------------------------------------------------------

STOCKS = {**{str(1101 + i): _strong(i, LONG) for i in range(6)}, "0050": frame(flat=50.0, calendar=LONG)}
SMALL = replace(STUDY, counting=STUDY.counting[-1:], labelling=STUDY.labelling[:1])  # every reviewed file costs Git calls


def _git(root: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
    return subprocess.run(["git", *who, *args], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def _commit(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "x")


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("core_stop_runner", REPO / "tasks" / STUDY.task / "run.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "task")
    empty = {"schema_version": "research-registry.v1", "history_complete": False, "events": []}
    reviewed = (SMALL.registration, *SMALL.counting, *SMALL.labelling, *SMALL.programs)
    _commit(root, {**{name: name for name in reviewed}, steps.REGISTRY: json.dumps(empty)})
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    changes = {
        "STUDY": SMALL, "REPO_ROOT": root, "SCRIPT": root / SMALL.counting[-1], "CAL": LONG, "WORKER_COUNTS": (1,), "assert_producer_idle": lambda: None,
        "_read": lambda code, generation: (STOCKS[code], {"family": "synthetic", "generation": generation}), "representative_codes": lambda codes: codes[:2],
    }  # fmt: skip
    for name, value in changes.items():
        monkeypatch.setattr(module, name, value)
    for name in ("merged_commits", "open_outcomes"):
        monkeypatch.setattr(module.steps, name, partial(getattr(steps, name), fetch=False))
    monkeypatch.setattr(module.mo, "pr17_codes", lambda: [code for code in STOCKS if code != "0050"])
    return module


def test_the_whole_order_ends_in_one_result(runner: Any, tmp_path: Path) -> None:
    root, counts, traded, out = runner.REPO_ROOT, tmp_path / "counts", tmp_path / "trades", tmp_path / "result"
    assert runner.run_probe("G1")["equal_with_every_worker_count"]
    counted = runner.run_count("G1", "core-20990101", counts, 1)
    assert counted["events"] == sum(counted["events_by_year"].values()) > 10
    with pytest.raises(steps.StudyStop, match="commit it before any outcome"):
        runner.run_trade(counts, traded, 1)
    assert not traded.exists()
    registry = json.loads((root / steps.REGISTRY).read_text(encoding="utf-8"))
    registry["events"].append(runner.run_exposure(counts))
    _commit(root, {steps.REGISTRY: json.dumps(registry)})
    known = runner.run_trade(counts, traded, 1)
    assert known["events"] == counted["events"] == sum(known["rows"].values()) and not any(word in known for word in ("groups", "headline"))
    with pytest.raises(steps.RedoStep, match="new folder"):
        runner.run_trade(counts, traded, 1)
    told = runner.run_summary(counts, traded, out)
    saved = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert saved["headline"] == told["headline"] and saved["known"]["rows"] == known["rows"] and saved["generation"] == "G1"
    assert list(json.loads((out / "run_receipt.json").read_text(encoding="utf-8"))["results"]) == ["summary"]


def test_the_registration_names_files_that_exist() -> None:
    assert all((REPO / path).is_file() for path in (STUDY.registration, *STUDY.counting, *STUDY.labelling, *STUDY.programs))
