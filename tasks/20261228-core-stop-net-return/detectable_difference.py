"""Rough scale of the "stop minus hold" gap the CORE stop study could see. Invented prices only.

Nothing here reads market data. Every invented price is a martingale: its daily shocks are normal or a mix of
two normals, so the expected change can be removed exactly. A stop that leaves the money in cash therefore has
no expected gain or loss against holding. Moving the money to the market fund costs one more round trip, so
that version is expected to lose a little even though no stop has any skill.

Paths share one market series, may share one of a few themes, and add their own noise. Each world has 15 years
of 350 events, the order of magnitude of the 5,282 cooled CORE events an earlier study published. The spread of
the average gap over 60 worlds is turned into a planning number: the true gap a normal approximation would find
80% of the time at the first Holm step for three tests. It is a scale for planning. It is not the tested power
of any interval or test, and says nothing about how often a resampling method raises a false alarm.

``--interval`` answers that last question for the one interval the direction draft allows: draw whole years again,
95% of the draws. It prints how often such an interval holds the true average of the same invented worlds.

Run: ``uv run python tasks/20261228-core-stop-net-return/detectable_difference.py [--interval]``
"""

from __future__ import annotations

import argparse
from statistics import NormalDist

import numpy as np
from numpy.typing import NDArray

YEARS, PER_YEAR, SESSIONS = 15, 350, 250
HORIZON = 252  # closes 1..252 are watched; everything still held is sold on day 253
HISTORY = 59  # closes before day 0 that the 60-day average needs
WORLDS = 60
MARKET_VOL = 0.18
CALM_SHARE, CALM, ROUGH = 0.9, 0.75, float(np.sqrt((1 - 0.9 * 0.75**2) / 0.1))  # daily market volatility multiples
THEMES = 6
FEE, SLIPPAGE, STOCK_TAX, FUND_TAX = 0.001425, 0.001, 0.003, 0.001
TESTS, ALPHA, POWER = 3, 0.05, 0.80
SEED = 20261228
SCENARIOS = {
    # name: (own yearly volatility, sensitivity to the market, theme volatility)
    "own 50%, no theme": (0.50, 1.2, 0.00),
    "own 50%, theme 25%": (0.50, 1.2, 0.25),
    "own 70%, no theme": (0.70, 1.3, 0.00),
    "own 70%, theme 30%": (0.70, 1.3, 0.30),
}

Floats = NDArray[np.float64]


def kept(tax: float) -> float:
    """Share of the money left after buying and selling once at unchanged prices."""
    return (1 - SLIPPAGE) * (1 - FEE - tax) / ((1 + SLIPPAGE) * (1 + FEE))


def log_growth(exposure: float) -> float:
    """Exact daily log expected growth of ``exp(exposure * market shock)``, to be taken out of the path."""
    variance = (exposure * MARKET_VOL) ** 2 / SESSIONS
    return float(np.log(CALM_SHARE * np.exp(CALM**2 * variance / 2) + (1 - CALM_SHARE) * np.exp(ROUGH**2 * variance / 2)))


def prices(log_returns: Floats, daily_growth: float) -> Floats:
    """Cumulative prices from 1.0 with no expected change."""
    paths = np.exp(np.cumsum(log_returns - daily_growth, axis=1))
    return np.concatenate((np.ones((len(paths), 1)), paths), axis=1)


