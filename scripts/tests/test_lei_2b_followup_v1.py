"""Rules, controls, gates and runner of the bottom-2B follow-up count on invented prices; no market data is read."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
import pytest

from research_core import lei_2b_followup_charts_v1 as charts
from research_core import lei_2b_followup_counts_v1 as counts
from research_core import lei_2b_followup_power_v1 as power
from research_core import lei_2b_followup_v1 as rules
from research_core import lei_bottom_v1 as lei
from research_core import scratch_runs, study_counting_v1
from research_core import study_steps_v1 as steps
from research_core.lei_2b_followup_study_v1 import STUDY
from research_core.lei_bottom_counts_v1 import RANKS, Period
from research_core.patterns.indicator_frame_v1 import detector_frame

REPO = Path(__file__).resolve().parents[2]
N = 640
CAL = pd.bdate_range("2010-01-04", periods=N)
PERIOD = Period.of(CAL)
MONTHS = np.asarray(CAL.strftime("%Y%m"), dtype=np.int64)
GENERATION = "2026-12-24-20261225T123048Z"


# --- J and the wait --------------------------------------------------------------------------------------------------------


def _states(close: list[float] | np.ndarray, valid: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    c = np.asarray(close, dtype=np.float64)
    ok = np.ones(len(c), dtype=bool) if valid is None else valid
    c = np.where(ok, c, np.nan)
    sma = cast(pd.Series, pd.Series(c).rolling(20).mean()).to_numpy(dtype=np.float64)
    state = rules.confirmed(c, sma, ok)
    return c, state, rules.first_days(state)


FALL = [100.0 - k for k in range(30)]  # 100 down to 71; SMA20 far above and falling


def test_j_needs_the_close_above_a_rising_average_and_equality_is_not_above() -> None:
    _, flat, _ = _states([33.33] * 40)
    assert set(flat[20:]) == {0}  # a close at the average, an average that does not move
    c, state, first = _states([*FALL, *([71.0] * 25), 75.0, 76.0, 77.0])
    day = len(FALL) + 25
    assert state[day - 1] == 0 and state[day] == 1 and first[day] == 1 and first[day + 1] == 0
    assert c[day] > np.mean(c[day - 19 : day + 1]) > np.mean(c[day - 20 : day])


def test_above_a_falling_average_is_not_enough() -> None:
    c, state, _ = _states([*FALL, 88.0])
    assert c[-1] > np.mean(c[-20:]) and np.mean(c[-20:]) < np.mean(c[-21:-1]) and state[-1] == 0


@pytest.mark.parametrize(
    ("before", "today", "want"),
    [(0, 0, 0), (0, 1, 1), (0, -1, -1), (1, 0, 0), (1, 1, 0), (1, -1, 0), (-1, 0, 0), (-1, 1, -1), (-1, -1, -1)],
)
def test_the_first_day_table_of_the_registration(before: int, today: int, want: int) -> None:
    """F1: one known day may prove that today is no first day; it can never prove that it is one."""
    assert rules.first_days(np.array([before, today], dtype=np.int8))[1] == want
    possible = {int(a == 0 and b == 1) for a in ({before} if before >= 0 else {0, 1}) for b in ({today} if today >= 0 else {0, 1})}
    assert want == (possible.pop() if len(possible) == 1 else -1)


def test_an_unknown_average_is_never_taken_for_false() -> None:
    assert rules.first_days(np.array([-1, 1, 1, -1, 0, -1, 1, 0, 1], dtype=np.int8)).tolist() == [-1, -1, 0, 0, 0, -1, -1, 0, 1]
    valid = np.ones(60, dtype=bool)
    valid[30] = False
    _, state, _ = _states(np.linspace(50, 60, 60), valid)
    assert set(state[30:51]) == {-1} and state[51] == 1  # both days' averages need 21 closes in a row


def _wait(first: list[int], close: list[float] | None = None, valid: list[bool] | None = None, c_price: float = 10.0) -> rules.Ending:
    n = len(first)
    return rules.follow_up(np.array(close or [11.0] * n), np.array(valid or [True] * n), np.array(first, dtype=np.int8), 0, c_price)


def test_the_wait_counts_both_ends_and_takes_the_first_decision_day() -> None:
    assert _wait([1] + [0] * 30) == rules.Ending("reached", 0)
    assert _wait([0] * 20 + [1] + [0] * 5) == rules.Ending("reached", 20)
    assert _wait([0] * 21 + [1]) == rules.Ending("expired", 20)
    assert _wait([0, 0, 1, 0, 1] + [0] * 20) == rules.Ending("reached", 2)


def test_losing_c_comes_before_the_turn_of_the_same_day_and_touching_c_does_not_lose_it() -> None:
    close = [11.0] * 25
    close[4] = 9.99
    assert _wait([0, 0, 0, 0, 1] + [0] * 20, close) == rules.Ending("cancelled", 4)
    close[4] = 10.0
    assert _wait([0, 0, 0, 0, 1] + [0] * 20, close) == rules.Ending("reached", 4)
    close[6] = 9.0  # after the decision nothing is looked at
    assert _wait([0, 0, 0, 0, 1] + [0] * 20, close) == rules.Ending("reached", 4)


def test_a_missing_day_before_the_answer_is_unknown_and_adds_no_day() -> None:
    valid = [True] * 25
    valid[3] = False
    assert _wait([0] * 5 + [1] + [0] * 19, valid=valid) == rules.Ending("unknown", 3, rules.MISSING_DAY)
    assert _wait([0, 0, 1] + [0] * 22, valid=valid) == rules.Ending("reached", 2)
    assert _wait([0, -1, 1] + [0] * 22) == rules.Ending("unknown", 1, rules.MISSING_AVERAGE)
    assert _wait([0] * 10) == rules.Ending("unknown", 9, rules.DATA_END)


def test_a_run_that_began_before_the_2b_is_no_turn_until_it_breaks_and_forms_again() -> None:
    first = rules.first_days(np.array([1, 1, 1, 0, 1, 1] + [0] * 20, dtype=np.int8))
    ok = np.ones(len(first), dtype=bool)
    assert rules.follow_up(np.full(len(first), 11.0), ok, first, 1, 10.0) == rules.Ending("reached", 4)


def test_a_control_must_be_proven_without_a_2b_on_today_and_the_twenty_sessions_before() -> None:
    shape = np.zeros(80, dtype=np.int8)
    shape[30] = 1
    shape[60] = -1
    recent = rules.recent_shape(shape)
    assert recent[29] == 0 and set(recent[30:51]) == {1} and recent[51] == 0
    assert set(recent[60:80]) == {-1} and set(recent[:20]) == {-1}  # too little history proves nothing
    shape[62] = 1
    assert rules.recent_shape(shape)[70] == 1


def test_the_control_stop_uses_two_decision_day_closes_only() -> None:
    share = rules.risk_share(50.0, 45.0)
    assert share == pytest.approx(0.10) and rules.control_stop([200.0, 30.0], share).tolist() == pytest.approx([180.0, 27.0])
    assert rules.risk_share(45.0, 45.0) == 0.0


# --- one stock ------------------------------------------------------------------------------------------------------------


def _stock(seed: int) -> pd.DataFrame:
    rng, common = np.random.default_rng(seed), np.random.default_rng(0)
    close = 50 * np.exp(np.cumsum(common.normal(0, 0.012, N) + rng.normal(0, 0.012, N)))
    opened = close * np.exp(rng.normal(0, 0.005, N))
    high = np.maximum(opened, close) * np.exp(np.abs(rng.normal(0, 0.005, N)))
    low = np.minimum(opened, close) * np.exp(-np.abs(rng.normal(0, 0.005, N)))
    lots = 1000.0 * (1 + rng.random(N))
    return pd.DataFrame({"Open": opened, "High": high, "Low": low, "Close": close, "VolumeLots": lots, "RawClose": close, "Quality": True}, index=CAL)


STOCKS = {str(1101 + i): _stock(i + 1) for i in range(40)}
Scanned = dict[str, tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]]


def _scan(stocks: dict[str, pd.DataFrame]) -> Scanned:
    return {code: counts.stock_rows(code, frame, industry="半導體業", period=PERIOD) for code, frame in stocks.items()}


@pytest.fixture(scope="module")
def scanned() -> Scanned:
    return _scan(STOCKS)


@pytest.fixture(scope="module")
def episodes(scanned: Scanned) -> pd.DataFrame:
    return pd.concat([e for _, e, _ in scanned.values()], ignore_index=True)


def _panel(scanned: Scanned) -> pd.DataFrame:
    return pd.concat([p for p, _, _ in scanned.values()], ignore_index=True)


def test_every_2b_has_one_ending_and_the_rules_hold_day_by_day(scanned: Scanned, episodes: pd.DataFrame) -> None:
    assert {"reached", "cancelled"} <= set(episodes["ending"]) and episodes["waited"].between(0, rules.WAIT).all()
    for code, group in episodes.groupby("code"):
        assert (np.diff(group["known"]) > lei.COOLDOWN).all()
        close = STOCKS[str(code)]["Close"]
        average = cast(pd.Series, close.rolling(20).mean())
        j = (close > average) & (average > average.shift(1))
        turn = (j & ~j.shift(1, fill_value=False)).to_numpy()
        for row in group.to_dict("records"):
            wait = range(row["known"], row["known"] + rules.WAIT + 1)
            lost = next((d for d in wait if close.iloc[d] < row["c_price"]), 10**6)
            turned = next((d for d in wait if turn[d]), 10**6)
            want = ("expired", wait[-1]) if lost == turned == 10**6 else ("cancelled", lost) if lost <= turned else ("reached", turned)
            assert (row["ending"], row["end_day"]) == want
            assert row["c_price"] == STOCKS[str(code)]["Low"].iloc[row["c_x"]]
    assert sum(t["shape_true_days"] for _, _, t in scanned.values()) >= len(episodes)


def test_a_rewritten_future_changes_nothing_known_before_it(episodes: pd.DataFrame, scanned: Scanned) -> None:
    cut = 430
    changed = {}
    for i, (code, frame) in enumerate(STOCKS.items()):
        other = _stock(500 + i)
        prices = ["Open", "High", "Low", "Close", "RawClose"]
        other[prices] *= float(frame["Close"].iloc[cut]) / float(other["Close"].iloc[cut])
        changed[code] = pd.concat([frame.iloc[: cut + 1], other.iloc[cut + 1 :]])
    after = _scan(changed)
    again = pd.concat([e for _, e, _ in after.values()], ignore_index=True)

    def before(table: pd.DataFrame, day: str) -> pd.DataFrame:
        return table.loc[table[day] <= cut].reset_index(drop=True)

    assert len(before(episodes, "end_day")) > 5
    pd.testing.assert_frame_equal(before(episodes, "end_day"), before(again, "end_day"), check_exact=True)
    pd.testing.assert_frame_equal(before(_panel(scanned), "t"), before(_panel(after), "t"), check_exact=True)
    results = []
    for table, panel in ((episodes, _panel(scanned)), (again, _panel(after))):
        events, controls = counts.match(counts.ranked_days(panel), table, MONTHS)
        results.append((before(events, "t0"), before(controls, "t0")))
    for a, b in zip(*results, strict=True):
        pd.testing.assert_frame_equal(a, b, check_exact=True)


# --- controls ---------------------------------------------------------------------------------------------------------------

LETTERS = list("ABCDEFGH")


def _day_panel(**columns: Any) -> pd.DataFrame:
    """Hand panel: eight stocks on day 300, all on their first J day, no 2B, every input tied."""
    frame = pd.DataFrame({"code": LETTERS, "t": 300, "year": 2011, "first": 1, "recent": 0, "atr_ok": True, "atr0": 2.0, "close": 100.0, "electronics": 1})
    for name in (*lei.COVARIATES, "ret5", "gap20", "gap_deduct", "gap120", "day_return", "raw_close"):
        frame[name] = 0.02
    return frame.assign(**columns)


def _set(frame: pd.DataFrame, code: str, **values: Any) -> pd.DataFrame:
    out = frame.copy()
    out.loc[out["code"].eq(code), list(values)] = list(values.values())
    return out


def _episode(code: str = "H", day: int = 300, c_price: float = 90.0, ending: str = "reached", known: int = 295) -> dict[str, Any]:
    return {
        "code": code, "known": known, "year": 2011, "a_x": known - 9, "b_x": known - 6, "c_x": known - 2, "a_level": 91.0, "c_price": c_price,
        "ending": ending, "end_day": day, "waited": day - known, "unknown_reason": "", "j_when_known": 0,
    }  # fmt: skip


def _match(panel: pd.DataFrame, *found: dict[str, Any]) -> tuple[pd.DataFrame, pd.DataFrame]:
    return counts.match(counts.ranked_days(panel), pd.DataFrame(list(found) or [_episode()]), MONTHS)


def test_controls_are_on_their_first_j_day_without_a_2b_and_get_the_same_share_of_risk() -> None:
    panel = _set(_day_panel(), "H", recent=1)
    panel = _set(panel, "A", first=0)  # J, but not its first day
    panel = _set(panel, "B", recent=1)
    panel = _set(panel, "C", recent=-1)  # unknown is not a proven absence
    panel = _set(panel, "D", close=50.0)
    events, controls = _match(panel)
    assert events["status"].tolist() == ["matched"] and controls["code"].tolist() == ["D", "E", "F", "G"]
    assert controls["weight"].tolist() == [0.25] * 4 and set(controls["risk_share"]) == {0.1}
    assert controls["stop_price"].tolist() == pytest.approx([45.0, 90.0, 90.0, 90.0])
    assert events["risk_atr"].iat[0] == pytest.approx(0.1 / 0.02)
    _, other = _match(_set(panel, "D", electronics=0))
    assert other["code"].tolist() == ["E", "F", "G"]


def test_every_reached_2b_keeps_its_first_exclusion() -> None:
    panel = _set(_set(_set(_day_panel(), "A", atr_ok=False), "B", ret60=np.nan), "C", electronics=-1)
    panel = panel.loc[panel["code"].ne("D")]
    found = [_episode(code) for code in "ABCD"] + [_episode("E", c_price=100.0), _episode("F", ending="cancelled")]
    events, _ = _match(panel, *found)
    assert dict(zip(events["code"], events["status"], strict=True)) == {
        "A": "atr", "B": "matching_input", "C": "matching_input", "D": "not_eligible", "E": "no_risk",
    }  # fmt: skip


def test_two_controls_are_not_enough_and_nothing_is_widened() -> None:
    panel = _day_panel()
    for code in "ABCDE":
        panel = _set(panel, code, first=0)
    events, controls = _match(panel)
    assert events["status"].tolist() == ["unmatched"] and controls.empty and events["candidates"].tolist() == [2.0]


# --- gates ----------------------------------------------------------------------------------------------------------------------


def _sample(n: int = 2400, k: int = 5) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, dict[str, Any]]]:
    """An invented count that passes every gate."""
    rng = np.random.default_rng(5)
    t0 = 262 + np.arange(n)
    year = 2011 + np.arange(n) * 16 // n
    base = {name: rng.random(n) for name in (*RANKS, "rank_gap20", "rank_gap120", "risk_atr", *counts.DESCRIBED)}
    known = {"event": range(n), "code": [str(1000 + i % 900) for i in range(n)], "t0": t0, "year": year, "month": year * 100 + 1 + np.arange(n) % 12}
    events = pd.DataFrame({**known, "c_price": 9.0, "status": "matched", "candidates": 50.0, "in_caliper": 9.0, **base})
    events = events.loc[:, ~events.columns.duplicated()]
    controls = events.loc[events.index.repeat(k)].drop(columns=["status", "c_price", "candidates", "in_caliper"]).reset_index(drop=True)
    controls = controls.assign(code=[str(3000 + i % 1700) for i in range(len(controls))], weight=1.0 / k, distance=0.0, stop_price=9.0)
    waits = pd.DataFrame([_episode(str(i), known=300 + i) for i in range(n)]).assign(j_when_known=0)
    tally = {
        "last_valid": N - 1, "shape_unknown_days": 10, "shape_true_days": 3000, "first_days": 90_000, "first_day_unknown": 0,
        "first_days_recent_unknown": 90, "proven_controls": 80_000, "proven_controls_without_input": 80, "shape_unknown_by_year": {"2012": 10},
    }  # fmt: skip
    return waits, events, controls, {"1101": tally}


def test_an_invented_count_that_is_good_enough_stays_open_and_plans_both_sides() -> None:
    waits, events, controls, tallies = _sample()
    found = counts.judge(waits, events, controls, tallies)
    assert found["problems"] == [] and found["balance"]["comparability"] == "comparable"
    planned, closed = counts.plan(events, controls, found["problems"])
    assert not closed and set(planned["side"]) == set(STUDY.sides) and not planned.duplicated(["comparison", "side", "event", "code"]).any()
    assert np.allclose(planned.groupby(["side", "event"])["weight"].sum().to_numpy(), 1.0) and np.isfinite(planned["stop_price"].to_numpy()).all()


@pytest.mark.parametrize(
    ("name", "change", "word"),
    [
        ("shape", {"shape_unknown_days": 400}, "unknown over the limit: shape"),
        ("control_shape", {"first_days_recent_unknown": 9_100}, "unknown over the limit: control_shape"),
        ("control_shape", {"first_day_unknown": 11_000}, "unknown over the limit: control_shape"),
        ("control_inputs", {"proven_controls_without_input": 8_001}, "unknown over the limit: control_inputs"),
        ("shape", {"shape_unknown_days": 0, "shape_true_days": 0}, "unknown over the limit: shape"),  # no denominator proves nothing
    ],
)
def test_each_unknown_share_stops_alone(name: str, change: dict[str, int], word: str) -> None:
    waits, events, controls, tallies = _sample()
    found = counts.judge(waits, events, controls, {"1101": {**tallies["1101"], **change}})
    assert not found["unknown"][name]["passes"] and len(found["problems"]) == 1 and found["problems"][0].startswith(word)
    planned, closed = counts.plan(events, controls, found["problems"])
    assert planned.empty and closed == {"followup": found["problems"][0]}


def test_unknown_waits_keep_every_2b_in_the_denominator_and_are_apart_from_what_does_not_qualify() -> None:
    waits, events, controls, tallies = _sample()
    waits.loc[: len(waits) // 10, "ending"] = "unknown"  # one more than a tenth
    found = counts.unknown_shares(waits, events, tallies)
    assert found["wait"]["of"] == len(waits) and not found["wait"]["passes"]
    events.loc[:99, "status"] = "not_eligible"
    events.loc[100:199, "status"] = "atr"
    inputs = counts.unknown_shares(waits, events, tallies)["event_inputs"]
    assert (inputs["unknown"], inputs["of"]) == (100, len(events) - 100)


def test_too_few_events_unmatched_events_and_unlike_sides_each_stop() -> None:
    waits, events, controls, tallies = _sample()
    keep = events["event"] < 999
    few = counts.judge(waits, events.loc[keep], controls.loc[controls["event"] < 999], tallies)["problems"]
    assert "999 matched events, 1000 needed" in few
    lost = events.assign(status=np.where(events["event"] % 4 == 0, "unmatched", "matched"))
    assert any("unmatched share 0.25" in p for p in counts.judge(waits, lost, controls.loc[controls["event"] % 4 != 0], tallies)["problems"])
    for column, name in (("rank_gap120", "gap120"), ("risk_atr", "risk_atr"), ("rank_dd120", "dd120")):
        shifted = controls.assign(**{column: controls[column] + 0.26 * float(events[column].std(ddof=0))})
        assert counts.judge(waits, events, shifted, tallies)["problems"] == [f"the two sides are not comparable: ['{name}']"]


def test_a_gap_that_is_unknown_too_often_is_not_called_alike() -> None:
    waits, events, controls, tallies = _sample()
    hidden = controls.assign(rank_gap120=controls["rank_gap120"].where(controls["event"] % 9 != 0))
    assert counts.judge(waits, events, hidden, tallies)["problems"] == ["the two sides are not comparable: a gap is unknown too often"]


# --- the visible difference -----------------------------------------------------------------------------------------------------


def test_the_shapes_are_the_direction_drafts() -> None:
    path = REPO / "tasks" / STUDY.task / "detectable_difference.py"
    spec = importlib.util.spec_from_file_location("lei_reread_detectable", path)
    assert spec is not None and spec.loader is not None
    draft = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(draft)
    assert [(s.lose, s.mean_win, s.spread) for s in power.SHAPES.values()] == list(draft.SHAPES.values())
    assert (power.ALPHA, power.POWER, power.FLOOR) == (draft.ALPHA, draft.POWER, max(draft.INFLATION))
    assert [round(s.sd, 2) for s in power.SHAPES.values()] == [1.69, 2.97]


def test_a_thousand_events_never_pass_and_the_floor_reproduces_the_drafts_table() -> None:
    _, events, controls, _ = _sample(1000)
    found = power.visible_difference(events, controls)
    assert found["inflation"] < power.FLOOR == found["used_inflation"]
    assert list(found["smallest_visible"].values()) == pytest.approx([0.36, 0.64], abs=0.01)  # the draft: 1,000 events, four times the variance


def test_repeats_and_clusters_raise_the_variance_by_hand() -> None:
    events = pd.DataFrame({"code": ["A", "B"], "t0": [1, 1], "month": [201101] * 2, "year": [2011] * 2})
    controls = pd.DataFrame({"code": ["X", "Y", "X", "Z"], "t0": [1] * 4, "month": [201101] * 4, "year": [2011] * 4, "weight": [0.5] * 4})
    rows = power.stock_day_weights(events, controls)
    assert len(rows) == 5 and rows.loc[rows["code"].eq("X"), "a"].tolist() == [-0.5]  # the control used twice is one draw
    parts = power.relative_variance(rows, {"stock": 0.1, "month": 0.2})
    own = 2 * 0.25 + 0.25 + 2 * 0.0625
    assert parts == pytest.approx({"own": 0.7 * own, "stock": 0.1 * own, "month": 0.2 * 2.0, "total": 0.8 * own + 0.4})
    with pytest.raises(ValueError, match="less than one"):
        power.relative_variance(rows, {"stock": 1.0})


def test_more_gathering_can_only_make_the_visible_difference_larger() -> None:
    _, events, controls, _ = _sample(2000)
    one_month = [frame.assign(month=201101, year=2011) for frame in (events, controls)]
    spread, packed = power.visible_difference(events, controls), power.visible_difference(*one_month)
    assert packed["inflation"] > power.FLOOR > spread["inflation"]
    assert packed["smallest_visible"]["big_wins"] > spread["smallest_visible"]["big_wins"]


def test_the_formula_matches_drawn_payoffs_with_shared_parts() -> None:
    """Draw skewed payoffs with the registered shared parts: spread of the difference, false alarms and 80% power."""
    _, events, controls, _ = _sample(1200, 3)
    controls = controls.assign(code=[str(3000 + i % 7) for i in range(len(controls))], t0=controls["t0"] // 4)  # heavy repeats
    rows = power.stock_day_weights(events, controls)
    shape, rng, rounds = power.SHAPES["big_wins"], np.random.default_rng(11), 1500
    a = rows["a"].to_numpy()
    total = np.sqrt(1 - sum(power.CLUSTERS.values())) * ((shape.draw(rng, (rounds, len(a))) - shape.mean) @ a)
    for kind, rho in power.CLUSTERS.items():
        grouped = rows.groupby(["side", "code" if kind == "stock" else kind])["a"].sum().to_numpy()
        total += np.sqrt(rho) * shape.sd * (rng.normal(size=(rounds, len(grouped))) @ grouped)
    se = shape.sd * np.sqrt(power.relative_variance(rows)["total"])
    assert total.std() == pytest.approx(se, rel=0.06)
    seen = (2.2414 + 0.8416) * se
    assert np.mean(np.abs(total) > 2.2414 * se) == pytest.approx(0.025, abs=0.012)
    assert np.mean(total + seen > 2.2414 * se) == pytest.approx(0.80, abs=0.04)


# --- the report and the charts -------------------------------------------------------------------------------------------------


def _summary(episodes: pd.DataFrame, scanned: Scanned) -> tuple[dict[str, Any], pd.DataFrame, pd.DataFrame]:
    tallies = {code: tally for code, (_, _, tally) in scanned.items()}
    events, controls = counts.match(counts.ranked_days(_panel(scanned)), episodes, MONTHS)
    gates = counts.judge(episodes, events, controls, tallies)
    return counts.summarize(episodes, events, controls, tallies, CAL, gates), events, controls


def test_the_report_adds_up_and_holds_no_result(episodes: pd.DataFrame, scanned: Scanned) -> None:
    summary, events, _ = _summary(episodes, scanned)
    assert sum(summary["two_b"]["endings"].values()) == len(episodes) == summary["two_b"]["after_cooldown"]
    assert sum(summary["waterfall"].values()) == summary["two_b"]["endings"]["reached"] == len(events)
    assert summary["outcome_labels_made"] is False and summary["gates"]["problems"]
    text = json.dumps(summary, default=str)
    assert not any(word in text for word in ('"next_open"', '"exit"', '"net"', '"win_rate"', '"profit"'))


def test_a_study_without_a_2b_reports_zeros_instead_of_failing() -> None:
    panel = _day_panel().iloc[:0]
    none = pd.DataFrame(columns=pd.Index(list(counts.EPISODE_COLUMNS))).astype(counts.EPISODE_COLUMNS)
    events, controls = counts.match(counts.ranked_days(panel), none, MONTHS)
    _, _, _, tallies = _sample()
    gates = counts.judge(none, events, controls, tallies)
    summary = counts.summarize(none, events, controls, tallies, CAL, gates)
    assert summary["two_b"]["endings"] == dict.fromkeys(rules.ENDINGS, 0) and counts.plan(events, controls, gates["problems"])[0].empty


def test_charts_stop_on_the_day_the_wait_ended_and_the_draw_is_fixed(episodes: pd.DataFrame) -> None:
    chosen = charts.pick(episodes)
    pd.testing.assert_frame_equal(chosen, charts.pick(episodes.sample(frac=1.0, random_state=3)))
    assert chosen["ending"].value_counts().max() <= charts.PER_ENDING
    for episode in chosen.to_dict("records"):
        case = charts.episode_case(episode, CAL)
        assert case.t == episode["end_day"] and case.decided_at is None and max(mark.index for mark in case.marks) <= case.t
        whole = detector_frame(episode["code"], STOCKS[episode["code"]])
        assert charts.chart_svg(whole, case) == charts.chart_svg(whole.iloc[: case.t + 1], case)  # later rows cannot reach the picture


# --- the runner -----------------------------------------------------------------------------------------------------------------


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """`counts.py` with invented prices in place of every read, and a scratch root under tmp_path."""
    path = REPO / "tasks" / STUDY.task / "counts.py"
    spec = importlib.util.spec_from_file_location("lei_2b_followup_runner", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "CAL", CAL)
    monkeypatch.setattr(module, "MONTHS", MONTHS)
    monkeypatch.setattr(module, "_read", lambda code, generation: (STOCKS[code], {"family": "synthetic", "generation": generation}))
    monkeypatch.setattr(module.shared, "read_industries", lambda: dict.fromkeys(STOCKS, "半導體業"))
    monkeypatch.setattr(module, "assert_producer_idle", lambda: None)
    monkeypatch.setattr(module, "representative_codes", lambda codes: list(codes)[:3])
    monkeypatch.setattr(module, "WORKER_COUNTS", (1,))
    monkeypatch.setattr(module.mo, "pr17_codes", lambda: list(STOCKS))
    monkeypatch.setattr(module.steps, "merged_commits", lambda study: {})
    monkeypatch.setattr(module, "code_identity", lambda: {"commit": "c" * 40})
    root = tmp_path / "scratch"
    root.mkdir()
    for name in ("create_run", "open_run"):
        original = getattr(module, name)
        monkeypatch.setattr(module, name, lambda *a, _f=original, **k: _f(*a, root=root, **k))
    return module


def _cut_after_five(runner: Any, monkeypatch: pytest.MonkeyPatch, out: Path) -> list[str]:
    """Start a full run that stops after five stocks; their codes."""
    job, done = runner.stock_job, list[str]()

    def breaks(one: Any) -> Any:
        if len(done) == 5:
            raise RuntimeError("power cut")
        done.append(one.code)
        return job(one)

    monkeypatch.setattr(runner, "stock_job", breaks)
    with pytest.raises(RuntimeError, match="power cut"):
        runner.run_full(GENERATION, "f2b-20990101", out, 1)
    monkeypatch.setattr(runner, "stock_job", job)
    return done


def test_the_runner_resumes_finishes_one_step_and_draws_it(
    runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, episodes: pd.DataFrame, scanned: Scanned
) -> None:
    assert runner.run_probe(GENERATION)["tried"][0]["workers"] == 1
    out = tmp_path / "counts"
    _cut_after_five(runner, monkeypatch, out)
    runner.run_full(GENERATION, "f2b-20990101", out, 1)
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["stocks_this_time"] == len(STOCKS) - 5 and summary["generation"] == GENERATION and summary["closed"]
    step = steps.read_steps(STUDY, {steps.COUNTS: out})[steps.COUNTS]
    pd.testing.assert_frame_equal(step.table("episodes"), episodes)
    _, events, controls = _summary(episodes, scanned)  # ranking only the decision days gives what ranking every day gives
    pd.testing.assert_frame_equal(step.table("events"), events)
    pd.testing.assert_frame_equal(step.table("controls"), controls)
    assert step.table(steps.PLANNED).empty and set(step.closed) == set(STUDY.comparisons)
    with pytest.raises(steps.RedoStep, match="new folder"):
        runner.run_full(GENERATION, "f2b-20990101", out, 1)  # a finished step is never written over
    page = Path(runner.run_charts(out)["charts"]).read_text(encoding="utf-8")
    assert page.count("<figure") >= len(charts.pick(episodes)) and "事後觀察" not in page


def test_a_resumed_run_never_mixes_two_electronics_classifications(runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    done = _cut_after_five(runner, monkeypatch, tmp_path / "counts")
    before = dict.fromkeys(STOCKS, "半導體業")
    for industry in ("水泥工業", None):  # another side, or no longer classified
        monkeypatch.setattr(runner.shared, "read_industries", lambda now=industry: {**before, done[2]: now})
        with pytest.raises(steps.RedoStep, match=rf"\['{done[2]}'\].*new --run-id"):
            runner.run_full(GENERATION, "f2b-20990101", tmp_path / "counts", 1)
        assert not (tmp_path / "counts" / "summary.json").exists()
    runner.run_full(GENERATION, "f2b-20990101-2", tmp_path / "counts-2", 1)  # a new run counts every stock again
    assert json.loads((tmp_path / "counts-2" / "summary.json").read_text(encoding="utf-8"))["stocks_this_time"] == len(STOCKS)
    monkeypatch.setattr(runner.shared, "read_industries", lambda: {**before, done[2]: "電子零組件業", "1140": "水泥工業"})
    runner.run_full(GENERATION, "f2b-20990101", tmp_path / "counts", 1)  # the same side, or a stock not done yet: one classification still


def test_a_control_chart_tells_its_stop_price_and_uses_the_days_the_count_used(
    runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, episodes: pd.DataFrame
) -> None:
    control = {"code": "1101", "t0": 300, "close": 200.0, "stop_price": 120.0, "risk_share": 0.4}
    case = charts.control_case(control, CAL)
    assert "收盤 200.00" in case.caption and "停損線 120.00" in case.caption and "40.00%" in case.caption
    out = tmp_path / "counts"
    runner.run_full(GENERATION, "f2b-20990101", out, 1)
    broken = STOCKS["1101"].copy()
    broken.iloc[300, broken.columns.get_loc("High")] = float(broken["Low"].iloc[300]) / 2  # Quality is True, the bar is impossible
    monkeypatch.setattr(runner, "_read", lambda code, generation: (broken if code == "1101" else STOCKS[code], {}))
    frames: list[pd.DataFrame] = []

    def render(*args: Any) -> str:
        frames.append(args[3]("1101"))
        return ""

    monkeypatch.setattr(runner.charts, "render", render)
    runner.run_charts(out)
    assert frames[0][["Open", "High", "Low", "Close"]].iloc[300].isna().all() and np.isfinite(frames[0]["Close"].iloc[299])


def test_a_run_id_no_scratch_folder_can_carry_leaves_nothing_behind(runner: Any, tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="--run-id"):
        runner.run_full(GENERATION, "F2B-20990101", tmp_path / "counts", 1)
    assert not (tmp_path / "counts").exists() and not any((tmp_path / "scratch").iterdir())
    name = study_counting_v1.scratch_name("f2b-20990101-abc", GENERATION, "a" * 40)
    assert scratch_runs.RUN_PATTERN.fullmatch(name) and len(name) == 64


def test_this_study_can_only_count(tmp_path: Path) -> None:
    assert STUDY.programs == () and STUDY.labelling == () and STUDY.comparisons == (counts.COMPARISON,)
    assert all((REPO / path).is_file() for path in (STUDY.registration, *STUDY.counting))
    with pytest.raises(steps.StudyStop, match="names no comparison program"):
        steps.open_outcomes(STUDY, cast(steps.Step, None), tmp_path)
