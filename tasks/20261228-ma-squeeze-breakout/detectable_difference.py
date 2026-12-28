"""How small an edge over the 0050 fund could the squeezed bull alignments show? Invented numbers only.

Nothing here reads market data. The numbers of trades and the holding time are the published ones of
tasks/20261221-ma-bull-terrain (17,490 squeezed first days of a bull alignment, 61,388 others, about 18 sessions
held). A trade's gap is its return minus the fund's over the same sessions. Every invented return has no expected
gain, so the true gap is known and an edge can be added by hand. What makes the average hard to pin down is shared
by many trades at once: ordinary stocks as a group drifting away from the fund, and themes that move together.
Signals also bunch in some months. More trades do not remove either.

The size of the shared drift is not a guess taken alone: ``anchor`` repeats the holding times and trade counts of
the two Lei patterns, whose average gap to the fund and its 97.5% range are published
(tasks/20261223-lei-bottom-patterns/wp2.md), and prints how wide the same range is here.

The range is the one the draft proposes: calendar years of the signal as the only independent pieces, Student t.
The script prints the smallest true edge found 80% of the time, how often each of the draft's three readings comes
out, and how often the range holds the truth. For the alternative the draft puts aside, buying a rarer signal and
keeping it for half a year, it prints the smallest edge only.

One harsher world breaks what the range assumes: ordinary stocks lag or lead the fund for several years in a row, the
same stocks keep coming back with an edge or a handicap of their own, and one trade in seven is held for 60 sessions,
often into the next year. It shows how much too narrow the range could be.

These are planning numbers, not results, and not a proof of coverage or power.

Run: ``uv run python tasks/20261228-ma-squeeze-breakout/detectable_difference.py``
"""

from __future__ import annotations

from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

YEARS, SESSIONS = 16, 250
T_95 = 2.131  # Student t, 15 degrees of freedom, two-sided 95%
T_99 = 2.947  # the same, two-sided 99%: the range the draft uses, because 95% is too narrow in the harsher world
T_975 = 2.490  # the same, two-sided 97.5%, to compare with the published ranges
USEFUL = 1.0  # points per trade
WORLDS = 800
THEMES = 8
FUND_VOL, STOCK_BETA, STOCK_VOL = 0.18, 1.1, 0.45
SEED = 20261228
SQUEEZED, OTHERS, HELD = 17_490, 61_388, 18
HALF_YEAR, RARER = 120, (2_000, 8_000)  # the alternative; how many such signals exist is not known
HARSH_YEARLY, HARSH_CARRY = 0.06, 0.6  # spread of the yearly drift of all stocks, and how much of it carries over to the next year
HARSH_STOCK, STOCKS = 0.10, 1_743  # yearly edge or handicap of one stock; stocks with a squeezed alignment (published)
SHORT, LONG, LONG_SHARE = 11, 60, 1 / 7  # sessions held in the harsher world: 18 on average
SHARED = {"smaller shared drift": (0.08, 0.15), "larger shared drift": (0.12, 0.25)}  # yearly volatility: all stocks against the fund, one theme
PUBLISHED = {"bottom 2B": (3_023, 26, 3.21), "W bottom": (27_778, 38, 3.17)}  # trades, average sessions held, width of the 97.5% range

Floats = NDArray[np.float64]
Ints = NDArray[np.int64]


class History(NamedTuple):
    fund: Floats
    group: Floats
    themes: Floats
    busy: Floats  # share of the signals of each month


def history(rng: np.random.Generator, hold: int, drift: float, theme: float, harsh: bool = False) -> History:
    days = (YEARS + 1) * SESSIONS + hold

    def path(volatility: float, rows: int = 1) -> Floats:
        return np.cumsum(volatility / np.sqrt(SESSIONS) * rng.standard_normal((rows, days)), axis=1)

    group = path(drift)[0]
    if harsh:
        yearly = np.zeros(YEARS + 2)
        yearly[0] = rng.normal(0, HARSH_YEARLY)
        for year in range(1, len(yearly)):
            yearly[year] = HARSH_CARRY * yearly[year - 1] + rng.normal(0, HARSH_YEARLY * np.sqrt(1 - HARSH_CARRY**2))
        group = group + np.cumsum(np.repeat(yearly, SESSIONS)[:days] / SESSIONS)
    busy = rng.gamma(0.8, size=YEARS * 12)
    return History(path(FUND_VOL)[0], group, path(theme, THEMES), busy / busy.sum())


