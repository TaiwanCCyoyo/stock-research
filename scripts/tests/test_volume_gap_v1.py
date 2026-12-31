"""Events, thirds, gates and the counting runner of 20261228-volume-gap-target on invented prices; no market data is read."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
import pytest

from research_core import study_steps_v1 as steps
from research_core.studies.volume_gap import charts, counts, rules
from research_core.studies.volume_gap import gap as gaps
from research_core.studies.volume_gap.counts import STUDY
from research_core.volume_by_price_v1 import build_profile

REPO = Path(__file__).resolve().parents[2]
N = 1300
CAL = pd.bdate_range("2010-01-04", periods=N)
T0 = 750
LAST = N - 1 - rules.HORIZON

# (days, low, high, close, lots a day): the hand-made cases of the registration. Bands are 2 wide: 60 to 140 in 40.
Leg = tuple[int, float, float, float, float]
LOWER: Leg = (400, 60, 80, 78, 1000)
EMPTY: Leg = (10, 80, 120, 100, 1000)
BUSY: Leg = (10, 80, 120, 100, 36_000)
UPPER: Leg = (340, 120, 140, 130, 1000)


def frame(legs: list[Leg], today: float, then: float | None = None, n: int = N) -> pd.DataFrame:
    """The legs, then a close of `today` on the next day and of `then` (or `today`) on every later one."""
    rows = [(low, high, close, lots) for days, low, high, close, lots in legs for _ in range(days)]
    rows.append((min(today, 140), max(today, rows[-1][2]), today, 1000))
    after = today if then is None else then
    rows += [(after * 0.99, after * 1.01, after, 1000)] * (n - len(rows))
    table = pd.DataFrame(rows, columns=pd.Index(["Low", "High", "Close", "VolumeLots"]), index=pd.bdate_range("2010-01-04", periods=n), dtype=np.float64)
    return table.assign(Open=table["Close"], RawClose=table["Close"], Quality=True, quality_reason=None)


def unusable(table: pd.DataFrame, days: slice) -> pd.DataFrame:
    """No quote on these days."""
    out = table.copy()
    out.iloc[days, [out.columns.get_loc(name) for name in ("Open", "High", "Low", "Close", "RawClose", "VolumeLots")]] = np.nan
    out.iloc[days, out.columns.get_loc("Quality")] = False
    return out


def made(table: pd.DataFrame, factor: pd.Series | None = None) -> rules.Stock:
    return rules.stock(table, pd.Series(1.0, index=table.index) if factor is None else factor)


def only(table: pd.DataFrame, last: int = T0) -> pd.Series:
    """The single event on day 750."""
    found = rules.scan("1101", made(table), T0, last).events
    assert found["t0"].tolist() == [T0]
    return cast(pd.Series, found.iloc[0])


def random_stock(seed: int, n: int = 1800) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    move = np.clip(rng.normal(0, 0.028, n), -0.1, 0.1)
    close = 100 * np.exp(np.cumsum(move))
    before = np.concatenate([[100.0], close[:-1]])
    wick = np.abs(rng.normal(0, 0.01, (2, n)))
    high, low = np.maximum(close, before) * np.exp(wick[0]), np.minimum(close, before) * np.exp(-wick[1])
    prices = {"Open": before, "High": high, "Low": low, "Close": close, "RawClose": close, "VolumeLots": rng.lognormal(7, 0.5, n)}
    return pd.DataFrame(prices, index=pd.bdate_range("2010-01-04", periods=n)).assign(Quality=True, quality_reason=None)


# --- hand-made cases ------------------------------------------------------------------------------------------------------------


def test_case_1_the_empty_stretch_by_hand() -> None:
    event = only(frame([LOWER, EMPTY, UPPER], 100))
    assert event["state"] == rules.USABLE
    assert [event[name] for name in ("lower_low", "lower_high", "upper_low", "upper_high")] == pytest.approx([60, 80, 120, 140])
    assert event["fill"] == pytest.approx(0.5 / 18.75)  # 10 days over 20 bands, against 750 days over 40
    move = np.std([0.0] * 19 + [np.log(100 / 130)])
    assert event["distance"] == pytest.approx(0.2 / move) and event["distance"] == pytest.approx(3.498, abs=0.001)
    assert event["gain"] == pytest.approx(100 / 130 - 1)


def test_case_2_the_busy_stretch_by_hand() -> None:
    event = only(frame([LOWER, BUSY, UPPER], 100))
    assert event["fill"] == pytest.approx(18 / 27.5)  # 360 of 1,100 shares over 20 bands
    assert event["lower_high"] == pytest.approx(80) and event["upper_low"] == pytest.approx(120)


@pytest.mark.parametrize(("today", "state"), [(79, rules.INSIDE), (80, rules.INSIDE), (80.5, rules.NEAR), (100, rules.USABLE)])
def test_case_3_a_close_in_the_next_zone_or_right_above_it(today: float, state: str) -> None:
    event = only(frame([LOWER, EMPTY, UPPER], today))
    assert event["state"] == state
    assert np.isnan(event["lower_high"]) == (state == rules.INSIDE)  # nothing further down is offered instead


def test_case_4_nothing_below_the_lost_zone() -> None:
    assert only(frame([(50, 100, 140, 130, 1000), (700, 120, 140, 130, 1000)], 110))["state"] == rules.LOWEST


def test_case_5_three_zones_never_skip_the_middle_one() -> None:
    edges = np.arange(0.0, 70.0, 10.0, dtype=np.float64)
    found = [rules.Zone(0, 1), rules.Zone(2, 3), rules.Zone(5, 6)]

    def judged(before: float, today: float) -> tuple[int | None, tuple[str, rules.Zone | None] | None]:
        lost = rules.lost_today(found, edges, before, today)
        return lost, None if lost is None else rules.next_zone(found, edges, lost, today)

    assert judged(55, 45) == (2, (rules.USABLE, found[1]))
    assert judged(55, 25) == (2, (rules.INSIDE, None))
    assert judged(55, 15) == (1, (rules.USABLE, found[0]))  # two lost in a day: judged from the lower one
    assert judged(45, 44) == (None, None)
    assert judged(50, 50) == (None, None) and judged(50, 49.99) == (2, (rules.USABLE, found[1]))  # at the edge is not below it


def test_case_6_one_weaker_band_stays_inside_two_do_not_and_a_small_zone_is_none() -> None:
    def spans(*volume: float) -> list[tuple[int, int]]:
        return [(zone.first, zone.stop) for zone in rules.zones(np.asarray(volume, dtype=np.float64))]

    assert spans(5, 0, 5, 0, 0, 5, 0, 0, 0, 0) == [(0, 3), (5, 6)]
    assert spans(12, 12, *([10.0] * 8)) == []  # above the average, but not 1.2 times it
    assert spans(*([3.0] * 5), *([0.0] * 4), 2.0, *([0.0] * 10)) == [(0, 5)]  # the band of 2 is dense and holds less than 15%


def test_case_7_only_the_first_breakdown_in_120_days_even_when_it_is_no_use() -> None:
    legs = [LOWER, EMPTY, UPPER, (1, 79, 130, 79, 1000), (1, 100, 110, 105, 1000), (100, 120, 140, 130, 1000)]
    found = rules.scan("1101", made(frame(legs, 100)), T0, LAST).events
    assert found["t0"].tolist() == [T0] and found["state"].tolist() == [rules.INSIDE]  # the second, 102 days on, had an empty stretch
    legs[-1] = (118, 120, 140, 130, 1000)
    found = rules.scan("1101", made(frame(legs, 100)), T0, LAST).events
    assert found["t0"].tolist() == [T0, T0 + 120] and found["state"].tolist() == [rules.INSIDE, rules.USABLE]


# --- what may not matter, and what must be unknown --------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(4))
def test_prices_after_the_day_change_nothing_known_on_it(seed: int) -> None:
    table = random_stock(seed)
    found = rules.scan("1101", made(table), T0, 1500).events
    assert len(found)
    day = int(found["t0"].iloc[len(found) // 2])
    changed = table.copy()
    rest = [changed.columns.get_loc(name) for name in ("Open", "High", "Low", "Close", "RawClose")]
    changed.iloc[day + 1 :, rest] = changed.iloc[day + 1 :, rest].to_numpy() * np.linspace(1.0, 3.0, len(table) - day - 1)[:, None]
    changed.iloc[day + 1 :, changed.columns.get_loc("VolumeLots")] = 7.0
    again = rules.scan("1101", made(changed), T0, 1500).events
    upto = [rules.known_before(rows.loc[rows["t0"].le(day)]) for rows in (found, again)]
    pd.testing.assert_frame_equal(upto[0], upto[1], check_exact=True)
    assert again.loc[again["t0"].le(day), "path"].tolist() == found.loc[found["t0"].le(day), "path"].tolist()  # nor does `path` tell where it went


def test_a_split_or_a_later_dividend_leaves_the_event_alone() -> None:
    table = random_stock(3)
    plain = rules.scan("1101", made(table), T0, 1500).events
    split = table.copy()  # four for one on day 700: four times the lots from then on, and the factor that undoes it
    split.iloc[700:, split.columns.get_loc("VolumeLots")] *= 4
    factor = pd.Series(np.where(np.arange(len(table)) < 700, 0.25, 1.0), index=table.index)
    scaled = split.copy()
    scaled[["Open", "High", "Low", "Close"]] *= 0.83  # a later dividend lowers the whole adjusted history alike
    for other in (rules.scan("1101", made(split, factor), T0, 1500).events, rules.scan("1101", made(scaled, factor), T0, 1500).events):
        assert other["t0"].tolist() == plain["t0"].tolist() and other["state"].tolist() == plain["state"].tolist()
        np.testing.assert_allclose(other[["fill", "distance", "gain"]], plain[["fill", "distance", "gain"]], rtol=1e-7)
    wrong = rules.scan("1101", made(split), T0, 1500).events
    assert not np.allclose(wrong["fill"].dropna().iloc[:1], plain["fill"].dropna().iloc[:1])  # without the factor it would matter


NONE = {"looked_at": 1, rules.LEVEL: 0, rules.LOST: 0, rules.BAD: 0}


@pytest.mark.parametrize(("length", "unknown"), [(20, 0), (21, 1)])
def test_a_halt_is_skipped_and_a_long_hole_makes_the_day_unknown(length: int, unknown: int) -> None:
    table = unusable(frame([LOWER, EMPTY, UPPER], 100), slice(500, 500 + length))
    found = rules.scan("1101", made(table), T0, T0)
    assert found.days == {**NONE, rules.LOST: unknown} and len(found.events) == 1 - unknown
    if not unknown:
        assert found.events["days_without_quote"].tolist() == [20] and found.events["upper_low"].tolist() == pytest.approx([120])


@pytest.mark.parametrize("what", ["factor", "lots", "quality", "bar"])
def test_a_quote_that_cannot_be_used_is_no_halt(what: str) -> None:
    """Three days with a real quote whose shares or price are unknown: their volume is unknown, not zero."""

    def spoiled(days: slice) -> rules.Stock:
        table, factor = frame([LOWER, EMPTY, UPPER], 100), pd.Series(1.0, index=CAL)
        if what == "factor":
            factor.iloc[days] = np.nan
        elif what == "lots":
            table.iloc[days, table.columns.get_loc("VolumeLots")] = np.nan
        elif what == "quality":
            table.iloc[days, table.columns.get_loc("Quality")] = False
        else:
            table.iloc[days, table.columns.get_loc("High")] = 1.0
        return made(table, factor)

    found = rules.scan("1101", spoiled(slice(500, 503)), T0, T0)
    assert found.events.empty and found.days == {**NONE, rules.BAD: 1}
    later = rules.scan("1101", spoiled(slice(T0 + 10, T0 + 13)), T0, T0).events.iloc[0]
    assert later[["path", "path_day"]].tolist() == ([rules.BAD, 10] if what in ("quality", "bar") else [rules.WHOLE, 0])  # after the day only closes matter


@pytest.mark.parametrize("day", [T0 - 1, T0])
def test_an_eligible_day_next_to_an_unusable_one_is_counted_as_unknown(day: int) -> None:
    table = frame([LOWER, EMPTY, UPPER], 100)
    table.iloc[day, table.columns.get_loc("High")] = 1.0  # Quality is True, the bar is impossible
    assert made(table).eligible[T0] and rules.scan("1101", made(table), T0, T0).days == {**NONE, rules.BAD: 1}
    factor = pd.Series(1.0, index=CAL)
    factor.iloc[day] = np.nan
    found = rules.scan("1101", made(frame([LOWER, EMPTY, UPPER], 100), factor), T0, T0)
    assert (found.days == {**NONE, rules.BAD: 1}) if day < T0 else (len(found.events) == 1)  # today's own shares are not used


def test_a_missing_change_of_par_value_makes_the_day_unknown_not_a_no() -> None:
    table = frame([LOWER, EMPTY, UPPER], 100)
    table.iloc[:300, [table.columns.get_loc(name) for name in ("Open", "High", "Low", "Close")]] *= 10
    found = rules.scan("1101", made(table), T0, T0)
    assert found.events.empty and found.days == {**NONE, rules.LEVEL: 1}
    assert counts.level_change_dates(made(table), CAL, LAST) == [str(CAL[300])[:10]]


def test_a_stock_without_three_years_of_quotes_is_not_looked_at_and_a_masked_past_is_unknown() -> None:
    table = frame([LOWER, EMPTY, UPPER], 100)
    young = unusable(table, slice(0, 5))
    assert rules.scan("1101", made(young), T0, T0).days["looked_at"] == 0
    masked = table.copy()  # quoted all along, but an action nobody could apply blanks the adjusted prices before it
    masked.iloc[:300, [masked.columns.get_loc(name) for name in ("Open", "High", "Low", "Close")]] = np.nan
    masked.iloc[:300, masked.columns.get_loc("Quality")] = False
    assert rules.scan("1101", made(masked), T0, T0).days == {**NONE, rules.BAD: 1}


def test_the_time_after_says_only_whether_it_can_be_followed() -> None:
    table = frame([LOWER, EMPTY, UPPER], 100)
    assert only(table)[["path", "path_day"]].tolist() == [rules.WHOLE, 0]
    assert only(unusable(table, slice(T0 + 10, T0 + 30)))[["path", "path_day"]].tolist() == [rules.PAUSED, 0]
    assert only(unusable(table, slice(T0 + 10, T0 + 31)))[["path", "path_day"]].tolist() == [rules.LOST, 10]
    assert only(unusable(table, slice(T0 + 245, N)))[["path", "path_day"]].tolist() == [rules.LOST, 245]  # delisted: five days short, not a halt
    assert only(frame([LOWER, EMPTY, UPPER], 100, then=50))[["path", "path_day"]].tolist() == [rules.LEVEL, 1]
    fell, rose = (only(frame([LOWER, EMPTY, UPPER], 100, then=price)) for price in (75, 125))
    pd.testing.assert_series_equal(fell, rose)  # reaching the zone and rising look the same here
    with pytest.raises(ValueError, match="by the cutoff"):
        rules.path_after(made(table), LAST + 1)


@pytest.mark.parametrize("seed", range(6))
def test_the_scan_agrees_with_a_slow_reading_of_the_rules(seed: int) -> None:
    table = random_stock(10 + seed)
    for start in np.random.default_rng(seed).integers(0, 1700, 4):
        table = unusable(table, slice(int(start), int(start) + 1 + seed))
    one = made(table)
    slow, previous = [], -rules.COOLDOWN
    first = int(np.flatnonzero(np.isfinite(one.close))[0])
    for day in range(750 + first, 1500):
        ok = one.valid[day - 59 : day + 1].all() and one.eligible[day]
        if day - previous < 120 or not ok or not one.close[day] < one.close[day - 1]:
            continue
        rows = [i for i in range(day - 750, day) if one.valid[i]]
        profile = build_profile(one.high[rows], one.low[rows], one.shares[rows], 40)
        assert profile is not None
        volume, dense = profile.volume, [v >= 1.2 * profile.volume.mean() for v in profile.volume]
        inside = [d or (0 < i < 39 and dense[i - 1] and dense[i + 1]) for i, d in enumerate(dense)]
        found, i = [], 0
        while i < 40:
            j = i
            while j < 40 and inside[j]:
                j += 1
            if j > i and volume[i:j].sum() >= 0.15 * volume.sum():
                found.append((i, j))
            i = max(j, i + 1)
        lost = [k for k, (a, _) in enumerate(found) if one.close[day] < profile.edges[a] <= one.close[day - 1]]
        if not lost:
            continue
        previous = day
        below = found[lost[0] - 1] if lost[0] else None
        usable = below is not None and profile.edges[below[1]] < one.close[day]
        slow.append((day, float(volume[below[1] : found[lost[0]][0]].mean() / volume.mean()) if below and usable else None))
    fast = rules.scan("1101", one, 750, 1499).events
    assert slow and fast["t0"].tolist() == [day for day, _ in slow]
    for mine, (_, want) in zip(fast["fill"], slow, strict=True):
        assert np.isnan(mine) if want is None else mine == pytest.approx(want)


# --- thirds, common support, the adjusted difference ------------------------------------------------------------------------------


def sample(n: int = 3200, seed: int = 0, years: tuple[int, int] = (2013, 2025)) -> pd.DataFrame:
    """Dated usable events in which an emptier stretch goes with a longer way, as in the draft's invented stocks."""
    rng = np.random.default_rng(seed)
    year = np.sort(rng.integers(years[0], years[1] + 1, n))
    empty = rng.random(n)
    table = pd.DataFrame({"code": [f"{k:04d}" for k in rng.integers(0, 900, n)], "t0": np.arange(n), "state": rules.USABLE, "year": year})
    return table.assign(
        month=year * 100 + rng.integers(1, 13, n), fill=empty, distance=np.exp(2 - 0.6 * empty + rng.normal(0, 0.5, n)), gain=rng.normal(0, 0.4, n),
        path=rules.WHOLE, path_day=0, close0=100.0, days_without_quote=0,
    )  # fmt: skip


