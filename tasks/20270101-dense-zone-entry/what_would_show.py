"""Could a better place to buy be seen? Invented prices only, to choose the zone and size the study before it is run.

The market, the weekly trend and the way out are those of `20261231-small-loss-big-win/what_would_show.py`. This adds the
dense price zones under a pullback low, buys on the first day that confirms the bounce, puts the stop under the zone, and
pairs each purchase with stocks that bounced in the same week from a low in no zone. Nothing is planted for the zones, so
any difference found is chance or a stock that had run further. Planning numbers; they say nothing about real stocks.

Run: ``uv run python tasks/20270101-dense-zone-entry/what_would_show.py`` (about a minute)
"""

from __future__ import annotations

import importlib.util
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research_core.kit.volume import build_profile  # noqa: E402
from research_core.studies.volume_gap.rules import zones  # noqa: E402

_PATH = Path(__file__).resolve().parents[1] / "20261231-small-loss-big-win" / "what_would_show.py"
_SPEC = importlib.util.spec_from_file_location("small_loss_planning", _PATH)
assert _SPEC and _SPEC.loader
base: Any = importlib.util.module_from_spec(_SPEC)
sys.modules["small_loss_planning"] = base
_SPEC.loader.exec_module(base)

WINDOW, BANDS = 120, 20
LONG = (750, 40)  # the zones of 20261228-volume-gap-target
WORLDS = 12
PICKS, FEWEST = 5, 3
DAILY = base.Speed("daily", 1, 20, 1, 1.0)
Arrays = Any


def zone_around(past: Any, day: int, stock: int, low: float, window: int, bands: int) -> tuple[float, float]:
    """Lower and upper edge of the dense zone that holds `low`, from the sessions before the low's own `day`; NaN when no zone does."""
    rows = slice(day - window, day)
    profile = build_profile(past.high[rows, stock], past.low[rows, stock], past.volume[rows, stock], bands)
    for zone in zones(profile.volume) if profile is not None else []:
        lower, upper = float(profile.edges[zone.first]), float(profile.edges[zone.stop])  # type: ignore[union-attr]
        if lower <= low <= upper:
            return lower, upper
    return np.nan, np.nan


def edges(past: Any, day: Arrays, stock: Arrays, low: Arrays, window: int, bands: int) -> Arrays:
    return np.array([zone_around(past, int(d), int(s), float(v), window, bands) for d, s, v in zip(day, stock, low, strict=True)]).T


