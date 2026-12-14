"""Bootstraps, the family-wise critical value, row labels and the headline shape (`pattern-stops-inference.v1`).

Mission M9. Every row is a `[stock, year, metric]` integer cube of `pattern_stops_grades_v1`
counts. Both bootstraps draw their stock (and year) weights ONCE and reuse them for every
row and baseline, so differences between rows are paired. Seeds: `stock` 20261105 and
`two_way` 20261106, 2,000 draws each; the two-way year weights use seed + 1 (PR 61's
convention, `scripts/run_momentum_only.py`).

Comparison family: every registered row x {R2, R3, R5} x {CORE, C-base} = 6N comparisons.
`d` is the row's cumulative rate minus the baseline's, `se` its bootstrap standard
deviation (ddof 1) over draws. The simultaneous critical value `c` is the 95th percentile
over draws of `max |d* - d| / se` across the whole family, so it is never smaller than any
single comparison's own 95th percentile of |z|. A comparison without a finite estimate,
without a finite `d*` in every draw, or with `se == 0` is undefined: it cannot pass any
label and does not enter the max (reported, never hidden).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from research_core.count_cube_v1 import bootstrap_weights, percentile_interval, resampled_totals
from research_core.pattern_stops_grades_v1 import CUMULATIVE, METRICS, cumulative_counts

LOGGER = logging.getLogger(__name__)
DEFINITION_ID = "pattern-stops-inference.v1"
REPS = 2000
BOOTSTRAPS = (("stock", 20261105), ("two_way", 20261106))
BASELINES = ("CORE", "C-base")
MULTIPLES = tuple(CUMULATIVE)  # R2, R3, R5
MIN_KNOWN_EVENTS = 100
MIN_KNOWN_STOCKS = 30
FAMILY_LEVEL = 95.0
CHANCE_PER_ROW = 0.025

Label = Literal["higher_clear_family", "no_gain_family", "inseparable", "unresolved"]
Shape = Literal["holds", "partial", "fails", "indeterminate"]
R_INDEX = {name: position + 1 for position, name in enumerate(CUMULATIVE)}  # column in [known, R2, R3, R5]


@dataclass(frozen=True)
class RowInput:
    """One registered row plus the baselines it is compared with (a coverage-limited row brings its own)."""

    name: str
    cube: NDArray[np.integer]
    baselines: Mapping[str, NDArray[np.integer]]


@dataclass
class _Comparison:
    d: float
    se: float
    low: float | None
    high: float | None
    defined: bool


@dataclass
class MethodResult:
    method: str
    seed: int
    critical: float
    comparisons: dict[tuple[str, str, str], _Comparison]  # (row, multiple, baseline)
    family_size: int
    defined_size: int
    draws: int = REPS
    extra: dict[str, Any] = field(default_factory=dict)


def _reduced(cube: NDArray[np.integer]) -> NDArray[np.int64]:
    """`[stock, year, 4]`: known_n, R2, R3, R5 counts; only these affect any estimate."""
    return cumulative_counts(np.asarray(cube))


def _rates(totals: NDArray[np.float64]) -> NDArray[np.float64]:
    """`[..., 3]` cumulative rates from `[..., 4]` totals; NaN where nothing is known."""
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(totals[..., :1] > 0, totals[..., 1:] / totals[..., :1], np.nan)


def draw_weights(n_stocks: int, n_years: int, *, reps: int = REPS) -> dict[str, tuple[NDArray[np.int32], NDArray[np.int32] | None]]:
    """The two bootstraps' shared resampling weights (stock; stock x year)."""
    seeds = dict(BOOTSTRAPS)
    return {
        "stock": (bootstrap_weights(n_stocks, reps, seeds["stock"]), None),
        "two_way": (bootstrap_weights(n_stocks, reps, seeds["two_way"]), bootstrap_weights(n_years, reps, seeds["two_way"] + 1)),
    }


def known_stock_n(cube: NDArray[np.integer]) -> int:
    """Stocks with at least one graded event: the `inseparable` stock count."""
    return int((cube[..., METRICS.index("known_n")].sum(axis=1) > 0).sum())


