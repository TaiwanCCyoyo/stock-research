"""Detector input frame: shared technical-daily values plus the EMA120 the shared table lacks.

`technical-daily.v1` stops at EMA60 (`derived_features.EMA_PERIODS`), so EMA120 is computed
here, not added to the shared definition. Seed = the first valid close of a segment, then
`alpha*Close + (1-alpha)*previous`, alpha = 2/121; every invalid row restarts the segment and
the value is used only after 240 further sessions (card SQ-L 4.4). Every value is known at
that day's close.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core import technical_daily_v1

EMA120_PERIOD = 120
EMA120_WARMUP = 240
INDICATORS = ("ATR14", "SMA5", "SMA10", "SMA20", "SMA60", "SMA120", "SMA240", "EMA20", "EMA60")


def ema_restart(close: NDArray[np.float64], valid: NDArray[np.bool_], period: int, warmup: int) -> NDArray[np.float64]:
    """EMA seeded at the first valid close of each segment; NaN until `warmup` sessions after it."""
    result = np.full(len(close), np.nan)
    alpha = 2.0 / (period + 1)
    segment_start, previous = -1, np.nan
    for i in range(len(close)):
        if not valid[i]:
            segment_start = -1
            continue
        if segment_start < 0:
            segment_start, previous = i, float(close[i])
        else:
            previous = alpha * float(close[i]) + (1 - alpha) * previous
        if i - segment_start >= warmup:
            result[i] = previous
    return result


def detector_frame(code: str, prepared: pd.DataFrame) -> pd.DataFrame:
    """Open/High/Low/Close/Volume plus indicators on the padded calendar of `prepared`.

    `prepared` has a DatetimeIndex, OHLC, `Quality` and `VolumeLots`. Rows are neither dropped
    nor filled; an invalid row is NaN in every price column so `Bars` marks it missing.
    """
    daily, _ = technical_daily_v1.compute_technical(code, prepared)
    daily = daily.set_index("Date")
    frame = pd.DataFrame(index=prepared.index)
    quality = prepared["Quality"].eq(True).fillna(False).to_numpy(dtype=bool)
    for name in ("Open", "High", "Low", "Close"):
        frame[name] = prepared[name].where(quality)
    frame["Volume"] = prepared["VolumeLots"].where(quality)
    for name in INDICATORS:
        frame[name] = daily[name].reindex(prepared.index)
    valid = quality & np.isfinite(frame[["Open", "High", "Low", "Close"]].to_numpy(dtype=np.float64)).all(axis=1)
    frame["EMA120"] = ema_restart(frame["Close"].to_numpy(dtype=np.float64), valid, EMA120_PERIOD, EMA120_WARMUP)
    return frame
