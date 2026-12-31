"""WP1 of `ma-bull-terrain.v1`: per-event inputs known at t0 and the event counts, never an outcome.

Mission `tasks/20261221-ma-bull-terrain/mission.md`, V9 row "WP1 數事件": over the whole universe,
count events, groups, flags, subgroups and control variables, and report the overlap cells, the
unknown reasons and the universe's coverage. **No outcome is computed**: nothing here calls
`label_outcome`, `trade` or a scoring function of `ma_bull_terrain_v1` (card section 1, the rows
whose 讀不讀 t0 以後 column is 否 are the only ones used).

- `event_rows(...)` turns one stock's prepared rows into one row per event (t0), with the three
  volume-by-price flags, the price-line flags, the main group, the controls, W1-W4 and the two
  subgroups. Every value is known at t0's close; the only later fact used is whether t0+120 lies past
  the study's final session, which depends on t0's date alone (V2 未知).
- `summarize(events, stocks)` builds the counts the mission lists for WP1 from those rows.

The minimum-sample rule of V4 has an outcome part (Y = 1 and Y = 0 each >= 50) that WP1 cannot see;
`summarize` reports only the event, stock and year parts and says so.

Agent defaults (not owner decisions; may change by review before WP2 reads any outcome):

- A row whose `Quality` is True but whose OHLC is not finite, positive and ordered is treated as
  missing by every consumer at once (`prepared_valid`: bands, technical averages, eligibility and
  `Bars`) and counted per stock as `quality_true_bad_ohlc`, instead of stopping the run; WP2 must
  not start while that count is unreviewed.
- WP1 marks every non-valid day `DAY_MISSING`; the split into suspended and missing days only
  affects the outcome's counts and is left to WP2.
- `liq` uses the eligibility rule's prior-20-day mean raw turnover (`daily_qualification`), given
  there in thousand NT$, times 1000.
- Flag A counts as 1 in the independent-flag model when its state is A1, A2 or A3; flag S when it is
  `S` (not `S_in_band`); flag R when it is `R`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core import ma_bull_terrain_v1 as mbt
from research_core import technical_daily_v1 as tech
from research_core import volume_by_price_v1 as vbp
from research_core.pattern_scan_inputs_v1 import daily_qualification
from research_core.patterns.entry_states_v1 import price_states

DEFINITION_ID = "ma-bull-terrain.v1/wp1-counts"
REQUIRED = ("Open", "High", "Low", "Close", "VolumeLots", "RawClose", "Quality")
SMAS = ("SMA5", "SMA10", "SMA20", "SMA60")
FLAG_A_STATES = ("A1", "A2", "A3", "none", "unknown")
FLAG_S_STATES = ("S", "S_in_band", "none", "unknown")
FLAG_R_STATES = ("R", "none", "unknown")
# Exclusions of the main sample, in the order they are counted (an event takes the first that applies).
REASONS = ("atr0_not_positive", "window_past_cutoff", "group_unknown", "control_unknown")
# Columns that would mean an outcome reached WP1.
OUTCOME_COLUMNS = frozenset(("y", "kind", "decision", "label_day", "outcome", "entry", "exit", "net_return", "excess"))
W_NAMES = ("w1", "w2", "w3", "w4")
SUBGROUPS = ("electronics", "market_up")

_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]


def _state(value: bool | None) -> int:
    return -1 if value is None else int(bool(value))


def _floats(frame: pd.DataFrame, name: str) -> _Floats:
    return frame[name].to_numpy(dtype=np.float64, na_value=np.nan)


def prepared_valid(reference: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """One validity mask for every WP1 consumer, and the number of rows it took away.

    A row is valid when `Quality` is True and its OHLC passes `Bars`' contract (finite, positive,
    low <= open, close <= high). The returned copy has `Quality` False and NaN OHLC on every other
    row, so volume-by-price, `technical-daily.v1`, the eligibility rule and `Bars` all see the same
    missing days; the raw columns (`RawClose`, `VolumeLots`) are left as read, as for any other
    non-valid row.
    """
    o, h, lo, c = (_floats(reference, name) for name in ("Open", "High", "Low", "Close"))
    quality = reference["Quality"].eq(True).fillna(False).to_numpy(dtype=bool)
    usable = mbt._ohlc_ok(o, h, lo, c)  # noqa: SLF001 - the same contract as Bars' own check
    valid = quality & usable
    masked = reference.copy()
    masked["Quality"] = valid
    for name in ("Open", "High", "Low", "Close"):
        masked[name] = np.where(valid, _floats(reference, name), np.nan)
    return masked, int((quality & ~usable).sum())


def _bars(masked: pd.DataFrame) -> mbt.Bars:
    valid = masked["Quality"].to_numpy(dtype=bool)
    status = np.where(valid, mbt.DAY_VALID, mbt.DAY_MISSING).astype(np.int8)
    o, h, lo, c = (_floats(masked, name) for name in ("Open", "High", "Low", "Close"))
    return mbt.Bars(o, h, lo, c, status)


def stock_bars(reference: pd.DataFrame) -> tuple[mbt.Bars, int]:
    """`Bars` on the calendar from `prepared_valid`, and the number of rows it took away."""
    masked, removed = prepared_valid(reference)
    return _bars(masked), removed


def _technical(code: str, reference: pd.DataFrame) -> pd.DataFrame:
    """`technical-daily.v1` columns aligned to `reference`'s rows."""
    daily, _ = tech.compute_technical(code, reference)
    frame = daily.set_index("Date")
    if not frame.index.equals(reference.index):
        raise AssertionError(f"{code}: technical rows differ from the prepared rows")
    return frame


