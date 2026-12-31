"""Synthetic tests for `volume-by-price.v1`; no market data is read."""

from __future__ import annotations

from typing import cast

import numpy as np
import pandas as pd
import pytest

from research_core import volume_by_price_v1 as vbp
from research_core.price_basis import prepare_prices


def _prepared(low: np.ndarray, high: np.ndarray, close: np.ndarray, lots: np.ndarray) -> pd.DataFrame:
    index = pd.bdate_range("2020-01-01", periods=len(close))
    return pd.DataFrame({"High": high, "Low": low, "Close": close, "VolumeLots": lots, "Quality": True}, index=index)


def _ones(frame: pd.DataFrame) -> pd.Series:
    return pd.Series(1.0, index=frame.index)


def _table(frame: pd.DataFrame, factor: pd.Series | None = None) -> pd.DataFrame:
    """Per row: the heaviest band and the bands below and above the close (NaN when absent)."""
    bars = vbp.StockBars.from_prepared(frame, _ones(frame) if factor is None else factor)
    rows = []
    for day in range(len(bars.close)):
        profile = bars.profile(day)
        heavy = profile.heaviest() if profile is not None else (np.nan, np.nan)
        below, above = vbp.bands_at(bars, day)
        rows.append({
            "zone_low": heavy[0],
            "zone_high": heavy[1],
            "below_low": np.nan if below is None else below.low,
            "below_high": np.nan if below is None else below.high,
            "below_share": np.nan if below is None else below.share,
            "above_low": np.nan if above is None else above.low,
            "above_high": np.nan if above is None else above.high,
            "above_share": np.nan if above is None else above.share,
        })
    return pd.DataFrame(rows, index=frame.index)


