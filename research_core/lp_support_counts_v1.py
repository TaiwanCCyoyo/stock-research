"""Counting step of the LP x support/resistance study: events, both rulers and the baseline; makes no outcome label.

Preregistration `tasks/20261226-lp-support-resistance/mission.md`, M1, M2 and M8. `stock_events` works on one stock,
`summarize` and `plan` on all of them. A stock's whole history is read, since one event's later days are another's past,
but every value kept for an event is known at its t0's close. The only later fact used is the calendar (t0 + 120 must
not pass the study's last session). `lp_support_model_v1` does the comparison afterwards.
"""

from __future__ import annotations

import dataclasses
import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core import lei_bottom_v1 as lei
from research_core import lp_support_model_v1 as model
from research_core import lp_support_v1 as lp
from research_core import ma_bull_terrain_v1 as mbt
from research_core import technical_daily_v1 as tech
from research_core import volume_by_price_v1 as vbp
from research_core.lei_bottom_counts_v1 import Period, detector_bars
from research_core.ma_bull_terrain_counts_v1 import prepared_valid
from research_core.ma_bull_terrain_wp2_v1 import day_status
from research_core.momentum_only_v1 import calendar_years
from research_core.pattern_scan_inputs_v1 import daily_qualification
from research_core.patterns.lei_v1 import entry_rows
from research_core.patterns.lei_v1.structure import find_structures
from research_core.study_steps_v1 import SAME

RULERS = tuple(model.RULERS)
EVENT_COLUMNS = (
    "code", "t0", "year", "month", "low_day", "atr0", *model.BASELINE, *(c for r in RULERS for c in model.RULERS[r]),
    *(f"{r}_unknown" for r in RULERS), "electronics", "market_up",
)  # fmt: skip
ON_SHARE = (0.10, 0.90)  # outside it "stands on support" does not separate anything
REVIEW_LINK = re.compile(r"https://github\.com/TaiwanCCyoyo/stock-research/(pull|issues)/\d+#\S+", re.IGNORECASE)

_Floats = NDArray[np.float64]


def _column(frame: pd.DataFrame, name: str) -> _Floats:
    return frame[name].to_numpy(dtype=np.float64, na_value=np.nan)


@dataclasses.dataclass(frozen=True, eq=False)
class Market:
    """0050 on the study calendar: its return over the past 60 sessions, and 1/0/-1 for above its 200-day average."""

    past60: _Floats
    up: NDArray[np.int8]

    @classmethod
    def of(cls, close: _Floats, valid: NDArray[np.bool_]) -> Market:
        states = [mbt.market_up(close, valid, day) for day in range(len(close))]
        return cls(lp.past_return(close, valid, 60), np.array([-1 if s is None else int(s) for s in states], dtype=np.int8))


