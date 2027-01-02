"""Stop (S01-S14) and buy-back (K1-K3) engine for the pattern-stops study (WP3/WP4).

Pure functions over one stock's aligned daily arrays; no reader, no benchmark,
no outcome label and no market data are touched here. Rules follow
``tasks/20261105-pattern-stops-high-multiples/mission.md`` M5-M9.

Conventions
-----------
* Days are integer positions in the stock's common calendar. ``t0`` is the
  event day; the anchor is ``close[t0]``. ``day_2`` is the first session whose
  close is at least twice the anchor (``None`` when the event never reached it).
* Signals use closes of days ``t0+1..min(t0+504, n-1)``; the fill is the next
  session with a valid Open (``delayed_fill`` when it is not the next session;
  unknown when no valid Open exists in ``s+1..s+5``).
* Three-valued conditions (1 true, 0 false, -1 unknown) follow
  ``strength_flags_v1``: an unknown day before the first true day makes the
  decision unknown. A signal can still be certain to be "not a kill" when it
  can only occur on or after ``day_2``.
* Only the first stop trigger and the first buy-back are recorded.
* The M2 outcome state is an explicit input (``M2_STATES``): ``high`` (needs ``day_2``),
  ``not_high`` (known never to reach 2x), ``unknown`` and ``censored``. ``day_2=None`` alone
  never means ``not_high``. Unknown and censored events are left out of every formal
  denominator (kill, rescue, buy-back, retention) and reported as ``n_m2_unknown`` and
  ``n_m2_censored``.
* Window policy (M8): an exit fill after ``t0+504`` is no exit in the window, so its
  buy-back is diagnostic only (``bb_status == "out_of_window_exit"``). An exit inside the
  window whose buy-back fill lands after ``t0+504`` is not a formal buy-back either
  (``"found_after_window"``); both keep ``bb_diag_status`` and ``bb_diag_extra_cost``.
* Buy-back status keeps ``not_run`` (K not selected), ``not_found`` (window complete, no
  signal) and ``data_ended`` (series ended before the buy-back window closed; unknown, never
  a known no-buy-back) apart.
* ``no_reference`` events (no usable structure/pivot level) are excluded from
  that stop's denominators and counted separately.

Confirmation lines (M6b, a secondary comparison)
------------------------------------------------
* T1-T5 look at closes of ``t0+1..t0+504``. Each day the stop is judged first, then the
  confirmation; a confirmation changes the exit rule from the next session on.
* A line that cannot be judged is never "not confirmed": a missing t0 reference is
  ``no_reference``; missing prices, or data ending before ``t0+504`` while still unconfirmed,
  are ``unknown``. Both leave the with/without comparison on both sides.
* Comparing different lines uses only the events on which all of them can be judged
  (``common_event_rows``). That set is built from T1-T5; T6 is compared with them separately on
  the events where all six can be judged, because a stock near its half-year high has no band
  above it and would shrink everyone's sample.

Support and resistance from volume by price
-------------------------------------------
S14 (close below support) and T6 (close above resistance) take their line as an input: the value
of ``support_line`` / ``resistance_line`` at ``t0``, fixed for the whole event, NaN when there is
none. ``lines_at`` of ``volume-by-price.v1`` produces them; later values are never read.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

LOGGER = logging.getLogger(__name__)
DEFINITION_ID = "stop-buyback-engine.v1"

STOP_IDS = ("S01", "S02", "S03", "S04", "S05", "S06", "S07a", "S07b", "S08", "S09", "S10", "S11", "S12", "S13", "S14")
BUYBACK_IDS = ("K1", "K2", "K3")
NO_BUYBACK = "none"
FIXED_STOP_PCT = {"S01": 0.07, "S02": 0.10, "S03": 0.15}
TRAILING_PCT = {"S10": 0.15, "S11": 0.20, "S12": 0.25}
WINDOW = 504
FILL_LOOKAHEAD = 5
K1_WINDOW = 3
K_LONG_WINDOW = 60
K1_VOLUME_MULTIPLE = 1.5
K1_VOLUME_DAYS = 20
K2_LOOKBACK = 20
DEFAULT_LIMIT_DOWN_RET = -0.095
PIVOT_K = 1.5
TWO_LEG_STOPS = ("S07a", "S07b")
M2_STATES = ("high", "not_high", "unknown", "censored")
M2_EXCLUDED = ("unknown", "censored")
CONFIRMATION_IDS = ("T1", "T2", "T3", "T4", "T5", "T6")
COMMON_LINES = ("T1", "T2", "T3", "T4", "T5")
HOLD_MODES = ("BE", "W60")
UNDECIDED_CONFIRMATION = ("no_reference", "unknown")
T3_ATR_MULTIPLE = 2.0
T4_RISING_DAYS = 3
T5_LOOKBACK = 20
T5_VOLUME_MULTIPLE = 1.5
INCLUDED_STATUSES = ("triggered", "not_triggered", "censored", "unknown")
EXIT_CATEGORIES = ("before_2x", "after_2x", "exit_no_2x", "no_exit", "unknown")
EXCLUDED_FROM_MAIN_FRONTIER = ("S07b",)

_FloatArray = NDArray[np.float64]


def _float_array(values: Any, n: int | None, name: str) -> _FloatArray:
    array = np.asarray(values, dtype=float)
    if array.ndim != 1 or (n is not None and len(array) != n):
        raise ValueError(f"{name} must be a 1-D array aligned with the calendar")
    return array


def _valid(values: _FloatArray) -> NDArray[np.bool_]:
    return np.isfinite(values) & (values > 0)


@dataclass(frozen=True, eq=False)
class StockSeries:
    """One stock's aligned daily inputs; optional inputs default to missing."""

    close: _FloatArray
    open: _FloatArray
    volume: _FloatArray
    sma5: _FloatArray
    sma10: _FloatArray
    sma20: _FloatArray
    sma60: _FloatArray
    raw_open: _FloatArray
    raw_high: _FloatArray
    raw_low: _FloatArray
    raw_close: _FloatArray
    trust_net: _FloatArray | None = None
    institutional_covered: NDArray[np.bool_] | None = None
    bottom_structure_low: _FloatArray | None = None
    top_structure_high: _FloatArray | None = None
    low_price: _FloatArray = field(default_factory=lambda: np.empty(0))
    low_confirmed: NDArray[np.int64] = field(default_factory=lambda: np.empty(0, dtype=np.int64))
    high_price: _FloatArray = field(default_factory=lambda: np.empty(0))
    high_confirmed: NDArray[np.int64] = field(default_factory=lambda: np.empty(0, dtype=np.int64))
    atr14: _FloatArray | None = None
    support_line: _FloatArray | None = None
    resistance_line: _FloatArray | None = None
    limit_down_ret: float = DEFAULT_LIMIT_DOWN_RET
    n: int = field(init=False)
    locked_down: NDArray[np.bool_] = field(init=False)
    trust: _FloatArray = field(init=False)
    covered: NDArray[np.bool_] = field(init=False)
    bottom_ref: _FloatArray = field(init=False)
    top_ref: _FloatArray = field(init=False)
    atr: _FloatArray = field(init=False)
    support: _FloatArray = field(init=False)
    resistance: _FloatArray = field(init=False)

    def __post_init__(self) -> None:
        n = len(np.asarray(self.close))
        if n == 0:
            raise ValueError("series must not be empty")
        for name in ("close", "open", "volume", "sma5", "sma10", "sma20", "sma60", "raw_open", "raw_high", "raw_low", "raw_close"):
            object.__setattr__(self, name, _float_array(getattr(self, name), n, name))
        nan = np.full(n, np.nan)
        for target, name in (
            ("trust", "trust_net"),
            ("bottom_ref", "bottom_structure_low"),
            ("top_ref", "top_structure_high"),
            ("atr", "atr14"),
            ("support", "support_line"),
            ("resistance", "resistance_line"),
        ):
            value = getattr(self, name)
            object.__setattr__(self, target, nan.copy() if value is None else _float_array(value, n, name))
        covered = np.zeros(n, dtype=bool) if self.institutional_covered is None else np.asarray(self.institutional_covered, dtype=bool)
        if covered.shape != (n,):
            raise ValueError("institutional_covered must be aligned with the calendar")
        object.__setattr__(self, "covered", covered)
        for kind in ("low", "high"):
            price = _float_array(getattr(self, f"{kind}_price"), None, f"{kind}_price")
            confirmed = np.asarray(getattr(self, f"{kind}_confirmed"), dtype=np.int64)
            if price.shape != confirmed.shape or (len(confirmed) and (confirmed.min() < 0 or confirmed.max() >= n)):
                raise ValueError("pivots must be aligned with valid calendar positions")
            order = np.argsort(confirmed, kind="stable")
            object.__setattr__(self, f"{kind}_price", price[order])
            object.__setattr__(self, f"{kind}_confirmed", confirmed[order])
        object.__setattr__(self, "n", n)
        raw_ok = _valid(self.raw_open) & _valid(self.raw_high) & _valid(self.raw_low) & _valid(self.raw_close)
        flat = (self.raw_open == self.raw_high) & (self.raw_high == self.raw_low) & (self.raw_low == self.raw_close)
        previous = np.concatenate(([np.nan], self.raw_close[:-1]))
        with np.errstate(invalid="ignore", divide="ignore"):
            drop = self.raw_close / previous - 1
        locked = raw_ok & flat & _valid(previous) & (drop <= self.limit_down_ret)
        object.__setattr__(self, "locked_down", locked)

    @classmethod
    def from_frame(
        cls,
        frame: pd.DataFrame,
        pivots: pd.DataFrame | None = None,
        *,
        limit_down_ret: float = DEFAULT_LIMIT_DOWN_RET,
    ) -> StockSeries:
        """Columns: Close, Open, Volume, SMA5/10/20/60, RawOpen/High/Low/Close; optional
        TrustNet, InstitutionalCovered, BottomStructureLow, TopStructureHigh, ATR14,
        SupportLine, ResistanceLine (read at the event day only).
        Pivots need ``kind``, ``k``, ``price`` and ``confirmation_index``."""

        def optional(name: str) -> Any:
            return frame[name].to_numpy(dtype=float, na_value=np.nan) if name in frame.columns else None

        lows = highs = pd.DataFrame({"price": [], "confirmation_index": []})
        if pivots is not None and len(pivots):
            lows = pivots.loc[(pivots["kind"] == "low") & (pivots["k"] == PIVOT_K)]
            highs = pivots.loc[(pivots["kind"] == "high") & (pivots["k"] == PIVOT_K)]
        covered = frame["InstitutionalCovered"].to_numpy(dtype=bool) if "InstitutionalCovered" in frame.columns else None
        return cls(
            close=frame["Close"].to_numpy(dtype=float, na_value=np.nan),
            open=frame["Open"].to_numpy(dtype=float, na_value=np.nan),
            volume=frame["Volume"].to_numpy(dtype=float, na_value=np.nan),
            sma5=frame["SMA5"].to_numpy(dtype=float, na_value=np.nan),
            sma10=frame["SMA10"].to_numpy(dtype=float, na_value=np.nan),
            sma20=frame["SMA20"].to_numpy(dtype=float, na_value=np.nan),
            sma60=frame["SMA60"].to_numpy(dtype=float, na_value=np.nan),
            raw_open=frame["RawOpen"].to_numpy(dtype=float, na_value=np.nan),
            raw_high=frame["RawHigh"].to_numpy(dtype=float, na_value=np.nan),
            raw_low=frame["RawLow"].to_numpy(dtype=float, na_value=np.nan),
            raw_close=frame["RawClose"].to_numpy(dtype=float, na_value=np.nan),
            trust_net=optional("TrustNet"),
            institutional_covered=covered,
            bottom_structure_low=optional("BottomStructureLow"),
            top_structure_high=optional("TopStructureHigh"),
            low_price=lows["price"].to_numpy(dtype=float),
            low_confirmed=lows["confirmation_index"].to_numpy(dtype=np.int64),
            high_price=highs["price"].to_numpy(dtype=float),
            high_confirmed=highs["confirmation_index"].to_numpy(dtype=np.int64),
            atr14=optional("ATR14"),
            support_line=optional("SupportLine"),
            resistance_line=optional("ResistanceLine"),
            limit_down_ret=limit_down_ret,
        )