DAYS = {"looked_at": 1000, rules.LEVEL: 10, rules.LOST: 10, rules.BAD: 0}


def test_a_years_cuts_come_from_earlier_years_alone() -> None:
    events = sample()
    before = counts.with_thirds(events)
    assert set(before.loc[before["year"].eq(2013), "group"]) == {-1} and set(before.loc[before["year"].gt(2013), "group"]) == {0, 1, 2}
    later = events.assign(fill=np.where(events["year"].ge(2020), events["fill"] * 9, events["fill"]))
    after = counts.with_thirds(later)
    upto = before["year"].lt(2020)
    assert after.loc[upto, "group"].tolist() == before.loc[upto, "group"].tolist()
    now = before["year"].eq(2016)
    cut = np.quantile(events.loc[events["year"].lt(2016), "fill"], [1 / 3, 2 / 3])
    assert before.loc[now, "group"].tolist() == [0 if v <= cut[0] else 1 if v <= cut[1] else 2 for v in events.loc[now, "fill"]]
    few = counts.with_thirds(events.loc[events["year"].gt(2013) | events["t0"].lt(99)].reset_index(drop=True))
    assert set(few.loc[few["year"].eq(2014), "group"]) == {-1}  # 99 earlier events are not enough for cuts


def test_where_only_one_group_is_found_nothing_is_compared() -> None:
    usable = counts.with_thirds(sample())
    outer = usable.loc[usable["group"].isin([0, 2])]
    assert counts.common_support(outer).left_out == []
    far = outer["distance_third"].eq(2) & outer["group"].eq(2)
    thin = outer.loc[~far | (far.cumsum() <= 29)]
    kept, left_out = counts.common_support(thin)
    assert [(item["by"], item["value"], item["fullest"]) for item in left_out] == [("distance_third", 2, 29)]
    assert set(kept["distance_third"]) == {0, 1} and len(kept) == int(thin["distance_third"].lt(2).sum())


