"""Revenue momentum, 40 stocks a month, on invented prices and revenue: the draft's example, no look ahead, a slow second program, the counts and the words."""

from __future__ import annotations

import importlib.util
import json
import math
import sqlite3
import subprocess
from contextlib import closing
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import study_steps_v1 as steps
from research_core.kit import market, trades
from research_core.studies.revenue_momentum import portfolio, revenue, rules, summary
from research_core.studies.revenue_momentum.portfolio import Market, Rules, play

ROOT = Path(__file__).resolve().parents[2]
DAYS = market.calendar()
WHEN = rules.dates(DAYS)
MARCH = list(WHEN.months).index(pd.Period("2026-03", freq="M"))
IN, OUT = 1.001 * 1.001425, 0.999 * (1 - 0.001425 - 0.003)


def day(text: str) -> int:
    return int(DAYS.get_indexer(pd.DatetimeIndex([text]))[0])


# --- the dates --------------------------------------------------------------------------------------------------------


def test_the_deadline_then_decide_then_trade() -> None:
    assert (str(DAYS[WHEN.decide[MARCH]])[:10], str(DAYS[WHEN.trade[MARCH]])[:10]) == ("2026-03-11", "2026-03-12")  # the 10th is a Tuesday
    october = list(WHEN.months).index(pd.Period("2020-10", freq="M"))  # the 10th is a Saturday: the deadline is Monday the 12th
    assert (str(DAYS[WHEN.decide[october]])[:10], str(DAYS[WHEN.trade[october]])[:10]) == ("2020-10-13", "2020-10-14")
    assert len(WHEN.months) == 139 and len(WHEN.trade) == 140 and str(DAYS[WHEN.trade[-1]])[:10] == "2026-09-14"
    assert str(DAYS[WHEN.trade[0]])[:10] == "2015-02-12"


# --- one stock --------------------------------------------------------------------------------------------------------


def table(close: Any, lots: Any = 2000.0, *, raw: Any = None, width: float = 0.01) -> pd.DataFrame:
    close = np.broadcast_to(np.asarray(close, dtype=np.float64), len(DAYS))
    frame = pd.DataFrame({"Open": close, "High": close * (1 + width), "Low": close * (1 - width), "Close": close}, index=DAYS)
    plain = close if raw is None else np.asarray(raw, dtype=np.float64)
    return frame.assign(VolumeLots=lots, RawClose=plain, Quality=np.isfinite(close), quality_reason=pd.Series(None, index=DAYS, dtype=object))


def read(frame: pd.DataFrame, code: str = "1101", factors: Any = None) -> rules.Stock:
    return rules.read(code, frame, factors or {}, DAYS, WHEN)


def rising(step: float = 0.001) -> np.ndarray[Any, np.dtype[np.float64]]:
    return 50 * np.exp(step * np.arange(len(DAYS)))


def test_each_condition_alone() -> None:
    good = read(table(rising()))
    assert good.trend.all() and good.liquid.all() and good.measurable.all() and np.allclose(good.strength, math.exp(0.001) - 1)
    assert np.isclose(good.turnover[MARCH], (rising() * 2_000_000)[WHEN.decide[MARCH] - 19 : WHEN.decide[MARCH] + 1].mean())
    assert not read(table(rising(-0.001))).trend.any()
    assert not read(table(rising(), 500.0)).liquid.any() and read(table(rising(), 500.1)).liquid.all()  # more than 500, not 500
    at = WHEN.decide[MARCH]
    for since in (15, 50, 100):  # below one of the three averages is enough
        close = rising(0.0)
        close[at - since : at] = 80
        assert not read(table(close)).trend[MARCH]


def test_averages_need_half_their_days_and_the_five_changes_all() -> None:
    at, close = WHEN.decide[MARCH], rising()
    for gap, kept in ((slice(at - 119, at - 59), True), (slice(at - 119, at - 58), False), (slice(at - 3, at - 2), None), (slice(at, at + 1), False)):
        holed = close.copy()
        holed[gap] = np.nan
        found = read(table(holed))
        if kept is None:
            assert found.trend[MARCH] and math.isnan(found.strength[MARCH])
        else:
            assert found.trend[MARCH] == kept


def test_dividends_stay_in_the_raw_close_and_reductions_come_out() -> None:
    at = WHEN.decide[MARCH]
    close, raw = rising(), rising()
    raw[at:] *= 0.9  # goes ex-dividend on the deciding day: the source sees a fall, the money does not
    found = read(table(close, raw=raw))
    assert found.strength[MARCH] < 0 and not found.trend[MARCH] and np.isclose(found.level[at] / found.level[at - 1], math.exp(0.001))
    raw = rising()
    raw[:at] /= 2  # half the shares from that day on
    assert read(table(close, raw=raw)).strength[MARCH] > 0.19
    clean = read(table(close, raw=raw), factors=dict.fromkeys(DAYS[[at]], 2.0))
    assert np.isclose(clean.strength[MARCH], math.exp(0.001) - 1) and clean.trend[MARCH] and clean.measurable.all()


