"""Synthetic tests for counts, bootstraps, the family critical value, labels and the headline shape."""

from typing import Any, cast

import numpy as np
import pandas as pd
import pytest

from research_core import count_cube_v1 as cube
from research_core import pattern_stops_alignment_v1 as al
from research_core import pattern_stops_grades_v1 as gr
from research_core import pattern_stops_inference_v1 as inf

STOCKS, YEARS, REPS = 60, 6, 300
CORE_P = np.array([0.02, 0.03, 0.03, 0.04, 0.08, 0.10, 0.40, 0.30])
BASE_P = np.array([0.01, 0.02, 0.02, 0.03, 0.06, 0.08, 0.40, 0.38])


def make_cube(probabilities: np.ndarray, seed: int, *, per_cell: int = 6, stocks: int = STOCKS) -> np.ndarray:
    rng = np.random.default_rng(seed)
    out = np.zeros((stocks, YEARS, len(gr.METRICS)), dtype=np.int32)
    first = gr.METRICS.index(gr.CELLS[0])
    for s in range(stocks):
        for y in range(YEARS):
            cells = rng.multinomial(per_cell, probabilities / probabilities.sum())
            out[s, y, first : first + 8] = cells
            out[s, y, gr.METRICS.index("known_n")] = cells.sum()
            out[s, y, 0] = cells.sum()
    return out


def row(name: str, probabilities: np.ndarray, seed: int, **kw: int) -> inf.RowInput:
    return inf.RowInput(name, make_cube(probabilities, seed, **kw), {"CORE": make_cube(CORE_P, 1001), "C-base": make_cube(BASE_P, 1002)})


def test_seeds_and_shared_weights_follow_the_mission() -> None:
    weights = inf.draw_weights(STOCKS, YEARS, reps=REPS)
    assert dict(inf.BOOTSTRAPS) == {"stock": 20261105, "two_way": 20261106} and inf.REPS == 2000
    assert np.array_equal(weights["stock"][0], cube.bootstrap_weights(STOCKS, REPS, 20261105))
    assert np.array_equal(weights["two_way"][0], cube.bootstrap_weights(STOCKS, REPS, 20261106))
    assert np.array_equal(cast(Any, weights["two_way"][1]), cube.bootstrap_weights(YEARS, REPS, 20261107))
    assert weights["stock"][1] is None
    assert (weights["stock"][0].sum(axis=1) == STOCKS).all()


def test_estimates_are_cumulative_rates_from_summed_counts() -> None:
    rows = [row("r", BASE_P, 5)]
    results = inf.run_family(rows, reps=REPS)
    reduced = gr.cumulative_counts(rows[0].cube).sum(axis=(0, 1))
    base = gr.cumulative_counts(rows[0].baselines["CORE"]).sum(axis=(0, 1))
    comp = results["stock"].comparisons["r", "R3", "CORE"]
    assert comp.d == pytest.approx(reduced[2] / reduced[0] - base[2] / base[0])


def test_family_critical_value_is_at_least_every_per_row_critical_value() -> None:
    rows = [row(f"r{i}", BASE_P, 10 + i) for i in range(6)]
    results = inf.run_family(rows, reps=REPS)
    weights = inf.draw_weights(STOCKS, YEARS, reps=REPS)
    for method, result in results.items():
        stock_w, year_w = weights[method]
        for r in rows:
            for baseline in inf.BASELINES:
                star_row = cube.resampled_totals(gr.cumulative_counts(r.cube), stock_w, year_w)
                star_base = cube.resampled_totals(gr.cumulative_counts(r.baselines[baseline]), stock_w, year_w)
                for multiple, column in inf.R_INDEX.items():
                    d_star = star_row[:, column] / star_row[:, 0] - star_base[:, column] / star_base[:, 0]
                    comp = result.comparisons[r.name, multiple, baseline]
                    per_row_c = np.percentile(np.abs(d_star - comp.d) / comp.se, 95)
                    assert result.critical >= per_row_c - 1e-12
    assert results["stock"].family_size == 6 * 6 and results["stock"].defined_size == 36


