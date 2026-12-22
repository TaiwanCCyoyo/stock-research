"""WP2 of `ma-bull-terrain.v1`: label the WP1 events, one trade each, and score V3-V6 as preregistered.

Mission `tasks/20261221-ma-bull-terrain/mission.md` V2-V9, card section 5. Two stages:

- Stage A, per stock (`stock_outcomes`): rebuild the WP1 event rows from the same generation and the
  industry mapping WP1 saved, and stop unless they equal WP1's rows exactly (`EventMismatch`); then,
  for every main-sample event, the V2 outcome (`label_outcome`), the V6 trade (`trade`, and
  `stopped_returns` for a stopped event that was entered) and the descriptions the mission asks for
  (non-valid days before the decision by reason, whether `Q` differs from SMA60 in the window, how long
  the bull alignment lasts, 60- and 120-session returns).
- Stage B, pooled (`score_family` and the description helpers): the P, X, W and S families with the
  V4 gate, Holm per family, the two halves and `verdict`; the rolling Brier; V6 trade flows and the
  excess differences against G0; the two sensitivities (stopped events out, events with a missing day
  before the decision out) on the P family. Every family uses the same two-way stock x year bootstrap
  (`bootstrap_many`: the draws of `ma_bull_terrain_v1.bootstrap`, one fit per round for all estimates
  of a family).

Agent defaults (card section 5; may be changed by review before any outcome is read):

- A non-valid day is suspended (`DAY_SUSPENDED`) when the official row exists (its `quality_reason`
  does not say `missing_official_quote`) and its volume is zero (`volume_status == "zero"`); every
  other non-valid day is missing (`DAY_MISSING`). Validity itself is `prepared_valid`'s, as in WP1.
- W family: `verdict` with direction +1, so `helpful` is reported as higher and `reverse` as lower.
- S family: a Holm-rejected item is a V7 confirmation candidate only when the four cells (both sides
  of the contrast, both subgroup levels) each meet the V4 minimum (`gate_side`); otherwise it is
  reported with the reason. This writes down the review decision of 2026-12-22 that the P3 non-bull
  G2 cell (150 events, 5 years) is reported but not a candidate.
- `q_differs`: on some valid day from t0 to the decision (undecided: t0+120), `Q` and the
  `technical-daily.v1` SMA60 differ beyond 1e-9 relative, or SMA60 is missing.
- `bull_days`: consecutive sessions from t0 with SMA5 > SMA10 > SMA20 > SMA60 (all four known), t0
  included, up to the study's last session.
"""

from __future__ import annotations

import io
import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from pandas.testing import assert_frame_equal

from research_core import ma_bull_terrain_counts_v1 as wp1
from research_core import ma_bull_terrain_v1 as mbt
from research_core import technical_daily_v1 as tech

DEFINITION_ID = "ma-bull-terrain.v1/wp2"
OUTCOME_KINDS = ("up", "down", "undecided", "stopped")
TRADE_STATUSES = ("settled", "no_entry", "decided_before_entry", "unsettled")
LIQUID_TURNOVER = 30_000_000.0  # V6 subset: prior-20-day mean raw turnover >= NT$30m
X_MODELS = {
    "X12": (("A", "S", "R"), {"X1": "A", "X2": "S"}),
    "X34": (("A_price", "S_price", "A", "S"), {"X3": "A", "X4": "S"}),
}
W_NAMES = ("w1", "w2", "w3", "w4")
S_ITEMS = (("S1", "P1", "electronics"), ("S2", "P1", "market_up"), ("S3", "P3", "electronics"), ("S4", "P3", "market_up"))

_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]


class EventMismatch(AssertionError):
    """The rebuilt event rows differ from WP1's; WP2 stops instead of mixing inputs."""


# --- stage A: one stock ---------------------------------------------------------------------------


def day_status(reference: pd.DataFrame, masked: pd.DataFrame) -> NDArray[np.int8]:
    """Valid per `prepared_valid`; else suspended (official row, zero volume) or missing (card 5.1)."""
    valid = masked["Quality"].to_numpy(dtype=bool)
    reason = reference["quality_reason"].astype("string").fillna("") if "quality_reason" in reference else pd.Series("", index=reference.index)
    volume = reference["volume_status"].astype("string").fillna("") if "volume_status" in reference else pd.Series("", index=reference.index)
    row_exists = ~reason.str.contains("missing_official_quote", regex=False).to_numpy(dtype=bool)
    suspended = ~valid & row_exists & volume.eq("zero").to_numpy(dtype=bool)
    return np.where(valid, mbt.DAY_VALID, np.where(suspended, mbt.DAY_SUSPENDED, mbt.DAY_MISSING)).astype(np.int8)


