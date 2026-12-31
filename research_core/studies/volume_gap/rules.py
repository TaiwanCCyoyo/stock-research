"""Which days count, from prices up to that day (`volume-gap-target.v1`, V1 to V4 of the registration).

A day counts when its close is the first below the lower edge of a heavy volume zone and the very next heavy zone still lies
further down. The zones come from the 750 sessions before the day: each day's shares are spread over its low-high range on
40 equal bands (`volume_by_price_v1.build_profile`), bands above 1.2 times the average that touch form a zone, one weaker
band inside is allowed, and a zone holds at least 15% of all shares.

The only thing read after a day is whether the next 250 sessions can be followed at all (`path`): usable closes, no change
of price level, still listed. No price after the day is compared with anything.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, NamedTuple, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.kit import market
from research_core.volume_by_price_v1 import Profile, build_profile

DEFINITION_ID = "volume-gap-target.v1"
WINDOW, BANDS = 750, 40
DENSE, ZONE_SHARE = 1.2, 0.15
COOLDOWN = 120  # sessions between two breakdowns of one stock
NEAREST = 2.0  # the next zone is at least this many usual daily moves away
MOVE_DAYS, GAIN_DAYS = 20, 250
HORIZON = 250  # sessions a later comparison follows
PAUSE = 20  # so many sessions in a row without a quote are taken for a halt (unproven); more cannot be told from lost data
TOL = 1e-9  # floating-point slack, not an economic margin

LOWEST, INSIDE, NEAR, UNKNOWN, USABLE = "lowest_zone", "already_in_or_through_the_next", "too_near", "unknown_input", "usable"
STATES = (LOWEST, INSIDE, NEAR, UNKNOWN, USABLE)
WHOLE, PAUSED, LEVEL, LOST, BAD = "whole", "paused", "price_level", "no_quote", "unusable_quote"
BROKEN = (LEVEL, LOST, BAD)  # when several start on one day, the first of these is named
PATHS = (WHOLE, PAUSED, *BROKEN)
FOLLOWED = (WHOLE, PAUSED)

Floats = NDArray[np.float64]
Bools = NDArray[np.bool_]


class Zone(NamedTuple):
    """Bands `first` to `stop - 1` of a profile."""

    first: int
    stop: int


@dataclass(frozen=True, eq=False)
class Stock:
    """One stock on the calendar; prices are NaN on a day without a usable price, shares also where their number is unknown.

    `lost`: days in a run without any quote that is longer than `PAUSE` or never ends. `bad_price`: quoted, but the price cannot
    be used. `bad_shares`: the price can be used, the number of shares cannot. `first_quote`: -1 when there is none.
    """

    high: Floats
    low: Floats
    close: Floats
    shares: Floats
    valid: Bools  # of the price
    jumps: Bools
    lost: Bools
    bad_price: Bools
    bad_shares: Bools
    eligible: Bools
    first_quote: int


def stock(reference: pd.DataFrame, share_factor: pd.Series) -> Stock:
    """`reference`: `kit.market.read_stock`; `share_factor`: `restatement_factor` of the same rows as `permanent_adjusted`.

    Shares are lots over that factor, as in `volume-by-price.v1`: a split changes them, a cash dividend does not.
    """
    if not reference.index.equals(share_factor.index):
        raise ValueError("share_factor must have the rows of reference")
    prices = market.prices(reference)
    lots, factor = (np.asarray(pd.to_numeric(column), dtype=np.float64) for column in (reference["VolumeLots"], share_factor))
    with np.errstate(invalid="ignore"):
        counted = np.isfinite(lots) & (lots >= 0) & np.isfinite(factor) & (factor > 0)
        shares = np.where(prices.valid & counted, lots / np.where(factor > 0, factor, np.nan), np.nan)
        quoted = np.asarray(reference["RawClose"], dtype=np.float64) > 0
    first = int(np.argmax(quoted)) if quoted.any() else -1
    return Stock(
        prices.high, prices.low, prices.close, shares, prices.valid, prices.jumps,
        _lost(quoted, max(first, 0)), quoted & ~prices.valid, prices.valid & ~counted, market.eligible(reference), first,
    )  # fmt: skip


def _lost(quoted: Bools, first: int) -> Bools:
    """Runs of days without a quote, from the first quote on, that are too long for a halt or never end."""
    out = np.zeros(len(quoted), dtype=np.bool_)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], (~quoted[first:]).astype(np.int8), [0]]))) + first
    for start, stop in zip(edges[::2], edges[1::2], strict=True):
        out[start:stop] = stop - start > PAUSE or stop == len(quoted)
    return out


# --- zones ----------------------------------------------------------------------------------------------------------------------


def zones(volume: Floats) -> list[Zone]:
    """Heavy zones from the lowest up."""
    dense = volume >= DENSE * volume.mean() * (1 - TOL)
    inside = dense.copy()
    inside[1:-1] |= dense[:-2] & dense[2:]
    edges = np.flatnonzero(np.diff(np.concatenate([[0], inside.astype(np.int8), [0]])))
    runs = [Zone(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2], strict=True)]
    return [run for run in runs if volume[run.first : run.stop].sum() >= ZONE_SHARE * volume.sum() * (1 - TOL)]


def lost_today(found: list[Zone], edges: Floats, before: float, today: float) -> int | None:
    """Position in `found` of the lowest zone whose lower edge yesterday's close held and today's lost; None when no zone was lost."""
    for position, zone in enumerate(found):
        if _below(today, float(edges[zone.first])) and not _below(before, float(edges[zone.first])):
            return position
    return None


def next_zone(found: list[Zone], edges: Floats, lost: int, today: float) -> tuple[str, Zone | None]:
    """The zone right under the lost one while today's close is still above it.

    A zone further down is never taken instead: the stretch down to it would hold the zone in between.
    """
    if lost == 0:
        return LOWEST, None
    lower = found[lost - 1]
    return (USABLE, lower) if today > float(edges[lower.stop]) * (1 + TOL) else (INSIDE, None)


def fill(volume: Floats, lower: Zone, upper: Zone) -> float:
    """Average shares of the bands between the two zones over the average of all bands: 0 is empty, 1 is ordinary."""
    return float(volume[lower.stop : upper.first].mean() / volume.mean())


def _below(price: float, edge: float) -> bool:
    return price < edge * (1 - TOL)


def profile_before(one: Stock, day: int) -> Profile | None:
    """Shares by price of the `WINDOW` sessions before `day`; a day without a quote adds nothing."""
    rows = slice(day - WINDOW, day)
    use = one.valid[rows]
    return build_profile(one.high[rows][use], one.low[rows][use], one.shares[rows][use], BANDS)


# --- one stock --------------------------------------------------------------------------------------------------------------------

EVENT_COLUMNS: dict[str, Any] = {
    "code": object, "t0": np.int64, "state": object, "close0": np.float64,
    "upper_low": np.float64, "upper_high": np.float64, "lower_low": np.float64, "lower_high": np.float64,
    "fill": np.float64, "distance": np.float64, "gain": np.float64, "path": object, "path_day": np.int64, "days_without_quote": np.int64,
}  # fmt: skip


class Scan(NamedTuple):
    """`events`: every breakdown after the cooldown. `days`: how many days were looked at, and why some could not be judged."""

    events: pd.DataFrame
    days: dict[str, int]


def scan(code: str, one: Stock, first: int, last: int) -> Scan:
    """Every breakdown of `first`..`last`, both included.

    A day is looked at when the stock is eligible, was quoted 750 sessions earlier, closed lower than the day before and is
    not within 120 sessions of its last breakdown. If the 750 sessions hold a change of price level, a long stretch without
    quotes or a quote whose price or shares cannot be used, it is unknown whether the day is a breakdown: such days are
    counted, never taken for "no". So is an eligible day when its close or the one before cannot be used.
    """
    level_before, lost_before, bad_before = (np.concatenate([[0], np.cumsum(marks)]) for marks in (one.jumps, one.lost, one.bad_price | one.bad_shares))
    start = max(first, WINDOW, one.first_quote + WINDOW) if one.first_quote >= 0 else last + 1
    bottoms, tops = _extremes(one)
    days = {"looked_at": 0, **dict.fromkeys(BROKEN, 0)}
    rows: list[dict[str, Any]] = []
    previous = -COOLDOWN
    for day in range(start, last + 1):
        if day - previous < COOLDOWN or not one.eligible[day] or one.close[day] >= one.close[day - 1]:  # an unknown close goes on
            continue
        days["looked_at"] += 1
        if level_before[day + 1] > level_before[day - WINDOW + 1]:
            days[LEVEL] += 1
            continue
        if lost_before[day] > lost_before[day - WINDOW]:
            days[LOST] += 1
            continue
        if bad_before[day] > bad_before[day - WINDOW] or not one.valid[day]:
            days[BAD] += 1
            continue
        before, today = float(one.close[day - 1]), float(one.close[day])
        if not _an_edge_between(bottoms[day], tops[day], before, today):
            continue
        profile = profile_before(one, day)
        if profile is None:  # flat or without a single share: no zone to lose
            continue
        found = zones(profile.volume)
        lost = lost_today(found, profile.edges, before, today)
        if lost is None:
            continue
        previous = day
        rows.append({"code": code, "t0": day, **_event(one, day, profile, found, lost)})
    return Scan(pd.DataFrame(rows, columns=pd.Index(EVENT_COLUMNS)).astype(EVENT_COLUMNS), days)


def _extremes(one: Stock) -> tuple[Floats, Floats]:
    """Lowest low and highest high of the `WINDOW` sessions before each day."""
    lows, highs = (pd.Series(values).rolling(WINDOW, min_periods=1) for values in (one.low, one.high))
    return _yesterday(lows.min()), _yesterday(highs.max())


def _yesterday(values: Any) -> Floats:
    return np.concatenate([[np.nan], np.asarray(values, dtype=np.float64)[:-1]])


def _an_edge_between(bottom: float, top: float, before: float, today: float) -> bool:
    """A band edge lies between the two closes (with room for rounding): without one no zone can be lost, so no profile is needed."""
    if not top > bottom:
        return False
    width = (top - bottom) / BANDS
    lowest, highest = math.ceil((today - bottom) / width - 1e-5), math.floor((before - bottom) / width + 1e-5)
    return max(lowest, 0) <= min(highest, BANDS - 1)


def _event(one: Stock, day: int, profile: Profile, found: list[Zone], lost: int) -> dict[str, Any]:
    edges, today, upper = profile.edges, float(one.close[day]), found[lost]
    state, lower = next_zone(found, edges, lost, today)
    path, path_day = path_after(one, day)
    row = {
        "state": state, "close0": today, "upper_low": edges[upper.first], "upper_high": edges[upper.stop],
        "lower_low": math.nan, "lower_high": math.nan, "fill": math.nan, "distance": math.nan, "gain": math.nan,
        "path": path, "path_day": path_day, "days_without_quote": int((~one.valid[day - WINDOW : day]).sum()),
    }  # fmt: skip
    if lower is None:
        return row
    row |= {"lower_low": edges[lower.first], "lower_high": edges[lower.stop], "fill": fill(profile.volume, lower, upper)}
    move = float(np.diff(np.log(one.close[day - MOVE_DAYS : day + 1])).std())
    row["gain"] = today / float(one.close[day - GAIN_DAYS]) - 1
    if not (math.isfinite(move) and move > 0):
        return row | {"state": UNKNOWN}
    row["distance"] = (1 - float(edges[lower.stop]) / today) / move
    if row["distance"] < NEAREST * (1 - TOL):
        return row | {"state": NEAR}
    return row if math.isfinite(row["gain"]) else row | {"state": UNKNOWN}


def path_after(one: Stock, day: int) -> tuple[str, int]:
    """Whether the `HORIZON` sessions after `day` can be followed, and the session on which that ends (0 when it does not).

    `paused`: some days had no quote, at most `PAUSE` in a row, and a quote came back. Only this is said of the time after `day`.
    """
    rows = slice(day + 1, day + 1 + HORIZON)
    if len(one.valid[rows]) < HORIZON:
        raise ValueError("the sessions to follow must end by the cutoff")
    ends = {name: int(np.argmax(marks)) + 1 for name, marks in zip(BROKEN, (one.jumps[rows], one.lost[rows], one.bad_price[rows]), strict=True) if marks.any()}
    if ends:
        name = min(ends, key=lambda key: ends[key])
        return name, ends[name]
    return (WHOLE if one.valid[rows].all() else PAUSED), 0


def known_before(events: pd.DataFrame) -> pd.DataFrame:
    """The columns that a price after `t0` may not change."""
    return cast(pd.DataFrame, events.drop(columns=["path", "path_day"]))
