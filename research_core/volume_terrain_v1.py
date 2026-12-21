"""Volume-by-price terrain events, their inputs and their scoring (`volume-terrain.v1`).

What happens when a close approaches, touches or crosses the band that `volume-by-price.v1`
selects above it (looking up) or below it (looking down). Rules follow the preregistration in
`tasks/20261218-volume-terrain/mission.md` (V1b-V5) and the definition card
`tasks/20261218-volume-terrain/cards/volume-terrain.md`, which records the details the mission's
tables leave to the program. Nothing here is a trading rule or part of any pattern.

Four parts, all pure functions over arrays a caller has already read:

- the clock (V2): `scan` walks one stock's rows, one timeline per direction, and returns the
  first touch of each frozen band (question 1) and its first close past the far edge (question 2)
  without classifying either outcome; `label_outcomes` classifies them later, in phase two;
- the inputs (V3): every event carries the baseline inputs, the terrain inputs and the
  secondary inputs, each known at the close the mission names;
- the scoring (V4, V5): a ridge-penalised logistic fit, yearly rolling Brier scores, a two-way
  stock-by-year bootstrap, the minimum-event gate and the verdicts;
- the decision-time checks (V1b): whether a corporate action's factor was known by a decision
  day, and whether the rows a decision used equal a rebuild known at that day up to one positive
  scale with the same quality.

No reader lives here and no market data is read by the tests. Every price, volume and ATR passed
in for one stock must sit in one comparison coordinate (mission V1b); the caller builds that, and
the masks `known` and `unproven` from the V1b checks, before calling `scan`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from datetime import time as clock_time
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray

from research_core import technical_daily_v1
from research_core import volume_by_price_v1 as vbp
from research_core.live_producer import PRODUCER_TZ

DEFINITION_ID = "volume-terrain.v1"
UP, DOWN = 1, -1
DIRECTIONS = (UP, DOWN)
APPROACH_ATR = 0.5
EXPIRY = 20
HORIZON = 5
CONTINUATION_ATR = 1.0
VELOCITY_LAG = 3
REL_TOL = 1e-9
SESSION_CLOSE = clock_time(13, 30)  # TWSE/TPEx regular-session close, Asia/Taipei

FIRST_YEAR, LAST_YEAR = 2014, 2026
GAP = HORIZON
RIDGE = 1.0
MIN_TRAIN, MIN_TRAIN_MINORITY = 200, 20
MIN_EVENTS, MIN_EACH_OUTCOME, MIN_STOCKS, MIN_YEARS = 300, 50, 50, 5
ROUNDS, SEED, LEVEL = 2000, 20261219, 0.99

TOUCH, CROSS = "touch", "cross"
FEATURES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    TOUCH: (("distance", "velocity"), ("width", "share")),
    CROSS: (("overshoot", "velocity"), ("width", "share", "touches", "test_ratio")),
}
SECONDARY = ("depth", "dwell", "rel_volume")

_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]


# --- rows ---------------------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class Rows:
    """One stock's rows in one coordinate; every price, volume and ATR of an invalid row is NaN.

    `atr` is ATR14 on these same prices (`atr14`); it may be NaN on a valid row during warm-up.
    """

    dates: pd.DatetimeIndex
    open: _Floats
    bars: vbp.StockBars
    atr: _Floats
    price_valid: _Bools

    @classmethod
    def from_prepared(cls, prepared: pd.DataFrame, share_factor: pd.Series, atr: _Floats | pd.Series | None = None) -> Rows:
        """`prepared` is one stock of `reference_factor_adjusted` with Open; `share_factor` as in `volume-by-price.v1`.

        A row is valid when its prices pass the ATR kernel's own check (`price_valid`: Quality, positive
        OHLC, Open and Close inside Low-High) and its volume and share factor are usable. `atr`
        defaults to `atr14(prepared)`.
        """
        if "Open" not in prepared:
            raise ValueError("missing columns: ['Open']")
        if not isinstance(prepared.index, pd.DatetimeIndex):
            raise ValueError("prepared needs a DatetimeIndex")
        prices = prepared.loc[:, ["Open", "High", "Low", "Close"]].to_numpy(dtype=np.float64, na_value=np.nan)
        opening, high, low, close = prices.T
        with np.errstate(invalid="ignore"):
            price_valid = prepared["Quality"].eq(True).fillna(False).to_numpy(dtype=bool) & np.isfinite(prices).all(axis=1) & (prices > 0).all(axis=1)
            price_valid &= (high >= low) & (opening >= low) & (opening <= high) & (close >= low) & (close <= high)
        checked = prepared.assign(Quality=price_valid)
        bars = vbp.StockBars.from_prepared(checked, share_factor)
        valid = np.isfinite(bars.close)
        if atr is None:
            atr = atr14(prepared)
        values = np.asarray(atr, dtype=np.float64)
        if values.shape != valid.shape:
            raise ValueError("atr must have one value per row")
        with np.errstate(invalid="ignore"):
            values = np.where(valid & np.isfinite(values) & (values > 0), values, np.nan)
        return cls(dates=prepared.index, open=np.where(valid, opening, np.nan), bars=bars, atr=values, price_valid=price_valid)

    @property
    def valid(self) -> _Bools:
        return np.isfinite(self.bars.close)

    def __len__(self) -> int:
        return len(self.bars.close)


def atr14(prepared: pd.DataFrame) -> _Floats:
    """ATR14 recomputed from these prices (`technical_daily_v1.compute_technical`), never the shared table's."""
    daily, _ = technical_daily_v1.compute_technical("", prepared)
    return daily["ATR14"].to_numpy(dtype=np.float64, na_value=np.nan)


