"""One purchase of a strong (CORE) stock, sold after a year or by one of three stops: fills, stops, money, lost doublers.

Registration `tasks/20261228-core-stop-net-return/mission.md` (`core-stop-net-return.v1`). Two parts:

- `core_events` uses only what is known at the close of t0: PR17's eligibility, the CORE condition and the 20-session
  cooldown, all from `momentum_only_v1`;
- `evaluate` reads the prices after t0. `trade_stock`, the only caller on real data, asks for the permit of
  `study_steps_v1.open_outcomes` first.

Days are positions on the study calendar. A close decides, a later open trades. The three stop lines are those of
`stop_buyback_engine_v1` (S02, S05, S11). Its `evaluate_stop` is not used: it has no purchase day, no cost and no 0050,
measures from the close of t0 and watches from t0+1, so a late purchase could be stopped before it was made.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core import ma_bull_terrain_v1 as mbt
from research_core import momentum_only_v1 as mo
from research_core import technical_daily_v1 as tech
from research_core.lei_bottom_v1 import FEE, SLIPPAGE, SLIPPAGE_HIGH, TAX
from research_core.ma_bull_terrain_counts_v1 import prepared_valid, stock_bars
from research_core.pattern_scan_daily_values_v1 import calculate_common_values
from research_core.pattern_scan_indicators_v1 import prepare_detector_frame
from research_core.pattern_scan_inputs_v1 import daily_qualification
from research_core.stop_buyback_engine_v1 import FIXED_STOP_PCT, TRAILING_PCT
from research_core.study_steps_v1 import OutcomePermit, RedoStep

DEFINITION_ID = "core-stop-net-return.v1"
STOPS = ("S02", "S05", "S11")
CORE = ("A1", "A2")  # close at least 1.6 x SMA240 and at least 2.5 x the lowest close of the 250 sessions before
FIRST_YEAR = 2011
HORIZON = 252  # t0+252 is the last close watched
ENTRY_WAIT, FINAL_WAIT = 5, 20
FUND_TAX = 0.001
TARGET = 2.0
JUMP = 0.40  # `price_basis` marks an unexplained adjusted change of this size between two sessions in a row
LIMIT_CHANGE = "2015-06-01"  # daily price limit 7% before, 10% from this day
LIMIT_ROUNDING = 0.005  # a limit price is rounded to a tick, so it may fall this much short of the full limit

HELD, SOLD, UNKNOWN, UNSETTLED = "held", "sold", "unknown", "unsettled"
_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]


# --- known at t0 -----------------------------------------------------------------------------------------------------------


def sample_days(calendar: pd.DatetimeIndex) -> tuple[int, int]:
    """First and last t0: from 2011 to the last day whose year and final 20 sessions fit in the calendar."""
    first = int(np.searchsorted(mo.calendar_years(calendar), FIRST_YEAR))
    last = len(calendar) - 1 - HORIZON - FINAL_WAIT
    if first > last:
        raise ValueError("the calendar is too short for the sample period")
    return first, last


def core_events(code: str, reference: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """The cooled CORE days of one stock (`code, t0, year, close0`) and its tallies."""
    calendar = cast(pd.DatetimeIndex, reference.index)
    first, last = sample_days(calendar)
    indicators, pivots = prepare_detector_frame(reference)
    eligible = daily_qualification(reference, ordinary_reference=True)["base_eligible"].to_numpy(dtype=bool)
    common = calculate_common_values(indicators, pivots)
    state = {a: mo._atom_state(*mo.ATOMS[a][:2], cast(pd.Series, common[mo.ATOMS[a][2]])) for a in CORE}  # noqa: SLF001 - its bins
    members = mo.set_members(state, CORE)
    days = np.arange(len(calendar))
    inside = (days >= first) & (days <= last)
    t0 = np.flatnonzero(mo.cooled(members, eligible) & inside)
    unknown = np.logical_or.reduce([state[a] == -1 for a in CORE]) & ~np.logical_or.reduce([state[a] == 0 for a in CORE])
    close = indicators["Close"].to_numpy(dtype=np.float64, na_value=np.nan)
    frame = pd.DataFrame({"code": pd.Series([code] * len(t0), dtype=object), "t0": t0, "year": mo.calendar_years(calendar)[t0], "close0": close[t0]})
    tally = {"eligible_days": eligible & inside, "core_days": members & eligible & inside, "core_unknown_days": unknown & eligible & inside}
    return frame.astype({"t0": np.int64, "year": np.int64, "close0": np.float64}), {k: int(v.sum()) for k, v in tally.items()}


# --- prices of one stock after t0 --------------------------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class Prices:
    """One stock and 0050 on the study calendar. `jumps`: days whose price level cannot be compared with the day before."""

    bars: mbt.Bars
    sma60: _Floats
    fund_open: _Floats
    fund_valid: _Bools
    limit: _Floats  # the daily price limit in force
    jumps: _Bools
    change: _Floats = field(init=False)  # close against the last valid close before it

    def __post_init__(self) -> None:
        n = len(self.bars.close)
        if any(len(a) != n for a in (self.sma60, self.fund_open, self.fund_valid, self.limit, self.jumps)):
            raise ValueError("every array must have the calendar's length")
        change = last_change(self.bars.close)
        object.__setattr__(self, "change", change)
        # a gap may hide a level change from the shared check, which compares sessions in a row only
        object.__setattr__(self, "jumps", self.jumps | (np.abs(np.nan_to_num(change)) >= JUMP))

    def blocked(self, day: int) -> str:
        """Why nothing could be traded at this open, judged from the whole day; a record, never part of a decision."""
        if self.bars.fillable[day]:
            return ""
        if not self.bars.valid[day]:
            return "no_quote"
        reach = self.limit[day] - LIMIT_ROUNDING
        return "limit_up" if self.change[day] >= reach else "limit_down" if self.change[day] <= -reach else "one_price"


def last_change(close: _Floats) -> _Floats:
    """Change of every valid close from the valid close before it, over any gap; NaN where there is none."""
    filled = pd.Series(close).ffill().shift(1).to_numpy(dtype=np.float64)
    return np.asarray(close / filled - 1, dtype=np.float64)


def fund_opens(reference: pd.DataFrame) -> tuple[_Floats, _Bools]:
    """0050's open and the days it can be used. It split in June 2025 behind five sessions without a quote, so its level is checked."""
    bars, _ = stock_bars(reference)
    if (np.abs(np.nan_to_num(last_change(bars.close))) >= JUMP).any():
        raise ValueError("0050 changes its price level: the split is not in these prices")
    return bars.open, bars.valid


