"""How big a difference could a "2B, then wait for the 20-day average" study see? Synthetic numbers only.

Nothing here reads prices. Trades are drawn from made-up payoff shapes: a losing trade costs one unit of
risk (1R), a winning trade returns a right-skewed multiple of it. Both sides share the same shape; the event
side is then shifted. The script prints the smallest shift that a two-sided test at 0.025 finds 80% of the
time, with five controls per event, and checks the formula by simulation.

Run: ``uv run python tasks/20261228-lei-source-reread/detectable_difference.py``
"""

from __future__ import annotations

from statistics import NormalDist

import numpy as np

ALPHA = 0.025
POWER = 0.80
CONTROLS = 5
INFLATION = (1, 2, 4)  # variance inflation from the same stocks and years repeating
EVENTS = (190, 300, 1000, 3000)
SHAPES = {
    # name: (share of trades that lose 1R, mean winning multiple, spread of the log multiple)
    "win 40%, average win 2R": (0.60, 2.0, 0.6),
    "win 27%, average win 4R": (0.73, 4.0, 0.8),
}
SEED = 20261228
DRAWS = 1_000_000
REPEATS = 2_000


def draw(rng: np.random.Generator, shape: tuple[float, float, float], size: int | tuple[int, int]) -> np.ndarray:
    lose, mean_win, spread = shape
    wins = rng.lognormal(np.log(mean_win) - spread**2 / 2, spread, size)
    return np.where(rng.random(size) < lose, -1.0, wins)


def smallest_difference(sd: float, events: int, inflation: int) -> float:
    z = NormalDist().inv_cdf(1 - ALPHA / 2) + NormalDist().inv_cdf(POWER)
    return z * sd * np.sqrt((1 + 1 / CONTROLS) * inflation / events)


def simulated_power(rng: np.random.Generator, shape: tuple[float, float, float], events: int, shift: float) -> float:
    critical = NormalDist().inv_cdf(1 - ALPHA / 2)
    found = 0
    for _ in range(REPEATS):
        gap = draw(rng, shape, events) + shift - draw(rng, shape, (events, CONTROLS)).mean(axis=1)
        found += abs(gap.mean()) > critical * gap.std(ddof=1) / np.sqrt(events)
    return found / REPEATS


def main() -> None:
    rng = np.random.default_rng(SEED)
    for name, shape in SHAPES.items():
        sample = draw(rng, shape, DRAWS)
        sd = float(sample.std())
        print(f"{name}: mean {sample.mean():+.2f}R, sd {sd:.2f}R")
        for events in EVENTS:
            sizes = [smallest_difference(sd, events, inflation) for inflation in INFLATION]
            false_alarm = simulated_power(rng, shape, events, 0.0)
            power = simulated_power(rng, shape, events, sizes[0])
            row = " / ".join(f"{size:.2f}R" for size in sizes)
            print(f"  {events:>5} events: {row}   simulated power {power:.0%}, false alarms {false_alarm:.1%}")


if __name__ == "__main__":
    main()