@dataclass(frozen=True)
class FillResult:
    day: int | None
    delayed: bool = False
    price: float | None = None
    possibly_locked: bool = False
    alt_day: int | None = None
    alt_price: float | None = None
    reason: str | None = None


@dataclass(frozen=True)
class StopOutcome:
    """First trigger of one stop on one event.

    status: triggered | not_triggered | censored (calendar ends before t0+504 with no
    trigger) | unknown | no_reference | not_applicable (S07b outside coverage).
    ``unknown_day`` is the earliest session whose evidence is missing; any exit then
    has a signal day >= unknown_day.
    """

    stop_id: str
    status: str
    reason: str | None = None
    signal_day: int | None = None
    fill_day: int | None = None
    fill_price: float | None = None
    exit_price: float | None = None
    delayed_fill: bool = False
    possibly_locked: bool = False
    unknown_day: int | None = None
    ret: float | None = None
    ret_vs_open1: float | None = None
    ret_unlocked: float | None = None
    leg1_signal_day: int | None = None
    leg1_fill_day: int | None = None
    leg1_fill_price: float | None = None


@dataclass(frozen=True)
class BuybackOutcome:
    """First buy-back after a triggered stop; status found | not_found | data_ended | unknown."""

    buyback_id: str
    status: str
    reason: str | None = None
    signal_day: int | None = None
    fill_day: int | None = None
    fill_price: float | None = None
    delayed_fill: bool = False
    possibly_locked: bool = False
    unknown_day: int | None = None
    extra_cost: float | None = None


@dataclass(frozen=True)
class EventEvaluation:
    t0: int
    day_2: int | None
    stops: dict[str, StopOutcome]
    buybacks: dict[tuple[str, str], BuybackOutcome]
    m2_state: str


def resolve_m2_state(day_2: int | None, m2_state: str | None) -> str:
    """Validate the explicit M2 state; ``day_2=None`` alone is never read as ``not_high``."""
    if m2_state is None:
        if day_2 is None:
            raise ValueError("m2_state is required when day_2 is None (not_high, unknown or censored)")
        return "high"
    if m2_state not in M2_STATES:
        raise ValueError(f"unknown m2_state {m2_state!r}")
    if (m2_state == "high") != (day_2 is not None):
        raise ValueError("day_2 must be given exactly when m2_state is 'high'")
    return m2_state


# --- three-valued helpers ---------------------------------------------------------


def _tri(ok: NDArray[np.bool_], truth: NDArray[np.bool_]) -> NDArray[np.int8]:
    return np.where(ok, truth.astype(np.int8), np.int8(-1)).astype(np.int8)


def _tri_and(*conds: NDArray[np.int8]) -> NDArray[np.int8]:
    stacked = np.vstack(conds)
    return np.where((stacked == 0).any(axis=0), 0, np.where((stacked == -1).any(axis=0), -1, 1)).astype(np.int8)


def _tri_or(*conds: NDArray[np.int8]) -> NDArray[np.int8]:
    stacked = np.vstack(conds)
    return np.where((stacked == 1).any(axis=0), 1, np.where((stacked == -1).any(axis=0), -1, 0)).astype(np.int8)


def _less(a: _FloatArray, b: _FloatArray) -> NDArray[np.int8]:
    ok = _valid(a) & _valid(b)
    with np.errstate(invalid="ignore"):
        return _tri(ok, a < b)


def _resolve(cond: NDArray[np.int8], start: int) -> tuple[str, int | None]:
    """First decision of a three-valued series starting at absolute day ``start``."""
    true = np.flatnonzero(cond == 1)
    unknown = np.flatnonzero(cond == -1)
    first_true = start + int(true[0]) if len(true) else None
    first_unknown = start + int(unknown[0]) if len(unknown) else None
    if first_true is not None and (first_unknown is None or first_true < first_unknown):
        return "trigger", first_true
    if first_unknown is not None:
        return "unknown", first_unknown
    return "none", None


# --- fills ------------------------------------------------------------------------


def fill_after(series: StockSeries, signal_day: int) -> FillResult:
    """Next-session Open fill, delayed up to FILL_LOOKAHEAD sessions after the signal."""
    last = min(signal_day + FILL_LOOKAHEAD, series.n - 1)
    candidates = np.arange(signal_day + 1, last + 1)
    ok = candidates[_valid(series.open[candidates])] if len(candidates) else candidates
    if not len(ok):
        reason = "calendar_end" if signal_day + FILL_LOOKAHEAD > series.n - 1 else "no_fill_within_5"
        return FillResult(None, reason=reason)
    day = int(ok[0])
    locked = bool(series.locked_down[day])
    alt_day: int | None = None
    if locked:
        alt_last = min(day + FILL_LOOKAHEAD, series.n - 1)
        alt_candidates = [d for d in range(day + 1, alt_last + 1) if _valid(series.open[d : d + 1])[0] and not series.locked_down[d]]
        alt_day = alt_candidates[0] if alt_candidates else None
    return FillResult(
        day=day,
        delayed=day != signal_day + 1,
        price=float(series.open[day]),
        possibly_locked=locked,
        alt_day=alt_day,
        alt_price=float(series.open[alt_day]) if alt_day is not None else None,
    )


# --- stop conditions ---------------------------------------------------------------


def _s13_reference(series: StockSeries, t0: int, days: NDArray[np.int64]) -> _FloatArray:
    """Reference low per signal day: latest low confirmed <= day-1 (point in time).

    While no low has been confirmed after t0, the t0 reference applies: the latest low
    confirmed at t0 when it is below the anchor, otherwise the highest low confirmed at
    t0 that is strictly below the anchor (the strength-flags Y3 rule). ``nan`` = none."""
    anchor = series.close[t0]
    confirmed = series.low_confirmed
    price = series.low_price
    known_at_t0 = confirmed <= t0
    reference0 = np.nan
    if known_at_t0.any():
        latest = price[known_at_t0][-1]
        if latest < anchor:
            reference0 = float(latest)
        else:
            below = price[known_at_t0 & (price < anchor)]
            reference0 = float(below.max()) if len(below) else np.nan
    out = np.full(len(days), reference0)
    after = np.flatnonzero(confirmed > t0)
    for position, day in enumerate(days):
        usable = after[confirmed[after] <= day - 1]
        if len(usable):
            out[position] = price[usable[-1]]
    return out