def stock_prices(code: str, reference: pd.DataFrame, fund: tuple[_Floats, _Bools]) -> Prices:
    masked, _ = prepared_valid(reference)
    bars, _ = stock_bars(reference)
    daily, _ = tech.compute_technical(code, masked)
    sma60 = daily.set_index("Date")["SMA60"].reindex(masked.index).to_numpy(dtype=np.float64, na_value=np.nan)
    limit = np.where(cast(pd.DatetimeIndex, reference.index) < pd.Timestamp(LIMIT_CHANGE), 0.07, 0.10)
    return Prices(bars, sma60, *fund, limit, mo._jump_flags(cast(pd.Series, reference["quality_reason"])))  # noqa: SLF001 - its reasons


# --- one purchase -----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rules:
    """The registered main rules; every other value is one of the appendix checks."""

    slippage: float = SLIPPAGE
    any_open: bool = False  # M7 of the 20261105 mission: a one-price day trades, and waiting ends after 5 sessions
    missing_is_unknown: bool = False
    fund_delay: int = 0  # sessions after the sale before 0050 can be bought
    target_from_purchase: bool = False


MAIN = Rules()
CHECKS: Mapping[str, Rules] = {
    "slippage_high": Rules(slippage=SLIPPAGE_HIGH),
    "m7_fills": Rules(any_open=True),
    "missing_is_unknown": Rules(missing_is_unknown=True),
    "fund_next_open": Rules(fund_delay=1),
    "target_from_purchase": Rules(target_from_purchase=True),
}


def growth(bought: float, sold: float, slippage: float = SLIPPAGE, tax: float = TAX) -> float:
    """What 1 becomes when bought at one open and sold at the other, after fees, tax and slippage."""
    return sold * (1 - slippage) * (1 - FEE - tax) / (bought * (1 + slippage) * (1 + FEE))


def _first(mask: _Bools, start: int, stop: int) -> int | None:
    """First day of start..stop (both included) that `mask` marks."""
    found = np.flatnonzero(mask[start : stop + 1]) if start <= stop else np.empty(0, dtype=np.int64)
    return start + int(found[0]) if len(found) else None


