"""Calibration of the registered comparison on invented events: how often does a useless condition look useful?

The acceptable error rates were committed in `calibration.md` before this ran. Every history is random numbers; no price
is read. One history has about 1,900 stocks and 23,000 decided events in the scored years; an event has the eight
baseline inputs, the cells of both rulers and an outcome drawn from a known chance, so what is true is known.

What the invented world contains (all sizes are in the log-odds of "up first"):

- ups and downs depend on the past 60-day return in a bent way, and the rulers' distances are tied to that return;
- shocks that belong to the 120 sessions after t0, so events close in time share them, across a year's end too: one hits
  every stock, one (`tilt`) makes the rulers' cells right in some periods and wrong in others, zero on average;
- each stock is a little better or worse for good;
- `effect`: how much the rulers' cells really help.

Usage:
    PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/calibrate.py --scenario all --workers 4 --out <file.json>
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np
import pandas as pd

from research_core import lp_support_model_v1 as model
from research_core.lei_bottom_v1 import DOWN, HORIZON, UNDECIDED, UNKNOWN, UP

HISTORIES = 1_000
ROUNDS = 1_000  # resampling rounds inside one history; the study itself uses 10,000
SEED = 7_000_000  # the final run's own numbers; every trial run used seeds under 100,000
SESSIONS = 245  # a year
FIRST_T0 = SESSIONS  # 2011
LAST_T0 = 16 * SESSIONS + 72  # April 2026
FIRST_SESSION = {year: (year - 2010) * SESSIONS for year in range(2010, 2027)}
UP_CUTS = tuple(NormalDist().inv_cdf(q) for q in (0.20, 0.35, 0.55, 0.65))
DOWN_CUTS = tuple(NormalDist().inv_cdf(q) for q in (0.10, 0.35, 0.75, 0.95))
SCENARIOS: dict[str, dict[str, float | bool]] = {
    "1 useless, tied to past returns": {},
    "2 useless, stocks move together": {"shock": 0.6},
    "3 useless, right in some years and wrong in others": {"shock": 0.3, "tilt": 0.35},
    "3b the same, stronger": {"shock": 0.3, "tilt": 0.6},
    "4 useless, nearly every event in the same cells": {"ties": True},
    "5 as 3, near the smallest allowed sample": {"shock": 0.3, "tilt": 0.35, "keep": 0.28},
    "6 truly 3 points better": {"shock": 0.3, "tilt": 0.35, "effect": 0.175},
    "6b truly 5 points better": {"shock": 0.3, "tilt": 0.35, "effect": 0.28},
    "4b useless, most scores exactly equal": {"ties": True, "still": 0.7},  # last, so that no other scenario's seeds moved
}


def _score(cells: np.ndarray) -> np.ndarray:
    """One number per event from its three cells, mean 0 and spread 1: near resistance bad, near support good."""
    raw = (cells[:, 0] - 2.0) / 1.4 + 0.6 * (2.0 - cells[:, 1]) + 1.5 * cells[:, 2]
    spread = float(raw.std())
    return (raw - raw.mean()) / (spread if spread > 0 else 1.0)


def history(
    seed: int, *, stocks: int = 1_900, shock: float = 0.0, tilt: float = 0.0, effect: float = 0.0, ties: bool = False, still: float = 0.0, keep: float = 1.0
) -> pd.DataFrame:
    """One invented history in the model's own columns, plus `lasting`: the chance of up first averaged over the passing shocks."""
    rng = np.random.default_rng(seed)
    start = np.where(rng.random(stocks) < 0.7, FIRST_T0, rng.integers(FIRST_T0, LAST_T0 - 300, stocks))
    end = np.where(rng.random(stocks) < 0.85, LAST_T0, rng.integers(3 * SESSIONS, LAST_T0, stocks))
    waits = HORIZON + 1 + rng.geometric(1 / 70, (stocks, 30))
    waits[:, 0] -= HORIZON + 1
    days = start[:, None] + np.cumsum(waits, axis=1)
    stock, column = np.nonzero(days <= end[:, None])
    t0 = days[stock, column]
    kept = rng.random(len(t0)) < keep
    stock, t0 = stock[kept], t0[kept]
    n = len(t0)
    steps = rng.standard_normal((3, LAST_T0 + HORIZON + 10))
    path = np.concatenate([np.zeros((3, 1)), np.cumsum(steps, axis=1)], axis=1)
    after = (path[:, t0 + HORIZON + 1] - path[:, t0 + 1]) / math.sqrt(HORIZON)
    z = rng.standard_normal((n, 7))
    quiet = rng.random(n) < still if still else np.zeros(n, dtype=bool)  # events that share every baseline input
    z[quiet] = 0.0
    ret60 = z[:, 1]
    ret20, dd120 = 0.6 * ret60 + 0.8 * z[:, 0], 0.6 * ret60 + 0.8 * z[:, 2]
    past_market = (path[2, t0 + 1] - path[2, t0 - 59]) / math.sqrt(60)
    base = (ret20, ret60, dd120, z[:, 3], z[:, 4], 0.7 * ret60 + 0.71 * z[:, 5], np.exp(0.4 * z[:, 6]), np.where(quiet, 0.0, past_market))
    e = rng.standard_normal((n, 6))
    # price_up follows the past returns with correlation 0.8, price_down 0.56; the volume ruler repeats 0.45 of the price ruler
    own = (0.8 * (ret60 + dd120) / math.sqrt(3.2) + 0.6 * e[:, 0], 0.56 * ret60 + 0.83 * e[:, 1], e[:, 2])
    other = tuple(0.45 * a + 0.893 * b for a, b in zip(own, e.T[3:], strict=True))
    rulers = {}
    for name, (up, down, on) in (("price", own), ("volume", other)):
        if ties:  # nearly always the same cells
            rulers[name] = np.column_stack([np.where(up > 2, 0, 4), np.full(n, 2), (on > 1.9).astype(int)])
        else:
            rulers[name] = np.column_stack([np.searchsorted(UP_CUTS, up), np.searchsorted(DOWN_CUTS, down), (on > 0.13).astype(int)])
    both = 0.7 * (_score(rulers["price"]) + _score(rulers["volume"]))
    lasting = 0.1 + 0.45 * (np.abs(ret60) - 0.8) + 0.15 * dd120 + effect * both + 0.1 * rng.standard_normal(stocks)[stock]
    chance = 1 / (1 + np.exp(-(lasting + (shock * after[0] + tilt * after[1] * both))))
    nodes, weights = np.polynomial.hermite_e.hermegauss(7)
    passing = np.sqrt(shock**2 + (tilt * both) ** 2)
    averaged = sum(w / math.sqrt(2 * math.pi) / (1 + np.exp(-(lasting + x * passing))) for x, w in zip(nodes, weights, strict=True))
    luck = rng.random(n)
    kind = np.where(luck < 0.04, UNDECIDED, np.where(luck > 0.98, UNKNOWN, np.where(rng.random(n) < chance, UP, DOWN)))
    year = 2010 + t0 // SESSIONS
    month = year * 100 + np.minimum(t0 % SESSIONS * 12 // SESSIONS + 1, 12)
    events = pd.DataFrame({"code": stock.astype(str), "t0": t0, "year": year, "month": month, "kind": kind, "lasting": averaged})
    for name, values in zip(model.BASELINE, base, strict=True):
        events[name] = values
    for name, columns in model.RULERS.items():
        events[list(columns)] = rulers[name]
    return events


def one_history(job: tuple[int, dict[str, Any]]) -> dict[str, Any]:
    """The registered comparison on one history, reduced to what the calibration counts."""
    seed, world = job
    events = history(seed, **world)
    result = model.compare(events, FIRST_SESSION, rounds=ROUNDS, seed=seed + 1)
    main = result["main"]
    scored = events["year"].ge(model.FIRST_SCORED).to_numpy()
    now, lists = events.loc[scored], result["lists"].loc[scored]
    # what each list is truly worth: the same gap with every outcome replaced by its lasting chance
    worth = np.where(now["kind"].isin((UP, DOWN)), now["lasting"] - lists["p_base"], np.nan)
    true_gap = {r: model.gap(now["month"], lists[f"pick_{r}"], worth) for r in model.RULERS}
    return {
        "headline": result["headline"],
        "scored": int(scored.sum()),
        "small": bool(model.size_problems(events)),
        "rejected": any(model.holm([main[r].p for r in model.RULERS])),
        **{r: {"verdict": main[r].verdict, "gap": main[r].estimate, "low": main[r].low, "high": main[r].high, "true": true_gap[r]} for r in model.RULERS},
    }


def summarize(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)

    def rate(hits: Sequence[bool]) -> float:
        return round(sum(hits) / n, 4)

    rulers = {}
    for r in model.RULERS:
        gaps = np.array([row[r]["gap"] for row in rows], dtype=np.float64)
        true = np.array([row[r]["true"] for row in rows], dtype=np.float64)
        width = np.array([row[r]["high"] - row[r]["low"] for row in rows], dtype=np.float64)
        rulers[r] = {
            **{v: rate([row[r]["verdict"] == v for row in rows]) for v in ("helpful", "excluded", "uncertain", "undeterminable")},
            "mean_gap": round(float(np.nanmean(gaps)), 5) if np.isfinite(gaps).any() else None,
            "mean_true_gap": round(float(np.nanmean(true)), 5) if np.isfinite(true).any() else None,
            "range_ends_below_the_lists_true_gap": rate([row[r]["high"] < row[r]["true"] for row in rows]),
            "range_starts_above_the_lists_true_gap": rate([row[r]["low"] > row[r]["true"] for row in rows]),
            "spread_of_gap": round(float(np.nanstd(gaps)), 5) if np.isfinite(gaps).any() else None,
            "median_half_range": round(float(np.nanmedian(width)) / 2, 5) if np.isfinite(width).any() else None,
        }
    helpful = rate([any(row[r]["verdict"] == "helpful" for r in model.RULERS) for row in rows])
    return {
        "histories": n,
        "median_scored_events": int(np.median([row["scored"] for row in rows])),
        "below_minimum_counts": rate([row["small"] for row in rows]),
        "any_helpful": helpful,
        "any_helpful_plus_simulation_error": round(helpful + 1.645 * math.sqrt(helpful * (1 - helpful) / n), 4),
        "holm_rejects": rate([row["rejected"] for row in rows]),
        "headlines": {h: rate([row["headline"] == h for row in rows]) for h in (*model.SENTENCES, "not_supported", "undetermined")},
        "rulers": rulers,
    }


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", choices=("all", *(name.split()[0] for name in SCENARIOS)), nargs="+", default=["all"])
    parser.add_argument("--histories", type=int, default=HISTORIES)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    found: dict[str, Any] = json.loads(args.out.read_text(encoding="utf-8")) if args.out.is_file() else {}
    with ProcessPoolExecutor(args.workers) as pool:
        for number, (name, world) in enumerate(SCENARIOS.items()):
            if "all" not in args.scenario and name.split()[0] not in args.scenario:
                continue
            jobs = [(args.seed + number * 100_000 + 2 * i, world) for i in range(args.histories)]
            found[name] = {"world": world, "first_seed": jobs[0][0], **summarize(list(pool.map(one_history, jobs, chunksize=4)))}
            args.out.write_text(json.dumps(found, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
            print(name, json.dumps(found[name], ensure_ascii=False), file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