def _line_at(values: _FloatArray, t0: int, anchor: float, side: int) -> float | None:
    """The volume-by-price line at t0, or None. ``side`` is -1 for support and 1 for resistance."""
    line = float(values[t0])
    if np.isnan(line):
        return None
    if not (np.isfinite(line) and line > 0 and (line - anchor) * side > 0):
        raise ValueError("a support line must lie below the t0 close and a resistance line above it")
    return line


def _stop_condition(series: StockSeries, t0: int, stop_id: str, days: NDArray[np.int64]) -> tuple[NDArray[np.int8], bool]:
    """Three-valued trigger per signal day and whether any reference level existed."""
    close = series.close[days]
    anchor = series.close[t0]
    if stop_id in FIXED_STOP_PCT:
        level = (1 - FIXED_STOP_PCT[stop_id]) * anchor
        return _tri(_valid(close), close <= level), True
    if stop_id == "S04":
        return _less(close, series.sma20[days]), True
    if stop_id == "S05":
        return _less(close, series.sma60[days]), True
    if stop_id == "S06":
        below = _less(close, series.sma60[days])
        run = np.zeros(len(days), dtype=np.int8)
        if len(days) >= 3:
            run[2:] = _tri_and(below[:-2], below[1:-1], below[2:])
        return run, True
    if stop_id == "S08":
        past_index = days - 20
        past = np.where(past_index >= 0, series.close[np.maximum(past_index, 0)], np.nan)
        return _less(close, past), True
    if stop_id in TRAILING_PCT:
        running = np.fmax.accumulate(np.concatenate(([anchor], np.where(_valid(close), close, -np.inf))))[1:]
        return _tri(_valid(close), close <= (1 - TRAILING_PCT[stop_id]) * running), True
    if stop_id == "S09":
        reference = series.bottom_ref[days - 1]
        present = _valid(reference)
        cond = np.where(present, _less(close, np.where(present, reference, np.nan)), 0).astype(np.int8)
        return np.where(~_valid(close) & present, -1, cond).astype(np.int8), bool(present.any())
    if stop_id == "S13":
        reference = _s13_reference(series, t0, days)
        present = _valid(reference)
        cond = np.where(present, _less(close, np.where(present, reference, np.nan)), 0).astype(np.int8)
        return np.where(~_valid(close) & present, -1, cond).astype(np.int8), bool(present.any())
    if stop_id == "S14":
        line = _line_at(series.support, t0, float(anchor), -1)
        return _less(close, np.full(len(days), np.nan if line is None else line)), line is not None
    raise ValueError(f"unknown stop id {stop_id!r}")


def _fill_fields(series: StockSeries, fill: FillResult, anchor: float, t0: int) -> dict[str, Any]:
    price = fill.price
    open1 = series.open[t0 + 1] if t0 + 1 < series.n else np.nan
    unlocked = fill.alt_price if fill.possibly_locked else price
    return {
        "fill_day": fill.day,
        "fill_price": price,
        "delayed_fill": fill.delayed,
        "possibly_locked": fill.possibly_locked,
        "ret": None if price is None else price / anchor - 1,
        "ret_vs_open1": None if price is None or not _valid(np.array([open1]))[0] else price / float(open1) - 1,
        "ret_unlocked": None if unlocked is None else unlocked / anchor - 1,
    }


def _first_leg(series: StockSeries, leg1_day: int) -> dict[str, Any]:
    fill = fill_after(series, leg1_day)
    return {"leg1_signal_day": leg1_day, "leg1_fill_day": fill.day, "leg1_fill_price": fill.price}


def _two_leg_exit(series: StockSeries, t0: int, stop_id: str, leg1_day: int, exit_day: int) -> StopOutcome:
    """Half sold on ``leg1_day``'s signal and the rest on ``exit_day``'s; the second fill is the exit."""
    anchor = float(series.close[t0])
    fill1 = fill_after(series, leg1_day)
    fill2 = fill_after(series, exit_day)
    leg1 = _first_leg(series, leg1_day)
    if fill2.day is None:
        return StopOutcome(stop_id, "unknown", f"unfillable_leg2:{fill2.reason}", signal_day=exit_day, unknown_day=exit_day, **leg1)
    both = fill1.price is not None and fill2.price is not None
    exit_price = (fill1.price + fill2.price) / 2 if both else None  # type: ignore[operator]
    open1 = series.open[t0 + 1] if t0 + 1 < series.n else np.nan
    unlocked2 = fill2.alt_price if fill2.possibly_locked else fill2.price
    unlocked1 = fill1.alt_price if fill1.possibly_locked else fill1.price
    unlocked = (unlocked1 + unlocked2) / 2 if unlocked1 is not None and unlocked2 is not None else None
    return StopOutcome(
        stop_id,
        "triggered",
        None if both else "leg1_unfillable",
        signal_day=exit_day,
        fill_day=fill2.day,
        fill_price=fill2.price,
        exit_price=exit_price,
        delayed_fill=fill2.delayed or fill1.delayed,
        possibly_locked=fill2.possibly_locked or fill1.possibly_locked,
        ret=None if exit_price is None else exit_price / anchor - 1,
        ret_vs_open1=None if exit_price is None or not _valid(np.array([open1]))[0] else exit_price / float(open1) - 1,
        ret_unlocked=None if unlocked is None else unlocked / anchor - 1,
        **leg1,
    )


def _two_leg(series: StockSeries, t0: int, stop_id: str, days: NDArray[np.int64], last: int, window_complete: bool) -> StopOutcome:
    leg1_kind, leg1_day = _resolve(_less(series.close[days], series.sma5[days]), t0 + 1)
    if leg1_kind == "unknown":
        return StopOutcome(stop_id, "unknown", "missing_price_leg1", unknown_day=leg1_day)
    if leg1_kind == "none":
        return StopOutcome(stop_id, "not_triggered" if window_complete else "censored")
    assert leg1_day is not None
    days2 = np.arange(leg1_day, last + 1)
    close2 = series.close[days2]
    below20 = _less(close2, series.sma20[days2])
    if stop_id == "S07a":
        cond2 = below20
    else:
        trust = series.trust[days2]
        trust_cond = np.where(series.covered[days2] & np.isfinite(trust), (trust < 0).astype(np.int8), -1).astype(np.int8)
        cond2 = _tri_or(_tri_and(_less(close2, series.sma10[days2]), trust_cond), below20)
    leg2_kind, leg2_day = _resolve(cond2, leg1_day)
    if leg2_kind == "unknown":
        return StopOutcome(stop_id, "unknown", "missing_evidence_leg2", unknown_day=leg2_day, **_first_leg(series, leg1_day))
    if leg2_kind == "none":
        return StopOutcome(stop_id, "not_triggered" if window_complete else "censored", **_first_leg(series, leg1_day))
    assert leg2_day is not None
    return _two_leg_exit(series, t0, stop_id, leg1_day, leg2_day)


def evaluate_stop(series: StockSeries, t0: int, stop_id: str, day_2: int | None = None) -> StopOutcome:
    """First trigger of ``stop_id`` for the event at ``t0`` (anchor = close[t0])."""
    if stop_id not in STOP_IDS:
        raise ValueError(f"unknown stop id {stop_id!r}")
    if not 0 <= t0 < series.n or not _valid(series.close[t0 : t0 + 1])[0]:
        raise ValueError("t0 must be a calendar position with a valid anchor close")
    if day_2 is not None and not t0 < day_2 <= t0 + WINDOW:
        raise ValueError("day_2 must lie within t0+1..t0+504")
    anchor = float(series.close[t0])
    last = min(t0 + WINDOW, series.n - 1)
    window_complete = t0 + WINDOW <= series.n - 1
    if last <= t0:
        return StopOutcome(stop_id, "censored", "no_future_days")
    if stop_id == "S07b" and not series.covered[t0]:
        return StopOutcome(stop_id, "not_applicable", "outside_institutional_coverage")
    days = np.arange(t0 + 1, last + 1)
    if stop_id in TWO_LEG_STOPS:
        return _two_leg(series, t0, stop_id, days, last, window_complete)
    cond, has_reference = _stop_condition(series, t0, stop_id, days)
    if not has_reference:
        return StopOutcome(stop_id, "no_reference", "no_reference_level")
    kind, day = _resolve(cond, t0 + 1)
    if kind == "unknown":
        return StopOutcome(stop_id, "unknown", "missing_price", unknown_day=day)
    if kind == "none":
        return StopOutcome(stop_id, "not_triggered" if window_complete else "censored")
    assert day is not None
    fill = fill_after(series, day)
    if fill.day is None:
        return StopOutcome(stop_id, "unknown", f"unfillable:{fill.reason}", signal_day=day, unknown_day=day)
    fields = _fill_fields(series, fill, anchor, t0)
    return StopOutcome(stop_id, "triggered", signal_day=day, exit_price=fill.price, **fields)


# --- buy-backs -----------------------------------------------------------------------


def _k1_condition(series: StockSeries, days: NDArray[np.int64]) -> NDArray[np.int8]:
    out = np.zeros(len(days), dtype=np.int8)
    for position, day in enumerate(days):
        close, sma20, volume = series.close[day], series.sma20[day], series.volume[day]
        history = series.volume[day - K1_VOLUME_DAYS : day] if day >= K1_VOLUME_DAYS else None
        if not (_valid(np.array([close, sma20, volume])).all() and history is not None and _valid(history).all()):
            out[position] = -1
        else:
            out[position] = int(close > sma20 and volume >= K1_VOLUME_MULTIPLE * history.mean())
    return out


