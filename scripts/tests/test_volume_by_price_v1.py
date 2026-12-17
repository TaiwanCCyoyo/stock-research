"""Synthetic tests for `volume-by-price.v1`; no market data is read."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research_core import volume_by_price_v1 as vbp


def _prepared(low: np.ndarray, high: np.ndarray, close: np.ndarray, lots: np.ndarray, raw: np.ndarray | None = None) -> pd.DataFrame:
    index = pd.bdate_range("2020-01-01", periods=len(close))
    return pd.DataFrame({"High": high, "Low": low, "Close": close, "RawClose": close if raw is None else raw, "VolumeLots": lots, "Quality": True}, index=index)


def _random(n: int = 200, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    return _prepared(close * (1 - rng.uniform(0, 0.02, n)), close * (1 + rng.uniform(0, 0.02, n)), close, rng.integers(1, 5000, n).astype(float))


def test_a_day_is_spread_over_its_range_and_no_volume_is_lost() -> None:
    profile = vbp.build_profile(np.array([20.0, 12.0]), np.array([10.0, 10.0]), np.array([100.0, 40.0]), bands=10)
    assert profile is not None
    assert profile.volume == pytest.approx([30, 30, 10, 10, 10, 10, 10, 10, 10, 10])
    assert profile.heaviest() == pytest.approx((10, 11))  # tie with the next band: the lower one


def test_a_one_price_day_lands_in_one_band_including_the_top_edge() -> None:
    profile = vbp.build_profile(np.array([20.0, 20.0, 13.0]), np.array([10.0, 20.0, 13.0]), np.array([10.0, 5.0, 7.0]), bands=10)
    assert profile is not None
    assert profile.volume == pytest.approx([1, 1, 1, 8, 1, 1, 1, 1, 1, 6])


@pytest.mark.parametrize(
    ("high", "low", "shares"),
    [
        ([10.0, 10.0], [10.0, 10.0], [5.0, 5.0]),
        ([12.0, 11.0], [10.0, 10.0], [0.0, 0.0]),
        ([12.0, np.nan], [10.0, 10.0], [5.0, 5.0]),
        ([12.0, 9.0], [10.0, 10.0], [5.0, 5.0]),
    ],
    ids=["flat", "untraded", "missing", "high_below_low"],
)
def test_no_profile_without_a_range_volume_or_complete_rows(high: list[float], low: list[float], shares: list[float]) -> None:
    assert vbp.build_profile(np.array(high), np.array(low), np.array(shares)) is None


def test_zone_uses_only_the_previous_120_rows() -> None:
    frame = _random()
    full = vbp.daily_zones(frame)
    assert (full["above_zone"].iloc[: vbp.WINDOW] == -1).all() and (full["above_zone"].iloc[vbp.WINDOW :] >= 0).all()
    for day in (120, 150, 199):
        pd.testing.assert_frame_equal(vbp.daily_zones(frame.iloc[: day + 1]), full.iloc[: day + 1])
    changed = frame.copy()
    changed.iloc[160, changed.columns.get_loc("VolumeLots")] = 9e9  # today's volume is not in today's window
    assert vbp.daily_zones(changed)["zone_low"].iloc[160] == full["zone_low"].iloc[160]
    assert vbp.daily_zones(changed)["zone_low"].iloc[161] != full["zone_low"].iloc[161]


def test_a_missing_row_makes_its_windows_unknown_not_false() -> None:
    frame = _random(300)
    frame.iloc[130, frame.columns.get_loc("Quality")] = False
    above = vbp.daily_zones(frame)["above_zone"].to_numpy()
    assert (above[130:251] == -1).all()
    assert above[129] >= 0 and above[251] >= 0


def test_close_must_be_above_the_band_not_inside_it() -> None:
    n = vbp.WINDOW + 3
    low, high, lots = np.full(n, 10.0), np.full(n, 20.0), np.full(n, 1.0)
    low[:60], high[:60], lots[:60] = 14.0, 14.5, 1000.0  # heavy trading between 14 and 14.5
    close = np.full(n, 15.0)
    close[-3:] = [14.4, 14.5, 14.6]
    zones = vbp.daily_zones(_prepared(low, high, close, lots, raw=close))
    assert zones[["zone_low", "zone_high"]].iloc[-3].tolist() == pytest.approx([14.0, 14.5])
    assert zones["above_zone"].iloc[-3:].tolist() == [0, 0, 1]


def test_a_split_inside_the_window_does_not_move_the_zone() -> None:
    """Same money traded: after a 1-for-10 split the raw price is a tenth and the lots are tenfold."""
    frame = _random()
    split = frame.copy()
    split.iloc[:100, split.columns.get_loc("RawClose")] *= 10
    split.iloc[:100, split.columns.get_loc("VolumeLots")] /= 10
    pd.testing.assert_frame_equal(vbp.daily_zones(split), vbp.daily_zones(frame))


def test_price_scale_does_not_change_the_state() -> None:
    frame = _random()
    scaled = frame.copy()
    scaled[["High", "Low", "Close", "RawClose"]] *= 3.7
    assert vbp.daily_zones(scaled)["above_zone"].tolist() == vbp.daily_zones(frame)["above_zone"].tolist()


def test_lines_are_the_heaviest_bands_below_and_above_the_anchor() -> None:
    n = vbp.WINDOW + 1
    low, high, lots = np.full(n, 10.0), np.full(n, 20.0), np.full(n, 1.0)
    low[:40], high[:40], lots[:40] = 17.0, 17.5, 9000.0  # heaviest overall, above the anchor
    low[40:80], high[40:80], lots[40:80] = 12.0, 12.5, 1000.0  # heaviest below it
    close = np.full(n, 15.0)
    close[:40], close[40:80] = 17.2, 12.2
    bars = vbp.StockBars.from_prepared(_prepared(low, high, close, lots))
    assert vbp.lines_at(bars, n - 1) == pytest.approx((12.0, 17.5))
    assert vbp.lines_at(bars, n - 2) == (None, None)  # not enough history
    profile = bars.profile(n - 1)
    assert profile is not None and profile.heaviest() == pytest.approx((17.0, 17.5))


def test_the_band_holding_the_price_is_neither_support_nor_resistance() -> None:
    profile = vbp.build_profile(np.array([20.0, 15.0]), np.array([10.0, 14.0]), np.array([10.0, 500.0]), bands=10)
    assert profile is not None and profile.heaviest() == pytest.approx((14.0, 15.0))
    assert (profile.support(14.5), profile.resistance(14.5)) == pytest.approx((10.0, 16.0))
    assert (profile.support(15.0), profile.resistance(14.0)) == pytest.approx((14.0, 15.0))
    assert profile.support(10.5) is None and profile.resistance(19.5) is None


def test_missing_columns_are_rejected() -> None:
    with pytest.raises(ValueError, match="RawClose"):
        vbp.StockBars.from_prepared(_random().drop(columns="RawClose"))
