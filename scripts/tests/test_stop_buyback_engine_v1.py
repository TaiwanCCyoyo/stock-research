"""Synthetic tests for the stop and buy-back engine; no market data is read."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import stop_buyback_engine_v1 as engine
from research_core.pattern_scan_flags_v1 import event_flags
from research_core.stop_buyback_engine_v1 import StockSeries

T0 = 100
PAD = 530  # sessions after t0 so the full t0+504 window exists


def build(
    moves: Sequence[float],
    *,
    opens: dict[int, float] | None = None,
    volumes: dict[int, float] | None = None,
    closes_nan: tuple[int, ...] = (),
    pad: int = PAD,
    lows: list[tuple[float, int]] | None = None,
    bottom: dict[int, float] | None = None,
    top: dict[int, float] | None = None,
    trust: dict[int, float] | None = None,
    covered_from: int | None = None,
    raw: dict[int, tuple[float, float, float, float]] | None = None,
    pre: dict[int, float] | None = None,
    highs: list[tuple[float, int]] | None = None,
    atr: float | None = None,
    support: float | None = None,
    resistance: float | None = None,
) -> StockSeries:
    """Flat 100 up to t0 (anchor 100), then ``moves`` (offsets 1..), then flat at the last value.

    Open defaults to the same day's close; ``opens``/``closes_nan`` are keyed by offset from t0."""
    tail = moves[-1] if moves else 100.0
    after = [*moves, *([tail] * (pad - len(moves)))] if False else list(moves) + [tail] * (pad - len(moves))
    close = np.array([100.0] * (T0 + 1) + after)
    for offset, value in (pre or {}).items():
        close[T0 + offset] = value
    for offset in closes_nan:
        close[T0 + offset] = np.nan
    n = len(close)
    open_ = close.copy()
    for offset, value in (opens or {}).items():
        open_[T0 + offset] = value
    volume = np.full(n, 1000.0)
    for offset, value in (volumes or {}).items():
        volume[T0 + offset] = value
    sma = {w: np.asarray(pd.Series(close).rolling(w, min_periods=w).mean()) for w in (5, 10, 20, 60)}
    raw_open, raw_high, raw_low, raw_close = (close.copy() for _ in range(4))
    for offset, (o, h, low, c) in (raw or {}).items():
        raw_open[T0 + offset], raw_high[T0 + offset], raw_low[T0 + offset], raw_close[T0 + offset] = o, h, low, c

    def at_t0(value: float | None) -> np.ndarray | None:
        if value is None:
            return None
        out = np.full(n, np.nan)
        out[T0] = value
        return out

    def column(values: dict[int, float] | None) -> np.ndarray | None:
        if values is None:
            return None
        out = np.full(n, np.nan)
        last = np.nan
        for index in range(n):
            last = values.get(index - T0, last)
            out[index] = last
        return out

    covered = None if covered_from is None else np.arange(n) >= T0 + covered_from
    trust_array = None
    if trust is not None:
        trust_array = np.full(n, np.nan)
        for offset, value in trust.items():
            trust_array[T0 + offset] = value
    return StockSeries(
        close=close, open=open_, volume=volume, sma5=sma[5], sma10=sma[10], sma20=sma[20], sma60=sma[60],
        raw_open=raw_open, raw_high=raw_high, raw_low=raw_low, raw_close=raw_close,
        trust_net=trust_array, institutional_covered=covered,
        bottom_structure_low=column(bottom), top_structure_high=column(top),
        low_price=np.array([p for p, _ in (lows or [])], dtype=float),
        low_confirmed=np.array([T0 + c for _, c in (lows or [])], dtype=np.int64),
        high_price=np.array([p for p, _ in (highs or [])], dtype=float),
        high_confirmed=np.array([T0 + c for _, c in (highs or [])], dtype=np.int64),
        atr14=None if atr is None else np.full(n, float(atr)),
        support_line=at_t0(support), resistance_line=at_t0(resistance),
    )  # fmt: skip


def off(day: int | None) -> int | None:
    return None if day is None else day - T0


# --- fixed percent, averages, trailing -----------------------------------------------------


@pytest.mark.parametrize(("stop", "signal"), [("S01", 3), ("S02", 5), ("S03", 7)])
def test_fixed_percent_stops_use_closes_and_fill_next_open(stop: str, signal: int) -> None:
    series = build([98, 94, 92, 91, 89, 86, 84], opens={signal + 1: 80.0 + signal})
    outcome = engine.evaluate_stop(series, T0, stop)
    assert (outcome.status, off(outcome.signal_day), off(outcome.fill_day)) == ("triggered", signal, signal + 1)
    assert outcome.fill_price == 80.0 + signal
    assert outcome.ret == pytest.approx((80.0 + signal) / 100 - 1)
    assert not outcome.delayed_fill and not outcome.possibly_locked


def test_only_first_trigger_is_recorded() -> None:
    series = build([92, 120, 90, 80])
    outcome = engine.evaluate_stop(series, T0, "S01")
    assert off(outcome.signal_day) == 1


def test_s04_s05_moving_average_breaks() -> None:
    month = build([110] * 10 + [100])
    assert off(engine.evaluate_stop(month, T0, "S04").signal_day) == 11
    quarter = build([130] * 30 + [105])
    assert off(engine.evaluate_stop(quarter, T0, "S05").signal_day) == 31


def test_s06_needs_three_consecutive_closes_after_t0() -> None:
    series = build([130] * 30 + [105, 125, 105, 105, 105])
    assert off(engine.evaluate_stop(series, T0, "S05").signal_day) == 31
    assert off(engine.evaluate_stop(series, T0, "S06").signal_day) == 35
    straight = build([130] * 30 + [105, 105, 105])
    assert off(engine.evaluate_stop(straight, T0, "S06").signal_day) == 33


def test_s08_close_below_close_twenty_sessions_earlier() -> None:
    series = build([100 + i for i in range(1, 31)] + [110])
    outcome = engine.evaluate_stop(series, T0, "S08")
    assert off(outcome.signal_day) == 31


@pytest.mark.parametrize(("stop", "level"), [("S10", 127.5), ("S11", 120.0), ("S12", 112.5)])
def test_trailing_stops_use_highest_close_since_t0(stop: str, level: float) -> None:
    series = build([150, 140, 128, 127, 121, 119, 113, 112])
    outcome = engine.evaluate_stop(series, T0, stop)
    closes = [150, 140, 128, 127, 121, 119, 113, 112]
    expected = next(i + 1 for i, c in enumerate(closes) if c <= level)
    assert off(outcome.signal_day) == expected


def test_trailing_stop_starts_from_anchor_high() -> None:
    assert off(engine.evaluate_stop(build([84]), T0, "S10").signal_day) == 1


# --- structure references -------------------------------------------------------------------


def test_s09_reference_is_the_structure_low_known_on_the_previous_day() -> None:
    series = build([100, 100, 94, 96], bottom={-1: 95.0})
    assert off(engine.evaluate_stop(series, T0, "S09").signal_day) == 3
    updated = build([100, 100, 100, 94, 94], bottom={-1: 95.0, 3: 90.0})
    assert engine.evaluate_stop(updated, T0, "S09").status == "not_triggered"  # reference lowered to 90
    late = build([100, 94, 96], bottom={2: 95.0})  # structure known only from offset 2 on
    assert engine.evaluate_stop(late, T0, "S09").status == "not_triggered"
    assert off(engine.evaluate_stop(build([100, 100, 94], bottom={2: 95.0}), T0, "S09").signal_day) == 3


def test_s09_without_any_structure_is_no_reference() -> None:
    assert engine.evaluate_stop(build([100, 80, 70]), T0, "S09").status == "no_reference"


def test_s13_uses_latest_confirmed_low_with_confirmation_lag() -> None:
    series = build([99, 98, 96, 96, 94], lows=[(95.0, -3), (97.0, 3)])
    # the offset-3 confirmation applies from offset 4; close 96 on offset 3 is tested against 95
    outcome = engine.evaluate_stop(series, T0, "S13")
    assert off(outcome.signal_day) == 4
    plain = build([99, 98, 94], lows=[(95.0, -3)])
    assert off(engine.evaluate_stop(plain, T0, "S13").signal_day) == 3


def test_s13_falls_back_to_highest_low_below_anchor_when_latest_is_not_below() -> None:
    lows = [(90.0, -30), (92.0, -20), (105.0, -5)]  # latest confirmed low 105 >= anchor -> reference 92
    held = build([95, 93, 92.5, 92.2], lows=lows)
    assert engine.evaluate_stop(held, T0, "S13").status == "not_triggered"
    broken = build([95, 91.5], lows=lows)
    assert off(engine.evaluate_stop(broken, T0, "S13").signal_day) == 2


def test_s13_no_low_below_anchor_is_no_reference() -> None:
    series = build([90, 80], lows=[(105.0, -5)])
    assert engine.evaluate_stop(series, T0, "S13").status == "no_reference"
    assert engine.evaluate_stop(build([90, 80]), T0, "S13").status == "no_reference"


def test_s13_fallback_matches_strength_flags_y3() -> None:
    index = pd.bdate_range("2020-01-01", periods=40)
    close = np.full(40, 100.0)
    frame = pd.DataFrame({"Close": close, "SMA20": close, "SMA60": close, "BBLower": close * 0.9}, index=index)
    rows = [("low", 5, 8, 90.0), ("low", 10, 14, 92.0), ("low", 15, 20, 105.0)]
    pivots = pd.DataFrame({
        "k": 1.5,
        "kind": [r[0] for r in rows],
        "extreme_index": [r[1] for r in rows],
        "confirmation_index": [r[2] for r in rows],
        "extreme_date": [index[r[1]] for r in rows],
        "confirmed_at": [index[r[2]] for r in rows],
        "price": [r[3] for r in rows],
    })
    t0 = 25
    assert event_flags(frame, pivots, t0).attrs["confirmed_support"] == 92.0
    series = StockSeries(
        close=close, open=close, volume=close, sma5=close, sma10=close, sma20=close, sma60=close,
        raw_open=close, raw_high=close, raw_low=close, raw_close=close,
        low_price=pivots["price"].to_numpy(), low_confirmed=pivots["confirmation_index"].to_numpy(),
    )  # fmt: skip
    reference = engine._s13_reference(series, t0, np.array([t0 + 1]))
    assert reference[0] == 92.0


