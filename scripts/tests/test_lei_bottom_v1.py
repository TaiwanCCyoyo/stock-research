"""Synthetic tests of the Lei bottom rules and scoring (`lei-bottom.v1`); no market data is read.

The cases are the ones mission V10 asks WP0 to show, plus the counterexamples of the two reviews.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import lei_bottom_scoring_v1 as sc
from research_core import lei_bottom_v1 as lei
from research_core import ma_bull_terrain_v1 as mbt
from research_core.lei_bottom_v1 import DOWN, UNDECIDED, UNKNOWN, UP

N = 200
T0 = 10


def _path(values: dict[int, float], missing: tuple[int, ...] = (), base: float = 100.0) -> tuple[np.ndarray, np.ndarray]:
    """Closes at `base` except on the given sessions after t0; `missing` sessions are not valid (ATR0 is 1)."""
    close = np.full(N, base)
    for k, v in values.items():
        close[T0 + k] = v
    valid = np.ones(N, dtype=bool)
    for k in missing:
        valid[T0 + k] = False
        close[T0 + k] = np.nan
    return close, valid


def _race(values: dict[int, float], missing: tuple[int, ...] = (), **kw: Any) -> lei.Race:
    close, valid = _path(values, missing)
    return lei.race(close, valid, T0, 1.0, N - 1, **kw)


# --- outcome (V3) ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "missing", "kind", "day"),
    [
        ({1: 104.0}, (), UP, 1),  # exactly on the upper line, first day
        ({3: 96.0, 5: 110.0}, (), DOWN, 3),  # exactly on the lower line first
        ({10: 105.0}, (5,), UNKNOWN, 5),  # missing before the line was reached
        ({3: 105.0}, (5,), UP, 3),  # same valid days as the next case, but decided on day 3
        ({3: 103.9}, (5,), UNKNOWN, 5),
        ({}, (), UNDECIDED, None),
        ({120: 104.0}, (), UP, 120),
        ({121: 110.0}, (), UNDECIDED, None),
        ({5: 104.0 - 1e-9}, (), UP, 5),  # floating-point noise only
        ({5: 103.99}, (), UNDECIDED, None),
    ],
)
def test_the_first_line_or_the_first_missing_day_decides(values: dict[int, float], missing: tuple[int, ...], kind: int, day: int | None) -> None:
    result = _race(values, missing)
    assert (result.kind, result.day) == (kind, day)


def test_a_missing_day_can_be_stepped_over_only_in_the_sensitivity() -> None:
    assert _race({10: 105.0}, (5,), skip_missing=True).kind == UP
    assert _race({}, (5,), skip_missing=True).kind == UNDECIDED
    assert _race({25: 105.0}, (30,), horizon=20).kind == UNDECIDED  # the short window ends before both


def test_a_lower_line_at_or_below_zero_is_marked_and_never_reached() -> None:
    close, valid = _path({5: 0.5}, base=3.0)
    result = lei.race(close, valid, T0, 1.0, N - 1)
    assert result.lower_unreachable and result.kind == UNDECIDED
    assert not _race({}).lower_unreachable


def test_the_window_must_fit_and_t0_must_be_usable() -> None:
    close, valid = _path({})
    with pytest.raises(IndexError):
        lei.race(close, valid, N - lei.HORIZON, 1.0, N - 1)
    with pytest.raises(ValueError, match="positive ATR"):
        lei.race(close, valid, T0, 0.0, N - 1)


def test_unknown_reasons_tell_a_stop_from_a_gap() -> None:
    status = np.full(N, mbt.DAY_VALID, dtype=np.int8)
    status[20], status[30], status[150:] = mbt.DAY_SUSPENDED, mbt.DAY_MISSING, mbt.DAY_MISSING
    assert [lei.unknown_reason(status, d, N - 1) for d in (20, 30, 150)] == ["suspended", "missing", "ended"]


# --- events (V1) -----------------------------------------------------------------------------------------


def test_cooldown_needs_more_than_120_sessions_and_ignores_days_outside_the_sample() -> None:
    state = np.zeros(600, dtype=np.int8)
    state[[5, 50, 170, 171, 291, 292, 590]] = 1  # 170 is 120 after 50; 171 is 121 after it; 291 is 120 after 171
    eligible = np.ones(600, dtype=bool)
    assert lei.select_events(state, eligible, 10, 500) == (50, 171, 292)
    eligible[171] = False
    assert lei.select_events(state, eligible, 10, 500) == (50, 291)


def test_w_is_true_when_either_column_is_and_unknown_only_without_a_true_one() -> None:
    lw = [1, 1, 0, -1, 0, -1]
    lower = [1, -1, -1, 1, 0, -1]
    assert lei.merge_states(lw, lower).tolist() == [1, 1, -1, 1, 0, -1]


def test_an_unknown_day_is_not_a_proven_absence() -> None:
    b, w = np.array([0, 0, 0, -1, 0, 0, 0]), np.array([0, 0, 0, 0, 0, 0, 0])
    assert lei.proven_none((b, w)).tolist() == [True, True, True, False, True, True, True]
    assert lei.proven_none((b, w), 3).tolist() == [False, False, True, False, False, False, True]


# --- matching inputs and controls (V2) ----------------------------------------------------------------------


def test_matching_inputs_by_hand() -> None:
    n = 200
    close = np.arange(100.0, 100.0 + n, dtype=np.float64)
    close[150] = 400.0
    valid = np.ones(n, dtype=bool)
    valid[140] = False
    out = lei.covariates(close, valid, np.full(n, 2.0), np.full(n, 1e6))
    assert out["ret20"][180] == pytest.approx(280 / 260 - 1) and out["ret60"][180] == pytest.approx(280 / 220 - 1)
    assert out["dd120"][180] == pytest.approx(280 / 400 - 1) and out["atrp"][180] == pytest.approx(2 / 280)
    assert out["liq"][180] == pytest.approx(math.log1p(1e6)) and out["ret5"][180] == pytest.approx(280 / 275 - 1)
    assert math.isnan(out["ret20"][160]) and math.isnan(out["dd120"][118]) and not math.isnan(out["dd120"][119])
    assert all(math.isnan(values[140]) for values in out.values())
    bad = lei.covariates(close, valid, np.zeros(n), np.full(n, np.nan))
    assert math.isnan(bad["atrp"][180]) and math.isnan(bad["liq"][180])


def test_ranks_share_ties_and_sit_between_zero_and_one() -> None:
    assert lei.percentile_ranks([[1.0], [3.0], [3.0], [9.0]]).ravel().tolist() == [0.125, 0.5, 0.5, 0.875]


def _choose(ranks: list[list[float]], allowed: list[bool] | None = None) -> lei.Chosen:
    table = np.array(ranks, dtype=np.float64)
    mask = np.ones(len(table), dtype=bool) if allowed is None else np.array(allowed)
    return lei.choose_controls(np.array([0.5]), table, mask, (np.arange(len(table))[::-1],))


def test_the_caliper_edge_is_inside_and_equal_distances_take_the_smaller_code() -> None:
    chosen = _choose([[0.75], [0.25], [0.5], [0.7500001]])
    assert chosen.in_caliper == 3 and sorted(chosen.rows.tolist()) == [0, 1, 2]
    assert chosen.rows.tolist() == [2, 1, 0]  # the tie key here is smaller for row 1 than for row 0
    third = 0.1 + 0.2 + 0.2  # 0.5 with rounding noise must still tie
    noisy = lei.choose_controls(np.array([third]), np.array([[0.6], [0.4], [0.6], [0.4]]), np.ones(4, dtype=bool), (np.array([3, 2, 1, 0]),))
    assert noisy.rows.tolist() == [3, 2, 1, 0]


def test_two_candidates_are_not_enough_and_five_are_the_most() -> None:
    assert not _choose([[0.5], [0.51], [0.9]]).matched
    assert _choose([[0.5], [0.51], [0.9]]).in_caliper == 2
    assert len(_choose([[0.5 + k / 100] for k in range(9)]).rows) == 5
    assert not _choose([[0.5], [0.51], [0.52]], [True, True, False]).matched


def test_a_flat_input_is_comparable_only_when_the_means_agree() -> None:
    flat, w = np.full((4, 1), 0.5), np.ones(4)
    assert lei.standardized_differences(flat, flat, w).tolist() == [0.0]
    different = lei.standardized_differences(flat, np.full((4, 1), 0.6), w)
    assert math.isinf(different[0]) and lei.comparability(different, 0.0) == "not_comparable"


@pytest.mark.parametrize(
    ("worst", "unmatched", "answer"),
    [(0.10, 0.2, "comparable"), (-0.11, 0.0, "limited"), (0.25, 0.0, "limited"), (0.26, 0.0, "not_comparable"), (0.0, 0.21, "not_comparable")],
)
def test_comparability_edges(worst: float, unmatched: float, answer: str) -> None:
    assert lei.comparability(np.array([0.0, worst]), unmatched) == answer


# --- the hand example of V3 -----------------------------------------------------------------------------------------


def _tables(groups: list[tuple[int, list[int]]], years: list[int] | None = None, codes: list[str] | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One row per event with its outcome, and its controls with weights 1/K; every stock-day is distinct."""
    n = len(groups)
    events = pd.DataFrame({
        "event_id": np.arange(n),
        "code": codes or [f"E{i}" for i in range(n)],
        "t0": np.arange(n) * 7,
        "year": years or [2012 + i % 14 for i in range(n)],
        "kind": [kind for kind, _ in groups],
    })
    rows = [(i, f"C{i}_{j}", i * 7, 1 / len(controls), kind) for i, (_, controls) in enumerate(groups) for j, kind in enumerate(controls)]
    pairs = pd.DataFrame(rows, columns=pd.Index(["event_id", "code", "t", "weight", "kind"]))
    for frame in (events, pairs):
        frame["reason"] = np.where(frame["kind"] == UNKNOWN, "missing", "")
        for name in sc.RANKS:
            frame[name] = 0.5
    return events, pairs


