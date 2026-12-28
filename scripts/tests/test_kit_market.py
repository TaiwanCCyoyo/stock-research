"""The kit's days, stocks and usable rows are those of the earlier studies; it knows no study. Invented prices only."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from research_core import ma_bull_terrain_counts_v1 as terrain
from research_core import momentum_only_v1 as momentum
from research_core.kit import market
from research_core.pattern_scan_inputs_v1 import daily_qualification

DAYS = pd.bdate_range("2014-01-06", periods=700)
KIT = Path(market.__file__).parent
BASE = {"research_core.kit", "research_core.maintained_adjusted_daily", "research_core.run_receipt"}


def stock(seed: int, days: pd.DatetimeIndex = DAYS) -> pd.DataFrame:
    """A random path with one-price days, gaps, bad rows and prices that differ only by rounding."""
    rng, n = np.random.default_rng(seed), len(days)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.03, n)))
    opened = close * np.exp(rng.normal(0, 0.01, n))
    table = pd.DataFrame({"Open": opened, "High": np.maximum(opened, close) * 1.01, "Low": np.minimum(opened, close) * 0.99, "Close": close}, index=days)
    volume = np.where(rng.random(n) < 0.02, 0.0, rng.uniform(5, 40, n))
    table = table.assign(VolumeLots=volume, RawClose=close, Quality=rng.random(n) > 0.004, quality_reason=None).astype({"quality_reason": object})
    for day in rng.choice(n, 40, replace=False):
        kind = day % 5
        if kind == 0:
            table.iloc[day, :4] = close[day]  # one price
        elif kind == 1:
            table.iloc[day, 1] = max(opened[day], close[day]) * (1 - 5e-10)  # below the close by less than rounding
        elif kind == 2:
            table.iloc[day, 1] = close[day] * (1 - 1e-6)  # a real contradiction
        elif kind == 3:
            table.iloc[day, :4] = np.nan
        else:
            table.iloc[day, 0] = -1.0
    if seed % 3 == 0:
        table.iloc[400:, :4] *= 2.5  # a level change nobody explained
    if seed % 4 == 0:
        table.iloc[300, table.columns.get_loc("quality_reason")] = "other|unexplained_adjusted_jump"
    return table


def test_the_calendar_and_the_stocks_are_the_approved_ones() -> None:
    assert market.calendar().equals(momentum.pr17_calendar())
    assert list(market.codes()) == momentum.pr17_codes()
    assert np.array_equal(market.years(DAYS), momentum.calendar_years(DAYS))


@pytest.mark.parametrize("seed", range(24))
def test_usable_and_eligible_days_are_the_earlier_ones(seed: int) -> None:
    reference = stock(seed)
    mine, (bars, removed) = market.prices(reference), terrain.stock_bars(reference)
    assert removed > 0 and not mine.valid.all()
    assert np.array_equal(mine.valid, bars.valid) and np.array_equal(mine.tradable, bars.fillable)
    for name in ("open", "high", "low", "close"):
        assert np.array_equal(getattr(mine, name), getattr(bars, name), equal_nan=True)
    allowed = daily_qualification(reference, ordinary_reference=True)["base_eligible"].to_numpy(dtype=bool)
    assert np.array_equal(market.eligible(reference), allowed)
    masked, _ = terrain.prepared_valid(reference)
    assert np.array_equal(market.eligible(masked), daily_qualification(masked, ordinary_reference=True)["base_eligible"].to_numpy(dtype=bool))


def test_the_kit_imports_no_study() -> None:
    for path in KIT.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            named = node.module if isinstance(node, ast.ImportFrom) else None
            names = [named] if named else [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
            ours = {name for name in names if name.startswith("research_core")}
            assert all(any(name == base or name.startswith(base + ".") for base in BASE) for name in ours), f"{path.name}: {ours}"
