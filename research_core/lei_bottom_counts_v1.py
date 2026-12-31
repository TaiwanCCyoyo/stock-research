"""WP1 of the Lei bottom study: daily states, matching inputs, same-day controls and counts, never an outcome.

Mission `tasks/20261223-lei-bottom-patterns/mission.md`, V10 row "WP1 數事件". Two steps:

- `stock_rows`, one stock at a time: the two main states, the eight variants, the matching inputs and the
  I-family conditions of every eligible day of the sample, and the events of every column after the
  120-session cooldown. Every value is known at that day's close.
- `match` and `summarize`, over all stocks: same-day ranks, the controls of every comparison, balance and
  the counts WP1 reports. The pairs are final: WP2 reads them back and never rematches.

No function here takes, computes or returns a price after t0; the only later fact used is the calendar
(t0 + 120 must not pass the study's last session).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core import lei_bottom_scoring_v1 as scoring
from research_core import lei_bottom_v1 as lei
from research_core import ma_bull_terrain_v1 as mbt
from research_core import technical_daily_v1 as tech
from research_core import volume_by_price_v1 as vbp
from research_core.ma_bull_terrain_counts_v1 import prepared_valid
from research_core.ma_bull_terrain_wp2_v1 import day_status
from research_core.momentum_only_v1 import calendar_years
from research_core.pattern_scan_inputs_v1 import daily_qualification
from research_core.patterns.lei_v1 import m_top, two_b, two_b_source, w_bottom
from research_core.patterns.lei_v1.legs import Legs
from research_core.patterns.lei_v1.structure import find_structures
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan

LOGGER = logging.getLogger(__name__)
DEFINITION_ID = f"{lei.DEFINITION_ID}/wp1-counts"
VARIANTS: dict[str, str] = {
    "A1": "2BS_bottom_amp5",
    "A2": "2BS_bottom_time3",
    "A3": "2BS_bottom_accel",
    "A4": "2BS_bottom_near",
    "A5": "2B_bottom_strict_bc5_ca3",
    "A6": "2B_bottom_strict_bc5_ca3_cmark",
    "A7": "LW",
    "A8": "LW_lower_second",
}
MAIN: dict[str, str] = {"P1": "B", "P2": "W"}  # comparison -> state column
COMPARISONS = (*MAIN, *VARIANTS)
CONDITIONS = ("resistance", "support")  # I family: rematched on the same value
SHARED_CONDITIONS = ("electronics", "market_up")  # I family: the main pairs already share them
RANKS = scoring.RANKS
DESCRIBED = ("day_return", "ret5", "sma60_gap", "raw_close")
EXCLUSIONS = ("atr", "matching_input", "unmatched")

_Bools = NDArray[np.bool_]
_Floats = NDArray[np.float64]
_States = NDArray[np.int8]


@dataclass(frozen=True)
class Period:
    """Calendar positions of the sample: the first session of 2011 to the last t0 whose 120-session window fits."""

    first: int
    stop: int
    last: int

    @classmethod
    def of(cls, calendar: pd.DatetimeIndex) -> Period:
        first = int(np.searchsorted(calendar_years(calendar), lei.FIRST_YEAR))
        last = len(calendar) - 1
        if not first <= last - lei.HORIZON:
            raise ValueError("the calendar is too short for the sample period")
        return cls(first, last - lei.HORIZON, last)


def _column(frame: pd.DataFrame, name: str) -> _Floats:
    return frame[name].to_numpy(dtype=np.float64, na_value=np.nan)


def detector_bars(masked: pd.DataFrame, technical: pd.DataFrame) -> tuple[Bars, int]:
    """Detector input with exactly the study's valid days, and how many highs or lows it had to widen.

    The study's validity (`prepared_valid`) lets an adjusted open or close pass High or Low by 1e-9
    relative; the detectors' own check does not. Such a High or Low is widened to the open or close, so both
    use one table of valid days.
    """
    o, h, low, c = (_column(masked, name) for name in ("Open", "High", "Low", "Close"))
    high, bottom = np.fmax(h, np.fmax(o, c)), np.fmin(low, np.fmin(o, c))
    valid = masked["Quality"].to_numpy(dtype=bool)
    frame = pd.DataFrame(
        {"Open": o, "High": high, "Low": bottom, "Close": c, "Volume": _column(masked, "VolumeLots"),
         "ATR14": _column(technical, "ATR14"), "SMA240": _column(technical, "SMA240")},
        index=masked.index,
    )  # fmt: skip
    bars = Bars.from_frame(frame)
    if not np.array_equal(np.diff(bars.invalid_prefix) == 0, valid):
        raise AssertionError("the detectors' valid days differ from the study's")
    return bars, int((valid & ((high != h) | (bottom != low))).sum())


def _state(scan: DetectorScan, name: str) -> _States:
    return np.asarray(scan.states[:, scan.subtype_ids.index(name)], dtype=np.int8)


def _details(comparison: str, day: int, found: Mapping[tuple[str, int], DetectorEvent]) -> dict[str, Any]:
    names = ("LW", "LW_lower_second") if comparison == "P2" else (("2BS_bottom_main" if comparison == "P1" else VARIANTS[comparison]),)
    return event_details(names, day, found)


def event_details(names: Sequence[str], day: int, found: Mapping[tuple[str, int], DetectorEvent]) -> dict[str, Any]:
    """Prices and lengths V6 and V7 need later, all known at t0. W uses LW's record when both columns hold."""
    hits = [found[(n, day)] for n in names if (n, day) in found]
    event = hits[0]
    d = dict(event.details)
    w_shape = event.pattern_id == w_bottom.PATTERN_ID
    prior = d.get("prior_sessions")
    second = d.get("l2_level") if w_shape else event.lower
    return {
        "column": event.subtype_id,
        "both_w_columns": len(hits) == 2,
        "failure_price": math.nan if second is None else float(cast(float, second)),
        "lower_price": float(cast(float, event.lower)) if event.lower is not None else math.nan,
        "neckline": float(cast(float, event.pivot)) if w_shape and event.pivot is not None else math.nan,
        "prior_sessions": math.nan if w_shape or prior is None else float(cast(float, prior)),
        "window_start": event.window_start,
    }


