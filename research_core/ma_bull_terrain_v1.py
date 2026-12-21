"""MA bull-alignment events grouped by their support/resistance context (`ma-bull-terrain.v1`).

Rules follow the preregistration in `tasks/20261221-ma-bull-terrain/mission.md` (V1-V7). The first
day of SMA5 > SMA10 > SMA20 > SMA60 (`entry-states.v1` row `ma1`) is the event t0; the support and
resistance known at t0's close sort the events into groups, and the outcome asks whether the close
first rises 4 ATR or first closes below the outcome's 60-valid-day average within 120 sessions.

Pure functions over arrays a caller has already read; no reader lives here and the tests read no
market data:

- events and outcome (V1, V2): `select_events`, `outcome_average`, `label_outcome`;
- flags and groups (V3): `volume_bands`, `price_lines`, `flag_a`, `flag_s`, `flag_r`, `flags`,
  `main_group`, `g0_kind`;
- inputs (V3, V4, V5): `controls`, `w1`..`w4`, `market_up`, `electronics`;
- one trade per event (V6): `trade`, `stopped_returns`;
- scoring (V3, V4, V5): `fit_logistic`, `design`, `contrasts`, `indicator_ame`, `interaction`,
  `bootstrap`, `interval_and_p`, `holm`, `comparison_gate`, `verdict`, `overall`, `half_split`,
  `rolling_brier`, `overlap`.

Every index is a position on the study calendar (`pr17_calendar()`); `last` is the index of the
study's final session (2026-10-12). A day is valid when its row has a positive close and the
caller's quality mark; `status` tells why a day is not valid (suspended or missing).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray

from research_core import volume_by_price_v1 as vbp
from research_core.pattern_scan_events_v1 import per_group_cooldown

DEFINITION_ID = "ma-bull-terrain.v1"

K = 20  # look-back for breakouts and the frozen support band (C2)
HORIZON = 120  # outcome window in calendar sessions
UP_ATR = 4.0  # outcome target: close >= C0 + 4 x ATR0
Q_WINDOW = 60  # outcome average: last 60 valid closes
NEAR_ATR = 1.0  # flags S and R: within 1 ATR
SLOW_RANGE_ATR = 4.0  # flag S: 20-day close range at most 4 ATR
PRICE_LINE_WINDOW = 60  # price-only control: 60-day high and low
ENTRY_WINDOW = 5  # trades: entry searched on t0+1..t0+5
BUY_FEE = 0.001425
SELL_FEE = 0.001425
SELL_TAX = 0.003

DAY_VALID, DAY_SUSPENDED, DAY_MISSING = 0, 1, 2

RIDGE = 1.0
ROUNDS = 2000
SEED = 20261221
LEVEL = 0.99
ALPHA = 0.05
MIN_EVENTS = 300
MIN_STOCKS = 100
MIN_YEARS = 8
MIN_YEAR_EVENTS = 10
MIN_EACH_OUTCOME = 50
MIN_AME = 0.03
MIN_HALF_AME = 0.015
SPLIT_YEAR = 2018  # first year of the later half
BRIER_FIRST_YEAR = 2014
BRIER_LAST_YEAR = 2026
BRIER_MIN_TRAIN = 200
SPARSE_CELL = 20
SPARSE_SHARE = 0.20
REL_TOL = 1e-9  # floating-point tolerance for the outcome comparisons, not an economic margin
MIN_VALID_SHARE = 0.95  # a bootstrap needs at least 95% of its rounds estimable

ELECTRONICS = frozenset(("半導體業", "電腦及週邊設備業", "光電業", "通信網路業", "電子零組件業", "電子通路業", "資訊服務業", "其他電子業"))
UNKNOWN_INDUSTRIES = frozenset(("", "unknown", "unclassified", "(missing)", "未分類", "未分类", "None", "nan"))

GROUPS = ("G0", "G1a", "G1b", "G1c", "G2", "G3")

_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]


# --- rows, events and outcome (V1, V2) ------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class Bars:
    """One stock on the study calendar. A non-valid day keeps its `status` reason."""

    open: _Floats
    high: _Floats
    low: _Floats
    close: _Floats
    status: NDArray[np.int8]

    def __post_init__(self) -> None:
        n = len(self.close)
        if any(len(a) != n for a in (self.open, self.high, self.low, self.status)):
            raise ValueError("every array must have the calendar's length")
        marked = self.status == DAY_VALID
        if marked.any() and not _ohlc_ok(self.open, self.high, self.low, self.close)[marked].all():
            raise ValueError("a row marked valid needs finite positive OHLC with low <= open, close <= high")

    @classmethod
    def from_arrays(cls, open_: ArrayLike, high: ArrayLike, low: ArrayLike, close: ArrayLike, status: ArrayLike | None = None) -> Bars:
        """Build rows; without `status` a non-finite or non-positive close counts as missing."""
        o, h, lo, c = (np.asarray(a, dtype=np.float64) for a in (open_, high, low, close))
        if status is None:
            s = np.where(_ohlc_ok(o, h, lo, c), DAY_VALID, DAY_MISSING).astype(np.int8)
        else:
            s = np.asarray(status, dtype=np.int8)
        return cls(o, h, lo, c, s)

    @property
    def valid(self) -> _Bools:
        """Marked valid by the caller; the constructor already refused a valid row with bad OHLC."""
        return np.asarray(self.status == DAY_VALID)

    @property
    def fillable(self) -> _Bools:
        """Valid with a range: a one-price day (High == Low) is treated as not fillable."""
        with np.errstate(invalid="ignore"):
            return self.valid & (self.high > self.low)


def _ohlc_ok(o: _Floats, h: _Floats, lo: _Floats, c: _Floats) -> _Bools:
    """Finite positive OHLC with low <= open, close <= high (a relative 1e-9 slack for rounding)."""
    with np.errstate(invalid="ignore"):
        finite = np.isfinite(o) & np.isfinite(h) & np.isfinite(lo) & np.isfinite(c)
        positive = (o > 0) & (h > 0) & (lo > 0) & (c > 0)
        slack = REL_TOL * np.where(np.isfinite(h), np.abs(h), 0.0)
        ordered = (lo <= o + slack) & (o <= h + slack) & (lo <= c + slack) & (c <= h + slack) & (lo <= h)
    return np.asarray(finite & positive & ordered)


def select_events(ma1: ArrayLike, eligible: ArrayLike) -> tuple[int, ...]:
    """t0 indices: `ma1 == 1` on an eligible day, then a 20-session earliest-first cooldown (MA1 card)."""
    state = np.asarray(ma1)
    ok = np.asarray(eligible, dtype=bool)
    if state.shape != ok.shape:
        raise ValueError("ma1 and eligible must align")
    return per_group_cooldown(int(i) for i in np.flatnonzero((state == 1) & ok))


def outcome_average(close: ArrayLike, valid: ArrayLike, window: int = Q_WINDOW) -> _Floats:
    """`Q(d)`: mean of the last `window` valid closes up to and including d; NaN on non-valid days or too few."""
    c = np.asarray(close, dtype=np.float64)
    v = np.asarray(valid, dtype=bool)
    out = np.full(len(c), np.nan)
    positions = np.flatnonzero(v)
    if len(positions) < window:
        return out
    # each window is summed on its own (no running total minus a lagged total), so a flat price stays flat
    windows = np.lib.stride_tricks.sliding_window_view(c[positions], window)
    out[positions[window - 1 :]] = windows.mean(axis=1)
    return out


def below(close: float, line: float) -> bool:
    """`close < line` beyond floating-point noise: a close equal to the line up to 1e-9 is not below it."""
    return close < line - REL_TOL * abs(line)


def at_least(close: float, target: float) -> bool:
    """`close >= target`, accepting a close short of the target only by floating-point noise (1e-9)."""
    return close >= target - REL_TOL * abs(target)


@dataclass(frozen=True)
class Outcome:
    """V2 result. `kind` is up, down, undecided, stopped or unknown; `y` is 1, 0 or None (unknown)."""

    kind: str
    y: int | None
    decision: int | None  # index of the up/down day
    label_day: int | None  # when Y became known: the decision day, else t0 + HORIZON
    suspended: int  # non-valid days by reason, from t0+1 to the decision (or t0 + HORIZON)
    missing: int
    reason: str | None = None


def label_outcome(bars: Bars, t0: int, atr0: float, last: int | None = None, q: _Floats | None = None) -> Outcome:
    """First of `Close >= C0 + 4 ATR0` (Y = 1) or `Close < Q` (Y = 0) on a valid day within 120 sessions.

    Both conditions are checked on the same valid day and a tie counts as down. The comparisons
    allow only floating-point noise (`below`, `at_least`, relative 1e-9), never an economic margin. Exclusion uses only
    facts known at t0: a non-positive ATR0, or t0 + 120 after `last`. An undecided event whose stock
    has no valid day from some day of the window through `last` is `stopped`; both are Y = 0 and
    their label is known at t0 + 120.
    """
    n = len(bars.close)
    last = n - 1 if last is None else last
    if not 0 <= t0 <= last < n:
        raise IndexError(t0)
    valid = bars.valid
    if not valid[t0]:
        raise ValueError("t0 must be a valid day")
    if not (math.isfinite(atr0) and atr0 > 0):
        return Outcome("unknown", None, None, None, 0, 0, "atr0")
    if t0 + HORIZON > last:
        return Outcome("unknown", None, None, None, 0, 0, "window_after_cutoff")
    q = outcome_average(bars.close, valid) if q is None else q
    if not np.isfinite(q[t0]):
        raise ValueError("t0 needs 60 valid closes (eligibility)")
    c0 = float(bars.close[t0])
    target = c0 + UP_ATR * atr0
    suspended = missing = 0
    for d in range(t0 + 1, t0 + HORIZON + 1):
        if not valid[d]:
            if bars.status[d] == DAY_SUSPENDED:
                suspended += 1
            else:
                missing += 1
            continue
        close = float(bars.close[d])
        if below(close, float(q[d])):
            return Outcome("down", 0, d, d, suspended, missing)
        if at_least(close, target):
            return Outcome("up", 1, d, d, suspended, missing)
    after = np.flatnonzero(valid[t0 + 1 : last + 1])
    last_valid = t0 + 1 + int(after[-1]) if len(after) else t0
    kind = "stopped" if last_valid < t0 + HORIZON else "undecided"
    return Outcome(kind, 0, None, t0 + HORIZON, suspended, missing)


# --- support and resistance (V3) ------------------------------------------------------------------


@dataclass(frozen=True)
class Zone:
    low: float
    high: float


@dataclass(frozen=True)
class BandView:
    """Bands at one day's close. `known` False means 無法判定; a None side means 沒有帶."""

    known: bool
    below: Zone | None = None
    above: Zone | None = None