def is_inseparable(cube: NDArray[np.integer]) -> bool:
    """Fewer than 100 graded events, or graded events on fewer than 30 stocks (M9)."""
    return int(cube[..., METRICS.index("known_n")].sum()) < MIN_KNOWN_EVENTS or known_stock_n(cube) < MIN_KNOWN_STOCKS


def run_method(
    rows: Sequence[RowInput],
    method: str,
    stock_weights: NDArray[np.int32],
    year_weights: NDArray[np.int32] | None,
    *,
    seed: int,
) -> MethodResult:
    """One bootstrap over the whole family: per-comparison intervals and the single critical value."""
    names = [row.name for row in rows]
    if len(set(names)) != len(names):
        raise ValueError("row names must be unique")
    reps = stock_weights.shape[0]
    running_max = np.zeros(reps)
    comparisons: dict[tuple[str, str, str], _Comparison] = {}
    family = defined = 0
    for row in rows:
        if set(row.baselines) != set(BASELINES):
            raise ValueError(f"row {row.name} must supply exactly the baselines {BASELINES}")
        if row.name in BASELINES:
            raise ValueError(f"baseline {row.name} cannot be a registered row")
        row_cube = _reduced(row.cube)
        row_hat = _rates(row_cube.sum(axis=(0, 1), dtype=np.float64))
        row_star = _rates(resampled_totals(row_cube, stock_weights, year_weights))
        for baseline in BASELINES:
            base_cube = _reduced(row.baselines[baseline])
            if base_cube.shape != row_cube.shape:
                raise ValueError(f"baseline {baseline} of {row.name} has a different stock x year shape")
            base_hat = _rates(base_cube.sum(axis=(0, 1), dtype=np.float64))
            base_star = _rates(resampled_totals(base_cube, stock_weights, year_weights))
            for multiple, column in R_INDEX.items():
                key = (row.name, multiple, baseline)
                family += 1
                d_hat = float(row_hat[column - 1] - base_hat[column - 1])
                d_star = row_star[:, column - 1] - base_star[:, column - 1]
                if not (np.isfinite(d_hat) and np.isfinite(d_star).all()):
                    comparisons[key] = _Comparison(d_hat if np.isfinite(d_hat) else float("nan"), float("nan"), None, None, False)
                    continue
                se = float(np.std(d_star, ddof=1))
                low, high = percentile_interval(d_star)
                if not se > 0:
                    comparisons[key] = _Comparison(d_hat, se, low, high, False)
                    continue
                comparisons[key] = _Comparison(d_hat, se, low, high, True)
                running_max = np.maximum(running_max, np.abs(d_star - d_hat) / se)
                defined += 1
    if not defined:
        raise ValueError("no defined comparison: the critical value does not exist")
    critical = float(np.percentile(running_max, FAMILY_LEVEL))
    LOGGER.info("Method %s family=%d defined=%d critical=%.4f", method, family, defined, critical)
    return MethodResult(method, seed, critical, comparisons, family, defined, reps)


def run_family(rows: Sequence[RowInput], *, reps: int = REPS) -> dict[str, MethodResult]:
    """Both bootstraps over the registered family with one set of draws per method."""
    if not rows:
        raise ValueError("at least one registered row is required")
    shape = rows[0].cube.shape
    if any(row.cube.shape != shape for row in rows):
        raise ValueError("all rows must share one stock x year x metric shape")
    weights = draw_weights(shape[0], shape[1], reps=reps)
    seeds = dict(BOOTSTRAPS)
    return {method: run_method(rows, method, sw, yw, seed=seeds[method]) for method, (sw, yw) in weights.items()}