def evaluate_buyback(series: StockSeries, buyback_id: str, stop: StopOutcome) -> BuybackOutcome:
    """First buy-back after a triggered stop; windows are anchored at the exit fill day f.

    K2 compares the close with the highest close over s-19..s (anchored at the signal day)."""
    if buyback_id not in BUYBACK_IDS:
        raise ValueError(f"unknown buy-back id {buyback_id!r}")
    if stop.status != "triggered" or stop.fill_day is None or stop.signal_day is None:
        raise ValueError("a buy-back needs a triggered stop with a known fill")
    f, s = stop.fill_day, stop.signal_day
    width = K1_WINDOW if buyback_id == "K1" else K_LONG_WINDOW
    days = np.arange(f, min(f + width - 1, series.n - 1) + 1)
    if buyback_id == "K1":
        cond = _k1_condition(series, days)
    elif buyback_id == "K2":
        lookback = series.close[s - K2_LOOKBACK + 1 : s + 1] if s >= K2_LOOKBACK - 1 else None
        if lookback is None or not _valid(lookback).all():
            cond = np.full(len(days), -1, dtype=np.int8)
        else:
            cond = np.where(_valid(series.close[days]), (series.close[days] > lookback.max()).astype(np.int8), -1).astype(np.int8)
    else:
        reference = series.top_ref[days - 1]
        present = _valid(reference)
        close = series.close[days]
        with np.errstate(invalid="ignore"):
            broken = (close > np.where(present, reference, np.inf)).astype(np.int8)
        cond = np.where(~present, 0, np.where(_valid(close), broken, -1)).astype(np.int8)
    kind, day = _resolve(cond, f)
    if kind == "unknown":
        return BuybackOutcome(buyback_id, "unknown", "missing_evidence", unknown_day=day)
    if kind == "none":
        if f + width - 1 > series.n - 1:
            return BuybackOutcome(buyback_id, "data_ended", "series_ended_before_window_closed")
        return BuybackOutcome(buyback_id, "not_found")
    assert day is not None
    fill = fill_after(series, day)
    if fill.day is None:
        return BuybackOutcome(buyback_id, "unknown", f"unfillable:{fill.reason}", signal_day=day, unknown_day=day)
    reference_price = stop.exit_price
    return BuybackOutcome(
        buyback_id,
        "found",
        signal_day=day,
        fill_day=fill.day,
        fill_price=fill.price,
        delayed_fill=fill.delayed,
        possibly_locked=fill.possibly_locked,
        extra_cost=None if reference_price is None or fill.price is None else fill.price / reference_price - 1,
    )


def evaluate_event(
    series: StockSeries,
    t0: int,
    day_2: int | None = None,
    *,
    m2_state: str | None = None,
    stop_ids: Sequence[str] = STOP_IDS,
    buyback_ids: Sequence[str] = BUYBACK_IDS,
) -> EventEvaluation:
    state = resolve_m2_state(day_2, m2_state)
    stops = {stop_id: evaluate_stop(series, t0, stop_id, day_2) for stop_id in stop_ids}
    buybacks = {
        (stop_id, buyback_id): evaluate_buyback(series, buyback_id, outcome)
        for stop_id, outcome in stops.items()
        if outcome.status == "triggered" and outcome.fill_day is not None
        for buyback_id in buyback_ids
    }
    return EventEvaluation(t0, day_2, stops, buybacks, state)


# --- confirmation lines and post-confirmation holding modes (M6b) ----------------------


@dataclass(frozen=True)
class ConfirmationOutcome:
    """First confirmation of one line on one event (closes of t0+1.. only).

    status: confirmed | not_confirmed (the whole window was seen) | unknown | no_reference.
    ``day`` is the confirmation day; ``unknown_day`` is the earliest session with missing
    evidence, which is the first session after the data when it ends early (``data_ended``)."""

    conf_id: str
    status: str
    reason: str | None = None
    day: int | None = None
    unknown_day: int | None = None


@dataclass(frozen=True)
class ConfirmedStop:
    """One stop wrapped by one confirmation line and holding mode.

    ``conf_status``: confirmed | not_confirmed (none before the stop's own exit, or none in the
    window) | after_exit (it came on or after the stop's own exit signal, so the stop applied) |
    stop_unknown (the stop could not be judged before the confirmation) | not_evaluated (the stop
    has no reference or does not apply) | no_reference | unknown (the line cannot be judged; these
    two, ``UNDECIDED_CONFIRMATION``, leave the comparison). ``conf_day`` is set only when the confirmation took effect. ``exit_source`` is
    stop | anchor_break | sma60_exit | None. ``outcome`` is the effective exit."""

    stop_id: str
    conf_id: str
    mode: str
    conf_status: str
    conf_day: int | None
    exit_source: str | None
    outcome: StopOutcome


@dataclass(frozen=True)
class ConfirmedEvaluation:
    t0: int
    day_2: int | None
    stops: dict[str, StopOutcome]
    confirmations: dict[str, ConfirmationOutcome]
    combos: dict[tuple[str, str, str], ConfirmedStop]
    buybacks: dict[tuple[str, str, str, str], BuybackOutcome]
    m2_state: str


def _latest_confirmed(price: _FloatArray, confirmed: NDArray[np.int64], t0: int) -> float | None:
    known = np.flatnonzero(confirmed <= t0)
    return float(price[known[-1]]) if len(known) else None


def _t2_day(series: StockSeries, t0: int, last: int) -> tuple[bool, int | None]:
    """(has references, confirmation day or None). References are the latest pivot high and low
    confirmed at t0; only pivots confirmed after t0 can confirm, each against its t0 reference."""
    high_ref = _latest_confirmed(series.high_price, series.high_confirmed, t0)
    low_ref = _latest_confirmed(series.low_price, series.low_confirmed, t0)
    if high_ref is None or low_ref is None:
        return False, None

    def first_new(price: _FloatArray, confirmed: NDArray[np.int64], reference: float) -> int | None:
        hits = confirmed[(confirmed > t0) & (confirmed <= last) & (price > reference)]
        return int(hits.min()) if len(hits) else None

    high_day = first_new(series.high_price, series.high_confirmed, high_ref)
    low_day = first_new(series.low_price, series.low_confirmed, low_ref)
    if high_day is None or low_day is None:
        return True, None
    return True, max(high_day, low_day)


def _t4_condition(series: StockSeries, days: NDArray[np.int64]) -> NDArray[np.int8]:
    rising = np.full(series.n, -1, dtype=np.int8)
    rising[1:] = _less(series.sma20[:-1], series.sma20[1:])
    steps = [np.where(days >= lag, rising[np.maximum(days - lag, 0)], -1).astype(np.int8) for lag in range(T4_RISING_DAYS)]
    return _tri_and(*steps, _less(series.sma20[days], series.close[days]))


def _t5_condition(series: StockSeries, days: NDArray[np.int64]) -> NDArray[np.int8]:
    out = np.full(len(days), -1, dtype=np.int8)
    usable = np.flatnonzero(days >= T5_LOOKBACK)
    if not len(usable):
        return out
    day = days[usable]
    first, last = int(day[0]) - T5_LOOKBACK, int(day[-1])
    closes = np.lib.stride_tricks.sliding_window_view(series.close[first:last], T5_LOOKBACK)
    volumes = np.lib.stride_tricks.sliding_window_view(series.volume[first:last], T5_LOOKBACK)
    known = _valid(series.close[first:last]) & _valid(series.volume[first:last])
    ok = np.lib.stride_tricks.sliding_window_view(known, T5_LOOKBACK).all(axis=1) & _valid(series.close[day]) & _valid(series.volume[day])
    with np.errstate(invalid="ignore"):
        hit = (series.close[day] > closes.max(axis=1)) & (series.volume[day] >= T5_VOLUME_MULTIPLE * volumes.mean(axis=1))
    out[usable] = _tri(ok, hit)
    return out


def evaluate_confirmation(series: StockSeries, t0: int, conf_id: str) -> ConfirmationOutcome:
    """First confirmation of ``conf_id`` from t0+1 on closes (T2: on the pivot's confirmed_at day)."""
    if conf_id not in CONFIRMATION_IDS:
        raise ValueError(f"unknown confirmation id {conf_id!r}")
    if not 0 <= t0 < series.n or not _valid(series.close[t0 : t0 + 1])[0]:
        raise ValueError("t0 must be a calendar position with a valid anchor close")
    anchor = float(series.close[t0])
    last = min(t0 + WINDOW, series.n - 1)
    days = np.arange(t0 + 1, last + 1)
    close = series.close[days]
    if conf_id == "T1":
        reference = _latest_confirmed(series.high_price, series.high_confirmed, t0)
        if reference is None:
            return ConfirmationOutcome(conf_id, "no_reference", "no_confirmed_pivot_high_at_t0")
        kind, day = _resolve(_less(np.full(len(days), reference), close), t0 + 1)
    elif conf_id == "T2":
        has_reference, pivot_day = _t2_day(series, t0, last)
        if not has_reference:
            return ConfirmationOutcome(conf_id, "no_reference", "no_confirmed_pivot_at_t0")
        # a missing price restarts the pivot search, so a pivot confirmed after one proves nothing
        cond = np.where(_valid(close), 0, -1).astype(np.int8)
        if pivot_day is not None:
            cond[pivot_day - (t0 + 1)] = 1
        kind, day = _resolve(cond, t0 + 1)
    elif conf_id == "T3":
        atr = float(series.atr[t0])
        if not (np.isfinite(atr) and atr > 0):
            return ConfirmationOutcome(conf_id, "no_reference", "no_atr14_at_t0")
        kind, day = _resolve(_tri(_valid(close), close >= anchor + T3_ATR_MULTIPLE * atr), t0 + 1)
    elif conf_id == "T6":
        line = _line_at(series.resistance, t0, anchor, 1)
        if line is None:
            return ConfirmationOutcome(conf_id, "no_reference", "no_resistance_band_at_t0")
        kind, day = _resolve(_less(np.full(len(days), line), close), t0 + 1)
    else:
        kind, day = _resolve(_t4_condition(series, days) if conf_id == "T4" else _t5_condition(series, days), t0 + 1)
    if kind == "trigger":
        return ConfirmationOutcome(conf_id, "confirmed", day=day)
    if kind == "unknown":
        return ConfirmationOutcome(conf_id, "unknown", "missing_evidence", unknown_day=day)
    if t0 + WINDOW > series.n - 1:
        return ConfirmationOutcome(conf_id, "unknown", "data_ended", unknown_day=series.n)
    return ConfirmationOutcome(conf_id, "not_confirmed")


