"""Volume by price from daily bars (`volume-by-price.v1`).

How much was traded at each price level over the previous 120 sessions, used to place support
and resistance: the heaviest band below the close is support, the heaviest one above it is
resistance. It takes no part in any pattern's own definition. Rules follow
`tasks/20261105-pattern-stops-high-multiples/cards/volume-by-price.md`.

Differences from `volume_profile120` in `daily-conditions.v1` (PR17's SR_c, left unchanged):

- a day's volume is spread evenly over its Low-High range instead of sitting on its close;
- volume is share-count adjusted, so a split, stock dividend or capital reduction inside the
  window does not inflate the later days;
- the band edges are returned, so support and resistance lines can be drawn at them.

Prices and share counts use different factors. Prices come from `reference_factor_adjusted`;
shares are `lots / restatement_factor` of `permanent_adjusted`, because a cash dividend lowers
the price without changing the number of shares. The producer stores no share ratio, so on a day
that is ex-right and ex-dividend at once that factor still holds the cash part.

Pure functions over one stock. The window of day t is rows t-120..t-1, so every value is known
at that day's close. No reader, no event selection and no future return lives here.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.typing import NDArray

DEFINITION_ID = "volume-by-price.v1"
WINDOW = 120
BANDS = 20
EPS = 1e-9
COLUMNS = ("High", "Low", "Close", "VolumeLots", "Quality")

_Floats = NDArray[np.float64]


@dataclass(frozen=True, eq=False)
class Profile:
    """`volume[i]` was traded between `edges[i]` and `edges[i + 1]`."""

    edges: _Floats
    volume: _Floats

    def _heaviest(self, allowed: NDArray[np.bool_]) -> tuple[float, float] | None:
        volume = np.where(allowed, self.volume, 0.0)
        if volume.max() <= 0:
            return None
        band = int(np.flatnonzero(volume >= volume.max() * (1 - EPS))[0])  # ties: the lower band
        return float(self.edges[band]), float(self.edges[band + 1])

    def heaviest(self) -> tuple[float, float]:
        """Low and high edge of the heaviest band."""
        band = self._heaviest(np.ones(len(self.volume), dtype=bool))
        if band is None:
            raise ValueError("a profile needs traded volume")
        return band

    def support(self, price: float) -> float | None:
        """Low edge of the heaviest band lying wholly at or below `price`; None when there is none."""
        band = self._heaviest(self.edges[1:] <= price * (1 + EPS))
        return None if band is None else band[0]

    def resistance(self, price: float) -> float | None:
        """High edge of the heaviest band lying wholly at or above `price`; None when there is none."""
        band = self._heaviest(self.edges[:-1] >= price * (1 - EPS))
        return None if band is None else band[1]


def build_profile(high: _Floats, low: _Floats, shares: _Floats, bands: int = BANDS) -> Profile | None:
    """Split one window's Low-High range into equal bands. None when it is flat, untraded or incomplete."""
    if not (np.isfinite(high).all() and np.isfinite(low).all() and np.isfinite(shares).all()):
        return None
    if not len(high) or (shares < 0).any() or (high < low).any() or shares.sum() <= 0:
        return None
    bottom, top = float(low.min()), float(high.max())
    if top <= bottom:
        return None
    edges = np.linspace(bottom, top, bands + 1)
    overlap = np.clip(np.minimum(high[:, None], edges[1:]) - np.maximum(low[:, None], edges[:-1]), 0.0, None)
    one_price = high <= low
    share = overlap / np.where(one_price, 1.0, high - low)[:, None]
    if one_price.any():
        rows = np.flatnonzero(one_price)
        share[rows] = 0.0
        share[rows, np.clip(np.searchsorted(edges, low[rows], side="right") - 1, 0, bands - 1)] = 1.0
    return Profile(edges, shares @ share)


@dataclass(frozen=True, eq=False)
class StockBars:
    """One stock's aligned rows; every value of an invalid row is NaN."""

    high: _Floats
    low: _Floats
    close: _Floats
    shares: _Floats

    @classmethod
    def from_prepared(cls, prepared: pd.DataFrame, share_factor: pd.Series) -> StockBars:
        """`prepared` is one stock of `reference_factor_adjusted`, rows neither dropped nor filled.

        `share_factor` is `restatement_factor` of the same rows read as `permanent_adjusted`.
        """
        missing = [name for name in COLUMNS if name not in prepared]
        if missing:
            raise ValueError(f"missing columns: {missing}")
        if not prepared.index.equals(share_factor.index):
            raise ValueError("share_factor must have the same rows as prepared")
        high, low, close, lots = (prepared[name].to_numpy(dtype=np.float64, na_value=np.nan) for name in COLUMNS[:4])
        factor = share_factor.to_numpy(dtype=np.float64, na_value=np.nan)
        with np.errstate(invalid="ignore"):
            valid = prepared["Quality"].eq(True).fillna(False).to_numpy(dtype=bool)
            for values in (high, low, close, factor):
                valid &= np.isfinite(values) & (values > 0)
            valid &= np.isfinite(lots) & (lots >= 0) & (high >= low)
        shares = np.full(len(close), np.nan)
        shares[valid] = lots[valid] / factor[valid]
        return cls(high=np.where(valid, high, np.nan), low=np.where(valid, low, np.nan), close=np.where(valid, close, np.nan), shares=shares)

    def profile(self, day: int) -> Profile | None:
        """Profile of the 120 rows before `day`; None when one of them is missing or there are too few."""
        if not 0 <= day < len(self.close):
            raise IndexError(day)
        if day < WINDOW:
            return None
        window = slice(day - WINDOW, day)
        return build_profile(self.high[window], self.low[window], self.shares[window])


def daily_zones(prepared: pd.DataFrame, share_factor: pd.Series) -> pd.DataFrame:
    """Per row: the heaviest band, and `above_zone` (1 close above it, 0 not, -1 unknown)."""
    bars = StockBars.from_prepared(prepared, share_factor)
    n = len(bars.close)
    bottom, top = np.full(n, np.nan), np.full(n, np.nan)
    above = np.full(n, -1, dtype=np.int8)
    for day in range(WINDOW, n):
        profile = bars.profile(day)
        if profile is None:
            continue
        bottom[day], top[day] = profile.heaviest()
        if np.isfinite(bars.close[day]):
            above[day] = int(bars.close[day] > top[day] * (1 + EPS))
    return pd.DataFrame({"zone_low": bottom, "zone_high": top, "above_zone": above}, index=prepared.index)


def lines_at(bars: StockBars, t0: int) -> tuple[float | None, float | None]:
    """Support (S14) and resistance (T6) lines, fixed at the t0 close. None means `no_reference`."""
    profile = bars.profile(t0)
    if profile is None or not np.isfinite(bars.close[t0]):
        return None, None
    anchor = float(bars.close[t0])
    return profile.support(anchor), profile.resistance(anchor)
