"""The fixed market of the price studies: calendar, stocks, usable days and who may be bought on a day.

The calendar, the stocks and the rules are those the earlier studies used, so new and old results stay comparable;
`scripts/tests/test_kit_market.py` holds them equal to `momentum_only_v1` and `ma_bull_terrain_counts_v1`.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.maintained_adjusted_daily import read_adjusted_daily
from research_core.run_receipt import REPO_ROOT

CUTOFF = "2026-10-12"  # prices after this day are kept unseen for confirmation
FUND = "0050"
ADJUSTED = "reference_factor_adjusted"
OHLC = ("Open", "High", "Low", "Close")
REL_TOL = 1e-9  # floating-point slack, not an economic margin
JUMP = 0.40  # an unexplained change of this size between two closes is a change of price level, not a return
JUMP_REASONS = frozenset(("unexplained_adjusted_jump", "unexplained_jump"))
_CALENDAR = REPO_ROOT / "tasks/20261013-pattern-scan/params/input-pins-v1.json.gz"
_UNIVERSE = REPO_ROOT / "tasks/20261021-momentum-only-doubling/pr17-universe-v1.json"

Floats = NDArray[np.float64]
Bools = NDArray[np.bool_]


@lru_cache(maxsize=1)
def calendar() -> pd.DatetimeIndex:
    """The 4,110 approved sessions, 2010-01-04 to the cutoff."""
    pins = json.loads(gzip.decompress(_CALENDAR.read_bytes()))
    days = pd.DatetimeIndex(pd.to_datetime(pins["price_observation"]["calendar"]["dates"]))
    if len(days) != 4110 or str(days[0])[:10] != "2010-01-04" or str(days[-1])[:10] != CUTOFF:
        raise ValueError("the approved calendar changed")
    return days


@lru_cache(maxsize=1)
def codes() -> tuple[str, ...]:
    """The 1,942 stocks of the fixed universe."""
    return tuple(str(code) for code in json.loads(_UNIVERSE.read_text(encoding="utf-8"))["codes"])


def years(days: pd.DatetimeIndex) -> NDArray[np.int64]:
    return np.asarray(pd.Series(days).dt.year, dtype=np.int64)


def read_stock(code: str, generation: str, days: pd.DatetimeIndex) -> tuple[pd.DataFrame, dict[str, Any]]:
    """One stock's adjusted prices up to the cutoff, one row per session of `days`, and the record of the read."""
    rows, record = read_adjusted_daily(ADJUSTED, codes=[code], generation=generation, as_of=CUTOFF, calendar=days)
    return rows.drop(columns="Code").set_index("Date").reindex(days), record


def eligible(reference: pd.DataFrame) -> Bools:
    """Days a stock may enter a study: 60 usable days in a row, volume today, and 1 million TWD a day over the 20 before."""
    volume, raw = (pd.Series(_floats(reference, name), index=reference.index) for name in ("VolumeLots", "RawClose"))
    whole = cast(pd.Series, reference["Quality"].eq(True).rolling(60, min_periods=60).sum()).eq(60)
    turnover = (raw * volume).where(np.isfinite(raw) & raw.gt(0) & np.isfinite(volume) & volume.ge(0))
    before = cast(pd.Series, turnover.rolling(20, min_periods=20).mean()).shift(1)
    return np.asarray(whole & volume.gt(0) & np.isfinite(volume) & before.ge(1000), dtype=np.bool_)


@dataclass(frozen=True, eq=False)
class Prices:
    """One stock on the calendar. Prices are NaN on every day that is not `valid`, so no rule can read a bad row.

    `tradable`: valid with a range; on a one-price day (often a locked limit) nothing is taken to trade.
    `jumps`: days whose price level cannot be compared with the valid close before them.
    """

    open: Floats
    high: Floats
    low: Floats
    close: Floats
    valid: Bools
    tradable: Bools
    jumps: Bools


def prices(reference: pd.DataFrame) -> Prices:
    """The usable prices of one stock as `read_stock` gives them."""
    opened, high, low, close = (_floats(reference, name) for name in OHLC)
    with np.errstate(invalid="ignore"):
        usable = np.isfinite(opened) & np.isfinite(high) & np.isfinite(low) & np.isfinite(close) & (low > 0) & (opened > 0) & (close > 0)
        slack = REL_TOL * np.where(np.isfinite(high), np.abs(high), 0.0)
        usable &= (low <= opened + slack) & (opened <= high + slack) & (low <= close + slack) & (close <= high + slack) & (low <= high)
    valid = usable & reference["Quality"].eq(True).fillna(False).to_numpy(dtype=bool)
    opened, high, low, close = (np.where(valid, values, np.nan) for values in (opened, high, low, close))
    jumps = level_changes(close) | np.fromiter((_unexplained(reason) for reason in reference["quality_reason"]), dtype=np.bool_, count=len(reference))
    with np.errstate(invalid="ignore"):
        return Prices(opened, high, low, close, valid, valid & (high > low), jumps)


def level_changes(close: Floats) -> Bools:
    """Closes too far from the valid close before them, over any gap: a gap may hide the change."""
    before = pd.Series(close).ffill().shift(1).to_numpy(dtype=np.float64)
    return np.asarray(np.abs(np.nan_to_num(close / before - 1)) >= JUMP)


def _unexplained(reason: object) -> bool:
    return isinstance(reason, str) and bool({token.strip() for token in reason.split("|")} & JUMP_REASONS)


def _floats(frame: pd.DataFrame, name: str) -> Floats:
    return np.asarray(frame[name].to_numpy(dtype=np.float64, na_value=np.nan))