def _conf_event_day(conf: ConfirmationOutcome) -> int | None:
    if conf.status == "confirmed":
        return conf.day
    return conf.unknown_day if conf.status == "unknown" else None


def _post_confirmation_exit(series: StockSeries, t0: int, mode: str, first_day: int) -> tuple[str, int | None]:
    """First post-confirmation exit signal from ``first_day`` (the day after confirmation):
    BE = close < anchor, W60 = close < SMA60. Returns (trigger|unknown|none, day)."""
    last = min(t0 + WINDOW, series.n - 1)
    days = np.arange(first_day, last + 1)
    if not len(days):
        return "none", None
    close = series.close[days]
    level = np.full(len(days), series.close[t0]) if mode == "BE" else series.sma60[days]
    return _resolve(_less(close, level), first_day)


def _exit_on(series: StockSeries, t0: int, stop_id: str, day: int) -> StopOutcome:
    fill = fill_after(series, day)
    if fill.day is None:
        return StopOutcome(stop_id, "unknown", f"unfillable:{fill.reason}", signal_day=day, unknown_day=day)
    fields = _fill_fields(series, fill, float(series.close[t0]), t0)
    return StopOutcome(stop_id, "triggered", signal_day=day, exit_price=fill.price, **fields)


def apply_confirmation(series: StockSeries, t0: int, base: StopOutcome, conf: ConfirmationOutcome, mode: str) -> ConfirmedStop:
    """Wrap one stop outcome with a confirmation line and holding mode.

    Before confirmation the original stop applies; a stop signal on the confirmation day (or
    earlier) wins. After confirmation: BE keeps the stop and adds close < anchor; W60 disables
    the stop and exits on close < SMA60.

    For S07a/S07b the stop's own exit is the second leg. A first leg signalled before the new
    rule could stop it keeps its own fill, and the new rule only moves the remaining half."""
    if mode not in HOLD_MODES:
        raise ValueError(f"unknown holding mode {mode!r}")
    stop_id = base.stop_id

    def wrap(status: str, outcome: StopOutcome, day: int | None = None, source: str | None = None) -> ConfirmedStop:
        return ConfirmedStop(stop_id, conf.conf_id, mode, status, day, source, outcome)

    if base.status in ("no_reference", "not_applicable"):
        return wrap("not_evaluated", base)
    if conf.status == "no_reference":
        return wrap("no_reference", StopOutcome(stop_id, "no_reference", conf.reason))
    triggered = base.status == "triggered"
    own_source = "stop" if triggered else None
    stop_day = base.signal_day if triggered else base.unknown_day if base.status == "unknown" else None
    conf_day = _conf_event_day(conf)
    if stop_day is not None and (conf_day is None or stop_day <= conf_day):
        if not triggered:
            return wrap("stop_unknown", base)
        return wrap("after_exit" if conf.status == "confirmed" else "not_confirmed", base, source=own_source)
    if conf_day is None:
        return wrap("not_confirmed", base)
    if conf.status == "unknown":
        return wrap("unknown", StopOutcome(stop_id, "unknown", "missing_confirmation_evidence", unknown_day=conf_day))

    # confirmed on conf_day, strictly before the stop's own exit
    kind, day = _post_confirmation_exit(series, t0, mode, conf_day + 1)
    if mode == "BE":
        own_first = stop_day is not None and (day is None or stop_day < day or (stop_day == day and triggered))
        if own_first or day is None:
            return wrap("confirmed", base, conf_day, own_source)
        last_leg1_day = day - 1
    else:
        last_leg1_day = conf_day
    leg1_day = base.leg1_signal_day
    if leg1_day is not None and leg1_day > last_leg1_day:
        leg1_day = None  # the new rule came first, so the whole position is still held
    first_leg = {} if leg1_day is None else _first_leg(series, leg1_day)
    if kind == "unknown":
        return wrap("confirmed", StopOutcome(stop_id, "unknown", "missing_price_post_confirmation", unknown_day=day, **first_leg), conf_day)
    if day is None:
        status = "not_triggered" if t0 + WINDOW <= series.n - 1 else "censored"
        return wrap("confirmed", StopOutcome(stop_id, status, **first_leg), conf_day)
    outcome = _exit_on(series, t0, stop_id, day) if leg1_day is None else _two_leg_exit(series, t0, stop_id, leg1_day, day)
    source = "anchor_break" if mode == "BE" else "sma60_exit"
    return wrap("confirmed", outcome, conf_day, source if outcome.status == "triggered" else None)


def evaluate_confirmed_event(
    series: StockSeries,
    t0: int,
    day_2: int | None = None,
    *,
    m2_state: str | None = None,
    stop_ids: Sequence[str] = STOP_IDS,
    conf_ids: Sequence[str] = CONFIRMATION_IDS,
    modes: Sequence[str] = HOLD_MODES,
    buyback_ids: Sequence[str] = BUYBACK_IDS,
    base: EventEvaluation | None = None,
) -> ConfirmedEvaluation:
    """All stop x confirmation x mode combinations (and their buy-backs) for one event.

    Pass ``base`` (from ``evaluate_event``) to reuse the unwrapped stop outcomes and its M2 state."""
    if base is not None:
        if (base.t0, base.day_2) != (t0, day_2) or m2_state not in (None, base.m2_state):
            raise ValueError("base must be the same event with the same M2 state")
        state = base.m2_state
    else:
        state = resolve_m2_state(day_2, m2_state)
    stops = base.stops if base is not None else {stop_id: evaluate_stop(series, t0, stop_id, day_2) for stop_id in stop_ids}
    confirmations = {conf_id: evaluate_confirmation(series, t0, conf_id) for conf_id in conf_ids}
    combos: dict[tuple[str, str, str], ConfirmedStop] = {}
    buybacks: dict[tuple[str, str, str, str], BuybackOutcome] = {}
    for stop_id in stop_ids:
        for conf_id, conf in confirmations.items():
            for mode in modes:
                combo = apply_confirmation(series, t0, stops[stop_id], conf, mode)
                combos[(stop_id, conf_id, mode)] = combo
                if combo.outcome.status == "triggered" and combo.outcome.fill_day is not None:
                    for buyback_id in buyback_ids:
                        buybacks[(stop_id, conf_id, mode, buyback_id)] = evaluate_buyback(series, buyback_id, combo.outcome)
    return ConfirmedEvaluation(t0, day_2, stops, confirmations, combos, buybacks, state)


# --- fill-clock classification (M8) ---------------------------------------------------


def classify_stop(outcome: StopOutcome, t0: int, day_2: int | None, m2_state: str | None = None) -> dict[str, Any]:
    """Fill-clock metrics for one stop on one event.

    kill: high event whose exit fill is on or before day_2. retained: no exit fill over
    t0+1..min(day_2, t0+504). A signal on day_2 (or later) is never a kill. ``None`` = unknown.
    Unknown/censored M2 events carry no high/not-high classification at all (``is_high`` None)."""
    state = resolve_m2_state(day_2, m2_state)
    high = state == "high"
    result: dict[str, Any] = {
        "is_high": True if high else (False if state == "not_high" else None),
        "kill": None, "retained": None, "exit_cat": "unknown", "signal_before_2x": None, "in_window": None,
    }  # fmt: skip
    status = outcome.status
    if state in M2_EXCLUDED:
        return result
    if status in ("no_reference", "not_applicable"):
        return result
    if status == "triggered":
        assert outcome.fill_day is not None and outcome.signal_day is not None
        in_window = outcome.fill_day <= t0 + WINDOW
        result["in_window"] = in_window
        if high:
            kill = outcome.fill_day <= day_2  # type: ignore[operator]
            result.update(
                kill=kill,
                retained=not kill,
                exit_cat="before_2x" if kill else ("after_2x" if in_window else "no_exit"),
                signal_before_2x=outcome.signal_day < day_2,  # type: ignore[operator]
            )
        else:
            result.update(retained=not in_window, exit_cat="exit_no_2x" if in_window else "no_exit")
        return result
    if status == "not_triggered":
        result.update(retained=True, exit_cat="no_exit", in_window=False)
        if high:
            result.update(kill=False, signal_before_2x=False)
        return result
    if status == "censored":
        if high:
            result.update(kill=False, retained=True, signal_before_2x=False)
        return result
    # unknown: any exit has a signal on or after unknown_day
    if high and outcome.unknown_day is not None and outcome.unknown_day >= day_2:  # type: ignore[operator]
        result.update(kill=False, retained=True, signal_before_2x=False)
    return result


