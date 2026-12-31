"""What could "lose small, win big" show on Taiwan stocks? Invented prices only, to size the study before it is run.

The rule of the draft is played on made-up stocks: buy a pullback low in a rising trend, stop at that low, sell when the
trend average breaks. Two questions. What does the payoff look like when prices carry no pattern at all? And how much
must the rule add, per unit of risk, before the study could tell?

Every invented stock moves with the fund, with all other stocks, with its theme and on its own, inside the daily price
limit; its volume rises with large moves, and thinly traded stocks also bounce around their value. In the plain worlds no
stock has a trend, so nothing that is found there is an edge. In the trend worlds each stock drifts up, down or not at all for about
four months at a time, which is what the rule needs.

A trade counts as (its net return minus the fund's net return over the same days) / the risk taken at the signal: 1 is one planned loss.
The range is the shared one of `research_core/kit/compare.py`: the year of the signal is the only independent piece, 99%.
These are planning numbers. They say nothing about real stocks.

Run: ``uv run python tasks/20261231-small-loss-big-win/what_would_show.py``
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

YEARS, SESSIONS, WEEK = 16, 250, 5
STOCKS, THEMES = 600, 8
FUND_VOL, BETA, OWN_VOL = 0.18, 1.1, 0.42
SHARED = {"smaller shared drift": (0.08, 0.15), "larger shared drift": (0.12, 0.25)}  # as in 20261228-ma-squeeze-breakout
LIMIT = 0.10
COST = 1 - (1 - 0.001) * (1 - 0.001425 - 0.003) / ((1 + 0.001) * (1 + 0.001425))  # as in the kit: fees, tax, slippage
FUND_COST = 1 - (1 - 0.001) * (1 - 0.001425 - 0.001) / ((1 + 0.001) * (1 + 0.001425))  # the same for the fund, whose tax is lower
T_99 = 2.947  # Student t, 15 degrees of freedom
MIN_RISK = 0.05
USEFUL = 0.1  # per unit of risk: about 1.5 points a trade at the usual stop distance
EDGES = (-0.1, 0.0, 0.1, 0.2, 0.3)  # true edges over the fund, added by hand
CONTROLS = 5
WORLDS, SIDE_WORLDS = 160, 24  # the weekly rule; everything beside it
TREND = 85  # sessions a trend lasts on average
STRENGTHS = (0.2, 0.4)  # yearly drift while a trend lasts, up or down
SEED = 20261231

Floats = NDArray[np.float64]
Ints = NDArray[np.int64]
Bools = NDArray[np.bool_]


@dataclass(frozen=True)
class Speed:
    """Sessions per bar, bars in the trend average, bars back for its slope, and how many average bar ranges count as noise."""

    name: str
    bar: int
    trend: int
    slope: int
    noise: float


WEEKLY = Speed("weekly", 5, 20, 1, 1.0)
DAILY = Speed("daily", 1, 20, 1, 1.5)


@dataclass(frozen=True)
class Market:
    fund_open: Floats
    fund_close: Floats
    open: Floats  # sessions x stocks
    high: Floats
    low: Floats
    close: Floats
    volume: Floats
    turnover: Floats  # one level per stock


def market(rng: np.random.Generator, drift: float, theme: float, strength: float) -> Market:
    days = YEARS * SESSIONS
    step = 1 / np.sqrt(SESSIONS)
    fund = FUND_VOL * step * rng.standard_normal(days)
    group = drift * step * rng.standard_normal(days)
    themes = theme * step * rng.standard_normal((days, THEMES))
    turnover = np.exp(rng.normal(0, 1.0, STOCKS))
    calm = rng.normal(0, 0.35, (days // 20 + 1, STOCKS)).repeat(20, axis=0)[:days]  # busy and quiet months
    own_vol = OWN_VOL * np.exp(calm * 0.6 - 0.05)
    own = own_vol * step * rng.standard_t(5, (days, STOCKS)) / np.sqrt(5 / 3)
    if strength:
        turns = rng.random((days, STOCKS)) < 1 / TREND
        turns[0] = True
        signs = rng.integers(-1, 2, (days, STOCKS))
        last = np.maximum.accumulate(np.where(turns, np.arange(days)[:, None], 0), axis=0)
        own += strength / SESSIONS * np.take_along_axis(signs, last, axis=0)
    moves = np.clip(BETA * fund[:, None] + group[:, None] + themes[:, rng.integers(0, THEMES, STOCKS)] + own, -LIMIT, LIMIT)
    moves -= (own_vol**2 + (BETA * FUND_VOL) ** 2 + drift**2 + theme**2) / 2 / SESSIONS  # no expected gain
    value = np.cumsum(moves, axis=0)
    thin = 0.012 * np.exp(-0.7 * np.log(turnover))  # bounce around the value: larger where little trades
    bounce = np.minimum(thin, 0.03) * rng.standard_normal((days, STOCKS))
    close = value + bounce
    before = np.vstack([close[:1], close[:-1]])
    opened = before + 0.35 * (close - before) + 0.2 * own_vol * step * rng.standard_normal((days, STOCKS))
    reach = 0.6 * own_vol * step + np.minimum(thin, 0.03) / 2
    high = np.maximum(opened, close) + reach * np.abs(rng.standard_normal((days, STOCKS)))
    low = np.minimum(opened, close) - reach * np.abs(rng.standard_normal((days, STOCKS)))
    volume = turnover * np.exp(calm + 8 * np.abs(moves) + rng.normal(0, 0.3, (days, STOCKS)))
    fund_close = np.cumsum(fund - FUND_VOL**2 / 2 / SESSIONS)
    fund_open = np.concatenate([[0.0], fund_close[:-1]]) + 0.35 * fund
    return Market(np.exp(fund_open), np.exp(fund_close), np.exp(opened), np.exp(high), np.exp(low), np.exp(close), volume, turnover)


def rolling(values: Floats, size: int) -> Floats:
    total = np.vstack([np.zeros((1, values.shape[1])), np.cumsum(values, axis=0)])
    out = np.full(values.shape, np.nan)
    out[size - 1 :] = (total[size:] - total[:-size]) / size
    return out


@dataclass(frozen=True)
class Signals:
    event: Bools  # bars x stocks
    trend: Bools
    stop: Floats
    risk: Floats
    noise: Floats
    average: Floats
    close: Floats


def signals(past: Market, speed: Speed, blur: bool = True) -> Signals:
    """A pullback low is the shared three-bar landmark: bars inside the one before are skipped, a step down, then a step up."""
    bars = len(past.close) // speed.bar

    def part(values: Floats) -> Floats:
        return values[: bars * speed.bar].reshape(bars, speed.bar, STOCKS)

    high, low, close, volume = part(past.high).max(1), part(past.low).min(1), part(past.close)[:, -1], part(past.volume).sum(1)
    before = np.vstack([close[:1], close[:-1]])
    span = np.maximum(high, before) - np.minimum(low, before)
    average, noise = rolling(close, speed.trend), speed.noise * rolling(span, 14)
    if blur:  # quiet lately: price needs longer to trade the usual amount, so allow the wiggle of that longer time
        quiet = rolling(volume, 52 * WEEK // speed.bar) / rolling(volume, 4 * WEEK // speed.bar)
        noise = noise * np.clip(np.sqrt(quiet), 1, 2)
    event, level = np.zeros(close.shape, dtype=bool), np.full(close.shape, np.nan)
    kept_high, kept_low, falling = high[0].copy(), low[0].copy(), np.zeros(STOCKS, dtype=bool)
    for bar in range(1, bars):
        above, below = high[bar] > kept_high, low[bar] < kept_low
        up = above & ~below
        event[bar] = up & falling
        level[bar] = np.where(event[bar], kept_low, np.nan)
        moved = above | below
        falling = np.where(moved, below, falling)
        kept_high, kept_low = np.where(moved, high[bar], kept_high), np.where(moved, low[bar], kept_low)
    earlier = np.vstack([np.full((speed.slope, STOCKS), np.nan), average[: -speed.slope]])
    with np.errstate(invalid="ignore"):
        trend = (close > average) & (average > earlier) & np.isfinite(noise)
        away = close - level
        risk = away / close
        event &= trend & (away >= noise) & (away <= 2 * noise) & (risk >= MIN_RISK)
    return Signals(event, trend, level, risk, noise / close, average, close)


@dataclass(frozen=True)
class Trades:
    stock: Ints
    year: Ints
    start: Ints
    end: Ints
    gain: Floats  # net, in units of risk
    ahead: Floats  # net minus the fund, in units of risk
    risk: Floats


def play(past: Market, found: Signals, speed: Speed, bar: Ints, stock: Ints, risk: Floats, hold: int | None = None) -> Trades:
    """Buy at the next open. Sell at the open after a daily close below the stop, or a bar's close below the average; or after `hold`."""
    days = len(past.close)
    signal = (bar + 1) * speed.bar - 1
    keep = signal < days - 52 * WEEK - 2
    bar, stock, risk, signal = bar[keep], stock[keep], risk[keep], signal[keep]
    stop = past.close[signal, stock] * (1 - risk)
    start = signal + 1
    end = np.full(len(bar), days - 1)
    if hold is not None:
        end = np.minimum(start + hold, days - 1)
    else:
        active = np.arange(len(bar))
        for offset in range(days):
            day = start[active] + offset
            inside = day < days - 1
            active, day = active[inside], day[inside]
            if not len(active):
                break
            close = past.close[day, stock[active]]
            out = close < stop[active]
            last = (day + 1) % speed.bar == 0
            out |= last & (close < found.average[np.minimum(day // speed.bar, len(found.average) - 1), stock[active]])
            end[active[out]] = day[out] + 1
            active = active[~out]
    net = past.open[end, stock] / past.open[start, stock] * (1 - COST) - 1
    fund = past.fund_open[end] / past.fund_open[start] * (1 - FUND_COST) - 1
    unit = risk * past.close[signal, stock] / past.open[start, stock]  # shares are set by the signal's close, money by the open paid
    return Trades(stock, start // SESSIONS, start, end, net / unit, (net - fund) / unit, risk)


def one_at_a_time(trades: Trades) -> Bools:
    """A stock already held is not bought again."""
    keep, busy = np.zeros(len(trades.start), dtype=bool), np.full(STOCKS, -1)
    for row in np.argsort(trades.start, kind="stable"):
        if trades.start[row] > busy[trades.stock[row]]:
            keep[row], busy[trades.stock[row]] = True, trades.end[row]
    return keep


def error_by_year(values: Floats, year: Ints) -> float:
    pieces = np.bincount(year, weights=values - values.mean(), minlength=YEARS)
    used = len(np.unique(year))
    return float(np.sqrt(used / (used - 1) * (pieces**2).sum()) / len(values))


def by_one_year(values: Floats, year: Ints) -> float:
    """How far the average of a single year strays from one year to the next."""
    count = np.bincount(year, minlength=YEARS)
    return float((np.bincount(year, weights=values, minlength=YEARS)[count > 0] / count[count > 0]).std(ddof=1))


def world(task: tuple[int, str, str, float, bool]) -> dict[str, Any]:
    seed, shared, speed_name, strength, blur = task
    speed = WEEKLY if speed_name == "weekly" else DAILY
    rng = np.random.default_rng([SEED, seed, len(shared), int(strength * 100)])
    past = market(rng, *SHARED[shared], strength)
    found = signals(past, speed, blur)
    rank = past.turnover.argsort().argsort() / STOCKS
    bar, stock = np.nonzero(found.event)
    every = play(past, found, speed, bar, stock, found.risk[bar, stock])
    keep = one_at_a_time(every)
    signal = (every.start - 1) // speed.bar
    busy = rank[every.stock] >= 1 / 3
    main, cold = keep & busy, keep & ~busy
    hot = keep & (rank[every.stock] >= 2 / 3)
    # the same week, the same trend, as jumpy, no signal: same stop distance, same way out
    pick_bar, pick_stock, pick_risk = [], [], []
    for row in np.flatnonzero(main):
        now = signal[row]
        pool = np.flatnonzero(found.trend[now] & ~found.event[now] & (rank >= 1 / 3))
        near = pool[np.argsort(np.abs(np.log(found.noise[now, pool] / found.noise[now, every.stock[row]])))[:CONTROLS]]
        pick_bar.append(np.full(len(near), now))
        pick_stock.append(near)
        pick_risk.append(np.full(len(near), every.risk[row]))
    pick_event = np.concatenate([np.full(len(stocks), row) for stocks, row in zip(pick_stock, np.flatnonzero(main), strict=True)])
    others = play(past, found, speed, np.concatenate(pick_bar), np.concatenate(pick_stock), np.concatenate(pick_risk))
    held = play(past, found, speed, signal[main], every.stock[main], every.risk[main], hold=52 * WEEK)
    ahead, gain, year = every.ahead[main], every.gain[main], every.year[main]
    win = gain > 0
    size = np.bincount(pick_event, minlength=len(main))
    beside = np.bincount(pick_event, weights=others.ahead, minlength=len(main)) / np.maximum(size, 1)
    pair = main & (size > 0)
    entry = every.ahead[pair] - beside[pair]
    return {
        "trades": int(main.sum()),
        "days": float((every.end - every.start)[main].mean()),
        "risk": float(np.median(every.risk[main])),
        "cost": float((COST / every.risk[main]).mean()),
        "win": float(win.mean()),
        "won": float(gain[win].mean()),
        "lost": float(gain[~win].mean()),
        "beyond": float((gain < -1.25).mean()),
        "gain": float(gain.mean()),
        "ahead": float(ahead.mean()),
        "points": float((ahead * every.risk[main]).mean() * 100),
        "error": error_by_year(ahead, year),
        "without_ten": float(np.sort(ahead)[:-10].mean()),
        "year": by_one_year(ahead, year),
        "entry": float(entry.mean()),
        "entry_year": by_one_year(entry, every.year[pair]),
        "exit": float(ahead.mean() - held.ahead.mean()),
        "volume": float(every.ahead[hot].mean() - every.ahead[cold].mean()),
    }


def table(rows: list[dict[str, Any]]) -> dict[str, Floats]:
    return {name: np.array([row[name] for row in rows]) for name in rows[0]}


def readings(plain: dict[str, Floats], edge: float) -> str:
    """Shares of worlds read as worth confirming, short of a useful edge, cannot tell, when the true edge is `edge`."""
    mean, reach = plain["ahead"] - plain["ahead"].mean() + edge, T_99 * plain["error"]
    ahead, short = (mean >= USEFUL) & (mean > reach), mean + reach < USEFUL
    return f"{ahead.mean():.0%} / {short.mean():.0%} / {(~ahead & ~short).mean():.0%}"


def years_needed(spread: float, edge: float) -> float:
    """Years of new data before an average `edge` is told from zero 80% of the time, one-sided 5%, years as pieces."""
    return ((1.645 + 0.842) * spread / edge) ** 2


def show(rows: dict[str, Floats]) -> str:
    return ", ".join(f"{name} {values.mean():.2f}" for name, values in rows.items())


def main() -> None:
    with ProcessPoolExecutor() as pool:

        def run(speed: str, shared: str, worlds: int, strength: float = 0.0, blur: bool = True) -> dict[str, Floats]:
            return table(list(pool.map(world, [(k, shared, speed, strength, blur) for k in range(worlds)])))

        for speed in ("weekly", "daily"):
            worlds = WORLDS if speed == "weekly" else SIDE_WORLDS
            for shared in SHARED:
                plain = run(speed, shared, worlds)
                off = plain["ahead"] - plain["ahead"].mean()
                print(f"{speed}, {shared}, no pattern in the prices ({worlds} worlds)")
                print("   " + show(plain))
                print(
                    f"   smallest edge seen 80% of the time {np.quantile(T_99 * plain['error'] - off, 0.80):.2f}; "
                    f"the 99% range holds the truth {(np.abs(off) <= T_99 * plain['error']).mean():.0%}"
                )
                print("   true edge: worth confirming / short of useful / cannot tell")
                for edge in EDGES:
                    print(f"      {edge:+.1f}: {readings(plain, edge)}")
                spread = {name: float(np.quantile(np.abs(plain[name] - plain[name].mean()), 0.95)) for name in ("entry", "exit", "volume")}
                print("   by chance alone within: " + ", ".join(f"{name} {value:.2f}" for name, value in spread.items()))
                for name, label in (("year", "the whole rule against the fund"), ("entry_year", "the entry against look-alikes")):
                    needed = ", ".join(f"{years_needed(float(plain[name].mean()), edge):.1f} for {edge}" for edge in (0.1, 0.2))
                    print(f"   years of new data, {label}: {needed}")
            for strength in STRENGTHS:
                trend = run(speed, "smaller shared drift", SIDE_WORLDS, strength)
                print(f"{speed}, trends of {strength:.0%} a year: {show(trend)}")
        print(f"weekly without the wider noise in quiet months: {show(run('weekly', 'smaller shared drift', SIDE_WORLDS, blur=False))}")


if __name__ == "__main__":
    main()