# --- the clock (V2) and the inputs (V3) ----------------------------------------------------------


@dataclass
class _Track:
    direction: int
    band: vbp.Band
    selected: int
    frozen: int
    atr: float
    approached: bool
    touches: int = 0
    first_touch_done: bool = False
    in_band_volume: float = 0.0
    depth: float = 0.0
    dwell: int = 0
    broken: str | None = None


@dataclass(frozen=True)
class Scan:
    """Events of one stock and a tally of how its timelines ended (no outcome is in the tally)."""

    events: pd.DataFrame
    tally: Mapping[str, int] = field(default_factory=dict)


EVENT_COLUMNS = (
    "direction",
    "question",
    "day",
    "date",
    "complete_day",
    "complete_date",
    "selected_day",
    "freeze_day",
    "approached",
    "eligible",
    "band_low",
    "band_high",
    "band_volume",
    "band_share",
    "frozen_atr",
    "gap_open",
    "unknown_reason",
    *dict.fromkeys(name for pair in FEATURES.values() for group in pair for name in group),
    *SECONDARY,
)
OUTCOME_COLUMNS = ("outcome", "detail", "false_break")


def _edges(band: vbp.Band, direction: int) -> tuple[float, float, float]:
    near, far = (band.low, band.high) if direction == UP else (band.high, band.low)
    return near, far, band.width


def _x(price: float, near: float, width: float, direction: int) -> float:
    return direction * (price - near) / width


def _in_band_volume(high: float, low: float, shares: float, band: vbp.Band) -> float:
    """Shares of one day estimated inside the band, spread over Low-High as in `volume-by-price.v1`."""
    if high <= low:
        return shares if band.low <= low <= band.high else 0.0
    overlap = min(high, band.high) - max(low, band.low)
    return shares * max(overlap, 0.0) / (high - low)


def _valid_back(valid: _Bools, day: int, lag: int) -> int | None:
    """Position of the `lag`-th valid row before `day`, or None."""
    earlier = np.flatnonzero(valid[:day])
    return int(earlier[-lag]) if len(earlier) >= lag else None


def scan(
    rows: Rows,
    *,
    eligible: _Bools | pd.Series,
    known: _Bools | pd.Series,
    unproven: _Bools | pd.Series,
    relative_volume: _Floats | pd.Series | None = None,
) -> Scan:
    """Both directions' events for one stock, without classifying any outcome (mission V2, V3, phase one).

    Every mask is required and needs one True or False per row, with no missing value (a Series must
    carry `rows.dates` as its index):

    - `eligible[d]`: day d is a pattern-stops M1 qualified day (`daily_qualification` `base_eligible`);
    - `known[d]`: every decision input at d's close passed V1b;
    - `unproven[d]`: a corporate action whose factor has no evidence takes effect on row d;
    - `relative_volume[d]`: `VolumeLots / volume20_prior` of row d (secondary input; default NaN).

    `synthetic_masks(rows)` gives all-known, no-action masks for synthetic data only. The returned
    events hold no outcome column; `label_outcomes` adds them. The rows end at the study's last day:
    an outcome that would need a later row is unknown.
    """
    n = len(rows)
    masks = {
        "eligible": _bool_mask(eligible, rows),
        "known": _bool_mask(known, rows),
        "unproven": _bool_mask(unproven, rows),
    }
    rel = np.full(n, np.nan) if relative_volume is None else _aligned(relative_volume, rows).astype(np.float64)
    bands: dict[int, tuple[vbp.Band | None, vbp.Band | None]] = {}
    tally: Counter[str] = Counter()
    events: list[dict[str, Any]] = []
    for direction in DIRECTIONS:
        _scan_direction(rows, direction, masks, rel, bands, tally, events)
    frame = pd.DataFrame(events, columns=pd.Index(EVENT_COLUMNS))
    return Scan(frame.sort_values(["day", "direction", "question"], kind="stable").reset_index(drop=True), dict(tally))


def _aligned(values: NDArray[Any] | pd.Series, rows: Rows) -> NDArray[Any]:
    if values is None:
        raise ValueError("every mask is required")
    if isinstance(values, pd.Series) and not values.index.equals(rows.dates):
        raise ValueError("a mask must be on the rows' own calendar")
    array = np.asarray(values)
    if array.shape != (len(rows),):
        raise ValueError("every mask needs one value per row")
    return array


