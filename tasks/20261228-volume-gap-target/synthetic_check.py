"""Invented prices only: what the volume-gap comparison looks like when gaps mean nothing.

Two questions, no market data read:
1. NVDA: from volatility known on 2026-11-10 alone, how often would a price without direction
   touch 145 and 120 by the dates it really did? Closes are the public ones quoted in lei-nvda.md.
2. Memoryless invented stocks: how many closes below a heavy volume zone are there, how many have a
   nearly empty stretch down to the next heavy zone, and does the emptiest third reach that zone
   (before rising by the same amount) more often than the fullest third? The true answer is no.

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
STOCKS, DAYS, PARTS = 80, 3500, 4

# NVDA closes 2026-09-28 .. 2026-11-10, public daily table (source in lei-nvda.md)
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


def first_side(close: Floats, day: int, target: float) -> float:
    """1 reaches `target` below first, 0 rises by the same amount first, NaN neither within the horizon."""
    path = close[day + 1 : day + 1 + HORIZON]
    down, up = np.flatnonzero(path <= target), np.flatnonzero(path >= 2 * close[day] - target)
    if not len(down) and not len(up):
        return np.nan
    return float((down[0] if len(down) else HORIZON) < (up[0] if len(up) else HORIZON))


def scan(job: tuple[bool, int]) -> tuple[int, list[tuple[float, float, float]]]:
    """All first closes below a heavy zone, and for those with a zone further down: emptiness, distance, result."""
    clustered, part = job
    rng = np.random.default_rng([SEED, clustered, part])
    breakdowns, rows = 0, []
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
            found = zones(profile.volume)
            broken = [run for run in found if close[day] < profile.edges[run[0]] <= close[day - 1]]
            if not broken:
                continue
            last = day
            breakdowns += 1
            below = [run for run in found if profile.edges[run[1]] < close[day]]
            if not below:
                continue
            target = float(profile.edges[below[-1][1]])
            distance = 1 - target / close[day]
            between = profile.volume[below[-1][1] : broken[0][0]]
            if not len(between) or distance < NEAREST * moves[day - 19 : day + 1].std():
                continue
            rows.append((float(between.mean() / profile.volume.mean()), distance, first_side(close, day, target)))
    return breakdowns, rows


def report(clustered: bool, results: list[tuple[int, list[tuple[float, float, float]]]]) -> None:
    years = PARTS * STOCKS * (DAYS - WINDOW) / 245
    rows = np.array([row for _, part in results for row in part])
    fill, distance, side = rows.T
    cuts = np.quantile(fill, [1 / 3, 2 / 3])
    print(
        f"{'clustered' if clustered else 'plain'}: breakdowns {sum(n for n, _ in results) / years:.2f} per stock-year, "
        f"with a zone below {len(rows) / years:.2f}, of which nearly empty (<= {EMPTY}) {np.mean(fill <= EMPTY):.0%}; cuts {cuts.round(2)}"
    )
    for name, pick in (("emptiest third", fill <= cuts[0]), ("fullest third", fill > cuts[1]), ("nearly empty", fill <= EMPTY)):
        known = side[pick & np.isfinite(side)]
        print(
            f"  {name}: {pick.sum()} events, median distance {np.median(distance[pick]):.0%}, "
            f"neither side {np.mean(~np.isfinite(side[pick])):.0%}, reach the zone first {known.mean():.0%} of {len(known)}"
        )


def main() -> None:
    nvda_touch(np.random.default_rng(SEED))
    jobs = [(clustered, part) for clustered in (False, True) for part in range(PARTS)]
    with ProcessPoolExecutor(4) as pool:
        results = list(pool.map(scan, jobs))
    report(False, results[:PARTS])
    report(True, results[PARTS:])


if __name__ == "__main__":
    main()