UNKNOWN = BandView(False)
BandSource = Callable[[int], BandView]


def volume_bands(bars: vbp.StockBars) -> BandSource:
    """`volume-by-price.v1` bands: unknown when the profile or the anchor close is missing."""

    def at(day: int) -> BandView:
        if day < 0:
            return UNKNOWN
        profile = bars.profile(day)
        if profile is None or not np.isfinite(bars.close[day]):
            return UNKNOWN
        anchor = float(bars.close[day])  # the same selection as `vbp.bands_at`, from one profile
        lower, upper = profile.band_below(anchor), profile.band_above(anchor)
        return BandView(True, None if lower is None else Zone(lower.low, lower.high), None if upper is None else Zone(upper.low, upper.high))

    return at


def price_lines(bars: Bars, window: int = PRICE_LINE_WINDOW) -> BandSource:
    """Price-only control: zero-width zones at `max High` and `min Low` of the previous `window` rows.

    The high is a zone above when it lies at or above day d's close, the low below when it lies at or
    below it, with the same edge tolerance as `Profile.band_above` / `band_below`; a line exactly at
    the close is kept. A non-valid row in the window or on d is unknown.
    """
    valid = bars.valid

    def at(day: int) -> BandView:
        if day < window or not valid[day] or not valid[day - window : day].all():
            return UNKNOWN
        high = float(np.max(bars.high[day - window : day]))
        low = float(np.min(bars.low[day - window : day]))
        close = float(bars.close[day])
        # the same edge rule as `Profile.band_below` / `band_above`: a line exactly at the close is kept
        below = Zone(low, low) if low <= close * (1 + vbp.EPS) else None
        above = Zone(high, high) if high >= close * (1 - vbp.EPS) else None
        return BandView(True, below, above)

    return at


