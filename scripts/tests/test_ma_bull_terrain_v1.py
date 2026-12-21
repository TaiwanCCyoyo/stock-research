"""Synthetic tests for `ma-bull-terrain.v1`; no market data is read."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from research_core import ma_bull_terrain_v1 as mbt
from research_core import volume_by_price_v1 as vbp

T0 = 70  # every synthetic stock has 70 flat valid days before t0


def _bars(closes: list[float], status: list[int] | None = None, spread: float = 0.1, opens: list[float] | None = None) -> mbt.Bars:
    c = np.asarray(closes, dtype=np.float64)
    st = np.zeros(len(c), dtype=np.int8) if status is None else np.asarray(status, dtype=np.int8)
    c = np.where(st == mbt.DAY_VALID, c, np.nan)
    o = c.copy() if opens is None else np.asarray(opens, dtype=np.float64)
    return mbt.Bars.from_arrays(o, c + spread, c - spread, c, st)


def _path(after: list[float], base: float = 100.0, length: int = 200) -> list[float]:
    """70 flat days, t0 at `base`, then `after`, padded with `base + 0.5` (never up, never below Q)."""
    path = [base] * T0 + [base] + after
    return path + [base + 0.5] * (length - len(path))


# --- events and outcome -------------------------------------------------------------------------


def test_select_events_applies_eligibility_and_a_20_session_cooldown() -> None:
    ma1 = np.zeros(80, dtype=np.int8)
    ma1[[5, 10, 25, 26, 47]] = 1
    eligible = np.ones(80, dtype=bool)
    eligible[5] = False
    assert mbt.select_events(ma1, eligible) == (10, 47)


def test_outcome_average_uses_only_valid_days() -> None:
    close = np.arange(1.0, 71.0)
    valid = np.ones(70, dtype=bool)
    valid[5] = False
    q = mbt.outcome_average(close, valid, window=60)
    assert math.isnan(q[5]) and math.isnan(q[59])
    assert q[60] == pytest.approx(np.mean(np.delete(close[:61], 5)))


def test_first_day_up() -> None:
    o = mbt.label_outcome(_bars(_path([104.0])), T0, 1.0)
    assert (o.kind, o.y, o.decision, o.label_day) == ("up", 1, T0 + 1, T0 + 1)


def test_day_five_down() -> None:
    o = mbt.label_outcome(_bars(_path([100.5, 100.5, 100.5, 100.5, 99.0])), T0, 1.0)
    assert (o.kind, o.y, o.decision) == ("down", 0, T0 + 5)


def test_same_day_up_and_down_counts_as_down() -> None:
    path = [200.0] * T0 + [100.0, 105.0] + [100.0] * 128
    o = mbt.label_outcome(_bars(path), T0, 1.0)
    assert (o.kind, o.decision) == ("down", T0 + 1)


def test_suspension_inside_the_average_window_still_checks_both_conditions() -> None:
    closes = _path([100.5] * 10 + [95.0])
    status = [0] * len(closes)
    for d in range(T0 - 20, T0 - 10):
        status[d] = mbt.DAY_SUSPENDED
    o = mbt.label_outcome(_bars(closes, status), T0, 1.0)
    assert (o.kind, o.decision) == ("down", T0 + 11)


def test_up_after_an_80_day_suspension() -> None:
    closes = _path([100.5] * 80 + [104.0])
    status = [0] * len(closes)
    for d in range(T0 + 1, T0 + 81):
        status[d] = mbt.DAY_SUSPENDED
    status[T0 + 40] = mbt.DAY_MISSING
    o = mbt.label_outcome(_bars(closes, status), T0, 1.0)
    assert (o.kind, o.y, o.decision, o.suspended, o.missing) == ("up", 1, T0 + 81, 79, 1)


def test_undecided_after_120_sessions_is_zero_known_at_t0_plus_120() -> None:
    o = mbt.label_outcome(_bars(_path([])), T0, 1.0)
    assert (o.kind, o.y, o.decision, o.label_day) == ("undecided", 0, None, T0 + 120)


def test_stopped_before_a_decision() -> None:
    closes = _path([100.5] * 30, length=200)
    status = [0] * len(closes)
    for d in range(T0 + 31, len(closes)):
        status[d] = mbt.DAY_MISSING
    o = mbt.label_outcome(_bars(closes, status), T0, 1.0)
    assert (o.kind, o.y, o.label_day) == ("stopped", 0, T0 + 120)


def test_stopping_after_a_decision_keeps_the_result() -> None:
    closes = _path([100.5, 104.0], length=200)
    status = [0] * len(closes)
    for d in range(T0 + 3, len(closes)):
        status[d] = mbt.DAY_MISSING
    o = mbt.label_outcome(_bars(closes, status), T0, 1.0)
    assert (o.kind, o.y) == ("up", 1)


def test_window_past_the_cutoff_and_bad_atr_are_unknown_from_t0_facts() -> None:
    bars = _bars(_path([104.0]))
    assert mbt.label_outcome(bars, T0, 1.0, last=T0 + 119).reason == "window_after_cutoff"
    assert mbt.label_outcome(bars, T0, 0.0).reason == "atr0"
    assert mbt.label_outcome(bars, T0, 1.0, last=T0 + 120).kind == "up"


# --- flags and groups ---------------------------------------------------------------------------


def _source(views: dict[int, mbt.BandView], default: mbt.BandView = mbt.BandView(True)) -> mbt.BandSource:
    return lambda day: views.get(day, default)


BAND = mbt.Zone(100.0, 102.0)


def _bars_ohlc(rows: list[tuple[float, float, float]]) -> mbt.Bars:
    """rows of (close, high, low), preceded by 70 flat days at 99."""
    full = [(99.0, 99.1, 98.9)] * T0 + rows
    c = np.array([r[0] for r in full])
    return mbt.Bars.from_arrays(c, [r[1] for r in full], [r[2] for r in full], c)


def _breakout_source(s: int, zone: mbt.Zone = BAND) -> mbt.BandSource:
    return _source({s - 1: mbt.BandView(True, None, zone)})


def test_breakout_held_without_retest_is_a2_and_with_retest_is_a1() -> None:
    t0 = T0 + 3
    rows = [(99.0, 99.1, 98.9), (103.0, 103.1, 102.9), (103.5, 103.6, 103.4), (104.0, 104.1, 103.9)]
    assert mbt.flag_a(_bars_ohlc(rows), _breakout_source(T0 + 1), t0).state == "A2"
    rows[2] = (103.5, 103.6, 101.8)  # low back to the top edge, close above
    a = mbt.flag_a(_bars_ohlc(rows), _breakout_source(T0 + 1), t0)
    assert (a.state, a.breakout) == ("A1", T0 + 1)


def test_a_wick_on_the_breakout_day_is_not_a_retest() -> None:
    rows = [(99.0, 99.1, 98.9), (103.0, 103.1, 101.0), (103.5, 103.6, 103.4)]
    assert mbt.flag_a(_bars_ohlc(rows), _breakout_source(T0 + 1), T0 + 2).state == "A2"


def test_back_in_band_above_its_low_is_a3_and_below_its_low_fails() -> None:
    rows = [(99.0, 99.1, 98.9), (103.0, 103.1, 102.9), (101.0, 101.1, 100.9), (103.0, 103.1, 102.9)]
    assert mbt.flag_a(_bars_ohlc(rows), _breakout_source(T0 + 1), T0 + 3).state == "A3"
    rows[2] = (99.5, 99.6, 99.4)
    assert mbt.flag_a(_bars_ohlc(rows), _breakout_source(T0 + 1), T0 + 3).state == "none"


def test_a_failed_later_breakout_falls_back_to_an_earlier_one() -> None:
    early, late = mbt.Zone(95.0, 96.0), mbt.Zone(105.0, 106.0)
    rows = [(99.0, 99.1, 98.9), (97.0, 97.1, 96.9), (107.0, 107.1, 106.9), (104.0, 104.1, 103.9), (106.5, 106.6, 106.4)]
    source = _source({T0: mbt.BandView(True, None, early), T0 + 1: mbt.BandView(True, None, late)})
    a = mbt.flag_a(_bars_ohlc(rows), source, T0 + 4)
    assert (a.state, a.breakout) == ("A2", T0 + 1)


def test_the_latest_of_two_valid_breakouts_wins() -> None:
    early, late = mbt.Zone(95.0, 96.0), mbt.Zone(100.0, 102.0)
    rows = [(99.0, 99.1, 98.9), (97.0, 97.1, 96.9), (103.0, 103.1, 102.9), (104.0, 104.1, 103.9)]
    source = _source({T0: mbt.BandView(True, None, early), T0 + 1: mbt.BandView(True, None, late)})
    assert mbt.flag_a(_bars_ohlc(rows), source, T0 + 3).breakout == T0 + 2


def test_breakout_on_t0_itself_is_a2() -> None:
    rows = [(99.0, 99.1, 98.9), (103.0, 103.1, 102.9)]
    a = mbt.flag_a(_bars_ohlc(rows), _breakout_source(T0 + 1), T0 + 1)
    assert (a.state, a.breakout) == ("A2", T0 + 1)


def test_an_unknown_later_candidate_makes_a_unknown_even_if_an_earlier_one_qualifies() -> None:
    rows = [(99.0, 99.1, 98.9), (103.0, 103.1, 102.9), (103.5, 103.6, 103.4), (104.0, 104.1, 103.9)]
    source = _source({T0: mbt.BandView(True, None, BAND), T0 + 2: mbt.UNKNOWN})
    assert mbt.flag_a(_bars_ohlc(rows), source, T0 + 3).state == "unknown"


def _support_bars(closes: list[float], lows: list[float] | None = None) -> tuple[mbt.Bars, int]:
    lows = [c - 0.1 for c in closes] if lows is None else lows
    rows = [(c, c + 0.1, lo) for c, lo in zip(closes, lows, strict=True)]
    return _bars_ohlc(rows), T0 + len(rows) - 1


SUPPORT = mbt.Zone(98.0, 100.0)


def _support(t0: int) -> mbt.BandSource:
    return _source({t0 - mbt.K: mbt.BandView(True, SUPPORT, None)})


def test_support_flag_edges() -> None:
    base = [101.0] * 21
    lows = [100.9] * 21
    lows[10] = 99.9  # tested
    for c0, expected in ((100.0, "S"), (101.0, "S"), (99.0, "S_in_band"), (101.0 + 1e-6, "none")):
        closes = base[:-1] + [c0]
        bars, t0 = _support_bars(closes, lows[:-1] + [c0 - 0.1])
        assert mbt.flag_s(bars, _support(t0), t0, 1.0) == expected, c0


def test_support_broken_once_or_never_tested_is_not_s() -> None:
    closes = [101.0] * 21
    lows = [100.9] * 21
    lows[10] = 99.9
    closes[5] = 97.9
    lows[5] = 97.8
    bars, t0 = _support_bars(closes, lows)
    assert mbt.flag_s(bars, _support(t0), t0, 1.0) == "none"
    bars, t0 = _support_bars([101.0] * 21)
    assert mbt.flag_s(bars, _support(t0), t0, 1.0) == "none"


def test_slow_range_of_exactly_four_atr_passes_and_more_fails() -> None:
    for top, expected in ((104.0, "S"), (104.01, "none")):
        closes = [101.0] * 21
        closes[3] = 100.0
        closes[8] = top
        lows = [c - 0.1 for c in closes]
        lows[3] = 99.9
        bars, t0 = _support_bars(closes, lows)
        assert mbt.flag_s(bars, _support(t0), t0, 1.0) == expected


def test_support_unknown_at_t0_minus_k() -> None:
    bars, t0 = _support_bars([101.0] * 21)
    assert mbt.flag_s(bars, _source({t0 - mbt.K: mbt.UNKNOWN}), t0, 1.0) == "unknown"


def test_resistance_flag_and_overlap_with_a_breakout() -> None:
    rows = [(99.0, 99.1, 98.9), (103.0, 103.1, 102.9), (103.5, 103.6, 103.4)]
    t0 = T0 + 2
    views = {T0: mbt.BandView(True, None, BAND), t0: mbt.BandView(True, None, mbt.Zone(104.0, 105.0))}
    f = mbt.flags(_bars_ohlc(rows), _source(views), t0, 1.0)
    assert (f.a.state, f.r) == ("A2", "R")
    assert mbt.main_group(f) == "G1b"


def test_main_group_order_and_unknowns() -> None:
    none, unk = mbt.FlagA("none"), mbt.FlagA("unknown")
    assert mbt.main_group(mbt.Flags(unk, "S", "R")) == "unknown"
    assert mbt.main_group(mbt.Flags(mbt.FlagA("A1"), "unknown", "unknown")) == "G1a"
    assert mbt.main_group(mbt.Flags(mbt.FlagA("A3"), "S", "R")) == "G1c"
    assert mbt.main_group(mbt.Flags(none, "unknown", "R")) == "unknown"
    assert mbt.main_group(mbt.Flags(none, "S", "unknown")) == "G2"
    assert mbt.main_group(mbt.Flags(none, "S_in_band", "unknown")) == "unknown"
    assert mbt.main_group(mbt.Flags(none, "none", "R")) == "G3"
    assert mbt.main_group(mbt.Flags(none, "none", "none")) == "G0"
    assert mbt.flags(_bars_ohlc([(99.0, 99.1, 98.9)]), _source({}), T0, 0.0) == mbt.Flags(unk, "unknown", "unknown")


def test_g0_kind_separates_no_band_from_away() -> None:
    assert mbt.g0_kind(_source({}), 5) == "no_band"
    assert mbt.g0_kind(_source({5: mbt.BandView(True, SUPPORT, None)}), 5) == "away"


def test_volume_bands_are_unknown_before_120_rows_and_known_after() -> None:
    n = 130
    high = np.full(n, 11.0)
    low = np.full(n, 9.0)
    close = np.full(n, 10.0)
    bars = vbp.StockBars(high, low, close, np.ones(n))
    source = mbt.volume_bands(bars)
    assert not source(100).known
    assert source(125).known


def test_price_lines_are_zero_width_and_side_aware() -> None:
    closes = [100.0] * 70 + [100.5]
    bars = _bars(closes, spread=1.0)
    view = mbt.price_lines(bars)(70)
    assert view.known and view.above == mbt.Zone(101.0, 101.0) and view.below == mbt.Zone(99.0, 99.0)
    assert not mbt.price_lines(bars)(30).known


# --- inputs -------------------------------------------------------------------------------------


def test_controls() -> None:
    bars = _bars([100.0] * 50 + [110.0])
    c = mbt.controls(bars, 50, sma60=105.0, atr0=2.0, turnover20=1e6)
    assert c == pytest.approx({"dist60": 2.5, "ret20": 0.1, "atrp": 2 / 110, "liq": math.log1p(1e6)})
    assert math.isnan(mbt.controls(bars, 10, 105.0, 2.0, 1e6)["ret20"])


def test_w1_needs_convergence_then_divergence_upwards() -> None:
    n = 30
    atr = np.ones(n)
    flat = np.full(n, 100.0)
    sma5 = flat.copy()
    sma5[25] = 101.5
    sma = (sma5, flat + 0.5, flat, flat - 0.4)
    assert mbt.w1(sma, atr, 25) is True
    sma5_down = flat.copy()
    sma5_down[25] = 98.0
    assert mbt.w1((sma5_down, flat + 0.5, flat, flat - 0.4), atr, 25) is False
    wide = (flat + 3, flat + 2, flat, flat - 2)
    assert mbt.w1(wide, atr, 25) is False


def test_w2_w3_w4_market_and_industry() -> None:
    vol = np.ones(30)
    vol[25] = 1.5
    assert mbt.w2(vol, np.ones(30, dtype=bool), 25) is True
    rising = _bars(list(np.linspace(50.0, 100.0, 300)))
    assert mbt.w3(rising, 299) is True and mbt.w4(rising, 299) is True
    assert mbt.w3(rising, 100) is None
    close = np.r_[np.full(200, 10.0), 11.0]
    assert mbt.market_up(close, np.ones(201, dtype=bool), 200) is True
    assert mbt.electronics("半導體業") is True and mbt.electronics("食品工業") is False and mbt.electronics("未分類") is None


# --- trades -------------------------------------------------------------------------------------


def test_buy_on_t0_plus_1_up_at_its_close_sell_next_open() -> None:
    closes = _path([104.0, 104.5])
    opens = list(closes)
    opens[T0 + 1] = 101.0
    opens[T0 + 2] = 105.0
    plain = _bars(closes)
    high, low = plain.high.copy(), plain.low.copy()
    low[T0 + 1] = 100.9  # the day opens at 101 and closes at 104
    high[T0 + 2] = 105.1
    bars = mbt.Bars.from_arrays(opens, high, low, closes)
    outcome = mbt.label_outcome(bars, T0, 1.0)
    bench = np.full(len(closes), 50.0)
    bench[T0 + 2] = 51.0
    t = mbt.trade(bars, outcome, T0, len(closes) - 1, bench, np.ones(len(closes), dtype=bool))
    assert (t.status, t.entry, t.exit, t.holding) == ("settled", T0 + 1, T0 + 2, 1)
    assert t.net == pytest.approx(105 * (1 - 0.001425 - 0.003) / (101 * 1.001425) - 1)
    assert t.excess == pytest.approx(t.net - 0.02)


def test_one_price_days_block_entry_for_five_sessions() -> None:
    closes = _path([])
    bars = _bars(closes, spread=0.0)
    outcome = mbt.label_outcome(_bars(closes), T0, 1.0)
    t = mbt.trade(bars, outcome, T0, len(closes) - 1, np.ones(len(closes)), np.ones(len(closes), dtype=bool))
    assert t.status == "no_entry"


def test_a_decision_strictly_before_entry_drops_the_trade() -> None:
    closes = _path([100.5, 99.0, 100.5])
    bars = _bars(closes)
    high, low = bars.high.copy(), bars.low.copy()
    high[T0 + 1 : T0 + 3] = bars.close[T0 + 1 : T0 + 3]  # one-price on t0+1 and t0+2
    low[T0 + 1 : T0 + 3] = bars.close[T0 + 1 : T0 + 3]
    blocked = mbt.Bars(bars.open, high, low, bars.close, bars.status)
    outcome = mbt.label_outcome(blocked, T0, 1.0)
    assert outcome.decision == T0 + 2
    t = mbt.trade(blocked, outcome, T0, len(closes) - 1, np.ones(len(closes)), np.ones(len(closes), dtype=bool))
    assert (t.status, t.entry) == ("decided_before_entry", T0 + 3)


def test_no_benchmark_open_keeps_the_trade_but_not_the_excess() -> None:
    closes = _path([104.0])
    bars = _bars(closes)
    outcome = mbt.label_outcome(bars, T0, 1.0)
    bv = np.ones(len(closes), dtype=bool)
    bv[T0 + 2] = False
    t = mbt.trade(bars, outcome, T0, len(closes) - 1, np.ones(len(closes)), bv)
    assert t.status == "settled" and not t.comparable and math.isnan(t.excess) and math.isfinite(t.net)


def test_exit_after_the_cutoff_or_a_stopped_stock_is_unsettled() -> None:
    closes = _path([])
    bars = _bars(closes)
    outcome = mbt.label_outcome(bars, T0, 1.0, last=T0 + 120)
    t = mbt.trade(bars, outcome, T0, T0 + 120, np.ones(len(closes)), np.ones(len(closes), dtype=bool))
    assert t.status == "unsettled"
    status = [0] * len(closes)
    for d in range(T0 + 31, len(closes)):
        status[d] = mbt.DAY_MISSING
    stopped = _bars(closes, status)
    o = mbt.label_outcome(stopped, T0, 1.0)
    t = mbt.trade(stopped, o, T0, len(closes) - 1, np.ones(len(closes)), np.ones(len(closes), dtype=bool))
    assert (o.kind, t.status) == ("stopped", "unsettled")
    last_close, wiped = mbt.stopped_returns(stopped, t.entry or 0, len(closes) - 1)
    assert math.isfinite(last_close) and wiped == -1.0


def test_drawdown_from_the_entry_price() -> None:
    closes = _path([100.5, 99.9, 104.0])
    bars = _bars(closes)
    q = np.full(len(closes), 90.0)  # keep the dip above the outcome average
    outcome = mbt.label_outcome(bars, T0, 1.0, q=q)
    t = mbt.trade(bars, outcome, T0, len(closes) - 1, np.ones(len(closes)), np.ones(len(closes), dtype=bool))
    assert t.drawdown == pytest.approx(99.9 / 100.5 - 1)


# --- scoring ------------------------------------------------------------------------------------


def _events(n_per: int = 400, effect: float = 0.15, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for group, bump in (("G0", 0.0), ("G1a", effect), ("G1b", effect), ("G1c", 0.0), ("G2", effect / 2), ("G3", -effect)):
        for i in range(n_per):
            year = 2010 + i % 16
            p = 0.35 + bump
            rows.append({
                "code": f"{group}{i % 150}",
                "year": year,
                "group": group,
                "dist60": rng.normal(),
                "ret20": rng.normal(0, 0.1),
                "atrp": abs(rng.normal(0.03, 0.01)),
                "liq": rng.normal(15, 1),
                "y": int(rng.random() < p),
            })
    return pd.DataFrame(rows)


def test_weights_equal_duplicated_rows() -> None:
    rng = np.random.default_rng(3)
    x = rng.normal(size=(200, 2))
    y = (rng.random(200) < 1 / (1 + np.exp(-x[:, 0]))).astype(float)
    w = rng.integers(1, 3, 200).astype(float)
    a = mbt.fit_logistic(x, y, [True, True], w)
    b = mbt.fit_logistic(np.repeat(x, w.astype(int), axis=0), np.repeat(y, w.astype(int)), [True, True])
    np.testing.assert_allclose(a.coef, b.coef, atol=1e-8)


def test_dummies_are_not_standardised() -> None:
    x = np.array([[0.0, 1.0], [1.0, 0.0], [2.0, 1.0], [3.0, 0.0]])
    m = mbt.fit_logistic(x, [0, 1, 0, 1], [True, False])
    assert m.mean[1] == 0.0 and m.scale[1] == 1.0 and m.scale[0] > 0


def test_contrasts_find_the_planted_differences() -> None:
    est = mbt.contrasts(_events())
    assert est["P1"] > 0.08 and est["P3"] > 0.0 and est["P4"] < -0.08 and abs(est["P2"]) < 0.08


def test_bootstrap_is_seeded_and_returns_one_draw_per_round() -> None:
    events = _events(n_per=120)
    stat = lambda e, w: mbt.contrasts(e, ("P1",), w)["P1"]  # noqa: E731
    a = mbt.bootstrap(events, stat, rounds=5, seed=7)
    b = mbt.bootstrap(events, stat, rounds=5, seed=7)
    np.testing.assert_array_equal(a, b)
    assert len(a) == 5 and np.isfinite(a).all()


def test_interval_and_p_counts_missing_rounds_against_the_test() -> None:
    d = mbt.interval_and_p(np.r_[np.full(99, 0.05), -0.01])
    assert d.low < 0.05 <= d.high and d.p == pytest.approx(3 / 101) and d.enough
    d = mbt.interval_and_p(np.r_[np.full(90, 0.05), np.full(10, np.nan)])
    assert d.valid == 90 and not d.enough and d.p == pytest.approx(21 / 101)


def test_holm() -> None:
    assert mbt.holm([0.01, 0.04, 0.03, 0.005]) == [True, False, False, True]
    assert mbt.holm([0.001, 0.012, 0.02, 0.04]) == [True, True, True, True]


def test_verdict_table() -> None:
    assert mbt.verdict(False, True, 0.1, 0.1, 0.1, +1) == "undeterminable"
    assert mbt.verdict(True, True, 0.031, 0.02, 0.016, +1) == "helpful"
    assert mbt.verdict(True, True, 0.05, 0.02, 0.01, +1) == "no_difference"  # later half too small
    assert mbt.verdict(True, True, 0.02, 0.02, 0.02, +1) == "no_difference"  # under 3 pp
    assert mbt.verdict(True, False, 0.05, 0.05, 0.05, +1) == "no_difference"
    assert mbt.verdict(True, True, -0.04, -0.04, -0.04, +1) == "reverse"
    assert mbt.verdict(True, True, -0.04, -0.02, -0.02, -1) == "helpful"  # P4 points down
    assert mbt.overall("helpful", "undeterminable") == "supported"
    assert mbt.overall("no_difference", "undeterminable") == "undetermined"
    assert mbt.overall("reverse", "no_difference") == "not_supported"


def test_gate_thresholds() -> None:
    events = _events(n_per=400)
    assert mbt.comparison_gate(events, "P1")
    small = events.loc[~(events["group"].eq("G2") & (events.index % 2 == 0))]
    assert not mbt.comparison_gate(small, "P3")  # 200 G2 events


def test_half_split_and_interaction_run_on_both_halves() -> None:
    events = _events()
    early, late = mbt.half_split(events, "P1")
    assert early > 0 and late > 0
    events["elec"] = (events.index % 2).astype(float)
    assert math.isfinite(mbt.interaction(events, "P1", "elec"))


def test_interaction_recovers_a_planted_subgroup_difference() -> None:
    rng = np.random.default_rng(5)
    rows = []
    for i in range(6000):
        group = ("G0", "G1a")[i % 2]
        level = float((i // 2) % 2)
        p = 0.3 + (0.25 if group == "G1a" and level == 1 else 0.0)
        rows.append({
            "code": f"c{i % 300}",
            "year": int(rng.integers(2010, 2026)),
            "group": group,
            "dist60": rng.normal(),
            "ret20": rng.normal(),
            "atrp": 0.03,
            "liq": 15.0,
            "up": level,
            "y": int(rng.random() < p),
        })
    delta = mbt.interaction(pd.DataFrame(rows), "P1", "up")
    assert 0.18 < delta < 0.32


def test_indicator_ame() -> None:
    events = _events()
    events["w2"] = events["group"].isin(["G1a", "G1b"]).astype(float)
    assert mbt.indicator_ame(events, ["w2"], "w2") > 0.05


def test_rolling_brier_trains_on_labels_known_before_the_year(monkeypatch: pytest.MonkeyPatch) -> None:
    calendar = pd.bdate_range("2013-12-02", "2015-12-31")
    first_2015 = int(np.searchsorted(calendar.to_numpy(), np.datetime64("2015-01-01")))
    events = _events(n_per=60).assign(t0=0, label_day=0)
    events["t0"] = np.where(events.index % 2 == 0, 5, first_2015 + 3)
    # undecided events from late 2014 whose label (t0 + 120) lands in 2015 must not train the 2015 model
    late = events.index % 7 == 0
    events.loc[late, "t0"] = first_2015 - 10
    events["label_day"] = events["t0"] + np.where(late, 120, 10)
    monkeypatch.setattr(mbt, "BRIER_MIN_TRAIN", 10)
    table = mbt.rolling_brier(events, calendar, years=[2015]).set_index("year")
    expected = int((events["label_day"] < first_2015).sum())
    assert table.loc[2015, "train"] == expected
    assert table.loc[2015, "test"] == int((events["t0"] >= first_2015).sum())
    assert bool(table.loc[2015, "scored"])


def test_overlap_flags_sparse_cells_and_conserves_events() -> None:
    events = _events(n_per=50)
    o = mbt.overlap(events, ["G1a", "G1b"], ["G0"])
    assert 0 <= o.share <= 1 and o.flag is (o.share > 0.2)
    assert int(o.table.to_numpy().sum()) == 150


def test_overlap_with_constant_tied_or_one_sided_inputs() -> None:
    events = _events(n_per=50).assign(dist60=1.0)
    o = mbt.overlap(events, ["G1a"], ["G0"])
    assert o.table.index.get_level_values("q_dist").nunique() == 1 and int(o.table.to_numpy().sum()) == 100
    tied = _events(n_per=50)
    tied["ret20"] = np.round(tied["ret20"], 1)
    assert int(mbt.overlap(tied, ["G1a"], ["G0"]).table.to_numpy().sum()) == 100
    one_side = mbt.overlap(events.loc[events["group"].eq("G1a")], ["G1a"], ["G0"])
    assert one_side.share == 1.0 and one_side.flag is True
    empty = mbt.overlap(events.iloc[:0], ["G1a"], ["G0"])
    assert empty.flag is None and math.isnan(empty.share)


# --- review fixes: floating point, estimability, input contract ---------------------------------


def test_a_flat_non_integer_price_never_breaks_its_own_average() -> None:
    o = mbt.label_outcome(_bars([100.1] * 400), T0, 1.0)
    assert o.kind == "undecided"
    o = mbt.label_outcome(_bars([100.1] * 400), 250, 1.0)
    assert o.kind == "undecided"


def test_long_series_at_different_price_levels_stays_flat() -> None:
    closes = [5000.7] * 150 + [3.3] * 300
    o = mbt.label_outcome(_bars(closes), 300, 0.05)
    assert o.kind == "undecided"


def test_a_real_small_drop_still_breaks_the_average() -> None:
    closes = [100.1] * (T0 + 1) + [100.1 * (1 - 1e-6)] + [100.1] * 130
    o = mbt.label_outcome(_bars(closes), T0, 1.0)
    assert (o.kind, o.decision) == ("down", T0 + 1)


def test_a_close_exactly_at_a_non_integer_target_counts_as_up() -> None:
    assert 100.7 + 4 * 0.1 > 101.1  # the computed target lands one ulp above the decimal close
    closes = [100.7] * (T0 + 1) + [101.1] + [100.8] * 130
    o = mbt.label_outcome(_bars(closes), T0, 0.1)
    assert (o.kind, o.decision) == ("up", T0 + 1)


def test_a_valid_row_needs_finite_ohlc() -> None:
    c = np.full(5, 10.0)
    high = c + 0.1
    high[2] = np.nan
    with pytest.raises(ValueError, match="OHLC"):
        mbt.Bars(c.copy(), high, c - 0.1, c, np.zeros(5, dtype=np.int8))
    bars = mbt.Bars.from_arrays(c, high, c - 0.1, c)
    assert not bars.valid[2] and bars.status[2] == mbt.DAY_MISSING
    with pytest.raises(ValueError, match="OHLC"):
        mbt.Bars.from_arrays(c + 1.0, c + 0.1, c - 0.1, c, np.zeros(5))  # open above the high


def test_a_benchmark_without_a_finite_open_is_not_comparable() -> None:
    closes = _path([104.0])
    bars = _bars(closes)
    outcome = mbt.label_outcome(bars, T0, 1.0)
    bench = np.ones(len(closes))
    bench[T0 + 2] = np.nan
    t = mbt.trade(bars, outcome, T0, len(closes) - 1, bench, np.ones(len(closes), dtype=bool))
    assert not t.comparable and math.isnan(t.excess)


def test_volume_bands_match_bands_at() -> None:
    rng = np.random.default_rng(11)
    n = 160
    close = 50 + np.cumsum(rng.normal(0, 0.5, n))
    bars = vbp.StockBars(close + 0.5, close - 0.5, close, rng.uniform(1, 10, n))
    source = mbt.volume_bands(bars)
    for day in (120, 140, 159):
        below, above = vbp.bands_at(bars, day)
        view = source(day)
        assert view.below == (None if below is None else mbt.Zone(below.low, below.high))
        assert view.above == (None if above is None else mbt.Zone(above.low, above.high))


def test_a_missing_comparison_group_is_nan_not_extrapolated() -> None:
    events = _events()
    no_g0 = events.loc[events["group"].ne("G0")]
    est = mbt.contrasts(no_g0)
    assert math.isnan(est["P1"]) and math.isnan(est["P3"]) and math.isnan(est["P4"]) and math.isfinite(est["P2"])
    assert mbt.verdict(True, True, est["P1"], 0.05, 0.05, +1) == "undeterminable"


def test_a_half_without_g0_is_undeterminable() -> None:
    events = _events()
    events = events.loc[~(events["group"].eq("G0") & (events["year"] >= mbt.SPLIT_YEAR))]
    early, late = mbt.half_split(events, "P1")
    assert math.isfinite(early) and math.isnan(late)
    assert mbt.verdict(True, True, 0.1, early, late, +1) == "undeterminable"


def test_zero_weight_on_one_side_and_one_outcome_only_are_nan() -> None:
    events = _events(n_per=120)
    w = np.where(events["group"].eq("G0"), 0.0, 1.0)
    assert math.isnan(mbt.contrasts(events, ("P1",), w)["P1"])
    same = events.assign(y=1)
    assert all(math.isnan(v) for v in mbt.contrasts(same).values())
    assert math.isnan(mbt.indicator_ame(same.assign(w2=(same.index % 2).astype(float)), ["w2"], "w2"))


def test_too_few_estimable_rounds_is_undeterminable() -> None:
    draws = mbt.interval_and_p(np.r_[np.full(1800, 0.05), np.full(200, np.nan)])
    assert not draws.enough
    assert mbt.verdict(True, True, 0.05, 0.05, 0.05, +1, draws) == "undeterminable"
    assert mbt.verdict(True, True, 0.05, 0.05, 0.05, +1, mbt.interval_and_p(np.full(2000, 0.05))) == "helpful"


def test_bootstrap_rounds_that_cannot_be_estimated_are_nan() -> None:
    events = _events(n_per=40)
    events = events.loc[events["group"].isin(["G0", "G1a"])]
    events = events.assign(code=np.where(events["group"].eq("G0"), "only_g0", events["code"]))
    stat = lambda e, w: mbt.contrasts(e, ("P1",), w)["P1"]  # noqa: E731
    draws = mbt.bootstrap(events, stat, rounds=30, seed=3)
    assert np.isnan(draws).any() and np.isfinite(draws).any()  # rounds that miss the single G0 stock


def test_interaction_is_nan_when_a_level_lacks_a_side() -> None:
    events = _events()
    events["elec"] = np.where(events["group"].eq("G0"), 0.0, (events.index % 2).astype(float))
    assert math.isnan(mbt.interaction(events, "P1", "elec"))


def test_indicator_gate_and_halves() -> None:
    events = _events(n_per=400)
    events["w2"] = events["group"].isin(["G1a", "G1b"]).astype(float)
    assert mbt.indicator_gate(events, "w2")
    assert not mbt.indicator_gate(events.assign(w2=0.0), "w2")
    early, late = mbt.indicator_half_split(events, ["w2"], "w2")
    assert early > 0 and late > 0


def test_a_close_exactly_at_the_prior_high_keeps_the_line_and_the_next_day_breaks_it() -> None:
    closes = [100.0] * 70 + [101.0, 102.0]
    opens = list(closes)
    high = [101.0] * 70 + [101.0, 102.1]  # day 70 closes exactly at the 60-day high of 101
    low = [99.0] * 70 + [100.9, 101.9]
    bars = mbt.Bars.from_arrays(opens, high, low, closes)
    view = mbt.price_lines(bars)(70)
    assert view.above == mbt.Zone(101.0, 101.0) and view.below == mbt.Zone(99.0, 99.0)
    a = mbt.flag_a(bars, mbt.price_lines(bars), 71, k=1)
    assert (a.state, a.breakout) == ("A2", 71)


def test_a_close_exactly_at_the_prior_low_keeps_the_support_line() -> None:
    closes = [100.0] * 70 + [99.0]
    high = [101.0] * 70 + [99.1]
    low = [99.0] * 70 + [99.0]
    bars = mbt.Bars.from_arrays(closes, high, low, closes)
    assert mbt.price_lines(bars)(70).below == mbt.Zone(99.0, 99.0)


def test_bootstrap_skips_one_outcome_rounds_before_calling_the_statistic() -> None:
    events = pd.DataFrame({"code": ["a", "b"], "year": [2010, 2011], "y": [1, 0], "r": [0.1, 0.2]})
    calls: list[float] = []

    def stat(e: pd.DataFrame, w: np.ndarray) -> float:
        calls.append(float(w.sum()))
        if not (w[e["y"].to_numpy() == 1].sum() > 0 and w[e["y"].to_numpy() == 0].sum() > 0):
            raise AssertionError("called on a one-outcome round")
        return 0.0

    draws = mbt.bootstrap(events, stat, rounds=40, seed=1)
    assert np.isnan(draws).any() and len(calls) == int(np.isfinite(draws).sum())
    returns = mbt.bootstrap(events, lambda e, w: float(np.average(e["r"], weights=w)), rounds=40, seed=1, binary=False)
    assert np.isfinite(returns).sum() > np.isfinite(draws).sum()  # returns keep the one-outcome rounds


def test_a_fit_error_in_a_round_is_nan_and_zero_rounds_are_refused() -> None:
    events = pd.DataFrame({"code": ["a", "b"], "year": [2010, 2011], "y": [1, 0]})

    def boom(e: pd.DataFrame, w: np.ndarray) -> float:
        raise RuntimeError("logistic fit did not converge")

    assert np.isnan(mbt.bootstrap(events, boom, rounds=5)).all()
    with pytest.raises(ValueError):
        mbt.bootstrap(events, boom, rounds=0)
    assert not mbt.interval_and_p(np.array([])).enough
