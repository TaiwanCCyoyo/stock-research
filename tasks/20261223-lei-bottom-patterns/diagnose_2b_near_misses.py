"""Which single rule stops each near miss of the bottom 2B main version (card v0.3), on the 20 example stocks.

The stocks are the first chunk that `scripts/pattern_example_charts.py --group lei-source` scans with its
defaults (seed 20261105, 200 random codes, chunks of 20): the scan behind the "620 near misses" of the
v0.3 example page (PR #218). Only shapes are described: every number comes from the detector's own
records (`two_b_source.near_misses` and `scan`), which read nothing after each record's decision day.
No price after a decision day, no return and no outcome is read; no rule or threshold is changed.

One-off diagnostic runner of this study, kept apart from WP1 (record: `diagnostics/2b-near-misses.md`).
Writes `summary.json` and `records.csv` to `--out` (a new, empty folder).
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import subprocess
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core.lei_bottom_counts_v1 import Period
from research_core.lei_bottom_v1 import COOLDOWN
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import read_adjusted_daily
from research_core.momentum_only_v1 import CUTOFF, pr17_calendar, pr17_codes
from research_core.pattern_example_charts_v1 import SEED
from research_core.patterns.indicator_frame_v1 import detector_frame
from research_core.patterns.lei_v1 import two_b_source
from research_core.patterns.lei_v1.legs import Legs
from research_core.patterns.lei_v1.structure import find_structures
from research_core.patterns.scan_contract_v1 import Bars

LOGGER = logging.getLogger(__name__)
SIDE = "bottom"
SUBTYPE = two_b_source.subtype_id(SIDE, "main")
MAX_CODES = 200  # `DEFAULT_MAX_CODES["lei-source"]`
CHUNK = 20  # `scan_pools` default; the full example run stopped after its first chunk
RULES = ("rebound", "bc_window", "b_reverse_wave", "no_prior_move", "swing_too_large", "c_not_landmark", "reclaim_window")
MEASURES = ("b_to_cross", "cross_to_c", "cross_to_c_confirm", "cross_to_reclaim", "a_to_c", "swing_ratio", "rebound_atr", "prior_atr", "prior_sessions")
FIELDS = ("code", "date", "decision_day", "kind", "failed_rule", "b_state", "a_x", "a_z", "b", "cross", "c_x", "c_z", "reclaim", *MEASURES)

NOTES = (
    "Session counts are bar positions on the common calendar; a near miss never has a missing bar between A and C.",
    "cross_to_c_confirm and cross_to_reclaim are only looked for within 3 sessions after the cross (the rule's own window);"
    " a missing value means 'not within 3', and nothing later was read.",
    "cooled_per_rule: each rule's own near-miss days, per stock, earliest first, each more than 120 sessions after the last kept one;"
    " cooled_one_stream: the same over all near-miss days of a stock, the most recent A standing for a day with several.",
    "These cooled counts are this diagnostic's own proxy: near-miss days only, no eligibility filter."
    " `totals` and `by_rule` cover 2010-01-04..2026-10-12; `sample_window_only` keeps mission V1's sample window"
    " (first session of 2011 to the last t0 whose 120-session window fits) but still has no eligibility filter,"
    " so neither can be set beside WP1's event counts.",
    "no_prior_move records have no prior leg, so they have no swing ratio, prior height or prior length.",
)


def example_codes(seed: int = SEED) -> list[str]:
    """The 20 codes the default lei-source example scan reads first, in its order."""
    codes = pr17_codes()
    codes = [codes[int(i)] for i in np.random.default_rng([seed, 2]).permutation(len(codes))][:MAX_CODES]
    order = [codes[int(i)] for i in np.random.default_rng(seed).permutation(len(codes))]
    return order[:CHUNK]


def _iso(dates: pd.DatetimeIndex, day: int) -> str:
    return cast(pd.Timestamp, dates[day]).date().isoformat()


def _int(details: dict[str, Any], key: str) -> int | None:
    value = details.get(key)
    return None if value is None else int(value)


def _gap(later: int | None, earlier: int | None) -> int | None:
    return None if later is None or earlier is None else later - earlier


def record(code: str, dates: pd.DatetimeIndex, day: int, kind: str, failed: str | None, details: dict[str, Any]) -> dict[str, Any]:
    """One row of shape facts, all known at the record's decision day (session counts on the common calendar)."""
    b, cross, c_x, c_z, reclaim = (_int(details, k) for k in ("b", "cross", "c_x", "c_z", "reclaim"))
    a_x = _int(details, "a_x")
    return {
        "code": code,
        "date": _iso(dates, day),
        "decision_day": day,
        "kind": kind,
        "failed_rule": failed or "",
        "b_state": details.get("b_state"),
        "a_x": a_x,
        "a_z": _int(details, "a_z"),
        "b": b,
        "cross": cross,
        "c_x": c_x,
        "c_z": c_z,
        "reclaim": reclaim,
        "b_to_cross": _gap(cross, b),
        "cross_to_c": _gap(c_x, cross),
        "cross_to_c_confirm": _gap(c_z, cross),
        "cross_to_reclaim": _gap(reclaim, cross),
        "a_to_c": _gap(c_x, a_x),
        "swing_ratio": details.get("swing_ratio"),
        "rebound_atr": details.get("rebound_atr"),
        "prior_atr": details.get("prior_atr"),
        "prior_sessions": details.get("prior_sessions"),
    }