def test_an_unexplained_change_of_level_is_no_loss_and_bars_the_stock_while_it_is_in_the_averages() -> None:
    month = MARCH - 12
    at, close = WHEN.decide[month], rising()
    close[at - 10 :] /= 4
    found = read(table(close))
    assert np.isclose(found.level[at - 10], found.level[at - 11]) and found.hidden == {int(at) - 10: pytest.approx(math.exp(0.001) / 4)}
    assert found.measurable[month - 1] and not found.measurable[month : month + 5].any() and found.measurable[month + 6]


def test_nothing_after_the_deciding_close_changes_a_list() -> None:
    rng = np.random.default_rng(5)
    close = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, len(DAYS))))
    other = close.copy()
    other[WHEN.decide[MARCH] + 1 :] *= np.exp(np.cumsum(rng.normal(0, 0.03, len(DAYS) - WHEN.decide[MARCH] - 1)))
    for name in ("trend", "liquid", "strength", "turnover", "measurable"):
        before, after = (getattr(read(table(values)), name)[: MARCH + 1] for values in (close, other))
        assert np.array_equal(before, after, equal_nan=name in ("strength", "turnover"))


def test_closing_at_the_limit() -> None:
    close = np.full(len(DAYS), 100.0)
    close[day("2026-03-12") :] = 109.9
    close[day("2026-03-16") :] = 99.0
    frame = table(close)
    frame.loc["2026-03-12", ["High", "Low"]] = [109.9, 100.0]
    frame.loc["2026-03-16", ["High", "Low"]] = [109.0, 99.0]
    found = read(frame)
    assert np.flatnonzero(found.limit_up).tolist() == [day("2026-03-12")] and np.flatnonzero(found.limit_down).tolist() == [day("2026-03-16")]
    assert found.tradable[day("2026-03-12")] and not read(table(close, width=0.0)).tradable.any()


def test_the_strongest_forty_and_equals_by_code() -> None:
    at = WHEN.decide[MARCH]
    stocks = []
    for k in range(50):
        close = rising()
        close[at] *= 1 + 0.001 * min(k, 45)  # the last five are equal
        stocks.append(read(table(close), f"{2000 - k}"))
    picked = [stocks[i].code for i in rules.strongest(stocks, MARCH, None)]
    assert picked == ["1951", "1952", "1953", "1954", "1955", *(f"{2000 - k}" for k in range(44, 9, -1))]
    passes = np.arange(50) < 30
    assert len(rules.strongest(stocks, MARCH, passes)) == 30 and set(rules.strongest(stocks, MARCH, passes)) == set(range(30))
    assert len(rules.all_liquid(stocks, MARCH)) == 50


# --- the money --------------------------------------------------------------------------------------------------------


def small(levels: Any, **changes: Any) -> Market:
    level = np.asarray(levels, dtype=np.float64)
    none = np.zeros(level.shape, dtype=np.bool_)
    filled = {"tradable": ~none, "limit_up": none, "limit_down": none, "hidden": none, "last": np.full(len(level), level.shape[1] - 1), **changes}
    return Market(tuple(f"{1101 + k}" for k in range(len(level))), level, **filled)


def off(shape: tuple[int, int], *cells: tuple[int, int], value: bool = True) -> Any:
    grid = np.full(shape, not value)
    for cell in cells:
        grid[cell] = value
    return grid


AT = np.array([0, 5, 10, 15])


def test_bought_and_sold_is_the_shared_calculator() -> None:
    level = np.full((2, 16), 100.0)
    level[0, 1:] = 105.0
    found = play(small(level), AT, [[0], [1], []])
    once, again = trades.growth(100.0, 105.0), trades.growth(100.0, 100.0)
    assert np.isclose(found.value[10], once / OUT * again / OUT * OUT, rtol=1e-9) and np.isclose(found.value[-1], once * again, rtol=1e-9)
    assert np.isclose(found.months[0], 1.05 / IN - 1) and np.isclose(np.prod(1 + found.months), found.value[-1])


def test_a_kept_name_pays_only_for_the_difference() -> None:
    level = np.full((2, 16), 100.0)
    level[0, 1:] = 120.0
    found = play(small(level), AT, [[0, 1], [0, 1], [0, 1]])
    half = 0.5 / IN
    value = half * 2.2
    each = (value - half * 1.2 * (1 - OUT) + (1 - OUT) * 0 - half * (IN - 1) * 0) / 2
    assert np.isclose(found.value[5], value)
    lot = (half * 1.2 * OUT + half * IN) / (OUT + IN)  # sold down to, and bought up to, the same amount with nothing left over
    assert np.isclose(found.value[10], 2 * lot) and lot < each * 1.01
    assert np.isclose(found.value[15], 2 * lot)  # equal already: nothing trades
    assert found.tally["bought"] == 2 and np.isclose(found.traded, (half * 1.2 - lot) / value)


