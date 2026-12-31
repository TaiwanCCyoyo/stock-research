"""Counting step of the bottom-2B follow-up study: how each wait ended, controls, gates. Makes no result of a trade.

Registration `tasks/20261228-lei-source-reread/mission.md`, F1-F7. Two steps:

- `stock_rows`, one stock at a time: the endings of its 2Bs and what is known at the close of each eligible day;
- `match`, `summarize` and `plan`, over all stocks: same-day ranks and controls, balance, unknown shares, the minimum
  counts, the visible difference (`lei_2b_followup_power_v1`), and the rows a later comparison would be about.

A stock's whole history is read, since one day's future is another day's past, but every kept value is known at its
own day's close. The next open, fills, gaps and any later price are results and appear nowhere here.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core import lei_2b_followup_power_v1 as power
from research_core import lei_2b_followup_v1 as rules
from research_core import lei_bottom_v1 as lei
from research_core import ma_bull_terrain_v1 as mbt
from research_core import technical_daily_v1 as tech
from research_core.lei_bottom_counts_v1 import RANKS, Period, add_ranks, detector_bars
from research_core.lei_bottom_scoring_v1 import side_minimum
from research_core.ma_bull_terrain_counts_v1 import prepared_valid
from research_core.momentum_only_v1 import calendar_years
from research_core.pattern_scan_inputs_v1 import daily_qualification
from research_core.patterns.lei_v1 import two_b_source
from research_core.patterns.lei_v1.legs import Legs
from research_core.patterns.lei_v1.structure import find_structures

COMPARISON = "followup"
MIN_MATCHED = 1000  # C5: necessary, not sufficient
GAPS = ("gap20", "gap120")  # (close - SMA20 / SMA120) / ATR14
BALANCED = (*lei.COVARIATES, *GAPS, "risk_atr")  # every one of them must be close enough (F5)
DESCRIBED = ("risk_share", "risk_atr", "gap20", "gap_deduct", "gap120", "day_return", "ret5", "raw_close")
WATERFALL = ("not_eligible", "no_risk", "atr", "matching_input", "unmatched", "matched")
QUANTILES = (0.05, 0.25, 0.5, 0.75, 0.95)

EPISODE_COLUMNS = {
    "code": object, "known": np.int64, "year": np.int64, "a_x": np.int64, "b_x": np.int64, "c_x": np.int64, "a_level": np.float64, "c_price": np.float64,
    "ending": object, "end_day": np.int64, "waited": np.int64, "unknown_reason": object, "j_when_known": np.int64,
}  # fmt: skip

_Bools = NDArray[np.bool_]
_Floats = NDArray[np.float64]


def _column(frame: pd.DataFrame, name: str) -> _Floats:
    return frame[name].to_numpy(dtype=np.float64, na_value=np.nan)


def _table(rows: Sequence[Mapping[str, Any]], columns: Mapping[str, Any]) -> pd.DataFrame:
    """Fixed columns and types, also without a row."""
    return pd.DataFrame(list(rows), columns=pd.Index(list(columns))).astype(dict(columns))


# --- one stock --------------------------------------------------------------------------------------------------------


def stock_rows(code: str, reference: pd.DataFrame, *, industry: str | None, period: Period) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """(eligible days that could be a decision day, one row per 2B after the cooldown, tallies) of one stock.

    `reference` is one code of `reference_factor_adjusted` on the study calendar. The 2Bs are those of the finished
    study: known day in its sample period, eligible, 120-session cooldown. Decision days run `WAIT` sessions further.
    """
    n = len(reference)
    if period.last != n - 1:
        raise ValueError(f"{code}: the prices must have the calendar's length")
    masked, bad_ohlc = prepared_valid(reference)
    daily, _ = tech.compute_technical(code, masked)
    technical = daily.set_index("Date")
    if not technical.index.equals(masked.index):
        raise AssertionError(f"{code}: technical rows differ from the prepared rows")
    detector, widened = detector_bars(masked, technical)
    structures = find_structures(detector)
    scan = two_b_source.scan(detector, "bottom", structures, Legs(detector, structures))
    shape = np.asarray(scan.states[:, scan.subtype_ids.index(rules.SHAPE)], dtype=np.int8)
    found = {event.t0: dict(event.details) for event in scan.events if event.subtype_id == rules.SHAPE}

    close, valid = _column(masked, "Close"), masked["Quality"].to_numpy(dtype=bool)
    sma20, sma120, atr = (_column(technical, name) for name in ("SMA20", "SMA120", "ATR14"))
    state = rules.confirmed(close, sma20, valid)
    first = rules.first_days(state)
    qualification = daily_qualification(masked, ordinary_reference=True)
    eligible = qualification["base_eligible"].to_numpy(dtype=bool)
    years = calendar_years(cast(pd.DatetimeIndex, reference.index))

    rows: list[dict[str, Any]] = []
    for known in lei.select_events(shape, eligible, period.first, period.stop):
        d = found[known]
        c_price = float(cast(float, d["c_price"]))
        end = rules.follow_up(close, valid, first, known, c_price)
        rows.append({
            "code": code, "known": known, "year": int(years[known]), "a_x": d["a_x"], "b_x": d["b"], "c_x": d["c_x"], "a_level": d["a_level"],
            "c_price": c_price, "ending": end.kind, "end_day": end.day, "waited": end.day - known, "unknown_reason": end.reason or "",
            "j_when_known": int(state[known]),
        })  # fmt: skip
    decided = [row["end_day"] for row in rows if row["ending"] == rules.REACHED]
    if len(set(decided)) != len(decided):
        raise AssertionError(f"{code}: two 2Bs share a decision day, which the cooldown rules out")

    stop = min(period.stop + rules.WAIT, period.last)
    days = np.flatnonzero(eligible[period.first : stop + 1]) + period.first
    good_atr = np.isfinite(atr) & (atr > 0)
    unit = np.where(good_atr, atr, np.nan)
    inputs = lei.covariates(close, valid, atr, _column(qualification, "prior20_raw_turnover_thousand_twd") * 1000.0)
    electronic = mbt.electronics(industry)
    deducted = np.r_[np.full(20, np.nan), close[:-20]] if n > 20 else np.full(n, np.nan)
    panel = pd.DataFrame({
        "t": days.astype(np.int32),
        "year": years[days],
        "first": first[days],
        "recent": rules.recent_shape(shape)[days],
        "atr_ok": good_atr[days],
        "atr0": atr[days],
        "close": close[days],
        **{name: values[days] for name, values in inputs.items()},
        "electronics": np.full(len(days), -1 if electronic is None else int(electronic), dtype=np.int8),
        "gap20": ((close - sma20) / unit)[days],
        "gap_deduct": ((close - deducted) / unit)[days],
        "gap120": ((close - sma120) / unit)[days],
        "day_return": (close / np.r_[np.nan, close[:-1]] - 1)[days],
        "raw_close": _column(reference, "RawClose")[days],
    })  # fmt: skip
    panel.insert(0, "code", code)

    sample = np.zeros(n, dtype=bool)
    sample[period.first : period.stop + 1] = True
    ready = panel["atr_ok"].to_numpy(dtype=bool) & np.isfinite(panel[list(lei.COVARIATES)].to_numpy(dtype=np.float64)).all(axis=1) & (panel["electronics"] >= 0)
    turn, recent = panel["first"].to_numpy(), panel["recent"].to_numpy()
    candidate, proven = turn == 1, (turn == 1) & (recent == 0)
    valid_days = np.flatnonzero(valid)
    tally: dict[str, Any] = {
        "electronics": -1 if electronic is None else int(electronic),
        "valid_rows": len(valid_days),
        "last_valid": int(valid_days[-1]) if len(valid_days) else -1,
        "quality_true_bad_ohlc": bad_ohlc,
        "widened_high_low": widened,
        "eligible_days": len(days),
        "shape_true_days": int((sample & eligible & (shape == 1)).sum()),
        "shape_unknown_days": int((sample & eligible & (shape == -1)).sum()),
        "first_days": int(candidate.sum()),
        "first_day_unknown": int((turn == -1).sum()),
        "first_days_with_a_recent_2b": int((candidate & (recent == 1)).sum()),
        "first_days_recent_unknown": int((candidate & (recent == -1)).sum()),
        "proven_controls": int(proven.sum()),
        "proven_controls_without_input": int((proven & ~ready).sum()),
        "shape_unknown_by_year": _by_year(years[sample & eligible & (shape == -1)]),
    }
    return panel, _table(rows, EPISODE_COLUMNS), tally


def _by_year(years: NDArray[Any]) -> dict[str, int]:
    return {str(year): count for year, count in sorted(Counter(years.tolist()).items())}


# --- all stocks: ranks, events and controls (F4) ------------------------------------------------------------------------------


def ranked_days(panel: pd.DataFrame) -> pd.DataFrame:
    """`panel` of the decision days with the five matching ranks, and the same-day rank of both average gaps where known.

    Every eligible stock of the day takes part, with or without a 2B, as in the finished study.
    """
    out = add_ranks(panel)
    for name in GAPS:
        out[f"rank_{name}"] = np.nan
    t = out["t"].to_numpy()
    bounds = np.flatnonzero(np.r_[True, t[1:] != t[:-1], True]) if len(t) else np.array([0])
    for name in GAPS:
        values, ranks = out[name].to_numpy(dtype=np.float64), np.full(len(out), np.nan)
        for start, end in zip(bounds[:-1], bounds[1:], strict=True):
            rows = start + np.flatnonzero(np.isfinite(values[start:end]))
            ranks[rows] = lei.percentile_ranks(values[rows, None])[:, 0]
        out[f"rank_{name}"] = ranks
    return out


def _location(ranked: pd.DataFrame, code: str, day: int) -> int | None:
    """Row of one stock's day; `ranked` is sorted by day, then code."""
    t = ranked["t"].to_numpy()
    start, end = np.searchsorted(t, day), np.searchsorted(t, day, side="right")
    row = int(start) + int(np.searchsorted(ranked["code"].to_numpy(dtype=object)[start:end], code))
    return row if row < end and ranked["code"].iat[row] == code else None