def stock_rows(
    code: str,
    reference: pd.DataFrame,
    share_factor: pd.Series,
    *,
    industry: str | None,
    market: _States,
    period: Period,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """(eligible days of the sample, events of every comparison, tallies) of one stock.

    `reference` is one code of `reference_factor_adjusted` on the study calendar, `share_factor` the
    `restatement_factor` of the same rows in `permanent_adjusted`, `market` the daily 0050 state (1, 0, -1).
    """
    n = len(reference)
    if len(share_factor) != n or len(market) != n or period.last != n - 1:
        raise ValueError(f"{code}: every input must have the calendar's length")
    masked, bad_ohlc = prepared_valid(reference)
    daily, _ = tech.compute_technical(code, masked)
    technical = daily.set_index("Date")
    if not technical.index.equals(masked.index):
        raise AssertionError(f"{code}: technical rows differ from the prepared rows")
    detector, widened = detector_bars(masked, technical)
    status = day_status(reference, masked)
    bars = mbt.Bars(_column(masked, "Open"), _column(masked, "High"), _column(masked, "Low"), _column(masked, "Close"), status)
    atr = _column(technical, "ATR14")
    structures = find_structures(detector)
    legs = Legs(detector, structures)
    source = two_b_source.scan(detector, "bottom", structures, legs)
    older = two_b.scan(detector, "bottom", structures)
    w = w_bottom.scan(detector, structures, legs)
    tops = {"M": m_top.scan(detector, structures, legs), "2B_top": two_b_source.scan(detector, "top", structures, legs)}
    states: dict[str, _States] = {"B": _state(source, "2BS_bottom_main"), "W": lei.merge_states(_state(w, "LW"), _state(w, "LW_lower_second"))}
    for name, column in VARIANTS.items():
        scan = source if column in source.subtype_ids else w if column in w.subtype_ids else older
        states[name] = _state(scan, column)
    qualification = daily_qualification(masked, ordinary_reference=True)
    eligible = qualification["base_eligible"].to_numpy(dtype=bool)
    turnover = _column(qualification, "prior20_raw_turnover_thousand_twd") * 1000.0
    inputs = lei.covariates(bars.close, bars.valid, atr, turnover)
    days = np.flatnonzero(eligible[period.first : period.stop + 1]) + period.first
    bands = mbt.volume_bands(vbp.StockBars.from_prepared(masked, share_factor))
    good_atr = np.isfinite(atr) & (atr > 0)
    electronic = mbt.electronics(industry)
    previous = np.r_[np.nan, bars.close[:-1]]
    dates = cast(pd.DatetimeIndex, reference.index)

    def resistance(day: int) -> int:
        return {"R": 1, "none": 0, "unknown": -1}[mbt.flag_r(bars, bands, day, float(atr[day]))]

    panel = pd.DataFrame({
        "t": days.astype(np.int32),
        "year": calendar_years(dates)[days],
        **{name: state[days] for name, state in states.items()},
        "quiet": lei.proven_none((states["B"], states["W"]), lei.QUIET_SESSIONS + 1)[days],
        "atr_ok": good_atr[days],
        "atr0": atr[days],
        **{name: values[days] for name, values in inputs.items()},
        "electronics": np.full(len(days), -1 if electronic is None else int(electronic), dtype=np.int8),
        "market_up": market[days],
        "resistance": np.array([resistance(int(d)) for d in days], dtype=np.int8),
        "support": np.array([lei.condition_support(bars, bands, int(d)) for d in days], dtype=np.int8),
        "day_return": (bars.close / previous - 1)[days],
        "sma60_gap": np.where(good_atr, (bars.close - _column(technical, "SMA60")) / np.where(good_atr, atr, 1.0), np.nan)[days],
        "raw_close": _column(reference, "RawClose")[days],
    })
    panel.insert(0, "code", code)
    found = {(e.subtype_id, e.t0): e for scan in (source, older, w) for e in scan.events}
    rows = []
    for comparison in COMPARISONS:
        state = states[MAIN.get(comparison, comparison)]
        for t0 in lei.select_events(state, eligible, period.first, period.stop):
            stamp = cast(pd.Timestamp, dates[t0])
            details = _details(comparison, t0, found)
            rows.append({"comparison": comparison, "code": code, "t0": t0, "year": stamp.year, "half": int(stamp.month > 6), **details})
    sample = np.zeros(n, dtype=bool)
    sample[period.first : period.stop + 1] = True
    in_sample, before = eligible & sample, eligible & (np.arange(n) < period.first)
    valid_days = np.flatnonzero(bars.valid)
    tally: dict[str, Any] = {
        "valid_rows": len(valid_days),
        "suspended_rows": int((status == mbt.DAY_SUSPENDED).sum()),
        "quality_true_bad_ohlc": bad_ohlc,
        "widened_high_low": widened,
        "last_valid": int(valid_days[-1]) if len(valid_days) else -1,
        "eligible_days": int(in_sample.sum()),
        "true_days": {name: int((in_sample & (s == 1)).sum()) for name, s in states.items()},
        "events_2010": {name: len(lei.select_events(s, eligible, 0, period.first - 1)) for name, s in states.items()},
        "unknown_days_2010": {name: int((before & (s == -1)).sum()) for name, s in states.items()},
        "unknown_reasons": _reasons(source, w, in_sample),
        "tops": {
            f"{name}:{column}": {
                "true_days": int((in_sample & (_state(scan, column) == 1)).sum()),
                "events": len(lei.select_events(_state(scan, column), eligible, period.first, period.stop)),
                "unknown_days": int((in_sample & (_state(scan, column) == -1)).sum()),
            }
            for name, scan in tops.items()
            for column in scan.subtype_ids
        },
    }
    return panel, pd.DataFrame(rows, columns=pd.Index(EVENT_COLUMNS)) if rows else empty_events(), tally


EVENT_COLUMNS = (
    "comparison", "code", "t0", "year", "half", "column", "both_w_columns", "failure_price", "lower_price", "neckline", "prior_sessions", "window_start",
)  # fmt: skip


_EVENT_TYPES = {"comparison": object, "code": object, "column": object, "both_w_columns": bool, "failure_price": float, "lower_price": float,
                "neckline": float, "prior_sessions": float}  # fmt: skip


def empty_events() -> pd.DataFrame:
    """The event table without a row, with the types a filled one has."""
    return pd.DataFrame({name: pd.Series(dtype=_EVENT_TYPES.get(name, np.int64)) for name in EVENT_COLUMNS})


def _reasons(source: DetectorScan, w: DetectorScan, in_sample: _Bools) -> dict[str, dict[str, int]]:
    """Why the two main states are unknown on eligible sample days (one day can name two W columns)."""
    out: dict[str, dict[str, int]] = {"B": {}, "W": {}}
    for name, scan, columns in (("B", source, ("2BS_bottom_main",)), ("W", w, w.subtype_ids)):
        for column, day, reason in scan.unknown_reasons:
            if column in columns and in_sample[day]:
                out[name][reason] = out[name].get(reason, 0) + 1
    return out


# --- matching over all stocks (V2, S7, S8, S10, I family) -------------------------------------------------------


@dataclass(frozen=True)
class Matching:
    """One set of pairs: `name` (P1, S7:P1, support:P1, A3, ...), its events and what a control must satisfy."""

    name: str
    comparison: str
    kind: str = "main"  # main, same_stock (S7), quiet (S8), ret5 (S10) or a condition name


def matchings() -> tuple[Matching, ...]:
    plain = tuple(Matching(c, c) for c in COMPARISONS)
    extra = (("S7", "same_stock"), ("S8", "quiet"), ("S10", "ret5"), *((c, c) for c in CONDITIONS))
    return (*plain, *(Matching(f"{label}:{main}", main, kind) for label, kind in extra for main in MAIN))


def add_ranks(panel: pd.DataFrame) -> pd.DataFrame:
    """Sorted by day then code, with `known` and the same-day rank of each matching input (and of ret5).

    Ranks use every eligible stock of the day whose five inputs are known, stocks with a signal included.
    `known` says the row can be matched at all: positive ATR14, the five inputs and the industry.
    """
    out = panel.sort_values(["t", "code"], kind="stable").reset_index(drop=True)
    names = list(lei.COVARIATES)
    five = np.asarray(np.isfinite(out[names].to_numpy(dtype=np.float64)).all(axis=1), dtype=bool)
    for name in (*names, "ret5"):
        out[f"rank_{name}"] = np.nan
    t = out["t"].to_numpy()
    bounds = np.flatnonzero(np.r_[True, t[1:] != t[:-1], True]) if len(t) else np.array([0])
    ranks = np.full((len(out), len(names) + 1), np.nan)
    values = out[[*names, "ret5"]].to_numpy(dtype=np.float64)
    six = np.asarray(five & np.isfinite(values[:, -1]), dtype=bool)
    for start, end in zip(bounds[:-1], bounds[1:], strict=True):
        rows = start + np.flatnonzero(five[start:end])
        ranks[rows, :-1] = lei.percentile_ranks(values[rows, :-1])
        rows = start + np.flatnonzero(six[start:end])
        ranks[rows, -1:] = lei.percentile_ranks(values[rows, -1:])
    out[[*RANKS, "rank_ret5"]] = ranks
    out["known"] = five & out["atr_ok"].to_numpy(dtype=bool) & (out["electronics"].to_numpy() >= 0)
    return out


def match(
    ranked: pd.DataFrame, events: pd.DataFrame, wanted: Sequence[Matching] | None = None, variants: Sequence[str] = tuple(VARIANTS)
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(status of every event in every matching, pairs). `ranked` comes from `add_ranks`; reads nothing after a control's own day.

    A comparison named in `variants` also needs a proven 0 in its own column on the control's day.

    status: atr, matching_input, condition_unknown (that condition cannot be judged at t0), unmatched or matched.
    """
    t = ranked["t"].to_numpy(dtype=np.int64)
    code_values, codes = np.unique(ranked["code"].astype(str).to_numpy(), return_inverse=True)  # sorted, so a smaller code wins ties
    five = ranked[list(RANKS)].to_numpy(dtype=np.float64)
    six = ranked[[*RANKS, "rank_ret5"]].to_numpy(dtype=np.float64)
    known = ranked["known"].to_numpy(dtype=bool)
    atr_ok = ranked["atr_ok"].to_numpy(dtype=bool)
    none = known & (ranked["B"].to_numpy() == 0) & (ranked["W"].to_numpy() == 0)
    quiet = ranked["quiet"].to_numpy(dtype=bool)
    columns = {name: ranked[name].to_numpy() for name in ("electronics", *CONDITIONS, *variants)}
    by_stock = np.lexsort((t, codes))
    stock_starts = np.searchsorted(codes[by_stock], np.arange(len(code_values) + 1))
    code_number = {str(c): i for i, c in enumerate(code_values)}
    statuses: list[dict[str, Any]] = []
    parts: dict[str, list[Any]] = {name: [] for name in ("matching", "event_id", "row", "distance", "weight")}
    by_comparison = {str(k): v for k, v in events.groupby("comparison")}
    for m in wanted or matchings():
        group = by_comparison.get(m.comparison)
        for event_id, code, t0 in () if group is None else zip(group["event_id"], group["code"].astype(str), group["t0"], strict=True):
            own = by_stock[stock_starts[code_number[code]] : stock_starts[code_number[code] + 1]]
            row = int(own[np.searchsorted(t[own], t0)])
            if t[row] != t0:
                raise AssertionError(f"{code} t0={t0}: the event's day is not in the panel")
            status, inside = "", 0
            if not atr_ok[row]:
                status = "atr"
            elif not known[row] or (m.kind == "ret5" and not math.isfinite(six[row, -1])):
                status = "matching_input"
            elif m.kind in CONDITIONS and columns[m.kind][row] < 0:
                status = "condition_unknown"
            if not status:
                if m.kind == "same_stock":
                    away = np.abs(t[own] - t0)
                    pool = own[(away >= lei.S7_NEAR) & (away <= lei.S7_FAR)]
                    ties = (np.abs(t[pool] - t0), t[pool])
                else:
                    pool = np.arange(np.searchsorted(t, t0), np.searchsorted(t, t0, side="right"))
                    ties = (codes[pool], t[pool])
                allowed = none[pool] & (columns["electronics"][pool] == columns["electronics"][row])
                if m.comparison in variants:
                    allowed &= columns[m.comparison][pool] == 0
                if m.kind == "quiet":
                    allowed &= quiet[pool]
                elif m.kind in CONDITIONS:
                    allowed &= columns[m.kind][pool] == columns[m.kind][row]
                ranks = five
                if m.kind == "ret5":
                    ranks = six
                    allowed &= np.isfinite(six[pool, -1])
                chosen = lei.choose_controls(ranks[row], ranks[pool], allowed, ties)
                inside = chosen.in_caliper
                status = "matched" if chosen.matched else "unmatched"
                if chosen.matched:
                    k = len(chosen.rows)
                    for name, value in (("matching", np.full(k, m.name, dtype=object)), ("event_id", np.full(k, event_id)), ("row", pool[chosen.rows]),
                                        ("distance", chosen.distance), ("weight", np.full(k, 1.0 / k))):  # fmt: skip
                        parts[name].append(value)
            statuses.append({"matching": m.name, "event_id": event_id, "status": status, "in_caliper": inside})
        LOGGER.info("matched %s: %d events", m.name, 0 if group is None else len(group))
    kinds = {"matching": object, "event_id": np.int64, "row": np.int64, "distance": np.float64, "weight": np.float64}
    pairs = pd.DataFrame({name: np.concatenate([np.empty(0, dtype=kinds[name]), *values]) for name, values in parts.items()})
    rows = pairs.pop("row").to_numpy(dtype=np.int64)
    kept = ranked[["code", "t", "year", "atr0", *RANKS, *DESCRIBED]].take(rows).reset_index(drop=True)
    kinds = {"matching": object, "event_id": np.int64, "status": object, "in_caliper": np.int64}
    table = pd.DataFrame(statuses) if statuses else pd.DataFrame({name: pd.Series(dtype=kind) for name, kind in kinds.items()})
    return table, pd.concat([pairs, kept], axis=1)


def number_events(events: pd.DataFrame, ranked: pd.DataFrame, comparisons: Sequence[str] = COMPARISONS, first_id: int = 0) -> pd.DataFrame:
    """Events in a fixed order with `event_id` (from `first_id` on), and the row's own ranks, ATR0 and conditions."""
    order = {name: i for i, name in enumerate(comparisons)}
    out = events.assign(_order=[order[str(name)] for name in events["comparison"]]).sort_values(["_order", "t0", "code"], kind="stable").drop(columns="_order")
    out.insert(0, "event_id", first_id + np.arange(len(out), dtype=np.int64))
    own = ranked.loc[:, ["code", "t", "atr0", *RANKS, "rank_ret5", *SHARED_CONDITIONS, *CONDITIONS, *DESCRIBED]].assign(t0=ranked["t"]).drop(columns="t")
    merged = out.merge(own, on=["code", "t0"], how="left", validate="many_to_one")
    if len(merged) != len(events) or bool(merged["electronics"].isna().to_numpy().any()):
        raise AssertionError("an event lost its eligible day")
    return merged


# --- the counts WP1 reports ----------------------------------------------------------------------------------------


def _rate(part: float, whole: float) -> float:
    return part / whole if whole else math.nan


def unknown_rates(ranked: pd.DataFrame, status: pd.DataFrame, comparisons: Sequence[str] = COMPARISONS) -> dict[str, Any]:
    """V5's shape and input gates per comparison.

    - shape, before the cooldown: event side unknown / (unknown + true days), control side unknown / eligible days;
    - inputs: event side the events after the cooldown that ATR, a matching input or the industry excludes
      / all events after the cooldown; control side the proven days without a signal that lack one.
    `event_inputs_of_true_days` is the same share over every true day, shown beside the gate only: repeated
    true days of one stock could dilute it. A rate without a denominator is unknown and passes nothing.
    """
    b, w = ranked["B"].to_numpy(), ranked["W"].to_numpy()
    known, years = ranked["known"].to_numpy(dtype=bool), ranked["year"].to_numpy()
    out: dict[str, Any] = {}
    for name in comparisons:
        state = ranked[MAIN.get(name, name)].to_numpy()
        true, unknown = state == 1, state == -1
        any_unknown = (b == -1) | (w == -1) | unknown
        zero = (b == 0) & (w == 0) & (state == 0)
        event_rate, control_rate = _rate(unknown.sum(), unknown.sum() + true.sum()), _rate(any_unknown.sum(), len(state))
        flow = status.loc[status["matching"].eq(name), "status"]
        inputs = {"event": _rate(int(flow.isin(("atr", "matching_input")).sum()), len(flow)), "control": _rate((zero & ~known).sum(), zero.sum())}
        rates = {"event_shape": event_rate, "control_shape": control_rate, "event_inputs": inputs["event"], "control_inputs": inputs["control"]}
        out[name] = {
            "true_days": int(true.sum()),
            "unknown_days": int(unknown.sum()),
            "eligible_days": len(state),
            "unknown_share_of_all_days": _rate(unknown.sum(), len(state)),  # shown beside the gate, never used to pass it
            "event_inputs_of_true_days": _rate((true & ~known).sum(), true.sum()),
            **rates,
            "over_limit": [k for k, v in rates.items() if v > lei.MAX_UNKNOWN + lei.EPS],
            "passes": {k: bool(v <= lei.MAX_UNKNOWN + lei.EPS) for k, v in rates.items()},
            "event_shape_by_year": {int(y): _rate((unknown & (years == y)).sum(), ((unknown | true) & (years == y)).sum()) for y in np.unique(years)},
        }
    return out


def matching_quality(name: str, events: pd.DataFrame, status: pd.DataFrame, pairs: pd.DataFrame) -> dict[str, Any]:
    """Waterfall, both sides' minimum, balance and comparability of one matching."""
    state = status["status"]
    matched = status.loc[state.eq("matched"), "event_id"]
    group = events.loc[events["event_id"].isin(status["event_id"])]
    kept = group.loc[group["event_id"].isin(matched)]
    counts = {key: int((state == key).sum()) for key in ("atr", "matching_input", "condition_unknown", "unmatched", "matched")}
    tried = counts["matched"] + counts["unmatched"]
    unmatched = _rate(counts["unmatched"], tried)
    weight = pairs["weight"].to_numpy(dtype=np.float64)
    difference = lei.standardized_differences(kept[list(RANKS)].to_numpy(dtype=np.float64), pairs[list(RANKS)].to_numpy(dtype=np.float64), weight)
    described = {}
    for column in DESCRIBED:
        a, b = kept[column].to_numpy(dtype=np.float64), pairs[column].to_numpy(dtype=np.float64)
        ok = np.isfinite(b)
        described[column] = {
            "event_mean": float(np.nanmean(a)) if np.isfinite(a).any() else math.nan,
            "control_mean": float(np.average(b[ok], weights=weight[ok])) if ok.any() else math.nan,
        }
    return {
        "matching": name,
        "events_after_cooldown": len(group),
        "waterfall": counts,
        "unmatched_share": unmatched,
        "controls_per_event": {str(k): int(v) for k, v in pairs.groupby("event_id").size().value_counts().sort_index().items()},
        "years_without_a_matched_event": sorted(set(group["year"].tolist()) - set(kept["year"].tolist())),
        "event": scoring.side_minimum(kept["code"].to_numpy(), kept["t0"].to_numpy(dtype=np.int64), kept["year"].to_numpy(dtype=np.int64)),
        "control": scoring.side_minimum(pairs["code"].to_numpy(), pairs["t"].to_numpy(dtype=np.int64), pairs["year"].to_numpy(dtype=np.int64)),
        "standardized_difference": dict(zip(lei.COVARIATES, map(float, difference), strict=True)),
        "comparability": lei.comparability(difference, unmatched) if len(kept) else "not_comparable",
        "described": described,
    }


def _date(calendar: pd.DatetimeIndex, position: int) -> str:
    return cast(pd.Timestamp, calendar[position]).date().isoformat()


def overlaps(events: pd.DataFrame) -> dict[str, int]:
    """2B and W events of one stock on the same day, and 2B events whose 120-session window meets a W event's."""
    b, w = (events.loc[events["comparison"].eq(name)] for name in ("P1", "P2"))
    days = {str(code): group["t0"].to_numpy(dtype=np.int64) for code, group in w.groupby("code")}
    gaps = [np.abs(days[c] - t).min() if c in days else np.inf for c, t in zip(b["code"].astype(str), b["t0"], strict=True)]
    return {"same_day": int(np.equal(gaps, 0).sum()), "windows_overlap": int(np.less_equal(gaps, lei.HORIZON).sum())}


def summarize(
    ranked: pd.DataFrame, events: pd.DataFrame, status: pd.DataFrame, pairs: pd.DataFrame, tallies: Mapping[str, Mapping[str, Any]], calendar: pd.DatetimeIndex
) -> dict[str, Any]:
    """Everything WP1 reports, from the outputs of `add_ranks`, `number_events` and `match`."""
    quality: dict[str, Any] = {}
    grouped_pairs = {str(k): v for k, v in pairs.groupby("matching")}

    def pairs_of(matching: str) -> pd.DataFrame:
        found = grouped_pairs.get(matching)
        return pairs.head(0) if found is None else found

    for m in matchings():  # a comparison without any event still reports zeros and stays closed
        quality[m.name] = matching_quality(m.name, events, status.loc[status["matching"].eq(m.name)], pairs_of(m.name))
    last = len(calendar) - 1
    finals = [int(t["last_valid"]) for t in tallies.values()]
    unknown = unknown_rates(ranked, status)

    def total(key: str) -> dict[str, int]:
        names = sorted({n for t in tallies.values() for n in t[key]})
        return {n: int(sum(int(t[key].get(n, 0)) for t in tallies.values())) for n in names}

    reasons: dict[str, dict[str, int]] = {side: {} for side in ("B", "W")}
    for tally in tallies.values():
        for side, found in tally["unknown_reasons"].items():
            for reason, count in found.items():
                reasons[side][reason] = reasons[side].get(reason, 0) + int(count)
    top_names = sorted({n for t in tallies.values() for n in t["tops"]})
    condition_cells = {}
    for condition in (*SHARED_CONDITIONS, *CONDITIONS):
        for main in MAIN:
            matching = f"{condition}:{main}" if condition in CONDITIONS else main
            condition_cells[f"{condition}:{main}"] = _cells(condition, events, status, pairs_of(matching), matching)
    stop = {
        name: {
            "unknown_over_10pct": bool(unknown[name]["over_limit"]),
            "not_comparable": quality[name]["comparability"] == "not_comparable",
            "below_minimum": not (quality[name]["event"]["enough"] and quality[name]["control"]["enough"]),
        }
        for name in MAIN
    }
    p1 = events.loc[events["comparison"].eq("P1")]
    return {
        "definition": DEFINITION_ID,
        "outcome_read": False,
        "sample": {"first_t0": _date(calendar, Period.of(calendar).first), "last_t0": _date(calendar, Period.of(calendar).stop)},
        "universe": {
            "stocks_read": len(tallies),
            "stocks_with_eligible_days": int(ranked["code"].nunique()),
            "stocks_without_valid_rows": int(sum(f < 0 for f in finals)),
            "stocks_last_valid_before_cutoff": int(sum(0 <= f < last for f in finals)),
            **{
                k: int(sum(int(t[k]) for t in tallies.values()))
                for k in ("valid_rows", "suspended_rows", "quality_true_bad_ohlc", "widened_high_low", "eligible_days")
            },
        },
        "true_days": total("true_days"),
        "events_2010": total("events_2010"),
        "unknown_days_2010": total("unknown_days_2010"),
        "unknown": unknown,
        "unknown_reasons": reasons,
        "matchings": quality,
        "overlap": overlaps(events),
        "both_w_columns_same_day": int(events.loc[events["comparison"].eq("P2"), "both_w_columns"].sum()),
        "prior_length_groups": {str(k): int(v) for k, v in p1["prior_sessions"].map(scoring.prior_group).value_counts().items()},
        "conditions": condition_cells,
        "tops_shape_only": {
            n: {k: int(sum(int(t["tops"][n][k]) for t in tallies.values() if n in t["tops"])) for k in ("true_days", "events", "unknown_days")}
            for n in top_names
        },
        "smallest_visible_difference": {
            name: {f"x{k}": scoring.smallest_visible_difference(quality[name]["event"]["count"], k) for k in (1, 2, 4)} for name in MAIN
        },
        "stop_before_wp2": stop,
    }


def _cells(condition: str, events: pd.DataFrame, status: pd.DataFrame, pairs: pd.DataFrame, matching: str) -> dict[str, Any]:
    """Counts and balance of the two cells of one I-family item, on the pairs that item uses."""
    own = status.loc[status["matching"].eq(matching)]
    group = events.loc[events["event_id"].isin(own["event_id"])]
    matched = set(own.loc[own["status"].eq("matched"), "event_id"])
    out: dict[str, Any] = {"unknown": int((group[condition] < 0).sum())}
    for value in (1, 0):
        kept = group.loc[group[condition].eq(value) & group["event_id"].isin(matched)]
        tried = own.loc[own["event_id"].isin(group.loc[group[condition].eq(value), "event_id"]) & own["status"].isin(("matched", "unmatched"))]
        mine = pairs.loc[pairs["event_id"].isin(kept["event_id"])]
        difference = lei.standardized_differences(
            kept[list(RANKS)].to_numpy(dtype=np.float64), mine[list(RANKS)].to_numpy(dtype=np.float64), mine["weight"].to_numpy(dtype=np.float64)
        )
        out[str(value)] = {
            "event": scoring.side_minimum(kept["code"].to_numpy(), kept["t0"].to_numpy(dtype=np.int64), kept["year"].to_numpy(dtype=np.int64)),
            "control": scoring.side_minimum(mine["code"].to_numpy(), mine["t"].to_numpy(dtype=np.int64), mine["year"].to_numpy(dtype=np.int64)),
            "comparability": lei.comparability(difference, _rate(float(tried["status"].eq("unmatched").sum()), len(tried))) if len(kept) else "not_comparable",
            "largest_standardized_difference": float(np.max(np.abs(difference))) if len(kept) else math.nan,
        }
    return out