def test_the_stop_restarts_at_each_change_and_skips_the_next_list() -> None:
    days = 26
    level = np.full((2, days), 100.0)
    level[0, 1:7] = [110, 120, 130, 130, 130, 130]  # bought at 100; the second change finds it at 130
    level[0, 7:] = 115.0  # 11.5% below 130, though above what was first paid
    level[0, 8:] = 114.0  # sold here, a day later
    level[0, 9:] = 200.0  # missed
    when = np.array([0, 5, 10, 15, 20, 25])
    found = play(small(level), when, [[0], [0], [0], [0], [0]])
    start = 1.3 / IN
    assert np.isclose(found.value[7], start * 115 / 130) and np.isclose(found.value[8], start * 114 / 130 * OUT)
    assert np.isclose(found.value[15], found.value[8]) and found.names == [1, 1, 0, 1, 1]  # not bought back at the third change, again at the fourth
    assert found.tally["stopped"] == 1 and found.tally["bought"] == 2
    assert np.isclose(play(small(level), when, [[0]] * 5, Rules(stop=None)).value[-1], 2 / IN)
    exact = np.full((1, 16), 100.0)
    exact[0, 1:] = 90.0
    assert play(small(exact), AT, [[0]] * 3).tally["stopped"] == 1  # ten percent is enough


def test_a_fall_on_the_last_day_before_a_change_is_a_stop_too() -> None:
    level = np.full((2, 16), 100.0)
    level[0, 4:] = 80.0
    found = play(small(level), AT, [[0, 1], [0, 1], [0, 1]])
    assert found.names == [2, 1, 2] and found.tally["stopped"] == 1 and found.tally["bought"] == 3
    level[0, 4], level[0, 5:] = 100.0, 80.0  # only on the day of the change itself: the new line starts there
    assert play(small(level), AT, [[0, 1], [0, 1], [0, 1]]).tally["stopped"] == 0


def test_what_cannot_trade_waits() -> None:
    level, shape = np.full((3, 16), 100.0), (3, 16)
    found = play(small(level, tradable=off(shape, (0, 0), value=False)), AT, [[0, 1], [0, 1], [0, 1]])
    assert np.isclose(found.value[1], 0.5 + 0.5 / IN) and found.tally["could_not_buy"] == 1  # half stays cash, not all in the other
    level[0, 7:] = 50.0
    stuck = play(small(level, tradable=off(shape, (0, 5), (0, 6), value=False)), AT, [[0, 1], [1, 2], [1, 2]])
    assert stuck.tally["could_not_sell"] == 1
    kept = 0.5 / IN  # still held at the change; sold on the first day it can be, at half
    bought = kept / IN * 0  # there is no money for the third name but what the second's trim gives
    second = (kept * OUT) / (OUT + IN)
    assert np.isclose(stuck.value[5], 2 * kept) and np.isclose(stuck.value[7], 2 * second + kept * 0.5 * OUT + bought)
    everything = play(small(level, tradable=off(shape, (0, 5), (0, 6), value=False)), AT, [[0, 1], [1, 2], [1, 2]], Rules(fill=True))
    assert everything.tally["could_not_sell"] == 0 and everything.value[7] > stuck.value[7]


def test_one_that_cannot_be_sold_and_one_that_cannot_be_bought() -> None:
    level, shape = np.full((3, 16), 100.0), (3, 16)
    grids = small(level, tradable=off(shape, (0, 5), (2, 5), value=False))
    may = grids.tradable[:, 5]
    found = portfolio._spread(np.array([0.5, 0, 0]), np.array([False, True, True]), may, may, 0.5, IN, OUT)
    assert np.allclose(found, [0.5, 0.25 / IN, 0.0], atol=1e-12)  # a quarter is bought, a quarter waits for the third; the stuck half pays for nothing


def test_a_stop_that_could_not_sell_for_two_changes_still_sells_on_the_first_day_it_can() -> None:
    when, level = np.array([0, 5, 10, 15]), np.full((2, 16), 100.0)
    level[0, 2:], level[0, 12:] = 80.0, 40.0
    for first, sold in ((11, 80.0), (12, 40.0)):  # locked from the day after the fall, over both changes; picked again at the second
        grids = small(level, tradable=off((2, 16), *((0, k) for k in range(3, first)), value=False))
        found = play(grids, when, [[0], [1], [0]])
        assert found.names == [1, 1, 0] and found.tally["stopped"] == 1 and found.tally["bought"] == 1
        assert np.isclose(found.value[-1], sold / 100 * OUT / IN)
    opens = play(small(level, tradable=off((2, 16), *((0, k) for k in range(3, 10)), value=False)), when, [[0], [1], [0]])
    assert opens.names == [1, 1, 1] and np.isclose(opens.value[10], 0.8 / IN)  # sold and bought back at one close is the same as kept