OUTCOME_COLUMNS = (
    "kind",
    "y",
    "decision",
    "label_day",
    "suspended_days",
    "missing_days",
    "q_differs",
    "bull_days",
    "ret60",
    "ret120",
    "trade",
    "entry",
    "exit",
    "net",
    "bench",
    "excess",
    "comparable",
    "holding",
    "drawdown",
    "stopped_close",
    "stopped_zero",
)


def empty_outcomes(event_columns: Sequence[str] | pd.Index) -> pd.DataFrame:
    """The stage-A table with no rows: WP1's event columns, then the outcome columns."""
    return pd.DataFrame(columns=pd.Index([*event_columns, *OUTCOME_COLUMNS]))


def _roundtrip(frame: pd.DataFrame) -> pd.DataFrame:
    buffer = io.BytesIO()
    frame.to_parquet(buffer, index=False)
    buffer.seek(0)
    return pd.read_parquet(buffer)


def check_events(code: str, rebuilt: pd.DataFrame, expected: pd.DataFrame) -> None:
    """Rebuilt event rows must equal WP1's for this code exactly (both read back through parquet)."""
    if not len(rebuilt) and not len(expected):
        return
    a = _roundtrip(rebuilt).reset_index(drop=True)
    b = expected.reset_index(drop=True)
    if list(a.columns) != list(b.columns):
        raise EventMismatch(f"{code}: event columns differ from WP1: {list(a.columns)} vs {list(b.columns)}")
    try:
        assert_frame_equal(a, b, check_exact=True, check_dtype=False)
    except AssertionError as error:
        raise EventMismatch(f"{code}: rebuilt events differ from WP1: {error}") from error


def _aligned(sma: Sequence[_Floats]) -> _Bools:
    with np.errstate(invalid="ignore"):
        s5, s10, s20, s60 = sma
        return np.asarray((s5 > s10) & (s10 > s20) & (s20 > s60))


def bull_days(aligned: _Bools, t0: int, last: int) -> int:
    """Consecutive sessions from t0 (included) on which the four averages stay strictly in order."""
    run = aligned[t0 : last + 1]
    breaks = np.flatnonzero(~run)
    return int(breaks[0]) if len(breaks) else len(run)


def q_differs(q: _Floats, sma60: _Floats, valid: _Bools, t0: int, end: int) -> bool:
    days = np.arange(t0, end + 1)
    days = days[valid[days]]
    qv, sv = q[days], sma60[days]
    with np.errstate(invalid="ignore"):
        apart = ~np.isfinite(sv) | (np.abs(qv - sv) > mbt.REL_TOL * np.abs(qv))
    return bool(apart.any())


def _later_return(bars: mbt.Bars, t0: int, k: int, last: int) -> float:
    d = t0 + k
    if d > last or not bars.valid[d]:
        return math.nan
    return float(bars.close[d] / bars.close[t0] - 1)


