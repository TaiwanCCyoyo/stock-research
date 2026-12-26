"""Synthetic tests for `wave-w.v1`; no market data is read."""

from __future__ import annotations

import math
from itertools import pairwise

import numpy as np
import pandas as pd
import pytest

from research_core.patterns import wave_w_v1 as ww


def _path(*points: float, days: int = 5) -> np.ndarray:
    """Equal daily steps between the points, `days` sessions each."""
    return np.concatenate([[points[0]], *(np.linspace(a, b, days + 1)[1:] for a, b in pairwise(points))])


def _flags(close: np.ndarray, atr: float = 1.0, bad: int | None = None) -> pd.DataFrame:
    index = pd.bdate_range("2020-01-01", periods=len(close))
    prepared = pd.DataFrame({"Close": close, "Quality": True}, index=index)
    if bad is not None:
        prepared.iloc[bad, prepared.columns.get_loc("Quality")] = False
    return ww.wave_w(prepared, pd.Series(atr, index=index))


def test_a_w_completes_on_the_first_close_above_the_neck() -> None:
    close = _path(60, 50, 55, 50.5, 57)
    (w,) = ww.double_bottoms(close, np.ones(len(close)))
    assert (w.left, w.neck, w.right, w.day) == (5, 10, 15, 19)  # 55.7 on day 19 is the first close above 55
    assert close[w.prior] > close[w.neck] and w.depth == pytest.approx(4.5)  # the shallower foot
    assert np.flatnonzero(_flags(close)["wv1"] == 1).tolist() == [19]  # later closes above the same neck do not repeat it


@pytest.mark.parametrize(
    "points",
    [(60, 50, 55, 48, 57), (60, 50, 55, 50.5, 54.9), (50, 55, 50.5, 57), (60, 50, 51.5, 50, 57)],
    ids=["feet_too_different", "neck_not_crossed", "no_higher_close_before", "too_shallow"],
)
def test_near_misses_are_not_a_medium_w(points: tuple[float, ...]) -> None:
    assert not (_flags(_path(*points))["wv1"] == 1).any()


def test_the_size_is_measured_in_atr() -> None:
    close = _path(60, 50, 55, 50.5, 57)
    assert (_flags(close, atr=2.2)["wv1"] == 1).any() and not (_flags(close, atr=2.3)["wv1"] == 1).any()
    pd.testing.assert_frame_equal(_flags(close * 8, atr=8.0), _flags(close))


def test_push_drops_the_two_biggest_days() -> None:
    steady = np.array([0.0, 2, 4, 6, 8, 10])
    assert ww.push(steady, 0, 5) == pytest.approx(6 / math.sqrt(12))  # three steps of 2 are left
    assert ww.push(-steady, 0, 5) == pytest.approx(6 / math.sqrt(12))
    assert ww.push(steady, 0, 3) == 0.0  # three steps are too few
    assert ww.push(np.array([0.0, 0, 5, 10, 10, 10]), 0, 5) == 0.0
    assert ww.push(np.array([0.0, 6, 5, 11, 10, 11, 10]), 0, 6) < 0


def test_a_leg_made_by_two_days_fails_but_a_steady_trickle_after_them_is_a_known_limit() -> None:
    assert ww.push(np.array([50, 60, 70, 70.1]), 0, 3) <= ww.MIN_PUSH
    assert ww.push(np.array([50, 60, 70, 70.1, 70.0, 70.1]), 0, 5) <= ww.MIN_PUSH
    assert ww.push(np.array([50, 60, 70, 70.1, 70.2]), 0, 4) > ww.MIN_PUSH  # 99% from two days still passes; see the card


@pytest.mark.parametrize("days", [1, 2])
@pytest.mark.parametrize("leg", [(5, 10), (10, 15), (15, 20)], ids=["rise_to_neck", "fall_to_right_foot", "rise_to_crossing"])
def test_one_leg_made_of_one_or_two_days_keeps_the_w_but_not_wv2(leg: tuple[int, int], days: int) -> None:
    close = _path(60, 50, 55, 50.5, 57)
    assert (_flags(close)["wv2"] == 1).sum() == 1
    start, end = leg
    close[start + 1 : end] = close[start]
    if days == 2:
        close[end - 1] = (close[start] + close[end]) / 2
    flags = _flags(close)
    assert (flags["wv1"] == 1).sum() == 1 and not (flags["wv2"] == 1).any()


def test_the_large_wave_needs_128_closes_and_separates_wv3_from_wv4() -> None:
    w = _path(60, 50, 55, 50.5, 57)
    falling, rising = (np.r_[np.linspace(start, 60, 150)[:-1], w] for start in (160, 10))
    for close, yes, no in ((falling, "wv3", "wv4"), (rising, "wv4", "wv3")):
        flags = _flags(close)
        assert (flags[yes] == 1).sum() == 1 and not (flags[no] == 1).any()
        assert (flags[[yes, no]].iloc[:127] == -1).all(axis=None) and (flags[[yes, no]].iloc[127:] >= 0).all(axis=None)
    short = _flags(w)
    assert (short["wv2"] == 1).any() and (short[["wv3", "wv4"]] == -1).all(axis=None)


def test_wv5_needs_a_smaller_w_inside_the_right_foot() -> None:
    plain = _path(80, 60, 70, 60.5, 72)
    inside = np.r_[_path(80, 60, 70, 60.5), _path(60.5, 63, 60.7, 72)[1:]]
    in_left_foot = np.r_[_path(80, 60), _path(60, 63, 60.2, 70, 60.5, 72)[1:]]
    for close, expected in ((plain, 0), (inside, 1), (in_left_foot, 0)):
        flags = _flags(close)
        last = flags.iloc[np.flatnonzero(flags["wv2"] == 1)[-1]]
        assert last["wv2"] == 1 and last["wv5"] == expected


def test_flags_use_only_rows_up_to_the_day() -> None:
    rng = np.random.default_rng(3)
    close = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, 600)))
    full = _flags(close)
    assert (full["wv1"] == 1).sum() > 3
    for day in (20, 140, 333, 599):
        pd.testing.assert_frame_equal(_flags(close[: day + 1]), full.iloc[: day + 1])


def test_an_invalid_row_is_unknown_and_no_w_spans_it() -> None:
    close = _path(60, 50, 55, 50.5, 57)
    assert (_flags(close, bad=12)["wv1"] == 1).sum() == 0
    flags = _flags(close, bad=12)
    assert (flags.iloc[12] == -1).all() and (flags["wv1"] < 0).sum() == 1


def test_rows_without_an_atr_are_unknown() -> None:
    close = _path(60, 50, 55, 50.5, 57)
    index = pd.bdate_range("2020-01-01", periods=len(close))
    atr = pd.Series(1.0, index=index)
    atr.iloc[:13] = np.nan
    flags = ww.wave_w(pd.DataFrame({"Close": close, "Quality": True}, index=index), atr)
    assert (flags.iloc[:13] == -1).all(axis=None) and not (flags["wv1"] == 1).any()  # the neck day has no ATR14


def test_wrong_inputs_are_rejected() -> None:
    prepared = pd.DataFrame({"Close": [1.0, 2.0], "Quality": True})
    with pytest.raises(ValueError, match="Quality"):
        ww.wave_w(prepared.drop(columns="Quality"), pd.Series([1.0, 1.0]))
    with pytest.raises(ValueError, match="same rows"):
        ww.wave_w(prepared, pd.Series([1.0]))