HAND = [(UP, [UP, DOWN, UNKNOWN]), (UNKNOWN, [UP, UP, DOWN]), (UNDECIDED, [UP, DOWN, DOWN, UNDECIDED])]


def test_every_number_of_the_hand_example() -> None:
    events, pairs = _tables(HAND)
    s = sc.Sample.build(events, pairs)
    raw_event, raw_control = sc.raw_shares(s.e_kind), sc.raw_shares(s.p_kind, s.p_weight)
    assert [raw_event[k] for k in ("up", "down", "undecided", "unknown")] == pytest.approx([1 / 3, 0, 1 / 3, 1 / 3])
    assert [raw_control[k] for k in ("up", "down", "undecided", "unknown")] == pytest.approx([5 / 12, 7 / 18, 1 / 12, 1 / 9])
    event, pair = sc.weights(s)
    assert event.tolist() == [1, 0, 1]
    assert [float(pair[s.p_kind == k].sum()) for k in (UP, DOWN, UNDECIDED)] == pytest.approx([0.75, 1.0, 0.25])
    assert sc.sides(s, sc.DECIDED, event, pair) == pytest.approx((1.0, 0.75 / 1.75))
    assert sc.sides(s, sc.ALL_KNOWN, event, pair) == pytest.approx((0.5, 0.375))
    assert sc.difference(sc.DECIDED)(s, event, pair) * 100 == pytest.approx(57.142857)
    assert sc.difference(sc.ALL_KNOWN)(s, event, pair) * 100 == pytest.approx(12.5)
    assert sc.sides(s, sc.HALF_UNDECIDED, event, pair) == pytest.approx((0.75, (0.75 + 0.125) / 2))