def _bool_mask(values: _Bools | pd.Series, rows: Rows) -> _Bools:
    """A mask of plain True/False values; a missing or non-boolean entry is refused, never read as False."""
    series = pd.Series(_aligned(values, rows))
    if series.isna().any():
        raise ValueError("a mask has a missing value; every row needs an explicit True or False")
    if not series.map(lambda value: isinstance(value, (bool, np.bool_))).all():
        raise ValueError("a mask must hold only True or False")
    return series.to_numpy(dtype=bool)


def synthetic_masks(rows: Rows) -> dict[str, _Bools]:
    """`eligible`, `known` and `unproven` for synthetic rows with no corporate action. Never for market data."""
    n = len(rows)
    return {"eligible": np.ones(n, dtype=bool), "known": np.ones(n, dtype=bool), "unproven": np.zeros(n, dtype=bool)}


def _scan_direction(
    rows: Rows,
    direction: int,
    masks: dict[str, _Bools],
    rel: _Floats,
    bands: dict[int, tuple[vbp.Band | None, vbp.Band | None]],
    tally: Counter[str],
    events: list[dict[str, Any]],
) -> None:
    n, valid = len(rows), rows.valid
    high, low, close = rows.bars.high, rows.bars.low, rows.bars.close
    side = 1 if direction == UP else 0
    tag = "up" if direction == UP else "down"

    def band_on(day: int) -> vbp.Band | None:
        if day not in bands:
            bands[day] = vbp.bands_at(rows.bars, day)
        return bands[day][side]

    track: _Track | None = None
    t = 1
    while t < n:
        if track is None:
            if not (valid[t] and valid[t - 1]):
                t += 1
                continue
            candidate = band_on(t - 1)
            if candidate is None:
                tally[f"{tag}:no_band_day"] += 1
                t += 1
                continue
            near, far, width = _edges(candidate, direction)
            extreme = high[t] if direction == UP else low[t]
            if _x(close[t - 1], near, width, direction) < 0 and _x(extreme, near, width, direction) >= 0:
                atr = rows.atr[t - 1]
                track = _Track(direction, candidate, t - 1, t - 1, float(atr), approached=False)
                tally[f"{tag}:frozen_direct"] += 1
                # fall through: day t is the touch day of the band just frozen
            elif np.isfinite(rows.atr[t]) and _x(close[t], near, width, direction) < 0 and direction * (near - close[t]) <= APPROACH_ATR * rows.atr[t]:
                track = _Track(direction, candidate, t - 1, t, float(rows.atr[t]), approached=True)
                tally[f"{tag}:frozen_approach"] += 1
                t += 1
                continue
            else:
                t += 1
                continue
        if t - track.frozen > EXPIRY:
            tally[f"{tag}:expired"] += 1
            track = None
            continue
        if not (valid[t] and valid[t - 1]):
            tally[f"{tag}:ended_on_invalid_row"] += 1
            track = None
            t += 1
            continue
        near, far, width = _edges(track.band, direction)
        x_close = _x(close[t], near, width, direction)
        extreme, opposite = (high[t], low[t]) if direction == UP else (low[t], high[t])
        gap = _x(opposite, near, width, direction) > 1
        touch = _x(close[t - 1], near, width, direction) < 0 and _x(extreme, near, width, direction) >= 0 and not gap
        prior = {"depth": track.depth, "dwell": float(track.dwell), "rel_volume": float(rel[t - 1])}
        touches_before = track.touches
        track.in_band_volume += _in_band_volume(high[t], low[t], rows.bars.shares[t], track.band)
        if touch:
            track.touches += 1
            if not track.first_touch_done:
                track.first_touch_done = True
                events.append(_touch_event(rows, track, t, masks, prior))
        if x_close > 1:
            events.append(_cross_event(rows, track, t, touches_before, masks, prior))
            tally[f"{tag}:crossed"] += 1
            track = None
            t += HORIZON + 1
            continue
        track.depth = max(track.depth, x_close)
        track.dwell += int(0 <= x_close <= 1)
        t += 1


def _common(rows: Rows, track: _Track, day: int, question: str, masks: dict[str, _Bools]) -> dict[str, Any]:
    direction = track.direction
    near, far, width = _edges(track.band, direction)
    atr = track.atr
    earlier = _valid_back(rows.valid, track.frozen, VELOCITY_LAG)
    close = rows.bars.close
    velocity = np.nan if earlier is None or not np.isfinite(atr) else direction * (close[track.frozen] - close[earlier]) / atr
    return {
        "direction": direction,
        "question": question,
        "day": day,
        "date": rows.dates[day],
        "selected_day": track.selected,
        "freeze_day": track.frozen,
        "approached": track.approached,
        "eligible": bool(masks["eligible"][track.frozen]),
        "band_low": track.band.low,
        "band_high": track.band.high,
        "band_volume": track.band.volume,
        "band_share": track.band.share,
        "frozen_atr": atr,
        "velocity": velocity,
        "width": width / atr if np.isfinite(atr) else np.nan,
        "share": track.band.share,
    }


