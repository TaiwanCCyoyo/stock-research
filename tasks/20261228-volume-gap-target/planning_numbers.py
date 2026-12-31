"""Invented prices and invented outcomes only: is the count likely to be enough, and does the registered range hold what it should?

1. 1,900 invented stocks that share a market, run through the real program: how many events, how the thirds overlap, and the
   smallest visible difference at that size, at half and at three quarters of it.
2. The range of V6 on outcomes drawn at random for exactly those events. A stock, a month and a year push one group alone, as
   strongly as the count assumes and then harder. The true difference is zero: how often is zero outside the range? Then with a
   true difference of the smallest visible size: how often does the range stay above zero?

No market data is read. Invented stocks are never halted, split or delisted, so real counts lose more.

Run: uv run python -m tasks.20261228-volume-gap-target.planning_numbers   (about a minute, 4 processes)
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from typing import cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.studies.volume_gap import counts, rules
from research_core.studies.volume_gap import gap as gaps

SEED = 20261231
STOCKS, PARTS, TRIES = 1900, 20, 1000
DAYS = pd.bdate_range("2010-01-04", periods=4110)
MARKET, OWN = 0.010, 0.022  # daily volatility: the shared part and the stock's own
LEVEL = 0.45  # share that reaches the zone first
HARDER = {"code": 0.10, "month": 0.05, "year": 0.02}

Floats = NDArray[np.float64]


def market_moves() -> Floats:
    """One invented market with calm and rough spells, the same for every stock."""
    rng = np.random.default_rng([SEED, 0])
    mood = np.zeros(len(DAYS))
    for day in range(1, len(DAYS)):
        mood[day] = 0.98 * mood[day - 1] + rng.normal(0, 0.1)
    return MARKET * np.exp(mood - mood.var() / 2) * rng.standard_normal(len(DAYS))


def invented(rng: np.random.Generator, market: Floats) -> pd.DataFrame:
    move = np.clip(rng.uniform(0.6, 1.4) * market + OWN * rng.uniform(0.6, 1.5) * rng.standard_t(5, len(DAYS)) / np.sqrt(5 / 3), -0.1, 0.1)
    close = 50 * np.exp(np.cumsum(move - move.var() / 2))
    before = np.concatenate([[50.0], close[:-1]])
    wick = np.abs(rng.standard_normal((2, len(DAYS)))) * 0.01
    high, low = np.maximum(close, before) * np.exp(wick[0]), np.minimum(close, before) * np.exp(-wick[1])
    lots = 1e5 * np.exp(rng.normal(0, 0.4, len(DAYS)) + 15 * np.abs(move))
    prices = {"Open": before, "High": high, "Low": low, "Close": close, "RawClose": close, "VolumeLots": lots}
    return pd.DataFrame(prices, index=DAYS).assign(Quality=True, quality_reason=None)


def part(number: int) -> tuple[pd.DataFrame, dict[str, int]]:
    rng, market = np.random.default_rng([SEED, 1, number]), market_moves()
    found = []
    for stock in range(STOCKS // PARTS):
        frame = invented(rng, market)
        found.append(rules.scan(f"{number:02d}{stock:03d}", rules.stock(frame, pd.Series(1.0, index=DAYS)), rules.WINDOW, len(DAYS) - 1 - rules.HORIZON))
    days = pd.DataFrame([one.days for one in found]).sum()
    return pd.concat([one.events for one in found], ignore_index=True), {str(name): int(n) for name, n in days.items()}


def outcomes(rng: np.random.Generator, rows: pd.DataFrame, shared: dict[str, float], true_gap: float) -> Floats:
    """0 or 1 per row; each stock, month and year moves the chance of one group alone by the share `shared` of the variance."""
    group = rows["group"].to_numpy()
    chance = LEVEL + true_gap / 100 * (group == gaps.EMPTIEST) - true_gap / 200
    for name, share in shared.items():
        piece = rows.groupby(["group", name]).ngroup().to_numpy()
        chance = chance + np.sqrt(share * gaps.VARIANCE) * rng.standard_normal(piece.max() + 1)[piece]
    return (rng.random(len(rows)) < np.clip(chance, 0, 1)).astype(np.float64)


def tried(rows: pd.DataFrame, shared: dict[str, float], true_gap: float) -> tuple[float, float, float]:
    """Share of tries with the range above zero, below zero, and the average half width."""
    rng = np.random.default_rng([SEED, 2, round(10 * true_gap)])
    found = [gaps.adjusted_gap(rows, outcomes(rng, rows, shared, true_gap)) for _ in range(TRIES)]
    return tuple(float(np.mean(values)) for values in ([g.low > 0 for g in found], [g.high < 0 for g in found], [g.high - g.gap for g in found]))  # type: ignore[return-value]


def main() -> None:
    with ProcessPoolExecutor(4) as pool:
        parts = list(pool.map(part, range(PARTS)))
    events = counts.with_dates(pd.concat([events for events, _ in parts], ignore_index=True), DAYS)
    days = {name: sum(days[name] for _, days in parts) for name in parts[0][1]}
    told = counts.describe(events, days)
    print(f"{STOCKS} invented stocks: {told['breakdowns']} breakdowns {told['states']}")
    for name in counts.SIDES:
        print(f"  {name}: {told['groups'][name]}")
    print(f"  ten busiest months hold {told['share_in_ten_busiest_months']['share']:.0%}")
    judged = counts.judge(events, days)
    print(f"  compared {judged['compared']}, left out {judged['left_out']}, problems {judged['problems']}")
    usable = counts.with_thirds(events)
    rows = counts.common_support(cast(pd.DataFrame, usable.loc[usable["group"].isin([0, 2])])).rows
    for keep in (0.5, 0.75, 1.0):
        fewer = rows.sample(frac=keep, random_state=SEED)
        seen = gaps.smallest_visible(fewer)
        assert seen is not None
        print(f"  {keep:.0%} of the events: " + ", ".join(f"{name} {value:.2f}" for name, value in seen.items()))
    whole = gaps.smallest_visible(rows)
    assert whole is not None
    size = whole["smallest_visible"]
    for label, shared in (("as assumed", dict(gaps.SHARED)), ("harder", HARDER)):
        above, below, half = tried(rows, shared, 0.0)
        power, _, _ = tried(rows, shared, size)
        print(f"range, {label}: no difference -> above zero {above:.1%}, below {below:.1%}, half width {half:.1f}; {size:.1f} points -> found {power:.0%}")


if __name__ == "__main__":
    main()