def test_the_unknown_gate_keeps_the_original_weights_and_tells_no_outcome() -> None:
    report = sc.unknown_gate(*_tables(HAND))
    assert report["event"]["unknown_rate"] == pytest.approx(1 / 3) and report["control"]["unknown_rate"] == pytest.approx(1 / 9)
    assert report["event"]["weight"] == 3 and report["control"]["weight"] == pytest.approx(3)  # E2's controls stay in the denominator
    assert report["stop"] and not report["event"]["passes"] and not report["control"]["passes"]
    assert report["control"]["unknown_weight_by_reason"] == pytest.approx({"suspended": 0, "missing": 1 / 3, "ended": 0})

    def names(value: Any) -> set[str]:
        return {str(k) for k in value} | {n for v in value.values() for n in names(v)} if isinstance(value, dict) else set()

    assert not any(word in name for name in names(report) for word in ("up", "down", "undecided", "estimate", "difference"))
    # any other ending of the known rows gives the very same report
    flipped = [(UNKNOWN if e == UNKNOWN else DOWN, [UNKNOWN if c == UNKNOWN else UP for c in cs]) for e, cs in HAND]
    assert sc.unknown_gate(*_tables(flipped)) == report


def test_dropping_or_reweighting_would_have_hidden_the_unknown_rate() -> None:
    """The review's counterexample: after the unknown rows are gone the rate is 0; before, it is over 10%."""
    groups = [(UP, [UP, DOWN, UP])] * 17 + [(UNKNOWN, [UP, DOWN, UP])] * 2 + [(UP, [UNKNOWN, DOWN, UP])]
    report = sc.unknown_gate(*_tables(groups))
    assert report["event"]["unknown_rate"] == pytest.approx(0.10) and report["event"]["passes"]  # 10% exactly passes
    assert report["control"]["unknown_rate"] == pytest.approx(1 / 60)
    assert not sc.unknown_gate(*_tables([*groups, (UNKNOWN, [UP, UP, UP])]))["event"]["passes"]
    s = sc.Sample.build(*_tables(groups))
    event, pair = sc.weights(s)
    assert event.sum() == 18 and pair.sum() == pytest.approx(18) and pair[s.p_kind == UNKNOWN].sum() == 0


def test_a_group_whose_controls_are_all_unknown_leaves_both_sides() -> None:
    s = sc.Sample.build(*_tables([(UP, [UNKNOWN] * 3), (DOWN, [UP, DOWN, UP])]))
    event, pair = sc.weights(s)
    assert event.tolist() == [0, 1] and pair.tolist() == pytest.approx([0, 0, 0, 1 / 3, 1 / 3, 1 / 3])


def test_bad_tables_are_refused() -> None:
    events, pairs = _tables(HAND)
    with pytest.raises(ValueError, match="sum to 1"):
        sc.Sample.build(events, pairs.assign(weight=0.3))
    with pytest.raises(ValueError, match="without its event"):
        sc.Sample.build(events.iloc[:2], pairs)
    with pytest.raises(ValueError, match="sample period"):
        sc.Sample.build(events.assign(year=2010), pairs)
    with pytest.raises(ValueError, match="known reason"):
        sc.unknown_gate(events.assign(reason=""), pairs)


# --- the headline counterexample: decided share up, whole share down -------------------------------------------------------


def _shares(event: tuple[int, int, int], control: tuple[int, int, int], scale: int = 10, seed: int = 1) -> tuple[pd.DataFrame, pd.DataFrame]:
    """`scale` events per percent with the given up, down and undecided percentages; three controls each."""
    rng = np.random.default_rng(seed)
    n = 100 * scale
    e = rng.permutation(np.repeat([UP, DOWN, UNDECIDED], [k * scale for k in event]))
    c = rng.permutation(np.repeat([UP, DOWN, UNDECIDED], [3 * k * scale for k in control])).reshape(n, 3)
    codes = [f"E{i % 200}" for i in range(n)]
    return _tables([(int(k), [int(x) for x in row]) for k, row in zip(e, c, strict=True)], codes=codes)


