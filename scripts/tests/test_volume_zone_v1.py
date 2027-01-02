"""Synthetic tests for the VA row (`volume-zone.v1`); no market data is read."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research_core import volume_by_price_v1 as vbp
from research_core.patterns import volume_zone_v1 as vz


def _prepared(low: np.ndarray, high: np.ndarray, close: np.ndarray, lots: np.ndarray) -> pd.DataFrame:
    index = pd.bdate_range("2020-01-01", periods=len(close))
    return pd.DataFrame({"High": high, "Low": low, "Close": close, "VolumeLots": lots, "Quality": True}, index=index)


def _ones(frame: pd.DataFrame) -> pd.Series:
    return pd.Series(1.0, index=frame.index)


def _zones(frame: pd.DataFrame) -> pd.DataFrame:
    return vz.daily_zones(frame, _ones(frame))


def _random(n: int = 200, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    return _prepared(close * (1 - rng.uniform(0, 0.02, n)), close * (1 + rng.uniform(0, 0.02, n)), close, rng.integers(1, 5000, n).astype(float))


def test_zone_uses_only_the_previous_120_rows() -> None:
    frame = _random()
    full = _zones(frame)
    assert (full["above_zone"].iloc[: vbp.WINDOW] == -1).all() and (full["above_zone"].iloc[vbp.WINDOW :] >= 0).all()
    for day in (120, 150, 199):
        pd.testing.assert_frame_equal(_zones(frame.iloc[: day + 1]), full.iloc[: day + 1])
    changed = frame.copy()
    changed.iloc[160, changed.columns.get_loc("VolumeLots")] = 9e9  # today's volume is not in today's window
    assert _zones(changed)["zone_low"].iloc[160] == full["zone_low"].iloc[160]
    assert _zones(changed)["zone_low"].iloc[161] != full["zone_low"].iloc[161]


def test_the_zone_is_the_shared_heaviest_band() -> None:
    frame = _random()
    zones = _zones(frame)
    bars = vbp.StockBars.from_prepared(frame, _ones(frame))
    for day in (120, 170, 199):
        profile = bars.profile(day)
        assert profile is not None
        assert zones[["zone_low", "zone_high"]].iloc[day].tolist() == pytest.approx(list(profile.heaviest()))


def test_a_missing_row_makes_its_windows_unknown_not_false() -> None:
    frame = _random(300)
    frame.iloc[130, frame.columns.get_loc("Quality")] = False
    above = _zones(frame)["above_zone"].to_numpy()
    assert (above[130:251] == -1).all()
    assert above[129] >= 0 and above[251] >= 0


def test_close_must_be_above_the_band_not_inside_it() -> None:
    n = vbp.WINDOW + 3
    low, high, lots = np.full(n, 10.0), np.full(n, 20.0), np.full(n, 1.0)
    low[:60], high[:60], lots[:60] = 14.0, 14.5, 1000.0  # heavy trading between 14 and 14.5
    close = np.full(n, 15.0)
    close[-3:] = [14.4, 14.5, 14.6]
    zones = _zones(_prepared(low, high, close, lots))
    assert zones[["zone_low", "zone_high"]].iloc[-3].tolist() == pytest.approx([14.0, 14.5])
    assert zones["above_zone"].iloc[-3:].tolist() == [0, 0, 1]


def test_a_split_inside_the_window_does_not_move_the_zone() -> None:
    """Same shares traded: before a 1-for-10 split they were a tenth of the lots."""
    frame = _random()
    split, factor = frame.copy(), _ones(frame)
    split.iloc[:100, split.columns.get_loc("VolumeLots")] /= 10
    factor.iloc[:100] = 0.1
    pd.testing.assert_frame_equal(vz.daily_zones(split, factor), _zones(frame))
    assert not vz.daily_zones(split, _ones(frame)).equals(_zones(frame))


def test_price_scale_does_not_change_the_state() -> None:
    frame = _random()
    scaled = frame.copy()
    scaled[["High", "Low", "Close"]] *= 3.7
    assert _zones(scaled)["above_zone"].tolist() == _zones(frame)["above_zone"].tolist()


def test_an_unknown_share_factor_makes_its_windows_unknown() -> None:
    frame = _random(300)
    factor = _ones(frame)
    factor.iloc[130] = np.nan
    above = vz.daily_zones(frame, factor)["above_zone"].to_numpy()
    assert (above[131:251] == -1).all() and above[129] >= 0 and above[251] >= 0
