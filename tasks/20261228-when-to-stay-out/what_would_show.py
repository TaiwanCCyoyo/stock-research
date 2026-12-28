"""Could this history show that a market-wide "do not buy now" rule helps? Invented prices only.

Nothing here reads market data. The only real figures are totals that tasks/20261228-core-stop-net-return already
published: trades per year, what one year of holding returned, what 0050 returned over the same days.

A market-wide rule gives every stock the same answer on the same day, so it splits the months, not the stocks. The
worlds below have slow on/off months (from what strong stocks shared over the past six months) that say nothing about
the future. A true gap between "on" and "off" trades is then put in by hand. All trades together keep trailing 0050 by
the published 10.1 points; a second round asks the same for an invented way of buying that ties 0050.

Printed for three shares of trades bought:

* luck: the middle 90% of the on-minus-off gap when the rule is worth nothing
* how often "bought trades beat 0050, also without their best year and without their ten best trades" comes true
* the smallest true gap, in steps of 5 points, for which that happens in at least 80% of the worlds

A scale for planning, not tested power: real strong stocks crowd into fewer themes and years than these do.

Run: ``uv run python tasks/20261228-when-to-stay-out/what_would_show.py`` (a few seconds)
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

# complete trades per year, 2011 to 2025: tasks/20261228-core-stop-net-return/results/known.json
PER_YEAR = (85, 36, 310, 389, 120, 210, 337, 206, 212, 656, 1159, 193, 607, 754, 155)
HOLD, FUND, KNOWN = 1.077, 1.178, -0.1007  # published averages: what 1 becomes, and hold minus 0050
MONTHS, PAST, HORIZON = 12, 6, 12
THEMES = 30
MARKET_VOL, STRONG_VOL = 0.18, 0.15  # yearly: 0050, and what strong stocks share beyond it
SCENARIOS = {"calm": (0.50, 0.25), "wild": (0.65, 0.35)}  # yearly: one stock on its own, its theme
SHARES = (0.3, 0.5, 0.7)
GAPS = tuple(round(0.05 * step, 2) for step in range(13))
WORLDS, SEED = 600, 20261228

Floats = NDArray[np.float64]
Bools = NDArray[np.bool_]
Ints = NDArray[np.int64]


def walk(rng: np.random.Generator, vol: float, shape: tuple[int, ...]) -> Floats:
    """Cumulative monthly log price whose price has no expected change."""
    return np.cumsum(vol / np.sqrt(12) * rng.standard_normal(shape) - vol**2 / 24, axis=-1)


def world(rng: np.random.Generator, own: float, theme: float) -> tuple[Floats, Ints, Floats]:
    """Every trade's return minus 0050's (average 0), its year, and what strong stocks shared over the six months before it."""
    months = PAST + len(PER_YEAR) * MONTHS + HORIZON + 1
    market, strong, themes = walk(rng, MARKET_VOL, (months,)), walk(rng, STRONG_VOL, (months,)), walk(rng, theme, (THEMES, months))
    year = np.repeat(np.arange(len(PER_YEAR)), PER_YEAR)
    start = PAST + year * MONTHS + rng.integers(0, MONTHS, len(year))
    end, kind = start + HORIZON, rng.integers(0, THEMES, len(year))
    alone = own * rng.standard_normal(len(year)) - own**2 / 2
    moved = market[end] - market[start]
    hold = HOLD * np.exp(moved + strong[end] - strong[start] + themes[kind, end] - themes[kind, start] + alone)
    excess = hold - FUND * np.exp(moved)
    return excess - excess.mean(), year, strong[start] - strong[start - PAST]


def passes(excess: Floats, year: Ints) -> bool:
    """Beats 0050 on average, also without the year that adds the most and without the ten best trades."""
    best = np.bincount(year, weights=excess, minlength=len(PER_YEAR)).argmax()
    rest = excess[year != best]
    return bool(excess.mean() > 0 and np.sort(excess)[:-10].mean() > 0 and len(rest) and rest.mean() > 0)


def main() -> None:
    for behind in (KNOWN, 0.0):
        print(f"\nall trades together against 0050: {100 * behind:+.0f} points")
        for name, (own, theme) in SCENARIOS.items():
            rng = np.random.default_rng(SEED)
            worlds = [world(rng, own, theme) for _ in range(WORLDS)]
            for share in SHARES:
                luck, won = [], np.zeros(len(GAPS))
                for excess, year, past in worlds:
                    bought: Bools = past >= np.quantile(past, 1 - share)
                    luck.append(excess[bought].mean() - excess[~bought].mean())
                    for place, gap in enumerate(GAPS):  # bought trades gain, the others lose, the total stays put
                        won[place] += passes((excess + behind + gap * (1 - bought.mean()))[bought], year[bought])
                low, high = 100 * np.quantile(luck, (0.05, 0.95))
                odds = dict(zip(GAPS, won / WORLDS, strict=True))
                seen = next((f"{100 * gap:.0f}" for gap, rate in odds.items() if rate >= 0.8), "more")
                tie = -100 * behind / (1 - share)
                print(f"  {name}, buys {share:.0%}: luck {low:+.0f} to {high:+.0f}, ties 0050 at {tie:.0f}, seen at {seen}", end="; ")
                print("looks like a win, by true gap:", end=" ")
                print(", ".join(f"{100 * gap:.0f}: {odds[gap]:.0%}" for gap in (0.0, 0.1, 0.15, 0.2, 0.3, 0.4)))

    print("\nmoney waits in cash and 0050 keeps its published average meanwhile: points against holding 0050 throughout")
    for share in SHARES:
        costs = (share * (100 * KNOWN + (1 - share) * gap) - (1 - share) * 100 * (FUND - 1) for gap in (0, 15, 30))
        print(f"  buys {share:.0%}: " + ", ".join(f"true gap {gap}: {cost:+.0f}" for gap, cost in zip((0, 15, 30), costs, strict=True)))


if __name__ == "__main__":
    main()
