"""Synthetic tests for the stop and buy-back engine; no market data is read."""

from __future__ import annotations

from collections.abc import Sequence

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
