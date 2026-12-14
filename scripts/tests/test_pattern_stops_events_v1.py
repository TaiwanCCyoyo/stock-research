"""Synthetic tests for phase 1 of the pattern-stops study: no prices, no labels, no market data."""

import ast
import json
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest

from research_core import pattern_stops_events_v1 as ev

N = 300


def mask(*indices: int, n: int = N) -> np.ndarray:
    out = np.zeros(n, dtype=bool)
    out[list(indices)] = True
    return out


ALL = np.ones(N, dtype=bool)


def where(values: np.ndarray) -> list[int]:
    return [int(i) for i in np.flatnonzero(values)]


def test_phase_one_never_imports_outcomes_or_grades() -> None:
    tree = ast.parse(Path(ev.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
            imported.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    forbidden = ("multiple_outcomes", "grades", "inference", "momentum_only", "alignment", "pandas")
    assert not [name for name in imported if any(word in name for word in forbidden)]


def test_cooldown_difference_20_is_suppressed_and_21_allowed() -> None:
    assert where(ev.cooled_days(mask(10, 30), ALL)) == [10]
    assert where(ev.cooled_days(mask(10, 31), ALL)) == [10, 31]


def test_cooldown_suppressed_days_do_not_restart_the_clock_and_ineligible_days_are_ignored() -> None:
    assert where(ev.cooled_days(mask(0, 15, 20, 21, 36), ALL)) == [0, 21]
    eligible = ~mask(10)
    assert where(ev.cooled_days(mask(10, 12), eligible)) == [12]


def test_cooldown_rejects_non_boolean_input() -> None:
    with pytest.raises(ValueError):
        ev.cooled_days(cast(Any, np.zeros(N)), ALL)


def test_sequence_takes_first_b_inside_window_and_includes_both_edges() -> None:
    a = mask(100)
    assert where(ev.sequence_event_days(a, mask(101, 103), ALL, (1, 5))) == [101]
    assert where(ev.sequence_event_days(a, mask(105), ALL, (1, 5))) == [105]
    assert where(ev.sequence_event_days(a, mask(106), ALL, (1, 5))) == []
    assert where(ev.sequence_event_days(a, mask(106), ALL, (6, 20))) == [106]
    assert where(ev.sequence_event_days(a, mask(100), ALL, (1, 5))) == []  # same day is not a sequence


def test_sequence_skips_ineligible_b_days_and_clips_at_calendar_end() -> None:
    a = mask(100)
    eligible = ~mask(101)
    assert where(ev.sequence_event_days(a, mask(101, 104), eligible, (1, 5))) == [104]
    assert where(ev.sequence_event_days(mask(N - 3), mask(N - 1), ALL, (1, 120))) == [N - 1]
    assert where(ev.sequence_event_days(mask(N - 1), mask(N - 1), ALL, (1, 5))) == []


def test_sequence_merges_events_sharing_a_b_day_and_applies_row_cooldown() -> None:
    a = mask(100, 103)
    b = mask(110)
    assert where(ev.sequence_event_days(a, b, ALL, (1, 20))) == [110]
    b2 = mask(105, 120, 126)
    # A at 100 -> 105; A at 103 -> 105; no A reaches 120 or 126 inside 1..5
    assert where(ev.sequence_event_days(a, b2, ALL, (1, 5))) == [105]
    a_wide = mask(100, 114, 119)
    days = ev.sequence_event_days(a_wide, mask(101, 115, 120), ALL, (1, 5))
    assert where(days) == [101, 115, 120]
    assert where(ev.sequence_row_events(a_wide, mask(101, 115, 120), ALL, (1, 5))) == [101]  # 115 and 120 are within 20 sessions of 101 and suppressed
    spaced = mask(101, 122)
    assert where(ev.sequence_row_events(mask(100, 121), spaced, ALL, (1, 5))) == [101, 122]  # 21 apart is allowed


def test_sequence_rejects_bad_windows() -> None:
    with pytest.raises(ValueError):
        ev.sequence_event_days(mask(1), mask(2), ALL, (0, 5))


def test_b_without_a_in_prior_120_sessions() -> None:
    b = mask(150, 290)
    a = mask(30)
    kept = ev.b_without_prior_a(b, ALL, a, truncated_history="exclude")
    # 150: prior window 30..149 contains A at 30 -> dropped; 290: window 170..289 is clear -> kept
    assert where(kept) == [290]
    boundary = ev.b_without_prior_a(mask(150), ALL, mask(30), truncated_history="exclude")
    assert where(boundary) == []
    just_outside = ev.b_without_prior_a(mask(151), ALL, mask(30), truncated_history="exclude")
    assert where(just_outside) == [151]  # window 31..150 excludes day 30
    same_day = ev.b_without_prior_a(mask(200), ALL, mask(200), truncated_history="exclude")
    assert where(same_day) == [200]  # strictly prior look-back


def test_b_without_a_truncated_history_option_and_row_cooldown() -> None:
    early = ev.b_without_prior_a(mask(50), ALL, mask(), truncated_history="exclude")
    assert where(early) == []
    assert where(ev.b_without_prior_a(mask(50), ALL, mask(), truncated_history="include")) == [50]
    assert where(ev.b_without_prior_a(mask(150, 160, 171), ALL, mask(), truncated_history="exclude")) == [150, 171]
    with pytest.raises(ValueError):
        ev.b_without_prior_a(mask(150), ALL, mask(), truncated_history="maybe")  # type: ignore[arg-type]


def _stocks(rng: np.random.Generator, n_stocks: int = 40) -> tuple[dict[str, list[np.ndarray]], list[np.ndarray]]:
    eligible = [np.ones(N, dtype=bool) for _ in range(n_stocks)]
    members = {
        "X": [rng.random(N) < 0.2 for _ in range(n_stocks)],
        "Y": [rng.random(N) < 0.2 for _ in range(n_stocks)],
    }
    members["Z"] = [x.copy() for x in members["X"]]  # identical to X
    members["W"] = [x | (rng.random(N) < 0.01) for x in members["X"]]  # X plus a few days
    return members, eligible


def test_pair_screen_redundant_and_feasible_rules() -> None:
    members, eligible = _stocks(np.random.default_rng(7))
    same = ev.screen_pair(ev.count_pair("X", "Z", members, eligible))
    assert same.redundant and same.p_b_given_a == 1.0 and same.p_a_given_b == 1.0
    near = ev.screen_pair(ev.count_pair("X", "W", members, eligible))
    assert near.p_a_given_b is not None and near.p_b_given_a == 1.0 and near.redundant  # P(W|X)=1
    independent = ev.screen_pair(ev.count_pair("X", "Y", members, eligible))
    assert not independent.redundant and independent.p_b_given_a is not None and independent.p_b_given_a < 0.95
    assert independent.cooccur_events >= 100 and independent.cooccur_stocks >= 30 and independent.same_day_feasible


def test_pair_screen_infeasible_below_100_events_or_30_stocks() -> None:
    n_stocks = 40
    eligible = [np.ones(N, dtype=bool) for _ in range(n_stocks)]
    # 99 co-occurring events, one per stock on 40 stocks plus more days on few stocks
    a = [np.zeros(N, dtype=bool) for _ in range(n_stocks)]
    b = [np.zeros(N, dtype=bool) for _ in range(n_stocks)]
    for index in range(33):  # 33 stocks x 3 events spaced 50 apart = 99 events
        for day in (10, 60, 110):
            a[index][day] = b[index][day] = True
        b[index][200] = True  # keep P(A|B) below 0.95
    for index in range(33, n_stocks):
        a[index][5] = True
        b[index][250] = True
    members = {"A": a, "B": b}
    screen = ev.screen_pair(ev.count_pair("A", "B", members, eligible))
    assert screen.cooccur_events == 99 and not screen.same_day_feasible and not screen.redundant
    b[0][160] = a[0][160] = True
    assert ev.screen_pair(ev.count_pair("A", "B", members, eligible)).same_day_feasible
    # 100 events on only 29 stocks is infeasible even though events are enough
    few = [np.zeros(N, dtype=bool) for _ in range(n_stocks)]
    few2 = [np.zeros(N, dtype=bool) for _ in range(n_stocks)]
    for index in range(29):
        for day in (10, 60, 110, 160, 210):
            few[index][day] = few2[index][day] = True
        few2[index][280] = True
    result = ev.screen_pair(ev.count_pair("A", "B", {"A": few, "B": few2}, eligible))
    assert result.cooccur_events == 145 and result.cooccur_stocks == 29 and not result.same_day_feasible


def test_pair_screen_undefined_conditional_is_not_redundant() -> None:
    eligible = [np.ones(N, dtype=bool)]
    empty = [np.zeros(N, dtype=bool)]
    screen = ev.screen_pair(ev.count_pair("A", "B", {"A": empty, "B": [mask(5)]}, eligible))
    assert screen.p_b_given_a is None and screen.p_a_given_b == 0.0 and not screen.redundant


def test_screen_counts_cooled_events_of_the_conditioning_row_with_the_others_raw_state() -> None:
    eligible = [np.ones(N, dtype=bool)]
    # A raw days 10..13 cool to one event (10); B raw state holds on 12 only
    members = {"A": [mask(10, 11, 12, 13)], "B": [mask(12, 100)]}
    counts = ev.count_pair("A", "B", members, eligible)
    assert (counts.a_n, counts.b_n) == (1, 2)
    assert counts.a_with_b_n == 0  # B is not true on A's cooled event day 10
    assert counts.b_with_a_n == 1  # B's cooled event on 12 sits on a raw A day; 100 does not
    assert counts.cooccur_events == 1  # A and B on the same eligible day: day 12
    members = {"A": [mask(10, 11, 12, 13)], "B": [mask(11)]}
    assert ev.count_pair("A", "B", members, eligible).a_with_b_n == 0
    members = {"A": [mask(10, 11)], "B": [mask(10, 11)]}
    both = ev.count_pair("A", "B", members, eligible)
    assert both.a_n == 1 and both.a_with_b_n == 1 and both.b_with_a_n == 1


def test_sequence_b_is_raw_state_not_cooled_b_events() -> None:
    # B raw days 101..104; its own cooldown would keep only 101, but a later A event still finds raw B on 112
    b = mask(101, 102, 103, 104, 112)
    a_events = mask(110)
    assert where(ev.sequence_event_days(a_events, b, ALL, (1, 5))) == [112]
    assert where(ev.sequence_event_days(mask(100), b, ALL, (1, 5))) == [101]


def test_b_without_a_defaults_exclude_short_history_and_count_any_raw_a_day() -> None:
    assert where(ev.b_without_prior_a(mask(50, 200), ALL, mask())) == [200]  # default exclude: 50 has < 120 prior sessions
    assert where(ev.b_without_prior_a(mask(200), ALL, mask(80, 199))) == []  # any raw A day in 80..199
    assert where(ev.b_without_prior_a(mask(200), ALL, mask(80))) == []  # 200 - 120 = 80 is the first day of the window
    assert where(ev.b_without_prior_a(mask(200), ALL, mask(79))) == [200]


def test_screen_pairs_covers_every_unordered_pair() -> None:
    members, eligible = _stocks(np.random.default_rng(3), n_stocks=5)
    screens = ev.screen_pairs(["X", "Y", "Z", "W"], members, eligible)
    assert len(screens) == 6 and {(s.a, s.b) for s in screens} >= {("X", "Z"), ("Y", "W")}
    with pytest.raises(ValueError):
        ev.screen_pairs(["X", "X"], members, eligible)


def _registration(two_b_main: str | None = "Y") -> dict:
    members, eligible = _stocks(np.random.default_rng(11))
    pool = ["X", "Y", "Z"]
    screens = ev.screen_pairs(pool, members, eligible)
    return ev.build_registration(
        pool=pool,
        sequences=[("X", "Y"), ("X", "Z")],
        screens=screens,
        two_b_main=two_b_main,
        mission_commit="abc",
    )


def test_registration_gives_redundant_pairs_no_result_rows_of_either_kind() -> None:
    record = _registration()
    status = {(r["a"], r["b"]): r["status"] for r in record["same_day_pairs"]}
    assert status["X", "Z"] == "redundant" and status["X", "Y"] == "registered"
    rows = record["sequence_rows"]
    # M4 literally: X-Z is redundant, so only X->Y has sequence rows; the withheld pair is recorded
    assert len(rows) == 4 and {r["window"][0] for r in rows} == {1, 6, 21, 61} and {r["b"] for r in rows} == {"Y"}
    assert record["sequence_pairs_withheld"] == [{"a": "X", "b": "Z", "reason": "redundant"}]
    assert record["counts"]["sequence_registered"] == 4 and record["contains_outcomes"] is False
    assert record["choices"]["two_b_main"] == "Y"
    choices = record["choices"]
    assert choices["b_without_a"]["window"] == "d-120..d-1" and choices["b_without_a"]["a"] == "raw A days"
    assert choices["b_without_a"]["truncated_history"] == "exclude"
    assert {"sequence_a", "sequence_b", "screen_unit", "redundancy", "family", "two_way_year_seed", "inseparable_stocks"} <= set(choices)
    assert "no result rows" in choices["redundancy"]


def test_registration_validates_inputs() -> None:
    with pytest.raises(ValueError):
        _registration(two_b_main="not-a-pool-item")
    assert _registration(two_b_main=None)["choices"]["two_b_main"] is None
    members, eligible = _stocks(np.random.default_rng(11))
    screens = ev.screen_pairs(["X", "Y"], members, eligible)
    with pytest.raises(ValueError):
        ev.build_registration(pool=["X", "Y", "Z"], sequences=[], screens=screens, two_b_main=None, mission_commit="abc")
    with pytest.raises(KeyError):
        ev.sequence_rows([("X", "Q")], {})


def test_registration_writer_is_no_replace_and_rejects_outcomes(tmp_path: Path) -> None:
    record = _registration()
    target = tmp_path / "out" / "wp2-registration.json"
    target.parent.mkdir()
    digest = ev.write_registration(target, record, scratch=tmp_path / "out" / ".scratch")
    assert json.loads(target.read_text(encoding="utf-8"))["schema"] == ev.REGISTRATION_SCHEMA and len(digest) == 64
    with pytest.raises(FileExistsError):
        ev.write_registration(target, record, scratch=tmp_path / "out" / ".scratch")
    with pytest.raises(ValueError):
        ev.write_registration(tmp_path / "out" / "other.json", {**record, "contains_outcomes": True}, scratch=tmp_path / "out" / ".scratch")