def _judged(tables: tuple[pd.DataFrame, pd.DataFrame], score: sc.Score, rounds: int = 200) -> dict[str, Any]:
    s = sc.Sample.build(*tables)
    return sc.evaluate(s, sc.difference(score), comparability="comparable", unknown_passes=True, rounds=rounds, score=score)


def test_more_of_the_decided_can_mean_fewer_of_all() -> None:
    tables = _shares((30, 10, 60), (40, 40, 20))
    main, whole = _judged(tables, sc.DECIDED), _judged(tables, sc.ALL_KNOWN)
    assert main["estimate"] == pytest.approx(0.25) and whole["estimate"] == pytest.approx(-0.10)
    assert (main["event_share"], main["control_share"]) == pytest.approx((0.75, 0.5))
    p = sc.judge({"P1": main, "P2": main})
    s2 = sc.judge({"P1": whole, "P2": whole})
    assert p["P1"]["verdict"] == "helpful" and s2["P1"]["verdict"] == "reverse"
    answer = sc.headline(p, s2)
    assert answer["shape"] == "supported"
    assert answer["sentences"][0] == "底部 2B：已分出勝負的方向偏多；整體先達上線未見優勢"
    assert not any("比較常先漲" in line for line in answer["sentences"])


# --- estimates (V4, V5) ---------------------------------------------------------------------------------------------------------


def _random_tables(n: int, effect: float, seed: int, undecided: float = 0.1) -> tuple[pd.DataFrame, pd.DataFrame]:
    rng = np.random.default_rng(seed)

    def draw(p: float, size: int) -> np.ndarray:
        return np.where(rng.random(size) < undecided, UNDECIDED, np.where(rng.random(size) < p, UP, DOWN))

    events, controls = draw(0.5 + effect, n), draw(0.5, 5 * n).reshape(n, 5)
    return _tables([(int(e), [int(x) for x in row]) for e, row in zip(events, controls, strict=True)], codes=[f"E{i % 150}" for i in range(n)])


def test_no_effect_is_rarely_called_and_a_known_effect_comes_back() -> None:
    ps, inside = [], 0
    for seed in range(12):
        item = _judged(_random_tables(600, 0.0, seed), sc.DECIDED, rounds=200)
        assert item["valid_rounds"] == 200 and item["enough_rounds"]
        ps.append(item["p"])
        inside += item["low"] <= 0 <= item["high"]
    assert inside >= 10 and sum(p <= 0.025 for p in ps) <= 2 and max(ps) > 0.3
    found = _judged(_random_tables(6000, 0.10, 99), sc.DECIDED)
    assert found["estimate"] == pytest.approx(0.10, abs=0.02) and found["low"] < 0.10 < found["high"] and found["p"] < 0.01


def test_the_adjusted_estimate_equals_the_plain_one_without_imbalance_and_removes_a_built_in_bias() -> None:
    events, pairs = _random_tables(3000, 0.0, 5, undecided=0.0)
    rng = np.random.default_rng(6)
    for frame, shift in ((events, 0.1), (pairs, 0.0)):
        for name in sc.RANKS:
            frame[name] = rng.random(len(frame)) * 0.9
        frame["rank_ret20"] += shift
        frame["kind"] = np.where(rng.random(len(frame)) < frame["rank_ret20"], UP, DOWN)
    s = sc.Sample.build(events, pairs)
    weights = sc.weights(s)
    assert sc.difference(sc.DECIDED)(s, *weights) == pytest.approx(0.10, abs=0.02)
    assert sc.adjusted_difference(s, *weights) == pytest.approx(0.0, abs=0.02)


def _untouched(*_: Any) -> float:
    raise AssertionError("a closed comparison must not read an outcome")


CLOSED = [
    ("comparable", False, ["unknown_over_limit"]),
    ("not_comparable", True, ["not_comparable"]),
    ("not_comparable", False, ["unknown_over_limit", "not_comparable"]),
]


