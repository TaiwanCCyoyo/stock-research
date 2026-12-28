"""How large a gain could "institutions kept buying" show on the stored bull-alignment trades? Invented numbers only.

Nothing here reads market data. The trades are those of tasks/20261221-ma-bull-terrain: about 18 sessions held, with the
published number of events per year. The condition can be known from mid-2012 (TWSE) and early 2015 (TPEx), so only a part
of them counts. How many meet the condition is NOT known; four sizes are tried.

A trade's gap is its return minus the 0050 fund's over the same sessions, in points. Everything a month's trades share is
drawn once for all of them: ordinary stocks against the fund, the stocks institutions like against other stocks, and
themes. Trades that meet the condition crowd into a few themes each month. More trades do not remove any of that. The
true average is then set by hand, and the draft's three readings are applied: 99% range from calendar years as the only
independent pieces, at least 1 point ahead of the fund, and ahead of the other trades of the same month.

The harsher world lets every shared part also lag or lead for years in a row.

A scale for planning, not tested power. Standard library only; under a minute.
Run: ``python tasks/20261228-institutional-flow-condition/what_would_show.py``
"""

from __future__ import annotations

import random
import statistics
from math import sqrt

# published events per year, 2012 to 2026, times a guess of the share whose condition can be known at all
EVENTS = (4185, 5103, 4832, 3987, 4435, 5453, 4086, 5519, 5813, 6168, 4664, 6834, 6060, 5111, 1730)
KNOWN = (0.2, 0.55, 0.55, 0.85) + (0.95,) * 11
SIZES = (1_000, 3_000, 6_000, 12_000)  # trades that meet the condition
SPAN = 18 / 250  # share of a year a trade is held
T_99 = 2.977  # Student t, 14 degrees of freedom, two-sided 99%
USEFUL = 1.0
THEMES = 20
STOCK = 45.0  # yearly volatility of one stock on its own, points
SHARED = {"smaller": (8.0, 5.0, 15.0), "larger": (12.0, 8.0, 25.0)}  # all stocks, institutions' stocks, one theme
LONG_SWING = 0.5  # harsher world: yearly drift, as a share of the yearly volatility, that carries over by 0.6
EDGES = (-1.0, -0.5, 0.0, 0.5, 1.0, 2.0, 3.0)  # true average gap to the fund
OTHERS = -1.0  # the other trades of the month against the fund; the published average of the larger stocks is about -1.1
WORLDS, SEED = 400, 20261228


def shared_path(rng: random.Random, volatility: float, harsh: bool) -> list[float]:
    """What one shared part adds to an average trade started in each month."""
    path, drift = [], rng.gauss(0, 1)
    for _ in EVENTS:
        slow = LONG_SWING * volatility * SPAN * drift if harsh else 0.0
        path += [slow + rng.gauss(0, volatility * sqrt(SPAN)) for _ in range(12)]
        drift = 0.6 * drift + 0.8 * rng.gauss(0, 1)
    return path


def split(rng: random.Random, total: float, weights: list[float]) -> list[float]:
    whole = sum(weights)
    return [total * w / whole for w in weights]


def world(rng: random.Random, size: int, shared: tuple[float, float, float], harsh: bool) -> tuple[float, float, float]:
    """Average gap by luck alone, its error from the years, and the same-month gap to the other trades."""
    everyone, liked, theme = shared
    base, style = shared_path(rng, everyone, harsh), shared_path(rng, liked, harsh)
    themes = [shared_path(rng, theme, harsh) for _ in range(THEMES)]
    known = [n * k for n, k in zip(EVENTS, KNOWN, strict=True)]
    busy = [rng.gammavariate(0.8, 1) * known[m // 12] / 12 for m in range(len(EVENTS) * 12)]
    ours = split(rng, size, busy)
    years, counts, against, weight = [0.0] * len(EVENTS), [0.0] * len(EVENTS), 0.0, 0.0
    for month, count in enumerate(ours):
        n = round(count)
        if n == 0:
            continue
        crowded = split(rng, 1.0, [rng.gammavariate(0.5, 1) for _ in range(THEMES)])
        mean = base[month] + style[month] + sum(w * t[month] for w, t in zip(crowded, themes, strict=True))
        mean += rng.gauss(0, STOCK * sqrt(SPAN) / sqrt(n))
        other = base[month] + statistics.fmean(t[month] for t in themes)
        years[month // 12] += n * mean
        counts[month // 12] += n
        against += n * (mean - other)
        weight += n
    average = sum(years) / weight
    pieces = [y - c * average for y, c in zip(years, counts, strict=True)]
    k = len(EVENTS)
    return average, sqrt(k / (k - 1) * sum(p * p for p in pieces)) / weight, against / weight


def main() -> None:
    print(f"about {sum(n * k for n, k in zip(EVENTS, KNOWN, strict=True)):,.0f} trades could have the condition known, if the guess holds")
    for harsh in (False, True):
        for label, shared in SHARED.items():
            for size in SIZES:
                rng = random.Random(SEED)
                found = [world(rng, size, shared, harsh) for _ in range(WORLDS)]
                covered = statistics.fmean(abs(a) <= T_99 * e for a, e, _ in found)
                seen = sorted(T_99 * e - a for a, e, _ in found)[int(0.8 * WORLDS)]
                month = sorted(abs(m) for *_, m in found)[int(0.95 * WORLDS)]
                name = f"{'harsher, ' if harsh else ''}{label} shared swings, {size:,} trades"
                print(f"{name}: edge seen 80% of the time {seen:.1f}; range holds truth {covered:.0%}; same-month luck {month:.1f}")
                for edge in EDGES:
                    ahead = statistics.fmean(a + edge >= USEFUL and a + edge > T_99 * e and m + edge - OTHERS > 0 for a, e, m in found)
                    short = statistics.fmean(a + edge + T_99 * e < USEFUL for a, e, _ in found)
                    print(f"    true gap {edge:+.1f}: worth confirming {ahead:.0%}, short of 1 point {short:.0%}, cannot tell {1 - ahead - short:.0%}")


if __name__ == "__main__":
    main()
