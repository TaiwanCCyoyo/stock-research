"""Invented prices only: what the volume-gap comparison looks like when gaps mean nothing.

1. NVDA, illustration only: from volatility up to the close of 2026-11-10, how often would a price
   without direction close at or below 145 and 120 within 8, 24 and 120 days? The 8 and 24 were chosen
   after seeing what happened, and the post came before that close, so this is no hit rate.
2. Memoryless invented stocks: after a close below a heavy volume zone, does an emptier stretch down to
   the next heavy zone make reaching it first more likely? The true answer is no. Same rules as the
   draft: only the adjacent zone counts, every complete event stays in the denominator, and distance in
   daily moves, the past year's gain and the year are adjusted for; thirds are cut on earlier years.

Run: uv run python tasks/20261228-volume-gap-target/synthetic_check.py  (about a minute, 4 processes)
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research_core.volume_by_price_v1 import build_profile  # noqa: E402

Floats = NDArray[np.float64]

SEED = 20261228
WINDOW, BANDS, HORIZON, COOLDOWN = 750, 40, 250, 120
DENSE, EMPTY, ZONE_SHARE, NEAREST = 1.2, 0.5, 0.15, 2.0  # NEAREST: target at least this many daily moves away
STOCKS, DAYS, PARTS, FAST = 100, 3500, 4, 60

# NVDA closes 2026-09-28 .. 2026-11-10, split-adjusted, not dividend-adjusted (source in lei-nvda.md)
NVDA = [
    228.86, 227.21, 228.38, 230.86, 233.95, 238.90, 239.24, 237.47, 230.48, 229.28, 226.32, 228.52, 221.30, 217.23, 214.13, 217.09,
    216.47, 221.97, 212.21, 210.96, 216.00, 217.94, 215.38, 213.66, 204.64, 202.06, 206.69, 200.13, 181.60, 186.64, 178.67, 168.89,
]  # fmt: skip


def nvda_touch(rng: np.random.Generator) -> None:
    returns = np.diff(np.log(NVDA))
    for label, sample in (("all 31 days", returns), ("last 10 days", returns[-10:])):
        centred = sample - sample.mean()
        paths = np.exp(np.cumsum(rng.choice(centred, size=(100_000, 120)), axis=1)) * NVDA[-1]
        low = np.minimum.accumulate(paths, axis=1)
        print(
            f"NVDA {label}: daily vol {centred.std():.1%}; close <=145 within 8 days {np.mean(low[:, 7] <= 145):.0%}, "
            f"within 120 days {np.mean(low[:, -1] <= 145):.0%}; close <=120 within 24 days {np.mean(low[:, 23] <= 120):.1%}, "
            f"within 120 days {np.mean(low[:, -1] <= 120):.0%}"
        )


def make_stock(rng: np.random.Generator, clustered: bool) -> tuple[Floats, Floats, Floats, Floats]:
    noise = rng.standard_normal(DAYS)
    vol = np.full(DAYS, 0.025)
    if clustered:
        noise = rng.standard_t(5, DAYS) / np.sqrt(5 / 3)
        for day in range(1, DAYS):
            vol[day] = np.sqrt(0.025**2 * 0.03 + 0.90 * vol[day - 1] ** 2 + 0.07 * (vol[day - 1] * noise[day - 1]) ** 2)
    move = np.clip(noise * vol, -0.1, 0.1)
    close = 100 * np.exp(np.cumsum(move - 0.5 * vol**2))
    previous = np.concatenate([[100.0], close[:-1]])
    wick = np.abs(rng.standard_normal((2, DAYS))) * vol * 0.4
    high = np.maximum(close, previous) * np.exp(wick[0])
    low = np.minimum(close, previous) * np.exp(-wick[1])
    volume = np.exp(rng.standard_normal(DAYS) * 0.4 + 15 * np.abs(move))
    return high, low, close, volume


def zones(volume: Floats) -> list[tuple[int, int]]:
    """Runs of dense bands (one weaker band may sit inside) holding enough of the window's volume."""
    dense = volume >= DENSE * volume.mean()
    inside = dense.copy()
    inside[1:-1] |= dense[:-2] & dense[2:]
    edges = np.flatnonzero(np.diff(np.concatenate([[0], inside.astype(int), [0]])))
    runs = [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2], strict=True)]
    return [run for run in runs if volume[run[0] : run[1]].sum() >= ZONE_SHARE * volume.sum()]


def adjacent(found: list[tuple[int, int]], edges: Floats, before: float, today: float) -> tuple[tuple[int, int], tuple[int, int] | None] | None:
    """The zone just lost and the very next one down, or None when nothing was lost.

    The second item is None when there is no zone below, or when today's close is already in or through
    it: a lower zone is never taken instead, because the stretch down to it would not be empty.
    """
    lost = [i for i, run in enumerate(found) if today < edges[run[0]] <= before]
    if not lost:
        return None
    upper = lost[0]  # the lowest zone lost today
    if upper == 0 or edges[found[upper - 1][1]] >= today:
        return found[upper], None
    return found[upper], found[upper - 1]


def check_adjacent() -> None:
    """Three zones at 0-10, 20-30 and 50-60: a fall into or through the middle one must not pick the lowest."""
    edges: Floats = np.arange(0.0, 70.0, 10.0, dtype=np.float64)
    found = [(0, 1), (2, 3), (5, 6)]
    assert adjacent(found, edges, 55, 45) == ((5, 6), (2, 3))
    assert adjacent(found, edges, 55, 25) == ((5, 6), None)
    assert adjacent(found, edges, 55, 15) == ((2, 3), (0, 1))  # both lost: judged from the lower one, 10-20 in between
    assert adjacent(found, edges, 45, 44) is None