def scan_stock(code: str, frame: pd.DataFrame) -> list[dict[str, Any]]:
    bars = Bars.from_frame(frame)
    structures = find_structures(bars)
    legs = Legs(bars, structures)
    dates = pd.DatetimeIndex(frame.index)
    rows = [
        record(code, dates, miss.decision_day, "near_miss", miss.failed_rule, dict(miss.details))
        for miss in two_b_source.near_misses(bars, SIDE, structures, legs)
        if miss.subtype_id == SUBTYPE
    ]
    rows += [record(code, dates, e.t0, "hit", None, dict(e.details)) for e in two_b_source.scan(bars, SIDE, structures, legs).events if e.subtype_id == SUBTYPE]
    return rows


def cooled(days: Iterable[int]) -> list[int]:
    """Earliest first, each kept day more than COOLDOWN sessions after the last kept one (mission V1's rule)."""
    kept: list[int] = []
    for day in sorted(set(days)):
        if not kept or day - kept[-1] > COOLDOWN:
            kept.append(day)
    return kept


def quantiles(values: Sequence[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    v = np.asarray(values, dtype=float)
    q = np.percentile(v, [0, 25, 50, 75, 100])
    return {"n": len(v), "min": float(q[0]), "p25": float(q[1]), "median": float(q[2]), "p75": float(q[3]), "max": float(q[4])}


DAY_MEASURES = ("b_to_cross", "cross_to_c", "cross_to_c_confirm", "cross_to_reclaim")


def describe(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Quartiles of every measure; for the session counts also every value with its count ("none": not within the window)."""
    out: dict[str, Any] = {}
    for name in MEASURES:
        values = [float(r[name]) for r in rows if r[name] is not None]
        out[name] = {**quantiles(values), "missing": sum(r[name] is None for r in rows)}
        if name in DAY_MEASURES:
            tally = Counter("none" if r[name] is None else str(int(r[name])) for r in rows)
            out[name]["values"] = dict(sorted(tally.items(), key=lambda kv: (kv[0] == "none", int(kv[0]) if kv[0] != "none" else 0)))
    return out


def counts(rows: list[dict[str, Any]], per_rule_cooled: dict[str, int], stream_rules: Counter[str]) -> dict[str, Any]:
    by_rule: dict[str, Any] = {}
    for rule in RULES:
        mine = [r for r in rows if r["failed_rule"] == rule]
        by_rule[rule] = {
            "records": len(mine),
            "stock_days": len({(r["code"], r["decision_day"]) for r in mine}),
            "stocks": len({r["code"] for r in mine}),
            "cooled_per_rule": per_rule_cooled.get(rule, 0),
            "cooled_one_stream": stream_rules.get(rule, 0),
        }
    return by_rule


def cooled_counts(misses: list[dict[str, Any]]) -> tuple[dict[str, int], Counter[str], int]:
    """(per-rule cooled days, rule of each one-stream cooled day, one-stream cooled days), per stock."""
    per_rule_cooled: dict[str, int] = {}
    by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in misses:
        by_code[r["code"]].append(r)
    stream_rules: Counter[str] = Counter()
    stream_days = 0
    for mine in by_code.values():
        for rule in RULES:
            per_rule_cooled[rule] = per_rule_cooled.get(rule, 0) + len(cooled(r["decision_day"] for r in mine if r["failed_rule"] == rule))
        for day in cooled(r["decision_day"] for r in mine):
            stream_days += 1
            same_day = [r for r in mine if r["decision_day"] == day]
            # several A's on one day: the most recent A stands for the day, as in the detector's own scan
            stream_rules[max(same_day, key=lambda r: (r["a_z"], r["a_x"]))["failed_rule"]] += 1
    return per_rule_cooled, stream_rules, stream_days


def summarize(
    rows: list[dict[str, Any]], codes: list[str], generation: str, commit: str, seconds: float, period: Period, dates: pd.DatetimeIndex
) -> dict[str, Any]:
    misses = [r for r in rows if r["kind"] == "near_miss"]
    hits = [r for r in rows if r["kind"] == "hit"]
    unknown = sorted({r["failed_rule"] for r in misses} - set(RULES))
    if unknown:
        raise ValueError(f"unexpected failed rules: {unknown}")
    by_code = {r["code"] for r in misses}
    per_rule_cooled, stream_rules, stream_days = cooled_counts(misses)
    inside = [r for r in misses if period.first <= r["decision_day"] <= period.stop]
    in_per_rule, in_stream_rules, in_stream_days = cooled_counts(inside)
    sample = {
        "first": _iso(dates, period.first),
        "stop": _iso(dates, period.stop),
        "near_miss_records": len(inside),
        "near_miss_cooled_one_stream": in_stream_days,
        "hit_records": sum(period.first <= r["decision_day"] <= period.stop for r in hits),
        "by_rule": {
            rule: {
                "records": sum(r["failed_rule"] == rule for r in inside),
                "cooled_per_rule": in_per_rule.get(rule, 0),
                "cooled_one_stream": in_stream_rules.get(rule, 0),
            }
            for rule in RULES
        },
    }
    window_rules = ("c_not_landmark", "reclaim_window")
    within3 = {
        rule: dict(
            Counter(
                f"C 確認{'有' if r['c_z'] is not None else '沒有'}、站回{'有' if r['reclaim'] is not None else '沒有'}"
                for r in misses
                if r["failed_rule"] == rule
            )
        )
        for rule in window_rules
    }
    return {
        "schema": "lei-bottom-2b-near-miss-diagnostic.v1",
        "subtype": SUBTYPE,
        "generation": generation,
        "price_basis": "reference_factor_adjusted",
        "cutoff": CUTOFF,
        "code_commit_id": commit,
        "seed": SEED,
        "codes": codes,
        "cooldown_sessions": COOLDOWN,
        "wall_seconds": round(seconds, 1),
        "totals": {
            "near_miss_records": len(misses),
            "near_miss_stock_days": len({(r["code"], r["decision_day"]) for r in misses}),
            "near_miss_cooled_one_stream": stream_days,
            "hit_records": len(hits),
            "hit_cooled": sum(len(cooled(r["decision_day"] for r in hits if r["code"] == c)) for c in codes),
            "stocks_with_near_miss": len(by_code),
        },
        "by_rule": counts(misses, per_rule_cooled, stream_rules),
        "sample_window_only": sample,
        "b_state_of_b_reverse_wave": dict(Counter(r["b_state"] for r in misses if r["failed_rule"] == "b_reverse_wave")),
        "b_state_all_near_misses": dict(Counter(r["b_state"] for r in misses)),
        "b_state_hits": dict(Counter(r["b_state"] for r in hits)),
        "within_three_sessions_after_cross": within3,
        "measures": {
            **{rule: describe([r for r in misses if r["failed_rule"] == rule]) for rule in RULES},
            **{
                f"b_reverse_wave/{state}": describe([r for r in misses if r["failed_rule"] == "b_reverse_wave" and r["b_state"] == state])
                for state in ("complete_leg", "landmark_only")
            },
            "all_near_misses": describe(misses),
            "hits": describe(hits),
        },
        "by_year": dict(sorted(Counter(r["date"][:4] for r in misses).items())),
        "notes": list(NOTES),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generation", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    out: Path = args.out
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    out.mkdir(parents=True, exist_ok=True)
    assert_producer_idle()
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    codes = example_codes()
    LOGGER.info("codes=%s generation=%s commit=%s", ",".join(codes), args.generation, commit[:8])
    started = time.monotonic()
    prices, _ = read_adjusted_daily("reference_factor_adjusted", codes=codes, as_of=CUTOFF, calendar=pr17_calendar(), generation=args.generation)
    if set(prices["Code"].astype(str)) != set(codes):
        raise SystemExit("some example codes have no rows in this generation")
    frames = {str(code): rows.drop(columns="Code").set_index("Date") for code, rows in prices.groupby("Code")}
    rows: list[dict[str, Any]] = []
    for i, code in enumerate(codes, 1):
        mine = scan_stock(code, detector_frame(code, frames[code]))
        rows += mine
        LOGGER.info("%d/%d %s near_misses=%d hits=%d", i, len(codes), code, sum(r["kind"] == "near_miss" for r in mine), sum(r["kind"] == "hit" for r in mine))
    calendar = pr17_calendar()
    summary = summarize(rows, codes, args.generation, commit, time.monotonic() - started, Period.of(calendar), calendar)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (out / "records.csv").open("w", newline="", encoding="utf-8") as handle:
        writer: csv.DictWriter[str] = csv.DictWriter(handle, fieldnames=list(FIELDS))
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: (r["kind"], r["code"], r["decision_day"], r["a_x"])))
    LOGGER.info("near misses=%d hits=%d -> %s", summary["totals"]["near_miss_records"], summary["totals"]["hit_records"], out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
