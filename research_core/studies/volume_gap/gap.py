"""The adjusted difference between the emptiest and the fullest third, its range, and how small a one a sample could show.

`design` and `adjusted_gap` are the comparison the registration fixes (V6): one linear regression of a yes-or-no outcome on the
group, the year, the distance and the past year's gain. This module takes the outcome as an argument and cannot make one from
prices. Until the comparison is registered it is only given invented outcomes.

`smallest_visible` needs no outcome at all: it reads who is in which group, year, month and stock.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

EMPTIEST, MIDDLE, FULLEST = 0, 1, 2
CLUSTERS = ("code", "month", "year")
SHARED: Mapping[str, float] = {"code": 0.05, "month": 0.02, "year": 0.005}  # share of an outcome's variance one group has in common
LEAST_WIDENING = 1.5  # of the standard error of unrelated rows: the harsher end of the direction draft
VARIANCE = 0.25  # of a yes-or-no outcome at one half, the largest it can be
POWER_Z = 0.8416  # 80%
# Student t, two-sided 95%, by degrees of freedom from 1
_T95 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086)

Floats = NDArray[np.float64]


@dataclass(frozen=True)
class Gap:
    """Points between the groups, emptiest minus fullest; `errors` by what is taken as one independent piece."""

    gap: float
    low: float
    high: float
    errors: Mapping[str, float]


def design(rows: pd.DataFrame) -> Floats:
    """First column: 1 for the emptiest third, 0 for the fullest. Then log distance, two distance thirds, two gain thirds, the years."""
    group = rows["group"].to_numpy(dtype=np.int64)
    if not np.isin(group, (EMPTIEST, FULLEST)).all():
        raise ValueError("only the emptiest and the fullest third are compared")
    columns = [group == EMPTIEST, np.log(rows["distance"].to_numpy(dtype=np.float64))]
    columns += [rows[name].to_numpy() == third for name in ("distance_third", "gain_third") for third in (1, 2)]
    columns += [rows["year"].to_numpy() == year for year in np.unique(rows["year"].to_numpy())]
    return np.column_stack(columns).astype(np.float64)


def separable(matrix: Floats) -> bool:
    """Whether the group is more than a mix of the year, the distance and the gain in these rows."""
    return bool(np.linalg.matrix_rank(np.delete(matrix, 0, axis=1)) < np.linalg.matrix_rank(matrix))


def pull(matrix: Floats) -> Floats:
    """How much each row's outcome moves the adjusted difference; adds up to +1 over the emptiest and to -1 over the fullest."""
    if not separable(matrix):
        raise ValueError("the groups cannot be told apart from the year, the distance and the gain")
    return np.asarray(np.linalg.pinv(matrix)[0], dtype=np.float64)


def adjusted_gap(rows: pd.DataFrame, outcome: Floats) -> Gap:
    """The adjusted difference in points and its 95% range.

    The range takes stocks, months and years in turn as the independent pieces, keeps the largest of the three standard
    errors and uses Student t with the number of years minus one: falls come together, so there are few separate looks.
    """
    matrix = design(rows)
    own = pull(matrix)
    y = np.asarray(outcome, dtype=np.float64)
    if y.shape != own.shape or not np.isfinite(y).all():
        raise ValueError("every row needs a known outcome; unknown ones are set to an extreme or left out before this")
    left = y - matrix @ (np.linalg.pinv(matrix) @ y)
    spare = (len(y) - 1) / (len(y) - np.linalg.matrix_rank(matrix))
    errors: dict[str, float] = {}
    for name in CLUSTERS:
        pieces = _together(own * left, [rows[name]])
        errors[name] = 100 * math.sqrt(spare * len(pieces) / (len(pieces) - 1) * float((pieces**2).sum()))
    gap = 100 * float(own @ y)
    reach = t95(rows["year"].nunique() - 1) * max(errors.values())
    return Gap(gap, gap - reach, gap + reach, errors)


def smallest_visible(rows: pd.DataFrame) -> dict[str, Any] | None:
    """The smallest true difference, in points, that this sample's range would keep above zero in 80 of 100 tries.

    None when the groups cannot be told apart from what is adjusted for: then no difference is visible at all.

        variance = 0.25 * [ (1 - sum rho) * sum a^2 + sum over kinds of rho * sum over (group, piece) of (sum a)^2 ]

    `a` is each row's `pull`, so overlap of the group with distance, gain and year already costs what it costs here. `rho` is
    an assumption fixed before the count (`SHARED`): what a stock, a month or a year does to one group alone. The standard error
    is never taken below `LEAST_WIDENING` times that of unrelated rows.
    """
    matrix = design(rows)
    if not separable(matrix):
        return None
    own = pull(matrix)
    unrelated = float((own**2).sum())
    parts = {"own": (1 - sum(SHARED.values())) * unrelated}
    for name, rho in SHARED.items():
        parts[name] = rho * float((_together(own, [rows["group"], rows[name]]) ** 2).sum())
    widening = math.sqrt(sum(parts.values()) / unrelated)
    used = max(LEAST_WIDENING, widening)
    years = int(rows["year"].nunique())
    factor = t95(years - 1) + POWER_Z
    return {
        "events": len(rows),
        "years": years,
        "error_if_unrelated": 100 * math.sqrt(VARIANCE * unrelated),
        "error_without_adjusting": 100 * math.sqrt(VARIANCE * sum(1 / n for n in rows["group"].value_counts())),
        "widening_from_structure": widening,
        "widening_used": used,
        "smallest_visible": factor * 100 * math.sqrt(VARIANCE * unrelated) * used,
    }


def t95(freedom: int) -> float:
    if not 1 <= freedom <= len(_T95):
        raise ValueError(f"the table of Student t covers 2 to {len(_T95) + 1} years, not {freedom + 1}")
    return _T95[freedom - 1]


def _together(values: Floats, keys: Sequence[Any]) -> Floats:
    """`values` added up within equal keys."""
    return pd.Series(values).groupby([key.to_numpy() for key in keys]).sum().to_numpy(dtype=np.float64)