def _two_heavy_bands(cash_factor: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    """100 lots a day at one level, then 105 at another; a cash ex-date lies between them.

    Returns the `reference_factor_adjusted` and the `permanent_adjusted` rows.
    """
    n = vbp.WINDOW + 1
    low, high, close, lots = np.full(n, 10.0), np.full(n, 20.0), np.full(n, 15.0), np.full(n, 0.001)
    low[:40], high[:40], close[:40], lots[:40] = 12.0, 12.5, 12.2, 100.0
    low[60:100], high[60:100], close[60:100], lots[60:100] = 17.0, 17.5, 17.2, 105.0
    raw = np.where(np.arange(n) < 50, 1 / cash_factor, 1.0)[:, None] * np.column_stack([low, high, low, close])
    index = pd.bdate_range("2020-01-01", periods=n)
    quotes = pd.DataFrame({"Code": "1234", "Date": index, "Volume": lots, "Low": raw[:, 0], "High": raw[:, 1], "Open": raw[:, 2], "Close": raw[:, 3]})
    actions = pd.DataFrame({"code": ["1234"], "ex_date": [index[50]], "event_type": ["CASH_DIVIDEND"], "price_factor": [cash_factor]})
    prices = prepare_prices(quotes, actions, index, basis="reference_factor_adjusted", cutoff="2030-01-01")
    shares = prepare_prices(quotes, actions, index, basis="permanent_adjusted", cutoff="2030-01-01")
    return prices, shares


def _random(n: int = 200, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    return _prepared(close * (1 - rng.uniform(0, 0.02, n)), close * (1 + rng.uniform(0, 0.02, n)), close, rng.integers(1, 5000, n).astype(float))


def _two_sided(n: int = vbp.WINDOW + 1) -> pd.DataFrame:
    """Heaviest trading at 17-17.5 (above a close of 15) and the heaviest below it at 12-12.5."""
    low, high, lots = np.full(n, 10.0), np.full(n, 20.0), np.full(n, 1.0)
    low[:40], high[:40], lots[:40] = 17.0, 17.5, 9000.0
    low[40:80], high[40:80], lots[40:80] = 12.0, 12.5, 1000.0
    close = np.full(n, 15.0)
    close[:40], close[40:80] = 17.2, 12.2
    return _prepared(low, high, close, lots)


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


def test_bands_use_only_the_previous_120_rows() -> None:
    frame = _random()
    full = _table(frame)
    assert full["zone_low"].iloc[: vbp.WINDOW].isna().all() and full["zone_low"].iloc[vbp.WINDOW :].notna().all()
    for day in (120, 150, 199):
        pd.testing.assert_frame_equal(_table(frame.iloc[: day + 1]), full.iloc[: day + 1])
    changed = frame.copy()
    changed.iloc[160, changed.columns.get_loc("VolumeLots")] = 9e9  # today's volume is not in today's window
    assert _table(changed)["zone_low"].iloc[160] == full["zone_low"].iloc[160]
    assert _table(changed)["zone_low"].iloc[161] != full["zone_low"].iloc[161]


def test_a_missing_row_makes_its_windows_unknown() -> None:
    frame = _random(300)
    frame.iloc[130, frame.columns.get_loc("Quality")] = False
    table = _table(frame)
    known = table["zone_low"].notna().to_numpy()
    assert not known[131:251].any()  # every window holding row 130
    assert known[129] and known[130] and known[251]
    assert table[["below_low", "above_low"]].iloc[130].isna().all()  # its own close is missing


def test_an_unknown_share_factor_makes_its_windows_unknown() -> None:
    frame = _random(300)
    factor = _ones(frame)
    factor.iloc[130] = np.nan
    known = _table(frame, factor)["zone_low"].notna().to_numpy()
    assert not known[131:251].any() and known[129] and known[251]


def test_a_missing_close_on_the_day_leaves_no_band_that_day_only() -> None:
    frame = _two_sided(vbp.WINDOW + 2)
    frame.iloc[-1, frame.columns.get_loc("Close")] = np.nan
    bars = vbp.StockBars.from_prepared(frame, _ones(frame))
    assert vbp.bands_at(bars, len(frame) - 1) == (None, None)
    assert vbp.bands_at(bars, len(frame) - 2) != (None, None)


def test_a_split_inside_the_window_does_not_move_the_bands() -> None:
    """Same shares traded: before a 1-for-10 split they were a tenth of the lots."""
    frame = _random()
    split, factor = frame.copy(), _ones(frame)
    split.iloc[:100, split.columns.get_loc("VolumeLots")] /= 10
    factor.iloc[:100] = 0.1
    pd.testing.assert_frame_equal(_table(split, factor), _table(frame))
    assert not _table(split).equals(_table(frame))


@pytest.mark.parametrize("cash_factor", [1.0, 0.9])
def test_a_pure_cash_dividend_does_not_change_the_weights(cash_factor: float) -> None:
    """A 0.90 cash factor must not turn 100 lots before the ex-date into 111 and win over 105."""
    prices, shares = _two_heavy_bands(cash_factor)
    zones = _table(prices, cast(pd.Series, shares["restatement_factor"]))
    assert zones[["zone_low", "zone_high"]].iloc[-1].tolist() == pytest.approx([17.0, 17.5])
    if cash_factor < 1:
        wrong = _table(prices, cast(pd.Series, prices["restatement_factor"]))
        assert wrong[["zone_low", "zone_high"]].iloc[-1].tolist() == pytest.approx([12.0, 12.5])


def test_price_scale_scales_the_bands_and_keeps_their_shares() -> None:
    frame = _random()
    scaled = frame.copy()
    scaled[["High", "Low", "Close"]] *= 3.7
    base, moved = _table(frame), _table(scaled)
    edges = ["zone_low", "zone_high", "below_low", "below_high", "above_low", "above_high"]
    pd.testing.assert_frame_equal(moved[edges], base[edges] * 3.7)
    pd.testing.assert_frame_equal(moved[["below_share", "above_share"]], base[["below_share", "above_share"]])


def test_bands_are_the_heaviest_below_and_above_the_close() -> None:
    frame = _two_sided()
    n = len(frame)
    bars = vbp.StockBars.from_prepared(frame, _ones(frame))
    below, above = vbp.bands_at(bars, n - 1)
    assert below is not None and above is not None
    assert (below.low, below.high, above.low, above.high) == pytest.approx((12.0, 12.5, 17.0, 17.5))
    assert below.width == pytest.approx(0.5) and above.width == pytest.approx(0.5)
    profile = bars.profile(n - 1)
    assert profile is not None and profile.heaviest() == pytest.approx((17.0, 17.5))
    total = float(profile.volume.sum())
    assert above.share == pytest.approx(above.volume / total) and below.share == pytest.approx(below.volume / total)
    assert above.share > below.share > 0
    assert vbp.lines_at(bars, n - 1) == pytest.approx((12.0, 17.5))  # far edges
    assert vbp.bands_at(bars, n - 2) == (None, None)  # not enough history
    assert vbp.lines_at(bars, n - 2) == (None, None)


def test_the_band_holding_the_price_is_neither_below_nor_above() -> None:
    profile = vbp.build_profile(np.array([20.0, 15.0]), np.array([10.0, 14.0]), np.array([10.0, 500.0]), bands=10)
    assert profile is not None and profile.heaviest() == pytest.approx((14.0, 15.0))
    assert (profile.support(14.5), profile.resistance(14.5)) == pytest.approx((10.0, 16.0))
    assert (profile.support(15.0), profile.resistance(14.0)) == pytest.approx((14.0, 15.0))
    assert profile.support(10.5) is None and profile.resistance(19.5) is None
    assert profile.band_below(10.5) is None and profile.band_above(19.5) is None
    below = profile.band_below(15.0)
    assert below is not None and (below.low, below.high) == pytest.approx((14.0, 15.0))
    assert below.share == pytest.approx(501.0 / 510.0)


def test_ties_pick_the_lower_band_on_either_side() -> None:
    profile = vbp.Profile(np.linspace(0.0, 10.0, 11), np.array([1, 3, 3, 1, 0, 0, 2, 5, 5, 0], dtype=float))
    below, above = profile.band_below(5.0), profile.band_above(5.0)
    assert below is not None and (below.low, below.high) == (1.0, 2.0)
    assert above is not None and (above.low, above.high) == (7.0, 8.0)


def test_missing_columns_and_misaligned_factors_are_rejected() -> None:
    frame = _random()
    with pytest.raises(ValueError, match="VolumeLots"):
        vbp.StockBars.from_prepared(frame.drop(columns="VolumeLots"), _ones(frame))
    with pytest.raises(ValueError, match="same rows"):
        vbp.StockBars.from_prepared(frame, _ones(frame).iloc[1:])


def test_the_kit_and_the_earlier_studies_share_one_profile() -> None:
    from research_core.kit import volume

    assert all(getattr(vbp, name) is getattr(volume, name) for name in ("Band", "Profile", "build_profile", "BANDS", "EPS"))