# --- two-leg stops --------------------------------------------------------------------------


def two_leg_path() -> StockSeries:
    return build([110] * 10 + [108, 107, 107, 104], opens={12: 107.5, 15: 103.0}, trust={}, covered_from=-50)


def test_s07a_two_legs_exit_is_second_leg_and_loss_is_average() -> None:
    outcome = engine.evaluate_stop(two_leg_path(), T0, "S07a")
    assert outcome.status == "triggered"
    assert off(outcome.leg1_signal_day) == 11 and off(outcome.leg1_fill_day) == 12
    assert off(outcome.signal_day) == 14 and off(outcome.fill_day) == 15
    assert outcome.leg1_fill_price == 107.5 and outcome.fill_price == 103.0
    assert outcome.exit_price == pytest.approx(105.25)
    assert outcome.ret == pytest.approx(0.0525)


def test_s07b_trust_selling_shortens_the_second_leg() -> None:
    series = build([110] * 10 + [108, 107, 107, 104], trust={11: 5.0, 12: -5.0, 13: 5.0, 14: 5.0}, covered_from=-50)
    outcome = engine.evaluate_stop(series, T0, "S07b")
    assert outcome.status == "triggered"
    assert off(outcome.signal_day) == 12  # close 107 < SMA10 and trust net sell on offset 12
    no_sell = build([110] * 10 + [108, 107, 107, 104], trust={11: 5.0, 12: 5.0, 13: 5.0, 14: 5.0}, covered_from=-50)
    assert off(engine.evaluate_stop(no_sell, T0, "S07b").signal_day) == 14


def test_s07b_outside_institutional_coverage_is_not_applicable() -> None:
    outside = build([110] * 10 + [108, 107, 107, 104], trust={12: -5.0}, covered_from=5)
    assert engine.evaluate_stop(outside, T0, "S07b").status == "not_applicable"
    never = build([110] * 10 + [108, 107, 107, 104])
    assert engine.evaluate_stop(never, T0, "S07b").status == "not_applicable"
    rows = engine.event_rows(engine.evaluate_event(outside, T0, m2_state="not_high"), "e")
    assert {r["stop_status"] for r in rows if r["stop_id"] == "S07b"} == {"not_applicable"}


def test_s07b_missing_trust_inside_coverage_is_unknown_when_it_decides() -> None:
    series = build([110] * 10 + [108, 107, 107, 107, 110], covered_from=-50)  # trust missing, close>SMA20 stays
    series2 = engine.evaluate_stop(series, T0, "S07b")
    assert series2.status == "unknown" and off(series2.unknown_day) == 11


# --- fills ----------------------------------------------------------------------------------


def test_delayed_fill_and_unfillable() -> None:
    series = build([92] * 3, opens={2: np.nan, 3: np.nan})  # signal 1, open 2 and 3 missing -> fill 4
    outcome = engine.evaluate_stop(series, T0, "S01")
    assert off(outcome.fill_day) == 4 and outcome.delayed_fill
    missing = {i: np.nan for i in range(2, 7)}
    stuck = engine.evaluate_stop(build([92] * 8, opens=missing), T0, "S01")
    assert stuck.status == "unknown" and stuck.reason == "unfillable:no_fill_within_5"
    assert off(stuck.unknown_day) == 1


def test_locked_down_fill_is_flagged_and_alternative_is_next_unlocked_open() -> None:
    raw = {1: (100.0, 100.0, 100.0, 100.0), 2: (90.0, 90.0, 90.0, 90.0)}  # -10% flat bar on the fill day
    series = build([92, 90, 90, 89], opens={2: 90.0, 3: 89.5}, raw=raw)
    outcome = engine.evaluate_stop(series, T0, "S01")
    assert off(outcome.fill_day) == 2 and outcome.possibly_locked
    assert outcome.ret == pytest.approx(0.90 - 1)
    assert outcome.ret_unlocked == pytest.approx(0.895 - 1)


def test_unlocked_fill_when_not_a_limit_down_move() -> None:
    raw = {2: (95.0, 95.0, 95.0, 95.0)}  # flat bar but only -5% from the previous raw close
    series = build([92, 95, 95], raw=raw)
    assert not engine.evaluate_stop(series, T0, "S01").possibly_locked


def test_missing_price_before_trigger_is_unknown() -> None:
    series = build([99, 98, 92], closes_nan=(2,))
    outcome = engine.evaluate_stop(series, T0, "S01")
    assert outcome.status == "unknown" and off(outcome.unknown_day) == 2
    after = build([92, 98, 98], closes_nan=(2,))
    assert engine.evaluate_stop(after, T0, "S01").status == "triggered"


def test_censored_when_calendar_is_short() -> None:
    series = build([100, 100], pad=20)
    assert engine.evaluate_stop(series, T0, "S01").status == "censored"


# --- fill-clock classification (M8) -----------------------------------------------------------


DAY_2 = 10


def classify(series: StockSeries, stop: str = "S01", day_2: int | None = DAY_2) -> dict:
    outcome = engine.evaluate_stop(series, T0, stop, None if day_2 is None else T0 + day_2)
    return engine.classify_stop(outcome, T0, None if day_2 is None else T0 + day_2, None if day_2 is not None else "not_high")


def test_kill_when_fill_on_or_before_day_2() -> None:
    cls = classify(build([100] * 8 + [92, 92, 92]))  # signal 9, fill 10 == day_2
    assert cls["kill"] is True and cls["exit_cat"] == "before_2x" and cls["signal_before_2x"] is True


def test_signal_on_day_2_is_not_a_kill() -> None:
    cls = classify(build([100] * 9 + [92, 92]))  # signal 10 == day_2, fill 11
    assert cls["kill"] is False and cls["retained"] is True
    assert cls["exit_cat"] == "after_2x" and cls["signal_before_2x"] is False


def test_delayed_fill_crossing_day_2_is_not_a_kill_but_signal_was_early() -> None:
    cls = classify(build([100] * 8 + [92, 92, 92], opens={10: np.nan}))  # signal 9, fill 11
    assert cls["kill"] is False and cls["retained"] is True and cls["signal_before_2x"] is True
    assert cls["exit_cat"] == "after_2x"


def test_fill_after_window_is_no_exit_but_signal_in_window() -> None:
    moves = [100] * 502 + [92] * 30
    series = build(moves, opens={504: np.nan, 503: np.nan})  # signal 503, fills at 505
    outcome = engine.evaluate_stop(series, T0, "S01")
    assert off(outcome.signal_day) == 503 and off(outcome.fill_day) == 505
    cls = engine.classify_stop(outcome, T0, None, "not_high")
    assert cls["retained"] is True and cls["exit_cat"] == "no_exit" and cls["in_window"] is False
    on_edge = engine.classify_stop(engine.evaluate_stop(build([100] * 502 + [92] * 30), T0, "S01"), T0, None, "not_high")
    assert on_edge["exit_cat"] == "exit_no_2x" and on_edge["retained"] is False  # signal 503, fill 504


def test_non_high_event_exit_in_window() -> None:
    cls = classify(build([92, 92]), day_2=None)
    assert cls["exit_cat"] == "exit_no_2x" and cls["kill"] is None and cls["retained"] is False


def test_no_trigger_high_event_is_retained() -> None:
    cls = classify(build([101, 102] * 3))
    assert cls["kill"] is False and cls["retained"] is True and cls["exit_cat"] == "no_exit"


def test_unknown_after_day_2_cannot_be_a_kill_but_before_is_unknown() -> None:
    late = classify(build([100] * 11 + [90], closes_nan=(12,)))
    assert late["kill"] is False and late["retained"] is True
    after = classify(build([100] * 10 + [100, 100, 90], closes_nan=(11,)))
    assert after["kill"] is False and after["signal_before_2x"] is False
    before = classify(build([100, 100, 90], closes_nan=(2,)))
    assert before["kill"] is None and before["retained"] is None and before["exit_cat"] == "unknown"


def test_two_leg_kill_uses_second_leg() -> None:
    series = two_leg_path()
    early = engine.evaluate_stop(series, T0, "S07a", T0 + 13)
    cls = engine.classify_stop(early, T0, T0 + 13)  # leg1 fills 12 <= 13, leg2 fills 15 > 13
    assert cls["kill"] is False
    assert early.leg1_fill_day is not None and early.leg1_fill_day <= T0 + 13
    late = engine.classify_stop(early, T0, T0 + 15)
    assert late["kill"] is True


# --- buy-backs --------------------------------------------------------------------------------


def stopped(series: StockSeries, stop: str = "S01") -> engine.StopOutcome:
    outcome = engine.evaluate_stop(series, T0, stop)
    assert outcome.status == "triggered"
    return outcome


def test_k1_needs_volume_and_close_above_month_line_within_three_sessions() -> None:
    moves = [92, 92, 101, 101, 101, 101]  # signal 1, fill 2, recovery above SMA20 (~99.6) on offset 3
    series = build(moves, volumes={3: 2000.0})
    stop = stopped(series)
    bb = engine.evaluate_buyback(series, "K1", stop)
    assert bb.status == "found" and off(bb.signal_day) == 3 and off(bb.fill_day) == 4
    assert bb.extra_cost == pytest.approx(series.open[T0 + 4] / stop.exit_price - 1)
    weak = engine.evaluate_buyback(build(moves, volumes={3: 1400.0}), "K1", stop)
    assert weak.status == "not_found"
    late = engine.evaluate_buyback(build(moves, volumes={5: 2000.0}), "K1", stop)
    assert late.status == "not_found"  # f..f+2 = offsets 2..4 only


