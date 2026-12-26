"""Invented LP events and what the registered comparison makes of them, for calibration and tests (`lp-support.v1`).

Everything here is random numbers; no price is read. `history` makes one invented history in the columns that
`lp_support_model_v1.compare` takes, `one_history` runs the study's own order on it (minimum counts, unknown shares,
lists, gaps), and `summarize` counts over many. The worlds and limits of the preregistration's calibration are in the
task's `calibrate.py` and `calibration.md`.

What the invented world contains (all sizes are in the log-odds of "up first"):

- ups and downs depend on the past 60-day return in a bent way, and the rulers' distances are tied to that return;
- shocks that belong to the 120 sessions after t0, so events close in time share them, across a year's end too: one hits
  every stock (`shock`), one (`tilt`) makes the rulers' cells right in some periods and wrong in others, zero on average;
- each stock is a little better or worse for good;
- `effect`: how much the rulers' cells really help.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from statistics import NormalDist
from typing import Any

import numpy as np
import pandas as pd

from research_core import lp_support_model_v1 as model
from research_core.lei_bottom_v1 import DOWN, HORIZON, UNDECIDED, UNKNOWN, UP

SESSIONS = 245  # a year
FIRST_T0 = SESSIONS  # 2011
LAST_T0 = 16 * SESSIONS + 72  # April 2026
FIRST_SESSION = {year: (year - 2010) * SESSIONS for year in range(2010, 2027)}
UP_CUTS = tuple(NormalDist().inv_cdf(q) for q in (0.20, 0.35, 0.55, 0.65))
DOWN_CUTS = tuple(NormalDist().inv_cdf(q) for q in (0.10, 0.35, 0.75, 0.95))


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


def one_history(job: tuple[int, dict[str, Any], int]) -> dict[str, Any]:
    """The registered order on one history, reduced to what the calibration counts; `stopped` when it never got to a gap."""
    seed, world, rounds = job
    events = history(seed, **world)
    size = int(np.count_nonzero(events["year"].to_numpy() >= model.FIRST_SCORED))
    if model.size_problems(events):  # the counting step closes both rulers, and no outcome is read
        return {"scored": size, "stopped": "minimum counts"}
    result = model.compare(events, FIRST_SESSION, rounds=rounds, seed=seed + 1)
    if result["stopped"]:
        return {"scored": size, "stopped": "unknown share or nothing to learn"}
    main = result["main"]
    scored = events["year"].ge(model.FIRST_SCORED).to_numpy()
    now, lists = events.loc[scored], result["lists"].loc[scored]
    # what each list is truly worth: the same gap with every outcome replaced by its lasting chance
    worth = np.where(now["kind"].isin((UP, DOWN)), now["lasting"] - lists["p_base"], np.nan)
    true_gap = {r: model.gap(now["month"], lists[f"pick_{r}"], worth) for r in model.RULERS}
    return {
        "headline": result["headline"],
        "scored": size,
        "stopped": "",
        "rejected": any(model.holm([main[r].p for r in model.RULERS])),
        **{
            r: {"verdict": main[r].verdict, "gap": main[r].estimate, "low": main[r].low, "high": main[r].high, "p": main[r].p, "true": true_gap[r]}
            for r in model.RULERS
        },
    }


def _rate(hits: Sequence[bool]) -> float | None:
    return round(sum(hits) / len(hits), 4) if hits else None


def _middle(values: Sequence[float]) -> float | None:
    return round(float(np.median(values)), 5) if values else None


def summarize(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Shares over all histories, stopped ones included, except where `of` names a smaller number.

    Holm's share is over the histories where at least one ruler could be judged and so had a p of its own.
    """
    n, tested = len(rows), [row for row in rows if not row["stopped"]]
    with_p = [row for row in tested if any(row[r]["verdict"] != "undeterminable" for r in model.RULERS)]
    rulers: dict[str, Any] = {}
    for r in model.RULERS:
        judged = [row[r] for row in tested if row[r]["verdict"] != "undeterminable"]
        good = [one for one in judged if one["true"] >= model.MIN_GAP]
        near = [one for one in good if one["true"] < model.MIN_GAP + 0.01]
        rulers[r] = {
            **{v: round(sum(row[r]["verdict"] == v for row in tested) / n, 4) for v in ("helpful", "excluded", "uncertain")},
            "undeterminable_or_stopped": round(1 - len(judged) / n, 4),
            "judged": {
                "of": len(judged),
                "median_gap": _middle([one["gap"] for one in judged]),
                "median_true_gap": _middle([one["true"] for one in judged]),
                "median_half_range": _middle([(one["high"] - one["low"]) / 2 for one in judged]),
                "range_ends_below_the_lists_true_gap": _rate([one["high"] < one["true"] for one in judged]),
                "range_starts_above_the_lists_true_gap": _rate([one["low"] > one["true"] for one in judged]),
                "excluded": _rate([one["verdict"] == "excluded" for one in judged]),
            },
            "excluded_when_the_list_is_worth_3_points_or_more": {"of": len(good), "rate": _rate([one["verdict"] == "excluded" for one in good])},
            "excluded_when_the_list_is_worth_3_to_4_points": {"of": len(near), "rate": _rate([one["verdict"] == "excluded" for one in near])},
        }
    helpful = sum(any(row[r]["verdict"] == "helpful" for r in model.RULERS) for row in tested) / n
    return {
        "histories": n,
        "median_scored_events": int(np.median([row["scored"] for row in rows])),
        "stopped": {why: sum(row["stopped"] == why for row in rows) for why in sorted({row["stopped"] for row in rows} - {""})},
        "any_helpful": round(helpful, 4),
        "any_helpful_plus_simulation_error": round(helpful + 1.645 * math.sqrt(helpful * (1 - helpful) / n), 4),
        "holm_rejects": {"of": len(with_p), "rate": _rate([row["rejected"] for row in with_p]), "histories_without_a_test": n - len(with_p)},
        "headlines": {
            **{h: round(sum(row["headline"] == h for row in tested) / n, 4) for h in (*model.SENTENCES, "not_supported", "undetermined")},
            "stopped_before_a_headline": round(1 - len(tested) / n, 4),
        },
        "rulers": rulers,
    }


def rounds_check(few: Sequence[dict[str, Any]], many: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The same histories with 1,000 and with the study's 10,000 rounds: how far the range, p and the answers move."""
    pairs = [(a[r], b[r]) for a, b in zip(few, many, strict=True) if not a["stopped"] and not b["stopped"] for r in model.RULERS]
    pairs = [(a, b) for a, b in pairs if "undeterminable" not in (a["verdict"], b["verdict"])]
    ends = np.array([[abs(a[k] - b[k]) for k in ("low", "high")] for a, b in pairs])
    small = [abs(a["p"] - b["p"]) for a, b in pairs if b["p"] < 0.1]
    return {
        "histories": len(few),
        "rulers_compared": len(pairs),
        "range_end_moves": {"median": round(float(np.median(ends)), 5), "largest": round(float(ends.max()), 5)},
        "mean_signed_move_of_the_upper_end": round(float(np.mean([a["high"] - b["high"] for a, b in pairs])), 5),
        "p_moves_when_p_is_under_0.1": {"of": len(small), "median": _middle(small), "largest": round(max(small), 5) if small else None},
        "verdicts_that_differ": sum(a["verdict"] != b["verdict"] for a, b in pairs),
        "headlines_that_differ": sum(a.get("headline") != b.get("headline") for a, b in zip(few, many, strict=True)),
    }