def test_adding_rows_never_lowers_the_critical_value() -> None:
    few = inf.run_family([row("a", BASE_P, 20)], reps=REPS)
    many = inf.run_family([row("a", BASE_P, 20), row("b", CORE_P, 21), row("c", BASE_P, 22)], reps=REPS)
    for method in few:
        assert many[method].critical >= few[method].critical - 1e-12
        assert many[method].critical > 1.96 * 0.9  # a simultaneous value is of the usual scale or higher


def test_labels_clear_gain_no_gain_inseparable_and_unresolved() -> None:
    strong = np.array([0.10, 0.12, 0.10, 0.10, 0.10, 0.10, 0.20, 0.18])
    weak = np.array([0.002, 0.003, 0.005, 0.01, 0.02, 0.03, 0.40, 0.53])
    rows = [
        row("strong", strong, 30, per_cell=40),
        row("weak", weak, 31, per_cell=40),
        row("same", CORE_P, 32, per_cell=3),
        row("tiny", strong, 33, per_cell=1),
    ]
    # shrink "tiny" below 100 known events (and below 30 stocks)
    tiny_cube = rows[3].cube.copy()
    tiny_cube[:, 1:, :] = 0
    tiny_cube[3:, :, :] = 0
    rows[3] = inf.RowInput("tiny", tiny_cube, rows[3].baselines)
    # every row is compared with baselines that carry enough events to be informative
    rows = [inf.RowInput(r.name, r.cube, {"CORE": make_cube(CORE_P, 1001, per_cell=40), "C-base": make_cube(BASE_P, 1002, per_cell=40)}) for r in rows]
    labels = inf.row_labels(rows, inf.run_family(rows, reps=REPS))
    assert {m: v["label"] for m, v in labels["strong"].items()} == {"R2": "higher_clear_family", "R3": "higher_clear_family", "R5": "higher_clear_family"}
    assert all(v["higher_clear"] for v in labels["strong"].values())
    assert {v["label"] for v in labels["weak"].values()} == {"no_gain_family"}
    assert {v["label"] for v in labels["tiny"].values()} == {"inseparable"}
    assert {v["label"] for v in labels["same"].values()} <= {"unresolved", "no_gain_family"}  # same law as CORE: never a gain
    assert not any(v["higher_clear"] for v in labels["weak"].values())


def test_inseparable_thresholds_are_100_known_events_and_30_stocks() -> None:
    def build(stocks: int, per_stock: int) -> np.ndarray:
        out = np.zeros((STOCKS, YEARS, len(gr.METRICS)), dtype=np.int32)
        out[:stocks, 0, gr.METRICS.index("known_n")] = per_stock
        return out

    assert not inf.is_inseparable(build(30, 4))  # 120 events on 30 stocks
    assert inf.is_inseparable(build(29, 4))  # 29 stocks
    assert inf.is_inseparable(build(33, 3))  # 99 events


def test_known_events_threshold_exact() -> None:
    out = np.zeros((STOCKS, YEARS, len(gr.METRICS)), dtype=np.int32)
    out[:33, 0, gr.METRICS.index("known_n")] = 3  # 99
    assert inf.is_inseparable(out)
    out[0, 0, gr.METRICS.index("known_n")] = 4  # 100 on 33 stocks
    assert not inf.is_inseparable(out)


def test_undefined_comparisons_cannot_pass_and_do_not_enter_the_maximum() -> None:
    empty_baseline = np.zeros((STOCKS, YEARS, len(gr.METRICS)), dtype=np.int32)
    rows = [row("ok", CORE_P, 40), inf.RowInput("no_base", make_cube(CORE_P, 41), {"CORE": empty_baseline, "C-base": empty_baseline})]
    results = inf.run_family(rows, reps=REPS)
    comp = results["stock"].comparisons["no_base", "R2", "CORE"]
    assert not comp.defined and results["stock"].family_size == 12 and results["stock"].defined_size == 6
    labels = inf.row_labels(rows, results)
    assert {v["label"] for v in labels["no_base"].values()} == {"unresolved"}


def test_identical_row_has_zero_se_and_is_undefined() -> None:
    base = make_cube(CORE_P, 1001)
    twin = inf.RowInput("twin", base, {"CORE": base, "C-base": make_cube(BASE_P, 1002)})
    results = inf.run_family([twin, row("x", CORE_P, 50)], reps=REPS)
    assert not results["stock"].comparisons["twin", "R2", "CORE"].defined