def _unknown(rows: Rows, track: _Track, day: int, result_day: int, features: Sequence[float], masks: dict[str, _Bools]) -> str | None:
    """First reason, in a fixed order, that makes an event unknown (mission V1b, V2).

    Every day from the band's selection to the event day takes part in the event: in finding the
    first touch, or in a cumulative input (touches, in-band volume, depth, dwell). All must pass V1b.
    """
    if not (np.isfinite(track.atr) and track.atr > 0):
        return "frozen_atr_not_positive"
    if not all(np.isfinite(value) for value in features):
        return "input_row_invalid"
    if not masks["known"][track.selected : day + 1].all():
        return "decision_not_known"
    if masks["unproven"][track.frozen + 1 : result_day + 1].any():
        return "unproven_action_after_freeze"
    return None


def _touch_event(rows: Rows, track: _Track, day: int, masks: dict[str, _Bools], prior: dict[str, float]) -> dict[str, Any]:
    event = _common(rows, track, day, TOUCH, masks)
    near, _, _ = _edges(track.band, track.direction)
    distance = track.direction * (near - rows.bars.close[day - 1]) / track.atr if np.isfinite(track.atr) else np.nan
    event.update(
        complete_day=day,
        complete_date=rows.dates[day],
        gap_open=False,
        unknown_reason=_unknown(rows, track, day, day, (distance, event["velocity"]), masks),
        distance=distance,
        touches=0.0,
        **prior,
    )
    return event


def _cross_event(rows: Rows, track: _Track, day: int, touches_before: int, masks: dict[str, _Bools], prior: dict[str, float]) -> dict[str, Any]:
    """The crossing and whether its five observed sessions exist and are valid; their closes are not read."""
    event = _common(rows, track, day, CROSS, masks)
    direction, atr = track.direction, track.atr
    near, far, width = _edges(track.band, direction)
    overshoot = direction * (rows.bars.close[day] - far) / atr if np.isfinite(atr) else np.nan
    test_ratio = track.in_band_volume / track.band.volume
    end = day + HORIZON
    reason = _unknown(rows, track, day, min(end, len(rows) - 1), (overshoot, event["velocity"], test_ratio), masks)
    if reason is None and end >= len(rows):
        reason = "horizon_beyond_end"
    elif reason is None and not rows.valid[day + 1 : end + 1].all():
        reason = "outcome_row_invalid"
    event.update(
        complete_day=end,
        complete_date=rows.dates[end] if end < len(rows) else pd.NaT,
        gap_open=bool(_x(rows.open[day], near, width, direction) > 1),
        unknown_reason=reason,
        overshoot=overshoot,
        touches=float(touches_before),
        test_ratio=test_ratio,
        **prior,
    )
    return event


def _classify_touch(rows: Rows, event: pd.Series) -> tuple[str, bool]:
    """Question 1: rejected, pressed or crossed on the touch day's close, and a false break."""
    direction, day = int(event["direction"]), int(event["day"])
    band = vbp.Band(float(event["band_low"]), float(event["band_high"]), 0.0, 0.0)
    near, _, width = _edges(band, direction)
    x_close = _x(rows.bars.close[day], near, width, direction)
    x_extreme = _x(rows.bars.high[day] if direction == UP else rows.bars.low[day], near, width, direction)
    detail = "rejected" if x_close < 0 else "pressed" if x_close <= 1 else "crossed"
    return detail, detail == "rejected" and x_extreme > 1


def _classify_cross(rows: Rows, event: pd.Series) -> str:
    """Question 2: continuation, retreat or undecided over the five sessions after the crossing."""
    direction, day, atr = int(event["direction"]), int(event["day"]), float(event["frozen_atr"])
    band = vbp.Band(float(event["band_low"]), float(event["band_high"]), 0.0, 0.0)
    near, _, width = _edges(band, direction)
    close = rows.bars.close
    for k in range(day + 1, day + HORIZON + 1):
        if direction * (close[k] - close[day]) >= CONTINUATION_ATR * atr:
            return "continuation"
        if _x(close[k], near, width, direction) <= 1:
            return "retreat"
    return "undecided"


def label_outcomes(rows: Rows, events: pd.DataFrame) -> pd.DataFrame:
    """Phase two: add `outcome`, `detail` and `false_break` to the events `scan` found on these rows.

    An unknown event keeps a missing outcome and the detail `unknown`; no classifier runs for it.
    """
    labels: list[tuple[float, str, bool]] = []
    for _, event in events.iterrows():
        if isinstance(event["unknown_reason"], str):
            labels.append((np.nan, "unknown", False))
        elif event["question"] == TOUCH:
            kind, broke = _classify_touch(rows, event)
            labels.append((float(kind == "rejected"), kind, broke))
        else:
            kind = _classify_cross(rows, event)
            labels.append((float(kind == "continuation"), kind, False))
    outcome, detail, false_break = zip(*labels) if labels else ((), (), ())
    return events.assign(outcome=pd.Series(outcome, index=events.index, dtype=float), detail=list(detail), false_break=list(false_break))


