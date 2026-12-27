"""Bottom 2B, then wait for the 20-day average: the rules of `2BS_bottom_followup` (`lei-2b-followup.v1`).

Registration: `tasks/20261228-lei-source-reread/mission.md`, F1-F3; direction: the same folder's `direction-draft.md`.
The shape is the unchanged `2BS_bottom_main` (card v0.3). This only decides on which later day it counts:

- J holds on a day when the close is above SMA20 and SMA20 is above the day before's;
- the decision day is the first J day of a new run (J was false the day before) from the day the 2B is known
  through 20 sessions later, unless a close has fallen below C first.

It is one proxy for daily bars in Taiwan, not the author's whole method: the source also allows a small trial
position when the 2B appears. Pure functions over arrays on the study calendar; every answer about a day uses that day and
earlier ones only. Nothing here reads, computes or returns a result of a trade.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

from research_core import ma_bull_terrain_v1 as mbt

DEFINITION_ID = "lei-2b-followup.v1"
PATTERN = "2BS_bottom_followup"
SHAPE = "2BS_bottom_main"
WAIT = 20  # sessions after the known day, both ends counted: 21 days
QUIET = 20  # a control has no 2B known on t0-20..t0

REACHED, CANCELLED, EXPIRED, UNKNOWN = "reached", "cancelled", "expired", "unknown"
ENDINGS = (REACHED, CANCELLED, EXPIRED, UNKNOWN)
MISSING_DAY, MISSING_AVERAGE, DATA_END = "missing_day", "average_unknown", "data_end"

_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]
_States = NDArray[np.int8]


def _above(a: _Floats, b: _Floats) -> _Bools:
    """`a > b` beyond floating-point noise (`mbt.REL_TOL`); false where either is unknown."""
    with np.errstate(invalid="ignore"):
        return np.asarray(a > b + mbt.REL_TOL * np.abs(b))


def confirmed(close: _Floats, sma20: _Floats, valid: _Bools) -> _States:
    """J of every day: 1, 0, or -1 when the day is not valid or either day's SMA20 is unknown."""
    before = np.r_[np.nan, sma20[:-1]]
    known = valid & np.isfinite(close) & np.isfinite(sma20) & np.isfinite(before)
    return np.where(known, _above(close, sma20) & _above(sma20, before), -1).astype(np.int8)


def first_days(state: _States) -> _States:
    """1 on the first day of a run of J, 0 when one known day proves it is not one, -1 when it cannot be told.

    J false today, or true the day before, settles it as 0 even when the other day is unknown. Every other day with an
    unknown one is -1: both unknown, true today after an unknown day, or unknown today after a false day.
    """
    before = np.r_[np.int8(-1), state[:-1]]
    return np.where((state == 0) | (before == 1), 0, np.where((state == 1) & (before == 0), 1, -1)).astype(np.int8)


@dataclass(frozen=True)
class Ending:
    """How one 2B's wait ended: `day` is the decision, cancelling, last waiting or unknown day (a calendar position)."""

    kind: str
    day: int
    reason: str | None = None  # why it is unknown


def follow_up(close: _Floats, valid: _Bools, first: _States, known: int, c_price: float) -> Ending:
    """The first thing that happens from the known day through `WAIT` sessions later.

    On each day, in this order: no valid bar -> unknown; close below C -> cancelled; first J day -> reached; that
    cannot be told -> unknown. Nothing is looked at after the first answer, and no day is added for a missing one.
    """
    if not valid[known] or mbt.below(float(close[known]), c_price):
        raise ValueError("a 2B is known on a valid day whose close is not below C")
    for day in range(known, known + WAIT + 1):
        if day >= len(close):
            return Ending(UNKNOWN, len(close) - 1, DATA_END)
        if not valid[day]:
            return Ending(UNKNOWN, day, MISSING_DAY)
        if mbt.below(float(close[day]), c_price):
            return Ending(CANCELLED, day)
        if first[day] == 1:
            return Ending(REACHED, day)
        if first[day] == -1:
            return Ending(UNKNOWN, day, MISSING_AVERAGE)
    return Ending(EXPIRED, known + WAIT)


def recent_shape(shape: ArrayLike, sessions: int = QUIET) -> _States:
    """1 when the 2B became known on any of the last `sessions` sessions or today, else -1 when one of those days is unknown, else 0.

    `shape` is the detector's daily state before any cooldown. Days before the data start are unknown.
    """
    state = np.asarray(shape, dtype=np.int8)

    def seen(value: int) -> _Bools:
        count = np.concatenate(([0], np.cumsum(state == value)))
        start = np.maximum(np.arange(len(state)) - sessions, 0)
        return np.asarray(count[1:] - count[start] > 0)

    short = np.arange(len(state)) < sessions
    return np.where(seen(1), 1, np.where(seen(-1) | short, -1, 0)).astype(np.int8)


def risk_share(close: float, c_price: float) -> float:
    """Distance from the decision-day close down to C as a share of that close; not positive when the close is at C."""
    if not mbt.below(c_price, close):
        return 0.0
    return (close - c_price) / close


def control_stop(control_close: ArrayLike, share: ArrayLike) -> _Floats:
    """A control's fixed stop line: its own decision-day close less the event's risk share. No later price is used."""
    return np.asarray(control_close, dtype=np.float64) * (1.0 - np.asarray(share, dtype=np.float64))