def _signals(p: Prices, stop: str, t0: int, days: NDArray[np.int64], missing_is_unknown: bool) -> NDArray[np.int8]:
    """1 the stop's line is hit at this close, 0 not, -1 cannot be told. A day without a close is 0: nothing to act on."""
    close, valid = p.bars.close[days], p.bars.valid[days]
    if stop in FIXED_STOP_PCT:
        line = np.full(len(days), (1 - FIXED_STOP_PCT[stop]) * p.bars.close[t0])
    elif stop in TRAILING_PCT:
        highest = np.fmax.accumulate(p.bars.close[t0 : days[-1] + 1])[days - t0]  # from t0, also before the purchase
        line = (1 - TRAILING_PCT[stop]) * highest
    else:
        line = p.sma60[days]
    with np.errstate(invalid="ignore"):
        hit = close < line * (1 - mbt.REL_TOL) if stop == "S05" else close <= line * (1 + mbt.REL_TOL)
    state = np.where(np.isfinite(line), hit, -1)
    return np.where(valid, state, -1 if missing_is_unknown else 0).astype(np.int8)


@dataclass(frozen=True)
class Arm:
    """How one stop ended. `day` is the sale; `unknown_from`: no sale can have happened up to and including this day."""

    state: str
    day: int | None = None
    signal: int | None = None
    unknown_from: int | None = None


def _arm(p: Prices, stop: str, t0: int, entry: int, exit_: int | None, end: int, cut: bool, rules: Rules) -> Arm:
    """`end` is the last day that may be read: t0+252+20, or the day before a jump (`cut`)."""
    last = min(t0 + HORIZON, end)
    fill = p.bars.valid if rules.any_open else p.bars.fillable
    state = _signals(p, stop, t0, np.arange(entry, last + 1), rules.missing_is_unknown)
    hit, unclear = (_first(state == value, 0, len(state) - 1) for value in (1, -1))
    if unclear is not None and (hit is None or unclear < hit):
        return Arm(UNKNOWN, unknown_from=entry + unclear)
    open_end = Arm(UNKNOWN, unknown_from=end) if cut else Arm(UNSETTLED)
    if hit is None:
        return Arm(HELD, exit_) if exit_ is not None else open_end
    signal = entry + hit
    sale = _first(fill, signal + 1, min(signal + ENTRY_WAIT, end) if rules.any_open else end)
    if sale is not None and (exit_ is None or sale < exit_):
        return Arm(SOLD, sale, signal)
    if rules.any_open and sale is None and signal + ENTRY_WAIT < (end if exit_ is None else exit_):
        return Arm(UNKNOWN, signal=signal, unknown_from=signal + ENTRY_WAIT)
    return Arm(HELD, exit_, signal) if exit_ is not None else replace(open_end, signal=signal)


def _early(arm: Arm, doubled: int) -> float:
    """1 sold on or before the day the close doubled, 0 later or never, NaN unknown."""
    if arm.state == SOLD:
        return float(cast(int, arm.day) <= doubled)
    return math.nan if arm.state == UNKNOWN and cast(int, arm.unknown_from) < doubled else 0.0