def test_k2_window_is_anchored_at_signal_day_not_fill_day() -> None:
    pre = {-18: 120.0}  # offset s-19 with s = t0+1 is t0-18
    moves = [92] + [92] * 6 + [119] + [119] * 5
    series = build(moves, pre=pre)
    stop = stopped(series)
    assert off(stop.signal_day) == 1
    assert engine.evaluate_buyback(series, "K2", stop).status == "not_found"  # 119 < 120 in s-19..s
    higher = build([92] * 7 + [121] * 5, pre=pre)
    found = engine.evaluate_buyback(higher, "K2", stopped(higher))
    assert found.status == "found" and off(found.signal_day) == 8
    # a 120 one day earlier (s-20) is outside the window
    outside = build([92] * 7 + [119] * 5, pre={-19: 120.0})
    assert engine.evaluate_buyback(outside, "K2", stopped(outside)).status == "found"


def test_k2_and_k3_sixty_session_limit() -> None:
    reach = build([92] * 61 + [121] * 4, pre={-18: 120.0})  # f = 2; window offsets 2..61
    stop = stopped(reach)
    assert engine.evaluate_buyback(reach, "K2", stop).status == "not_found"
    inside = build([92] * 60 + [121] * 4, pre={-18: 120.0})
    assert engine.evaluate_buyback(inside, "K2", stopped(inside)).signal_day == T0 + 61


def test_k3_breaks_latest_confirmed_top_structure() -> None:
    series = build([92, 92, 92, 106, 106], top={-5: 105.0})
    bb = engine.evaluate_buyback(series, "K3", stopped(series))
    assert bb.status == "found" and off(bb.signal_day) == 4
    same_day = build([92, 92, 92, 106, 106], top={4: 105.0})  # structure known only at offset 4
    assert off(engine.evaluate_buyback(same_day, "K3", stopped(same_day)).signal_day) == 5
    none = build([92, 92, 92, 106])
    assert engine.evaluate_buyback(none, "K3", stopped(none)).status == "not_found"


def test_buyback_unknown_when_price_missing_and_unfillable() -> None:
    series = build([92, 92, 92, 92, 106], top={-5: 105.0}, closes_nan=(3,))
    assert engine.evaluate_buyback(series, "K3", stopped(series)).status == "unknown"
    blocked = build([92, 92, 106, 106], top={-5: 105.0}, opens={i: np.nan for i in range(4, 12)})
    bb = engine.evaluate_buyback(blocked, "K3", stopped(blocked))
    assert bb.status == "unknown" and bb.reason == "unfillable:no_fill_within_5"


def test_rescue_is_buyback_fill_on_or_before_day_2() -> None:
    series = build([92, 92, 92, 106, 106] + [106] * 20, top={-5: 105.0})
    stop = stopped(series)
    bb = engine.evaluate_buyback(series, "K3", stop)  # signal 4, fill 5
    assert off(bb.fill_day) == 5
    on_time = engine.classify_stop(stop, T0, T0 + 5)
    assert on_time["kill"] is True and engine.classify_buyback(bb, on_time, T0 + 5)["rescued"] is True
    too_late = engine.classify_stop(stop, T0, T0 + 4)
    assert engine.classify_buyback(bb, too_late, T0 + 4)["rescued"] is False
    assert engine.classify_buyback(None, on_time, T0 + 5)["rescued"] is False


def test_extra_cost_for_two_leg_uses_average_exit_price() -> None:
    recovered = build([110] * 10 + [108, 107, 107, 104, 104, 112, 112], opens={15: 103.0, 17: 111.0}, volumes={16: 2000.0}, covered_from=-50)
    stop = engine.evaluate_stop(recovered, T0, "S07a")
    bb = engine.evaluate_buyback(recovered, "K1", stop)
    assert bb.status == "found" and off(bb.fill_day) == 17
    assert stop.exit_price is not None
    assert bb.extra_cost == pytest.approx(111.0 / stop.exit_price - 1)


# --- aggregation, bounds, frontier, selector ----------------------------------------------------


def row(**kwargs: object) -> dict[str, object]:
    base: dict[str, object] = {column: None for column in engine.ROW_COLUMNS}
    base.update(
        event_id=0,
        stop_id="S01",
        m2_state="high",
        buyback_id="none",
        stop_status="triggered",
        is_high=True,
        delayed_fill=False,
        possibly_locked=False,
        bb_status="none_requested",
    )
    base.update(kwargs)
    return base


def test_aggregation_rates_and_bounds_with_unknowns() -> None:
    rows = [
        row(kill=True, retained=False, exit_cat="before_2x", signal_before_2x=True, captured=False, net_killed=True, in_window=True, stop_ret=-0.1),
        row(kill=False, retained=True, exit_cat="after_2x", signal_before_2x=False, captured=True, net_killed=False, in_window=True, stop_ret=-0.2),
        row(stop_status="unknown", kill=None, retained=None, exit_cat="unknown", captured=None, net_killed=None),
        row(is_high=False, retained=False, exit_cat="exit_no_2x", in_window=True, stop_ret=-0.3),
        row(is_high=False, stop_status="not_triggered", retained=True, exit_cat="no_exit"),
        row(stop_status="no_reference"),
    ]
    out = engine.summarize_group(pd.DataFrame(rows))
    assert out["n_events"] == 5 and out["n_no_reference"] == 1 and out["n_unknown"] == 1 and out["n_high"] == 3
    assert (out["kill_rate"], out["kill_rate_lo"], out["kill_rate_hi"]) == (0.5, pytest.approx(1 / 3), pytest.approx(2 / 3))
    assert out["retention_rate_lo"] == pytest.approx(2 / 5) and out["retention_rate_hi"] == pytest.approx(3 / 5)
    assert out["retained_high_rate"] == pytest.approx(0.5)
    assert out["retained_high_rate_lo"] == pytest.approx(1 / 2) and out["retained_high_rate_hi"] == pytest.approx(2 / 3)
    assert out["captured_rate_lo"] == pytest.approx(1 / 5) and out["captured_rate_hi"] == pytest.approx(2 / 5)
    assert out["net_kill_rate"] == pytest.approx(0.5)
    assert out["signal_before_2x_rate"] == pytest.approx(0.5) and out["signal_before_2x_rate_hi"] == pytest.approx(2 / 3)
    assert out["ret_mean"] == pytest.approx(-0.2) and out["n_exit_no_2x"] == 1 and out["n_no_exit"] == 1


def test_zero_denominators_are_null_not_zero() -> None:
    out = engine.summarize_group(pd.DataFrame([row(is_high=False, stop_status="not_triggered", retained=True, exit_cat="no_exit")]))
    assert out["kill_rate"] is None and out["net_kill_rate"] is None and out["rescue_rate"] is None
    assert out["buyback_on_non_high_share"] is None and out["ret_mean"] is None
    empty = engine.summarize_group(pd.DataFrame([row(stop_status="no_reference")]))
    assert empty["n_events"] == 0 and empty["trigger_rate"] is None


def test_rescue_extra_cost_and_non_high_buyback_share() -> None:
    rows = [
        row(buyback_id="K1", kill=True, rescued=True, captured=True, net_killed=False, bb_status="found", extra_cost=0.05),
        row(buyback_id="K1", kill=True, rescued=False, captured=False, net_killed=True, bb_status="not_found"),
        row(buyback_id="K1", kill=True, rescued=None, captured=None, net_killed=None, bb_status="unknown"),
        row(buyback_id="K1", is_high=False, bb_status="found", extra_cost=0.15),
    ]
    out = engine.summarize_group(pd.DataFrame(rows))
    assert out["n_rescued"] == 1 and out["n_killed"] == 3
    assert out["rescue_rate"] == pytest.approx(0.5)
    assert out["rescue_rate_lo"] == pytest.approx(1 / 3) and out["rescue_rate_hi"] == pytest.approx(2 / 3)
    assert out["net_kill_rate_lo"] == pytest.approx(1 / 3) and out["net_kill_rate_hi"] == pytest.approx(2 / 3)
    assert out["extra_cost_mean"] == pytest.approx(0.10) and out["buyback_on_non_high_share"] == pytest.approx(0.5)
    assert out["n_buyback_unknown"] == 1


def test_event_rows_end_to_end_with_unknown_bounds() -> None:
    known = engine.evaluate_event(build([92, 92, 92, 106, 106], top={-5: 105.0}), T0, T0 + 5, stop_ids=("S01",))
    unknown = engine.evaluate_event(build([99, 98, 92], closes_nan=(2,)), T0, T0 + 5, stop_ids=("S01",))
    rows = pd.DataFrame(engine.event_rows(known, 1) + engine.event_rows(unknown, 2))
    summary = engine.summarize(rows)
    none = summary.loc[summary["buyback_id"] == "none"].iloc[0]
    assert none["kill_rate_lo"] == pytest.approx(0.5) and none["kill_rate_hi"] == pytest.approx(1.0)
    k3 = summary.loc[summary["buyback_id"] == "K3"].iloc[0]
    assert k3["n_rescued"] == 1 and k3["net_kill_rate_lo"] == pytest.approx(0.0) and k3["net_kill_rate_hi"] == pytest.approx(0.5)
    assert set(rows["buyback_id"]) == {"none", "K1", "K2", "K3"}


def make_summary(points: list[tuple[str, str, float | None, float | None]]) -> pd.DataFrame:
    return pd.DataFrame([
        {
            "stop_id": s,
            "buyback_id": b,
            "n_events": 10,
            "n_high": 5,
            "net_kill_rate": x,
            "net_kill_rate_lo": x,
            "net_kill_rate_hi": x,
            "ret_mean": y,
            "ret_median": y,
            "ret_p10": y,
        }
        for s, b, x, y in points
    ])


