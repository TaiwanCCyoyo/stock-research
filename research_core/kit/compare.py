"""Is a picked group of purchases better than 0050, and better than the others of the same month? For history already seen.

The input has one row per comparable purchase: `code`, `year` and `month` of the signal (a month of one year, such
as 201503), and `gap`, the purchase minus 0050 over the same days in points. Purchases whose result or group is unknown
are counted and reported by the study before this. Three questions, in the order a study reports them: how large is the average gap and
how well is it known; is the group better than the rest of its month; does a single year or a handful of trades make it.

`reading` turns them into one of three answers that exclude each other. It explores: the range treats the year of the
signal as the only independent piece, and in invented worlds with several bad years in a row the 99% range held the true
average about 97% of the time (`tasks/20261228-ma-squeeze-breakout/detectable_difference.py`). It is no test and no proof.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

MIN_TRADES, MIN_STOCKS, MIN_YEARS = 300, 50, 5
MIN_MONTH_COVER = 0.5  # of the picked purchases, how many must sit in months that also hold others
USEFUL = 1.0  # points a trade: less than this is lost by one poor fill
TOP = 10
WORTH_CONFIRMING, SHORT_OF_USEFUL, CANNOT_TELL = "worth_confirming", "short_of_useful", "cannot_tell"
THIN_MONTH = "too few to compare inside a month"
# Student t, two-sided 99%, by degrees of freedom from 1
_T99 = (63.657, 9.925, 5.841, 4.604, 4.032, 3.707, 3.499, 3.355, 3.250, 3.169, 3.106, 3.055, 3.012, 2.977, 2.947, 2.921, 2.898, 2.878, 2.861, 2.845)

_Floats = NDArray[np.float64]


@dataclass(frozen=True)
class Support:
    trades: int
    stocks: int
    years: int

    @property
    def enough(self) -> bool:
        return self.trades >= MIN_TRADES and self.stocks >= MIN_STOCKS and self.years >= MIN_YEARS


@dataclass(frozen=True)
class Average:
    """`low` and `high` are the 99% range; None with fewer than two years."""

    mean: float | None
    low: float | None
    high: float | None


@dataclass(frozen=True)
class SameMonth:
    """Picked minus others inside each month that has both, or each finer cell, weighted by the picked purchases in it."""

    gap: float | None
    cover: float
    picked: Support
    others: Support

    @property
    def enough(self) -> bool:
        return self.picked.enough and self.others.enough and self.cover >= MIN_MONTH_COVER


def support(rows: pd.DataFrame) -> Support:
    return Support(len(rows), len(set(rows["code"])), len(set(rows["year"])))


def average(rows: pd.DataFrame) -> Average:
    """The average gap and its range, with each year of the signal as one piece."""
    gap = _gap(rows)
    if not len(gap):
        return Average(None, None, None)
    mean = float(gap.mean())
    pieces = np.array([part.sum() for part in _by(rows, "year", gap - mean).values()])
    years = len(pieces)
    if years < 2:
        return Average(mean, None, None)
    if years > len(_T99) + 1:
        raise ValueError("the table of Student t ends at 21 years")
    reach = _T99[years - 2] * float(np.sqrt(years / (years - 1) * (pieces**2).sum())) / len(gap)
    return Average(mean, mean - reach, mean + reach)


def same_month(picked: pd.DataFrame, others: pd.DataFrame, within: Sequence[str] = ("month",)) -> SameMonth:
    """`within`: the columns two purchases must share to be compared; add one, such as a size class, where the groups differ in it."""
    if "month" not in within:
        raise ValueError("a comparison inside a month needs the month")
    pairs = {(month, year) for rows in (picked, others) for month, year in zip(rows["month"], rows["year"], strict=True)}
    if len(pairs) > len({month for month, _ in pairs}):
        raise ValueError("a month must belong to one year, such as 201503")
    inside, outside = (_cells(rows, within) for rows in (picked, others))
    shared = sorted(set(inside) & set(outside))
    mine, rest = (rows.iloc[[row for cell in shared for row in cells[cell]]] for rows, cells in ((picked, inside), (others, outside)))
    cover = len(mine) / len(picked) if len(picked) else 0.0
    if not shared:
        return SameMonth(None, cover, support(mine), support(rest))
    own, other = _gap(picked), _gap(others)
    gap = sum(len(inside[cell]) * float(own[inside[cell]].mean() - other[outside[cell]].mean()) for cell in shared) / len(mine)
    return SameMonth(gap, cover, support(mine), support(rest))


def without_the_best(rows: pd.DataFrame) -> dict[str, Any]:
    """The average left without the year that adds the most in total, and without the ten largest gaps; each alone."""
    gap = _gap(rows)
    if not len(gap):
        return {"year": None, "without_year": None, "without_ten": None}
    years = _by(rows, "year", gap)
    best = max(years, key=lambda year: float(years[year].sum()))
    return {"year": best, "without_year": _mean(gap[rows["year"].to_numpy() != best]), "without_ten": _mean(np.sort(gap)[:-TOP])}


def by_year(rows: pd.DataFrame) -> dict[int, dict[str, Any]]:
    return {year: {"trades": len(part), "mean": float(part.mean())} for year, part in _by(rows, "year", _gap(rows)).items()}


def reading(
    picked: pd.DataFrame, others: pd.DataFrame, useful: float = USEFUL, within: Sequence[str] = ("month",), *, month_needed: bool = False
) -> tuple[str, tuple[str, ...]]:
    """One of three answers, and the reasons when it cannot be told.

    `worth_confirming`: at least `useful` points on average, the range above zero, and better than the rest of the month.
    `short_of_useful`: the whole range is below `useful`; it may still be a small gain. Anything else cannot be told.

    What a registration says of a comparison inside the month that is too small differs, so the study states it:
    `month_needed=False` only bars `worth_confirming` (20261228-ma-squeeze-breakout); True means nothing can be told
    (20261228-institutional-flow-condition).
    """
    if not support(picked).enough:
        return CANNOT_TELL, ("too few purchases",)
    known, month = average(picked), same_month(picked, others, within)
    assert known.mean is not None and known.low is not None and known.high is not None  # five years or more
    if month_needed and not month.enough:
        return CANNOT_TELL, (THIN_MONTH,)
    if known.high < useful:
        return SHORT_OF_USEFUL, ()
    failed: Mapping[str, bool] = {
        "the range holds zero": known.low <= 0,
        "the average is below the useful gap": known.mean < useful,
        THIN_MONTH: not month.enough,
        "not better than the rest of its month": month.enough and (month.gap is None or month.gap <= 0),
    }
    reasons = tuple(name for name, holds in failed.items() if holds)
    return (CANNOT_TELL, reasons) if reasons else (WORTH_CONFIRMING, ())


def _gap(rows: pd.DataFrame) -> _Floats:
    values = rows["gap"].to_numpy(dtype=np.float64)
    if not np.isfinite(values).all():
        raise ValueError("every row needs a known gap; report the unknown ones before this")
    return values


def _by(rows: pd.DataFrame, name: str, values: _Floats) -> dict[int, _Floats]:
    keys, row = np.unique(rows[name].to_numpy(dtype=np.int64), return_inverse=True)
    return {int(key): values[row == k] for k, key in enumerate(keys)}


def _cells(rows: pd.DataFrame, within: Sequence[str]) -> dict[tuple[Any, ...], list[int]]:
    """Row positions by the values of `within`."""
    cells: dict[tuple[Any, ...], list[int]] = {}
    for row, cell in enumerate(zip(*(rows[name] for name in within), strict=True)):
        cells.setdefault(cell, []).append(row)
    return cells


def _mean(values: _Floats) -> float | None:
    return float(values.mean()) if len(values) else None