def row_labels(rows: Sequence[RowInput], results: Mapping[str, MethodResult]) -> dict[str, dict[str, dict[str, Any]]]:
    """Per row and multiple: the family label and the descriptive per-row `higher_clear`.

    `higher_clear_family`: for BOTH baselines and BOTH bootstraps the simultaneous lower
    bound `d - c*se` is > 0. `no_gain_family`: against CORE, in both bootstraps, the
    simultaneous upper bound `d + c*se` is <= 0. `higher_clear` (description only) uses the
    per-row 95% percentile interval on the same four combinations. `inseparable` wins over
    everything; anything else is `unresolved`.

    Formal labels need exactly the two registered bootstraps (`stock`, `two_way`), each
    keyed by its own name and each covering the same complete registered family (every row
    x multiple x baseline); anything else raises, so no label comes from a partial family.
    """
    expected_methods = {method for method, _ in BOOTSTRAPS}
    if set(results) != expected_methods or any(key != result.method for key, result in results.items()):
        raise ValueError(f"row_labels needs exactly the bootstraps {sorted(expected_methods)}, got {sorted(results)}")
    if not rows:
        raise ValueError("at least one registered row is required")
    names = [row.name for row in rows]
    if len(set(names)) != len(names):
        raise ValueError("registered row names must be unique")
    family_keys = {(name, multiple, baseline) for name in names for multiple in MULTIPLES for baseline in BASELINES}
    for method, result in results.items():
        if set(result.comparisons) != family_keys or result.family_size != len(family_keys):
            raise ValueError(f"bootstrap {method} does not cover the same complete registered family")
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        inseparable = is_inseparable(row.cube)
        per_multiple: dict[str, dict[str, Any]] = {}
        for multiple in MULTIPLES:
            clear = clear_family = no_gain = True
            for result in results.values():
                for baseline in BASELINES:
                    comp = result.comparisons[row.name, multiple, baseline]
                    if not comp.defined:
                        clear = clear_family = False
                        if baseline == "CORE":
                            no_gain = False
                        continue
                    clear &= comp.low is not None and comp.low > 0
                    clear_family &= comp.d - result.critical * comp.se > 0
                    if baseline == "CORE":
                        no_gain &= comp.d + result.critical * comp.se <= 0
            label: Label = "inseparable" if inseparable else "higher_clear_family" if clear_family else "no_gain_family" if no_gain else "unresolved"
            per_multiple[multiple] = {"label": label, "higher_clear": bool(clear and not inseparable)}
        out[row.name] = per_multiple
    return out


@dataclass(frozen=True)
class Headline:
    shape: Shape
    registered_n: int
    determinable_n: int
    counted_rows: tuple[str, ...]  # all three multiples higher_clear_family
    any_multiple_rows: tuple[str, ...]  # at least one multiple higher_clear_family
    family_rows_by_multiple: dict[str, int]
    higher_clear_rows_by_multiple: dict[str, int]
    chance_expected_rows: float


def classify_pattern_half(labels: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> Headline:
    """The pattern half's shape exactly as M9 states it.

    holds: at least one row with R2, R3 and R5 all `higher_clear_family`.
    partial: no such row, but some row has `higher_clear_family` on at least one multiple.
    fails: no row has it on any multiple, determinable (not inseparable) rows are at least
      half of the registered rows, and every determinable row is `no_gain_family` on all
      three multiples.
    indeterminate: no row has it on any multiple and `fails` does not apply.
    """
    registered = len(labels)
    if not registered:
        raise ValueError("no registered rows to classify")
    family = {name: [labels[name][m]["label"] for m in MULTIPLES] for name in labels}
    determinable = [name for name, values in family.items() if "inseparable" not in values]
    counted = tuple(name for name, values in family.items() if all(v == "higher_clear_family" for v in values))
    anywhere = tuple(name for name, values in family.items() if any(v == "higher_clear_family" for v in values))
    if counted:
        shape: Shape = "holds"
    elif anywhere:
        shape = "partial"
    elif 2 * len(determinable) >= registered and determinable and all(all(v == "no_gain_family" for v in family[name]) for name in determinable):
        shape = "fails"
    else:
        shape = "indeterminate"
    return Headline(
        shape=shape,
        registered_n=registered,
        determinable_n=len(determinable),
        counted_rows=counted,
        any_multiple_rows=anywhere,
        family_rows_by_multiple={m: sum(labels[n][m]["label"] == "higher_clear_family" for n in labels) for m in MULTIPLES},
        higher_clear_rows_by_multiple={m: sum(bool(labels[n][m]["higher_clear"]) for n in labels) for m in MULTIPLES},
        chance_expected_rows=CHANCE_PER_ROW * registered,
    )