def test_at_the_limit_only_the_strict_reading_waits() -> None:
    level, shape = np.full((2, 16), 100.0), (2, 16)
    locked = small(level, limit_up=off(shape, (0, 0)), limit_down=off(shape, (1, 5)))
    loose, strict = (play(locked, AT, [[0, 1], [0], [0]], Rules(at_limit=at)) for at in (False, True))
    assert loose.tally["bought_at_limit_up"] == 1 and loose.tally["could_not_buy"] == loose.tally["could_not_sell"] == 0
    assert strict.tally["bought_at_limit_up"] == 0 and strict.tally["could_not_buy"] == 1 and strict.tally["could_not_sell"] == 1


def test_a_stock_that_never_trades_again_is_sold_at_its_last_price() -> None:
    level, shape = np.full((2, 16), 100.0), (2, 16)
    level[0, 3:] = 60.0
    dead = small(level, tradable=off(shape, *((0, k) for k in range(4, 16)), value=False), last=np.array([3, 15]))
    found = play(dead, AT, [[0, 1], [1], [1]])
    assert found.tally["no_longer_traded"] == 1 and found.tally["could_not_sell"] == 0
    half = 0.5 / IN
    assert np.isclose(found.value[10], half + half * 0.6 * OUT / IN)


def test_a_hidden_change_is_named_when_it_was_held() -> None:
    level = np.full((2, 16), 100.0)
    found = play(small(level, hidden=off((2, 16), (0, 7), (1, 7))), AT, [[0], [0], [0]])
    assert found.hidden == [("1101", 7)]


def slow(level: Any, tradable: Any, trade: Any, lists: Any) -> list[float]:
    """The same rules a second time, a day and a stock at a time, with amounts found by shrinking a guess. Only whole-day locks."""
    cash, values = 1.0, []
    held: dict[int, float] = {}
    base: dict[int, float] = {}
    due: set[int] = set()
    skip: set[int] = set()
    change = dict(zip(trade[:-1].tolist(), lists, strict=True))
    for now in range(int(trade[0]), int(trade[-1]) + 1):
        for one in held:
            held[one] *= level[one][now] / level[one][now - 1]
        values.append(cash + sum(held.values()))
        if now == int(trade[-1]):
            break
        if now in change:
            names = [one for one in change[now] if one not in skip and (one not in due or tradable[one][now])]
            due = {one for one in held if one not in names}
            for one in sorted(due):
                if tradable[one][now]:
                    cash += held.pop(one) * OUT
            due &= set(held)
            free = [one for one in names if tradable[one][now]]
            each = (cash + sum(held.values())) / max(len(names), 1)
            while free:
                need = sum((each - held.get(one, 0.0)) * (IN if each > held.get(one, 0.0) else OUT) for one in free)
                kept = sum(max(each - held.get(one, 0.0), 0.0) * IN for one in names if one not in free)  # the share of what cannot be bought
                if need + kept <= cash:
                    break
                each *= 1 - 1e-5
            for one in free:
                move = each - held.get(one, 0.0)
                cash -= move * (IN if move > 0 else OUT)
                if each > 1e-4:  # the guess leaves crumbs of cash that buy nothing
                    held[one] = each
            base, skip = {one: level[one][now] for one in held}, set()
            continue
        for one in sorted(due):
            if tradable[one][now]:
                cash += held.pop(one) * OUT
        due &= set(held)
        values[-1] = cash + sum(held.values())  # a sale between two changes pays its costs that day
        for one in held:
            if one not in due and level[one][now] <= 0.9 * base[one]:
                due.add(one)
                skip.add(one)
    return values


@pytest.mark.parametrize(("locked", "length"), [(0.15, 12), (0.6, 4)])
def test_a_slow_second_program_agrees(locked: float, length: int) -> None:
    """A few days locked; and mostly locked, where sales wait over several changes of the list."""
    stopped = waited = unfilled = 0
    for seed in range(8):
        rng = np.random.default_rng(seed)
        when = np.arange(0, 10 * length + 1, length)
        level = 100 * np.exp(np.cumsum(rng.normal(0, 0.04, (12, when[-1] + 1)), axis=1))
        tradable = rng.random(level.shape) > locked
        lists = [sorted(rng.choice(12, size=rng.integers(0, 7), replace=False).tolist()) for _ in when[:-1]]
        found = play(small(level, tradable=tradable), when, lists)
        assert np.allclose(found.value, slow(level, tradable, when, lists), rtol=1e-4)
        stopped, waited, unfilled = stopped + found.tally["stopped"], waited + found.tally["could_not_sell"], unfilled + found.tally["could_not_buy"]
    assert min(stopped, waited, unfilled) > 3


# --- revenue ----------------------------------------------------------------------------------------------------------

MONTHS = pd.period_range("2013-01", "2026-11", freq="M")
SCHEMA = (
    "CREATE TABLE monthly_revenue_current (market TEXT, code TEXT, revenue_month TEXT, current_revenue_k_twd INTEGER, prior_year_month_revenue_k_twd INTEGER, "
    "source_report_date TEXT, availability_kind TEXT)",
    "CREATE TABLE monthly_revenue_revisions (market TEXT, code TEXT, revenue_month TEXT, revision_no INTEGER, current_revenue_k_twd INTEGER)",
)