def match(ranked: pd.DataFrame, episodes: pd.DataFrame, months: NDArray[Any]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(every reached 2B with its first exclusion or `matched`, controls of the matched ones).

    A control is another stock on the same day: eligible, also on its first J day, proven without a 2B on t0-20..t0,
    all inputs known, the same electronics side; then the finished study's caliper, distance and 3 to 5 nearest.
    `months` gives each calendar position its month (for clusters only).
    """
    t = ranked["t"].to_numpy(dtype=np.int64)
    ranks = ranked[list(RANKS)].to_numpy(dtype=np.float64)
    electronics = ranked["electronics"].to_numpy()
    allowed = ranked["known"].to_numpy(dtype=bool) & (ranked["first"].to_numpy() == 1) & (ranked["recent"].to_numpy() == 0)
    codes = ranked["code"].to_numpy(dtype=object)
    copied = ["atr0", "close", *RANKS, *(f"rank_{g}" for g in GAPS), *GAPS, "gap_deduct", "day_return", "ret5", "raw_close", "atrp"]
    values = ranked[copied].to_numpy(dtype=np.float64)
    empty = np.full(len(copied), np.nan)
    reached = episodes.loc[episodes["ending"].eq(rules.REACHED)].sort_values(["end_day", "code"], kind="stable")
    events: list[dict[str, Any]] = []
    controls: list[dict[str, Any]] = []
    for number, (code, known, day, c_price) in enumerate(zip(reached["code"], reached["known"], reached["end_day"], reached["c_price"], strict=True)):
        row = _location(ranked, str(code), int(day))
        own = empty if row is None else values[row]
        share = math.nan if row is None else rules.risk_share(float(ranked["close"].iat[row]), float(c_price))
        event = {"event": number, "code": code, "known": int(known), "t0": int(day), "year": int(months[day]) // 100, "month": int(months[day]),
                 "c_price": float(c_price), "risk_share": share, **dict(zip(copied, own, strict=True))}  # fmt: skip
        chosen = None
        if row is None:
            status = "not_eligible"
        elif share <= 0:
            status = "no_risk"
        elif not ranked["atr_ok"].iat[row]:
            status = "atr"
        elif not ranked["known"].iat[row]:
            status = "matching_input"
        else:
            pool = np.arange(np.searchsorted(t, day), np.searchsorted(t, day, side="right"))
            same = allowed[pool] & (electronics[pool] == electronics[row]) & (pool != row)
            chosen = lei.choose_controls(ranks[row], ranks[pool], same, (codes[pool].astype(str),))
            status = "matched" if chosen.matched else "unmatched"
            event |= {"candidates": int(same.sum()), "in_caliper": chosen.in_caliper}
            for k, distance in zip(pool[chosen.rows], chosen.distance, strict=True):
                mine = dict(zip(copied, values[k], strict=True))
                controls.append({
                    "event": number, "code": codes[k], "t0": int(day), "year": event["year"], "month": event["month"], "weight": 1.0 / len(chosen.rows),
                    "distance": float(distance), "risk_share": share, "stop_price": float(rules.control_stop(mine["close"], share)), **mine,
                })  # fmt: skip
        events.append({**event, "status": status})
    numbers = {name: np.float64 for name in copied}
    whole = {name: np.int64 for name in ("event", "t0", "year", "month")}
    event_types = {"code": object, "status": object, "known": np.int64, "c_price": np.float64, "risk_share": np.float64, "candidates": np.float64,
                   "in_caliper": np.float64}  # fmt: skip
    control_types = {"code": object, "weight": np.float64, "distance": np.float64, "risk_share": np.float64, "stop_price": np.float64}
    e, c = _table(events, {**whole, **event_types, **numbers}), _table(controls, {**whole, **control_types, **numbers})
    for frame in (e, c):
        frame["risk_atr"] = frame["risk_share"] / frame["atrp"]
    return e, c


# --- gates (F5-F7) ----------------------------------------------------------------------------------------------------


def _share(part: float, whole: float) -> float:
    return part / whole if whole else math.nan


def _within(value: float, limit: float) -> bool:
    """A share without a denominator (nan) passes nothing."""
    return bool(value <= limit + lei.EPS)


def unknown_shares(episodes: pd.DataFrame, events: pd.DataFrame, tallies: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """The five fixed denominators of F5: each keeps the unknown rows it counts, whatever is excluded later."""

    def total(key: str) -> int:
        return sum(int(t[key]) for t in tallies.values())

    status = events["status"]
    eligible = len(events) - int(status.isin(("not_eligible", "no_risk")).sum())
    parts = {
        "shape": (total("shape_unknown_days"), total("shape_unknown_days") + total("shape_true_days")),
        "wait": (int(episodes["ending"].eq(rules.UNKNOWN).sum()), len(episodes)),
        "event_inputs": (int(status.isin(("atr", "matching_input")).sum()), eligible),
        "control_shape": (total("first_day_unknown") + total("first_days_recent_unknown"), total("first_day_unknown") + total("first_days")),
        "control_inputs": (total("proven_controls_without_input"), total("proven_controls")),
    }
    return {
        name: {"unknown": unknown, "of": whole, "share": _share(unknown, whole), "passes": _within(_share(unknown, whole), lei.MAX_UNKNOWN)}
        for name, (unknown, whole) in parts.items()
    }


def balance(matched: pd.DataFrame, controls: pd.DataFrame, unmatched_share: float) -> dict[str, Any]:
    """Standardized difference of every variable in `BALANCED`, and the verdict the largest one gives (V2's table).

    The five inputs and both gaps are compared as same-day ranks, the risk distance in ATR14. A gap can be unknown (a
    short history): it is compared where known, and more than 10% unknown on a side makes the sides not comparable.
    The unmatched share has its own gate and does not enter the verdict.
    """
    weight = controls["weight"].to_numpy(dtype=np.float64)
    differences: dict[str, float] = {}
    unknown: dict[str, dict[str, float]] = {}
    for name in BALANCED:
        column = name if name == "risk_atr" else f"rank_{name}"
        a, b = matched[column].to_numpy(dtype=np.float64), controls[column].to_numpy(dtype=np.float64)
        ka, kb = np.isfinite(a), np.isfinite(b)
        differences[name] = float(lei.standardized_differences(a[ka, None], b[kb, None], weight[kb])[0])
        if name in GAPS:
            unknown[name] = {"event": _share(float((~ka).sum()), len(a)), "control": _share(float(weight[~kb].sum()), float(weight.sum()))}
    hidden = any(not _within(share, lei.MAX_UNKNOWN) for sides in unknown.values() for share in sides.values())
    verdict = "not_comparable" if hidden else lei.comparability(np.array(list(differences.values())), 0.0)
    return {"standardized_difference": differences, "gap_unknown_share": unknown, "unmatched_share": unmatched_share, "comparability": verdict}


def problems(
    unknown: Mapping[str, Mapping[str, Any]], quality: Mapping[str, Any], visible: Mapping[str, Any], sides: Mapping[str, Mapping[str, Any]]
) -> list[str]:
    """Every gate that is not passed, in words; an empty list leaves the comparison open for its own registration."""
    out = [f"unknown over the limit: {name} {entry['share']:.4f}" for name, entry in unknown.items() if not entry["passes"]]
    if sides["event"]["count"] < MIN_MATCHED:
        out.append(f"{sides['event']['count']} matched events, {MIN_MATCHED} needed")
    out += [f"{side} side below the minimum of stocks, years or halves" for side, record in sides.items() if not record["enough"]]
    if not _within(quality["unmatched_share"], lei.MAX_UNMATCHED):
        out.append(f"unmatched share {quality['unmatched_share']:.4f} over {lei.MAX_UNMATCHED}")
    if quality["comparability"] == "not_comparable":
        worst = sorted(name for name, value in quality["standardized_difference"].items() if not abs(value) <= lei.BALANCE_LIMIT)
        out.append(f"the two sides are not comparable: {worst or 'a gap is unknown too often'}")
    out += [
        f"{name}: the smallest visible difference is {value:.3f}R, over {power.MATERIAL}R"
        for name, value in visible["smallest_visible"].items()
        if not _within(value, power.MATERIAL)
    ]
    return out


def judge(episodes: pd.DataFrame, events: pd.DataFrame, controls: pd.DataFrame, tallies: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """All gates of the counting step, and the reasons that close the comparison."""
    matched = cast(pd.DataFrame, events.loc[events["status"].eq("matched")])
    tried = int(events["status"].isin(("matched", "unmatched")).sum())
    quality = balance(matched, controls, _share(tried - len(matched), tried))
    sides = {
        name: side_minimum(frame["code"].to_numpy(), frame["t0"].to_numpy(dtype=np.int64), frame["year"].to_numpy(dtype=np.int64))
        for name, frame in (("event", matched), ("control", controls))
    }
    visible = power.visible_difference(matched, controls)
    unknown = unknown_shares(episodes, events, tallies)
    return {"unknown": unknown, "balance": quality, "sides": sides, "visible": visible, "problems": problems(unknown, quality, visible, sides)}


def plan(events: pd.DataFrame, controls: pd.DataFrame, found: Sequence[str]) -> tuple[pd.DataFrame, dict[str, str]]:
    """(the rows a later comparison must cover, closed comparisons): none when any gate stopped it.

    `stop_price` is C for the event and the mapped line for its controls, both fixed at t0's close.
    """
    matched = cast(pd.DataFrame, events.loc[events["status"].eq("matched")])
    columns = ["comparison", "side", "event", "code", "t0", "weight", "stop_price"]
    rows = [
        matched.assign(comparison=COMPARISON, side="event", weight=1.0, stop_price=matched["c_price"])[columns],
        controls.assign(comparison=COMPARISON, side="control")[columns],
    ]
    planned = cast(pd.DataFrame, pd.concat(rows, ignore_index=True))
    return (planned.head(0), {COMPARISON: "; ".join(found)}) if found else (planned, {})


# --- the report ---------------------------------------------------------------------------------------------------------------


def _spread(values: pd.Series) -> dict[str, float]:
    known = values.to_numpy(dtype=np.float64)
    known = known[np.isfinite(known)]
    return {f"p{round(100 * q):02d}": float(np.quantile(known, q)) if len(known) else math.nan for q in QUANTILES}


def _described(matched: pd.DataFrame, controls: pd.DataFrame) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in DESCRIBED:
        b, weight = controls[name].to_numpy(dtype=np.float64), controls["weight"].to_numpy(dtype=np.float64)
        ok = np.isfinite(b)
        a = matched[name].to_numpy(dtype=np.float64)
        out[name] = {
            "event_mean": float(a[np.isfinite(a)].mean()) if np.isfinite(a).any() else math.nan,
            "control_mean": float(np.average(b[ok], weights=weight[ok])) if ok.any() else math.nan,
            "event_spread": _spread(cast(pd.Series, matched[name])),
        }
    return out


def _count(values: pd.Series) -> dict[str, int]:
    return {str(key): count for key, count in sorted(Counter(values.tolist()).items())}


def summarize(
    episodes: pd.DataFrame,
    events: pd.DataFrame,
    controls: pd.DataFrame,
    tallies: Mapping[str, Mapping[str, Any]],
    calendar: pd.DatetimeIndex,
    gates: Mapping[str, Any],
) -> dict[str, Any]:
    """Everything the counting step reports; no input holds a result of a trade."""
    period = Period.of(calendar)
    dates = calendar.strftime("%Y-%m-%d")
    final = [int(t["last_valid"]) for t in tallies.values()]
    ending = {kind: cast(pd.DataFrame, episodes.loc[episodes["ending"].eq(kind)]) for kind in rules.ENDINGS}
    if sum(map(len, ending.values())) != len(episodes):
        raise AssertionError("the four endings do not add up to the 2Bs")
    matched = cast(pd.DataFrame, events.loc[events["status"].eq("matched")])
    shape_years: Counter[str] = Counter()
    for tally in tallies.values():
        shape_years.update(tally["shape_unknown_by_year"])
    skip = ("electronics", "last_valid", "shape_unknown_by_year")
    return {
        "definition": f"{rules.DEFINITION_ID}/counts",
        "outcome_labels_made": False,
        "sample": {
            "first_known_day": dates[period.first],
            "last_known_day": dates[period.stop],
            "last_possible_decision_day": dates[min(period.stop + rules.WAIT, period.last)],
            "decision_days_with_fewer_than_120_sessions_left": int((matched["t0"] > period.stop).sum()),
        },
        "universe": {
            "stocks": len(tallies),
            "stocks_without_valid_rows": sum(f < 0 for f in final),
            "stocks_last_valid_before_cutoff": sum(0 <= f < period.last for f in final),
            **{key: sum(int(t[key]) for t in tallies.values()) for key in next(iter(tallies.values()), {}) if key not in skip},
        },
        "two_b": {
            "after_cooldown": len(episodes),
            "stocks": int(episodes["code"].nunique()),
            "endings": {kind: len(frame) for kind, frame in ending.items()},
            "endings_by_year": {kind: _count(cast(pd.Series, frame["year"])) for kind, frame in ending.items()},
            "sessions_waited": {kind: _count(cast(pd.Series, frame["waited"])) for kind, frame in ending.items()},
            "unknown_reasons": _count(cast(pd.Series, ending[rules.UNKNOWN]["unknown_reason"])),
            "endings_by_j_when_known": {str(j): _count(cast(pd.Series, frame["ending"])) for j, frame in episodes.groupby("j_when_known")},
        },
        "shape_unknown_by_year": dict(sorted(shape_years.items())),
        "waterfall": {name: int(events["status"].eq(name).sum()) for name in WATERFALL},
        "unmatched_by_year": _count(cast(pd.Series, events.loc[events["status"].eq("unmatched"), "year"])),
        "candidates_per_event": _spread(cast(pd.Series, events["candidates"])),
        "in_caliper_per_event": _spread(cast(pd.Series, events["in_caliper"])),
        "controls_per_event": _count(cast(pd.Series, controls.groupby("event").size())),
        "repeats": {
            "control_rows": len(controls),
            "control_stock_days": len(controls.drop_duplicates(["code", "t0"])),
            "most_uses_of_one_stock_day": int(controls.groupby(["code", "t0"]).size().max()) if len(controls) else 0,
            "decision_days": int(matched["t0"].nunique()),
            "most_events_on_one_day": int(matched.groupby("t0").size().max()) if len(matched) else 0,
            "most_events_in_one_month": int(matched.groupby("month").size().max()) if len(matched) else 0,
        },
        "described": _described(matched, controls),
        "gates": dict(gates),
    }