def _leg1_before_2x(outcome: StopOutcome, day_2: int) -> bool | None:
    """S07a/S07b on a high event: was the first half sold by the close of ``day_2``? None = unknown."""
    if outcome.leg1_signal_day is not None:
        if outcome.leg1_signal_day >= day_2:
            return False
        return None if outcome.leg1_fill_day is None else outcome.leg1_fill_day <= day_2
    if outcome.status == "unknown":
        return False if outcome.unknown_day is not None and outcome.unknown_day >= day_2 else None
    return False


def classify_buyback(buyback: BuybackOutcome | None, stop_class: dict[str, Any], day_2: int | None) -> dict[str, Any]:
    """rescued (killed high event bought back on or before day_2), captured, net_killed.

    ``captured`` for a high event: held through day_2, or killed then rescued."""
    rescued: bool | None = None
    if stop_class["kill"] is True:
        if buyback is None:
            rescued = False
        elif buyback.status == "found":
            rescued = buyback.fill_day <= day_2  # type: ignore[operator]
        elif buyback.status in ("not_found", "data_ended"):
            rescued = False  # data_ended: the series still reaches day_2, so no earlier buy-back exists
        else:
            rescued = False if buyback.unknown_day is not None and buyback.unknown_day >= day_2 else None  # type: ignore[operator]
    captured: bool | None = None
    if stop_class["is_high"]:
        if stop_class["kill"] is False:
            captured = True
        elif stop_class["kill"] is True:
            captured = rescued
    return {"rescued": rescued, "captured": captured, "net_killed": None if captured is None else (not captured) if stop_class["is_high"] else None}


ROW_COLUMNS = (
    "event_id", "m2_state", "stop_id", "buyback_id", "stop_status", "is_high", "kill", "retained", "exit_cat", "signal_before_2x",
    "in_window", "stop_ret", "stop_ret_vs_open1", "stop_ret_unlocked", "delayed_fill", "possibly_locked", "leg1_before_2x", "bb_status",
    "rescued", "captured", "net_killed", "extra_cost", "bb_diag_status", "bb_diag_extra_cost",
)  # fmt: skip


