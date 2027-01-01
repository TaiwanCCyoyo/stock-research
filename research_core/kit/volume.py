"""How much was traded at each price: a window's volume spread over its price range (the profile of `volume-by-price.v1`).

A day's volume is spread evenly over its low-high range on equal price bands. Which window, how many bands and what is made of
them is the study's own choice; `BANDS` is the number of `volume-by-price.v1`. Volume must be adjusted for share counts by the caller
(lots over `restatement_factor` of `permanent_adjusted`), or a split inside the window inflates the later days.

Moved here unchanged from `research_core.volume_by_price_v1`, which still offers the same objects to the earlier studies;
the heavy zones come unchanged from `volume-gap-target.v1`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

BANDS = 20
EPS = 1e-9
DENSE, ZONE_SHARE = 1.2, 0.15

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


class Zone(NamedTuple):
    """Bands `first` to `stop - 1` of a profile."""

    first: int
    stop: int


def zones(volume: _Floats) -> list[Zone]:
    """Heavy zones from the lowest up: touching bands above `DENSE` times the average, one weaker band inside allowed, with `ZONE_SHARE` of all.

    What a window leaves out is the study's own business; a zone never ends on a weaker band.
    """
    dense = volume >= DENSE * volume.mean() * (1 - EPS)
    inside = dense.copy()
    inside[1:-1] |= dense[:-2] & dense[2:]
    edges = np.flatnonzero(np.diff(np.concatenate([[0], inside.astype(np.int8), [0]])))
    runs = [Zone(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2], strict=True)]
    return [run for run in runs if volume[run.first : run.stop].sum() >= ZONE_SHARE * volume.sum() * (1 - EPS)]