def test_frontier_marks_non_dominated_and_excludes_s07b() -> None:
    summary = make_summary([
        ("S01", "none", 0.5, -0.07),
        ("S04", "none", 0.3, -0.10),
        ("S05", "none", 0.6, -0.12),
        ("S07b", "none", 0.0, -0.01),
        ("S10", "none", None, -0.1),
        ("S11", "K1", 0.3, -0.10),
    ])
    table = engine.frontier_table(summary).set_index(["stop_id", "buyback_id"])
    assert table.loc[("S01", "none"), "on_frontier"] and table.loc[("S04", "none"), "on_frontier"]
    assert not table.loc[("S05", "none"), "on_frontier"]
    assert not table.loc[("S07b", "none"), "eligible"] and not table.loc[("S10", "none"), "eligible"]
    assert table.loc[("S11", "K1"), "on_frontier"]  # exact ties do not dominate each other


def test_select_best_uses_signed_loss_floor_and_tie_breaks_on_mean_return() -> None:
    summary = make_summary([("S01", "none", 0.30, -0.12), ("S02", "K1", 0.30, -0.08), ("S03", "none", 0.20, -0.25), ("S04", "none", 0.45, -0.02)])
    table = engine.frontier_table(summary)
    best = engine.select_best(table, kill_line=0.35, loss_floor=-0.15)
    assert best["verdict"] == "established" and (best["best"]["stop_id"], best["best"]["buyback_id"]) == ("S02", "K1")
    strict = engine.select_best(table, kill_line=0.25, loss_floor=-0.15)
    assert strict["verdict"] == "not_established"
    nothing = engine.select_best(table, kill_line=0.5, loss_floor=0.05)
    assert nothing["verdict"] == "not_established" and nothing["best"] is None


def test_worst_case_robustness_line_does_not_change_selection() -> None:
    summary = make_summary([("S01", "none", 0.10, -0.05), ("S02", "none", 0.20, -0.04)])
    summary.loc[0, "net_kill_rate_hi"] = 0.40  # S01 has many unknowns; S02 is certain
    table = engine.frontier_table(summary)
    result = engine.select_best(table, kill_line=0.30, loss_floor=-0.10)
    assert (result["best"]["stop_id"], result["verdict"]) == ("S01", "established")
    assert result["worst_case"]["stop_id"] == "S02" and result["worst_case"]["verdict"] == "established"
    assert result["worst_case_changes_selection"] is True
    stable = engine.select_best(engine.frontier_table(make_summary([("S01", "none", 0.10, -0.05)])), kill_line=0.30, loss_floor=-0.10)
    assert stable["worst_case_changes_selection"] is False


def test_frontier_only_mode_never_classifies() -> None:
    table = engine.frontier_table(make_summary([("S01", "none", 0.1, -0.05)]))
    cases = [(True, 0.5, -0.5), (False, 0.5, None), (False, None, -0.5), (False, None, None)]
    for only, kill_line, floor in cases:
        result = engine.select_best(table, frontier_only=only, kill_line=kill_line, loss_floor=floor)
        assert result["verdict"] == "unclassified" and result["best"] is None


def test_validation_errors() -> None:
    series = build([100])
    with pytest.raises(ValueError):
        engine.evaluate_stop(series, T0, "S99")
    with pytest.raises(ValueError):
        engine.evaluate_stop(series, T0, "S01", T0 + 600)
    with pytest.raises(ValueError):
        engine.evaluate_buyback(series, "K1", engine.StopOutcome("S01", "not_triggered"))


# --- review fixes: explicit M2 state, window boundary, buy-back status ---------------------------


def test_day_2_none_alone_is_rejected_and_state_must_match_day_2() -> None:
    series = build([92, 92])
    with pytest.raises(ValueError):
        engine.evaluate_event(series, T0, stop_ids=("S01",))
    with pytest.raises(ValueError):
        engine.evaluate_event(series, T0, T0 + 5, m2_state="unknown", stop_ids=("S01",))
    with pytest.raises(ValueError):
        engine.evaluate_event(series, T0, None, m2_state="high", stop_ids=("S01",))
    with pytest.raises(ValueError):
        engine.evaluate_event(series, T0, None, m2_state="bogus", stop_ids=("S01",))


def test_m2_unknown_event_with_filled_exit_and_buyback_stays_out_of_formal_denominators() -> None:
    # exit and buy-back both fill, but the M2 label is unknown: it must not become a known not-high event
    series = build([92, 92, 92, 106, 106], top={-5: 105.0})
    unknown = engine.evaluate_event(series, T0, None, m2_state="unknown", stop_ids=("S01",))
    assert unknown.stops["S01"].status == "triggered" and unknown.buybacks[("S01", "K3")].status == "found"
    censored = engine.evaluate_event(series, T0, None, m2_state="censored", stop_ids=("S01",))
    high = engine.evaluate_event(series, T0, T0 + 8, m2_state="high", stop_ids=("S01",))
    rows = pd.DataFrame(engine.event_rows(unknown, 1) + engine.event_rows(censored, 2) + engine.event_rows(high, 3))
    assert set(rows.loc[rows["event_id"] == 1, "m2_state"]) == {"unknown"}
    assert rows.loc[rows["event_id"] == 1, "is_high"].isna().all()
    summary = engine.summarize(rows)
    k3 = summary.loc[summary["buyback_id"] == "K3"].iloc[0]
    assert (k3["n_m2_unknown"], k3["n_m2_censored"]) == (1, 1)
    assert k3["n_events"] == 1 and k3["n_high"] == 1 and k3["n_buyback"] == 1  # only the known high event counts
    assert k3["buyback_on_non_high_share"] == 0.0 and k3["n_rescued"] == 1


def test_window_boundary_exit_after_window_does_not_produce_formal_buyback() -> None:
    # signal on day 504 (close below the 7% line), exit fill 505 (outside), buy-back signal 505 / fill 506
    moves = [100] * 503 + [92, 120, 120, 120]
    series = build(moves, top={-5: 105.0})
    evaluation = engine.evaluate_event(series, T0, None, m2_state="not_high", stop_ids=("S01",), buyback_ids=("K3",))
    stop = evaluation.stops["S01"]
    assert (off(stop.signal_day), off(stop.fill_day)) == (504, 505)
    bb = evaluation.buybacks[("S01", "K3")]
    assert bb.status == "found" and off(bb.fill_day) == 506
    rows = pd.DataFrame(engine.event_rows(evaluation, "edge"))
    k3 = rows.loc[rows["buyback_id"] == "K3"].iloc[0]
    assert k3["exit_cat"] == "no_exit" and not k3["in_window"] and k3["bb_status"] == "out_of_window_exit"
    assert pd.isna(k3["extra_cost"]) and k3["bb_diag_status"] == "found" and pd.notna(k3["bb_diag_extra_cost"])
    out = engine.summarize(rows).query("buyback_id == 'K3'").iloc[0]
    assert out["n_buyback"] == 0 and out["n_buyback_diag_out_of_window"] == 1 and out["extra_cost_mean"] is None
    assert out["n_no_exit"] == 1 and out["buyback_on_non_high_share"] is None


def test_exit_in_window_but_buyback_fill_after_window_is_diagnostic_only() -> None:
    # signal 502, exit 503 (in window); buy-back signal 504, fill 505 (outside)
    moves = [100] * 501 + [92, 92, 120, 120, 120, 120]
    series = build(moves, top={-5: 105.0})
    evaluation = engine.evaluate_event(series, T0, None, m2_state="not_high", stop_ids=("S01",), buyback_ids=("K3",))
    assert off(evaluation.stops["S01"].fill_day) == 503 and off(evaluation.buybacks[("S01", "K3")].fill_day) == 505
    k3 = pd.DataFrame(engine.event_rows(evaluation, 1)).query("buyback_id == 'K3'").iloc[0]
    assert k3["exit_cat"] == "exit_no_2x" and k3["bb_status"] == "found_after_window" and pd.isna(k3["extra_cost"])
    out = engine.summarize(pd.DataFrame([k3.to_dict()])).iloc[0]
    assert out["n_buyback"] == 0 and out["n_buyback_diag_out_of_window"] == 1 and out["n_exit_no_2x"] == 1


def test_buyback_status_separates_not_run_no_signal_and_data_ended() -> None:
    complete = build([92, 92, 92, 92])  # window complete, no K1 signal (volume flat)
    ended = build([92, 92, 92], pad=3)  # series stops before the 60-session K2 window closes
    run_only_k1 = engine.evaluate_event(complete, T0, T0 + 8, m2_state="high", stop_ids=("S01",), buyback_ids=("K1",))
    status = {r["buyback_id"]: r["bb_status"] for r in engine.event_rows(run_only_k1, 1)}
    assert status["K1"] == "not_found" and status["K2"] == "not_run" and status["K3"] == "not_run"
    not_run = [r for r in engine.event_rows(run_only_k1, 1) if r["buyback_id"] == "K2"][0]
    assert not_run["kill"] is True and not_run["rescued"] is None and not_run["net_killed"] is None
    short = engine.evaluate_event(ended, T0, T0 + 8, m2_state="high", stop_ids=("S01",), buyback_ids=("K2",))
    assert short.buybacks[("S01", "K2")].status == "data_ended"
    rows = pd.DataFrame(engine.event_rows(short, 1))
    out = engine.summarize(rows).query("buyback_id == 'K2'").iloc[0]
    assert out["n_buyback_data_ended"] == 1 and out["n_buyback_not_found"] == 0 and out["n_buyback"] == 0