def gaps(
    rng: np.random.Generator, past: History, trades: int, hold: int | Ints, drift: float, theme: float, tilt: float = 0.0, own_edge: Floats | None = None
) -> tuple[Floats, Ints]:
    """Gap to the fund of every trade (points) and its month. ``tilt``: how unevenly the squeezed share varies by month."""
    busy = past.busy * np.exp(tilt * rng.standard_normal(len(past.busy)))
    month = rng.choice(len(busy), trades, p=busy / busy.sum())
    start = np.minimum((month * SESSIONS) // 12 + rng.integers(0, 21, trades), YEARS * SESSIONS - 1)
    own_theme = rng.integers(0, THEMES, trades)
    span = np.asarray(hold) / SESSIONS

    def move(path: Floats) -> Floats:
        return path[start + hold] - path[start]

    log_theme = past.themes[own_theme, start + hold] - past.themes[own_theme, start]
    own = STOCK_VOL * np.sqrt(span) * rng.standard_normal(trades)
    if own_edge is not None:
        own = own + own_edge * span
    spread = (STOCK_BETA * FUND_VOL) ** 2 + drift**2 + theme**2 + STOCK_VOL**2
    stock = np.exp(STOCK_BETA * move(past.fund) + move(past.group) + log_theme + own - spread * span / 2)
    return 100 * (stock - np.exp(move(past.fund) - FUND_VOL**2 * span / 2)), month


def error_by_year(gap: Floats, month: Ints) -> float:
    """Error of the average when each signal year is one piece."""
    pieces = np.bincount(month // 12, weights=gap - gap.mean(), minlength=YEARS)
    return float(np.sqrt(YEARS / (YEARS - 1) * (pieces**2).sum()) / len(gap))


def same_month(gap: Floats, month: Ints, other: Floats, other_month: Ints) -> float:
    """Squeezed minus other signals of the same month, weighted by the squeezed ones."""
    size = YEARS * 12
    n, m = np.bincount(month, minlength=size), np.bincount(other_month, minlength=size)
    both = (n > 0) & (m > 0)
    mean = np.bincount(month, weights=gap, minlength=size)[both] / n[both]
    other_mean = np.bincount(other_month, weights=other, minlength=size)[both] / m[both]
    return float(np.average(mean - other_mean, weights=n[both]))


def readings(found: Floats, edge: float) -> tuple[float, float, float]:
    """Share of worlds read as: worth confirming; short of a useful edge; cannot tell. The first two cannot both hold."""
    mean, reach = found[:, 0] + edge, T_99 * found[:, 1]
    ahead = (mean >= USEFUL) & (mean - reach > 0) & (found[:, 2] + edge > 0)
    ruled_out = mean + reach < USEFUL
    return float(ahead.mean()), float(ruled_out.mean()), float((~ahead & ~ruled_out).mean())


def smallest_seen(mean: Floats, error: Floats) -> float:
    """Smallest true edge whose range lies above zero in 80% of worlds."""
    return float(np.quantile(T_99 * error - mean, 0.80))


def anchor(rng: np.random.Generator) -> None:
    for label, (drift, theme) in SHARED.items():
        for name, (trades, hold, published) in PUBLISHED.items():
            widths = [2 * T_975 * error_by_year(*gaps(rng, history(rng, hold, drift, theme), trades, hold, drift, theme)) for _ in range(200)]
            print(f"  {label}, {name}: range {np.median(widths):.1f} points wide, published {published:.1f}")


def harsher(rng: np.random.Generator, drift: float, theme: float) -> tuple[float, float, float, float]:
    """In the harsher world: how often the 95% and the 99% range hold the truth, how often a pattern worth nothing is called
    worth confirming, and how often one worth exactly the useful edge is called short of it."""
    rows = []
    for _ in range(WORLDS):
        past = history(rng, LONG, drift, theme, harsh=True)
        edges = rng.normal(0, HARSH_STOCK, STOCKS)
        hold = np.where(rng.random(SQUEEZED) < LONG_SHARE, LONG, SHORT)
        gap, month = gaps(rng, past, SQUEEZED, hold, drift, theme, tilt=0.5, own_edge=edges[rng.integers(0, STOCKS, SQUEEZED)])
        rows.append((gap.mean(), error_by_year(gap, month)))
    mean, error = np.array(rows).T
    reach = T_99 * error
    return (
        float((np.abs(mean) <= T_95 * error).mean()),
        float((np.abs(mean) <= reach).mean()),
        float(((mean >= USEFUL) & (mean > reach)).mean()),
        float((mean + reach < 0).mean()),
    )


def main() -> None:
    rng = np.random.default_rng(SEED)
    print("anchor")
    anchor(rng)
    for label, (drift, theme) in SHARED.items():
        rows = []
        for _ in range(WORLDS):
            past = history(rng, HELD, drift, theme)
            gap, month = gaps(rng, past, SQUEEZED, HELD, drift, theme, tilt=0.5)
            other, other_month = gaps(rng, past, OTHERS, HELD, drift, theme)
            rows.append((gap.mean(), error_by_year(gap, month), same_month(gap, month, other, other_month)))
        found = np.array(rows)
        seen = smallest_seen(found[:, 0], found[:, 1])
        held = float((np.abs(found[:, 0]) <= T_99 * found[:, 1]).mean())
        chance = float(np.quantile(np.abs(found[:, 2]), 0.95))
        print(f"{label}: smallest edge seen {seen:.1f} points a trade; range holds the truth {held:.0%}; same-month gap by chance alone within {chance:.1f}")
        for edge in (-0.65, 0.0, 0.5, 1.0, 2.0, 3.0):
            ahead, ruled_out, unknown = readings(found, edge)
            print(f"    true edge {edge:+.2f}: worth confirming {ahead:.0%}, short of useful {ruled_out:.0%}, cannot tell {unknown:.0%}")
        narrow, wide, false_lead, missed = harsher(rng, drift, theme)
        print(
            f"    harsher world: 95% range holds the truth {narrow:.0%}, 99% range {wide:.0%}; worth nothing but called worth confirming {false_lead:.1%}; "
            f"worth {USEFUL:g} but called short of it {missed:.1%}"
        )
        for trades in RARER:
            pairs = [
                (gap.mean(), error_by_year(gap, month))
                for gap, month in (gaps(rng, history(rng, HALF_YEAR, drift, theme), trades, HALF_YEAR, drift, theme) for _ in range(WORLDS))
            ]
            mean, error = np.array(pairs).T
            print(f"    half a year instead, {trades:,} trades: smallest edge seen {smallest_seen(mean, error):.1f} points a trade")


if __name__ == "__main__":
    main()