def stock_outcomes(
    code: str,
    reference: pd.DataFrame,
    share_factor: pd.Series,
    wp1_rows: pd.DataFrame,
    *,
    industry: str | None,
    bench_close: _Floats,
    bench_valid: _Bools,
    bench_open: _Floats,
    bench_open_valid: _Bools,
    last: int,
) -> pd.DataFrame:
    """Main-sample events of one stock with outcome, trade and descriptions; checks WP1's rows first."""
    rebuilt, _ = wp1.event_rows(code, reference, share_factor, industry=industry, bench_close=bench_close, bench_valid=bench_valid, last=last)
    check_events(code, rebuilt, wp1_rows)  # both empty, or equal row for row
    if not len(rebuilt):
        return empty_outcomes(wp1_rows.columns)
    main = rebuilt.loc[rebuilt["unknown_reason"].isna()].reset_index(drop=True)
    if not len(main):
        return empty_outcomes(rebuilt.columns)
    masked, _ = wp1.prepared_valid(reference)
    status = day_status(reference, masked)
    o, h, lo, c = (masked[name].to_numpy(dtype=np.float64, na_value=np.nan) for name in ("Open", "High", "Low", "Close"))
    bars = mbt.Bars(o, h, lo, c, status)
    q = mbt.outcome_average(bars.close, bars.valid)
    technical = tech.compute_technical(code, masked)[0].set_index("Date")
    sma = [technical[name].to_numpy(dtype=np.float64, na_value=np.nan) for name in wp1.SMAS]
    aligned = _aligned(sma)
    rows: list[dict[str, Any]] = []
    for event in main.to_dict(orient="records"):
        t0, atr0 = int(event["t0"]), float(event["atr0"])
        outcome = mbt.label_outcome(bars, t0, atr0, last, q)
        if outcome.y is None:
            raise AssertionError(f"{code} t0={t0}: a main-sample event has an unknown outcome ({outcome.reason})")
        deal = mbt.trade(bars, outcome, t0, last, bench_open, bench_open_valid)
        stop_close, stop_zero = (math.nan, math.nan)
        if outcome.kind == "stopped" and deal.entry is not None and deal.status != "settled":
            stop_close, stop_zero = mbt.stopped_returns(bars, deal.entry, last)
        end = outcome.decision if outcome.decision is not None else t0 + mbt.HORIZON
        rows.append({
            "kind": outcome.kind,
            "y": int(outcome.y),
            "decision": -1 if outcome.decision is None else int(outcome.decision),
            "label_day": int(cast(int, outcome.label_day)),
            "suspended_days": outcome.suspended,
            "missing_days": outcome.missing,
            "q_differs": q_differs(q, sma[3], bars.valid, t0, end),
            "bull_days": bull_days(aligned, t0, last),
            "ret60": _later_return(bars, t0, 60, last),
            "ret120": _later_return(bars, t0, 120, last),
            "trade": deal.status,
            "entry": -1 if deal.entry is None else int(deal.entry),
            "exit": -1 if deal.exit is None else int(deal.exit),
            "net": deal.net,
            "bench": deal.bench,
            "excess": deal.excess,
            "comparable": deal.comparable,
            "holding": -1 if deal.holding is None else int(deal.holding),
            "drawdown": deal.drawdown,
            "stopped_close": stop_close,
            "stopped_zero": stop_zero,
        })
    out = pd.concat([main, pd.DataFrame(rows)], axis=1)
    if tuple(out.columns[len(main.columns) :]) != OUTCOME_COLUMNS:
        raise AssertionError("outcome columns out of order")
    return out


# --- stage B: bootstrap, families ------------------------------------------------------------------


def bootstrap_many(
    events: pd.DataFrame,
    statistic: Callable[[pd.DataFrame, _Floats], Mapping[str, float]],
    names: Sequence[str],
    rounds: int = mbt.ROUNDS,
    seed: int = mbt.SEED,
    binary: bool = True,
) -> dict[str, _Floats]:
    """`ma_bull_terrain_v1.bootstrap` for several estimates of one fit: the same draws and the same
    per-round rules (no draw, one outcome when `binary`, a fit error or a non-finite value is NaN)."""
    if rounds < 1:
        raise ValueError("a bootstrap needs at least one round")
    y = events["y"].to_numpy(dtype=np.float64) if binary else None
    stock_codes, stock = np.unique(events["code"].astype(str).to_numpy(), return_inverse=True)
    year_values, year = np.unique(events["year"].to_numpy(), return_inverse=True)
    rng = np.random.default_rng(seed)
    out = {name: np.full(rounds, np.nan) for name in names}
    for r in range(rounds):
        sc = np.bincount(rng.integers(0, len(stock_codes), len(stock_codes)), minlength=len(stock_codes))
        yc = np.bincount(rng.integers(0, len(year_values), len(year_values)), minlength=len(year_values))
        w = (sc[stock] * yc[year]).astype(np.float64)
        if w.sum() <= 0:
            continue
        if y is not None and not (w[y == 1].sum() > 0 and w[y == 0].sum() > 0):
            continue
        try:
            values = statistic(events, w)
        except (RuntimeError, np.linalg.LinAlgError):
            continue
        for name in names:
            value = float(values.get(name, math.nan))
            out[name][r] = value if math.isfinite(value) else math.nan
    return out