def outcome(close: Floats, day: int, target: float) -> tuple[float, float, float]:
    """(reaches `target` first, rises by the same amount first, reaches it within FAST days); (0, 0, _) is neither."""
    path = close[day + 1 : day + 1 + HORIZON]
    down, up = np.flatnonzero(path <= target), np.flatnonzero(path >= 2 * close[day] - target)
    first_down, first_up = (down[0] if len(down) else HORIZON), (up[0] if len(up) else HORIZON)
    return float(first_down < first_up), float(first_up < first_down), float(first_down < FAST)


Row = tuple[float, ...]


def scan(job: tuple[bool, int]) -> tuple[int, int, list[Row]]:
    """Breakdowns, those without a usable next zone, and one row per usable event."""
    clustered, part = job
    rng = np.random.default_rng([SEED, clustered, part])
    breakdowns, unusable = 0, 0
    rows: list[Row] = []
    for _ in range(STOCKS):
        high, low, close, volume = make_stock(rng, clustered)
        moves = np.diff(np.log(close), prepend=np.log(close[0]))
        last = -COOLDOWN
        for day in range(WINDOW, DAYS - HORIZON - 1):
            if day - last < COOLDOWN or close[day] >= close[day - 1]:
                continue
            past = slice(day - WINDOW, day)
            profile = build_profile(high[past], low[past], volume[past], BANDS)
            if profile is None:
                continue
            pair = adjacent(zones(profile.volume), profile.edges, float(close[day - 1]), float(close[day]))
            if pair is None:
                continue
            last = day
            breakdowns += 1
            upper, lower = pair
            if lower is None:
                unusable += 1
                continue
            target = float(profile.edges[lower[1]])
            steps = (1 - target / close[day]) / moves[day - 19 : day + 1].std()
            between = profile.volume[lower[1] : upper[0]]
            if steps < NEAREST:
                unusable += 1
                continue
            fill = float(between.mean() / profile.volume.mean())
            rows.append((day // 245, fill, float(steps), float(close[day] / close[day - 250] - 1), *outcome(close, day, target)))
    return breakdowns, unusable, rows


def third(values: Floats, years: Floats, year: float) -> Floats:
    """0, 1, 2 by the cuts of earlier years only; NaN before there are enough of them."""
    earlier = values[years < year]
    if len(earlier) < 30:
        return np.full(int((years == year).sum()), np.nan)
    return np.digitize(values[years == year], np.quantile(earlier, [1 / 3, 2 / 3])).astype(np.float64)


def report(clustered: bool, results: list[tuple[int, int, list[Row]]]) -> None:
    stock_years = PARTS * STOCKS * (DAYS - WINDOW - HORIZON) / 245
    table = np.array(sorted(row for *_, part in results for row in part))
    years = table[:, 0]
    level = np.column_stack([np.concatenate([third(table[:, k], years, y) for y in np.unique(years)]) for k in (1, 2, 3)])
    known: NDArray[np.bool_] = np.asarray(np.isfinite(level).all(axis=1), dtype=np.bool_)
    table, level, years = table[known], level[known], years[known]
    lost = sum(r[0] for r in results)
    print(
        f"{'clustered' if clustered else 'plain'}: breakdowns {lost / stock_years:.2f} per stock-year, usable {len(known) / stock_years:.2f}, "
        f"nearly empty (<= {EMPTY}) {np.mean(table[:, 1] <= EMPTY):.0%} of them"
    )
    for name, pick in (("emptiest", level[:, 0] == 0), ("fullest", level[:, 0] == 2)):
        down, up, fast = table[pick, 4:].mean(axis=0)
        print(
            f"  {name}: {pick.sum()} events, median {np.median(table[pick, 2]):.0f} daily moves away; reach the zone first {down:.0%}, "
            f"rise first {up:.0%}, neither {1 - down - up:.0%}; of those decided {down / (down + up):.0%}; within {FAST} days {fast:.0%}"
        )
    use = level[:, 0] != 1
    columns: list[Floats] = [(level[use, 0] == 0).astype(np.float64), np.log(table[use, 2])]
    columns += [(level[use, k] == v).astype(np.float64) for k in (1, 2) for v in (1, 2)]
    columns += [(years[use] == y).astype(np.float64) for y in np.unique(years[use])]
    design = np.column_stack(columns)
    answer = table[use, 4]
    beta, *_ = np.linalg.lstsq(design, answer, rcond=None)
    spread = np.linalg.pinv(design.T @ design)
    error = np.sqrt(spread[0, 0] * np.sum((answer - design @ beta) ** 2) / (len(answer) - design.shape[1]))
    print(f"  emptiest minus fullest, adjusted, all complete events: {beta[0]:+.1%} (SE {error:.1%})")


def main() -> None:
    check_adjacent()
    nvda_touch(np.random.default_rng(SEED))
    jobs = [(clustered, part) for clustered in (False, True) for part in range(PARTS)]
    with ProcessPoolExecutor(4) as pool:
        results = list(pool.map(scan, jobs))
    report(False, results[:PARTS])
    report(True, results[PARTS:])


if __name__ == "__main__":
    main()