def stock_events(
    code: str, reference: pd.DataFrame, share_factor: pd.Series, *, industry: str | None, market: Market, period: Period
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """(LP events after the cooldown with everything known at t0, tallies) of one stock.

    `reference` is one code of `reference_factor_adjusted` on the study calendar, `share_factor` the
    `restatement_factor` of the same rows in `permanent_adjusted`.
    """
    n = len(reference)
    if len(share_factor) != n or len(market.past60) != n or period.last != n - 1:
        raise ValueError(f"{code}: every input must have the calendar's length")
    masked, bad_ohlc = prepared_valid(reference)
    daily, _ = tech.compute_technical(code, masked)
    technical = daily.set_index("Date")
    if not technical.index.equals(masked.index):
        raise AssertionError(f"{code}: technical rows differ from the prepared rows")
    detector, widened = detector_bars(masked, technical)
    sma60, atr = _column(technical, "SMA60"), _column(technical, "ATR14")
    detector = dataclasses.replace(detector, columns={**detector.columns, "SMA60": sma60})
    structures = find_structures(detector)
    scan = entry_rows.scan(detector, structures)
    state = np.asarray(scan.states[:, scan.subtype_ids.index(entry_rows.LP_ID)], dtype=np.int8)
    low_at = {s.z: s for s in structures.scaled("bottom")}
    bars = mbt.Bars(_column(masked, "Open"), _column(masked, "High"), _column(masked, "Low"), _column(masked, "Close"), day_status(reference, masked))
    bands = mbt.volume_bands(vbp.StockBars.from_prepared(masked, share_factor))
    qualification = daily_qualification(masked, ordinary_reference=True)
    eligible = qualification["base_eligible"].to_numpy(dtype=bool)
    inputs = lei.covariates(bars.close, bars.valid, atr, _column(qualification, "prior20_raw_turnover_thousand_twd") * 1000.0)
    dates = cast(pd.DatetimeIndex, reference.index)
    electronic = mbt.electronics(industry)
    rows: list[dict[str, Any]] = []
    for t0 in lei.select_events(state, eligible, period.first, period.stop):
        low, day, atr0 = low_at[t0], cast(pd.Timestamp, dates[t0]), float(atr[t0])
        found = {"price": lp.price_ruler(detector, structures, low, atr0), "volume": lp.volume_ruler(bars, bands, t0, atr0)}
        row: dict[str, Any] = {"code": code, "t0": t0, "year": day.year, "month": day.year * 100 + day.month, "low_day": low.x, "atr0": atr0}
        row |= lp.baseline_inputs(inputs, bars.close, sma60, atr, market.past60, low)
        for name, ruler in found.items():
            row |= dict(zip(model.RULERS[name], (ruler.up, ruler.down, ruler.on), strict=True)) | {f"{name}_unknown": ruler.unknown or ""}
        rows.append(row | {"electronics": -1 if electronic is None else int(electronic), "market_up": int(market.up[t0])})
    sample = np.zeros(n, dtype=bool)
    sample[period.first : period.stop + 1] = True
    valid_days = np.flatnonzero(bars.valid)
    tally = {
        "valid_rows": len(valid_days),
        "last_valid": int(valid_days[-1]) if len(valid_days) else -1,
        "quality_true_bad_ohlc": bad_ohlc,
        "widened_high_low": widened,
        "lp_days": int((state == 1).sum()),
        "eligible_days": int((sample & eligible).sum()),
        "eligible_lp_days": int((sample & eligible & (state == 1)).sum()),
        "eligible_unknown_days": int((sample & eligible & (state == -1)).sum()),
        "events": len(rows),
    }
    return event_table(rows), tally


def event_table(rows: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    """The event table with fixed columns and types, also when it has no row."""
    text = ("code", *(f"{r}_unknown" for r in RULERS))
    whole = ("t0", "year", "month", "low_day", "electronics", "market_up", *(c for r in RULERS for c in model.RULERS[r]))
    frame = pd.DataFrame(list(rows), columns=pd.Index(EVENT_COLUMNS))
    return frame.astype({c: object if c in text else np.int64 if c in whole else np.float64 for c in EVENT_COLUMNS})


def baseline_known(events: pd.DataFrame) -> NDArray[np.bool_]:
    """The fixed denominator of both rulers: a usable ATR14 at t0 and all eight baseline inputs known."""
    atr = events["atr0"].to_numpy(dtype=np.float64)
    return np.isfinite(atr) & (atr > 0) & np.isfinite(events[list(model.BASELINE)].to_numpy(dtype=np.float64)).all(axis=1)


def ruler_known(events: pd.DataFrame, ruler: str) -> NDArray[np.bool_]:
    return events[f"{ruler}_unknown"].eq("").to_numpy(dtype=bool)


def _share(part: int, whole: int) -> float:
    return part / whole if whole else math.nan


def unknown_shares(events: pd.DataFrame) -> dict[str, dict[str, Any]]:
    """M8 before outcomes: the baseline over all events after the cooldown, each ruler over the events with a known baseline."""
    base = baseline_known(events)
    out: dict[str, dict[str, Any]] = {"baseline": {"events": len(events), "unknown": int((~base).sum())}}
    for ruler in RULERS:
        out[ruler] = {"events": int(base.sum()), "unknown": int((base & ~ruler_known(events, ruler)).sum())}
    for entry in out.values():
        entry["share"] = _share(entry["unknown"], entry["events"])
        entry["passes"] = bool(entry["share"] <= model.MAX_UNKNOWN)
    return out


def sample_of(events: pd.DataFrame, rulers: Sequence[str] = RULERS) -> pd.DataFrame:
    """The events whose baseline and every ruler of `rulers` are known; both rulers together are the common sample."""
    known = baseline_known(events)
    for ruler in rulers:
        known &= ruler_known(events, ruler)
    return cast(pd.DataFrame, events.loc[known]).reset_index(drop=True)


def cause_problem(cause: Mapping[str, Any] | None, identity: Mapping[str, Any], ruler: str, share: Mapping[str, Any]) -> str | None:
    """Why the merged finding `cause` does not let the other ruler go on without `ruler`; None when it does.

    It must be about this very count (`identity`: study, definition, run, generation, cutoff), this ruler and this
    fixed denominator, say what the cause is and why the other ruler is not touched, and link its review. The caller
    reads it from the merged file, never from a command line.
    """
    if cause is None:
        return "its cause is not reviewed yet"
    if missing := [key for key in SAME if not identity.get(key)]:
        return f"this count does not say its {missing}, so no finding can be matched to it"
    want = {**identity, "ruler": ruler, "events": share["events"], "unknown": share["unknown"]}
    if differs := sorted(key for key, value in want.items() if cause.get(key) != value):
        return f"the reviewed cause is about something else: {differs} differ"
    if empty := [key for key in ("cause", "why_the_other_is_untouched") if not str(cause.get(key) or "").strip()]:
        return f"the reviewed cause leaves {empty} empty"
    return None if REVIEW_LINK.fullmatch(str(cause.get("review") or "")) else "the reviewed cause links no review"


def plan(events: pd.DataFrame, cause: Mapping[str, Any] | None = None, identity: Mapping[str, Any] | None = None) -> tuple[pd.DataFrame, dict[str, str]]:
    """(`planned` rows, closed comparisons with the reason): the denominator every later step must cover.

    Over the limit on the baseline or on both rulers closes both. Over it on one ruler also closes both, until the
    merged finding `cause` fits this count (`cause_problem`); then only that ruler stays closed and the other uses the
    events where it is known itself. Too few events closes what is left. No threshold moves.
    """
    shares = unknown_shares(events)
    over = [r for r in RULERS if not shares[r]["passes"]]
    closed: dict[str, str] = {}
    if not shares["baseline"]["passes"]:
        closed = dict.fromkeys(RULERS, "baseline unknown over the limit")
    elif over:
        closed = dict.fromkeys(over, "unknown over the limit")
        if len(over) < len(RULERS) and (problem := cause_problem(cause, identity or {}, over[0], shares[over[0]])):
            closed |= {r: f"{over[0]} is over the limit: {problem}" for r in RULERS if r not in closed}
    left = [r for r in RULERS if r not in closed]
    sample = sample_of(events, left) if left else events.head(0)
    if left and (problems := model.size_problems(sample)):
        closed |= dict.fromkeys(left, "; ".join(problems))
        left = []
    rows = [sample[["code", "t0"]].assign(comparison=r, side="all", weight=1.0) for r in left]
    empty = pd.DataFrame({"code": pd.Series(dtype=object), "t0": pd.Series(dtype=np.int64)}).assign(comparison="", side="", weight=1.0)
    return pd.concat(rows, ignore_index=True) if rows else empty, closed


def _tables(sample: pd.DataFrame) -> dict[str, Any]:
    """Cells of both rulers, how often each stands on support, and how often the two give the same answer."""
    out: dict[str, Any] = {}
    for ruler, (up, down, on) in model.RULERS.items():
        share = _share(int(np.count_nonzero(sample[on].to_numpy() == 1)), len(sample))
        out[ruler] = {
            **{key: np.bincount(sample[c].to_numpy(), minlength=model.FIVE).tolist() for key, c in (("up", up), ("down", down))},
            "on_share": share,
            "on_separates": bool(ON_SHARE[0] <= share <= ON_SHARE[1]),
        }
    pairs = zip(*(model.RULERS[r] for r in RULERS), strict=True)
    out["same_answer"] = {
        key: _share(int(np.count_nonzero(sample[a].to_numpy() == sample[b].to_numpy())), len(sample))
        for key, (a, b) in zip(("up", "down", "on"), pairs, strict=True)
    }
    return out


def _tally(frame: pd.DataFrame, column: str) -> dict[Any, int]:
    """How many rows hold each value, smallest value first."""
    return dict(sorted(Counter(frame[column].tolist()).items()))


def summarize(
    events: pd.DataFrame,
    tallies: Mapping[str, Mapping[str, Any]],
    calendar: pd.DatetimeIndex,
    closed: Mapping[str, str],
    cause: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Everything the counting step reports; no input holds an outcome label. `closed` is `plan`'s."""
    base = baseline_known(events)
    fixed, common = cast(pd.DataFrame, events.loc[base]), sample_of(events)
    lost = {name: int((~np.isfinite(events[name].to_numpy(dtype=np.float64))).sum()) for name in ("atr0", *model.BASELINE)}
    scored = cast(pd.DataFrame, common.loc[common["year"].ge(model.FIRST_SCORED)])
    years = calendar_years(calendar)
    first = {y: int(np.searchsorted(years, y)) for y in range(model.FIRST_SCORED, model.LAST_SCORED + 1)}
    period = Period.of(calendar)
    known = {r: ruler_known(fixed, r) for r in RULERS}
    final = [int(t["last_valid"]) for t in tallies.values()]
    dates = calendar.strftime("%Y-%m-%d")
    return {
        "definition": f"{model.DEFINITION_ID}/counts",
        "outcome_labels_made": False,
        "sample": {"first_t0": dates[period.first], "last_t0": dates[period.stop]},
        "universe": {
            "stocks": len(tallies),
            "stocks_without_valid_rows": sum(f < 0 for f in final),
            "stocks_last_valid_before_cutoff": sum(0 <= f < period.last for f in final),
            **{k: sum(int(t[k]) for t in tallies.values()) for k in next(iter(tallies.values()), {}) if k != "last_valid"},
        },
        "events": {"after_cooldown": len(events), "stocks": len(set(events["code"])), "by_year": _tally(events, "year")},
        "baseline_inputs_unknown": lost,
        "unknown": unknown_shares(events),
        "unknown_reasons": {r: _tally(cast(pd.DataFrame, fixed.loc[~known[r]]), f"{r}_unknown") for r in RULERS},
        "unknown_by_year": {r: _tally(cast(pd.DataFrame, fixed.loc[~known[r]]), "year") for r in RULERS},
        "unknown_in_both": int((~known["price"] & ~known["volume"]).sum()),
        "common": {"events": len(common), "scored": len(scored), "scored_stocks": len(set(scored["code"])), "by_year": _tally(common, "year")},
        "own_sample_scored": {r: int(np.count_nonzero(sample_of(events, (r,))["year"].to_numpy() >= model.FIRST_SCORED)) for r in RULERS},
        "training_events": {y: int((common["t0"].to_numpy() + lei.HORIZON < start).sum()) for y, start in first.items()},
        "size_problems": model.size_problems(common),
        "cells": _tables(common),
        "groups": {name: _tally(common, name) for name in ("electronics", "market_up")},
        "unknown_cause": None if cause is None else dict(cause),
        "closed": dict(closed),
    }
