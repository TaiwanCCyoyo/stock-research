"""A picked group beside 0050 and beside the rest of its month: hand-made numbers and the reviewed planning formulas."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import core_entry_conditions_v1 as conditions
from research_core import core_entry_summary_v1 as entry
from research_core.kit import compare

PLAN = Path(__file__).resolve().parents[2] / "tasks/20261228-ma-squeeze-breakout/detectable_difference.py"


def rows(gap: Any, month: Any, code: Any = None) -> pd.DataFrame:
    """`month` counts from January of year 0."""
    month = np.asarray(month, dtype=np.int64)
    return pd.DataFrame({
        "code": np.arange(len(month)) % 80 if code is None else code,
        "year": month // 12,
        "month": month,
        "gap": np.asarray(gap, dtype=np.float64),
    })


def spread(mean: float, noise: float = 1.0, n: int = 960, seed: int = 0) -> pd.DataFrame:
    """Ten years, every month, with exactly this average."""
    values = np.random.default_rng(seed).normal(0, noise, n)
    return rows(values - values.mean() + mean, np.arange(n) % 120)


def test_the_range_and_the_month_gap_are_the_planning_formulas() -> None:
    spec = importlib.util.spec_from_file_location("planning", PLAN)
    assert spec is not None and spec.loader is not None
    plan = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = plan
    spec.loader.exec_module(plan)
    for seed in range(20):
        rng = np.random.default_rng(seed)
        month, other = (np.concatenate([np.arange(16) * 12, rng.integers(0, 192, n)]) for n in (900, 2000))
        gap, rest = rng.normal(0.3, 5, len(month)) + rng.normal(0, 2, 16)[month // 12], rng.normal(0, 5, len(other))
        found = compare.average(rows(gap, month))
        reach = plan.T_99 * plan.error_by_year(gap, month)
        assert (found.mean, found.low, found.high) == pytest.approx((gap.mean(), gap.mean() - reach, gap.mean() + reach))
        assert compare.same_month(rows(gap, month), rows(rest, other)).gap == pytest.approx(plan.same_month(gap, month, rest, other))


def test_the_month_and_the_best_year_are_those_of_the_core_entry_study() -> None:
    for seed in range(20):
        rng = np.random.default_rng(seed)
        table = rows(rng.normal(-1, 20, 400), rng.integers(0, 150, 400))
        on = rng.random(400) < 0.3
        theirs = table.rename(columns={"gap": "excess"}).assign(hot=np.where(on, conditions.STATES["on"], conditions.STATES["off"]))
        picked, others = table.loc[on], table.loc[~on]
        month, counted = compare.same_month(picked, others), conditions.month_support(theirs)
        assert month.gap == pytest.approx(entry.same_month(theirs)) and month.cover == counted["share_of_on_covered"]
        assert (month.picked.trades, month.others.trades) == (counted["on"]["trades"], counted["off"]["trades"])
        assert compare.without_the_best(picked) == pytest.approx(entry.without_the_best(theirs.loc[on]))


def test_by_hand() -> None:
    table = rows([1, 3, 5, -1], [0, 1, 12, 13])
    found = compare.average(table)
    assert found.mean == 2 and found.high == pytest.approx(2 + 63.657 * np.sqrt(2 * 0) / 4)  # both years average 2: nothing left between them
    assert compare.average(rows([1, 3], [0, 1])) == compare.Average(2.0, None, None)  # one year has no range
    month = compare.same_month(rows([4, 6, 1], [0, 0, 5]), rows([1, 9], [0, 7]))
    assert month.gap == 4 and month.cover == pytest.approx(2 / 3) and (month.picked.trades, month.others.trades) == (2, 1)
    assert compare.same_month(rows([1], [0]), rows([1], [1])).gap is None
    assert compare.by_year(table) == {0: {"trades": 2, "mean": 2.0}, 1: {"trades": 2, "mean": 2.0}}


def test_one_good_year_or_ten_trades_are_taken_out_one_at_a_time() -> None:
    few = rows([100.0] * 10 + [0.0] * 90, [0] * 10 + [12 * (1 + k % 9) for k in range(90)])
    assert compare.without_the_best(few) == {"year": 0, "without_year": 0.0, "without_ten": 0.0}
    many_small = rows([2.0] * 50 + [30.0], [0] * 50 + [12])  # the best year is the largest total, not the largest average
    assert compare.without_the_best(many_small)["year"] == 0
    assert compare.without_the_best(few.iloc[:0]) == {"year": None, "without_year": None, "without_ten": None}


@pytest.mark.parametrize(
    ("picked", "others", "answer", "reason"),
    [
        (spread(2.0), spread(0.0, seed=1), "worth_confirming", None),
        (spread(0.5), spread(0.0, seed=1), "short_of_useful", None),
        (spread(-3.0), spread(0.0, seed=1), "short_of_useful", None),
        (spread(0.9, noise=12), spread(0.0, seed=1), "cannot_tell", "the average is below the useful gap"),
        (spread(1.2, noise=40), spread(0.0, seed=1), "cannot_tell", "the range holds zero"),
        (spread(2.0), spread(3.0, seed=1), "cannot_tell", "not better than the rest of its month"),
        (spread(2.0), spread(0.0, n=240, seed=1), "cannot_tell", "too few to compare inside a month"),
        (spread(2.0, n=240), spread(0.0, seed=1), "cannot_tell", "too few purchases"),
    ],
)
def test_the_three_answers_exclude_each_other(picked: pd.DataFrame, others: pd.DataFrame, answer: str, reason: str | None) -> None:
    found, reasons = compare.reading(picked, others)
    assert found == answer and ((reason in reasons) if reason else not reasons), reasons


def test_large_stocks_are_not_compared_with_small_ones_when_the_study_asks_for_it() -> None:
    """Picked purchases are mostly large and large ones do better: the month alone says better, the same size says worse."""
    picked = rows([5.0] * 9 + [-3.0], [0] * 10).assign(large=[True] * 9 + [False])
    others = rows([6.0] + [-2.0] * 9, [0] * 10).assign(large=[True] + [False] * 9)
    assert compare.same_month(picked, others).gap == pytest.approx(4.2 + 1.2)
    sized = compare.same_month(picked, others, ("month", "large"))
    assert sized.gap == pytest.approx(-1.0) and sized.cover == 1.0
    only_large = compare.same_month(picked, others.iloc[:1], ("month", "large"))
    assert only_large.cover == 0.9 and (only_large.picked.trades, only_large.others.trades) == (9, 1)  # the cell without others drops out
    with pytest.raises(ValueError, match="needs the month"):
        compare.same_month(picked, others, ("large",))


def test_a_thin_month_stops_the_answer_only_where_the_registration_says_so() -> None:
    picked, few = spread(-3.0), spread(0.0, n=240, seed=1)
    assert compare.reading(picked, few) == ("short_of_useful", ())
    assert compare.reading(picked, few, month_needed=True) == ("cannot_tell", (compare.THIN_MONTH,))
    enough = spread(0.0, seed=1)
    assert compare.reading(picked, enough, month_needed=True) == ("short_of_useful", ())
    large, small = picked.assign(large=True), enough.assign(large=False)
    assert compare.reading(large, small, within=("month", "large"), month_needed=True)[0] == "cannot_tell"


def test_the_same_month_of_two_years_is_not_the_same_month() -> None:
    table = rows([1.0, 2.0], [0, 12])
    with pytest.raises(ValueError, match="one year"):
        compare.same_month(table.assign(month=1), table)


def test_an_unknown_gap_is_never_averaged_away() -> None:
    with pytest.raises(ValueError, match="known gap"):
        compare.average(rows([1.0, np.nan], [0, 12]))