def figures(code: str, own: Any, later: dict[str, int] | None = None) -> list[tuple[Any, ...]]:
    """`own`: month by month; the file of a year on repeats it, apart from `later`."""
    own = [int(value) for value in own]
    rows = []
    for k, month in enumerate(MONTHS):
        last = (later or {}).get(str(month - 12), own[k - 12]) if k >= 12 else 0
        kind = "HISTORICAL_NO_EXACT_TIME" if month < pd.Period("2026-07", freq="M") else "FIRST_OBSERVED"
        rows.append(("TWSE", code, str(month), own[k], last, str((month + 1).start_time + pd.Timedelta(days=16))[:10], kind))
    return rows


def database(path: Path, rows: list[tuple[Any, ...]], versions: list[tuple[Any, ...]] = []) -> Path:  # noqa: B006
    with closing(sqlite3.connect(path)) as connection:
        for line in SCHEMA:
            connection.execute(line)
        connection.executemany("INSERT INTO monthly_revenue_current VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        connection.executemany("INSERT INTO monthly_revenue_revisions VALUES (?, ?, ?, ?, ?)", versions)
        connection.commit()
    return path


def loaded(tmp_path: Path, rows: list[tuple[Any, ...]], versions: Any = (), codes: tuple[str, ...] = ("1101",)) -> tuple[revenue.Revenue, Any, Any]:
    (tmp_path / "r.sqlite").unlink(missing_ok=True)
    with closing(sqlite3.connect(database(tmp_path / "r.sqlite", rows, list(versions)))) as connection:
        table_, changed = revenue.read_table(connection)
    return revenue.grids(table_, codes), table_, changed


def test_three_months_above_twelve(tmp_path: Path) -> None:
    flat = np.full(len(MONTHS), 1000)
    end: Any = pd.Period("2026-02", freq="M")
    at = list(MONTHS).index(end)
    up = flat.copy()
    up[at - 2] = 1012  # the twelve include the three
    assert revenue.growing(loaded(tmp_path, figures("1101", up))[0], end) == (np.array([True]), np.array([True]))
    assert not revenue.growing(loaded(tmp_path, figures("1101", flat))[0], end)[0][0]  # equal is not above
    later = up.copy()
    later[at + 1] = 10**9
    assert revenue.growing(loaded(tmp_path, figures("1101", later))[0], end)[0][0]
    assert not revenue.growing(loaded(tmp_path, figures("1101", up))[0], end - 3)[0][0]
    gone = [row for row in figures("1101", up) if row[2] != str(end - 11)]
    assert [bool(one[0]) for one in revenue.growing(loaded(tmp_path, gone)[0], end)] == [False, False]
    with pytest.raises(ValueError, match="no twelve months"):
        revenue.growing(loaded(tmp_path, figures("1101", up))[0], end - 147)


def test_two_markets_that_disagree_are_unknown_and_an_empty_last_year_is_no_correction(tmp_path: Path) -> None:
    rows = figures("1101", np.full(len(MONTHS), 1000), later={"2020-05": 0, "2020-06": 900})
    other = ("TPEx", *rows[30][1:])
    found = loaded(tmp_path, [*rows, other])[0]
    assert found.two_figures == 0 and found.own[0, 30] == 1000
    found = loaded(tmp_path, [*rows, ("TPEx", *other[1:3], 999, *other[4:])])[0]
    assert found.two_figures == 1 and math.isnan(found.own[0, 30])
    at = list(MONTHS).index(pd.Period("2020-05", freq="M"))
    assert math.isnan(found.later[0, at]) and found.later[0, at + 1] == 900 and np.isnan(found.later[0, -12:]).all()


def strong(count: int) -> list[rules.Stock]:
    """All rising, the first the strongest."""
    return [read(table(rising(0.002 - 0.00001 * k)), f"{1101 + k}") for k in range(count)]


def growing(steps_: int = 0) -> Any:
    return 1000 + 10 * np.arange(len(MONTHS)) + steps_


def test_corrections_are_counted_on_the_forty_not_on_everyone(tmp_path: Path) -> None:
    stocks = strong(45)
    codes = tuple(stock.code for stock in stocks)
    shrunk = {str(month): 5000 - 10 * k for k, month in enumerate(MONTHS)}  # by the later files it was never growing
    rows = [row for k, code in enumerate(codes) for row in figures(code, growing(), shrunk if k in (0, 44) else None)]
    known, table_, versions = loaded(tmp_path, rows, codes=codes)
    found = revenue.counts(stocks, known, table_, versions, WHEN)
    first = found["1_corrections"]
    assert (first["months"], first["in_a_month"], first["out_a_month"]) == (131, 1.0, 1.0)  # the 41st comes in; the 45th was never on the list
    assert first["answer_turned"] == 2 * 131 and first["comparable_share"] == 1.0 and first["most_often"] == {"1101": 131, "1141": 131}
    assert found["stop"] == [] and found["3_enough_names"]["by_month"]["2026-03"]["on_the_list"] == 40
    worse = [row for k, code in enumerate(codes) for row in figures(code, growing(), shrunk if k < 3 else None)]
    known, table_, versions = loaded(tmp_path, worse, codes=codes)
    assert [line[:11] for line in revenue.counts(stocks, known, table_, versions, WHEN)["stop"]] == ["corrections"]


def test_each_other_stop_line(tmp_path: Path) -> None:
    stocks = strong(45)
    codes = tuple(stock.code for stock in stocks)
    empty = {str(month): 0 for month in MONTHS}

    def stop(rows: list[tuple[Any, ...]], some: list[rules.Stock] = stocks) -> list[str]:
        known, table_, versions = loaded(tmp_path, rows, codes=tuple(stock.code for stock in some))
        return revenue.counts(some, known, table_, versions, WHEN)["stop"]

    plain = [row for code in codes for row in figures(code, growing())]
    assert stop(plain) == []
    some_empty = [row for k, code in enumerate(codes) for row in figures(code, growing(), empty if k < 5 else None)]
    assert [line[:13] for line in stop(some_empty)] == ["less than 90%"]
    strangers = [row for k in range(6) for row in figures(f"{8001 + k}", growing())]
    assert [line[:13] for line in stop([*plain, *strangers])] == ["more than 10%"]
    receipts = [(one[0], code, *one[2:]) for one in strangers for code in (f"91{one[1][2:]}", f"{one[1]}01")]
    assert stop([*plain, *receipts]) == []  # neither ordinary shares
    few = stocks[:39]
    assert [line[:17] for line in stop([row for row in plain if row[1] in {stock.code for stock in few}], few)] == ["10% of the months"]


def test_what_the_producer_saw_change(tmp_path: Path) -> None:
    own = np.full(len(MONTHS), 1000)
    own[-5] = 1012  # 2026-07
    seen = {("1101", "2026-07"): (900, 1012), ("1101", "2026-08"): (1000, 1000), ("9999", "2026-07"): (1, 2)}
    versions = [("TWSE", *key, k, value) for key, values in seen.items() for k, value in enumerate(values, 1)]
    known, table_, changed = loaded(tmp_path, figures("1101", own), versions)
    assert revenue.seen(changed, known) == {"changed_figures": 2, "of_our_stocks": 1, "answer_turned": 1}
    dated = revenue.file_dates(table_)
    assert dated["rows"] == 162 and dated["days"]["50%"] == 17 and dated["within_30_days"] == 1.0


def test_late_revenue_is_one_month_older(tmp_path: Path) -> None:
    own = np.full(len(MONTHS), 1000)
    own[list(MONTHS).index(pd.Period("2026-02", freq="M"))] = 5000
    known = loaded(tmp_path, figures("1101", own))[0]
    stocks = strong(1)
    on_time, late = revenue.lists(stocks, known, WHEN), revenue.lists(stocks, known, WHEN, late=1)
    assert [k for k, one in enumerate(on_time) if one] == [MARCH, MARCH + 1, MARCH + 2]
    assert [k for k, one in enumerate(late) if one] == [MARCH + 1, MARCH + 2, MARCH + 3]


# --- the answer and its words -----------------------------------------------------------------------------------------


def test_the_range_by_hand_and_the_three_answers() -> None:
    gaps = np.repeat(np.arange(23) % 2, 6) / 100.0  # half years of 0 and 1 point a month
    found = summary.range_of(np.append(gaps, 0.0))
    pieces = 12.0 * (np.arange(23) % 2)
    assert np.isclose(found["mean"], 12 * 66 / 139) and np.isclose(found["high"] - found["low"], 2 * 2.074 * pieces.std(ddof=1) / 23**0.5)
    with pytest.raises(ValueError, match="23 pieces"):
        summary.range_of(gaps[:130])

    def answer(mean: float, half: float) -> tuple[str, str]:
        known = {"mean": mean, "low": mean - half, "high": mean + half}
        return summary.reading(known), summary.size(known)

    assert answer(13, 9) == (summary.YES, "大小和原文相容") and answer(6, 5.9) == (summary.YES, "比原文小")
    assert answer(6, 6) == (summary.CANNOT_TELL, "比原文小") and answer(4.9, 1)[0] == summary.CANNOT_TELL and answer(3, 1.9)[0] == summary.NO
    assert answer(0, 13) == (summary.CANNOT_TELL, "大小和原文相容")


def test_the_agreed_words() -> None:
    own, fund = {"yearly": 30.5, "deepest": -41.2}, {"yearly": 19.25, "deepest": -33.9}
    both = "年化 +30.50%，0050 是 +19.25%；最多跌過 41.20%，0050 是 33.90%。"
    start = "營收在成長、股價也強的 40 檔，每月換一次，扣成本後"
    assert summary.headline(summary.YES, {**own, "ahead": {"mean": 12.0, "low": 2.0, "high": 22.0}}, fund) == (
        f"{start}平均一年比 0050 多 12.00 個百分點（範圍 +2.00 到 +22.00），大小和原文相容。{both}這是看過的歷史，還不能照著買。"
    )
    assert summary.headline(summary.NO, {**own, "ahead": {"mean": -5.0, "low": -14.0, "high": 4.0}}, fund) == (
        f"{start}沒有贏到有用的程度：平均一年和 0050 差 −5.00 個百分點（範圍 −14.00 到 +4.00），比原文小。{both}"
    )
    assert summary.headline(summary.CANNOT_TELL, {**own, "ahead": {"mean": 3.0, "low": -6.0, "high": 12.0}}, fund) == (
        f"{start}平均一年和 0050 差 +3.00 個百分點（範圍 −6.00 到 +12.00），贏不贏分不出來；比原文小。{both}"
    )


def test_0050_is_bought_once_and_keeps_its_last_price_over_the_split() -> None:
    close = rising(0.0005)
    june = day("2025-06-12")
    close[june - 1 : june + 4] = np.nan  # no quote while it split, and one change of the list falls inside
    months, value = summary.fund_months(market.prices(table(close)), WHEN.trade, 0.001)
    assert np.isclose(np.prod(1 + months), value[-1]) and np.isclose(value[-1], close[WHEN.trade[-1]] / close[WHEN.trade[0]] / IN)
    assert np.isfinite(months).all() and value[0] == 1.0


# --- the whole run ----------------------------------------------------------------------------------------------------


def _git(root: Path, *args: str) -> None:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
    subprocess.run(["git", *who, *args], cwd=root, check=True, capture_output=True)


def _commit(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "x")


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """70 invented stocks with a common swing, some of them growing at a time, and a small producer."""
    spec = importlib.util.spec_from_file_location("revenue_run", ROOT / summary.STUDY.programs[1])
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rng = np.random.default_rng(1)
    common = rng.normal(0.0009, 0.008, len(DAYS))
    codes = tuple(f"{1101 + k}" for k in range(70))
    frames = {code: table(50 * np.exp(np.cumsum(common + rng.normal(0.0004, 0.012, len(DAYS)))), rng.choice([2000.0, 5000.0])) for code in codes}
    half = len(DAYS) // 2
    frames[codes[0]].loc[DAYS[:half], "RawClose"] /= 2
    frames["0050"] = table(50 * np.exp(np.cumsum(common)))
    data = tmp_path / "producer"
    data.mkdir()
    swing = np.arange(len(MONTHS))
    rows = [row for k, code in enumerate(codes) for row in figures(code, 10_000 + 500 * np.sin(swing / 5 + k) + 60 * swing)]
    database(data / "monthly_revenue.sqlite", rows)
    with closing(sqlite3.connect(data / "corporate_actions.sqlite")) as connection:
        connection.execute("CREATE TABLE corporate_actions (code TEXT, ex_date TEXT, event_type TEXT, price_factor REAL)")
        events = [
            (codes[0], str(DAYS[half])[:10], "CAPITAL_REDUCTION", 2.0),
            (codes[1], "2018-01-04", "CASH_DIVIDEND", 0.5),
            (codes[2], "2019-01-04", "ETF_SPLIT", None),
        ]
        connection.executemany("INSERT INTO corporate_actions VALUES (?, ?, ?, ?)", events)
        connection.commit()
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "task")
    empty = {"schema_version": "research-registry.v1", "history_complete": False, "events": []}
    _commit(root, {**{name: name for name in (summary.STUDY.registration, *summary.STUDY.programs)}, steps.REGISTRY: json.dumps(empty)})
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")

    def read_prices(code: str, basis: str, generation: str, cutoff: str, days: pd.DatetimeIndex) -> tuple[pd.DataFrame, dict[str, Any]]:
        assert (basis, generation, cutoff) == (market.ADJUSTED, "g1", "2026-10-12")
        return frames[code], {"family": "adjusted-daily-v1", "generation": generation, "asof": "2026-12-30"}

    monkeypatch.setattr(module, "REPO_ROOT", root)
    monkeypatch.setattr(module, "SCRIPT", root / summary.STUDY.programs[1])
    for name, part in zip(summary.STUDY.programs[2:6], (rules, revenue, portfolio, summary), strict=True):
        monkeypatch.setattr(part, "__file__", str(root / name))
    monkeypatch.setattr(module, "producer_data_root", lambda: data)
    monkeypatch.setattr(module, "assert_producer_idle", lambda: None)
    monkeypatch.setattr(module, "current_generation", lambda: {"generation": "g1", "asof": "2026-12-30"})
    monkeypatch.setattr(module.market, "codes", lambda: codes)
    monkeypatch.setattr(module.shared, "read_on_calendar", read_prices)
    monkeypatch.setattr("research_core.run_receipt.assert_producer_idle", lambda *_, **__: None)
    monkeypatch.setenv("STOCK_PRODUCER_DATA_ROOT", str(data))
    monkeypatch.setattr(module.steps, "merged_commits", partial(steps.merged_commits, fetch=False))
    return module