@dataclass(frozen=True)
class FlagA:
    """Breakout state: A1 retest held, A2 not yet retested, A3 back in band above its low, none, unknown."""

    state: str
    breakout: int | None = None
    zone: Zone | None = None


def flag_a(bars: Bars, bands: BandSource, t0: int, k: int = K) -> FlagA:
    """Latest s in [t0-k+1, t0] whose close exceeds `U(s-1).high` and has not failed by t0.

    Searching from the latest s back, a candidate whose band at s-1 is unknown, or with a non-valid
    close in [s, t0], makes the flag unknown unless a later candidate already qualified.
    """
    close, low, valid = bars.close, bars.low, bars.valid
    for s in range(t0, t0 - k, -1):
        view = bands(s - 1)
        if not view.known or not valid[s : t0 + 1].all():
            return FlagA("unknown")
        zone = view.above
        if zone is None or not close[s] > zone.high:
            continue
        after = slice(s + 1, t0 + 1)
        closes, lows = close[after], low[after]
        if (closes < zone.low).any() or not close[t0] > zone.high:
            continue  # failed: look for an earlier breakout
        if (closes > zone.high).all():
            state = "A1" if (lows <= zone.high).any() else "A2"
        else:
            state = "A3"
        return FlagA(state, s, zone)
    return FlagA("none")


def flag_s(bars: Bars, bands: BandSource, t0: int, atr0: float, k: int = K) -> str:
    """Support known at t0-k, held, tested, close 0..1 ATR above its top, 20-day range <= 4 ATR.

    Returns S, S_in_band (held, tested and slow but the close is still inside the band), none or unknown.
    """
    if not (math.isfinite(atr0) and atr0 > 0):
        return "unknown"
    view = bands(t0 - k)
    window = slice(t0 - k + 1, t0 + 1)
    if not view.known or not bars.valid[window].all():
        return "unknown"
    zone = view.below
    if zone is None:
        return "none"
    closes, lows = bars.close[window], bars.low[window]
    held = bool((closes >= zone.low).all())
    tested = bool((lows <= zone.high).any())
    slow = (float(closes.max()) - float(closes.min())) / atr0 <= SLOW_RANGE_ATR
    if not (held and tested and slow):
        return "none"
    c0 = float(bars.close[t0])
    distance = (c0 - zone.high) / atr0
    if 0 <= distance <= NEAR_ATR:
        return "S"
    if zone.low <= c0 < zone.high:
        return "S_in_band"
    return "none"


def flag_r(bars: Bars, bands: BandSource, t0: int, atr0: float) -> str:
    """Resistance band at t0 whose bottom is within 1 ATR above the close: R, none or unknown."""
    if not (math.isfinite(atr0) and atr0 > 0):
        return "unknown"
    view = bands(t0)
    if not view.known:
        return "unknown"
    if view.above is None:
        return "none"
    return "R" if (view.above.low - float(bars.close[t0])) / atr0 <= NEAR_ATR else "none"


@dataclass(frozen=True)
class Flags:
    a: FlagA
    s: str
    r: str


def flags(bars: Bars, bands: BandSource, t0: int, atr0: float, k: int = K) -> Flags:
    """All three flags; a non-positive ATR0 makes every flag unknown."""
    if not (math.isfinite(atr0) and atr0 > 0):
        return Flags(FlagA("unknown"), "unknown", "unknown")
    return Flags(flag_a(bars, bands, t0, k), flag_s(bars, bands, t0, atr0, k), flag_r(bars, bands, t0, atr0))


def main_group(f: Flags) -> str:
    """Mutually exclusive main group in the order A -> S -> R; an unknown flag reached first excludes the event."""
    a = f.a.state
    if a == "unknown":
        return "unknown"
    if a in ("A1", "A2", "A3"):
        return {"A1": "G1a", "A2": "G1b", "A3": "G1c"}[a]
    if f.s == "unknown":
        return "unknown"
    if f.s == "S":
        return "G2"
    if f.r == "unknown":
        return "unknown"
    return "G3" if f.r == "R" else "G0"


def g0_kind(bands: BandSource, t0: int) -> str:
    """For a G0 event: no_band (no band above or below at t0) or away (a band, not near)."""
    view = bands(t0)
    return "no_band" if view.known and view.above is None and view.below is None else "away"


# --- inputs (V3 controls, V4 W family, V5 subgroups) --------------------------------------------


def controls(bars: Bars, t0: int, sma60: float, atr0: float, turnover20: float) -> dict[str, float]:
    """dist60, ret20, atrp and liq at t0; NaN where an input is unknown (the event is then excluded)."""
    c0 = float(bars.close[t0])
    ok_atr = math.isfinite(atr0) and atr0 > 0
    back = t0 - 20
    ret20 = float(c0 / bars.close[back] - 1) if back >= 0 and bars.valid[back] else math.nan
    return {
        "dist60": (c0 - sma60) / atr0 if ok_atr and math.isfinite(sma60) else math.nan,
        "ret20": ret20,
        "atrp": atr0 / c0 if ok_atr else math.nan,
        "liq": math.log1p(turnover20) if math.isfinite(turnover20) and turnover20 >= 0 else math.nan,
    }


