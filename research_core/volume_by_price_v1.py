"""Volume by price from daily bars, and the bands it selects (`volume-by-price.v1`).

How much was traded at each price level over the previous 120 sessions, and which band lies
below and which above a given price: the heaviest band wholly below it and the heaviest band
wholly above it. Rules follow `tasks/20261218-volume-terrain/cards/volume-by-price.md`. This module
only computes the profile and selects the bands; it registers no entry, stop or confirmation rule
and takes no part in any pattern's own definition.

Differences from `volume_profile120` in `daily-conditions.v1` (PR17's SR_c, left unchanged):

- a day's volume is spread evenly over its Low-High range instead of sitting on its close;
- volume is share-count adjusted, so a split, stock dividend or capital reduction inside the
  window does not inflate the later days;
- the band edges are returned, so a band can be drawn as a zone and its edges as lines.

Prices and volume use different factors. Prices come from `reference_factor_adjusted`; volume is
`VolumeLots / restatement_factor` of `permanent_adjusted`, because a cash dividend lowers the price
without changing the number of shares. The result is adjusted lots in the input's own unit, not a
share count, and every volume here (`Profile.volume`, `Band.volume`, `StockBars.shares`) is in that
unit; ratios between them are unit-free. The producer stores no share ratio, so on a day that is
ex-right and ex-dividend at once that factor still holds the cash part.

Pure functions over one stock. The window of day t is rows t-120..t-1 and the anchor is the close
of day t: the formula reads no row after t. That alone does not make a band known at t's close.
The rows passed in must themselves be what was known at t: both bases and `Quality` built from
inputs available by t, or shown equal to such a daily rebuild up to one positive scale per window.
A table read at a later as-of can rescale or blank earlier rows after a later corporate action
(see `docs/en/research-derived-data.md`, the timing note under pattern-state). Checking that is the
caller's data entry, not this module's. No reader, no event selection and no future return lives here.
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


@dataclass(frozen=True)
class Band:
    """One selected band: its edges, the adjusted lots traded in it and their share of the window.

    For the band below a price the near edge is `high` and the far edge `low`; for the band above
    it the near edge is `low` and the far edge `high`.
    """

    low: float
    high: float
    volume: float
    share: float

    @property
    def width(self) -> float:
        return self.high - self.low


@dataclass(frozen=True, eq=False)
class Profile:
    """`volume[i]` was traded between `edges[i]` and `edges[i + 1]`."""

    edges: _Floats
    volume: _Floats

    def _heaviest(self, allowed: NDArray[np.bool_]) -> Band | None:
        volume = np.where(allowed, self.volume, 0.0)
        if volume.max() <= 0:
            return None
        band = int(np.flatnonzero(volume >= volume.max() * (1 - EPS))[0])  # ties: the lower band
        traded = float(self.volume[band])
        return Band(float(self.edges[band]), float(self.edges[band + 1]), traded, traded / float(self.volume.sum()))

    def heaviest(self) -> tuple[float, float]:
        """Low and high edge of the heaviest band."""
        band = self._heaviest(np.ones(len(self.volume), dtype=bool))
        if band is None:
            raise ValueError("a profile needs traded volume")
        return band.low, band.high

    def band_below(self, price: float) -> Band | None:
        """Heaviest band lying wholly at or below `price`; None when there is none."""
        return self._heaviest(self.edges[1:] <= price * (1 + EPS))

    def band_above(self, price: float) -> Band | None:
        """Heaviest band lying wholly at or above `price`; None when there is none."""
        return self._heaviest(self.edges[:-1] >= price * (1 - EPS))

    def support(self, price: float) -> float | None:
        """Far (low) edge of `band_below(price)`; None when there is no such band."""
        band = self.band_below(price)
        return None if band is None else band.low

    def resistance(self, price: float) -> float | None:
        """Far (high) edge of `band_above(price)`; None when there is no such band."""
        band = self.band_above(price)
        return None if band is None else band.high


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
        Both must hold only what was known at the day a band is later read for (see the module note).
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


def bands_at(bars: StockBars, day: int) -> tuple[Band | None, Band | None]:
    """Band below and band above the close of `day`.

    Known at that close only when the rows passed to `StockBars.from_prepared` were (module note).

    None on a side means no band there, too little history, a missing row in the window or a
    missing close on `day`.
    """
    profile = bars.profile(day)
    if profile is None or not np.isfinite(bars.close[day]):
        return None, None
    anchor = float(bars.close[day])
    return profile.band_below(anchor), profile.band_above(anchor)


def lines_at(bars: StockBars, day: int) -> tuple[float | None, float | None]:
    """Far edges of `bands_at`: the support line below and the resistance line above. None means no line."""
    below, above = bands_at(bars, day)
    return (None if below is None else below.low), (None if above is None else above.high)