def test_baselines_cannot_be_rows_and_inputs_are_validated() -> None:
    r = row("CORE", CORE_P, 60)
    with pytest.raises(ValueError):
        inf.run_family([r], reps=REPS)
    with pytest.raises(ValueError):
        inf.run_family([row("a", CORE_P, 1), row("a", CORE_P, 2)], reps=REPS)
    with pytest.raises(ValueError):
        inf.run_family([], reps=REPS)
    bad = inf.RowInput("b", make_cube(CORE_P, 1), {"CORE": make_cube(CORE_P, 1001)})
    with pytest.raises(ValueError):
        inf.run_family([bad], reps=REPS)


def test_institutional_rows_can_carry_their_own_coverage_limited_baselines() -> None:
    limited = {"CORE": make_cube(CORE_P, 71, stocks=STOCKS), "C-base": make_cube(BASE_P, 72, stocks=STOCKS)}
    r = inf.RowInput("inst", make_cube(CORE_P, 70), limited)
    assert inf.run_family([r, row("other", BASE_P, 73)], reps=REPS)["stock"].defined_size == 12


def labels_for(**rows: tuple[str, str, str]) -> dict:
    return {
        name: {m: {"label": label, "higher_clear": label == "higher_clear_family"} for m, label in zip(inf.MULTIPLES, values, strict=True)}
        for name, values in rows.items()
    }


HCF, NG, UN, INS = "higher_clear_family", "no_gain_family", "unresolved", "inseparable"


def test_shape_holds_when_any_row_passes_all_three_multiples() -> None:
    head = inf.classify_pattern_half(labels_for(a=(HCF, HCF, HCF), b=(NG, NG, NG), c=(HCF, UN, NG)))
    assert head.shape == "holds" and head.counted_rows == ("a",) and head.registered_n == 3
    assert head.family_rows_by_multiple == {"R2": 2, "R3": 1, "R5": 1} and head.chance_expected_rows == pytest.approx(0.075)


def test_shape_partial_when_a_multiple_passes_but_no_row_passes_all() -> None:
    head = inf.classify_pattern_half(labels_for(a=(HCF, UN, UN), b=(NG, NG, NG)))
    assert head.shape == "partial" and head.counted_rows == () and head.any_multiple_rows == ("a",)


def test_shape_fails_needs_half_determinable_and_every_determinable_row_no_gain_on_all_three() -> None:
    assert inf.classify_pattern_half(labels_for(a=(NG, NG, NG), b=(NG, NG, NG), c=(INS, INS, INS))).shape == "fails"
    assert inf.classify_pattern_half(labels_for(a=(NG, NG, NG), b=(INS, INS, INS))).shape == "fails"  # exactly half is enough
    assert inf.classify_pattern_half(labels_for(a=(NG, NG, NG), b=(INS, INS, INS), c=(INS, INS, INS))).shape == "indeterminate"  # less than half
    assert inf.classify_pattern_half(labels_for(a=(NG, NG, UN), b=(NG, NG, NG))).shape == "indeterminate"  # one unresolved multiple
    assert inf.classify_pattern_half(labels_for(a=(INS, INS, INS), b=(INS, INS, INS))).shape == "indeterminate"


def test_shape_indeterminate_without_gains() -> None:
    assert inf.classify_pattern_half(labels_for(a=(UN, UN, UN), b=(NG, NG, NG))).shape == "indeterminate"
    with pytest.raises(ValueError):
        inf.classify_pattern_half({})


def test_higher_clear_counts_are_reported_with_the_chance_expectation() -> None:
    labels = labels_for(a=(HCF, UN, UN), b=(UN, UN, UN))
    labels["b"]["R2"]["higher_clear"] = True
    head = inf.classify_pattern_half(labels)
    assert head.higher_clear_rows_by_multiple == {"R2": 2, "R3": 0, "R5": 0}


# alignment -------------------------------------------------------------------


def synthetic_stock() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    close = np.full(900, 10.0)
    close[100:] = 12.0
    close[300] = 31.0
    close[600] = 10.5
    events = np.zeros(900, dtype=bool)
    events[[0, 20, 150, 250]] = True
    return close, np.zeros(900, dtype=bool), events