def evaluate(p: Prices, t0: int, rules: Rules = MAIN) -> dict[str, Any]:
    """One event under one set of rules, as one flat row.

    `status`: `no_buy`; `jump` (the price level cannot be followed to the last sale); `unsettled` (no last sale);
    `undecided` (some stop cannot be told); `complete`. Money columns are what 1 becomes, NaN where unknown: `hold`,
    `fund` (0050 bought and sold on the hold's days), `<stop>` and `<stop>_fund` (0050 after the sale), `last_close`.
    A stop that sold before a missing last sale keeps its known money.
    """
    bars, fill = p.bars, p.bars.valid if rules.any_open else p.bars.fillable
    if not bars.valid[t0]:
        raise ValueError("t0 needs a valid close")
    final_wait = ENTRY_WAIT if rules.any_open else FINAL_WAIT
    end = t0 + HORIZON + final_wait
    jump = _first(p.jumps, t0 + 1, end)
    if jump is not None:
        end = jump - 1
    row: dict[str, Any] = {
        "status": "no_buy", "entry": -1, "exit": -1, "doubled": -1, "hold": math.nan, "fund": math.nan, "last_close": math.nan,
        "first_block": p.blocked(t0 + 1), "final_block": "",
    }  # fmt: skip
    for stop in STOPS:
        row |= {f"{stop}_state": "", f"{stop}_signal": -1, f"{stop}_day": -1, f"{stop}_block": ""}
        row |= {stop: math.nan, f"{stop}_fund": math.nan, f"{stop}_early": math.nan}
    entry = _first(fill, t0 + 1, min(t0 + ENTRY_WAIT, end))
    if entry is None:
        return row | {"status": "jump" if jump is not None and jump <= t0 + ENTRY_WAIT else "no_buy"}
    watched = t0 + HORIZON
    exit_ = _first(fill, watched + 1, end)
    bought = float(bars.open[entry])

    def money(day: int) -> float:
        return growth(bought, float(bars.open[day]), rules.slippage)

    base = bought if rules.target_from_purchase else float(bars.close[t0])
    with np.errstate(invalid="ignore"):
        doubles = bars.valid & (bars.close >= TARGET * base * (1 - mbt.REL_TOL))
    doubled = _first(doubles, entry if rules.target_from_purchase else t0 + 1, min(watched, end))
    fund_ok = exit_ is not None and bool(p.fund_valid[exit_])
    row |= {"entry": entry, "doubled": -1 if doubled is None else doubled}
    row["last_close"] = growth(bought, float(bars.close[entry : end + 1][bars.valid[entry : end + 1]][-1]), rules.slippage)
    if watched + 1 <= end:
        row["final_block"] = p.blocked(watched + 1)
    if exit_ is not None:
        row |= {"exit": exit_, "hold": money(exit_)}
        if fund_ok and p.fund_valid[entry]:
            row["fund"] = growth(float(p.fund_open[entry]), float(p.fund_open[exit_]), rules.slippage, FUND_TAX)
    arms = {stop: _arm(p, stop, t0, entry, exit_, end, jump is not None, rules) for stop in STOPS}
    for stop, arm in arms.items():
        row |= {f"{stop}_state": arm.state, f"{stop}_signal": -1 if arm.signal is None else arm.signal, f"{stop}_day": -1 if arm.day is None else arm.day}
        if arm.signal is not None and arm.signal + 1 <= end:
            row[f"{stop}_block"] = p.blocked(arm.signal + 1)
        if doubled is not None and doubled >= entry:
            row[f"{stop}_early"] = _early(arm, doubled)
        if arm.day is None:
            continue
        row[stop] = row[f"{stop}_fund"] = money(arm.day)
        if arm.state == SOLD:
            row[f"{stop}_fund"] = _moved(p, money(arm.day), arm.day + rules.fund_delay, exit_, fund_ok, rules.slippage)
    states = {arm.state for arm in arms.values()}
    if exit_ is None:
        row["status"] = "jump" if jump is not None else "unsettled"
    else:
        row["status"] = "undecided" if UNKNOWN in states else "complete"
    return row


def _moved(p: Prices, cash: float, start: int, exit_: int | None, fund_ok: bool, slippage: float) -> float:
    """The sale's money after 0050 from the first usable open of `start` on until the hold's last sale."""
    if exit_ is None:
        return math.nan
    switch = _first(p.fund_valid, start, exit_ - 1)
    if switch is None:
        return cash  # 0050 was never bought, so its open on the last day does not matter
    return cash * growth(float(p.fund_open[switch]), float(p.fund_open[exit_]), slippage, FUND_TAX) if fund_ok else math.nan


# --- the table of one stock --------------------------------------------------------------------------------------------------


def trade_stock(permit: OutcomePermit, code: str, reference: pd.DataFrame, events: Sequence[tuple[int, float]], fund: tuple[_Floats, _Bools]) -> pd.DataFrame:
    """Every event of one stock under the main rules and each check; `events` are (t0, the close the counts saved)."""
    if not isinstance(permit, OutcomePermit):
        raise PermissionError("trades stay closed until study_steps_v1.open_outcomes has checked the counts and the exposure event")
    prices = stock_prices(code, reference, fund)
    rows: list[dict[str, Any]] = []
    for t0, close0 in events:
        if not prices.bars.close[t0] == close0:
            raise RedoStep(f"{code} at {t0}: the counts saw a close of {close0!r}, these prices give {prices.bars.close[t0]!r}; count again")
        rows += [{"code": code, "t0": t0, "rules": name, **evaluate(prices, t0, rules)} for name, rules in {"main": MAIN, **CHECKS}.items()]
    return pd.DataFrame(rows)