V1B_REASONS = ("decision_not_known", "unproven_action_after_freeze")
V1B_STOP_SHARE = 0.10


def event_counts(events: pd.DataFrame) -> pd.DataFrame:
    """Phase-one counts per question and direction from `scan`'s unlabelled events (mission, work split).

    Labelled events (from `label_outcomes`) are refused, so the count never sits beside an outcome.

    `main` counts the main sample before outcomes (eligible freeze day; for crosses no gap open).
    `v1b_unknown` counts main events made unknown by V1b, and `stop` marks a comparison where they
    exceed `V1B_STOP_SHARE` of `main`, which halts the study before phase two.
    """
    if any(name in events for name in OUTCOME_COLUMNS):
        raise ValueError("phase-one counts take the unlabelled events from scan")
    view = events
    if "code" not in view:
        view = view.assign(code="")
    main = view["eligible"].astype(bool) & ~(view["question"].eq(CROSS) & view["gap_open"].astype(bool))
    view = view.assign(main=main, v1b_unknown=main & view["unknown_reason"].isin(V1B_REASONS), unknown=view["unknown_reason"].notna())
    groups = view.groupby(["question", "direction"], sort=True)
    counts = pd.DataFrame({
        "events": groups.size(),
        "stocks": groups["code"].nunique(),
        "eligible": groups["eligible"].sum(),
        "no_approach": groups["approached"].apply(lambda s: int((~s.astype(bool)).sum())),
        "gap_open": groups["gap_open"].sum(),
        "unknown": groups["unknown"].sum(),
        "main": groups["main"].sum(),
        "v1b_unknown": groups["v1b_unknown"].sum(),
    })
    counts["stop"] = counts["v1b_unknown"] > V1B_STOP_SHARE * counts["main"]
    return counts


def unknown_reasons(events: pd.DataFrame) -> pd.DataFrame:
    """Unknown events by reason, question and direction (phase-one report)."""
    unknown = events.loc[events["unknown_reason"].notna()]
    return unknown.groupby(["question", "direction", "unknown_reason"]).size().rename("events").reset_index()


# --- scoring (V4, V5) ---------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class Logistic:
    """Logistic regression on standardised inputs; `coef[0]` is the intercept."""

    mean: _Floats
    scale: _Floats
    coef: _Floats

    def predict(self, x: ArrayLike) -> _Floats:
        z = (np.asarray(x, dtype=np.float64) - self.mean) / self.scale
        return _sigmoid(self.coef[0] + z @ self.coef[1:])


def _sigmoid(v: _Floats) -> _Floats:
    out = np.empty_like(v)
    positive = v >= 0
    out[positive] = 1 / (1 + np.exp(-v[positive]))
    exp = np.exp(v[~positive])
    out[~positive] = exp / (1 + exp)
    return out