def frame_from(computed: dict[str, dict]) -> pd.DataFrame:
    rows = []
    for name, group_id in al.GROUP_IDS.items():
        for horizon in al.HORIZONS:
            for target in al.TARGETS:
                known, hit, loss = computed[name][horizon, target]
                rows.append({
                    "group_id": group_id,
                    "horizon": horizon,
                    "target_multiple": target,
                    "split": "all",
                    "era": "all",
                    "row_kind": "full",
                    "known_n": known,
                    "hit_n": hit,
                    "loss_n": loss,
                })
    rows.append({
        "group_id": "A1&A2:daily",
        "horizon": 252,
        "target_multiple": 2.0,
        "split": "all",
        "era": "2010-2012",
        "row_kind": "full",
        "known_n": -1,
        "hit_n": -1,
        "loss_n": -1,
    })
    return pd.DataFrame(rows)


def test_alignment_counts_and_comparison_detect_every_difference() -> None:
    close, jump, events = synthetic_stock()
    counts = al.stock_counts(close, jump, events)
    assert counts[504, 2.0] == (4, 4, 0)  # the day-300 spike is 2x or more for every anchor
    total = al.total_counts([counts, counts])
    assert total[504, 2.0][0] == 8
    computed = {"CORE": total, "C-base": total}
    summary = frame_from(computed)
    assert al.compare_with_set_summary(summary, computed) == []
    altered = summary.copy()
    index = altered.index[
        (altered["group_id"] == "C-base-daily") & (altered["horizon"] == 252) & (altered["target_multiple"] == 3.0) & (altered["era"] == "all")
    ][0]
    altered.loc[index, "hit_n"] += 1
    found = al.compare_with_set_summary(altered, computed)
    assert [(m.key, m.column) for m in found] == [(("C-base-daily", 252, 3.0), "hit_n")]
    assert al.compare_with_set_summary(summary.iloc[1:], computed)[0].column == "rows"
    assert al.compare_with_set_summary(summary, {"CORE": total})[0].column == "group"
    with pytest.raises(ValueError):
        al.compare_with_set_summary(summary.drop(columns=["loss_n"]), computed)


def test_sample_events_is_seeded_sorted_and_needs_enough_events() -> None:
    pool = [(f"{code:04d}", position) for code in range(1000, 1010) for position in range(100)]
    first = al.sample_events(pool)
    assert first == al.sample_events(list(reversed(pool))) and len(set(first)) == al.SAMPLE_SIZE == 200
    assert al.SAMPLE_SEED == 20261105 and first == sorted(first)
    with pytest.raises(ValueError):
        al.sample_events(pool[:199])


def _comparison_setup() -> tuple[np.ndarray, np.ndarray, gr.Graded, list[int]]:
    rng = np.random.default_rng(5)
    close = 10.0 * np.exp(np.cumsum(rng.normal(0.002, 0.05, size=900)))
    jump = np.zeros(900, dtype=bool)
    jump[100] = True  # positions 0..100 unknown, 101..395 gradable, 396.. censored
    graded = gr.grade_stock(close, jump)
    return close, jump, graded, [0, 3, 100, 101, 150, 300, 395, 396, 500, 850]


def test_event_comparison_has_one_row_per_event_with_status_and_gradability() -> None:
    close, jump, graded, positions = _comparison_setup()
    rows = al.compare_events(graded, close, jump, positions)
    assert [r.position for r in rows] == positions
    by_status = {r.new_status for r in rows}
    assert by_status == {"valid", "unknown", "censored"} and all(r.new_status == r.old_status for r in rows)
    assert al.label_mismatches(rows) == []
    assert all(r.label_compared == (r.new_status == "valid") for r in rows)
    assert all(r.labels == () for r in rows if r.new_status != "valid")