def _variant_rows(
    event_id: Any,
    outcome: StopOutcome,
    t0: int,
    day_2: int | None,
    m2_state: str,
    buybacks: Mapping[str, BuybackOutcome],
    extra: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """One row per (no buy-back + each buy-back) for one effective stop outcome."""
    stop_class = classify_stop(outcome, t0, day_2, m2_state)
    out_of_window_exit = outcome.status == "triggered" and outcome.fill_day is not None and outcome.fill_day > t0 + WINDOW
    base = {
        "event_id": event_id,
        "m2_state": m2_state,
        "stop_id": outcome.stop_id,
        "stop_status": outcome.status,
        "is_high": stop_class["is_high"],
        "kill": stop_class["kill"],
        "retained": stop_class["retained"],
        "exit_cat": stop_class["exit_cat"],
        "signal_before_2x": stop_class["signal_before_2x"],
        "in_window": stop_class["in_window"],
        "stop_ret": outcome.ret if stop_class["in_window"] else None,
        "stop_ret_vs_open1": outcome.ret_vs_open1 if stop_class["in_window"] else None,
        "stop_ret_unlocked": outcome.ret_unlocked if stop_class["in_window"] else None,
        "delayed_fill": outcome.delayed_fill,
        "possibly_locked": outcome.possibly_locked,
        "leg1_before_2x": _leg1_before_2x(outcome, day_2) if outcome.stop_id in TWO_LEG_STOPS and day_2 is not None and stop_class["is_high"] else None,
    }
    rows: list[dict[str, Any]] = []
    variants: list[tuple[str, BuybackOutcome | None]] = [(NO_BUYBACK, None)]
    variants += [(bb_id, buybacks.get(bb_id)) for bb_id in BUYBACK_IDS]
    for buyback_id, buyback in variants:
        buyback_class = classify_buyback(buyback, stop_class, day_2)
        if buyback_id == NO_BUYBACK:
            bb_status = "none_requested"
        elif outcome.status == "triggered":
            if buyback is None:
                bb_status = "not_run"  # this K was not selected/run: neither found nor known-absent
                if stop_class["kill"] is True:
                    buyback_class = {"rescued": None, "captured": None, "net_killed": None}
            elif out_of_window_exit:
                bb_status = "out_of_window_exit"  # no formal exit in the window, so no formal buy-back
            elif buyback.status == "found" and (buyback.fill_day is None or buyback.fill_day > t0 + WINDOW):
                bb_status = "found_after_window"
            else:
                bb_status = buyback.status
        else:
            bb_status = "unknown" if outcome.status == "unknown" else "not_applicable"
        rows.append({
            **base,
            "buyback_id": buyback_id,
            "bb_status": bb_status,
            **buyback_class,
            "extra_cost": buyback.extra_cost if buyback is not None and bb_status == "found" else None,
            "bb_diag_status": None if buyback is None else buyback.status,
            "bb_diag_extra_cost": None if buyback is None else buyback.extra_cost,
            **(extra or {}),
        })
    return rows


def event_rows(evaluation: EventEvaluation, event_id: Any = None) -> list[dict[str, Any]]:
    """Flatten one event to one row per stop x (no buy-back + each buy-back)."""
    rows: list[dict[str, Any]] = []
    for stop_id, outcome in evaluation.stops.items():
        buybacks = {bb_id: bb for (stop, bb_id), bb in evaluation.buybacks.items() if stop == stop_id}
        rows += _variant_rows(event_id, outcome, evaluation.t0, evaluation.day_2, evaluation.m2_state, buybacks)
    return rows


CONFIRMED_ROW_COLUMNS = (
    *ROW_COLUMNS,
    "conf_id", "hold_mode", "conf_line_status", "conf_status", "conf_day", "exit_source", "signal_day", "fill_day", "fill_price",
)  # fmt: skip


def confirmed_event_rows(evaluation: ConfirmedEvaluation, event_id: Any = None) -> list[dict[str, Any]]:
    """One row per stop x confirmation x mode x (no buy-back + each buy-back).

    Adds to the M8 columns of ``event_rows``: ``conf_line_status`` (could the line itself be judged
    on this event, whatever the stop did), ``conf_status`` (what it did to this stop), the
    confirmation day (None = no effective confirmation), and the effective exit signal day, fill
    day and fill price."""
    rows: list[dict[str, Any]] = []
    for (stop_id, conf_id, mode), combo in evaluation.combos.items():
        outcome = combo.outcome
        extra = {
            "conf_id": conf_id,
            "hold_mode": mode,
            "conf_line_status": evaluation.confirmations[conf_id].status,
            "conf_status": combo.conf_status,
            "conf_day": combo.conf_day,
            "exit_source": combo.exit_source,
            "signal_day": outcome.signal_day,
            "fill_day": outcome.fill_day,
            "fill_price": outcome.fill_price,
        }
        buybacks = {bb_id: bb for bb_id in BUYBACK_IDS if (bb := evaluation.buybacks.get((stop_id, conf_id, mode, bb_id))) is not None}
        rows += _variant_rows(event_id, outcome, evaluation.t0, evaluation.day_2, evaluation.m2_state, buybacks, extra)
    return rows


# --- aggregation to rates with bounds --------------------------------------------------


def _rate(true: int, unknown: int, total: int) -> tuple[float | None, float | None, float | None]:
    """(point on known only, lower bound, upper bound) for ``true`` of ``total`` with ``unknown`` undecided."""
    if total <= 0:
        return None, None, None
    known = total - unknown
    point = true / known if known > 0 else None
    return point, true / total, (true + unknown) / total


def _count(frame: pd.DataFrame, **conditions: Any) -> int:
    mask = np.ones(len(frame), dtype=bool)
    for column, value in conditions.items():
        values = frame[column].to_numpy(dtype=object, copy=True)
        missing = np.asarray(pd.isna(values)).astype(np.bool_)
        values[missing] = None
        mask &= missing if value is None else ~missing & (values == value).astype(np.bool_)
    return int(mask.sum())


def _quantiles(values: pd.Series) -> dict[str, float | None]:
    clean = values.dropna().astype(float)
    if clean.empty:
        return {"mean": None, "median": None, "p10": None, "p90": None}
    return {"mean": float(clean.mean()), "median": float(clean.median()), "p10": float(clean.quantile(0.10)), "p90": float(clean.quantile(0.90))}


def summarize_group(group: pd.DataFrame) -> dict[str, Any]:
    """All M8 metrics for one (stop, buy-back) group; rates carry ``_lo``/``_hi`` bounds that
    treat unknown events as the worst/best case. Zero denominators give None, never 0."""
    if "m2_state" not in group.columns:
        raise ValueError("rows have no m2_state column; M2 state must be explicit for aggregation")
    excluded_m2 = group["m2_state"]
    invalid = sorted({repr(v) for v in excluded_m2[~excluded_m2.isin(M2_STATES)]})
    if invalid:
        raise ValueError(f"invalid m2_state value(s) in rows: {', '.join(invalid)}")
    n_m2_unknown, n_m2_censored = int(excluded_m2.eq("unknown").sum()), int(excluded_m2.eq("censored").sum())
    group = group.loc[~excluded_m2.isin(M2_EXCLUDED)]
    result: dict[str, Any] = {
        "n_m2_unknown": n_m2_unknown,
        "n_m2_censored": n_m2_censored,
        "n_no_reference": _count(group, stop_status="no_reference"),
        "n_not_applicable": _count(group, stop_status="not_applicable"),
    }
    g = group.loc[group["stop_status"].isin(INCLUDED_STATUSES)]
    n = len(g)
    high = g.loc[g["is_high"].eq(True)]
    n_high = len(high)
    result.update(n_events=n, n_high=n_high, n_unknown=_count(g, stop_status="unknown"))

    def put(name: str, value: tuple[float | None, float | None, float | None]) -> None:
        result[name], result[f"{name}_lo"], result[f"{name}_hi"] = value

    # formal trigger = exit FILLED inside the window; a close signal whose fill is after the window is "no exit"
    put("trigger_rate", _rate(_count(g, stop_status="triggered", in_window=True), _count(g, stop_status="unknown"), n))
    # diagnostic only: raw close-signal rate, includes signals whose fill falls outside the window
    put("signal_rate_raw", _rate(_count(g, stop_status="triggered"), _count(g, stop_status="unknown"), n))
    kill_true, kill_unknown = _count(high, kill=True), _count(high, kill=None)
    put("kill_rate", _rate(kill_true, kill_unknown, n_high))
    put("signal_before_2x_rate", _rate(_count(high, signal_before_2x=True), _count(high, signal_before_2x=None), n_high))
    two_leg = high.loc[high["stop_id"].isin(TWO_LEG_STOPS)] if "leg1_before_2x" in high.columns else high.iloc[0:0]
    put("leg1_before_2x_rate", _rate(_count(two_leg, leg1_before_2x=True), _count(two_leg, leg1_before_2x=None), len(two_leg)))
    for category in EXIT_CATEGORIES:
        result[f"n_{category}"] = _count(g, exit_cat=category)
    retained, retained_unknown = _count(g, retained=True), _count(g, retained=None)
    put("retention_rate", _rate(retained, retained_unknown, n))
    retained_high = _count(high, retained=True)
    unknown_high, unknown_other = _count(high, retained=None), _count(g.loc[g["is_high"].ne(True)], retained=None)
    den = retained
    result["retained_high_rate"] = retained_high / den if den else None
    low_den, high_den = retained + unknown_other, retained + unknown_high
    result["retained_high_rate_lo"] = retained_high / low_den if low_den else None
    result["retained_high_rate_hi"] = (retained_high + unknown_high) / high_den if high_den else None
    put("captured_rate", _rate(_count(high, captured=True), _count(high, captured=None), n))
    put("net_kill_rate", _rate(_count(high, net_killed=True), _count(high, net_killed=None), n_high))
    rescued, rescue_unknown = _count(high, kill=True, rescued=True), _count(high, kill=True, rescued=None)
    killed_known = _count(high, kill=True)
    den_hi = killed_known + kill_unknown
    result["rescue_rate"] = rescued / (killed_known - rescue_unknown) if killed_known - rescue_unknown > 0 else None
    result["rescue_rate_lo"] = rescued / den_hi if den_hi else None
    result["rescue_rate_hi"] = min(1.0, (rescued + rescue_unknown + kill_unknown) / den_hi) if den_hi else None
    result["n_rescued"] = rescued
    result["n_killed"] = killed_known
    ret = g["stop_ret"]
    for key, value in _quantiles(ret).items():
        result[f"ret_{key}"] = value
    result["ret_vs_open1_mean"] = _quantiles(g["stop_ret_vs_open1"])["mean"]
    result["ret_unlocked_mean"] = _quantiles(g["stop_ret_unlocked"])["mean"]
    result["n_delayed_fill"] = _count(g, delayed_fill=True)
    result["n_possibly_locked"] = _count(g, possibly_locked=True)
    found = g.loc[g["bb_status"].eq("found")]
    result["n_buyback"] = len(found)
    result["n_buyback_unknown"] = _count(g, bb_status="unknown")
    result["n_buyback_not_run"] = _count(g, bb_status="not_run")
    result["n_buyback_not_found"] = _count(g, bb_status="not_found")
    result["n_buyback_data_ended"] = _count(g, bb_status="data_ended")
    result["n_buyback_diag_out_of_window"] = _count(g, bb_status="out_of_window_exit") + _count(g, bb_status="found_after_window")
    for key, value in _quantiles(found["extra_cost"]).items():
        result[f"extra_cost_{key}"] = value
    result["buyback_on_non_high_share"] = _count(found, is_high=False) / len(found) if len(found) else None
    return result


def summarize(rows: pd.DataFrame, by: Sequence[str] = ("stop_id", "buyback_id")) -> pd.DataFrame:
    """Aggregate ``event_rows`` output (optionally with extra grouping columns such as event_set)."""
    records = []
    for key, group in rows.groupby(list(by), sort=False):
        keys = key if isinstance(key, tuple) else (key,)
        records.append({**dict(zip(by, keys, strict=True)), **summarize_group(group)})
    return pd.DataFrame(records)


CONFIRMED_KEYS = ("stop_id", "conf_id", "hold_mode", "buyback_id")


def _one_row_per_event(rows: pd.DataFrame, keys: Sequence[str], side: str) -> set[Any]:
    """The event ids of ``rows`` after checking that every combination of ``keys`` holds each
    event exactly once, and that each event has one M2 state. Raises instead of pairing unevenly."""
    if int(rows["event_id"].isna().sum()):
        raise ValueError(f"{side}: every row needs an event_id")
    if int(rows.duplicated(["event_id", *keys]).sum()):
        raise ValueError(f"{side}: an event appears more than once in one combination")
    events = set(rows["event_id"])
    sizes = rows.groupby(list(keys), sort=False).size()
    if len(sizes) and (sizes != len(events)).any():
        raise ValueError(f"{side}: some combinations lack events that others have")
    if int((rows.groupby("event_id", sort=False)["m2_state"].nunique() > 1).sum()):
        raise ValueError(f"{side}: an event has more than one M2 state")
    return events


def _decided(rows: pd.DataFrame) -> pd.DataFrame:
    """Rows whose confirmation could be judged (M6b): the rest leave every denominator."""
    return rows.loc[~rows["conf_status"].isin(UNDECIDED_CONFIRMATION)]


def _undecided_counts(rows: pd.DataFrame) -> dict[str, int]:
    """Events left out because the line could not be judged, among those with a known M2 outcome."""
    known = rows.loc[~rows["m2_state"].isin(M2_EXCLUDED)]
    return {f"n_conf_{status}": _count(known, conf_status=status) for status in UNDECIDED_CONFIRMATION}


def common_event_rows(rows: pd.DataFrame, conf_ids: Sequence[str] = COMMON_LINES) -> pd.DataFrame:
    """Rows of ``conf_ids`` on the events where every one of those lines can be judged.

    Lines lose different events, so ranking one against another is only fair on this set (M6b).
    It depends on the lines alone, not on any stop, so every stop and buy-back shares it.
    ``rows`` is ``confirmed_event_rows`` output of one event set with a unique ``event_id``."""
    rows = rows.loc[rows["conf_id"].isin(conf_ids)]
    if set(rows["conf_id"]) != set(conf_ids):
        raise ValueError(f"rows lack confirmation lines {sorted(set(conf_ids) - set(rows['conf_id']))}")
    _one_row_per_event(rows, CONFIRMED_KEYS, "confirmed rows")
    judged = rows.loc[~rows["conf_line_status"].isin(UNDECIDED_CONFIRMATION)]
    lines = judged.groupby("event_id", sort=False)["conf_id"].nunique()
    return rows.loc[rows["event_id"].isin(lines.index[lines == len(set(conf_ids))])]


def summarize_confirmed(rows: pd.DataFrame, by: Sequence[str] = CONFIRMED_KEYS) -> pd.DataFrame:
    """Aggregate ``confirmed_event_rows`` output per stop x confirmation x mode x buy-back.

    Same M8 metrics as ``summarize`` on the events whose confirmation could be judged; the others
    are counted in ``n_conf_no_reference`` and ``n_conf_unknown``. Adds ``n_confirmed`` and
    ``confirmed_rate`` (events whose confirmation took effect before any stop signal)."""
    records = []
    for key, group in rows.groupby(list(by), sort=False):
        keys = key if isinstance(key, tuple) else (key,)
        if int(group.duplicated("event_id").sum()):
            raise ValueError(f"{key}: an event appears more than once")
        decided = _decided(group)
        metrics = summarize_group(decided)
        included = decided.loc[decided["stop_status"].isin(INCLUDED_STATUSES) & ~decided["m2_state"].isin(M2_EXCLUDED)]
        confirmed = _count(included, conf_status="confirmed")
        records.append({
            **dict(zip(by, keys, strict=True)),
            **metrics,
            **_undecided_counts(group),
            "n_confirmed": confirmed,
            "confirmed_rate": confirmed / len(included) if len(included) else None,
        })
    return pd.DataFrame(records)


def _delta(new: float | None, old: float | None) -> float | None:
    return None if new is None or old is None or pd.isna(new) or pd.isna(old) else float(new - old)


def confirmation_comparison(base_rows: pd.DataFrame, confirmed_rows: pd.DataFrame) -> pd.DataFrame:
    """Each stop with vs without each confirmation x mode (x buy-back): net kill rate and mean
    signed trigger return, and their differences (with minus without).

    Both sides use the same events: those whose confirmation is ``no_reference`` or ``unknown``
    leave both and are only counted. Events never confirmed stay in with the stop's own result.
    Both inputs must hold the same events, each once per combination and with the same M2 state;
    anything else raises rather than comparing unequal samples. Differences between two lines in
    this table mix in different events; use ``confirmed_frontier_table`` to compare lines. Bounds
    are reported for the deltas (lo/hi use each side's worst/best case independently, so they are
    conservative)."""
    events = _one_row_per_event(base_rows, ("stop_id", "buyback_id"), "rows without a confirmation")
    if _one_row_per_event(confirmed_rows, CONFIRMED_KEYS, "rows with a confirmation") != events:
        raise ValueError("both sides must hold the same events")
    states = base_rows.drop_duplicates("event_id").set_index("event_id")["m2_state"]
    if not confirmed_rows.drop_duplicates("event_id").set_index("event_id")["m2_state"].reindex(states.index).equals(states):
        raise ValueError("an event has a different M2 state on the two sides")
    records = []
    base_groups = {key: group for key, group in base_rows.groupby(["stop_id", "buyback_id"], sort=False)}
    for key, group in confirmed_rows.groupby(list(CONFIRMED_KEYS), sort=False):
        stop_id, conf_id, mode, buyback_id = key  # type: ignore[misc]
        decided = _decided(group)
        ids = decided["event_id"]
        base_group = base_groups.get((stop_id, buyback_id))
        if base_group is None:
            raise ValueError(f"no rows without a confirmation for {stop_id} with {buyback_id}")
        without, with_ = summarize_group(base_group.loc[base_group["event_id"].isin(ids)]), summarize_group(decided)
        if without["n_events"] != with_["n_events"]:
            raise AssertionError(f"{key}: the two sides counted different events")  # cannot happen after the checks above
        records.append({
            "stop_id": stop_id,
            "conf_id": conf_id,
            "hold_mode": mode,
            "buyback_id": buyback_id,
            "n_events": with_["n_events"],
            "n_high": with_["n_high"],
            "net_kill_rate_without": without["net_kill_rate"],
            "net_kill_rate_with": with_["net_kill_rate"],
            "net_kill_rate_delta": _delta(with_["net_kill_rate"], without["net_kill_rate"]),
            "net_kill_rate_delta_lo": _delta(with_["net_kill_rate_lo"], without["net_kill_rate_hi"]),
            "net_kill_rate_delta_hi": _delta(with_["net_kill_rate_hi"], without["net_kill_rate_lo"]),
            "ret_mean_without": without["ret_mean"],
            "ret_mean_with": with_["ret_mean"],
            "ret_mean_delta": _delta(with_["ret_mean"], without["ret_mean"]),
            **_undecided_counts(group),
        })
    return pd.DataFrame(records)


# --- frontier and selector (M9) ----------------------------------------------------------


def _mark_frontier(table: pd.DataFrame, excluded: set[str]) -> pd.DataFrame:
    table["eligible"] = table["net_kill_rate"].notna() & table["ret_mean"].notna() & ~table["stop_id"].isin(sorted(excluded))
    on_frontier = []
    points = table.loc[table["eligible"], ["net_kill_rate", "ret_mean"]]
    for _, row in table.iterrows():
        if not bool(row["eligible"]):
            on_frontier.append(False)
            continue
        dominated = (
            (points["net_kill_rate"] <= row["net_kill_rate"])
            & (points["ret_mean"] >= row["ret_mean"])
            & ((points["net_kill_rate"] < row["net_kill_rate"]) | (points["ret_mean"] > row["ret_mean"]))
        ).any()
        on_frontier.append(not bool(dominated))
    table["on_frontier"] = on_frontier
    ordered: pd.DataFrame = table.sort_values(by=["net_kill_rate", "ret_mean"], ascending=[True, False], na_position="last", kind="stable")
    return ordered.reset_index(drop=True)


_FRONTIER_METRICS = ["n_events", "n_high", "net_kill_rate", "net_kill_rate_lo", "net_kill_rate_hi", "ret_mean", "ret_median", "ret_p10"]


def frontier_table(summary: pd.DataFrame, *, exclude_stop_ids: Iterable[str] = EXCLUDED_FROM_MAIN_FRONTIER) -> pd.DataFrame:
    """P2/P3 table: x = net kill rate, y = mean signed trigger return (higher = smaller loss).

    ``on_frontier`` marks points not dominated (lower-or-equal x, higher-or-equal y, one
    strict) among rows with both values on the point (known-only) estimate. Excluded
    stops (S07b by default) are listed with ``on_frontier`` False and ``eligible`` False."""
    table = summary.loc[:, ["stop_id", "buyback_id", *_FRONTIER_METRICS]].copy()
    return _mark_frontier(table, set(exclude_stop_ids))


def confirmed_frontier_table(
    rows: pd.DataFrame,
    *,
    conf_ids: Sequence[str] = COMMON_LINES,
    exclude_stop_ids: Iterable[str] = EXCLUDED_FROM_MAIN_FRONTIER,
) -> pd.DataFrame:
    """Secondary frontier of the stop x confirmation x mode combinations (M6b), from
    ``confirmed_event_rows`` output and only on the events where all ``conf_ids`` can be judged
    (``n_common_events``). Pass ``CONFIRMATION_IDS`` for the separate table with T6. It is kept apart from the main P2/P3 frontier: it has its own dominance
    set and every row carries ``secondary=True``, which ``select_best`` ignores so these
    combinations can never be the reported "best". S07b is excluded for the same coverage reason
    as in the main frontier."""
    common = common_event_rows(rows, conf_ids)
    if common.empty:
        raise ValueError("no event has every confirmation line judged")
    summary = summarize_confirmed(common)
    table = summary.loc[:, ["stop_id", "conf_id", "hold_mode", "buyback_id", *_FRONTIER_METRICS, "confirmed_rate"]].copy()
    marked = _mark_frontier(table, set(exclude_stop_ids))
    marked["n_common_events"] = common["event_id"].nunique()
    marked["secondary"] = True
    return marked


def select_best(
    frontier: pd.DataFrame,
    *,
    kill_line: float | None = None,
    loss_floor: float | None = None,
    frontier_only: bool = False,
) -> dict[str, Any]:
    """Owner-line selector. ``loss_floor`` is a signed return (e.g. -0.10: mean trigger return
    must be >= -10%). Best = lowest net kill rate among eligible combinations whose mean return
    is >= loss_floor; tie -> higher mean return. Established iff best net kill <= kill_line.

    With ``frontier_only`` or a missing line nothing is selected and the verdict is
    ``unclassified`` (the stop half is never classified without both owner lines).
    Rows flagged ``secondary`` (the confirmation combinations, M6b) are never selectable."""
    if frontier_only or kill_line is None or loss_floor is None:
        return {"verdict": "unclassified", "best": None, "reason": "frontier_only" if frontier_only else "missing_owner_lines"}
    if "secondary" in frontier.columns:
        frontier = frontier.loc[~frontier["secondary"].eq(True)]
        if frontier.empty:
            return {"verdict": "unclassified", "best": None, "reason": "secondary_frontier_not_selectable"}
    pool = frontier.loc[frontier["eligible"] & (frontier["ret_mean"] >= loss_floor)]
    if pool.empty:
        return {"verdict": "not_established", "best": None, "reason": "no_combination_within_loss_floor"}
    ordered = pool.sort_values(["net_kill_rate", "ret_mean"], ascending=[True, False], kind="stable")
    best = ordered.iloc[0]
    established = bool(best["net_kill_rate"] <= kill_line)
    lo, hi = best["net_kill_rate_lo"], best["net_kill_rate_hi"]
    # Robustness line only: rerun the selection with unknowns at their worst case (upper bound
    # of the net kill rate). It never changes the reported selection above.
    worst_pool = pool.loc[pool["net_kill_rate_hi"].notna()]
    worst: dict[str, Any] | None = None
    if not worst_pool.empty:
        worst_row = worst_pool.sort_values(["net_kill_rate_hi", "ret_mean"], ascending=[True, False], kind="stable").iloc[0]
        worst = {
            "stop_id": worst_row["stop_id"],
            "buyback_id": worst_row["buyback_id"],
            "net_kill_rate_hi": float(worst_row["net_kill_rate_hi"]),
            "verdict": "established" if worst_row["net_kill_rate_hi"] <= kill_line else "not_established",
        }
    same = worst is not None and (worst["stop_id"], worst["buyback_id"], worst["verdict"]) == (
        best["stop_id"],
        best["buyback_id"],
        "established" if established else "not_established",
    )
    return {
        "verdict": "established" if established else "not_established",
        "best": {
            "stop_id": best["stop_id"],
            "buyback_id": best["buyback_id"],
            "net_kill_rate": float(best["net_kill_rate"]),
            "ret_mean": float(best["ret_mean"]),
        },
        "bounds_consistent": bool((hi <= kill_line) == (lo <= kill_line)),
        "worst_case": worst,
        "worst_case_changes_selection": not same,
        "reason": None,
    }