def event_rows(
    code: str,
    reference: pd.DataFrame,
    share_factor: pd.Series,
    *,
    industry: str | None,
    bench_close: _Floats,
    bench_valid: _Bools,
    last: int,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """One row per event of one stock, with everything WP1 counts; plus the stock's tallies.

    `reference` is one code of `reference_factor_adjusted` on the study calendar (every position
    present); `share_factor` is `restatement_factor` of the same rows read as `permanent_adjusted`;
    `bench_close` / `bench_valid` are 0050's adjusted closes on the same calendar; `last` is the
    calendar position of the study's final session.
    """
    missing = [name for name in REQUIRED if name not in reference]
    if missing:
        raise ValueError(f"{code}: missing columns {missing}")
    n = len(reference)
    if len(share_factor) != n or len(bench_close) != n or len(bench_valid) != n:
        raise ValueError(f"{code}: every input must have the calendar's length")
    if not 0 <= last < n:
        raise ValueError("last must be a calendar position")
    masked, bad_ohlc = prepared_valid(reference)
    bars = _bars(masked)
    volume = vbp.StockBars.from_prepared(masked, share_factor)
    technical = _technical(code, masked)
    states_input = pd.DataFrame(
        {
            "Close": bars.close,
            "High": bars.high,
            "Low": bars.low,
            "Quality": bars.valid,
            **{name: _floats(technical, name) for name in (*SMAS, "EMA20")},
        },
        index=reference.index,
    )
    ma1 = price_states(states_input)["ma1"].to_numpy()
    qualification = daily_qualification(masked, ordinary_reference=True)
    eligible = qualification["base_eligible"].to_numpy(dtype=bool)
    turnover = qualification["prior20_raw_turnover_thousand_twd"].to_numpy(dtype=np.float64, na_value=np.nan) * 1000.0
    atr = _floats(technical, "ATR14")
    sma = [_floats(technical, name) for name in SMAS]
    bands = mbt.volume_bands(volume)
    lines = mbt.price_lines(bars)
    shares_valid = np.isfinite(volume.shares)
    electronics = _state(mbt.electronics(industry))
    valid_days = np.flatnonzero(bars.valid)
    tally = {
        "rows": n,
        "valid_rows": int(bars.valid.sum()),
        "quality_true_bad_ohlc": bad_ohlc,
        "ma1_days": int((ma1 == 1).sum()),
        "ma1_unknown_days": int((ma1 == -1).sum()),
        "ma1_eligible_days": int(((ma1 == 1) & eligible).sum()),
        "last_valid": int(valid_days[-1]) if len(valid_days) else -1,
    }
    rows: list[dict[str, Any]] = []
    dates = cast(pd.DatetimeIndex, reference.index)
    for t0 in mbt.select_events(ma1, eligible):
        atr0 = float(atr[t0])
        vol = mbt.flags(bars, bands, t0, atr0)
        price = mbt.flags(bars, lines, t0, atr0)
        group = mbt.main_group(vol)
        control = mbt.controls(bars, t0, float(sma[3][t0]), atr0, float(turnover[t0]))
        atr_ok = math.isfinite(atr0) and atr0 > 0
        controls_known = all(math.isfinite(v) for v in control.values())
        reason = next(
            (
                name
                for name, applies in zip(
                    REASONS,
                    (not atr_ok, t0 + mbt.HORIZON > last, group == "unknown", not controls_known),
                    strict=True,
                )
                if applies
            ),
            None,
        )
        stamp = cast(pd.Timestamp, dates[t0])
        rows.append({
            "code": code,
            "t0": int(t0),
            "date": stamp,
            "year": int(stamp.year),
            "atr0": atr0,
            "flag_a": vol.a.state,
            "flag_s": vol.s,
            "flag_r": vol.r,
            "group": group,
            "g0_kind": mbt.g0_kind(bands, t0) if group == "G0" else None,
            "price_a": price.a.state,
            "price_s": price.s,
            "price_r": price.r,
            **control,
            "w1": _state(mbt.w1(sma, atr, t0)),
            "w2": _state(mbt.w2(volume.shares, shares_valid, t0)),
            "w3": _state(mbt.w3(bars, t0)),
            "w4": _state(mbt.w4(bars, t0)),
            "electronics": electronics,
            "market_up": _state(mbt.market_up(bench_close, bench_valid, t0)),
            "industry": industry,
            "past_cutoff": t0 + mbt.HORIZON > last,
            "controls_known": controls_known,
            "unknown_reason": reason,
        })
    events = pd.DataFrame(rows)
    assert_no_outcome(events)
    tally["events"] = len(events)
    return events, tally


def assert_no_outcome(events: pd.DataFrame) -> None:
    leaked = sorted(OUTCOME_COLUMNS.intersection(events.columns))
    if leaked:
        raise AssertionError(f"an outcome column reached WP1: {leaked}")


# --- counts ---------------------------------------------------------------------------------------


def _side(frame: pd.DataFrame) -> dict[str, Any]:
    """Events, stocks and years of one side, with the event part of V4's minimum (no outcome part)."""
    per_year = frame.groupby("year").size() if len(frame) else pd.Series(dtype=np.int64)
    years = int((per_year >= mbt.MIN_YEAR_EVENTS).sum())
    stocks = int(frame["code"].nunique()) if len(frame) else 0
    return {
        "events": len(frame),
        "stocks": stocks,
        "years_with_10_events": years,
        "event_part_of_minimum": len(frame) >= mbt.MIN_EVENTS and stocks >= mbt.MIN_STOCKS and years >= mbt.MIN_YEARS,
        "per_year": {int(cast(Any, y)): int(c) for y, c in per_year.items()},
    }


def _binary(events: pd.DataFrame, column: str, value: str | Sequence[str]) -> pd.Series:
    values = [value] if isinstance(value, str) else list(value)
    return cast(pd.Series, events[column]).isin(values).astype(np.int8)


def independent_flags(events: pd.DataFrame) -> pd.DataFrame:
    """0/1 columns `A`, `S`, `R` (volume bands) and `A_price`, `S_price` (price lines)."""
    return pd.DataFrame(
        {
            "A": _binary(events, "flag_a", ("A1", "A2", "A3")),
            "S": _binary(events, "flag_s", "S"),
            "R": _binary(events, "flag_r", "R"),
            "A_price": _binary(events, "price_a", ("A1", "A2", "A3")),
            "S_price": _binary(events, "price_s", "S"),
        },
        index=events.index,
    )


def _states(series: pd.Series, order: Sequence[str]) -> dict[str, int]:
    counts = {str(k): int(v) for k, v in series.value_counts(dropna=False).items()}
    return {state: counts.get(state, 0) for state in order}


def summarize(events: pd.DataFrame, stocks: Mapping[str, Mapping[str, int]], last: int) -> dict[str, Any]:
    """The WP1 counts (mission V9) from `event_rows` output; reads no outcome.

    `stocks` maps every universe code that was read to its tally from `event_rows`.
    """
    assert_no_outcome(events)
    if not len(events):
        raise ValueError("no events")
    reasons = events["unknown_reason"]
    waterfall = {"events_after_cooldown": len(events)}
    remaining = len(events)
    for reason in REASONS:
        dropped = int(reasons.eq(reason).sum())
        remaining -= dropped
        waterfall[reason] = dropped
    waterfall["main_sample"] = remaining
    main = events.loc[reasons.isna()]

    groups = {name: _side(main.loc[main["group"].eq(name)]) for name in mbt.GROUPS}
    comparisons: dict[str, Any] = {}
    for name, (side_a, side_b, _) in mbt.CONTRASTS.items():
        a = main.loc[main["group"].isin(side_a)]
        b = main.loc[main["group"].eq(side_b)]
        cells = mbt.overlap(main, side_a, [side_b])
        comparisons[name] = {
            "a": list(side_a),
            "b": side_b,
            "side_a": _side(a),
            "side_b": _side(b),
            "overlap_cells": cells.cells,
            "overlap_sparse_share": cells.share,
            "overlap_sparse_over_20pct": cells.flag,
            "overlap_table": cells.table.reset_index().to_dict(orient="records"),
        }

    # flags on every event that V2 keeps (ATR0 positive, window inside the study); group and controls need not be known
    flaggable = events.loc[~reasons.isin(REASONS[:2])]
    flag_states = {
        "volume_bands": {
            "A": _states(flaggable["flag_a"], FLAG_A_STATES),
            "S": _states(flaggable["flag_s"], FLAG_S_STATES),
            "R": _states(flaggable["flag_r"], FLAG_R_STATES),
        },
        "price_lines": {
            "A": _states(flaggable["price_a"], FLAG_A_STATES),
            "S": _states(flaggable["price_s"], FLAG_S_STATES),
            "R": _states(flaggable["price_r"], FLAG_R_STATES),
        },
    }
    known3 = flaggable.loc[flaggable["flag_a"].ne("unknown") & flaggable["flag_s"].ne("unknown") & flaggable["flag_r"].ne("unknown")]
    bits = independent_flags(known3)
    overlap_flags = {
        "events_with_three_flags_known": len(known3),
        "A": int(bits["A"].sum()),
        "S": int(bits["S"].sum()),
        "R": int(bits["R"].sum()),
        "A_and_S": int((bits["A"] & bits["S"]).sum()),
        "A_and_R": int((bits["A"] & bits["R"]).sum()),
        "S_and_R": int((bits["S"] & bits["R"]).sum()),
        "A_and_S_and_R": int((bits["A"] & bits["S"] & bits["R"]).sum()),
        "none": int((~(bits["A"].astype(bool) | bits["S"].astype(bool) | bits["R"].astype(bool))).sum()),
    }

    # X family samples: controls known and the three band flags known; X3/X4 also the two price flags
    x12 = known3.loc[known3["controls_known"].astype(bool)]
    bits12 = independent_flags(x12)
    x34 = x12.loc[x12["price_a"].ne("unknown") & x12["price_s"].ne("unknown")]
    bits34 = independent_flags(x34)
    x_family = {
        "X1": {"sample": len(x12), "A=1": _side(x12.loc[bits12["A"].eq(1)]), "A=0": _side(x12.loc[bits12["A"].eq(0)])},
        "X2": {"sample": len(x12), "S=1": _side(x12.loc[bits12["S"].eq(1)]), "S=0": _side(x12.loc[bits12["S"].eq(0)])},
        "X3": {"sample": len(x34), "A=1": _side(x34.loc[bits34["A"].eq(1)]), "A=0": _side(x34.loc[bits34["A"].eq(0)])},
        "X4": {"sample": len(x34), "S=1": _side(x34.loc[bits34["S"].eq(1)]), "S=0": _side(x34.loc[bits34["S"].eq(0)])},
        "price_flags_in_X34": {"A_price": int(bits34["A_price"].sum()), "S_price": int(bits34["S_price"].sum())},
    }
    w_family = {
        name: {
            "unknown": int(main[name].eq(-1).sum()),
            "1": _side(main.loc[main[name].eq(1)]),
            "0": _side(main.loc[main[name].eq(0)]),
        }
        for name in W_NAMES
    }

    subgroups: dict[str, Any] = {}
    for dimension in SUBGROUPS:
        per: dict[str, Any] = {"unknown": int(main[dimension].eq(-1).sum())}
        for name in ("P1", "P3"):
            side_a, side_b, _ = mbt.CONTRASTS[name]
            for level in (1, 0):
                part = main.loc[main[dimension].eq(level)]
                per[f"{name}:{dimension}={level}"] = {
                    "side_a": _side(part.loc[part["group"].isin(side_a)]),
                    "side_b": _side(part.loc[part["group"].eq(side_b)]),
                }
        subgroups[dimension] = per

    g0 = main.loc[main["group"].eq("G0")]
    universe_last = [int(t["last_valid"]) for t in stocks.values()]
    tallies = {
        key: int(sum(int(t[key]) for t in stocks.values()))
        for key in ("rows", "valid_rows", "quality_true_bad_ohlc", "ma1_days", "ma1_unknown_days", "ma1_eligible_days")
    }
    return {
        "definition": DEFINITION_ID,
        "outcome_read": False,
        "minimum_note": (
            "event_part_of_minimum covers events >= 300, stocks >= 100, years with >= 10 events >= 8; the Y = 1 / Y = 0 >= 50 part needs outcomes and is WP2's"
        ),
        "universe": {
            "stocks_read": len(stocks),
            "stocks_with_events": int(events["code"].nunique()),
            "stocks_in_main_sample": int(main["code"].nunique()),
            "stocks_without_valid_rows": int(sum(v < 0 for v in universe_last)),
            "stocks_last_valid_before_cutoff": int(sum(0 <= v < last for v in universe_last)),
            "stocks_with_quality_true_bad_ohlc": int(sum(int(t["quality_true_bad_ohlc"]) > 0 for t in stocks.values())),
            **tallies,
        },
        "waterfall": waterfall,
        "control_unknown_by_variable": {name: int(events.loc[reasons.eq("control_unknown"), name].isna().sum()) for name in mbt.CONTROLS},
        "groups": groups,
        "g0_kind": {"no_band": int(g0["g0_kind"].eq("no_band").sum()), "away": int(g0["g0_kind"].eq("away").sum())},
        "comparisons": comparisons,
        "flag_states": flag_states,
        "flag_overlap": overlap_flags,
        "x_family": x_family,
        "w_family": w_family,
        "subgroups": subgroups,
        "main_events_per_year": {int(cast(Any, y)): int(c) for y, c in main.groupby("year").size().items()},
    }
