"""How small a "stop minus hold" gap could the CORE stop study see? Invented prices only.

Nothing here reads market data. Every price path is made up and has no built-in edge: whatever a stop
does, its expected gap against holding is about zero. Paths share one market series, may share one of a few
themes, and add their own noise. Each world has 15 years of 350 events (about the 5,282 cooled CORE events
with a known one-year outcome that an earlier study published). The spread of the average gap across many
worlds says how large a true gap must be to be found 80% of the time at the first Holm step for three tests.

Two uses of the money after a stop are compared: idle cash, and the market until the common settlement day.

Run: ``uv run python tasks/20261228-core-stop-net-return/detectable_difference.py``
"""

from __future__ import annotations

from statistics import NormalDist

import numpy as np
from numpy.typing import NDArray

YEARS, PER_YEAR, SESSIONS = 15, 350, 250
HORIZON = 252  # closes 1..252 are watched; everything still held is sold on day 253
HISTORY = 59  # closes before day 0 that the 60-day average needs
WORLDS = 60
MARKET_VOL = 0.18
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


def prices(log_returns: Floats, yearly_variance: float) -> Floats:
    """Cumulative prices from 1.0 whose expected change is about zero."""
    paths = np.exp(np.cumsum(log_returns - yearly_variance / 2 / SESSIONS, axis=1))
    return np.concatenate((np.ones((len(paths), 1)), paths), axis=1)


def world(rng: np.random.Generator, own: float, beta: float, theme: float) -> dict[str, tuple[float, float, float]]:
    """For each stop and use of the money: average gap, spread of single gaps, share of events the stop sold early."""
    n, days = YEARS * PER_YEAR, YEARS * SESSIONS + HORIZON + 1
    daily = 1 / np.sqrt(SESSIONS)
    market = MARKET_VOL * daily * rng.standard_t(5, days) * np.sqrt(3 / 5)
    themes = theme * daily * rng.standard_normal((THEMES, days))
    start = np.repeat(np.arange(YEARS), PER_YEAR) * SESSIONS + rng.integers(0, SESSIONS, n)
    window = start[:, None] + np.arange(HORIZON + 1)
    shared = beta * market[window] + themes[rng.integers(0, THEMES, n)[:, None], window]
    stock = prices(shared + own * daily * rng.standard_normal(window.shape), (beta * MARKET_VOL) ** 2 + theme**2 + own**2)
    fund = prices(market[window], MARKET_VOL**2)

    rising = np.exp(np.linspace(-0.5, 0, HISTORY + 1))[:-1]  # a stock that has already run up
    total = np.cumsum(np.concatenate((np.zeros((n, 1)), np.tile(rising, (n, 1)), stock), axis=1), axis=1)
    average60 = (total[:, 60:] - total[:, :-60]) / 60
    signals = {"S02": stock <= 0.9, "S05": stock < average60, "S11": stock <= 0.8 * np.maximum.accumulate(stock, axis=1)}

    row, last, entry = np.arange(n), HORIZON + 1, stock[:, 1]
    hold = kept(STOCK_TAX) * stock[:, last] / entry
    found: dict[str, tuple[float, float, float]] = {}
    for name, signal in signals.items():
        watched = signal[:, 1:last]
        leave = np.where(watched.any(axis=1), watched.argmax(axis=1) + 2, last)  # sold one day after the signal
        early = leave < last
        cash = kept(STOCK_TAX) * stock[row, leave] / entry
        moved = np.where(early, cash * kept(FUND_TAX) * fund[row, last] / fund[row, leave], cash)
        for use, money in (("cash", cash), ("fund", moved)):
            gap = money - hold
            found[f"{name} {use}"] = (float(gap.mean()), float(gap.std()), float(early.mean()))
    return found


def main() -> None:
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
                f"  {name}: smallest gap {100 * z * error:4.1f} points, average {100 * means.mean():+.1f}, "
                f"single-event spread {100 * spreads.mean():.0f}, variance inflation {inflation:.0f}, sold early {early.mean():.0%}"
            )


if __name__ == "__main__":
    main()