@pytest.mark.parametrize(("comparability", "passes", "reasons"), CLOSED)
def test_a_closed_comparison_computes_nothing_and_keeps_its_holm_place(
    comparability: str, passes: bool, reasons: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    tables = _tables(HAND)
    s = sc.Sample.build(*tables)
    for name in ("weights", "bootstrap", "minimum", "sides"):
        monkeypatch.setattr(sc, name, _untouched)
    item = sc.evaluate(s, _untouched, comparability=comparability, unknown_passes=passes, score=sc.DECIDED)
    assert item == {"determinable": False, "enough_rounds": False, "p": 1.0, "closed": reasons}
    monkeypatch.setattr(sc.Sample, "build", _untouched)
    every = sc.main_pair_sensitivities(*tables, comparability=comparability, unknown_passes=passes)
    assert set(every) == {"S1", "S2", "S3", "S4", "S5", "S6", "S9", "S11"} and all(v == item for v in every.values())
    judged = sc.judge({"P1": item, "P2": _item(p=0.024)})
    assert judged["P1"]["verdict"] == "undeterminable" and judged["P2"]["verdict"] == "helpful"
    assert sc.judge({"P1": item, "P2": _item(p=0.03)})["P2"]["verdict"] == "no_difference"  # still a family of two


@pytest.mark.parametrize(
    ("comparability", "passes"), [(("comparable",) * 2, (True, False)), (("comparable",) * 2, (False, True)), (("limited", "not_comparable"), (True, True))]
)
def test_one_closed_cell_closes_an_interaction_before_any_outcome(comparability: Any, passes: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s = sc.Sample.build(*_tables(HAND))
    for name in ("weights", "bootstrap", "minimum", "difference"):
        monkeypatch.setattr(sc, name, _untouched)
    item = sc.interaction(s, np.array([True, False, True]), comparability=comparability, unknown_passes=passes, condition_passes=True)
    assert item["p"] == 1.0 and not item["determinable"] and set(item) == {"determinable", "enough_rounds", "p", "closed"}
    assert sc.judge_interactions({"I1": item})["I1"]["verdict"] == "undeterminable"
    with pytest.raises(ValueError, match="one answer per cell"):
        sc.interaction(s, np.array([True, False, True]), comparability=("comparable",), unknown_passes=(True,), condition_passes=True)


def test_unknown_controls_only_reweigh_their_own_group() -> None:
    s = sc.Sample.build(*_tables([(UP, [UP, UNKNOWN, UNKNOWN]), (DOWN, [DOWN, DOWN, DOWN])]))
    _, pair = sc.weights(s)
    assert pair.tolist() == pytest.approx([1, 0, 0, 1 / 3, 1 / 3, 1 / 3])


def test_a_bootstrap_round_rescales_controls_to_the_event() -> None:
    events, pairs = _tables([(UP, [UP, DOWN, DOWN])])
    s = sc.Sample.build(events, pairs)
    names = np.unique(["E0", "C0_0", "C0_1", "C0_2"]).tolist()
    draws = np.zeros(s.stocks, dtype=np.int64)
    draws[names.index("E0")], draws[names.index("C0_0")], draws[names.index("C0_1")] = 2, 1, 3
    blocks = np.zeros(s.blocks, dtype=np.int64)
    blocks[2012 - lei.FIRST_YEAR] = 3
    event, pair = sc.weights(s, draws, blocks)
    assert event.tolist() == [6] and pair.tolist() == pytest.approx([1.5, 4.5, 0])
    draws[[names.index(n) for n in ("C0_0", "C0_1")]] = 0
    assert sc.weights(s, draws, blocks)[0].tolist() == [0]  # no control drawn: the group sits this round out


def test_blocks_cover_every_year_and_half_years_for_s11() -> None:
    events, pairs = _tables(HAND)
    assert sc.Sample.build(events, pairs).blocks == 16
    s = sc.Sample.build(events.assign(half=[0, 1, 0]), pairs, half_year_blocks=True)
    assert s.blocks == 31 and s.e_block.tolist() == [2, 5, 6]


def test_sensitivities_change_only_what_they_name() -> None:
    events, pairs = _tables([(UP, [UP, DOWN, UNKNOWN]), (UNKNOWN, [UP, UP, DOWN]), (DOWN, [DOWN, UP, UNDECIDED])])
    for frame in (events, pairs):
        frame["kind_skip"] = np.where(frame["kind"] == UNKNOWN, UP, frame["kind"])
        frame["full"] = frame["kind"] != UNKNOWN
        frame["half"] = 0
    pairs.loc[0, "full"] = False
    out = sc.main_pair_sensitivities(events, pairs, comparability="comparable", unknown_passes=True, rounds=20)
    assert set(out) == {"S1", "S2", "S3", "S4", "S5", "S6", "S9", "S11"}
    assert out["S5"]["event_share"] == pytest.approx(1 / 3) and out["S6"]["event_share"] == pytest.approx(2 / 3)
    assert out["S5"]["control_share"] > out["S6"]["control_share"]
    assert out["S3"]["event_share"] == pytest.approx(2 / 3)
    assert out["S4"]["control_share"] == pytest.approx((1 / 3) / (1 + 2 / 3))  # group one keeps its DOWN control only


# --- minimum sample, verdicts and headline (V4) ----------------------------------------------------------------------------------


def _side(per_year: dict[int, int], stocks: int = 60) -> dict[str, Any]:
    year = np.concatenate([np.full(n, y) for y, n in per_year.items()])
    day = np.arange(len(year))
    return sc.side_minimum(day % stocks, day, year)


def test_minimum_needs_both_halves_and_counts_a_stock_day_once() -> None:
    good = {2012: 40, 2013: 40, 2014: 40, 2019: 60, 2020: 60, 2021: 60}
    assert _side(good)["enough"]
    assert not _side(good, stocks=49)["enough"]
    assert not _side({**good, 2014: 9, 2012: 71})["enough"]  # two early years with 10
    assert not _side({2012: 33, 2013: 33, 2014: 33, 2019: 100, 2020: 100, 2021: 100})["enough"]  # 99 early events
    assert not _side({2012: 40, 2013: 40, 2014: 40, 2019: 60, 2020: 60, 2021: 59})["enough"]  # 299 in all
    twice = sc.side_minimum(np.array([1, 1, 2]), np.array([5, 5, 5]), np.array([2012] * 3))
    assert twice["count"] == 2


def test_minimum_needs_fifty_of_each_outcome_once_outcomes_are_known() -> None:
    year = np.repeat([2012, 2013, 2014, 2019, 2020, 2021], 60)
    day = np.arange(len(year))
    up = day >= 49
    assert not sc.side_minimum(day % 60, day, year, up, ~up)["enough"]
    up = day >= 50
    assert sc.side_minimum(day % 60, day, year, up, ~up)["enough"]


def _item(
    estimate: float = 0.05, early: float = 0.03, late: float = 0.03, low: float = 0.02, high: float = 0.08, p: float = 0.001, **kw: Any
) -> dict[str, Any]:
    base = {"estimate": estimate, "early": early, "late": late, "low": low, "high": high, "p": p, "determinable": True, "enough_rounds": True}
    return {**base, **kw}


NULL = _item(0.0, 0.0, 0.0, -0.01, 0.01, 0.9)
UNSURE = _item(determinable=False)


@pytest.mark.parametrize(
    ("item", "answer"),
    [
        (_item(), "helpful"),
        (_item(0.03, 0.015, 0.015), "helpful"),  # every edge counts as reached
        (_item(early=0.014), "no_difference"),
        (_item(0.0299), "no_difference"),
        (_item(p=0.2), "no_difference"),
        (_item(-0.03, -0.01, -0.05, -0.05, -0.01), "reverse"),
        (_item(determinable=False), "undeterminable"),
        (_item(enough_rounds=False), "undeterminable"),
        (_item(early=math.nan), "undeterminable"),
    ],
)
def test_each_verdict(item: dict[str, Any], answer: str) -> None:
    assert sc.judge({"P1": item, "P2": NULL})["P1"]["verdict"] == answer


def test_an_undeterminable_item_keeps_its_place_in_holm() -> None:
    at_two = _item(p=0.03)  # passes alone (0.05), not as the smaller of two (0.025)
    assert sc.judge({"P1": at_two, "P2": _item(p=0.0001, determinable=False)})["P1"]["verdict"] == "no_difference"
    assert sc.judge({"P1": _item(p=0.024), "P2": UNSURE})["P1"]["verdict"] == "helpful"
    assert sc.judge({"P1": at_two, "P2": _item(p=0.01)})["P1"]["verdict"] == "helpful"  # Holm's second step


def _headline(p1: dict[str, Any], p2: dict[str, Any], s1: dict[str, Any] = NULL, s2: dict[str, Any] = NULL, **kw: Any) -> dict[str, Any]:
    return sc.headline(sc.judge({"P1": p1, "P2": p2}), sc.judge({"P1": s1, "P2": s2}), **kw)


def test_overall_shapes() -> None:
    reverse = _item(-0.05, -0.05, -0.05, -0.08, -0.02)
    below, at = _item(0.01, 0, 0, -0.01, 0.0299, 0.5), _item(0.01, 0, 0, -0.01, 0.03, 0.5)
    assert _headline(_item(), UNSURE)["shape"] == "supported"
    assert _headline(reverse, below)["shape"] == "not_supported"
    assert _headline(below, below)["shape"] == "not_supported"
    assert _headline(reverse, at)["shape"] == "undetermined"  # the interval still reaches 3 pp
    assert _headline(below, UNSURE)["shape"] == "undetermined"


def test_wording_follows_the_whole_share() -> None:
    assert _headline(_item(), NULL, s1=_item())["sentences"] == ["底部 2B：比較常先漲"]
    positive = _item(0.02, 0.01, 0.01, -0.01, 0.05, 0.2)
    assert _headline(_item(), NULL, s1=positive)["sentences"] == ["底部 2B：已分出勝負的方向偏多；未確認整體優勢"]
    assert _headline(_item(), NULL, s1=_item(-0.01, 0, 0, -0.03, 0.01, 0.4))["sentences"] == ["底部 2B：已分出勝負的方向偏多；整體先達上線未見優勢"]


NO_ANSWER = sc.placeholder(["not_comparable"])


def _beside(p1: dict[str, Any], p2: dict[str, Any], **items: tuple[dict[str, Any], dict[str, Any]]) -> dict[str, Any]:
    """The headline with a helpful S2 for P1, and `items` as (P1's, P2's) sensitivity records."""
    judged = {name: sc.judge({"P1": a, "P2": b}) for name, (a, b) in items.items()}
    return _headline(p1, p2, s1=_item(), sensitivities=judged)


def _kinds(answer: dict[str, Any]) -> list[tuple[str, str | None, str]]:
    return [(w["comparison"], w["item"], w["kind"]) for w in answer["warnings"]]


def test_a_flip_needs_an_answer_on_both_sides() -> None:
    same = _beside(_item(), NULL, S1=(_item(), NULL), S5=(NULL, NULL), S7=(NULL, _item()))
    assert same["warnings"] == [] and same["sentences"] == ["底部 2B：比較常先漲"]  # S5 bounds and S7 never reach the headline
    counts = {side: {"count": 400, "enough": True} for side in ("event", "control")}
    lost = _beside(_item(minimum=counts), NULL, S9=(_item(0.01, 0, 0, -0.01, 0.03, 0.4, minimum=counts), NULL))
    assert _kinds(lost) == [("P1", "S9", "flip")] and lost["sentences"] == ["底部 2B：比較常先漲（換一種固定算法會翻面）"]
    beside = lost["warnings"][0]
    assert beside["main"] == {"verdict": "helpful", "event": 400, "control": 400, "estimate": 0.05, "low": 0.02, "high": 0.08, "p": 0.001}
    assert (beside["sensitivity"]["verdict"], beside["sensitivity"]["estimate"]) == ("no_difference", 0.01)  # not a reverse effect
    gained = _beside(NULL, NULL, S4=(NULL, _item()))
    assert _kinds(gained) == [("P2", "S4", "flip")] and gained["sentences"] == []  # no sentence to end, still said


@pytest.mark.parametrize(
    ("record", "reasons"),
    [
        (NO_ANSWER, ["not_comparable"]),
        (sc.placeholder(["unknown_over_limit", "not_comparable"]), ["unknown_over_limit", "not_comparable"]),
        (_item(determinable=False), ["below_minimum"]),
        (_item(enough_rounds=False), ["too_few_valid_rounds"]),
        (_item(early=float("nan")), ["no_estimate"]),
    ],
)
@pytest.mark.parametrize("item", sc.SUFFIX_ITEMS)
def test_a_sensitivity_without_an_answer_is_named_with_its_reason_and_is_no_flip(item: str, record: dict[str, Any], reasons: list[str]) -> None:
    helpful = _beside(_item(), NULL, **{item: (record, NULL)})
    assert _kinds(helpful) == [("P1", item, "undeterminable")] and helpful["warnings"][0]["reasons"] == reasons
    assert helpful["sentences"] == [f"底部 2B：比較常先漲（其中 {item} 判定不了）"] and helpful["shape"] == "supported"
    assert helpful["warnings"][0]["text"] == f"底部 2B：其中 {item} 判定不了：{'、'.join(sc.REASON_NAMES[r] for r in reasons)}"
    quiet = _beside(NULL, NULL, **{item: (record, NULL)})
    assert _kinds(quiet) == [("P1", item, "undeterminable")] and quiet["sentences"] == [] and quiet["shape"] == "not_supported"


def test_both_warnings_stay_and_belong_to_their_own_comparison() -> None:
    both = _beside(_item(), _item(), S8=(_item(), NO_ANSWER), S3=(_item(), NULL))
    assert _kinds(both) == [("P2", "S3", "flip"), ("P2", "S8", "undeterminable")]
    assert both["sentences"][0] == "底部 2B：比較常先漲"
    assert both["sentences"][1].endswith("（換一種固定算法會翻面）（其中 S8 判定不了）")


def test_no_sensitivity_stands_in_for_a_main_comparison_without_an_answer() -> None:
    for main, reason in ((NO_ANSWER, "not_comparable"), (UNSURE, "below_minimum")):
        answer = _beside(main, NULL, S1=(_item(), NULL), S9=(_item(), NULL), S8=(NO_ANSWER, NULL))
        assert _kinds(answer) == [("P1", None, "undeterminable")] and answer["warnings"][0]["reasons"] == [reason]
        assert answer["shape"] == "undetermined" and answer["sentences"] == []
        assert answer["warnings"][0]["text"].startswith("底部 2B：主比較判定不了：")


# --- subgroup differences (V6) ------------------------------------------------------------------------------------------------------


def test_the_interaction_tests_the_difference_in_differences() -> None:
    on, off = _random_tables(1500, 0.15, 1, 0.0), _random_tables(1500, 0.0, 2, 0.0)
    events = pd.concat([on[0], off[0].assign(event_id=off[0]["event_id"] + 1500)], ignore_index=True)
    events["t0"] = np.arange(len(events))
    pairs = pd.concat([on[1], off[1].assign(event_id=off[1]["event_id"] + 1500, code="X" + off[1]["code"])], ignore_index=True)
    s = sc.Sample.build(events, pairs)
    item = sc.interaction(s, np.arange(3000) < 1500, comparability=("comparable", "limited"), unknown_passes=(True, True), condition_passes=True, rounds=200)
    assert item["estimate"] == pytest.approx(item["cells"]["on"]["estimate"] - item["cells"]["off"]["estimate"])
    assert item["estimate"] == pytest.approx(0.15, abs=0.05) and item["determinable"]
    judged = sc.judge_interactions({"I1": item, **{f"I{k}": UNSURE for k in range(2, 9)}})
    assert judged["I1"]["verdict"] == "better" and judged["I1"]["confirmation_candidate"]
    mirrored = sc.interaction(
        s, np.arange(3000) >= 1500, comparability=("comparable", "limited"), unknown_passes=(True, True), condition_passes=True, rounds=200
    )
    assert mirrored["estimate"] == pytest.approx(-item["estimate"])
    assert sc.judge_interactions({"I1": mirrored})["I1"]["verdict"] == "worse"


def test_eight_differences_share_one_holm_family() -> None:
    assert sc.judge_interactions({f"I{k}": _item(p=0.007) if k == 1 else NULL for k in range(1, 9)})["I1"]["verdict"] == "no_difference"
    assert sc.judge_interactions({f"I{k}": _item(p=0.006) if k == 1 else NULL for k in range(1, 9)})["I1"]["verdict"] == "better"
    split = _item(0.05, 0.12, -0.02)
    assert sc.judge_interactions({"I1": split})["I1"]["verdict"] == "no_difference"


def test_support_condition_by_hand() -> None:
    n, t0 = 60, 40
    close = np.full(n, 100.0)
    low = close - 1
    low[30] = 95.0
    bars = mbt.Bars.from_arrays(close, close + 1, low, close)

    def bands(view: mbt.BandView) -> mbt.BandSource:
        return lambda day: view if day == t0 - 20 else mbt.UNKNOWN

    zone = mbt.BandView(True, below=mbt.Zone(94.0, 96.0))
    assert lei.condition_support(bars, bands(zone), t0) == 1
    assert lei.condition_support(bars, bands(mbt.BandView(True, below=mbt.Zone(90.0, 94.0))), t0) == 0  # never touched
    assert lei.condition_support(bars, bands(mbt.BandView(True)), t0) == 0
    assert lei.condition_support(bars, bands(mbt.UNKNOWN), t0) == -1
    close[t0], low[t0] = 93.0, 92.0
    assert lei.condition_support(mbt.Bars.from_arrays(close, close + 1, low, close), bands(zone), t0) == 0  # closed under the band
    close[25] = np.nan
    assert lei.condition_support(mbt.Bars.from_arrays(close, close + 1, low, close), bands(zone), t0) == -1


# --- failure, trades and descriptions (V6, V7) ------------------------------------------------------------------------------------------


def test_first_failure_stops_at_a_missing_day() -> None:
    close, valid = _path({7: 97.0})
    assert lei.first_failure(close, valid, T0, 98.0, 20) == lei.Failure("failed", T0 + 7)
    assert lei.first_failure(close, valid, T0, 97.0, 20) == lei.Failure("held")  # equal to the reference is not below it
    close, valid = _path({7: 97.0}, (3,))
    assert lei.first_failure(close, valid, T0, 98.0, 20) == lei.Failure("unknown", T0 + 3)


def _trade(values: dict[int, float], one_price: tuple[int, ...] = (), missing: tuple[int, ...] = (), last: int = N - 1, bench: float = 50.0) -> lei.Trade:
    close, valid = _path(values, missing)
    spread = np.where(np.isin(np.arange(N) - T0, one_price), 0.0, 0.5)
    status = np.where(valid, mbt.DAY_VALID, mbt.DAY_MISSING).astype(np.int8)
    bars = mbt.Bars(close.copy(), close + spread, close - spread, close, status)
    bench_open = np.full(N, bench)
    return lei.trade(bars, T0, 1.0, 98.0, last, bench_open, np.isfinite(bench_open))


def test_a_trade_buys_next_open_and_sells_after_the_first_signal() -> None:
    won = _trade({5: 104.0, 6: 106.0})
    assert (won.status, won.signal, won.entry, won.exit, won.holding) == ("settled", "target", T0 + 1, T0 + 6, 5)
    assert won.net == pytest.approx(106 * 0.999 * (1 - 0.001425 - 0.003) / (100 * 1.001 * 1.001425) - 1)
    assert won.net_high < won.net and won.excess == pytest.approx(won.net) and won.drawdown == 0
    lost = _trade({5: 97.0, 6: 96.0})
    assert (lost.signal, lost.exit) == ("failure", T0 + 6) and lost.below_reference == pytest.approx(1 - 96 / 98) and lost.drawdown == pytest.approx(-0.03)
    timed = _trade({})
    assert (timed.signal, timed.exit) == ("expiry", T0 + lei.HORIZON + 1)


def test_trades_that_cannot_happen_are_counted_not_priced() -> None:
    assert _trade({}, one_price=(1, 2, 3, 4, 5)).status == "no_entry"
    assert _trade({1: 104.0}, one_price=(1,)).status == "decided_before_entry"
    assert _trade({2: 104.0}, one_price=(1,)).status == "settled"  # signal on the entry day is kept
    ended = _trade({5: 97.0}, missing=tuple(range(6, N - T0)))
    assert ended.status == "unsettled" and math.isnan(ended.net) and ended.last_close == pytest.approx(lei.net_return(100, 97))
    assert _trade({5: 104.0}, bench=math.nan).status == "not_comparable"


def test_trade_summary_keeps_every_event_in_the_flow() -> None:
    trades = [
        _trade({5: 104.0, 6: 106.0}),
        _trade({5: 97.0, 6: 96.0}),
        _trade({}, one_price=(1, 2, 3, 4, 5)),
        _trade({5: 97.0}, missing=tuple(range(6, N - T0))),
    ]
    frame = pd.DataFrame([vars(t) for t in trades]).assign(code=["1", "2", "3", "4"], year=2015)
    out = sc.summarize_trades(frame, rounds=50)
    assert out["flow"] == {"no_entry": 1, "decided_before_entry": 0, "unsettled": 1, "not_comparable": 0, "settled": 2}
    assert out["exits"] == {"target": 1, "failure": 1, "expiry": 0} and out["excess"]["share_positive"] == 0.5
    assert out["with_unsettled_at_zero"] < out["with_unsettled_at_last_close"]


def test_planning_table_and_fixed_groups() -> None:
    table = {(300, 1): 9.7, (300, 2): 13.8, (300, 4): 19.5, (1000, 1): 5.3, (3000, 1): 3.1, (20000, 4): 2.4}
    assert {k: round(100 * sc.smallest_visible_difference(*k), 1) for k in table} == table
    assert [sc.prior_group(v) for v in (20, 21, 60, 61, 120, 121, math.nan)] == ["<=20", "21-60", "21-60", "61-120", "61-120", ">120", "unknown"]
    assert sc.weighted_quartiles(np.array([3.0, 1.0, 2.0]), np.array([1.0, 1.0, 2.0])) == {"q1": 1.0, "median": 2.0, "q3": 2.0}