def fit_logistic(x: ArrayLike, y: ArrayLike, ridge: float = RIDGE, max_iter: int = 100, tol: float = 1e-10) -> Logistic:
    """Iteratively reweighted least squares with an L2 penalty `ridge` on every coefficient but the intercept.

    Inputs are standardised with the training mean and population standard deviation; a constant
    input keeps scale 1.
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    if x.ndim != 2 or len(x) != len(y) or not len(y):
        raise ValueError("x must be rows by inputs, with one outcome per row")
    if not (np.isfinite(x).all() and np.isin(y, (0.0, 1.0)).all()):
        raise ValueError("inputs must be finite and outcomes 0 or 1")
    mean = x.mean(axis=0)
    scale = x.std(axis=0)
    scale = np.where(scale > 0, scale, 1.0)
    design = np.column_stack([np.ones(len(y)), (x - mean) / scale])
    penalty = np.diag(np.r_[0.0, np.full(x.shape[1], ridge)])
    coef = np.zeros(design.shape[1])
    for _ in range(max_iter):
        p = _sigmoid(design @ coef)
        weight = p * (1 - p)
        hessian = design.T @ (design * weight[:, None]) + penalty
        step = np.linalg.solve(hessian, design.T @ (y - p) - penalty @ coef)
        coef = coef + step
        if np.abs(step).max() < tol:
            return Logistic(mean, scale, coef)
    raise RuntimeError("logistic fit did not converge")


def rolling_brier(
    events: pd.DataFrame,
    calendar: pd.DatetimeIndex,
    base: Sequence[str],
    extended: Sequence[str],
    years: Sequence[int] = range(FIRST_YEAR, LAST_YEAR + 1),
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Yearly rolling Brier scores of the baseline and extended inputs (mission V4).

    `events` hold one comparison's known events with `code`, `date`, `complete_date`, `outcome`
    and the input columns. A year Y trains on events complete on or before the session `GAP`
    sessions before Y's first session and scores the events dated in Y; it is skipped with fewer
    than `MIN_TRAIN` training events or `MIN_TRAIN_MINORITY` of the rarer outcome.
    Returns the scored events (with `year`, `p_base`, `p_extended`) and one row per year.
    """
    columns = [*base, *extended]
    usable = events.loc[events["outcome"].notna()].copy()
    if not np.isfinite(usable[columns].to_numpy(dtype=np.float64)).all():
        raise ValueError("a known event has a non-finite input")
    dates = usable["date"].to_numpy(dtype="datetime64[ns]")
    complete = usable["complete_date"].to_numpy(dtype="datetime64[ns]")
    sessions = calendar.to_numpy(dtype="datetime64[ns]")
    scored: list[pd.DataFrame] = []
    table: list[dict[str, Any]] = []
    for year in years:
        first = int(np.searchsorted(sessions, np.datetime64(f"{year}-01-01", "ns")))
        if first >= len(sessions) or sessions[first] >= np.datetime64(f"{year + 1}-01-01", "ns"):
            continue
        in_year = (dates >= np.datetime64(f"{year}-01-01", "ns")) & (dates < np.datetime64(f"{year + 1}-01-01", "ns"))
        train = usable.loc[complete <= sessions[first - GAP]] if first >= GAP else usable.iloc[:0]
        test = usable.loc[in_year]
        y_train = train["outcome"].to_numpy(dtype=np.float64)
        minority = int(min(y_train.sum(), len(y_train) - y_train.sum())) if len(y_train) else 0
        row: dict[str, Any] = {"year": year, "train": len(train), "train_minority": minority, "test": len(test), "scored": False}
        if len(train) >= MIN_TRAIN and minority >= MIN_TRAIN_MINORITY and len(test):
            out = test.assign(year=year)
            for name, inputs in (("p_base", base), ("p_extended", columns)):
                model = fit_logistic(train[list(inputs)].to_numpy(dtype=np.float64), y_train)
                out[name] = model.predict(test[list(inputs)].to_numpy(dtype=np.float64))
            y = out["outcome"].to_numpy(dtype=np.float64)
            row.update(scored=True, brier_base=float(np.mean((out["p_base"] - y) ** 2)), brier_extended=float(np.mean((out["p_extended"] - y) ** 2)))
            row["delta"] = row["brier_extended"] - row["brier_base"]
            scored.append(out)
        table.append(row)
    result = pd.concat(scored, ignore_index=True) if scored else usable.iloc[:0].assign(year=0, p_base=0.0, p_extended=0.0)
    return result, pd.DataFrame(table)


def two_way_bootstrap(scored: pd.DataFrame, rounds: int = ROUNDS, seed: int = SEED, level: float = LEVEL) -> tuple[float, float, int]:
    """Percentile interval of Δ = extended Brier − baseline Brier, resampling stocks and years.

    Each round draws stocks and years with replacement; an event weighs the product of how often
    its stock and its year were drawn. Predictions stay as scored (no refit). Returns the interval
    and the number of rounds that drew no event and were left out.
    """
    y = scored["outcome"].to_numpy(dtype=np.float64)
    diff = (scored["p_extended"].to_numpy(dtype=np.float64) - y) ** 2 - (scored["p_base"].to_numpy(dtype=np.float64) - y) ** 2
    stock_codes, stock = np.unique(scored["code"].astype(str).to_numpy(), return_inverse=True)
    year_values, year = np.unique(scored["year"].to_numpy(), return_inverse=True)
    rng = np.random.default_rng(seed)
    deltas = np.full(rounds, np.nan)
    for r in range(rounds):
        stock_count = np.bincount(rng.integers(0, len(stock_codes), len(stock_codes)), minlength=len(stock_codes))
        year_count = np.bincount(rng.integers(0, len(year_values), len(year_values)), minlength=len(year_values))
        weight = stock_count[stock] * year_count[year]
        if weight.sum() > 0:
            deltas[r] = float(weight @ diff / weight.sum())
    tail = (1 - level) / 2 * 100
    low, high = np.nanpercentile(deltas, [tail, 100 - tail])
    return float(low), float(high), int(np.isnan(deltas).sum())


@dataclass(frozen=True)
class Judgement:
    verdict: str
    events: int
    positives: int
    stocks: int
    years: int
    brier_base: float
    brier_extended: float
    delta: float
    relative: float
    interval: tuple[float, float]
    empty_rounds: int


VERDICTS = ("undeterminable", "improved", "no_difference", "worse")


def judge(scored: pd.DataFrame, rounds: int = ROUNDS, seed: int = SEED) -> Judgement:
    """One comparison's verdict from its scored events (mission V4 gate, V5 table)."""
    y = scored["outcome"].to_numpy(dtype=np.float64)
    events, positives = len(y), int(y.sum())
    stocks, years = int(scored["code"].nunique()), int(scored["year"].nunique())
    if not events:
        return Judgement("undeterminable", 0, 0, 0, 0, np.nan, np.nan, np.nan, np.nan, (np.nan, np.nan), 0)
    base = float(np.mean((scored["p_base"].to_numpy(dtype=np.float64) - y) ** 2))
    extended = float(np.mean((scored["p_extended"].to_numpy(dtype=np.float64) - y) ** 2))
    low, high, empty = two_way_bootstrap(scored, rounds, seed)
    gate = events >= MIN_EVENTS and min(positives, events - positives) >= MIN_EACH_OUTCOME and stocks >= MIN_STOCKS and years >= MIN_YEARS
    verdict = "undeterminable" if not gate else "improved" if high < 0 else "worse" if low > 0 else "no_difference"
    relative = (base - extended) / base if base > 0 else np.nan
    return Judgement(verdict, events, positives, stocks, years, base, extended, extended - base, relative, (low, high), empty)