def test_formal_trigger_rate_excludes_cross_boundary_signal() -> None:
    # signal on day 504, fill on 505: raw signal counts it, the formal trigger rate must not
    moves = [100] * 503 + [92, 120, 120, 120]
    series = build(moves, top={-5: 105.0})
    evaluation = engine.evaluate_event(series, T0, None, m2_state="not_high", stop_ids=("S01",), buyback_ids=("K3",))
    assert evaluation.stops["S01"].status == "triggered"
    rows = pd.DataFrame(engine.event_rows(evaluation, "edge"))
    out = engine.summarize(rows).query("buyback_id == 'none'").iloc[0]
    assert out["trigger_rate"] == 0.0 and out["signal_rate_raw"] == 1.0
    inside = pd.DataFrame([row(is_high=False, in_window=True, retained=False, exit_cat="exit_no_2x", m2_state="not_high")])
    both = engine.summarize_group(pd.concat([pd.DataFrame(rows).query("buyback_id == 'none'"), inside]))
    assert both["trigger_rate"] == 0.5 and both["signal_rate_raw"] == 1.0


def test_summarize_requires_valid_m2_state_column() -> None:
    rows = pd.DataFrame([row(kill=False, retained=True, exit_cat="no_exit")])
    with pytest.raises(ValueError, match="m2_state"):
        engine.summarize(rows.drop(columns=["m2_state"]))
    with pytest.raises(ValueError, match="m2_state"):
        engine.summarize_group(rows.drop(columns=["m2_state"]))
    with pytest.raises(ValueError, match="invalid m2_state"):
        engine.summarize(rows.assign(m2_state="bogus"))
    with pytest.raises(ValueError, match="invalid m2_state"):
        engine.summarize(rows.assign(m2_state=None))


def test_event_evaluation_requires_m2_state() -> None:
    with pytest.raises(TypeError):
        engine.EventEvaluation(T0, None, {}, {})  # type: ignore[call-arg]


# --- confirmation lines and holding modes (M6b) --------------------------------------------


def confirmation(series: StockSeries, conf_id: str) -> engine.ConfirmationOutcome:
    return engine.evaluate_confirmation(series, T0, conf_id)


def combo(series: StockSeries, stop_id: str, conf_id: str, mode: str) -> engine.ConfirmedStop:
    base = engine.evaluate_stop(series, T0, stop_id)
    return engine.apply_confirmation(series, T0, base, confirmation(series, conf_id), mode)


def test_t1_breaks_latest_pivot_high_known_at_t0() -> None:
    series = build([102, 104, 106, 99], highs=[(103.0, -10), (105.0, -5)])
    outcome = confirmation(series, "T1")
    assert (outcome.status, off(outcome.day)) == ("confirmed", 3)  # 105 is the latest; 103 is not used


def test_t1_without_prior_pivot_high_is_no_reference_even_if_a_pivot_confirms_later() -> None:
    series = build([102, 104, 106], highs=[(101.0, 2)])
    assert confirmation(series, "T1").status == "no_reference"
    wrapped = combo(series, "S01", "T1", "BE")
    assert wrapped.outcome.status == "no_reference" and wrapped.conf_status == "no_reference"


def test_t1_ignores_pivot_confirmed_after_t0_as_reference() -> None:
    # reference at t0 is 98; the later 150 pivot must not raise the bar: a close of 99 confirms on day 1
    series = build([99, 99], highs=[(98.0, -3), (150.0, 2)])
    outcome = confirmation(series, "T1")
    assert (outcome.status, off(outcome.day)) == ("confirmed", 1)


def test_t2_needs_new_high_and_new_low_confirmed_after_t0_against_t0_references() -> None:
    highs = [(112.0, -3), (111.0, 1), (125.0, 3)]  # 111 is not above the t0 reference 112; 125 is
    lows = [(90.0, -8), (89.0, 5), (95.0, 9)]  # 89 is not above 90; 95 is
    outcome = confirmation(build([100], highs=highs, lows=lows), "T2")
    assert (outcome.status, off(outcome.day)) == ("confirmed", 9)  # later of 3 and 9


def test_t2_compares_against_t0_references_not_against_later_pivots() -> None:
    highs = [(112.0, -3), (130.0, 2), (125.0, 3)]  # 130 qualifies on day 2; 125 < 130 does not change that
    lows = [(90.0, -8), (95.0, 1)]
    outcome = confirmation(build([100], highs=highs, lows=lows), "T2")
    assert (outcome.status, off(outcome.day)) == ("confirmed", 2)
    # a pivot confirmed before t0 is never "new"
    old = confirmation(build([100], highs=[(112.0, -3), (150.0, -1)], lows=[(90.0, -8), (95.0, 4)]), "T2")
    assert old.status == "not_confirmed"


def test_t2_missing_reference_or_missing_side_is_handled() -> None:
    assert confirmation(build([100], highs=[(130.0, 2)], lows=[(90.0, -8), (95.0, 1)]), "T2").status == "no_reference"
    assert confirmation(build([100], highs=[(112.0, -3), (130.0, 2)], lows=[(90.0, -8)]), "T2").status == "not_confirmed"


def test_t3_two_atr_above_anchor_inclusive_and_missing_atr_is_no_reference() -> None:
    outcome = confirmation(build([105, 109, 110, 130], atr=5.0), "T3")
    assert (outcome.status, off(outcome.day)) == ("confirmed", 3)
    assert confirmation(build([105, 109], atr=5.0), "T3").status == "not_confirmed"
    assert confirmation(build([105, 130]), "T3").status == "no_reference"


def test_t4_needs_three_consecutive_rises_of_sma20_and_close_above_it() -> None:
    assert off(confirmation(build([101, 102, 103]), "T4").day) == 3
    # day 3 leaves the average flat (100 replaces 100): the three rises must be consecutive
    outcome = confirmation(build([101, 102, 100, 101]), "T4")
    assert (outcome.status, off(outcome.day)) == ("confirmed", 6)
    assert confirmation(build([100] * 5), "T4").status == "not_confirmed"
    # rising line but close below it
    below = build([101, 102, 103, 90])
    assert off(confirmation(below, "T4").day) == 3


def test_t5_needs_new_20_day_closing_high_on_volume() -> None:
    assert off(confirmation(build([101], volumes={1: 1500.0}), "T5").day) == 1  # exactly 1.5x
    assert confirmation(build([101], volumes={1: 1499.0}), "T5").status == "not_confirmed"
    assert confirmation(build([99, 99], volumes={1: 5000.0}), "T5").status == "not_confirmed"  # not a new high
    assert off(confirmation(build([101, 105], volumes={2: 5000.0}), "T5").day) == 2


def test_t5_missing_history_is_unknown() -> None:
    series = build([101, 99], volumes={1: float("nan")})
    outcome = confirmation(series, "T5")
    assert (outcome.status, off(outcome.unknown_day)) == ("unknown", 1)


def test_confirmation_starts_at_t0_plus_one() -> None:
    # t0's own close (100) is above the reference 95, but evaluation begins at t0+1
    outcome = confirmation(build([100, 100], highs=[(95.0, -3)]), "T1")
    assert (outcome.status, off(outcome.day)) == ("confirmed", 1)
    assert confirmation(build([99], atr=5.0), "T3").status == "not_confirmed"


def test_before_confirmation_the_original_stop_applies() -> None:
    series = build([92, 95, 120, 130], atr=5.0)  # S01 fires on day 1; T3 would confirm on day 3
    for mode in engine.HOLD_MODES:
        wrapped = combo(series, "S01", "T3", mode)
        assert (wrapped.outcome.status, off(wrapped.outcome.signal_day), wrapped.conf_status, wrapped.conf_day) == ("triggered", 1, "after_exit", None)
        assert wrapped.exit_source == "stop"


@pytest.mark.parametrize("mode", engine.HOLD_MODES)
def test_stop_and_confirmation_on_the_same_day_evaluates_stop_first(mode: str) -> None:
    # S04 fires on day 11 (close 100 < SMA20); T2 confirms on day 11 as well
    moves = [110] * 10 + [100]
    series = build(moves, highs=[(105.0, -5), (106.0, 11)], lows=[(90.0, -5), (95.0, 11)])
    base = engine.evaluate_stop(series, T0, "S04")
    assert off(base.signal_day) == 11
    confirmed = confirmation(series, "T2")
    assert off(confirmed.day) == 11
    wrapped = combo(series, "S04", "T2", mode)
    assert wrapped.outcome == base and wrapped.conf_status == "after_exit" and wrapped.exit_source == "stop"


def test_confirmation_one_day_before_the_stop_takes_effect() -> None:
    moves = [110] * 10 + [100]
    series = build(moves, highs=[(105.0, -5), (106.0, 10)], lows=[(90.0, -5), (95.0, 10)])
    wrapped = combo(series, "S04", "T2", "BE")
    assert (wrapped.conf_status, off(wrapped.conf_day)) == ("confirmed", 10)
    assert off(wrapped.outcome.signal_day) == 11 and wrapped.exit_source == "stop"  # BE keeps the stop


def test_be_adds_close_below_anchor_and_keeps_the_original_stop() -> None:
    series = build([112, 108, 99], atr=5.0)  # T3 confirms day 1; day 3 closes below the anchor
    wrapped = combo(series, "S03", "T3", "BE")
    assert engine.evaluate_stop(series, T0, "S03").status == "not_triggered"
    assert (wrapped.conf_status, off(wrapped.conf_day), wrapped.exit_source) == ("confirmed", 1, "anchor_break")
    assert (off(wrapped.outcome.signal_day), off(wrapped.outcome.fill_day)) == (3, 4)
    assert wrapped.outcome.ret == pytest.approx(99 / 100 - 1)
    # the trailing stop still works after confirmation and fires first here (125 <= 0.85 * 150)
    trail = build([112, 150, 125, 90], atr=5.0)
    kept = combo(trail, "S10", "T3", "BE")
    assert (off(kept.outcome.signal_day), kept.exit_source) == (3, "stop")


def test_be_never_exits_above_the_anchor_without_a_stop() -> None:
    series = build([112, 105, 101, 104], atr=5.0)
    wrapped = combo(series, "S03", "T3", "BE")
    assert (wrapped.outcome.status, wrapped.exit_source) == ("not_triggered", None)