def _draws_record(draws: mbt.Draws) -> dict[str, Any]:
    return {"low": draws.low, "high": draws.high, "p": draws.p, "valid_rounds": draws.valid, "rounds": draws.rounds, "enough": draws.enough}


def _counts(side: pd.DataFrame) -> dict[str, Any]:
    per_year = side.groupby("year").size()
    positives = int(side["y"].sum()) if len(side) else 0
    return {
        "events": len(side),
        "stocks": int(side["code"].nunique()) if len(side) else 0,
        "years_with_10_events": int((per_year >= mbt.MIN_YEAR_EVENTS).sum()),
        "y1": positives,
        "y0": len(side) - positives,
        "gate": mbt.gate_side(side) if len(side) else False,
    }


def _finish(items: list[dict[str, Any]], family: str) -> list[dict[str, Any]]:
    """Holm over the family's p values; then each item's verdict."""
    rejected = mbt.holm([float(item["draws"]["p"]) for item in items])
    for item, reject in zip(items, rejected, strict=True):
        draws = mbt.Draws(*(item["draws"][k] for k in ("low", "high", "p", "valid_rounds", "rounds")))
        item["holm_rejected"] = bool(reject)
        if family != "S":
            item["verdict"] = mbt.verdict(item["gated"], reject, item["estimate"], item["early"], item["late"], item["direction"], draws)
    return items


def p_family(events: pd.DataFrame, rounds: int = mbt.ROUNDS, seed: int = mbt.SEED) -> dict[str, Any]:
    """P1-P4 on `events` (the main sample or a sensitivity subset): estimates, gate, halves, Holm, verdicts, headline."""
    names = tuple(mbt.CONTRASTS)
    estimates = mbt.contrasts(events)

    def p_statistic(e: pd.DataFrame, w: _Floats) -> dict[str, float]:
        return mbt.contrasts(e, weight=w)

    draws = bootstrap_many(events, p_statistic, names, rounds, seed)
    items: list[dict[str, Any]] = []
    for name in names:
        groups_a, group_b, direction = mbt.CONTRASTS[name]
        early, late = mbt.half_split(events, name)
        items.append({
            "item": name,
            "a": list(groups_a),
            "b": group_b,
            "direction": direction,
            "side_a": _counts(events.loc[events["group"].isin(groups_a)]),
            "side_b": _counts(events.loc[events["group"].eq(group_b)]),
            "gated": mbt.comparison_gate(events, name),
            "estimate": estimates[name],
            "early": early,
            "late": late,
            "draws": _draws_record(mbt.interval_and_p(draws[name])),
        })
    items = _finish(items, "P")
    by_name = {item["item"]: item for item in items}
    return {"items": items, "headline": mbt.overall(str(by_name["P1"]["verdict"]), str(by_name["P3"]["verdict"]))}


def flag_columns(events: pd.DataFrame) -> pd.DataFrame:
    """Add the independent 0/1 flags (`A`, `S`, `R`, `A_price`, `S_price`) the X family uses."""
    return pd.concat([events, wp1.independent_flags(events)], axis=1)