def w1(sma: Sequence[_Floats], atr: _Floats, t0: int) -> bool | None:
    """Convergence then divergence: some d in [t0-10, t0-1] with spread <= 1, spread(t0) >= 2 x the
    window's minimum spread, and SMA5 rising. `sma` is (SMA5, SMA10, SMA20, SMA60); spread is in ATR14."""
    days = np.arange(t0 - 10, t0 + 1)
    if days[0] < 1:
        return None
    stack = np.vstack([np.asarray(s, dtype=np.float64)[days] for s in sma])
    a = np.asarray(atr, dtype=np.float64)[days]
    if not (np.isfinite(stack).all() and np.isfinite(a).all() and (a > 0).all()):
        return None
    sma5 = np.asarray(sma[0], dtype=np.float64)
    if not (math.isfinite(sma5[t0 - 1]) and math.isfinite(sma5[t0])):
        return None
    spread = (stack.max(axis=0) - stack.min(axis=0)) / a
    before = spread[:-1]
    return bool((before <= 1).any() and spread[-1] >= 2 * before.min() and sma5[t0] > sma5[t0 - 1])


def w2(volume: _Floats, valid: _Bools, t0: int) -> bool | None:
    """Relative volume: Vol(t0) >= 1.5 x mean of the 20 previous rows (adjusted lots)."""
    if t0 < 20 or not valid[t0 - 20 : t0 + 1].all():
        return None
    window = np.asarray(volume[t0 - 20 : t0], dtype=np.float64)
    if not np.isfinite(window).all() or not math.isfinite(float(volume[t0])):
        return None
    return bool(volume[t0] >= 1.5 * window.mean())


def _sma(close: _Floats, valid: _Bools, day: int, length: int) -> float:
    if day - length + 1 < 0 or not valid[day - length + 1 : day + 1].all():
        return math.nan
    return float(np.mean(close[day - length + 1 : day + 1]))


def w3(bars: Bars, t0: int) -> bool | None:
    """Long average rising: C0 > SMA240(t0) > SMA240(t0-20); a non-valid row in either window is unknown."""
    now, before = _sma(bars.close, bars.valid, t0, 240), _sma(bars.close, bars.valid, t0 - 20, 240)
    if not (math.isfinite(now) and math.isfinite(before)):
        return None
    return bool(bars.close[t0] > now and now > before)


def w4(bars: Bars, t0: int) -> bool | None:
    """Near a one-year high: C0 >= 0.75 x max close of t0-249..t0; fewer than 200 valid closes is unknown."""
    if t0 - 249 < 0:
        return None
    window = slice(t0 - 249, t0 + 1)
    valid = bars.valid[window]
    if int(valid.sum()) < 200:
        return None
    return bool(bars.close[t0] >= 0.75 * float(np.max(bars.close[window][valid])))


def market_up(close: _Floats, valid: _Bools, day: int) -> bool | None:
    """0050 regime: close(day) > SMA200(day); unknown when the day or its window has a non-valid row."""
    sma = _sma(np.asarray(close, dtype=np.float64), np.asarray(valid, dtype=bool), day, 200)
    if not math.isfinite(sma) or not valid[day]:
        return None
    return bool(close[day] > sma)


def electronics(industry: str | None) -> bool | None:
    """Current official industry: True for the eight electronics categories, None when unclassified."""
    if industry is None or str(industry) in UNKNOWN_INDUSTRIES:
        return None
    return str(industry) in ELECTRONICS


# --- one trade per event (V6) -------------------------------------------------------------------


@dataclass(frozen=True)
class Trade:
    """status: settled, no_entry, decided_before_entry or unsettled. `comparable` says whether 0050
    has a valid open on both dates; `excess` is NaN when it does not."""

    status: str
    entry: int | None = None
    exit: int | None = None
    net: float = math.nan
    bench: float = math.nan
    excess: float = math.nan
    comparable: bool = False
    holding: int | None = None
    drawdown: float = math.nan


def _first(mask: _Bools, start: int, stop: int) -> int | None:
    if start > stop:
        return None
    hits = np.flatnonzero(mask[start : stop + 1])
    return start + int(hits[0]) if len(hits) else None


def net_return(entry_open: float, exit_open: float) -> float:
    return exit_open * (1 - SELL_FEE - SELL_TAX) / (entry_open * (1 + BUY_FEE)) - 1


def trade(bars: Bars, outcome: Outcome, t0: int, last: int, bench_open: _Floats, bench_valid: _Bools) -> Trade:
    """Buy at the first fillable open in t0+1..t0+5; sell at the first fillable open after the decision
    day (undecided: at or after t0+121). A decision strictly before the entry day drops the trade; an exit
    after `last` or no fillable day left is unsettled, never a made-up price."""
    if outcome.y is None:
        raise ValueError("an unknown outcome has no trade")
    fillable = bars.fillable
    entry = _first(fillable, t0 + 1, min(t0 + ENTRY_WINDOW, last))
    if entry is None:
        return Trade("no_entry")
    if outcome.decision is not None and outcome.decision < entry:
        return Trade("decided_before_entry", entry)
    start = outcome.decision + 1 if outcome.decision is not None else t0 + HORIZON + 1
    exit_ = _first(fillable, max(start, entry + 1), last)
    if exit_ is None:
        return Trade("unsettled", entry)
    entry_open, exit_open = float(bars.open[entry]), float(bars.open[exit_])
    net = net_return(entry_open, exit_open)
    held = bars.close[entry:exit_][bars.valid[entry:exit_]]
    drawdown = min(0.0, float(held.min()) / entry_open - 1) if len(held) else 0.0
    bo = np.asarray(bench_open, dtype=np.float64)
    bv = np.asarray(bench_valid, dtype=bool)
    comparable = bool(bv[entry] and bv[exit_] and np.isfinite(bo[[entry, exit_]]).all() and bo[entry] > 0 and bo[exit_] > 0)
    bench = float(bo[exit_] / bo[entry] - 1) if comparable else math.nan
    excess = net - bench if comparable else math.nan
    return Trade("settled", entry, exit_, net, bench, excess, comparable, exit_ - entry, drawdown)