def test_w60_switches_off_a_tight_stop_and_exits_on_the_quarter_line() -> None:
    moves = [150.0] * 30 + [126.0]  # S10 (15% off the 150 high) fires on day 31; 126 stays above SMA60
    series = build(moves, atr=5.0)
    base = engine.evaluate_stop(series, T0, "S10")
    assert off(base.signal_day) == 31
    wrapped = combo(series, "S10", "T3", "W60")
    assert (wrapped.conf_status, off(wrapped.conf_day), wrapped.exit_source) == ("confirmed", 1, "sma60_exit")
    below = np.flatnonzero(series.close[T0 + 2 :] < series.sma60[T0 + 2 :])
    expected = T0 + 2 + int(below[0])
    assert base.signal_day is not None and expected > base.signal_day and wrapped.outcome.signal_day == expected
    assert wrapped.outcome.fill_day == expected + 1 and wrapped.outcome.fill_price == series.open[expected + 1]


def test_w60_without_a_quarter_line_break_never_exits() -> None:
    rising = [110.0 + i for i in range(504)]
    series = build(rising, atr=5.0)
    wrapped = combo(series, "S01", "T3", "W60")
    assert (wrapped.outcome.status, wrapped.conf_status) == ("not_triggered", "confirmed")


def test_unconfirmed_event_keeps_the_original_stop_in_both_modes() -> None:
    series = build([95, 90], atr=5.0)
    base = engine.evaluate_stop(series, T0, "S01")
    for mode in engine.HOLD_MODES:
        wrapped = combo(series, "S01", "T3", mode)
        assert wrapped.outcome == base and wrapped.conf_status == "not_confirmed" and wrapped.conf_day is None


def test_unknown_confirmation_before_a_later_stop_makes_the_event_unknown() -> None:
    series = build([101, 99, 92], volumes={1: float("nan")})
    base = engine.evaluate_stop(series, T0, "S01")
    assert off(base.signal_day) == 3
    wrapped = combo(series, "S01", "T5", "W60")
    assert (wrapped.outcome.status, off(wrapped.outcome.unknown_day), wrapped.conf_status) == ("unknown", 1, "unknown")


@pytest.mark.parametrize("mode", engine.HOLD_MODES)
def test_confirmation_after_the_kill_cannot_rescue_it(mode: str) -> None:
    series = build([90, 95, 120, 150, 210], atr=5.0)  # S01 fires day 1, fills day 2; day_2 = 5; T3 confirms day 3
    day_2 = T0 + 5
    wrapped = combo(series, "S01", "T3", mode)
    assert (wrapped.conf_status, wrapped.outcome.status) == ("after_exit", "triggered")
    assert engine.classify_stop(wrapped.outcome, T0, day_2)["kill"] is True


def test_confirmation_before_day_2_can_avoid_a_kill_under_w60() -> None:
    moves = [150, 125, 140, 210] + [210 + i for i in range(1, 530)]
    series = build(moves, atr=5.0)
    day_2 = T0 + 4
    base = engine.evaluate_stop(series, T0, "S10")
    assert engine.classify_stop(base, T0, day_2)["kill"] is True
    wrapped = combo(series, "S10", "T3", "W60")
    assert engine.classify_stop(wrapped.outcome, T0, day_2)["kill"] is False
    assert engine.classify_stop(wrapped.outcome, T0, day_2)["retained"] is True


def test_buyback_runs_on_the_effective_exit() -> None:
    series = build([112, 108, 99, 99, 120], atr=5.0, volumes={5: 3000.0})
    wrapped = combo(series, "S03", "T3", "BE")
    bought = engine.evaluate_buyback(series, "K2", wrapped.outcome)
    assert wrapped.outcome.status == "triggered" and bought.status in ("found", "not_found")
    assert off(wrapped.outcome.signal_day) == 3


ALL_STOPS = engine.STOP_IDS