def overall(verdicts: Sequence[str]) -> str:
    """`supported` (any item improved), `not_supported` (all judged, none improved) or `undetermined`."""
    if any(v not in VERDICTS for v in verdicts):
        raise ValueError(f"unknown verdict in {verdicts}")
    if "improved" in verdicts:
        return "supported"
    return "undetermined" if "undeterminable" in verdicts else "not_supported"


def comparison_events(events: pd.DataFrame, question: str, direction: int) -> pd.DataFrame:
    """The main-sample known events of one comparison: eligible, known, and for crosses no gap open."""
    chosen = events.loc[events["question"].eq(question) & events["direction"].eq(direction) & events["eligible"] & events["outcome"].notna()]
    if question == CROSS:
        chosen = chosen.loc[~chosen["gap_open"].astype(bool)]
    return chosen


def drop_one(events: pd.DataFrame, calendar: pd.DatetimeIndex, question: str, years: Sequence[int] = range(FIRST_YEAR, LAST_YEAR + 1)) -> pd.Series:
    """Increase in pooled extended Brier when one terrain input is left out (description only, V5)."""
    base, terrain = FEATURES[question]
    full, _ = rolling_brier(events, calendar, base, terrain, years)
    y = full["outcome"].to_numpy(dtype=np.float64)
    reference = float(np.mean((full["p_extended"].to_numpy(dtype=np.float64) - y) ** 2))
    result = {}
    for name in terrain:
        kept = [other for other in terrain if other != name]
        scored, _ = rolling_brier(events, calendar, base, kept, years)
        result[name] = float(np.mean((scored["p_extended"] - scored["outcome"]) ** 2)) - reference
    return pd.Series(result, name="brier_increase")


# --- decision-time checks (V1b) -----------------------------------------------------------------


@dataclass(frozen=True)
class AnnouncementVersion:
    """One version of the announcement behind a corporate action's factor.

    `public_on` is the first session whose close it was public by; `superseded_on` the first
    session it no longer stood (a correction), or None. `factor` is the factor computed from it.
    """

    public_on: pd.Timestamp
    factor: float
    superseded_on: pd.Timestamp | None = None


@dataclass(frozen=True)
class ActionEvidence:
    """A corporate action the fixed generation applies, with the announcement versions found for it."""

    ex_date: pd.Timestamp
    factor: float
    versions: tuple[AnnouncementVersion, ...] = ()


def capture_time(epoch_seconds: float) -> datetime:
    """Asia/Taipei wall-clock time (naive) of a POSIX timestamp, such as a snapshot file's modification time.

    The offset is the fixed UTC+08:00 of `live_producer.PRODUCER_TZ` (Taiwan keeps no daylight saving), so the
    answer depends neither on the host's time zone nor on an OS time-zone database.
    """
    return datetime.fromtimestamp(epoch_seconds, tz=PRODUCER_TZ).replace(tzinfo=None)


def public_session(captured: datetime, sessions: pd.DatetimeIndex) -> pd.Timestamp | None:
    """First session whose 13:30 Asia/Taipei close comes after `captured`; None past the calendar.

    `captured` is a naive Asia/Taipei wall-clock time (`capture_time`) or an aware time. A capture at or after
    13:30 on a session, or on any day that is not a session, counts from the next session.
    """
    if captured.tzinfo is not None:
        captured = captured.astimezone(PRODUCER_TZ).replace(tzinfo=None)
    after_close = captured.time() >= SESSION_CLOSE
    days = sessions.to_numpy(dtype="datetime64[ns]")
    position = int(np.searchsorted(days, np.datetime64(captured.date(), "ns"), side="right" if after_close else "left"))
    return cast(pd.Timestamp, sessions[position]) if position < len(sessions) else None


def _day(value: pd.Timestamp | np.datetime64) -> np.datetime64:
    return value.to_datetime64() if isinstance(value, pd.Timestamp) else value.astype("datetime64[ns]")


def action_known(action: ActionEvidence, decision: pd.Timestamp | np.datetime64, tol: float = REL_TOL) -> bool:
    """True when the version standing at `decision`'s close gives the generation's factor (relative error ≤ tol).

    Where and when the factor entered the producer (`source`, `factor_method`, `fetched_at`) is not
    evidence; only an announcement version is.
    """
    if not (np.isfinite(action.factor) and action.factor > 0):
        return False
    day = _day(decision)
    for version in action.versions:
        if not (np.isfinite(version.factor) and version.factor > 0):
            continue
        standing = _day(version.public_on) <= day and (version.superseded_on is None or _day(version.superseded_on) > day)
        if standing and abs(version.factor / action.factor - 1) <= tol:
            return True
    return False