def stopped_returns(bars: Bars, entry: int, last: int) -> tuple[float, float]:
    """Sensitivity only, for a stopped event: exit at the last valid close (after costs), and -100%."""
    valid = np.flatnonzero(bars.valid[entry : last + 1])
    if not len(valid):
        return math.nan, -1.0
    close = float(bars.close[entry + int(valid[-1])])
    return net_return(float(bars.open[entry]), close), -1.0


# --- scoring (V3 model, V4 judgement, V5 interactions) ------------------------------------------


@dataclass(frozen=True, eq=False)
class Logistic:
    """Logistic regression; continuous columns standardised, `coef[0]` the intercept."""

    mean: _Floats
    scale: _Floats
    coef: _Floats

    def predict(self, x: ArrayLike) -> _Floats:
        z = (np.asarray(x, dtype=np.float64) - self.mean) / self.scale
        return _sigmoid(self.coef[0] + z @ self.coef[1:])


def _sigmoid(v: _Floats) -> _Floats:
    out = np.empty_like(v)
    pos = v >= 0
    out[pos] = 1 / (1 + np.exp(-v[pos]))
    e = np.exp(v[~pos])
    out[~pos] = e / (1 + e)
    return out


def fit_logistic(
    x: ArrayLike, y: ArrayLike, continuous: Sequence[bool], weight: ArrayLike | None = None, ridge: float = RIDGE, max_iter: int = 100, tol: float = 1e-10
) -> Logistic:
    """Weighted IRLS with an L2 penalty `ridge` on every coefficient but the intercept.

    Only `continuous` columns are standardised (weighted mean, weighted population SD); dummies stay 0/1.
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    w = np.ones(len(y)) if weight is None else np.asarray(weight, dtype=np.float64)
    cont = np.asarray(continuous, dtype=bool)
    if x.ndim != 2 or len(x) != len(y) or len(w) != len(y) or x.shape[1] != len(cont) or not len(y):
        raise ValueError("x must be rows by inputs, with one outcome, weight and type per column")
    if not (np.isfinite(x).all() and np.isin(y, (0.0, 1.0)).all() and (w >= 0).all() and w.sum() > 0):
        raise ValueError("inputs finite, outcomes 0 or 1, weights non-negative")
    mean = np.zeros(x.shape[1])
    scale = np.ones(x.shape[1])
    if cont.any():
        m = np.average(x[:, cont], axis=0, weights=w)
        sd = np.sqrt(np.average((x[:, cont] - m) ** 2, axis=0, weights=w))
        mean[cont] = m
        scale[cont] = np.where(sd > 0, sd, 1.0)
    design_ = np.column_stack([np.ones(len(y)), (x - mean) / scale])
    penalty = np.diag(np.r_[0.0, np.full(x.shape[1], ridge)])
    coef = np.zeros(design_.shape[1])
    for _ in range(max_iter):
        p = _sigmoid(design_ @ coef)
        ww = w * p * (1 - p)
        hessian = design_.T @ (design_ * ww[:, None]) + penalty
        step = np.linalg.solve(hessian, design_.T @ (w * (y - p)) - penalty @ coef)
        coef = coef + step
        if np.abs(step).max() < tol:
            return Logistic(mean, scale, coef)
    raise RuntimeError("logistic fit did not converge")


CONTROLS = ("dist60", "ret20", "atrp", "liq")


@dataclass(frozen=True)
class Design:
    """Column layout: controls, year dummies (first year dropped), then one dummy per indicator."""

    columns: tuple[str, ...]
    continuous: tuple[bool, ...]
    years: tuple[int, ...]
    indicators: tuple[str, ...]

    def matrix(self, events: pd.DataFrame, overrides: Mapping[str, float] | None = None) -> _Floats:
        """Rows for `events`; `overrides` fixes indicator columns (for counterfactual predictions)."""
        parts: list[_Floats] = [events[list(CONTROLS)].to_numpy(dtype=np.float64)]
        if self.years:
            year = events["year"].to_numpy()
            parts.append(np.column_stack([(year == y).astype(np.float64) for y in self.years]))
        values = {name: events[name].to_numpy(dtype=np.float64) for name in self.indicators}
        for name, value in (overrides or {}).items():
            values[name] = np.full(len(events), float(value))
        if self.indicators:
            parts.append(np.column_stack([values[name] for name in self.indicators]))
        return np.column_stack(parts)


def design(events: pd.DataFrame, indicators: Sequence[str], with_years: bool = True) -> Design:
    years = tuple(sorted(int(y) for y in events["year"].unique()))[1:] if with_years else ()
    columns = (*CONTROLS, *(f"year_{y}" for y in years), *indicators)
    continuous = (True,) * len(CONTROLS) + (False,) * (len(years) + len(indicators))
    return Design(columns, continuous, years, tuple(indicators))


def group_indicators(events: pd.DataFrame, levels: Sequence[str] = GROUPS[1:]) -> pd.DataFrame:
    """Add one 0/1 column `is_<group>` per non-reference group (G0 is the reference)."""
    out = events.copy()
    for g in levels:
        out[f"is_{g}"] = out["group"].eq(g).astype(np.float64)
    return out


def ame(model: Logistic, layout: Design, events: pd.DataFrame, a: Mapping[str, float], b: Mapping[str, float]) -> float:
    """Average of p(indicators set to `a`) - p(set to `b`) over `events`, in probability units."""
    if not len(events):
        return math.nan
    pa = model.predict(layout.matrix(events, a))
    pb = model.predict(layout.matrix(events, b))
    return float(np.mean(pa - pb))


def _zeros(layout: Design) -> dict[str, float]:
    return {name: 0.0 for name in layout.indicators if name.startswith("is_")}


CONTRASTS: dict[str, tuple[tuple[str, ...], str, int]] = {
    # name: (groups A, group B, helpful direction)
    "P1": (("G1a", "G1b"), "G0", +1),
    "P2": (("G1a",), "G1b", +1),
    "P3": (("G2",), "G0", +1),
    "P4": (("G3",), "G0", -1),
}


def _avg(values: _Floats, weight: _Floats | None) -> float:
    if not len(values):
        return math.nan
    if weight is None:
        return float(np.mean(values))
    return float(np.average(values, weights=weight)) if weight.sum() > 0 else math.nan


def _mass(frame: pd.DataFrame, mask: _Bools, weight: _Floats | None) -> float:
    return float(mask.sum() if weight is None else weight[mask].sum())


def _both_outcomes(frame: pd.DataFrame, weight: _Floats | None) -> bool:
    y = frame["y"].to_numpy(dtype=np.float64)
    w = np.ones(len(y)) if weight is None else weight
    return bool(w[y == 1].sum() > 0 and w[y == 0].sum() > 0)


def safe_fit(x: _Floats, y: _Floats, continuous: Sequence[bool], weight: _Floats | None = None) -> Logistic | None:
    """`fit_logistic`, or None when the sample has one outcome only or the fit does not converge."""
    w = np.ones(len(y)) if weight is None else weight
    if not (w[y == 1].sum() > 0 and w[y == 0].sum() > 0):
        return None
    try:
        return fit_logistic(x, y, continuous, w)
    except (RuntimeError, np.linalg.LinAlgError):
        return None


def contrast(model: Logistic, layout: Design, frame: pd.DataFrame, name: str, weight: _Floats | None = None) -> float:
    """Controlled difference of one P contrast, averaged over the events of the compared groups.

    `frame` carries the `is_<group>` columns. Both sides need positive (weighted) mass, else NaN:
    a side that is absent is never stood in for by the model. P1 weighs G1a and G1b by their mass,
    and a G1 subgroup with no mass is left out rather than extrapolated.
    """
    groups_a, group_b, _ = CONTRASTS[name]
    group = frame["group"].to_numpy()
    side_a = np.isin(group, groups_a)
    side_b = group == group_b
    if _mass(frame, side_a, weight) <= 0 or _mass(frame, side_b, weight) <= 0:
        return math.nan
    mask = side_a | side_b
    members = frame.loc[mask]
    mw = None if weight is None else weight[mask]
    base = _zeros(layout)
    reference = {**base, **({} if group_b == "G0" else {f"is_{group_b}": 1.0})}
    pb = model.predict(layout.matrix(members, reference))
    values, masses = [], []
    for g in groups_a:
        m = _mass(frame, group == g, weight)
        if m <= 0:
            continue
        pa = model.predict(layout.matrix(members, {**base, f"is_{g}": 1.0}))
        values.append(_avg(pa - pb, mw))
        masses.append(m)
    if not values or not np.isfinite(values).all():
        return math.nan
    return float(np.average(values, weights=masses))


def fit_groups(events: pd.DataFrame, weight: _Floats | None = None, with_years: bool = True) -> tuple[Logistic | None, Design, pd.DataFrame]:
    """The grouped model: controls + year dummies + group dummies (G0 reference). The model is None when not estimable."""
    frame = group_indicators(events)
    layout = design(frame, [f"is_{g}" for g in GROUPS[1:]], with_years)
    model = safe_fit(layout.matrix(frame), frame["y"].to_numpy(dtype=np.float64), layout.continuous, weight)
    return model, layout, frame


def contrasts(events: pd.DataFrame, names: Sequence[str] = tuple(CONTRASTS), weight: _Floats | None = None) -> dict[str, float]:
    """All P contrasts from one grouped fit (optionally weighted); NaN where not estimable."""
    if not len(events):
        return {name: math.nan for name in names}
    model, layout, frame = fit_groups(events, weight)
    if model is None:
        return {name: math.nan for name in names}
    return {name: contrast(model, layout, frame, name, weight) for name in names}


def indicator_ame(events: pd.DataFrame, indicators: Sequence[str], target: str, weight: _Floats | None = None) -> float:
    """X and W families: controls + year dummies + 0/1 `indicators`; AME of `target` 1 vs 0 over all events.

    NaN when either value of `target` has no (weighted) mass or the fit is not estimable.
    """
    if not len(events):
        return math.nan
    t = events[target].to_numpy(dtype=np.float64)
    if _mass(events, t == 1, weight) <= 0 or _mass(events, t == 0, weight) <= 0:
        return math.nan
    layout = design(events, indicators)
    model = safe_fit(layout.matrix(events), events["y"].to_numpy(dtype=np.float64), layout.continuous, weight)
    if model is None:
        return math.nan
    p1 = model.predict(layout.matrix(events, {target: 1.0}))
    p0 = model.predict(layout.matrix(events, {target: 0.0}))
    return _avg(p1 - p0, weight)


def interaction(events: pd.DataFrame, name: str, level: str, weight: _Floats | None = None) -> float:
    """S family: AME(level = 1) - AME(level = 0) of contrast `name`, from one model with group x level terms.

    `level` is a 0/1 column (electronics, or 0050 above its SMA200); events with it unknown are dropped
    by the caller. Within each level the AME averages over that level's events of the compared groups.
    NaN when either side of the contrast has no mass within either level, or the fit is not estimable.
    """
    if not len(events):
        return math.nan
    frame = group_indicators(events)
    inter = []
    for g in GROUPS[1:]:
        frame[f"is_{g}_x"] = frame[f"is_{g}"] * frame[level]
        inter.append(f"is_{g}_x")
    indicators = [*(f"is_{g}" for g in GROUPS[1:]), level, *inter]
    layout = design(frame, indicators)
    model = safe_fit(layout.matrix(frame), frame["y"].to_numpy(dtype=np.float64), layout.continuous, weight)
    if model is None:
        return math.nan
    groups_a, group_b, _ = CONTRASTS[name]
    group = frame["group"].to_numpy()
    lv = frame[level].to_numpy(dtype=np.float64)
    out = []
    for value in (1.0, 0.0):
        in_level = lv == value
        side_a, side_b = np.isin(group, groups_a) & in_level, (group == group_b) & in_level
        if _mass(frame, side_a, weight) <= 0 or _mass(frame, side_b, weight) <= 0:
            return math.nan
        mask = side_a | side_b
        members = frame.loc[mask]
        mw = None if weight is None else weight[mask]

        def setting(g: str, value: float = value) -> dict[str, float]:
            values = {f"is_{x}": 0.0 for x in GROUPS[1:]} | {f"is_{x}_x": 0.0 for x in GROUPS[1:]} | {level: value}
            if g != "G0":
                values[f"is_{g}"] = 1.0
                values[f"is_{g}_x"] = value
            return values

        pb = model.predict(layout.matrix(members, setting(group_b)))
        values, masses = [], []
        for g in groups_a:
            m = _mass(frame, (group == g) & in_level, weight)
            if m <= 0:
                continue
            values.append(_avg(model.predict(layout.matrix(members, setting(g))) - pb, mw))
            masses.append(m)
        out.append(float(np.average(values, weights=masses)) if values and np.isfinite(values).all() else math.nan)
    return out[0] - out[1]


def bootstrap(
    events: pd.DataFrame, statistic: Callable[[pd.DataFrame, _Floats], float], rounds: int = ROUNDS, seed: int = SEED, binary: bool = True
) -> _Floats:
    """Two-way stock x year bootstrap: each round weights an event by how often its stock and its year
    were drawn, and `statistic(events, weight)` refits with those weights.

    A round is NaN, never an abort, when it draws nothing, when `binary` (the default, for every estimate
    of the 0/1 outcome) and the drawn events carry only one value of `y`, when the statistic raises a
    fit error, or when it returns a non-finite value. Pass `binary=False` for a statistic that does not
    use `y` (for example V6 returns), so its rounds are not dropped for having one outcome only.
    """
    if rounds < 1:
        raise ValueError("a bootstrap needs at least one round")
    y = events["y"].to_numpy(dtype=np.float64) if binary else None
    stock_codes, stock = np.unique(events["code"].astype(str).to_numpy(), return_inverse=True)
    year_values, year = np.unique(events["year"].to_numpy(), return_inverse=True)
    rng = np.random.default_rng(seed)
    out = np.full(rounds, np.nan)
    for r in range(rounds):
        sc = np.bincount(rng.integers(0, len(stock_codes), len(stock_codes)), minlength=len(stock_codes))
        yc = np.bincount(rng.integers(0, len(year_values), len(year_values)), minlength=len(year_values))
        w = (sc[stock] * yc[year]).astype(np.float64)
        if w.sum() <= 0:
            continue
        if y is not None and not (w[y == 1].sum() > 0 and w[y == 0].sum() > 0):
            continue
        try:
            value = statistic(events, w)
        except (RuntimeError, np.linalg.LinAlgError):
            continue
        out[r] = value if math.isfinite(value) else math.nan
    return out


@dataclass(frozen=True)
class Draws:
    """Bootstrap summary: percentile interval over estimable rounds, a conservative p and the counts."""

    low: float
    high: float
    p: float
    valid: int
    rounds: int

    @property
    def enough(self) -> bool:
        """At least 95% of the rounds estimable; no rounds at all is never enough."""
        return self.rounds > 0 and self.valid > 0 and self.valid >= math.ceil(MIN_VALID_SHARE * self.rounds)


def interval_and_p(draws: ArrayLike, level: float = LEVEL) -> Draws:
    """Percentile interval of the estimable rounds; two-sided p over all rounds, counting every
    non-estimable round on both sides: p = (1 + 2 (min(#<=0, #>=0) + #NaN)) / (1 + rounds), capped at 1."""
    d = np.asarray(draws, dtype=np.float64)
    finite = d[np.isfinite(d)]
    missing = len(d) - len(finite)
    if not len(finite):
        return Draws(math.nan, math.nan, 1.0, 0, len(d))
    tail = (1 - level) / 2 * 100
    low, high = np.percentile(finite, [tail, 100 - tail])
    p = min(1.0, (1 + 2 * (min(int((finite <= 0).sum()), int((finite >= 0).sum())) + missing)) / (1 + len(d)))
    return Draws(float(low), float(high), p, len(finite), len(d))


def holm(pvalues: Sequence[float], alpha: float = ALPHA) -> list[bool]:
    """Holm step-down rejections for one family."""
    order = sorted(range(len(pvalues)), key=lambda i: pvalues[i])
    reject = [False] * len(pvalues)
    m = len(pvalues)
    for rank, i in enumerate(order):
        if pvalues[i] <= alpha / (m - rank):
            reject[i] = True
        else:
            break
    return reject


def gate_side(side: pd.DataFrame) -> bool:
    """One side of a comparison meets the minimum: events, stocks, years with >= 10 events, each outcome."""
    if len(side) < MIN_EVENTS or side["code"].nunique() < MIN_STOCKS:
        return False
    per_year = side.groupby("year").size()
    positives = int(side["y"].sum())
    return int((per_year >= MIN_YEAR_EVENTS).sum()) >= MIN_YEARS and min(positives, len(side) - positives) >= MIN_EACH_OUTCOME


def gate(events: pd.DataFrame, group_names: Iterable[str]) -> bool:
    return gate_side(events.loc[events["group"].isin(list(group_names))])


def comparison_gate(events: pd.DataFrame, name: str) -> bool:
    groups_a, group_b, _ = CONTRASTS[name]
    return gate(events, groups_a) and gate(events, [group_b])


def indicator_gate(events: pd.DataFrame, target: str) -> bool:
    """X and W families: both values of the 0/1 `target` meet the same minimum."""
    t = events[target].to_numpy(dtype=np.float64)
    return gate_side(events.loc[t == 1]) and gate_side(events.loc[t == 0])


VERDICTS = ("undeterminable", "helpful", "reverse", "no_difference")


def verdict(gated: bool, rejected: bool, estimate: float, early: float, late: float, direction: int, draws: Draws | None = None) -> str:
    """V4 table: helpful needs Holm rejection, >= 3 pp in the helpful direction and both halves >= 1.5 pp.

    Not estimable is undeterminable, never no_difference: a failed gate, a non-finite estimate or
    half, or a bootstrap with fewer than 95% estimable rounds.
    """
    if not gated or not all(math.isfinite(v) for v in (estimate, early, late)) or (draws is not None and not draws.enough):
        return "undeterminable"
    signed = direction * estimate
    if rejected and signed >= MIN_AME and direction * early >= MIN_HALF_AME and direction * late >= MIN_HALF_AME:
        return "helpful"
    if rejected and signed <= -MIN_AME:
        return "reverse"
    return "no_difference"


def overall(p1: str, p3: str) -> str:
    """Headline shape from P1 and P3: supported, not_supported or undetermined."""
    for v in (p1, p3):
        if v not in VERDICTS:
            raise ValueError(v)
    if "helpful" in (p1, p3):
        return "supported"
    return "undetermined" if "undeterminable" in (p1, p3) else "not_supported"


def _halves(events: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    return events.loc[events["year"] < SPLIT_YEAR], events.loc[events["year"] >= SPLIT_YEAR]


def half_split(events: pd.DataFrame, name: str) -> tuple[float, float]:
    """The P contrast refitted on t0 years before 2018 and from 2018 on; NaN for a half where it is not estimable."""
    early, late = _halves(events)
    return contrasts(early, (name,))[name], contrasts(late, (name,))[name]


def indicator_half_split(events: pd.DataFrame, indicators: Sequence[str], target: str) -> tuple[float, float]:
    """`indicator_ame` on each half; NaN for a half where it is not estimable."""
    early, late = _halves(events)
    return indicator_ame(early, indicators, target), indicator_ame(late, indicators, target)


def rolling_brier(events: pd.DataFrame, calendar: pd.DatetimeIndex, years: Sequence[int] = range(BRIER_FIRST_YEAR, BRIER_LAST_YEAR + 1)) -> pd.DataFrame:
    """Descriptive yearly Brier of the baseline and the grouped model (no year dummies).

    Year Y trains on events whose `label_day` (calendar index) is before Y's first session, undecided
    and stopped Y = 0 included, standardised on that training set; it scores every event with t0 in Y.
    Years with fewer than 200 training events are skipped.
    """
    frame = group_indicators(events)
    sessions = calendar.to_numpy(dtype="datetime64[ns]")
    t0_dates = sessions[frame["t0"].to_numpy(dtype=np.int64)]
    rows: list[dict[str, Any]] = []
    for year in years:
        first = int(np.searchsorted(sessions, np.datetime64(f"{year}-01-01", "ns")))
        if first >= len(sessions):
            continue
        train = frame.loc[frame["label_day"].to_numpy(dtype=np.int64) < first]
        in_year = (t0_dates >= np.datetime64(f"{year}-01-01", "ns")) & (t0_dates < np.datetime64(f"{year + 1}-01-01", "ns"))
        test = frame.loc[in_year]
        row: dict[str, Any] = {"year": year, "train": len(train), "test": len(test), "scored": False}
        if len(train) >= BRIER_MIN_TRAIN and len(test) and 0 < train["y"].sum() < len(train):
            y = test["y"].to_numpy(dtype=np.float64)
            for label, indicators in (("base", []), ("grouped", [f"is_{g}" for g in GROUPS[1:]])):
                layout = design(train, indicators, with_years=False)
                model = safe_fit(layout.matrix(train), train["y"].to_numpy(dtype=np.float64), layout.continuous)
                row[f"brier_{label}"] = math.nan if model is None else float(np.mean((model.predict(layout.matrix(test)) - y) ** 2))
            row["scored"] = bool(np.isfinite([row["brier_base"], row["brier_grouped"]]).all())
        rows.append(row)
    return pd.DataFrame(rows)


def quintile_cells(values: ArrayLike) -> NDArray[np.int64]:
    """Quintile cell 0..4 of every value, cut on `values` itself; ties share a cell and a constant column is one cell.

    Edges are the distinct quintiles; every finite value lands in exactly one cell. Non-finite values raise.
    """
    x = np.asarray(values, dtype=np.float64)
    if not np.isfinite(x).all():
        raise ValueError("overlap needs finite inputs")
    edges = np.unique(np.quantile(x, [0.2, 0.4, 0.6, 0.8])) if len(x) else np.array([])
    return np.searchsorted(edges, x, side="right").astype(np.int64)


@dataclass(frozen=True)
class Overlap:
    """Counts per dist60 x ret20 cell and side; `share` of the two sides' events in sparse cells; `flag`
    is None when there are no events to judge."""

    table: pd.DataFrame
    cells: int
    share: float
    flag: bool | None


def overlap(events: pd.DataFrame, side_a: Iterable[str], side_b: Iterable[str]) -> Overlap:
    """Cells are cut on all `events` (quintiles of dist60 and ret20, up to 25 cells; ties and constants
    give fewer). The share counts the two sides' events in cells where either side has fewer than 20;
    every event of the two sides is counted exactly once."""
    a, b = list(side_a), list(side_b)
    if not len(events):
        return Overlap(pd.DataFrame(columns=pd.Index(["a", "b"])), 0, math.nan, None)
    cells = events.assign(q_dist=quintile_cells(events["dist60"].to_numpy()), q_ret=quintile_cells(events["ret20"].to_numpy()))
    members = cells.loc[cells["group"].isin(a + b)]
    if not len(members):
        return Overlap(pd.DataFrame(columns=pd.Index(["a", "b"])), 0, math.nan, None)
    members = members.assign(side=np.where(members["group"].isin(a), "a", "b"))
    table = members.groupby(["q_dist", "q_ret", "side"]).size().unstack("side", fill_value=0).reindex(columns=["a", "b"], fill_value=0)
    total = int(table.to_numpy().sum())
    if total != len(members):
        raise AssertionError("every event must fall in exactly one cell")
    sparse = table.loc[(table["a"] < SPARSE_CELL) | (table["b"] < SPARSE_CELL)]
    share = float(sparse.to_numpy().sum() / total)
    return Overlap(table, len(table), share, share > SPARSE_SHARE)