def trades(rng: np.random.Generator, own: float, beta: float, theme: float) -> tuple[NDArray[np.int64], Floats, dict[str, tuple[Floats, NDArray[np.bool_]]]]:
    """One invented world: the start session of every event, its money after holding, and per stop its gap to that and whether it sold early."""
    n, days = YEARS * PER_YEAR, YEARS * SESSIONS + HORIZON + 1
    daily = 1 / np.sqrt(SESSIONS)
    market = MARKET_VOL * daily * rng.standard_normal(days) * np.where(rng.random(days) < CALM_SHARE, CALM, ROUGH)
    themes = theme * daily * rng.standard_normal((THEMES, days))
    start = np.repeat(np.arange(YEARS), PER_YEAR) * SESSIONS + rng.integers(0, SESSIONS, n)
    window = start[:, None] + np.arange(HORIZON + 1)
    shared = beta * market[window] + themes[rng.integers(0, THEMES, n)[:, None], window]
    stock = prices(shared + own * daily * rng.standard_normal(window.shape), log_growth(beta) + (theme**2 + own**2) / 2 / SESSIONS)
    fund = prices(market[window], log_growth(1.0))

    rising = np.exp(np.linspace(-0.5, 0, HISTORY + 1))[:-1]  # a stock that has already run up
    total = np.cumsum(np.concatenate((np.zeros((n, 1)), np.tile(rising, (n, 1)), stock), axis=1), axis=1)
    average60 = (total[:, 60:] - total[:, :-60]) / 60
    signals = {"S02": stock <= 0.9, "S05": stock < average60, "S11": stock <= 0.8 * np.maximum.accumulate(stock, axis=1)}

    row, last, entry = np.arange(n), HORIZON + 1, stock[:, 1]
    hold = kept(STOCK_TAX) * stock[:, last] / entry
    found: dict[str, tuple[Floats, NDArray[np.bool_]]] = {}
    for name, signal in signals.items():
        watched = signal[:, 1:last]
        leave = np.where(watched.any(axis=1), watched.argmax(axis=1) + 2, last)  # sold one day after the signal
        early = leave < last
        cash = kept(STOCK_TAX) * stock[row, leave] / entry
        moved = np.where(early, cash * kept(FUND_TAX) * fund[row, last] / fund[row, leave], cash)
        for use, money in (("cash", cash), ("fund", moved)):
            found[f"{name} {use}"] = (money - hold, early)
    return start, hold, found


def world(rng: np.random.Generator, own: float, beta: float, theme: float) -> dict[str, tuple[float, float, float]]:
    """For each stop and use of the money: average gap, spread of single gaps, share of events the stop sold early."""
    _, _, found = trades(rng, own, beta, theme)
    return {name: (float(gap.mean()), float(gap.std()), float(early.mean())) for name, (gap, early) in found.items()}


def interval_coverage(worlds: int = 300, rounds: int = 1000) -> None:
    """How often "draw whole years again" holds the true average, which is known here: no price is expected to change."""
    for label, (own, beta, theme) in SCENARIOS.items():
        rng = np.random.default_rng(SEED)
        held: dict[str, int] = {}
        for _ in range(worlds):
            start, hold, found = trades(rng, own, beta, theme)
            columns = {"hold": hold - kept(STOCK_TAX), **{name: gap for name, (gap, _) in found.items() if name.endswith("cash")}}  # true average 0
            years, drawn = start // SESSIONS, rng.integers(0, YEARS, (rounds, YEARS))
            size = np.bincount(years, minlength=YEARS)[drawn].sum(axis=1)
            for name, values in columns.items():
                low, high = np.quantile(np.bincount(years, weights=values, minlength=YEARS)[drawn].sum(axis=1) / size, (0.025, 0.975))
                held[name] = held.get(name, 0) + int(low <= 0 <= high)
        print(f"{label}: " + ", ".join(f"{name} {count / worlds:.0%}" for name, count in held.items()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--interval", action="store_true", help="coverage of the whole-year resampling interval instead of the planning gaps")
    if parser.parse_args().interval:
        interval_coverage()
        return
    normal = NormalDist()
    z = normal.inv_cdf(1 - ALPHA / TESTS / 2) + normal.inv_cdf(POWER)
    rng = np.random.default_rng(SEED)
    for label, (own, beta, theme) in SCENARIOS.items():
        worlds = [world(rng, own, beta, theme) for _ in range(WORLDS)]
        print(label)
        for name in worlds[0]:
            means, spreads, early = np.array([w[name] for w in worlds]).T
            error = means.std(ddof=1)
            inflation = (error / (spreads.mean() / np.sqrt(YEARS * PER_YEAR))) ** 2
            print(
                f"  {name}: planning gap {100 * z * error:4.1f} points, average {100 * means.mean():+.1f}, "
                f"single-event spread {100 * spreads.mean():.0f}, variance inflation {inflation:.0f}, sold early {early.mean():.0%}"
            )


if __name__ == "__main__":
    main()