def unknown_actions(actions: Sequence[ActionEvidence], first_row: pd.Timestamp | np.datetime64, decision: pd.Timestamp | np.datetime64) -> list[ActionEvidence]:
    """Actions with an ex-date from the decision's first used row to the decision day not known at its close."""
    return [a for a in actions if _day(first_row) <= _day(a.ex_date) <= _day(decision) and not action_known(a, decision)]


def unproven_mask(dates: pd.DatetimeIndex, actions: Sequence[ActionEvidence]) -> _Bools:
    """Rows on which an action takes effect whose factor was not known at that row's own close."""
    mask = np.zeros(len(dates), dtype=bool)
    sessions = dates.to_numpy(dtype="datetime64[ns]")
    for action in actions:
        position = int(np.searchsorted(sessions, _day(action.ex_date)))
        if position < len(sessions) and not action_known(action, sessions[position]):
            mask[position] = True
    return mask


def decision_span(rows: Rows, day: int) -> int | None:
    """First row a decision at `day`'s close uses: the band window or the ATR's last reset, whichever is earlier.

    The ATR resets on a row whose prices are invalid (`price_valid`). None when `day` itself is invalid.
    """
    if not rows.valid[day]:
        return None
    breaks = np.flatnonzero(~rows.price_valid[:day])
    run_start = int(breaks[-1]) + 1 if len(breaks) else 0
    return max(0, min(day - vbp.WINDOW, run_start))


def _one_scale(reference: _Floats, rebuilt: _Floats, tol: float) -> bool:
    """reference = k × rebuilt for one k > 0 within relative `tol`; zeros must match zeros."""
    if reference.shape != rebuilt.shape:
        return False
    zero = (reference == 0) | (rebuilt == 0)
    if (zero & (reference != rebuilt)).any():
        return False
    ref, reb = reference[~zero], rebuilt[~zero]
    if not len(ref):
        return True
    if (ref <= 0).any() or (reb <= 0).any():
        return False
    k = ref[0] / reb[0]
    return bool(np.all(np.abs(ref - k * reb) <= tol * np.abs(ref)))


def equivalence_reasons(comparison: Rows, rebuilt: Rows, day: int, tol: float = REL_TOL) -> tuple[str, ...]:
    """Why the rows a decision at `day` used differ from a rebuild known at that day; empty when they match.

    Over the rows from `decision_span` to `day`: the same rows valid, prices and ATR one positive
    scale, volume one positive scale, and the same rows with a usable ATR.
    """
    if day >= len(rebuilt):
        return ("rebuild_too_short",)
    start = decision_span(comparison, day)
    if start is None:
        return ("day_invalid",)
    span = slice(start, day + 1)
    reasons = []
    valid = comparison.valid[span]
    if not (np.array_equal(valid, rebuilt.valid[span]) and np.array_equal(comparison.price_valid[span], rebuilt.price_valid[span])):
        reasons.append("quality_differs")
    both = valid & rebuilt.valid[span]
    atr_known, atr_rebuilt = np.isfinite(comparison.atr[span]), np.isfinite(rebuilt.atr[span])
    if not np.array_equal(atr_known, atr_rebuilt):
        reasons.append("atr_validity_differs")
    atr_both = atr_known & atr_rebuilt

    def stack(rows: Rows) -> _Floats:
        prices = [rows.open[span][both], rows.bars.high[span][both], rows.bars.low[span][both], rows.bars.close[span][both]]
        return np.concatenate([*prices, rows.atr[span][atr_both]])

    if not _one_scale(stack(comparison), stack(rebuilt), tol):
        reasons.append("price_scale_differs")
    if not _one_scale(comparison.bars.shares[span][both], rebuilt.bars.shares[span][both], tol):
        reasons.append("volume_scale_differs")
    return tuple(reasons)


def daily_equivalence(comparison: Rows, segments: Sequence[tuple[pd.Timestamp | np.datetime64, Rows]], tol: float = REL_TOL) -> list[tuple[str, ...]]:
    """`equivalence_reasons` for every valid row, each against the rebuild of the segment holding it.

    `segments` are (last session of a segment between ex-dates, rows read at that as-of), in
    date order; a row past the last segment is reported `no_rebuild`.
    """
    ends = np.array([_day(end) for end, _ in segments], dtype="datetime64[ns]")
    result: list[tuple[str, ...]] = []
    for day, date in enumerate(comparison.dates.to_numpy(dtype="datetime64[ns]")):
        if not comparison.valid[day]:
            result.append(())
            continue
        index = int(np.searchsorted(ends, date))
        result.append(("no_rebuild",) if index >= len(segments) else equivalence_reasons(comparison, segments[index][1], day, tol))
    return result