def test_unknown_events_never_count_as_a_label_match_and_flipped_gradability_is_a_mismatch() -> None:
    close, jump, graded, positions = _comparison_setup()
    valid = next(r.position for r in al.compare_events(graded, close, jump, positions) if r.new_status == "valid")
    unknown = next(r.position for r in al.compare_events(graded, close, jump, positions) if r.new_status == "unknown")
    # new says unknown where old is valid
    lost = gr.Graded(graded.cell.copy(), graded.censored, graded.day_2, graded.day_3, graded.day_5)
    lost.cell[valid] = 0
    bad = {r.position: r for r in al.label_mismatches(al.compare_events(lost, close, jump, positions))}
    assert set(bad) == {valid} and bad[valid].new_status == "unknown" and bad[valid].old_status == "valid" and not bad[valid].label_compared
    # new grades an event the old side holds unknown
    gained = gr.Graded(graded.cell.copy(), graded.censored, graded.day_2, graded.day_3, graded.day_5)
    gained.cell[unknown] = 5
    bad = {r.position: r for r in al.label_mismatches(al.compare_events(gained, close, jump, positions))}
    assert set(bad) == {unknown} and bad[unknown].new_status == "valid" and bad[unknown].old_status == "unknown"
    with pytest.raises(ValueError):
        al.compare_events(graded, close, jump, [900])


def test_whole_row_disagreement_is_flagged_for_a_mixed_sample() -> None:
    close, jump, graded, positions = _comparison_setup()
    tampered = gr.Graded(graded.cell.copy(), graded.censored, graded.day_2, graded.day_3, graded.day_5)
    valid = [r.position for r in al.compare_events(graded, close, jump, positions) if r.new_status == "valid"]
    tampered.cell[valid[0]] = 1 if graded.cell[valid[0]] >= 7 else 8  # a whole-row disagreement on every target
    bad = al.label_mismatches(al.compare_events(tampered, close, jump, positions))
    assert [r.position for r in bad] == [valid[0]] and bad[0].label_compared and not bad[0].agrees


def test_higher_multiple_no_hit_against_old_unknown_is_a_mismatch() -> None:
    # a flat path: the old 2x label is flat-win, but 3x and 5x are unknown-free no-hits
    close = np.full(700, 10.0)
    graded = gr.grade_stock(close, np.zeros(700, dtype=bool))
    assert al._target_agrees(7, 5.0, "flat-win") and al._target_agrees(8, 3.0, "loss")
    assert not al._target_agrees(7, 5.0, "unknown") and not al._target_agrees(8, 3.0, "unknown")
    assert not al._target_agrees(7, 5.0, "hit") and not al._target_agrees(5, 5.0, "hit")
    assert not al._target_agrees(7, 2.0, "loss") and not al._target_agrees(0, 2.0, "hit")
    assert int(graded.cell[0]) == 7 and al.label_mismatches(al.compare_events(graded, close, np.zeros(700, dtype=bool), [0, 10])) == []


def test_expected_label_table() -> None:
    assert [al.expected_label(c, 3.0) for c in range(9)] == [None, "hit", "hit", "hit", "hit", "no-hit", "no-hit", "no-hit", "no-hit"]
    assert [al.expected_label(c, 5.0) for c in (1, 2, 3, 5)] == ["hit", "hit", "no-hit", "no-hit"]


def _complete_results(rows: list[inf.RowInput]) -> dict[str, inf.MethodResult]:
    return inf.run_family(rows, reps=REPS)


def test_row_labels_require_both_bootstraps_over_the_same_complete_family() -> None:
    rows = [row("a", CORE_P, 60), row("b", BASE_P, 61)]
    results = _complete_results(rows)
    assert set(inf.row_labels(rows, results)) == {"a", "b"}
    with pytest.raises(ValueError, match="bootstraps"):
        inf.row_labels(rows, {})
    with pytest.raises(ValueError, match="bootstraps"):
        inf.row_labels(rows, {"stock": results["stock"]})
    with pytest.raises(ValueError, match="bootstraps"):
        inf.row_labels(rows, {"stock": results["stock"], "two_way": results["stock"]})
    with pytest.raises(ValueError, match="bootstraps"):
        inf.row_labels(rows, {"stock": results["stock"], "other": results["two_way"]})
    with pytest.raises(ValueError, match="complete registered family"):
        inf.row_labels(rows + [row("c", CORE_P, 62)], results)  # results cover only a and b
    short = {"stock": results["stock"], "two_way": inf.run_family(rows[:1], reps=REPS)["two_way"]}
    with pytest.raises(ValueError, match="complete registered family"):
        inf.row_labels(rows, short)
    with pytest.raises(ValueError, match="at least one"):
        inf.row_labels([], results)
