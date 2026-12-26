"""The LP study's yearly forward lists, gaps, gates and verdicts: hand examples and invented histories, no market data.

Each counterexample the direction draft lists before registration has its test here or in `test_lp_support_v1.py`;
the repeated histories that measure error rates are in the task's `calibrate.py` and `calibration.md`.
"""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import lp_support_model_v1 as model
from research_core.lei_bottom_v1 import DOWN, HORIZON, UNDECIDED, UNKNOWN, UP
from research_core.ma_bull_terrain_v1 import Draws

REPO = Path(__file__).resolve().parents[2]


def _calibrate() -> ModuleType:
    path = REPO / "tasks" / "20261226-lp-support-resistance" / "calibrate.py"
    spec = importlib.util.spec_from_file_location("lp_support_calibrate", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


calibrate = _calibrate()
FIRST = calibrate.FIRST_SESSION


@pytest.fixture(scope="module")
def events() -> pd.DataFrame:
    return calibrate.history(3, stocks=500, shock=0.3)


@pytest.fixture(scope="module")
def lists(events: pd.DataFrame) -> pd.DataFrame:
    return model.walk_forward(events, FIRST)[0]


# --- cells, models and the line ------------------------------------------------------------------------------------


def test_equal_values_share_a_cell_and_a_constant_input_is_one_cell() -> None:
    edges = model.quintile_edges(np.arange(1, 11))
    assert model.cells(np.arange(1, 11), edges).tolist() == [0, 0, 1, 1, 2, 2, 3, 3, 4, 4]
    assert model.cells([edges[0], edges[0] - 1e-9, -99, 99], edges).tolist() == [1, 0, 0, 4]
    assert len(set(model.cells(np.full(6, 2.0), model.quintile_edges(np.full(50, 2.0))))) == 1
    with pytest.raises(ValueError, match="known"):
        model.quintile_edges([1.0, np.nan])


def test_the_additive_fit_solves_its_own_equations_and_leaves_an_unseen_cell_at_the_average() -> None:
    rng = np.random.default_rng(0)
    codes = np.column_stack([rng.integers(0, 4, 800), rng.integers(0, 2, 800)])  # cell 4 of the first input never appears
    x = model._dummies(codes, (5, 2))  # noqa: SLF001
    y = (rng.random(800) < np.where(codes[:, 0] == 0, 0.7, 0.4)).astype(float)
    ridge = np.r_[0.0, np.ones(7)]
    coef = model.fit_additive(x, y, ridge)
    assert np.abs(x.T @ (y - 1 / (1 + np.exp(-x @ coef))) - ridge * coef).max() < 1e-7
    assert coef[5] == pytest.approx(0) and coef[1] == max(coef[1:])
    with pytest.raises(ValueError, match="both outcomes"):
        model.fit_additive(x, np.ones(800), ridge)


def test_ties_at_the_line_are_left_out_whole() -> None:
    assert model.top_third_line([1, 2, 3, 4, 5, 6]) == 4  # 5 and 6 are strictly above
    assert model.top_third_line([1, 1, 1, 9, 9, 9]) == 9  # half of them tie at the top: none is picked, none by row order
    assert (np.zeros(9) > model.top_third_line(np.zeros(9))).sum() == 0


def test_a_ruler_that_never_differs_picks_nobody_and_only_that_ruler_is_closed() -> None:
    flat = calibrate.history(5, shock=0.3).assign(price_up=4, price_down=4, price_on=0)
    result = model.compare(flat, FIRST, rounds=200)
    assert result["main"]["price"].verdict == "undeterminable" and result["main"]["price"].why[0].startswith("picked and decided: 0")
    assert not result["stopped"] and result["main"]["volume"].verdict != "undeterminable"


# --- what year Y may know -------------------------------------------------------------------------------------------


def _year_lists(frame: pd.DataFrame, year: int) -> pd.DataFrame:
    return model.walk_forward(frame, FIRST, years=(year,))[0].loc[frame["year"].eq(year)]


def test_the_line_and_models_see_neither_the_year_itself_nor_an_unfinished_window(events: pd.DataFrame) -> None:
    year = 2017
    before = _year_lists(events, year)
    unfinished = events["t0"].to_numpy() + HORIZON >= FIRST[year]
    assert (unfinished & (events["year"].to_numpy() < year)).sum() > 100  # events of 2016 whose window runs into 2017
    changed = events.copy()
    changed.loc[unfinished, "kind"] = np.where(changed.loc[unfinished, "kind"] == UP, DOWN, UP)
    pd.testing.assert_frame_equal(before, _year_lists(changed, year), check_exact=True)
    # other events of the same year and later ones do not move an event's score, line or pick either
    first_half = events["t0"].to_numpy() < FIRST[year] + 100
    alone = _year_lists(events.loc[first_half], year)
    pd.testing.assert_frame_equal(before.loc[alone.index], alone, check_exact=True)
    # finished windows do count
    changed = events.copy()
    changed.loc[~unfinished, "kind"] = np.where(changed.loc[~unfinished, "kind"] == UP, DOWN, UP)
    assert not np.allclose(before["p_base"], _year_lists(changed, year)["p_base"])


def test_undecided_and_unknown_events_shape_the_line_but_not_the_model(events: pd.DataFrame) -> None:
    kind = events["kind"].to_numpy()
    assert (kind == UNDECIDED).sum() > 50 and (kind == UNKNOWN).sum() > 20
    swapped = events.assign(kind=np.where(kind == UNDECIDED, UNKNOWN, np.where(kind == UNKNOWN, UNDECIDED, kind)))
    pd.testing.assert_frame_equal(_year_lists(events, 2019), _year_lists(swapped, 2019), check_exact=True)
    fit = model.walk_forward(events, FIRST, years=(2019,))[1][0]
    ready = events.loc[events["t0"] + HORIZON < FIRST[2019]]
    assert (fit.train_events, fit.train_decided) == (len(ready), int(ready["kind"].isin((UP, DOWN)).sum()))
    without = _year_lists(events.loc[events["kind"].isin((UP, DOWN)) | events["year"].eq(2019)], 2019)
    assert not np.allclose(_year_lists(events, 2019)["p_base"], without["p_base"])  # cut points use them as well


def test_unknown_inputs_are_refused_rather_than_guessed(events: pd.DataFrame) -> None:
    for column, value in (("liq", np.nan), ("price_up", -1)):
        broken = events.copy()
        broken[column] = broken[column].astype(float)
        broken.loc[broken.index[5], column] = value
        with pytest.raises(ValueError, match="all known"):
            model.walk_forward(broken.astype({column: events[column].dtype} if value == -1 else {}), FIRST)


# --- the gap and its range ---------------------------------------------------------------------------------------------


def test_the_gap_by_hand() -> None:
    month = [1, 1, 1, 1, 2, 2, 2, 3, 3]
    pick = [1, 1, 0, 0, 1, 0, 0, 0, 0]
    y = [1, 0, 0, 0, 1, 0, np.nan, 1, 1]  # the unknown event of month 2 enters neither side
    # month 1: 1/2 - 1/4 with two picks; month 2: 1 - 1/2 with one; month 3 has no pick
    assert model.gap(month, pick, y) == pytest.approx((2 * 0.25 + 1 * 0.5) / 3)
    assert model.gap([1, 1, 2, 2], [1, 1, 0, 1], [1, 0, 0, 1]) == pytest.approx((2 * 0 + 1 * 0.5) / 3)  # all picked: no difference
    assert math.isnan(model.gap([1, 1], [0, 0], [1, 0]))


def test_undecided_events_are_not_counted_as_down(events: pd.DataFrame, lists: pd.DataFrame) -> None:
    scored = events["year"].ge(model.FIRST_SCORED).to_numpy()
    kind, month, pick = events["kind"].to_numpy()[scored], events["month"].to_numpy()[scored], lists["pick_price"].to_numpy(dtype=bool)[scored]
    y = np.where(kind == UP, 1.0, np.where(kind == DOWN, 0.0, np.nan))
    keep = np.isin(kind, (UP, DOWN))
    assert model.gap(month, pick, y) == pytest.approx(model.gap(month[keep], pick[keep], y[keep]))
    as_down = np.where(kind == UNDECIDED, 0.0, y)
    assert model.gap(month, pick, y) != pytest.approx(model.gap(month, pick, as_down))


def test_every_resampling_round_is_the_literal_gap_with_that_rounds_weights(events: pd.DataFrame, lists: pd.DataFrame) -> None:
    part = events["year"].ge(2020).to_numpy()
    frame, pick = events.loc[part], lists["pick_price"].to_numpy(dtype=bool)[part]
    y = np.where(frame["kind"] == UP, 1.0, np.where(frame["kind"] == DOWN, 0.0, np.nan))
    draws = model.gap_draws(frame, {"a": pick, "b": ~pick}, {"a": y, "b": y}, rounds=5, seed=4)
    rng = np.random.default_rng(4)
    codes, stock = np.unique(frame["code"].to_numpy(dtype=str), return_inverse=True)
    years, year = np.unique(frame["year"].to_numpy(), return_inverse=True)
    stock_times, year_times = (rng.multinomial(n, np.full(n, 1 / n), size=5) for n in (len(codes), len(years)))
    for i in range(5):
        weight = stock_times[i][stock] * year_times[i][year]
        assert draws["a"][i] == pytest.approx(model.gap(frame["month"], pick, y, weight))
        assert draws["b"][i] == pytest.approx(model.gap(frame["month"], ~pick, y, weight))


# --- gates ------------------------------------------------------------------------------------------------------------------


def test_the_unknown_share_is_taken_before_anything_is_dropped() -> None:
    frame = pd.DataFrame({"year": 2015, "kind": [UP, DOWN, UNDECIDED, UNKNOWN] * 5, "price_on": [1, 1, 0, 0] * 5, "volume_on": 1})
    own = pd.DataFrame({"pick_price": [False, False, True, True] * 5, "pick_volume": True})
    found = model.unknown_groups(frame)
    assert set(found) == {"common", "common before scoring", "on:price", "off:price", "on:volume", "off:volume"}
    found |= model.unknown_groups(frame, lists=own)
    assert found["common"] == {"events": 20, "unknown": 5, "share": 0.25, "passes": False}
    assert found["picked:price"]["share"] == 0.5 and found["on:price"]["share"] == 0.0 and found["off:price"]["share"] == 0.5
    assert found["picked:volume"]["events"] == 20 and found["off:volume"]["events"] == 0


def test_too_many_unknown_outcomes_stop_before_any_gap(events: pd.DataFrame, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_: Any, **__: Any) -> Any:
        raise AssertionError("no gap may be computed")

    for name in ("walk_forward", "gap", "gap_draws", "judge", "picked_problems"):  # nothing is learned either
        monkeypatch.setattr(model, name, forbidden)
    late = events["year"].ge(2014) & events["price_on"].eq(1)
    spoiled = events.assign(kind=np.where(late & (np.arange(len(events)) % 8 == 0), UNKNOWN, events["kind"]))
    result = model.compare(spoiled, FIRST)
    assert "on:price" in result["stopped"] and set(result) == {"unknown", "stopped"}
    everything = model.compare(events.assign(kind=UNKNOWN), FIRST)
    assert set(everything) == {"unknown", "stopped"} and all(group["share"] == 1 for group in everything["unknown"].values())
    assert set(everything["stopped"]) == set(everything["unknown"])


def test_a_picked_list_over_the_limit_shows_only_the_shares(events: pd.DataFrame, lists: pd.DataFrame) -> None:
    """The fixed groups pass, so the lists are learned, but neither they nor anything about the known events comes back."""
    late = lists["pick_price"].to_numpy(dtype=bool) & events["year"].ge(2025).to_numpy()  # years that hardly teach any other
    result = model.compare(events.assign(kind=np.where(late, UNKNOWN, events["kind"])), FIRST)
    assert result["stopped"] == ["picked:price"] and set(result) == {"unknown", "stopped"}
    assert set(result["unknown"]["picked:price"]) == {"events", "unknown", "share", "passes"}


def test_training_events_that_teach_nothing_stop_without_an_error(events: pd.DataFrame) -> None:
    early = events["year"].lt(2014)
    for kind in (np.where(early & events["kind"].eq(DOWN), UP, events["kind"]), np.where(early, UNDECIDED, events["kind"])):
        result = model.compare(events.assign(kind=kind), FIRST)
        assert set(result) == {"unknown", "stopped"} and "cannot teach" in result["stopped"][0]
    assert "cannot teach" in model.compare(events.loc[~early], FIRST)["stopped"][0]  # no training event at all


def test_both_rulers_closed_by_the_counts_estimate_nothing(events: pd.DataFrame, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model, "walk_forward", lambda *_, **__: pytest.fail("nothing may be learned"))
    result = model.compare(events, FIRST, dict.fromkeys(model.RULERS, ("too few",)))
    assert set(result) == {"unknown", "stopped"} and result["stopped"] == ["the counts closed both rulers"]


def test_a_closed_ruler_is_never_estimated_and_still_counts_in_holm(events: pd.DataFrame, lists: pd.DataFrame, monkeypatch: pytest.MonkeyPatch) -> None:
    scored = events["year"].ge(model.FIRST_SCORED).to_numpy()
    now, pick = events.loc[scored], lists["pick_price"].to_numpy(dtype=bool)[scored]
    y = (now["kind"] == UP).to_numpy(dtype=float)
    seen: list[list[float]] = []

    def holm(p: list[float]) -> list[bool]:
        seen.append(list(p))
        return [False, False]

    monkeypatch.setattr(model, "holm", holm)
    main = model.judge(now, {"price": pick}, {"price": y}, {"volume": ("unknown over the limit",)}, rounds=50)
    assert seen[0][1] == 1.0 and len(seen[0]) == 2
    closed = main["volume"]
    assert (closed.verdict, closed.why, closed.p) == ("undeterminable", ("unknown over the limit",), 1.0) and math.isnan(closed.estimate)
    with pytest.raises(ValueError, match="either open or closed"):
        model.judge(now, {"price": pick}, {"price": y}, {})


def test_minimum_counts_are_checked_for_each_half_and_each_outcome(events: pd.DataFrame) -> None:
    assert model.size_problems(calibrate.history(1)) == []
    few = calibrate.history(1, keep=0.2)
    assert any(p.startswith("scored events:") for p in model.size_problems(few))
    assert model.size_problems(events.loc[events["year"].ge(2018)])[1].startswith("scored events before 2018: 0")
    everyone = np.ones(len(events), dtype=bool)
    assert any("picked share" in p for p in model.picked_problems(events, everyone))


# --- reading the numbers -----------------------------------------------------------------------------------------------------


def _draws(low: float, high: float, valid: int = 1000) -> Draws:
    return Draws(low, high, 0.01, valid, 1000)


@pytest.mark.parametrize(
    ("estimate", "draws", "rejected", "early", "late", "want"),
    [
        (0.04, _draws(0.01, 0.07), True, 0.03, 0.05, "helpful"),
        (0.03, _draws(0.01, 0.05), True, 0.015, 0.045, "helpful"),
        (0.04, _draws(0.01, 0.07), True, 0.014, 0.06, "uncertain"),  # one half too small
        (0.04, _draws(-0.01, 0.09), False, 0.04, 0.04, "uncertain"),
        (0.02, _draws(0.005, 0.035), True, 0.02, 0.02, "uncertain"),
        (0.02, _draws(0.011, 0.0299), True, 0.02, 0.02, "excluded"),  # a real but small gain still excludes 3 points
        (-0.05, _draws(-0.08, -0.02), True, -0.05, -0.05, "excluded"),
        (0.0, _draws(-0.03, 0.03), False, 0.0, 0.0, "uncertain"),
        (0.04, _draws(0.01, 0.07, 949), True, 0.04, 0.04, "undeterminable"),
        (0.04, _draws(0.01, 0.07), True, math.nan, 0.04, "undeterminable"),
    ],
)
def test_the_verdict_table(estimate: float, draws: Draws, rejected: bool, early: float, late: float, want: str) -> None:
    found = model.verdict(estimate, draws, rejected, early, late)
    assert found.verdict == want and bool(found.why) == (want in ("uncertain", "undeterminable"))


def _main(price: str, volume: str) -> dict[str, model.Reading]:
    return {"price": model.Reading(price), "volume": model.Reading(volume)}


@pytest.mark.parametrize(
    ("main", "raw", "second", "want", "rulers"),
    [
        (_main("helpful", "excluded"), (0.03, 0.0), _main("helpful", "excluded"), "full", ["price"]),
        (_main("helpful", "excluded"), (0.03, 0.0), _main("uncertain", "excluded"), "direction_only", ["price"]),
        (_main("helpful", "uncertain"), (0.0, 0.0), _main("helpful", "excluded"), "increment_only", ["price"]),
        (_main("helpful", "helpful"), (-0.01, 0.02), _main("helpful", "helpful"), "full", ["volume"]),
        (_main("excluded", "excluded"), (0.0, 0.0), _main("helpful", "helpful"), "not_supported", []),
        (_main("excluded", "uncertain"), (0.0, 0.0), _main("excluded", "excluded"), "undetermined", []),
        (_main("excluded", "undeterminable"), (0.0, math.nan), _main("excluded", "undeterminable"), "undetermined", []),
    ],
)
def test_the_five_headlines(main: Any, raw: tuple[float, float], second: Any, want: str, rulers: list[str]) -> None:
    found = model.headline(main, dict(zip(model.RULERS, raw, strict=True)), second)
    assert found["headline"] == want and found["rulers"] == rulers


# --- whole histories ------------------------------------------------------------------------------------------------------------


def test_a_useless_ruler_is_not_called_helpful_and_a_strong_one_is() -> None:
    useless = model.compare(calibrate.history(11, shock=0.3), FIRST, rounds=500)
    assert not useless["stopped"] and useless["headline"] in ("not_supported", "undetermined")
    strong = model.compare(calibrate.history(11, shock=0.3, effect=0.5), FIRST, rounds=500)
    assert strong["headline"] == "full" and strong["rulers"] == ["price", "volume"]
    assert strong["main"]["price"].estimate > 0.05 and strong["raw"]["price"] > 0.05


def test_learning_the_lists_again_is_a_sensitivity_that_runs(events: pd.DataFrame) -> None:
    draws = model.refit_draws(events, FIRST, ("price", model.BOTH), rounds=2)
    assert set(draws) == {"price", "both"} and all(np.isfinite(d).all() and np.ptp(d) > 0 for d in draws.values())


def test_the_range_is_widened_around_the_estimate_for_the_few_years() -> None:
    assert math.sqrt(13 / 12) * 2.5600 / 2.2414 == pytest.approx(model.WIDEN, abs=0.002)
    draws = np.linspace(-0.01, 0.05, 1001)
    plain, wide = model.ranged(0.02, draws, 1.0), model.ranged(0.02, draws)
    assert (wide.high - 0.02) / (plain.high - 0.02) == pytest.approx(1.19) and (0.02 - wide.low) / (0.02 - plain.low) == pytest.approx(1.19)
    assert wide.p > plain.p
