"""How small a difference per unit of risk the counted sample could show, from made-up payoffs only (F6 of the registration).

Input is the *structure* of the counted sample: how many controls each event has and their weights, which control
stock-days are used more than once, and how events and controls gather in the same stocks, months and years. Payoffs
are two invented shapes in units of the risk taken (R); nothing here is, or estimates, a market result.

With `a` the signed weight of a stock-day in "event mean minus weighted control mean" (repeated uses added up), sigma
the shape's standard deviation and rho the share of the payoff's variance that a cluster has in common on one side,

    variance = sigma^2 * [ (1 - sum rho) * sum a^2 + sum over cluster kinds of rho * sum over (side, cluster) of (sum a)^2 ]

What a day does to both sides alike cancels in a same-day comparison and is left out; the clusters here are what one
side gets and the other does not. The rhos are assumptions, fixed before any count (`CLUSTERS`), and the variance is
never taken below `FLOOR` times that of independent rows, the direction draft's harsher column.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from statistics import NormalDist
from typing import Any, cast

import numpy as np
import pandas as pd

MATERIAL = 0.5  # R: C5's smallest difference worth another study
ALPHA, POWER = 0.025, 0.80
FLOOR = 4.0
CLUSTERS: Mapping[str, float] = {"stock": 0.05, "month": 0.02, "year": 0.005}


@dataclass(frozen=True)
class Shape:
    """A trade loses 1R with probability `lose`, else wins a lognormal multiple with this mean and log spread."""

    lose: float
    mean_win: float
    spread: float

    @property
    def mean(self) -> float:
        return (1 - self.lose) * self.mean_win - self.lose

    @property
    def sd(self) -> float:
        second = (1 - self.lose) * self.mean_win**2 * math.exp(self.spread**2) + self.lose
        return math.sqrt(second - self.mean**2)

    def draw(self, rng: np.random.Generator, size: int | tuple[int, ...]) -> np.ndarray:
        wins = rng.lognormal(math.log(self.mean_win) - self.spread**2 / 2, self.spread, size)
        return np.where(rng.random(size) < self.lose, -1.0, wins)


# The two shapes of `tasks/20261228-lei-source-reread/detectable_difference.py`.
SHAPES: Mapping[str, Shape] = {"small_wins": Shape(0.60, 2.0, 0.6), "big_wins": Shape(0.73, 4.0, 0.8)}


def stock_day_weights(matched: pd.DataFrame, controls: pd.DataFrame) -> pd.DataFrame:
    """One row per side and stock-day with its signed weight `a` in the difference; a control used twice adds up."""
    n = len(matched)
    columns = ["side", "code", "t0", "month", "year", "a"]
    parts = [
        matched.assign(side="event", a=1.0 / n if n else np.nan)[columns],
        controls.assign(side="control", a=-controls["weight"] / n if n else np.nan)[columns],
    ]
    rows = cast(pd.DataFrame, pd.concat(parts, ignore_index=True))
    return cast(pd.DataFrame, rows.groupby(["side", "code", "t0", "month", "year"], as_index=False)["a"].sum())


def relative_variance(rows: pd.DataFrame, clusters: Mapping[str, float] = CLUSTERS) -> dict[str, float]:
    """Each part of variance / sigma^2, and their sum in `total`."""
    if not 0 <= sum(clusters.values()) < 1:
        raise ValueError("the shared shares of variance must add up to less than one")
    a = rows["a"].to_numpy(dtype=np.float64)
    out = {"own": (1 - sum(clusters.values())) * float((a**2).sum())}
    for kind, rho in clusters.items():
        together = rows.groupby(["side", "code" if kind == "stock" else kind])["a"].sum().to_numpy(dtype=np.float64)
        out[kind] = rho * float((together**2).sum())
    return {**out, "total": sum(out.values())}


def visible_difference(matched: pd.DataFrame, controls: pd.DataFrame) -> dict[str, Any]:
    """The smallest difference seen with 80% power at two-sided 0.025, per payoff shape, for this sample's structure."""
    n = len(matched)
    if not n or not len(controls):
        nothing = dict.fromkeys(SHAPES, math.nan)
        return {"events": n, "independent": math.nan, "parts": {}, "inflation": math.nan, "used_inflation": math.nan, "smallest_visible": nothing}
    independent = (n + float((controls["weight"].to_numpy(dtype=np.float64) ** 2).sum())) / n**2
    parts = relative_variance(stock_day_weights(matched, controls))
    inflation = parts["total"] / independent
    used = max(FLOOR, inflation)
    z = NormalDist().inv_cdf(1 - ALPHA / 2) + NormalDist().inv_cdf(POWER)
    return {
        "events": n,
        "independent": independent,
        "parts": parts,
        "inflation": inflation,
        "used_inflation": used,
        "without_floor": {name: z * shape.sd * math.sqrt(independent * inflation) for name, shape in SHAPES.items()},
        "smallest_visible": {name: z * shape.sd * math.sqrt(independent * used) for name, shape in SHAPES.items()},
    }