def play(past: Any, average: Arrays, day: Arrays, stock: Arrays, risk: Arrays) -> Any:
    """As `base.play`, for a signal on any day: out after a close below the stop, or a week's close below its average."""
    last = len(past.close) - 1
    stop, start, end = past.close[day, stock] * (1 - risk), day + 1, np.full(len(day), last)
    active = np.arange(len(day))
    for offset in range(last):
        now = start[active] + offset
        active, now = active[now < last], now[now < last]
        if not len(active):
            break
        close = past.close[now, stock[active]]
        week = np.minimum(now // base.WEEK, len(average) - 1)
        out = (close < stop[active]) | (((now + 1) % base.WEEK == 0) & (close < average[week, stock[active]]))
        end[active[out]] = now[out] + 1
        active = active[~out]
    net = past.open[end, stock] / past.open[start, stock] * (1 - base.COST) - 1
    fund = past.fund_open[end] / past.fund_open[start] * (1 - base.FUND_COST) - 1
    unit = risk * past.close[day, stock] / past.open[start, stock]
    return base.Trades(stock, start // base.SESSIONS, start, end, net / unit, (net - fund) / unit, risk)


def world(task: tuple[int, float]) -> dict[str, float]:
    seed, strength = task
    past = base.market(np.random.default_rng([20270101, seed, int(strength * 100)]), *base.SHARED["smaller shared drift"], strength)
    weekly, daily = base.signals(past, base.WEEKLY), base.signals(past, DAILY, blur=False)
    busy = past.turnover.argsort().argsort() / base.STOCKS >= 1 / 3
    last = len(past.close) - 52 * base.WEEK - 2
    bar, one = np.nonzero(weekly.event & busy)
    day = (bar + 1) * base.WEEK - 1
    keep = (day >= LONG[0] + 60) & (day < last)
    old = base.play(past, weekly, base.WEEKLY, bar[keep], one[keep], weekly.risk[bar[keep], one[keep]])
    # a daily three-bar bottom while the last finished week, and today's close, are above a rising 20-week average
    day, stock = np.nonzero(np.isfinite(daily.stop) & busy)
    keep = (day >= LONG[0] + 60) & (day < last)
    day, stock = day[keep], stock[keep]
    week = (day + 1) // base.WEEK - 1
    keep = weekly.trend[week, stock] & (past.close[day, stock] > weekly.average[week, stock])
    day, stock, week = day[keep], stock[keep], week[keep]
    close, low, wiggle = past.close[day, stock], daily.stop[day, stock], daily.noise[day, stock]
    bottom = day - 1  # the day of the low: zones are those known before it, so the fall itself cannot make one
    while (wrong := past.low[bottom, stock] != low).any():
        bottom = bottom - wrong
    lower, upper = edges(past, bottom, stock, low, WINDOW, BANDS)
    near = (close > upper) & (close - upper <= wiggle * close)
    risk = (close - lower) / close
    signal, free = near & (risk >= base.MIN_RISK), np.isnan(lower)
    some = np.arange(0, len(day), 10)
    far, top = edges(past, bottom[some], stock[some], low[some], *LONG)
    at = (close[some] > top) & (close[some] - top <= wiggle[some] * close[some])
    every = play(past, weekly.average, day[signal], stock[signal], risk[signal])
    alone = base.one_at_a_time(every)
    rows = np.flatnonzero(signal)[alone]
    gain = np.log(close / past.close[day - WINDOW, stock])
    alike = (np.log(close / weekly.average[week, stock]), gain, np.log(wiggle))  # how high above the average, how far it ran, how jumpy
    order = np.argsort(day // base.WEEK, kind="stable")
    weeks = (day // base.WEEK)[order]
    picks, owner = [], []
    for number, row in enumerate(rows):
        same = order[np.searchsorted(weeks, day[row] // base.WEEK) : np.searchsorted(weeks, day[row] // base.WEEK, side="right")]
        pool = same[free[same] & (stock[same] != stock[row])]
        if len(pool) >= FEWEST:
            apart = sum(np.abs(x[pool] - x[row]) / x[same].std() for x in alike)
            chosen = pool[np.argsort(apart, kind="stable")[:PICKS]]
            picks.append(chosen)
            owner.append(np.full(len(chosen), number))
    other, whose = np.concatenate(picks), np.concatenate(owner)
    beside = play(past, weekly.average, day[other], stock[other], risk[rows[whose]])
    size = np.bincount(whose, minlength=len(rows))
    pair = size > 0
    ahead, own, year = every.ahead[alone], every.gain[alone], every.year[alone]
    gap = ahead[pair] - np.bincount(whose, weights=beside.ahead, minlength=len(rows))[pair] / size[pair]
    return {
        "stop below the close, three-year zones of #277": float(np.median(1 - far[at] / close[some][at])),
        "stop below the close, 120-session zones": float(np.median(risk[near])),
        "signals": float(signal.sum()),
        "purchases": float(len(rows)),
        "purchases of the old weekly rule": float(base.one_at_a_time(old).sum()),
        "paired": float(pair.mean()),
        "stop below the close, bought": float(np.median(risk[rows])),
        "cost per 1 of risk": float((base.COST / risk[rows]).mean()),
        "own gain": float(own.mean()),
        "won": float(own[own > 0].mean()),
        "lost": float(own[own <= 0].mean()),
        "win": float((own > 0).mean()),
        "ahead of the fund": float(ahead.mean()),
        "zone minus no zone": float(gap.mean()),
        "its 99% reach": base.T_99 * base.error_by_year(gap, year[pair]),
        "120-session gain, zone": float(np.median(gain[rows])),
        "120-session gain, no zone": float(np.median(gain[other])),
    }


def main() -> None:
    with ProcessPoolExecutor() as pool:
        for strength in (0.0, 0.4):
            rows = list(pool.map(world, [(seed, strength) for seed in range(WORLDS)]))
            print(f"trends of {strength:.0%} a year, {WORLDS} worlds of {base.STOCKS} stocks")
            for name in rows[0]:
                values = np.array([row[name] for row in rows])
                print(f"   {name}: {values.mean():.3f} (worlds {values.min():.3f} to {values.max():.3f})")


if __name__ == "__main__":
    main()