def _outer(seed: int = 0) -> pd.DataFrame:
    usable = counts.with_thirds(sample(seed=seed))
    return usable.loc[usable["group"].isin([0, 2])].reset_index(drop=True)


def test_the_adjusted_difference_takes_out_the_distance() -> None:
    rows = _outer()
    pull = gaps.pull(gaps.design(rows))
    assert pull[rows["group"].eq(0)].sum() == pytest.approx(1) and pull[rows["group"].eq(2)].sum() == pytest.approx(-1)
    farther = 1.0 - 0.2 * np.log(rows["distance"].to_numpy())  # only the way matters, not the stretch
    assert gaps.adjusted_gap(rows, farther).gap == pytest.approx(0, abs=1e-6)
    assert farther[rows["group"].eq(0)].mean() - farther[rows["group"].eq(2)].mean() < -0.05
    assert gaps.adjusted_gap(rows, farther + 0.08 * rows["group"].eq(0)).gap == pytest.approx(8)
    with pytest.raises(ValueError, match="known outcome"):
        gaps.adjusted_gap(rows, np.where(rows["t0"].eq(rows["t0"].iloc[0]), np.nan, farther))


def test_the_range_uses_the_widest_error_and_few_years() -> None:
    rows = _outer()
    rng = np.random.default_rng(3)
    push = rng.normal(0, 0.25, 13)
    bad_years = np.where(rows["group"].eq(0), 0.5 + push[rows["year"].to_numpy() - 2013], 0.5)
    found = gaps.adjusted_gap(rows, (rng.random(len(rows)) < bad_years).astype(float))
    assert max(found.errors, key=lambda name: found.errors[name]) == "year"
    assert found.high - found.gap == pytest.approx(gaps.t95(11) * found.errors["year"])  # 12 years with cuts