def test_from_the_counts_to_the_result(runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, out = runner.REPO_ROOT, tmp_path / "result"
    with monkeypatch.context() as patched:
        patched.setattr(portfolio, "play", lambda *_, **__: pytest.fail("a return was made"))
        first = runner.run_count(1, tmp_path / "counts" / "counts.json")
    thin = first["3_enough_names"]["thin_share"]
    assert first["generation"] == "g1" and first["splits_without_a_clear_factor"] == ["1103 2019-01-04"] and first["1_corrections"]["in_a_month"] == 0
    assert first["may_returns_be_read"] == (thin < 0.1) == (first["stop"] == [])
    with pytest.raises(steps.StudyStop, match="commit it before the returns are made"):
        runner.run_study("g1", "r1", 1, out)
    registry = json.loads((root / steps.REGISTRY).read_text(encoding="utf-8"))
    registry["events"].append(runner.run_exposure("g1", "r1"))
    _commit(root, {steps.REGISTRY: json.dumps(registry)})
    monkeypatch.setattr(revenue, "THIN_MONTHS", 0.0)
    with pytest.raises(steps.StudyStop, match="no return is made"):
        runner.run_study("g1", "r1", 1, out)
    assert not out.exists()
    monkeypatch.setattr(revenue, "THIN_MONTHS", 1.1)
    found = runner.run_study("g1", "r1", 1, out)
    kept = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    main = kept["P1"]
    assert kept["headline"] == found["headline"] and kept["counts"]["stop"] == [] and len(main["months"]) == 139
    assert np.isclose(main["ahead"]["mean"], 12 * np.mean([one["own"] - one["fund"] for one in main["months"]]))
    assert np.isclose(sum(one["ahead"] for one in kept["P3"]["by_year"].values()), 139 / 12 * main["ahead"]["mean"])
    assert kept["P3"]["by_year"]["2015"]["months"] == 11 and kept["P3"]["since_the_article"]["months"] == 18
    assert kept["P3"]["slippage_0.3%"]["yearly"] < main["yearly"] < kept["P3"]["source_costs"]["yearly"]
    assert main["tally"]["stopped"] > 0 and kept["P2"]["all_liquid"]["names"] > main["names"] > 5
    picks = pd.read_parquet(out / "picks.parquet")
    assert picks.groupby("month").size().max() <= 40 and not {"own", "ahead"} & set(picks.columns)
    receipt = json.loads((out / "run_receipt.json").read_text(encoding="utf-8"))
    assert sorted(receipt["results"]) == ["picks", "summary"] and "code_drift" not in receipt and "inputs_changed_during_run" not in receipt
    with pytest.raises(steps.RedoStep, match="new folder"):
        runner.run_study("g1", "r1", 1, out)


def test_late_revenue_that_changes_the_answer_is_said(tmp_path: Path) -> None:
    stocks = strong(3)
    known = loaded(tmp_path, [row for stock in stocks for row in figures(stock.code, growing())], codes=tuple(stock.code for stock in stocks))[0]
    fund = market.prices(table(rising(0.0001)))
    told = summary.summarize(stocks, known, WHEN, fund, DAYS)[0]
    assert told["headline"]["answer"] == summary.YES and told["P4"]["same_answer"] and summary.SENSITIVE not in told["headline"]["text"]
    half = np.full(len(MONTHS), 1000)
    half[::4] = 5000  # passes in three months of four, another three when it is a month late
    known = loaded(tmp_path, [row for stock in stocks for row in figures(stock.code, half)], codes=tuple(stock.code for stock in stocks))[0]
    told = summary.summarize(stocks, known, WHEN, fund, DAYS)[0]
    assert told["headline"]["text"].endswith(summary.SENSITIVE) == (not told["P4"]["same_answer"])


def test_an_answer_that_hangs_on_closes_at_the_limit_is_said(tmp_path: Path) -> None:
    stocks = [stock._replace(limit_up=np.ones(len(DAYS), dtype=np.bool_)) for stock in strong(3)]  # a strict buyer never gets any
    known = loaded(tmp_path, [row for stock in stocks for row in figures(stock.code, growing())], codes=tuple(stock.code for stock in stocks))[0]
    told = summary.summarize(stocks, known, WHEN, market.prices(table(rising(0.0001))), DAYS)[0]
    assert told["headline"]["answer"] == summary.YES and told["P3"]["no_trade_at_the_limit"]["answer"] == summary.NO
    assert told["headline"]["text"].endswith(f"還不能照著買。{summary.AT_THE_CLOSE}")


def test_the_registration_names_files_that_exist() -> None:
    assert all((ROOT / name).is_file() for name in (summary.STUDY.registration, *summary.STUDY.programs))
