"""Synthetic tests for the moving-average, KD and institutional entry rows; no market data is read."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research_core import technical_daily_v1
from research_core.patterns import entry_states_v1 as es


def _frame(close: np.ndarray, *, spread: float = 1.0, missing: tuple[int, ...] = ()) -> pd.DataFrame:
    """Bars around `close` with the shared technical-daily averages."""
    dates = pd.bdate_range("2015-01-05", periods=len(close))
    frame = pd.DataFrame({"Open": close, "High": close + spread, "Low": close - spread, "Close": close, "Quality": True}, index=dates)
    frame["Quality"] = ~np.isin(np.arange(len(close)), missing)
    daily, _ = technical_daily_v1.compute_technical("0000", frame)
    daily = daily.set_index("Date")
    for name in ("SMA5", "SMA10", "SMA20", "SMA60", "EMA20"):
        frame[name] = daily[name].reindex(dates)
    return frame


def _days(states: object, value: int = 1) -> list[int]:
    return np.flatnonzero(np.asarray(states) == value).tolist()


def _walk(seed: int, n: int = 500) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.round(100 * np.exp(np.cumsum(rng.normal(0.0002, 0.02, n))), 2)


def _oracle(frame: pd.DataFrame) -> pd.DataFrame:
    """The same rows from plain comparisons, day by day, on data with no missing row."""
    c, h, low = (frame[name].to_numpy(dtype=float) for name in ("Close", "High", "Low"))
    s5, s10, s20, s60 = (np.asarray(pd.Series(c).rolling(w).mean(), dtype=float) for w in (5, 10, 20, 60))
    ema = frame["EMA20"].to_numpy()
    k, ks = 50.0, np.full(len(c), np.nan)
    for t in range(8, len(c)):
        lo, hi = low[t - 8 : t + 1].min(), h[t - 8 : t + 1].max()
        k = 2 / 3 * k + 1 / 3 * (c[t] - lo) / (hi - lo) * 100
        ks[t] = k

    def stacked(t: int) -> bool:
        return s5[t] > s10[t] + 1e-7 and s10[t] > s20[t] + 1e-7 and s20[t] > s60[t] + 1e-7

    def turning(t: int) -> bool:
        return c[t] > c[t - 20] and ema[t] > ema[t - 1]

    rows = {name: np.zeros(len(c), dtype=int) for name in es.PRICE_ROWS}
    for t in range(80, len(c)):
        rows["ma1"][t] = stacked(t) and not stacked(t - 1)
        rows["ma2"][t] = c[t - 1] <= s20[t - 1] + 1e-7 and c[t] > s20[t] + 1e-7
        rows["ma3"][t] = turning(t) and not turning(t - 1)
        rows["kd"][t] = min(ks[t - 2 : t + 1]) > 80 and not ks[t - 3] > 80
    return pd.DataFrame(rows, index=frame.index)


@pytest.mark.parametrize("seed", range(12))
def test_price_rows_match_a_plain_restatement(seed: int) -> None:
    frame = _frame(_walk(seed))
    got = es.price_states(frame).iloc[80:]
    pd.testing.assert_frame_equal(got.astype(int), _oracle(frame).iloc[80:].astype(int))
    assert (got[["ma1", "ma2", "ma3"]] == 1).any().all()


def test_values_do_not_depend_on_later_rows() -> None:
    frame = _frame(_walk(3))
    whole = es.price_states(frame)
    for cut in (150, 301, 420):
        pd.testing.assert_frame_equal(es.price_states(_frame(_walk(3)[:cut])), whole.iloc[:cut])


def test_ma1_is_the_first_day_and_can_start_again_after_one_day_off() -> None:
    frame = _frame(np.full(80, 100.0))
    line = [0, 1, 1, 0, 1]  # the four averages are in order on days 71, 72 and 74
    for name, step in (("SMA5", 3.0), ("SMA10", 2.0), ("SMA20", 1.0), ("SMA60", 0.0)):
        frame.loc[frame.index[70:75], name] = [100 + step * on for on in line]
    assert _days(es.price_states(frame)["ma1"]) == [71, 74]


def test_ma1_with_one_average_missing_yesterday_cannot_start_today() -> None:
    frame = _frame(np.full(80, 100.0))
    frame.loc[frame.index[70:72], ["SMA5", "SMA10", "SMA20", "SMA60"]] = [[99.0, 100.0, 98.0, np.nan], [103.0, 102.0, 101.0, 100.0]]
    frame.loc[frame.index[72], ["SMA5", "SMA10", "SMA20", "SMA60"]] = [103.0, 102.0, 101.0, 100.0]
    # day 70: SMA5 < SMA10 is known, but SMA60 is not, so the day is unknown and day 71 cannot be a first day
    assert es.price_states(frame)["ma1"].iloc[69:73].tolist() == [0, -1, -1, 0]


def test_flat_prices_never_count_as_above_their_average() -> None:
    states = es.price_states(_frame(np.full(200, 33.35)))
    assert not (states == 1).any().any()


def test_ma2_needs_a_close_at_or_below_the_line_the_day_before() -> None:
    close = np.full(100, 50.0)
    close[90:] = [48, 50, 51, 52, 49, 49, 51, 51, 51, 51]
    assert _days(es.price_states(_frame(close))["ma2"]) == [91, 96]


@pytest.mark.parametrize(("row", "first_known"), [("ma1", 60), ("ma2", 20), ("ma3", 21), ("kd", 60)])
def test_warm_up_is_unknown_not_false(row: str, first_known: int) -> None:
    falling = es.price_states(_frame(np.linspace(200, 100, 150)))[row].to_numpy()
    rising = es.price_states(_frame(np.linspace(100, 200, 150)))[row].to_numpy()
    assert (rising[:first_known] == -1).all()
    assert (falling[first_known:] == 0).all()


def test_a_missing_row_is_unknown_and_restarts_every_window() -> None:
    frame = _frame(_walk(5), missing=(250,))
    got = es.price_states(frame)
    restarted = es.price_states(_frame(_walk(5)[251:]))
    assert (got.iloc[250] == -1).all()
    pd.testing.assert_frame_equal(got.iloc[251:].reset_index(drop=True), restarted.reset_index(drop=True))


def test_a_first_day_right_after_an_unknown_day_is_unknown() -> None:
    # SMA20 exists from row 19; the close is above it at once, but yesterday cannot be judged
    states = es.price_states(_frame(np.linspace(100, 200, 100)))
    assert states["ma2"].iloc[19] == -1 and (states["ma2"].iloc[20:] == 0).all()


def test_kd_counts_the_third_day_only_once_per_run() -> None:
    n = 120
    close = np.full(n, 100.0)
    high, low = np.full(n, 110.0), np.full(n, 90.0)  # K settles at 50
    close[80:90] = 110.0  # K: 66.7, 77.8, 85.2, 90.1, 93.4, ...
    k = es.stochastic_k(high, low, close)
    assert k[79] == pytest.approx(50) and k[82] == pytest.approx(85.185, abs=1e-3)
    assert np.flatnonzero(es.kd_state(high, low, close) == 1).tolist() == [84]


def test_kd_without_a_price_range_keeps_yesterdays_value() -> None:
    flat = np.full(80, 20.0)
    assert np.nanmax(np.abs(es.stochastic_k(flat, flat, flat) - 50.0)) == 0
    assert (es.kd_state(flat, flat, flat)[60:] == 0).all()


def test_inst_is_the_fifth_buying_day_and_a_selling_day_starts_over() -> None:
    net = pd.Series([0, 320, 150, 80, 500, 60, 10, -20, 5, 5, 5, 0, 5, 5, 5, 5, 5], dtype=float)
    assert _days(es.buy_streak_state(net)) == [5, 16]
    assert not _days(es.buy_streak_state(pd.Series([320, 150, 80, -20, 60.0])))


def test_inst_treats_a_missing_day_as_unknown_never_as_zero() -> None:
    net = pd.Series([np.nan, 1, 1, np.nan, 1, 1, 1, 1, 1, np.nan, 1, -1, 1, 1, 1, 1], dtype=float)
    assert es.buy_streak_state(net).tolist() == [-1, -1, -1, -1, -1, -1, -1, -1, 1, -1, -1, 0, 0, 0, 0, 0]


def test_missing_columns_are_reported() -> None:
    with pytest.raises(ValueError, match="SMA60"):
        es.price_states(_frame(_walk(1)).drop(columns="SMA60"))