def x_samples(events: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """X1/X2: the three band flags known; X3/X4 also the two price-line flags (WP1's samples)."""
    known3 = events.loc[events["flag_a"].ne("unknown") & events["flag_s"].ne("unknown") & events["flag_r"].ne("unknown")]
    x34 = known3.loc[known3["price_a"].ne("unknown") & known3["price_s"].ne("unknown")]
    return {"X12": flag_columns(known3), "X34": flag_columns(x34)}


def _indicator_item(item: str, sample: pd.DataFrame, indicators: Sequence[str], target: str, draws: _Floats, direction: int = 1) -> dict[str, Any]:
    t = sample[target].to_numpy(dtype=np.float64)
    early, late = mbt.indicator_half_split(sample, indicators, target)
    return {
        "item": item,
        "indicators": list(indicators),
        "target": target,
        "direction": direction,
        "sample": len(sample),
        "side_1": _counts(sample.loc[t == 1]),
        "side_0": _counts(sample.loc[t == 0]),
        "gated": mbt.indicator_gate(sample, target),
        "estimate": mbt.indicator_ame(sample, indicators, target),
        "early": early,
        "late": late,
        "draws": _draws_record(mbt.interval_and_p(draws)),
    }


def x_family(events: pd.DataFrame, rounds: int = mbt.ROUNDS, seed: int = mbt.SEED) -> dict[str, Any]:
    samples = x_samples(events)
    items: list[dict[str, Any]] = []
    for model, (indicators, targets) in X_MODELS.items():
        sample = samples[model]
        names = tuple(targets)

        def statistic(e: pd.DataFrame, w: _Floats, indicators: Sequence[str] = indicators, targets: Mapping[str, str] = targets) -> dict[str, float]:
            return {name: mbt.indicator_ame(e, indicators, target, w) for name, target in targets.items()}

        draws = bootstrap_many(sample, statistic, names, rounds, seed)
        items.extend(_indicator_item(name, sample, indicators, targets[name], draws[name]) for name in names)
    items = _finish(items, "X")
    return {"items": items, "note_x4": "price-line support (S_price) holds for very few events; X4 has little power to separate it"}


def w_family(events: pd.DataFrame, rounds: int = mbt.ROUNDS, seed: int = mbt.SEED) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for name in W_NAMES:
        sample = events.loc[events[name].ne(-1)].copy()
        sample[name] = sample[name].astype(np.float64)

        def w_statistic(e: pd.DataFrame, w: _Floats, n: str = name) -> dict[str, float]:
            return {n: mbt.indicator_ame(e, [n], n, w)}

        draws = bootstrap_many(sample, w_statistic, (name,), rounds, seed)
        items.append(_indicator_item(name.upper(), sample, [name], name, draws[name]))
    items = _finish(items, "W")
    for item in items:
        item["direction"] = estimate_direction(item["estimate"])
        summary = mbt.Draws(*(item["draws"][k] for k in ("low", "high", "p", "valid_rounds", "rounds")))
        item["verdict"], item["reported_as"] = w_verdict(item["gated"], item["holm_rejected"], item["estimate"], item["early"], item["late"], summary)
    return {"items": items}


def estimate_direction(estimate: float) -> int:
    return -1 if math.isfinite(estimate) and estimate < 0 else 1


def w_verdict(gated: bool, rejected: bool, estimate: float, early: float, late: float, draws: mbt.Draws) -> tuple[str, str]:
    """W family (card 5.2): the V4 helpful rule applied in the estimate's own direction, so higher and
    lower both need Holm rejection, >= 3 pp and both halves >= 1.5 pp the same way."""
    direction = estimate_direction(estimate)
    result = mbt.verdict(gated, rejected, estimate, early, late, direction, draws)
    if result == "helpful":
        return result, "higher" if direction > 0 else "lower"
    return result, result


def s_family(events: pd.DataFrame, rounds: int = mbt.ROUNDS, seed: int = mbt.SEED) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for item, name, level in S_ITEMS:
        sample = events.loc[events[level].ne(-1)].copy()
        sample[level] = sample[level].astype(np.float64)

        def s_statistic(e: pd.DataFrame, w: _Floats, key: str = item, n: str = name, lv: str = level) -> dict[str, float]:
            return {key: mbt.interaction(e, n, lv, w)}

        draws = bootstrap_many(sample, s_statistic, (item,), rounds, seed)
        groups_a, group_b, _ = mbt.CONTRASTS[name]
        cells = {}
        for value in (1, 0):
            part = sample.loc[sample[level].eq(value)]
            cells[f"{level}={value}"] = {
                "side_a": _counts(part.loc[part["group"].isin(groups_a)]),
                "side_b": _counts(part.loc[part["group"].eq(group_b)]),
            }
        items.append({
            "item": item,
            "contrast": name,
            "level": level,
            "sample": len(sample),
            "cells": cells,
            "cells_meet_minimum": all(c["side_a"]["gate"] and c["side_b"]["gate"] for c in cells.values()),
            "estimate": mbt.interaction(sample, name, level),
            "draws": _draws_record(mbt.interval_and_p(draws[item])),
        })
    items = _finish(items, "S")
    for entry in items:
        entry["confirmation_candidate"] = bool(entry["holm_rejected"] and entry["cells_meet_minimum"] and entry["draws"]["enough"])
        entry["direction_for_v7"] = int(np.sign(entry["estimate"])) if math.isfinite(entry["estimate"]) else 0
    return {"items": items}


# --- stage B: descriptions ------------------------------------------------------------------------


def _mean(values: pd.Series) -> float:
    v = values.to_numpy(dtype=np.float64)
    v = v[np.isfinite(v)]
    return float(v.mean()) if len(v) else math.nan


def outcome_descriptions(events: pd.DataFrame) -> dict[str, Any]:
    """Per group: outcome kinds, Y rate, up share among decided, coverage, Q vs SMA60, persistence, later returns."""
    out: dict[str, Any] = {}
    for group in mbt.GROUPS:
        part = events.loc[events["group"].eq(group)]
        decided = part.loc[part["kind"].isin(("up", "down"))]
        before = part["suspended_days"].gt(0) | part["missing_days"].gt(0)
        out[group] = {
            "events": len(part),
            "kinds": {k: int(part["kind"].eq(k).sum()) for k in OUTCOME_KINDS},
            "y_rate": _mean(part["y"]),
            "up_share_of_decided": _mean(decided["y"]) if len(decided) else math.nan,
            "events_with_suspended_before_decision": int(part["suspended_days"].gt(0).sum()),
            "suspended_days": int(part["suspended_days"].sum()),
            "events_with_missing_before_decision": int(part["missing_days"].gt(0).sum()),
            "missing_days": int(part["missing_days"].sum()),
            "events_with_any_non_valid_before_decision": int(before.sum()),
            "q_differs_share": _mean(part["q_differs"].astype(np.float64)),
            "bull_days_mean": _mean(part["bull_days"]),
            "bull_days_median": float(part["bull_days"].median()) if len(part) else math.nan,
            "ret60_mean": _mean(part["ret60"]),
            "ret120_mean": _mean(part["ret120"]),
        }
    return out


def _trade_stats(part: pd.DataFrame) -> dict[str, Any]:
    settled = part.loc[part["trade"].eq("settled")]
    comparable = settled.loc[settled["comparable"].astype(bool)]
    stopped = part.loc[part["kind"].eq("stopped")]
    return {
        "events": len(part),
        "no_entry": int(part["trade"].eq("no_entry").sum()),
        "decided_before_entry": int(part["trade"].eq("decided_before_entry").sum()),
        "unsettled": int(part["trade"].eq("unsettled").sum()),
        "settled": len(settled),
        "not_comparable": int(len(settled) - len(comparable)),
        "comparable": len(comparable),
        "net_mean": _mean(settled["net"]),
        "excess_mean": _mean(comparable["excess"]),
        "excess_positive_share": float((comparable["excess"] > 0).mean()) if len(comparable) else math.nan,
        "holding_mean": _mean(settled["holding"].astype(np.float64)),
        "drawdown_mean": _mean(settled["drawdown"]),
        "stopped": len(stopped),
        "stopped_share": len(stopped) / len(part) if len(part) else math.nan,
        "unsettled_share": float(part["trade"].eq("unsettled").mean()) if len(part) else math.nan,
        "stopped_exit_last_close_mean": _mean(stopped["stopped_close"]),
        "stopped_exit_zero_mean": _mean(stopped["stopped_zero"]),
    }


V6_SIDES = {"G1": ("G1a", "G1b"), "G1a": ("G1a",), "G1b": ("G1b",), "G1c": ("G1c",), "G2": ("G2",), "G3": ("G3",)}


def excess_differences(trades: pd.DataFrame, weight: _Floats | None = None) -> dict[str, float]:
    """Mean excess of each side minus G0's, over settled trades with a 0050 comparison."""
    g = trades["group"].to_numpy()
    x = trades["excess"].to_numpy(dtype=np.float64)
    w = np.ones(len(x)) if weight is None else weight

    def mean(mask: _Bools) -> float:
        return float(np.average(x[mask], weights=w[mask])) if w[mask].sum() > 0 else math.nan

    base = mean(g == "G0")
    return {name: mean(np.isin(g, groups)) - base for name, groups in V6_SIDES.items()}


def trade_summary(events: pd.DataFrame, rounds: int = mbt.ROUNDS, seed: int = mbt.SEED) -> dict[str, Any]:
    """V6: flows and returns per group, the excess difference to G0 with a 99% interval, and the liquid subset."""
    out: dict[str, Any] = {}
    for label, frame in (("all", events), ("turnover_ge_30m", events.loc[events["liq"] >= math.log1p(LIQUID_TURNOVER)])):
        per_group = {group: _trade_stats(frame.loc[frame["group"].eq(group)]) for group in mbt.GROUPS}
        trades = frame.loc[frame["trade"].eq("settled") & frame["comparable"].astype(bool)].reset_index(drop=True)
        estimate = excess_differences(trades) if len(trades) else {}
        draws = bootstrap_many(trades, excess_differences, tuple(V6_SIDES), rounds, seed, binary=False) if len(trades) else {}
        differences = {
            name: {"estimate": estimate.get(name, math.nan), **(_draws_record(mbt.interval_and_p(draws[name])) if draws else {})} for name in V6_SIDES
        }
        out[label] = {"per_group": per_group, "excess_minus_g0": differences}
    return out


def sensitivity_samples(events: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """The two P-family sensitivities: without stopped events; without events with a missing day before the decision."""
    return {
        "without_stopped": events.loc[events["kind"].ne("stopped")].reset_index(drop=True),
        "without_missing_before_decision": events.loc[events["missing_days"].eq(0)].reset_index(drop=True),
    }


def brier(events: pd.DataFrame, calendar: pd.DatetimeIndex) -> list[dict[str, Any]]:
    table = mbt.rolling_brier(events, calendar)
    return cast(list[dict[str, Any]], table.to_dict(orient="records"))


def _quantiles(values: pd.Series) -> dict[str, float]:
    v = values.to_numpy(dtype=np.float64)
    v = v[np.isfinite(v)]
    if not len(v):
        return {q: math.nan for q in ("p10", "p25", "p50", "p75", "p90")}
    return dict(zip(("p10", "p25", "p50", "p75", "p90"), (float(x) for x in np.percentile(v, [10, 25, 50, 75, 90])), strict=True))


def overlaps(events: pd.DataFrame) -> dict[str, Any]:
    """Per P contrast: the dist60 x ret20 cells (as in WP1) and both sides' distributions of the two variables."""
    out = {}
    for name, (side_a, side_b, _) in mbt.CONTRASTS.items():
        cells = mbt.overlap(events, side_a, [side_b])
        a, b = events.loc[events["group"].isin(side_a)], events.loc[events["group"].eq(side_b)]
        out[name] = {
            "cells": cells.cells,
            "sparse_share": cells.share,
            "sparse_over_20pct": cells.flag,
            "table": cells.table.reset_index().to_dict(orient="records"),
            "distribution": {side: {var: _quantiles(frame[var]) for var in ("dist60", "ret20")} for side, frame in (("a", a), ("b", b))},
        }
    return out


FAMILIES = ("P", "X", "W", "S", "V6", "brier", "sensitivity_without_stopped", "sensitivity_without_missing")


def score_family(name: str, events: pd.DataFrame, calendar: pd.DatetimeIndex, rounds: int = mbt.ROUNDS, seed: int = mbt.SEED) -> Any:
    """One stage-B job on the main-sample outcome table; separate jobs can run in separate processes."""
    if name == "P":
        return p_family(events, rounds, seed)
    if name == "X":
        return x_family(events, rounds, seed)
    if name == "W":
        return w_family(events, rounds, seed)
    if name == "S":
        return s_family(events, rounds, seed)
    if name == "V6":
        return trade_summary(events, rounds, seed)
    if name == "brier":
        return brier(events, calendar)
    if name == "sensitivity_without_stopped":
        return p_family(sensitivity_samples(events)["without_stopped"], rounds, seed)
    if name == "sensitivity_without_missing":
        return p_family(sensitivity_samples(events)["without_missing_before_decision"], rounds, seed)
    raise ValueError(name)


def describe(events: pd.DataFrame, stocks_last_valid_before_cutoff: int) -> dict[str, Any]:
    """Descriptions that need no bootstrap: outcomes per group, overlap cells, survivorship counts."""
    return {
        "events": len(events),
        "stocks": int(events["code"].nunique()),
        "outcomes": outcome_descriptions(events),
        "overlap": overlaps(events),
        "survivorship": {
            "universe_stocks_last_valid_before_cutoff": stocks_last_valid_before_cutoff,
            "stopped_by_group": {g: int(events.loc[events["group"].eq(g), "kind"].eq("stopped").sum()) for g in mbt.GROUPS},
            "unsettled_by_group": {g: int(events.loc[events["group"].eq(g), "trade"].eq("unsettled").sum()) for g in mbt.GROUPS},
        },
    }
