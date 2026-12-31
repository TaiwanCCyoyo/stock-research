"""Does Lei's bottom 2B or W bottom help? Events, same-day controls, outcomes, failure and one trade (`lei-bottom.v1`).

Rules follow the preregistration `tasks/20261223-lei-bottom-patterns/mission.md` (V1-V3, V5-V7); the
estimates and verdicts are in `lei_bottom_scoring_v1`, the WP1 counts in `lei_bottom_counts_v1`.
Details the mission leaves to the program are listed in `cards/lei-bottom.md` of that task.

Pure functions over arrays a caller has already read; no reader lives here and the tests read no
market data. Every index is a position on the study calendar (`pr17_calendar()`).

- known at t0's close (the only ones WP1 may use): `merge_states`, `select_events`, `covariates`,
  `proven_none`, `condition_support`, `percentile_ranks`, `choose_controls`, `standardized_differences`;
- read prices after t0 (WP2 only, behind `lei_bottom_run_v1.open_outcomes`): `race`, `later_return`,
  `first_failure`, `trade`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray

from research_core import ma_bull_terrain_v1 as mbt

DEFINITION_ID = "lei-bottom.v1"

COOLDOWN = 120  # a later event must be more than 120 sessions after the last kept one
HORIZON = 120
SHORT_HORIZON = 20  # O20
BARRIER_ATR = 4.0
FIRST_YEAR, LAST_YEAR, SPLIT_YEAR = 2011, 2026, 2018
CALIPER = 0.25
MIN_CONTROLS, MAX_CONTROLS = 3, 5
COVARIATES = ("ret20", "ret60", "dd120", "atrp", "liq")
S7_NEAR, S7_FAR = 121, 500  # same-stock controls: sessions away from t0
QUIET_SESSIONS = 20  # S8: no signal on t0-20..t0
BALANCE_OK, BALANCE_LIMIT = 0.10, 0.25
MAX_UNMATCHED = 0.20
MAX_UNKNOWN = 0.10
ENTRY_WINDOW = 5
FEE, TAX = 0.001425, 0.003
SLIPPAGE, SLIPPAGE_HIGH = 0.001, 0.003
LIQUID_TURNOVER = 30_000_000.0
TIE_DECIMALS = 12  # rank distances equal up to floating-point noise are ties
EPS = 1e-12

UP, DOWN, UNDECIDED, UNKNOWN = 1, 2, 3, 4
UNKNOWN_REASONS = ("suspended", "missing", "ended")

_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]
_States = NDArray[np.int8]
_Ints = NDArray[np.int64]


# --- events (V1) --------------------------------------------------------------------------------------


def merge_states(*columns: ArrayLike) -> _States:
    """One daily state from several: 1 when any is 1, else -1 when any is unknown, else 0."""
    stack = np.vstack([np.asarray(c, dtype=np.int8) for c in columns])
    if not np.isin(stack, (-1, 0, 1)).all():
        raise ValueError("states must be -1, 0 or 1")
    return np.where((stack == 1).any(axis=0), 1, np.where((stack == -1).any(axis=0), -1, 0)).astype(np.int8)


def select_events(state: ArrayLike, eligible: ArrayLike, first: int, stop: int) -> tuple[int, ...]:
    """Days in [first, stop] with state 1 on an eligible day, earliest first, each more than `COOLDOWN` sessions after the last.

    Nothing that happens later (a target, a failure, an exclusion) releases the cooldown.
    """
    days = np.flatnonzero((np.asarray(state) == 1) & np.asarray(eligible, dtype=bool))
    kept: list[int] = []
    for day in days[(days >= first) & (days <= stop)]:
        if not kept or int(day) - kept[-1] > COOLDOWN:
            kept.append(int(day))
    return tuple(kept)


def proven_none(states: Sequence[ArrayLike], sessions: int = 1) -> _Bools:
    """Days on which every state is a proven 0 on each of the last `sessions` sessions (the day included)."""
    zero = np.logical_and.reduce([np.asarray(s) == 0 for s in states])
    count = np.concatenate(([0], np.cumsum(zero)))
    out = np.zeros(len(zero), dtype=bool)
    if len(zero) >= sessions:
        out[sessions - 1 :] = count[sessions:] - count[:-sessions] == sessions
    return out


# --- matching inputs, known at t0's close (V2, V6 I family) -------------------------------------------


def covariates(close: _Floats, valid: _Bools, atr: _Floats, turnover20: _Floats) -> dict[str, _Floats]:
    """The five matching variables of every day, plus `ret5` (S10 and description); NaN where unknown."""
    c = np.where(valid, close, np.nan)
    n = len(c)

    def back(k: int) -> _Floats:
        out = np.full(n, np.nan)
        if n > k:
            out[k:] = c[k:] / c[:-k] - 1
        return out

    peak = cast(pd.Series, pd.Series(c).rolling(120, min_periods=1).max()).to_numpy(dtype=np.float64).copy()
    peak[: 120 - 1] = np.nan  # the calendar must hold the whole window
    good_atr = np.isfinite(atr) & (atr > 0)
    good_turnover = np.isfinite(turnover20) & (turnover20 >= 0)
    return {
        "ret20": back(20),
        "ret60": back(60),
        "dd120": c / peak - 1,
        "atrp": np.where(good_atr, atr, np.nan) / c,
        "liq": np.where(valid & good_turnover, np.log1p(np.where(good_turnover, turnover20, 0.0)), np.nan),
        "ret5": back(5),
    }


def condition_support(bars: mbt.Bars, bands: mbt.BandSource, t0: int) -> int:
    """「站在舊支撐上」: the band below at t0-20's close was touched in t0-19..t0 and C0 is not below its low edge.

    1, 0, or -1 when that band is unknown or a day of t0-19..t0 is not valid.
    """
    view = bands(t0 - 20)
    window = slice(t0 - 19, t0 + 1)
    if t0 < 20 or not view.known or not bars.valid[window].all():
        return -1
    zone = view.below
    if zone is None:
        return 0
    return int(bool((bars.low[window] <= zone.high).any()) and float(bars.close[t0]) >= zone.low)


# --- same-day ranks and controls (V2) -------------------------------------------------------------------


def percentile_ranks(values: ArrayLike) -> _Floats:
    """Column by column: (average rank - 0.5) / n over the rows given; every value must be known."""
    x = np.asarray(values, dtype=np.float64)
    if x.ndim != 2 or not np.isfinite(x).all():
        raise ValueError("ranks need a table without unknown values")
    if not len(x):
        return x.copy()
    return (pd.DataFrame(x).rank(method="average").to_numpy(dtype=np.float64) - 0.5) / len(x)


@dataclass(frozen=True, eq=False)
class Chosen:
    """Row numbers of the kept controls (nearest first) and their distances; `in_caliper` counts every candidate inside."""

    rows: _Ints
    distance: _Floats
    in_caliper: int

    @property
    def matched(self) -> bool:
        return len(self.rows) >= MIN_CONTROLS


def choose_controls(event_rank: _Floats, ranks: _Floats, candidates: _Bools, ties: Sequence[ArrayLike]) -> Chosen:
    """Up to five nearest `candidates` whose ranks all lie within the caliper of the event's.

    Distance is the sum of squared rank differences. `ties` are the tie-break keys, most important
    first, smaller wins. Fewer than three inside the caliper means the event is unmatched.
    """
    rows = np.flatnonzero(candidates)
    gap = ranks[rows] - event_rank
    inside = (np.abs(gap) <= CALIPER + EPS).all(axis=1)
    rows, gap = rows[inside], gap[inside]
    distance = np.round((gap**2).sum(axis=1), TIE_DECIMALS)
    keys = [np.asarray(t)[rows] for t in ties]
    order = np.lexsort((*reversed(keys), distance))[:MAX_CONTROLS]
    if len(rows) < MIN_CONTROLS:
        return Chosen(np.empty(0, dtype=np.int64), np.empty(0), len(rows))
    return Chosen(rows[order].astype(np.int64), distance[order], len(rows))


def standardized_differences(events: _Floats, controls: _Floats, control_weight: _Floats) -> _Floats:
    """(event mean - weighted control mean) / population SD of the events, per column.

    A column with no variation among the events is 0 when the means are equal, else infinite (not comparable).
    """
    if not len(events) or not len(controls):
        return np.full(events.shape[1], np.nan)
    difference = events.mean(axis=0) - np.average(controls, axis=0, weights=control_weight)
    spread = events.std(axis=0)
    flat = spread <= EPS
    difference = np.where(np.abs(difference) <= EPS, 0.0, difference)
    return np.where(flat, np.where(difference == 0, 0.0, np.copysign(np.inf, difference)), difference / np.where(flat, 1.0, spread))


def comparability(differences: _Floats, unmatched_share: float) -> str:
    """V2 table: comparable, limited (reported beside S9) or not_comparable."""
    worst = float(np.max(np.abs(differences))) if len(differences) else math.nan
    if not math.isfinite(worst) or worst > BALANCE_LIMIT or not unmatched_share <= MAX_UNMATCHED:
        return "not_comparable"
    return "comparable" if worst <= BALANCE_OK else "limited"


# --- outcomes: read prices after t0 (V3) ------------------------------------------------------------------


@dataclass(frozen=True)
class Race:
    """`kind` is UP, DOWN, UNDECIDED or UNKNOWN; `day` the sessions after t0 of the deciding (or unknown) day."""

    kind: int
    day: int | None
    lower_unreachable: bool  # C0 - 4 ATR0 <= 0


def race(close: _Floats, valid: _Bools, t0: int, atr0: float, last: int, horizon: int = HORIZON, skip_missing: bool = False) -> Race:
    """First of close >= C0 + 4 ATR0 (UP), close <= C0 - 4 ATR0 (DOWN) or a non-valid day (UNKNOWN), day by day.

    `skip_missing` (S3) steps over non-valid days instead. Comparisons allow only floating-point noise.
    """
    if not (0 <= t0 and t0 + horizon <= last < len(close)):
        raise IndexError("the outcome window must lie inside the study")
    if not valid[t0] or not (math.isfinite(atr0) and atr0 > 0):
        raise ValueError("t0 needs a valid close and a positive ATR")
    c0 = float(close[t0])
    upper, lower = c0 + BARRIER_ATR * atr0, c0 - BARRIER_ATR * atr0
    window = slice(t0 + 1, t0 + 1 + horizon)
    ok = valid[window]
    c = np.where(ok, close[window], np.nan)
    with np.errstate(invalid="ignore"):
        up = c >= upper - mbt.REL_TOL * abs(upper)
        down = c <= lower + mbt.REL_TOL * abs(lower)
    stops = up | down if skip_missing else up | down | ~ok
    hits = np.flatnonzero(stops)
    unreachable = lower <= 0
    if not len(hits):
        return Race(UNDECIDED, None, unreachable)
    k = int(hits[0])
    kind = UP if up[k] else DOWN if down[k] else UNKNOWN
    return Race(kind, k + 1, unreachable)


def unknown_reason(status: NDArray[np.int8], day: int, last: int) -> str:
    """Why `day` is not valid: ended (no valid day from it through `last`), suspended or missing."""
    if not (status[day : last + 1] == mbt.DAY_VALID).any():
        return "ended"
    return "suspended" if status[day] == mbt.DAY_SUSPENDED else "missing"


def later_return(close: _Floats, valid: _Bools, t0: int, sessions: int, last: int) -> float:
    d = t0 + sessions
    return float(close[d] / close[t0] - 1) if d <= last and valid[d] else math.nan


# --- pattern failure and one trade (V7, event side only) ----------------------------------------------------


@dataclass(frozen=True)
class Failure:
    """`state` is failed (first day in `day`), held or unknown (a non-valid day came first)."""

    state: str
    day: int | None = None


def first_failure(price: _Floats, valid: _Bools, t0: int, reference: float, sessions: int) -> Failure:
    """First of t0+1..t0+sessions with price < reference; pass Low for intraday, Close for the close version."""
    if t0 + sessions >= len(price):
        raise IndexError("the failure window must lie inside the data")
    for d in range(t0 + 1, t0 + sessions + 1):
        if not valid[d]:
            return Failure("unknown", d)
        if mbt.below(float(price[d]), reference):
            return Failure("failed", d)
    return Failure("held")


@dataclass(frozen=True)
class Trade:
    """`status`: no_entry, decided_before_entry, unsettled, not_comparable (settled without a 0050 open) or settled.

    `net` has the usual slippage, `net_high` 0.3% a side; `below_reference` is how far the exit open lies
    under the failure price (positive is lower). For an unsettled trade `last_close` is the net return at
    the last valid close, a sensitivity only.
    """

    status: str
    signal: str | None = None  # target, failure or expiry
    entry: int | None = None
    exit: int | None = None
    net: float = math.nan
    net_high: float = math.nan
    bench: float = math.nan
    excess: float = math.nan
    holding: int | None = None
    drawdown: float = math.nan
    below_reference: float = math.nan
    last_close: float = math.nan


def net_return(entry_open: float, exit_open: float, slippage: float = SLIPPAGE) -> float:
    return exit_open * (1 - slippage) * (1 - FEE - TAX) / (entry_open * (1 + slippage) * (1 + FEE)) - 1


def exit_signal(close: _Floats, valid: _Bools, t0: int, atr0: float, reference: float) -> tuple[str, int]:
    """The first close from t0+1 at or above the target or below the reference, else expiry on t0+120."""
    target = float(close[t0]) + BARRIER_ATR * atr0
    for d in range(t0 + 1, t0 + HORIZON + 1):
        if not valid[d]:
            continue
        if mbt.at_least(float(close[d]), target):
            return "target", d
        if mbt.below(float(close[d]), reference):
            return "failure", d
    return "expiry", t0 + HORIZON


def trade(bars: mbt.Bars, t0: int, atr0: float, reference: float, last: int, bench_open: _Floats, bench_valid: _Bools) -> Trade:
    """Buy at the first fillable open of t0+1..t0+5, sell at the first fillable open after the exit signal."""
    if t0 + HORIZON > last:
        raise IndexError("the trade window must lie inside the study")
    fillable = bars.fillable

    def first(start: int, stop: int) -> int | None:
        hits = np.flatnonzero(fillable[start : stop + 1]) if start <= stop else np.empty(0, dtype=np.int64)
        return start + int(hits[0]) if len(hits) else None

    entry = first(t0 + 1, min(t0 + ENTRY_WINDOW, last))
    if entry is None:
        return Trade("no_entry")
    signal, day = exit_signal(bars.close, bars.valid, t0, atr0, reference)
    if day < entry:
        return Trade("decided_before_entry", signal, entry)
    entry_open = float(bars.open[entry])
    leave = first(day + 1, last)
    if leave is None:
        seen = np.flatnonzero(bars.valid[entry : last + 1])
        return Trade("unsettled", signal, entry, last_close=net_return(entry_open, float(bars.close[entry + int(seen[-1])])))
    exit_open = float(bars.open[leave])
    net = net_return(entry_open, exit_open)
    held = bars.close[entry:leave][bars.valid[entry:leave]]
    pair = bench_open[[entry, leave]]
    comparable = bool(bench_valid[entry] and bench_valid[leave] and np.isfinite(pair).all() and (pair > 0).all())
    bench = float(pair[1] / pair[0] - 1) if comparable else math.nan
    return Trade(
        "settled" if comparable else "not_comparable",
        signal,
        entry,
        leave,
        net,
        net_return(entry_open, exit_open, SLIPPAGE_HIGH),
        bench,
        net - bench,
        leave - entry,
        min(0.0, float(held.min()) / entry_open - 1),
        1 - exit_open / reference,
    )