def test_the_smallest_visible_difference_by_hand_and_what_makes_it_larger() -> None:
    rows = _outer()
    seen = gaps.smallest_visible(rows)
    assert seen is not None
    pull = gaps.pull(gaps.design(rows))
    assert seen["error_if_unrelated"] == pytest.approx(50 * np.sqrt((pull**2).sum()))
    assert seen["widening_used"] == 1.5 and seen["smallest_visible"] == pytest.approx((2.201 + 0.8416) * 1.5 * seen["error_if_unrelated"])
    assert seen["error_if_unrelated"] > seen["error_without_adjusting"]  # what the overlap with the distance costs
    fewer = gaps.smallest_visible(rows.iloc[::2])
    assert fewer is not None and fewer["smallest_visible"] == pytest.approx(np.sqrt(2) * seen["smallest_visible"], rel=0.05)
    one_month = gaps.smallest_visible(rows.assign(month=rows["year"], code="1101"))
    assert one_month is not None and one_month["widening_from_structure"] > 1.5 and one_month["smallest_visible"] > seen["smallest_visible"]


# --- gates ------------------------------------------------------------------------------------------------------------------------


def test_enough_events_pass_every_gate_and_are_planned_whole() -> None:
    events = sample(6000)
    lost = events["t0"] % 25 == 0
    events.loc[lost, "path"] = rules.LOST
    judged = counts.judge(events, DAYS)
    assert judged["problems"] == [] and judged["visible"]["smallest_visible"] < 10
    rows = counts.planned(events)
    assert len(rows) == sum(judged["outer_thirds"].values()) > sum(judged["compared"].values())  # the unknown ones stay in the denominator
    assert set(rows["side"]) == set(STUDY.sides) and rules.LOST in set(rows["path"])