def confirmed_rows(
    events: Sequence[tuple[object, StockSeries, int | None, str]],
    stop_ids: Sequence[str],
    conf_ids: Sequence[str] = engine.CONFIRMATION_IDS,
    buyback_ids: Sequence[str] = (),
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(plain rows, confirmed rows) of several (event_id, series, day_2, m2_state) events."""
    base_rows: list[dict] = []
    conf_rows: list[dict] = []
    for event_id, series, day_2, state in events:
        base = engine.evaluate_event(series, T0, day_2, m2_state=state, stop_ids=stop_ids, buyback_ids=buyback_ids)
        base_rows += engine.event_rows(base, event_id)
        wrapped = engine.evaluate_confirmed_event(series, T0, day_2, stop_ids=stop_ids, conf_ids=conf_ids, buyback_ids=buyback_ids, base=base)
        conf_rows += engine.confirmed_event_rows(wrapped, event_id)
    return pd.DataFrame(base_rows), pd.DataFrame(conf_rows)


def one(table: pd.DataFrame, stop: str, conf: str, mode: str, buyback: str = "none") -> pd.Series:
    pick = table.loc[(table["stop_id"] == stop) & (table["conf_id"] == conf) & (table["hold_mode"] == mode) & (table["buyback_id"] == buyback)]
    assert len(pick) == 1
    return pick.iloc[0]


NEVER: dict[str, Any] = {"atr": 5.0, "highs": [(500.0, -5)], "lows": [(1.0, -5)], "resistance": 600.0}  # usable references, never confirmed


def _two_events() -> list[tuple[object, StockSeries, int | None, str]]:
    killed = build([150, 125, 140, 210] + [210 + i for i in range(1, 530)], opens={3: 125.0}, atr=5.0, highs=[(105.0, -5)], lows=[(90.0, -5)])
    exit_ = build([150, 125], opens={3: 120.0}, atr=5.0, highs=[(105.0, -5)], lows=[(90.0, -5)])
    return [(1, killed, T0 + 4, "high"), (2, exit_, None, "not_high")]  # 1: killed by the plain stop, held under W60


def test_confirmed_event_rows_cover_every_combination_and_column() -> None:
    _, conf_rows = confirmed_rows(_two_events(), ALL_STOPS, buyback_ids=engine.BUYBACK_IDS)
    combos = len(engine.STOP_IDS) * len(engine.CONFIRMATION_IDS) * len(engine.HOLD_MODES)
    assert combos == 180 and len(conf_rows) == 2 * combos * (1 + len(engine.BUYBACK_IDS)) == 1440
    assert set(conf_rows.columns) == set(engine.CONFIRMED_ROW_COLUMNS)
    assert conf_rows.groupby(["stop_id", "conf_id", "hold_mode"]).ngroups == combos


def test_summary_and_comparison_report_deltas_against_the_unwrapped_stop() -> None:
    base_rows, conf_rows = confirmed_rows(_two_events(), ("S10",), ("T3",))
    summary = one(engine.summarize_confirmed(conf_rows), "S10", "T3", "W60")
    assert summary["n_events"] == 2 and summary["n_confirmed"] == 2 and summary["confirmed_rate"] == 1.0
    assert summary["net_kill_rate"] == 0.0
    pick = one(engine.confirmation_comparison(base_rows, conf_rows), "S10", "T3", "W60")
    assert (pick["net_kill_rate_without"], pick["net_kill_rate_with"], pick["net_kill_rate_delta"]) == (1.0, 0.0, -1.0)
    # base exits: event 1 at 125 (+25%), event 2 at open 120 (+20%) -> mean 22.5%; W60 keeps event 1
    # (no exit in the window) and exits event 2 on the quarter-line break at the day-61 open 125 (+25%)
    assert pick["ret_mean_without"] == pytest.approx(0.225)
    assert pick["ret_mean_with"] == pytest.approx(0.25)
    assert pick["ret_mean_delta"] == pytest.approx(0.025)


def test_events_without_a_reference_leave_both_sides_of_the_comparison() -> None:
    no_pivot = build([150, 125], atr=5.0)  # T1 has no pivot high
    base_rows, conf_rows = confirmed_rows([*_two_events(), (3, no_pivot, None, "not_high")], ("S10",), ("T1",))
    pick = one(engine.confirmation_comparison(base_rows, conf_rows), "S10", "T1", "BE")
    assert (pick["n_events"], pick["n_conf_no_reference"], pick["n_conf_unknown"]) == (2, 1, 0)
    assert pick["ret_mean_without"] == pytest.approx(0.225)  # event 3 exits at +25%; with it the mean would be 23.3%


def test_events_whose_confirmation_is_unknown_leave_both_sides_even_when_the_stop_is_known() -> None:
    gap = build([101, 99, 92], volumes={1: float("nan")})  # T5 cannot be judged before S01 exits on day 3
    known = build([99, 92])
    base_rows, conf_rows = confirmed_rows([(1, gap, None, "not_high"), (2, known, None, "not_high")], ("S01",), ("T5",))
    assert len(base_rows) == 2 * 4 and (base_rows["stop_status"] == "triggered").all()
    pick = one(engine.confirmation_comparison(base_rows, conf_rows), "S01", "T5", "BE")
    assert (pick["n_events"], pick["n_conf_unknown"]) == (1, 1)
    summary = one(engine.summarize_confirmed(conf_rows), "S01", "T5", "BE")
    assert (summary["n_events"], summary["n_unknown"], summary["n_conf_unknown"]) == (1, 0, 1)


def test_comparison_refuses_sides_that_do_not_pair_one_to_one() -> None:
    base_rows, conf_rows = confirmed_rows(_two_events(), ("S10",), ("T3",))
    engine.confirmation_comparison(base_rows, conf_rows)  # the well-formed pair is accepted
    only_a = base_rows.loc[base_rows["event_id"] == 1]
    with pytest.raises(ValueError, match="same events"):
        engine.confirmation_comparison(only_a, conf_rows)  # A against A/B
    with pytest.raises(ValueError, match="same events"):
        engine.confirmation_comparison(base_rows, conf_rows.loc[conf_rows["event_id"] == 1])
    with pytest.raises(ValueError, match="more than once"):
        engine.confirmation_comparison(base_rows, pd.concat([conf_rows, conf_rows.iloc[:1]]))
    with pytest.raises(ValueError, match="more than once"):
        engine.confirmation_comparison(base_rows.assign(event_id=1), conf_rows)
    with pytest.raises(ValueError, match="event_id"):
        engine.confirmation_comparison(base_rows, conf_rows.assign(event_id=None))
    partial = conf_rows.loc[~((conf_rows["event_id"] == 2) & (conf_rows["hold_mode"] == "BE"))]
    with pytest.raises(ValueError, match="lack events"):
        engine.confirmation_comparison(base_rows, partial)
    with pytest.raises(ValueError, match="M2 state"):
        engine.confirmation_comparison(base_rows, conf_rows.assign(m2_state=np.where(conf_rows["event_id"] == 1, "unknown", "not_high")))
    with pytest.raises(ValueError, match="no rows without"):
        engine.confirmation_comparison(base_rows.loc[base_rows["buyback_id"] != "K1"], conf_rows)


def test_common_events_and_summaries_refuse_duplicates_and_missing_lines() -> None:
    _, conf_rows = confirmed_rows(_two_events(), ("S10",))
    with pytest.raises(ValueError, match="more than once"):
        engine.common_event_rows(pd.concat([conf_rows, conf_rows.iloc[:1]]))
    with pytest.raises(ValueError, match="lack confirmation lines"):
        engine.common_event_rows(conf_rows.loc[conf_rows["conf_id"] != "T2"])
    with pytest.raises(ValueError, match="more than once"):
        engine.summarize_confirmed(pd.concat([conf_rows, conf_rows.iloc[:1]]))


def test_lines_are_compared_only_where_every_line_can_be_judged() -> None:
    no_atr = build([150, 125], highs=[(105.0, -5)], lows=[(90.0, -5)])  # T3 has no reference, the other lines do
    _, conf_rows = confirmed_rows([*_two_events(), (3, no_atr, None, "not_high")], ("S03", "S10"))
    common = engine.common_event_rows(conf_rows)
    assert set(common["event_id"]) == {1, 2} and set(common["conf_id"]) == set(engine.COMMON_LINES)
    assert set(engine.common_event_rows(conf_rows, ("T1", "T4"))["event_id"]) == {1, 2, 3}
    frontier = engine.confirmed_frontier_table(conf_rows)
    assert (frontier["n_events"] == 2).all() and (frontier["n_common_events"] == 2).all()
    with pytest.raises(ValueError, match="every confirmation line"):
        engine.confirmed_frontier_table(conf_rows.loc[conf_rows["event_id"] == 3])


def test_secondary_frontier_is_separate_and_never_selectable() -> None:
    base_rows, conf_rows = confirmed_rows(_two_events(), ("S07b", "S10"))
    main = engine.frontier_table(engine.summarize(base_rows))
    secondary = engine.confirmed_frontier_table(conf_rows)
    assert bool(secondary["secondary"].all()) and "secondary" not in main.columns
    assert not secondary.loc[secondary["stop_id"] == "S07b", ["eligible", "on_frontier"]].any(axis=None)
    only_main = engine.select_best(main, kill_line=1.0, loss_floor=-1.0)
    mixed = engine.select_best(pd.concat([main, secondary], ignore_index=True), kill_line=1.0, loss_floor=-1.0)
    assert mixed["best"] == only_main["best"] and mixed["verdict"] == only_main["verdict"]
    assert engine.select_best(secondary, kill_line=1.0, loss_floor=-1.0)["verdict"] == "unclassified"
    # a secondary row that beats everything is still ignored
    boosted = secondary.assign(net_kill_rate=-1.0, ret_mean=9.0, eligible=True)
    assert engine.select_best(pd.concat([main, boosted], ignore_index=True), kill_line=1.0, loss_floor=-1.0)["best"] == only_main["best"]


def test_confirmed_rows_keep_the_m2_state_and_the_window_policy() -> None:
    # T3 confirms on day 1; the quarter line breaks on day 504, so the exit fills after the window
    late = build([150] * 503 + [120, 120, 120], atr=5.0)
    base_rows, conf_rows = confirmed_rows([(1, late, None, "unknown"), (2, late, None, "not_high")], ("S01",), ("T3",), engine.BUYBACK_IDS)
    assert set(conf_rows.loc[conf_rows["event_id"] == 1, "m2_state"]) == {"unknown"}
    row_ = conf_rows.loc[(conf_rows["event_id"] == 2) & (conf_rows["hold_mode"] == "W60") & (conf_rows["buyback_id"] == "K2")].iloc[0]
    assert (off(row_["signal_day"]), off(row_["fill_day"]), row_["exit_cat"], row_["bb_status"]) == (504, 505, "no_exit", "out_of_window_exit")
    pick = one(engine.summarize_confirmed(conf_rows), "S01", "T3", "W60")
    assert (pick["n_m2_unknown"], pick["n_events"], pick["n_confirmed"], pick["trigger_rate"]) == (1, 1, 1, 0.0)
    base = engine.evaluate_event(late, T0, None, m2_state="not_high", stop_ids=("S01",))
    with pytest.raises(ValueError, match="same event"):
        engine.evaluate_confirmed_event(late, T0, None, m2_state="unknown", stop_ids=("S01",), base=base)
    with pytest.raises(ValueError, match="m2_state"):
        engine.evaluate_confirmed_event(late, T0, None, stop_ids=("S01",))


# --- M6b rules: data that ends or is missing -----------------------------------------------


@pytest.mark.parametrize("conf_id", engine.CONFIRMATION_IDS)
def test_data_ending_before_any_confirmation_is_unknown_not_unconfirmed(conf_id: str) -> None:
    short = confirmation(build([99, 98], pad=40, **NEVER), conf_id)
    assert (short.status, short.reason, off(short.unknown_day)) == ("unknown", "data_ended", 41)
    full = confirmation(build([99, 98], **NEVER), conf_id)
    assert full.status == "not_confirmed"
    none = confirmation(build([], pad=0, **NEVER), conf_id)
    assert (none.status, off(none.unknown_day)) == ("unknown", 1)


def test_a_stop_that_exits_before_the_data_ends_still_counts() -> None:
    series = build([99, 92], pad=40, atr=5.0)
    wrapped = combo(series, "S01", "T3", "W60")
    assert (wrapped.conf_status, wrapped.outcome.status, off(wrapped.outcome.signal_day)) == ("not_confirmed", "triggered", 2)
    open_ended = combo(series, "S03", "T3", "W60")
    assert (open_ended.conf_status, open_ended.outcome.status) == ("unknown", "unknown")


def test_t2_after_a_missing_price_is_unknown_but_an_earlier_confirmation_stands() -> None:
    highs, lows = [(105.0, -5), (112.0, 4)], [(90.0, -5), (95.0, 8)]
    assert off(confirmation(build([100], highs=highs, lows=lows), "T2").day) == 8
    before = confirmation(build([100], highs=highs, lows=lows, closes_nan=(6,)), "T2")
    assert (before.status, off(before.unknown_day)) == ("unknown", 6)
    after = confirmation(build([100], highs=highs, lows=lows, closes_nan=(9,)), "T2")
    assert (after.status, off(after.day)) == ("confirmed", 8)


def test_an_unknown_stop_before_the_confirmation_stays_unknown() -> None:
    series = build([99, 99, 120], atr=5.0, closes_nan=(2,))
    wrapped = engine.apply_confirmation(series, T0, engine.evaluate_stop(series, T0, "S01"), engine.ConfirmationOutcome("T3", "confirmed", day=T0 + 3), "BE")
    assert (wrapped.conf_status, wrapped.outcome.status, off(wrapped.outcome.unknown_day)) == ("stop_unknown", "unknown", 2)


# --- M6b rules: the two-leg stops keep a first leg that was already sold --------------------


def _two_leg_case(tail: list[float], opens: dict[int, float] | None = None) -> StockSeries:
    """Climb to 130 by day 30, then ``tail`` from day 31."""
    return build([100.0 + day for day in range(1, 31)] + tail, opens=opens, atr=5.0)


def test_first_leg_sold_before_confirmation_keeps_its_price_under_w60() -> None:
    # day 31 closes below the 5-day line (first leg), day 33 makes the new high that confirms (T1),
    # day 35 breaks the monthly line (second leg of the plain stop), the quarter line breaks later
    series = build([100.0 + day for day in range(1, 31)] + [124, 131, 136, 130, 112, 100, 90], opens={32: 125.0}, highs=[(135.0, -2)])
    base = engine.evaluate_stop(series, T0, "S07a")
    assert (off(base.leg1_signal_day), off(base.signal_day)) == (31, 35)
    wrapped = combo(series, "S07a", "T1", "W60")
    assert (off(wrapped.conf_day), wrapped.exit_source) == (33, "sma60_exit")
    quarter = T0 + 34 + int(np.flatnonzero(series.close[T0 + 34 :] < series.sma60[T0 + 34 :])[0])
    assert wrapped.outcome.signal_day == quarter and quarter > T0 + 35
    assert (off(wrapped.outcome.leg1_fill_day), wrapped.outcome.leg1_fill_price) == (32, 125.0)
    assert wrapped.outcome.exit_price == pytest.approx((125.0 + series.open[quarter + 1]) / 2)
    assert wrapped.outcome.ret == pytest.approx((125.0 + series.open[quarter + 1]) / 200 - 1)


def test_first_leg_signalled_on_the_confirmation_day_is_still_sold() -> None:
    series = _two_leg_case([120, 130, 90])
    base = engine.evaluate_stop(series, T0, "S07a")
    assert off(base.leg1_signal_day) == 31
    same_day = engine.ConfirmationOutcome("T1", "confirmed", day=T0 + 31)  # the stop is judged first
    assert off(engine.apply_confirmation(series, T0, base, same_day, "W60").outcome.leg1_fill_day) == 32
    day_before = engine.ConfirmationOutcome("T1", "confirmed", day=T0 + 30)
    whole = engine.apply_confirmation(series, T0, base, day_before, "W60").outcome
    assert whole.leg1_signal_day is None and whole.exit_price == whole.fill_price  # the stop was off: one full exit


def test_under_be_the_rest_still_follows_the_second_leg_or_the_anchor_line() -> None:
    # first leg day 31 (open 121), second leg day 32: the plain stop's own exit stands
    own = _two_leg_case([120, 112, 99], opens={32: 121.0})
    wrapped = combo(own, "S07a", "T3", "BE")
    assert wrapped.exit_source == "stop" and wrapped.outcome == engine.evaluate_stop(own, T0, "S07a")
    # a monthly line kept far below: only the anchor line can close the remaining half, on day 4
    moves = build([112, 111, 104, 99], opens={4: 103.0, 5: 98.0}, atr=5.0)
    anchor = replace(moves, sma20=np.full(moves.n, 50.0))
    plain = engine.evaluate_stop(anchor, T0, "S07a")
    assert (off(plain.leg1_signal_day), plain.status) == (3, "not_triggered")
    wrapped = combo(anchor, "S07a", "T3", "BE")
    assert (off(wrapped.conf_day), off(wrapped.outcome.signal_day), wrapped.exit_source) == (1, 4, "anchor_break")
    assert wrapped.outcome.leg1_fill_price == 103.0 and wrapped.outcome.ret == pytest.approx((103.0 + 98.0) / 200 - 1)


def test_first_leg_before_2x_is_reported_for_high_events() -> None:
    series = _two_leg_case([120] + [121.0 + i for i in range(80)] + [200.0] * 5)
    day_2 = T0 + int(np.flatnonzero(series.close[T0:] >= 200)[0])
    early = engine.evaluate_event(series, T0, day_2, stop_ids=("S07a", "S01"), buyback_ids=())
    rising = build([100.0 + day for day in range(1, 120)])
    late = engine.evaluate_event(rising, T0, T0 + 100, stop_ids=("S07a", "S01"), buyback_ids=())
    rows = pd.DataFrame(engine.event_rows(early, 1) + engine.event_rows(late, 2))
    table = engine.summarize(rows).query("buyback_id == 'none'").set_index("stop_id")
    assert table.loc["S07a", "leg1_before_2x_rate"] == 0.5
    assert pd.isna(table.loc["S01", "leg1_before_2x_rate"])


# --- support and resistance from volume by price (S14, T6) -------------------------------------


def test_s14_exits_below_the_support_line_fixed_at_t0() -> None:
    series = build([97, 96, 95.5, 120], opens={4: 94.0}, support=96.0)
    outcome = engine.evaluate_stop(series, T0, "S14")  # 96 itself is not below the line
    assert (outcome.status, off(outcome.signal_day), off(outcome.fill_day), outcome.ret) == ("triggered", 3, 4, pytest.approx(-0.06))
    moved = series.support.copy()
    moved[T0 + 1 :] = 150.0  # later values are never read
    assert engine.evaluate_stop(replace(series, support_line=moved), T0, "S14") == outcome


def test_t6_confirms_above_the_resistance_line_fixed_at_t0() -> None:
    series = build([104, 105, 106], resistance=105.0)
    outcome = confirmation(series, "T6")
    assert (outcome.status, off(outcome.day)) == ("confirmed", 3)


def test_missing_lines_are_no_reference_and_a_missing_close_is_unknown() -> None:
    plain = build([90, 120])
    assert engine.evaluate_stop(plain, T0, "S14").status == "no_reference"
    assert confirmation(plain, "T6").status == "no_reference"
    gap = build([99, 99, 80], support=96.0, resistance=105.0, closes_nan=(2,))
    stop, line = engine.evaluate_stop(gap, T0, "S14"), confirmation(gap, "T6")
    assert (stop.status, off(stop.unknown_day), line.status, off(line.unknown_day)) == ("unknown", 2, "unknown", 2)


def test_lines_on_the_wrong_side_of_the_price_are_rejected() -> None:
    with pytest.raises(ValueError, match="support line"):
        engine.evaluate_stop(build([99], support=100.0), T0, "S14")
    with pytest.raises(ValueError, match="resistance line"):
        confirmation(build([99], resistance=99.0), "T6")


def test_t6_is_compared_separately_and_never_shrinks_the_other_lines_sample() -> None:
    with_line = [(event_id, replace(series, resistance_line=np.full(series.n, 105.0)), day_2, state) for event_id, series, day_2, state in _two_events()]
    no_line = build([150, 125], atr=5.0, highs=[(105.0, -5)], lows=[(90.0, -5)])  # T1-T5 can be judged, T6 cannot
    _, conf_rows = confirmed_rows([*with_line, (3, no_line, None, "not_high")], ("S10",))
    main = engine.confirmed_frontier_table(conf_rows)
    assert set(main["conf_id"]) == set(engine.COMMON_LINES) and (main["n_events"] == 3).all()
    six = engine.confirmed_frontier_table(conf_rows, conf_ids=engine.CONFIRMATION_IDS)
    assert set(six["conf_id"]) == set(engine.CONFIRMATION_IDS) and (six["n_events"] == 2).all()


def test_from_frame_reads_the_lines() -> None:
    series = build([95], support=96.0, resistance=105.0)
    frame = pd.DataFrame({
        "Close": series.close, "Open": series.open, "Volume": series.volume, "SMA5": series.sma5, "SMA10": series.sma10, "SMA20": series.sma20,
        "SMA60": series.sma60, "RawOpen": series.raw_open, "RawHigh": series.raw_high, "RawLow": series.raw_low, "RawClose": series.raw_close,
        "SupportLine": series.support, "ResistanceLine": series.resistance,
    })  # fmt: skip
    loaded = StockSeries.from_frame(frame)
    assert loaded.support[T0] == 96.0 and loaded.resistance[T0] == 105.0
    assert engine.evaluate_stop(loaded, T0, "S14").status == "triggered"


# --- against an independent day-by-day simulation --------------------------------------------


def _walk(seed: int) -> StockSeries:
    rng = np.random.default_rng(seed)
    n = T0 + 520
    close = 100 * np.exp(np.cumsum(rng.normal(rng.uniform(-0.001, 0.002), rng.uniform(0.01, 0.035), n)))
    open_ = close * np.exp(rng.normal(0, 0.004, n))
    sma = {w: np.asarray(pd.Series(close).rolling(w).mean()) for w in (5, 10, 20, 60)}
    return StockSeries(
        close=close, open=open_, volume=rng.lognormal(7, 0.5, n), sma5=sma[5], sma10=sma[10], sma20=sma[20], sma60=sma[60],
        raw_open=open_, raw_high=np.maximum(open_, close), raw_low=np.minimum(open_, close), raw_close=close,
        high_price=np.array([close[T0] * rng.uniform(0.98, 1.2)]), high_confirmed=np.array([T0 - 3]), atr14=np.full(n, close[T0] * 0.03),
        support_line=np.full(n, close[T0] * rng.uniform(0.8, 0.99)), resistance_line=np.full(n, close[T0] * rng.uniform(1.01, 1.2)),
    )  # fmt: skip


def _simulate(series: StockSeries, stop: str, conf: str, mode: str) -> tuple[int, int | None, float] | None:
    """(exit signal day, first-leg day, return) of holding day by day; None = never sold out."""
    close, anchor, top = series.close, series.close[T0], series.close[T0]
    confirmed, leg1 = False, None
    for d in range(T0 + 1, T0 + engine.WINDOW + 1):
        price = close[d]
        top = max(top, price)
        half = stop == "S07a" and leg1 is None and price < series.sma5[d]
        out = {
            "S01": price <= 0.93 * anchor,
            "S04": price < series.sma20[d],
            "S10": price <= 0.85 * top,
            "S07a": (half or leg1 is not None) and price < series.sma20[d],
            "S14": price < series.support[T0],
        }[stop]
        if confirmed and mode == "W60":
            half, out = False, price < series.sma60[d]
        elif confirmed:
            out = out or price < anchor
        if half:
            leg1 = d
        if out:
            legs = [d, d] if leg1 is None else [leg1, d]
            return d, leg1, float(np.mean([series.open[x + 1] for x in legs])) / anchor - 1
        line = series.sma20[d - 3 : d + 1]
        confirmed = confirmed or bool(
            {
                "T1": price > series.high_price[0],
                "T3": price >= anchor + 2 * series.atr[T0],
                "T4": (np.diff(line) > 0).all() and price > line[-1],
                "T6": price > series.resistance[T0],
                "T5": price > close[d - 20 : d].max() and series.volume[d] >= 1.5 * series.volume[d - 20 : d].mean(),
            }[conf]
        )
    return None


def test_every_combination_matches_a_day_by_day_simulation() -> None:
    split = 0
    for seed in range(25):
        series = _walk(seed)
        for stop in ("S01", "S04", "S07a", "S10", "S14"):
            base = engine.evaluate_stop(series, T0, stop)
            for conf in ("T1", "T3", "T4", "T5", "T6"):
                for mode in engine.HOLD_MODES:
                    outcome = engine.apply_confirmation(series, T0, base, confirmation(series, conf), mode).outcome
                    want = _simulate(series, stop, conf, mode)
                    if want is None:
                        assert outcome.status == "not_triggered"
                        continue
                    assert outcome.status == "triggered" and outcome.signal_day == want[0] and outcome.ret == pytest.approx(want[2])
                    split += outcome.signal_day != base.signal_day and outcome.leg1_signal_day is not None
    assert split > 5  # the sample does reach a first leg followed by a changed exit


def test_confirmation_validation_errors() -> None:
    series = build([101])
    with pytest.raises(ValueError, match="confirmation"):
        engine.evaluate_confirmation(series, T0, "T9")
    base = engine.evaluate_stop(series, T0, "S01")
    with pytest.raises(ValueError, match="mode"):
        engine.apply_confirmation(series, T0, base, confirmation(series, "T5"), "XX")
