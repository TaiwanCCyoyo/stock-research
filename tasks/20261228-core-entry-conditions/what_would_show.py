"""What the draft's comparison could show, on invented prices only.

Nothing here reads market data. Stocks, industries and 0050 are random walks: what already happened says nothing
about what comes next, so no condition has any value unless one is put in by hand. Fifteen years are drawn with the
number of trades per year that the finished CORE study published. A trade is more likely after the market and its
industry have risen. The conditions are read from the invented prices: 0050 above its 200-day average, and an
industry whose past 120 days beat its usual range (a stand-in for "a quarter of the peers are among the market's
strongest"; two cut-offs, because the real share of trades is not known yet).

Two questions:

1. Luck: how far apart are the groups when the condition is worth nothing?
2. The rule: all CORE trades together are already known to trail 0050 by 10.1 points. Every world is moved to that
   figure, a true gap between the group and the other trades is put in, and the draft's rule is applied: the group
   beats 0050 on average, still does without its best year and without its ten best trades, and (industry only) beats
   the other CORE trades of the same month.

A scale for planning. It is not tested power or a false-alarm rate, the draft's minimum numbers of trades, stocks and
years are not applied, the shares of trades are invented, and real strong stocks crowd into fewer themes than these do.

Run: ``uv run python tasks/20261228-core-entry-conditions/what_would_show.py`` (about a minute)

``--counts <summary.json of the count> --out <luck.json>`` puts the real shares in (C4 of the draft): each year has its
real numbers of comparable trades that meet each condition, do not, and cannot be told; the hottest industries and markets
of the year meet it, and the trades that cannot be told stay out of both groups. It reads counts only and says how far apart luck alone puts the groups.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

# complete trades per year in tasks/20261228-core-stop-net-return/results/known.json, 2011 to 2025
PER_YEAR = (85, 36, 310, 389, 120, 210, 337, 206, 212, 656, 1159, 193, 607, 754, 155)
SESSIONS, PAST, HORIZON = 250, 200, 253
INDUSTRIES, STOCKS = 30, 33  # stocks per industry
MARKET_VOL, STRONG_VOL = 0.18, 0.15  # 0050, and what strong stocks share beyond it
HOLD, FUND = 1.077, 1.178  # published averages: what 1 becomes
COST_HOLD, COST_FUND = 0.9922, 0.9942
KNOWN = -0.1007  # published: all CORE trades against 0050 over the same days
WORLDS, SEED = 300, 20261228
GAPS = (0.0, 0.10, 0.20, 0.30, 0.40)  # true average of the group minus the other trades
SCENARIOS = {
    # name: (own yearly volatility, industry volatility)
    "own 50%, industry 25%": (0.50, 0.25),
    "own 65%, industry 35%": (0.65, 0.35),
}

Floats = NDArray[np.float64]
Bools = NDArray[np.bool_]


def walk(rng: np.random.Generator, vol: float, shape: tuple[int, ...]) -> Floats:
    """Cumulative log price along the last axis, corrected so that the price itself has no expected change."""
    daily = vol / np.sqrt(SESSIONS)
    return np.cumsum(daily * rng.standard_normal(shape) - daily**2 / 2, axis=-1)


def split(rng: np.random.Generator, value: Floats, year: NDArray[np.int64], counts: NDArray[np.int64]) -> NDArray[np.int64]:
    """1, 0 or -1 for every trade. `counts` holds each year's trades that meet the condition, do not, and cannot be told.

    Which ones cannot be told has nothing to do with the value; of the others, the highest meet the condition.
    """
    state = np.full(len(value), -1, dtype=np.int64)
    for y, (on, off, _) in enumerate(counts):
        known = rng.permutation(np.flatnonzero(year == y))[: on + off]
        known = known[np.argsort(value[known])]
        state[known[:off]], state[known[off:]] = 0, 1
    return state


def world(
    rng: np.random.Generator, own: float, theme: float, per_year: tuple[int, ...] = PER_YEAR
) -> tuple[Floats, Floats, NDArray[np.int64], NDArray[np.int64], dict[str, Bools], dict[str, Floats]]:
    """Every trade's money from the stock and from 0050, its year and month, which trades meet each condition, and how hot each was."""
    days = PAST + len(PER_YEAR) * SESSIONS + HORIZON + 1
    grown = np.log(FUND / COST_FUND) / HORIZON * np.arange(days)
    market = walk(rng, MARKET_VOL, (days,)) + grown
    strong, industry = walk(rng, STRONG_VOL, (days,)), walk(rng, theme, (INDUSTRIES, days))
    stock = walk(rng, own, (INDUSTRIES, STOCKS, days))

    level = np.exp(market)
    total = np.concatenate(([0.0], np.cumsum(level)))
    average = np.full(days, np.nan)
    average[199:] = (total[200:] - total[:-200]) / 200
    past_market = np.zeros(days)
    past_market[120:] = (market[120:] - market[:-120]) / (MARKET_VOL * np.sqrt(120 / SESSIONS))
    past_industry = np.zeros((INDUSTRIES, days))
    past_industry[:, 120:] = (industry[:, 120:] - industry[:, :-120]) / (theme * np.sqrt(120 / SESSIONS))

    t0s, groups = [], []
    for year, count in enumerate(per_year):
        span = np.arange(PAST + year * SESSIONS, PAST + (year + 1) * SESSIONS)
        weight = np.exp(past_market[span] + past_industry[:, span])
        cell = rng.choice(weight.size, count, p=(weight / weight.sum()).ravel())
        groups.append(cell // SESSIONS)
        t0s.append(span[cell % SESSIONS])
    t0, group = np.concatenate(t0s), np.concatenate(groups)
    code = rng.integers(0, STOCKS, len(t0))
    end = t0 + HORIZON
    fund = COST_FUND * np.exp(market[end] - market[t0])
    drift = np.log(HOLD / COST_HOLD) - (grown[end] - grown[t0])  # the stock follows 0050's ups and downs, not its average
    moves = market[end] - market[t0] + strong[end] - strong[t0] + industry[group, end] - industry[group, t0] + stock[group, code, end] - stock[group, code, t0]
    hold = COST_HOLD * np.exp(moves + drift)
    session, heat = t0 - PAST, past_industry[group, t0]
    conditions = {"0050 up": level[t0] > average[t0], "industry strong": heat > 0.75, "industry very strong": heat > 1.5}
    return hold, fund, session // SESSIONS, session // 21, conditions, {"hot": heat, "up": level[t0] / average[t0]}


def passes(excess: Floats, years: NDArray[np.int64]) -> bool:
    """The draft's rule for one group; its best year is the one that adds the most in total."""
    if len(excess) <= 10 or excess.mean() <= 0 or np.sort(excess)[:-10].mean() <= 0:
        return False
    best = np.bincount(years, weights=excess, minlength=len(PER_YEAR)).argmax()
    rest = excess[years != best]
    return bool(len(rest) and rest.mean() > 0)


def same_month(excess: Floats, month: NDArray[np.int64], group: Bools) -> float | None:
    """Group minus the other CORE trades of the same month, weighted by the group's trades; None where no month has both."""
    if group.all() or not group.any():
        return None
    size = int(month.max()) + 1
    inside, outside = np.bincount(month[group], minlength=size), np.bincount(month[~group], minlength=size)
    both = (inside > 0) & (outside > 0)
    if not both.any():
        return None
    a = np.bincount(month[group], weights=excess[group], minlength=size)[both] / inside[both]
    b = np.bincount(month[~group], weights=excess[~group], minlength=size)[both] / outside[both]
    return float(np.average(a - b, weights=inside[both]))


def luck_alone(known: Mapping[str, Any], worlds: int = WORLDS) -> dict[str, Any]:
    """`known` is the count's report. The middle nine tenths of worlds in points, the wider end of both scenarios.

    A gap that cannot be made, because a group has no trades or no month has both, is None and stops nothing.
    """
    first, last = 2011, 2010 + len(PER_YEAR)

    def yearly(condition: str) -> NDArray[np.int64]:
        counts = [known[condition][name]["comparable_by_year"] for name in ("on", "off", "unknown")]
        if beyond := sorted({y for part in counts for y in part if not first <= int(y) <= last}):
            raise ValueError(f"trades outside {first} to {last}: {beyond}")
        return np.array([[part.get(str(y), 0) for part in counts] for y in range(first, last + 1)], dtype=np.int64)

    real = {condition: yearly(condition) for condition in ("hot", "up")}
    totals = real["hot"].sum(axis=1)
    if (totals != real["up"].sum(axis=1)).any():
        raise ValueError("the two conditions are not about the same trades")
    ends: dict[str, dict[str, list[tuple[float, float]]]] = {"hot": {"on_minus_off": [], "same_month": []}, "up": {"on_minus_off": []}}
    passed: dict[str, dict[str, float]] = {}
    for label, (own, theme) in SCENARIOS.items():
        rng = np.random.default_rng(SEED)
        found: dict[tuple[str, str], list[float]] = {}
        rule: list[list[bool]] = []
        for _ in range(worlds):
            hold, fund, year, month, _, value = world(rng, own, theme, tuple(int(n) for n in totals))
            excess = hold - fund
            excess += KNOWN - excess.mean()
            state = {name: split(rng, value[name], year, counts) for name, counts in real.items()}
            for name, group in state.items():
                if (group == 1).any() and (group == 0).any():
                    found.setdefault((name, "on_minus_off"), []).append(float(excess[group == 1].mean() - excess[group == 0].mean()))
            on, told = state["hot"] == 1, state["hot"] >= 0
            gap = same_month(excess[told], month[told], on[told])
            if gap is None:
                continue
            found.setdefault(("hot", "same_month"), []).append(gap)
            rule.append([passes(excess[on] + true * (1 - on.mean()), year[on]) and gap + true > 0 for true in GAPS])
        for (name, what), values in found.items():
            ends[name][what].append((100 * float(np.quantile(values, 0.05)), 100 * float(np.quantile(values, 0.95))))
        if rule:
            passed[label] = {f"{100 * true:.0f} points": float(rate) for true, rate in zip(GAPS, np.mean(rule, axis=0), strict=True)}
    wide = {
        name: {what: [min(low for low, _ in pairs), max(high for _, high in pairs)] if pairs else None for what, pairs in whats.items()}
        for name, whats in ends.items()
    }
    return {**wide, "rule_passes_with_a_true_gap_of": passed or None, "worlds": worlds, "comparable_trades": int(totals.sum())}


def with_real_shares(counts: Path, out: Path) -> dict[str, Any]:
    counted = json.loads(counts.read_text(encoding="utf-8"))
    found = {"run_id": counted["run_id"], **luck_alone(counted["known"])}
    out.write_text(json.dumps(found, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--counts", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if (args.counts is None) != (args.out is None):
        parser.error("--counts and --out go together")
    if args.counts is not None:
        print(json.dumps(with_real_shares(args.counts, args.out), ensure_ascii=False, indent=2))
        return
    for label, (own, theme) in SCENARIOS.items():
        rng = np.random.default_rng(SEED)
        share: dict[str, list[float]] = {}
        luck: dict[str, list[float]] = {}
        passed: dict[str, list[list[bool]]] = {}
        quantiles, yearly = [], []
        for _ in range(WORLDS):
            hold, fund, year, month, conditions, _ = world(rng, own, theme)
            quantiles.append(np.quantile(hold - 1, (0.1, 0.5, 0.9)))
            yearly.append(np.std([hold[year == y].mean() for y in range(len(PER_YEAR))]))
            excess = hold - fund
            excess += KNOWN - excess.mean()
            for name, group in conditions.items():
                part, within = float(group.mean()), name != "0050 up"
                share.setdefault(name, []).append(part)
                luck.setdefault(f"{name}, against all CORE", []).append(float(excess[group].mean()) - KNOWN)
                month_gap = (same_month(excess, month, group) or 0.0) if within else 0.0
                if within:
                    luck.setdefault(f"{name}, against the others of the same month", []).append(month_gap)
                row = [passes(excess[group] + gap * (1 - part), year[group]) and (not within or month_gap + gap > 0) for gap in GAPS]
                passed.setdefault(name, []).append(row)
        low, middle, high = 100 * np.mean(quantiles, axis=0)
        print(f"{label}: one trade p10 {low:+.0f}, median {middle:+.0f}, p90 {high:+.0f}; yearly averages spread {100 * np.mean(yearly):.0f}")
        for name, values in luck.items():
            print(f"  luck alone, {name}: middle 90% of worlds {100 * np.quantile(values, 0.05):+.1f} to {100 * np.quantile(values, 0.95):+.1f}")
        for name, rows in passed.items():
            rates = ", ".join(f"{100 * gap:.0f} points {rate:.0%}" for gap, rate in zip(GAPS, np.mean(rows, axis=0), strict=True))
            print(f"  {name}, {np.mean(share[name]):.0%} of trades; rule passes with a true gap of {rates}")


if __name__ == "__main__":
    main()