WORDS = {
    "few": "smallest visible",
    "days": "unknown days",
    "inputs": "unknown inputs",
    "path": "unknown path_emptiest",
    "half": "2020-2025",
    "support": "left where both",
}


@pytest.mark.parametrize("case", list(WORDS))
def test_each_gate_stops_alone(case: str) -> None:
    events, days = sample(6000), dict(DAYS)
    want = WORDS[case]
    if case == "few":
        events = sample(3200)
    elif case == "days":
        days[rules.LEVEL] = 91
    elif case == "inputs":
        extra = events.head(700).assign(state=rules.UNKNOWN, t0=lambda rows: rows["t0"] + 10_000)
        events = pd.concat([events, extra], ignore_index=True)
    elif case == "path":
        thirds = counts.with_thirds(events)
        events.loc[thirds["group"].eq(0) & thirds["t0"].mod(9).eq(0), "path"] = rules.LEVEL
    elif case == "half":
        events = sample(6000, years=(2010, 2020)).query("year < 2020 or t0 % 6 == 0").reset_index(drop=True)
    else:
        events["distance"] = np.exp(2 - 3 * events["fill"] + np.random.default_rng(5).normal(0, 0.05, len(events)))
    problems = counts.judge(events, days)["problems"]
    assert any(want in problem for problem in problems), problems
    if case in ("few", "days", "inputs", "path"):
        assert len(problems) == 1


def test_groups_that_follow_from_the_controls_stop_at_the_last_gate_with_a_whole_summary() -> None:
    """Every distance third, gain third and year holds both groups, yet the logarithm of the distance is the group."""
    k = np.arange(4000)
    rows = pd.DataFrame({"group": 2 * (k % 2), "distance_third": k // 2 % 3, "gain_third": k // 6 % 3, "year": 2014 + k // 18 % 12, "code": k % 700})
    rows = rows.assign(distance=np.exp(rows["group"]), month=rows["year"] * 100 + 1, state=rules.USABLE, path=rules.WHOLE)
    assert counts.common_support(rows).left_out == [] and gaps.smallest_visible(rows) is None
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(counts, "with_thirds", lambda events: events)
        judged = counts.judge(rows, DAYS)
    assert judged["visible"] is None and judged["compared"] == {"emptiest": 2000, "fullest": 2000}
    assert [problem for problem in judged["problems"] if "cannot be worked out" in problem] == judged["problems"]


# --- the runner and the charts ------------------------------------------------------------------------------------------------------

STOCKS = {f"{1101 + k}": random_stock(100 + k) for k in range(12)} | {"2001": random_stock(3).assign(Quality=False)}
LONG = pd.bdate_range("2010-01-04", periods=1800)


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> Any:
    path = REPO / "tasks" / STUDY.task / "run.py"
    spec = importlib.util.spec_from_file_location("volume_gap_runner", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    ones = pd.Series(1.0, index=LONG)
    monkeypatch.setattr(module, "CAL", LONG)
    monkeypatch.setattr(module, "LAST", len(LONG) - 1 - rules.HORIZON)
    monkeypatch.setattr(module, "_read", lambda code, generation: (rules.stock(STOCKS[code], ones), {"generation": generation}))
    monkeypatch.setattr(module, "assert_producer_idle", lambda: None)
    monkeypatch.setattr(module.shared.run_in_chunks, "__kwdefaults__", {"idle": lambda: None})
    monkeypatch.setattr(module, "representative_codes", lambda codes: list(codes)[:3])
    monkeypatch.setattr(module, "WORKER_COUNTS", (1,))
    monkeypatch.setattr(module.market, "codes", lambda: tuple(STOCKS))
    monkeypatch.setattr(module.steps, "merged_commits", lambda study, root: {})
    monkeypatch.setattr(module, "code_identity", lambda root: {"commit": "c" * 40})
    return module


def test_the_runner_counts_stops_and_draws_up_to_the_day(runner: Any, tmp_path: Path) -> None:
    assert runner.run_probe("g1")["equal_with_every_worker_count"]
    out = tmp_path / "counts"
    told = runner.run_count("g1", "gap-20990101", out, 1)
    assert told["closed"] and set(told["closed"]) == set(STUDY.comparisons)  # twelve stocks are never enough
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["stocks_read"] == 13 and summary["found"]["breakdowns"] == sum(summary["found"]["states"].values()) > 20
    step = steps.read_steps(STUDY, {steps.COUNTS: out})[steps.COUNTS]
    events = step.table("events")
    assert step.table(steps.PLANNED).empty and len(events) == summary["found"]["breakdowns"]
    page = Path(runner.run_charts(out)["charts"]).read_text(encoding="utf-8")
    assert page.count("<figure>") == len(charts.pick(events)) > 3
    with pytest.raises(steps.RedoStep, match="new folder"):
        runner.run_count("g1", "gap-20990101", out, 1)


def test_a_chart_reads_nothing_after_its_day() -> None:
    table = random_stock(100)
    events = counts.with_dates(rules.scan("1101", made(table), T0, 1500).events, LONG)
    row = {**cast(dict[str, Any], events.iloc[0].to_dict()), "kind": events["state"].iloc[0] if events["state"].iloc[0] != rules.USABLE else "emptiest"}
    changed = table.copy()
    changed.iloc[int(row["t0"]) + 1 :, :4] = np.nan
    changed.iloc[int(row["t0"]) + 1 :, changed.columns.get_loc("Quality")] = False
    assert charts.chart(row, made(table), LONG) == charts.chart(row, made(changed), LONG)


def test_the_summary_holds_no_price_path_and_the_study_can_only_count(tmp_path: Path) -> None:
    assert STUDY.programs == () and STUDY.labelling == ()
    assert all((REPO / path).is_file() for path in (STUDY.registration, *STUDY.counting))
    with pytest.raises(steps.StudyStop, match="names no comparison program"):
        steps.open_outcomes(STUDY, cast(steps.Step, None), tmp_path)
    text = json.dumps(counts.describe(sample(), DAYS))
    assert not any(word in text for word in ("reach", "return", "close", "net"))
