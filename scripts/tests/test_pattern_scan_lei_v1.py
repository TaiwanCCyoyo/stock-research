"""Synthetic contracts for the Lei structure, W bottom and 2B detectors (cards LS/LW/2B v0.1)."""

from __future__ import annotations

import re
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core.patterns import lei_v1
from research_core.patterns.indicator_frame_v1 import detector_frame, ema_restart
from research_core.patterns.lei_v1 import entry_rows, two_b, w_bottom
from research_core.patterns.lei_v1.structure import find_structures
from research_core.patterns.scan_contract_v1 import Bars


def detail(record: object) -> dict[str, Any]:
    return dict(record.details)  # type: ignore[attr-defined]


def bars_from_ohlc(rows: list[tuple[float, float, float, float]], atr: float = 1.0, sma240: float = np.nan, gaps: tuple[int, ...] = ()) -> Bars:
    frame = pd.DataFrame(rows, columns=pd.Index(["Open", "High", "Low", "Close"]), index=pd.date_range("2010-01-04", periods=len(rows), freq="B"))
    frame["Volume"] = 100.0
    frame["ATR14"] = atr
    frame["SMA240"] = sma240
    for position in gaps:
        frame.iloc[position, :4] = np.nan
    return Bars.from_frame(frame)


def zigzag(waypoints: list[float], half_range: float = 0.2, step: float = 1.0) -> list[tuple[float, float, float, float]]:
    """Closes move `step` price units per bar between waypoints; High/Low = Close +/- half_range."""
    closes = [waypoints[0]]
    for start, end in zip(waypoints, waypoints[1:], strict=False):
        steps = int(round(abs(end - start) / step))
        closes += [start + (end - start) * k / steps for k in range(1, steps + 1)]
    return [(c, c + half_range, c - half_range, c) for c in closes]


def mirror(rows: list[tuple[float, float, float, float]], pivot: float = 200.0) -> list[tuple[float, float, float, float]]:
    return [(pivot - o, pivot - low, pivot - h, pivot - c) for o, h, low, c in rows]


BOTTOM = [(10.0, 10.0, 9.0, 9.5), (9.0, 9.5, 8.0, 8.5), (8.7, 9.0, 8.5, 8.8), (8.8, 10.5, 8.6, 10.0), (10.0, 11.5, 9.0, 11.0)]


def hl(pairs: list[tuple[float, float]]) -> list[tuple[float, float, float, float]]:
    """(High, Low) pairs as bars with Open and Close at the middle."""
    return [((h + low) / 2, h, low, (h + low) / 2) for h, low in pairs]


def spans(found: tuple[Any, ...]) -> list[tuple[int, int, int, str]]:
    return [(s.start, s.x, s.z, s.kind) for s in found]


def test_three_bars_confirm_on_c_with_the_higher_high_and_higher_low() -> None:
    # hand-over example 1: A=(H12,L10), B=(10,7), C=(11,9) is a bottom confirmed on C itself, not one bar later
    found = find_structures(bars_from_ohlc(hl([(12, 10), (10, 7), (11, 9)])))
    assert spans(found.bottoms) == [(0, 1, 2, "three_bar")] and found.bottoms[0].level == 7.0 and found.bottoms[0].confirmed_at == 2
    assert not find_structures(bars_from_ohlc(hl([(12, 10), (10, 7)]))).bottoms  # C not there yet: still a candidate
    top = find_structures(bars_from_ohlc(mirror(hl([(12, 10), (10, 7), (11, 9)]))))
    assert spans(top.tops) == [(0, 1, 2, "three_bar")] and top.tops[0].level == pytest.approx(193.0) and not top.bottoms


def test_inside_bars_are_skipped_and_equal_high_and_low_counts_as_contained() -> None:
    assert spans(find_structures(bars_from_ohlc(BOTTOM)).bottoms) == [(0, 1, 3, "three_bar")]  # bar 2 sits inside bar 1
    rows = [BOTTOM[0], BOTTOM[1], (8.7, 9.5, 8.0, 8.8), *BOTTOM[3:]]  # same High and Low as bar 1: contained
    assert spans(find_structures(bars_from_ohlc(rows)).bottoms) == [(0, 1, 3, "three_bar")]


def test_equal_low_with_a_higher_high_confirms_and_equal_high_with_a_lower_low_moves_the_candidate() -> None:
    (same_low,) = find_structures(bars_from_ohlc(hl([(12, 10), (10, 7), (11, 7)]))).bottoms
    assert (same_low.x, same_low.z, same_low.level) == (1, 2, 7.0)
    found = find_structures(bars_from_ohlc(hl([(12, 10), (10, 7), (10, 6.5), (11, 8)])))
    assert spans(found.bottoms) == [(1, 2, 3, "three_bar")] and found.bottoms[0].level == 6.5
    assert [(c.side, c.x, c.cancelled_at, c.reason) for c in found.cancelled] == [("bottom", 1, 2, "more_extreme")]


def test_an_outside_bar_is_decided_by_the_direction_of_the_next_bar() -> None:
    # hand-over example 2: A=(10,8), B=(12,7), C=(11,6) is an extreme top on B, confirmed on C
    down = find_structures(bars_from_ohlc(hl([(10, 8), (12, 7), (11, 6)])))
    assert spans(down.tops) == [(0, 1, 2, "outside_bar")] and down.tops[0].level == 12.0 and not down.bottoms
    assert [(c.side, c.x, c.cancelled_at) for c in down.cancelled] == [("bottom", 1, 2)]
    up = find_structures(bars_from_ohlc(hl([(10, 8), (12, 7), (13, 7.5)])))
    assert spans(up.bottoms) == [(0, 1, 2, "outside_bar")] and up.bottoms[0].level == 7.0 and not up.tops
    assert [(c.side, c.x, c.cancelled_at) for c in up.cancelled] == [("top", 1, 2)]


def test_two_outside_bars_in_a_row_cancel_both_candidates_and_an_inside_bar_waits() -> None:
    found = find_structures(bars_from_ohlc(hl([(10, 8), (12, 7), (13, 6), (12.5, 6.5), (14, 6.2)])))
    assert sorted((c.side, c.x, c.cancelled_at) for c in found.cancelled) == [("bottom", 1, 2), ("top", 1, 2), ("top", 2, 4)]
    assert spans(found.bottoms) == [(1, 2, 4, "outside_bar")] and found.bottoms[0].level == 6.0 and not found.tops


def test_a_missing_row_cancels_the_candidate_and_restarts_the_series() -> None:
    found = find_structures(bars_from_ohlc(BOTTOM, gaps=(3,)))
    assert not found.bottoms and [(c.x, c.cancelled_at, c.reason) for c in found.cancelled] == [(1, 3, "missing_bar")]
    restarted = find_structures(bars_from_ohlc([*hl([(12, 10), (10, 7)]), (np.nan, np.nan, np.nan, np.nan), *hl([(12, 10), (10, 7), (11, 9)])], gaps=(2,)))
    assert spans(restarted.bottoms) == [(3, 4, 5, "three_bar")]


def test_event_states_are_separate_and_never_filled_back() -> None:
    rows = hl([(12, 10), (10, 7), (11, 9), (11.5, 8), (10, 6.8), (9, 6), (10, 7)])
    rows[4] = (8.0, 10.0, 6.8, 7.2)  # intraday below 7 but closes above: a break, not yet a close invalidation
    rows[5] = (7.0, 9.0, 6.0, 6.5)  # closes below 7
    (first, *rest) = find_structures(bars_from_ohlc(rows)).bottoms
    assert (first.x, first.z, first.pierced_at, first.invalid_at) == (1, 2, 4, 5)
    assert [first.state_at(t) for t in range(7)] == ["none", "candidate", "confirmed", "confirmed", "broken_intraday", "invalidated_close", "invalidated_close"]
    assert [(s.x, s.z) for s in rest] == [(5, 6)]  # rebuilt after the break; the broken landmark stays in history
    cut = find_structures(bars_from_ohlc(rows[:4])).bottoms
    assert (cut[0].pierced_at, cut[0].invalid_at) == (None, None)


@pytest.mark.parametrize("side", ["bottom", "top"])
def test_a_missing_bar_after_confirmation_makes_the_first_break_unknown_and_never_counts_as_one(side: str) -> None:
    rows = [*hl([(12, 10), (10, 7), (11, 9)]), (np.nan, 10.0, 6.0, 6.5), *hl([(9, 6.5), (8, 6), (9, 6.8), (10, 7.5)])]
    rows[4] = (6.6, 9.0, 6.5, 6.6)  # first valid bar after the gap: Low and Close below 7
    rows = rows if side == "bottom" else mirror(rows)
    found = find_structures(bars_from_ohlc(rows))
    first = (found.bottoms if side == "bottom" else found.tops)[0]
    assert (first.x, first.z, first.gap_at) == (1, 2, 3)
    assert first.pierced_at is None and first.invalid_at is None  # the invalid row is not a break, and the first break date is unknown
    assert (first.pierced_seen_at, first.invalid_seen_at) == (4, 4)  # first observable break on a valid bar
    assert [first.state_at(t) for t in range(2, 6)] == ["confirmed", "break_unknown", "invalidated_close", "invalidated_close"]
    rebuilt = [s for s in (found.bottoms if side == "bottom" else found.tops) if s.x > 3]
    assert [(s.start, s.x, s.z) for s in rebuilt] == [(4, 5, 6)]  # the series restarts after the gap and a new landmark forms


def test_raw_landmarks_and_the_scale_filter_are_separate_columns() -> None:
    result = lei_v1.scan(bars_from_ohlc(BOTTOM))  # range 10.5 - 8.0 = 2.5 ATR
    assert [(e.subtype_id, e.t0, e.window_start) for e in result.events] == [("LS_bottom", 3, 0), ("LS_bottom_scaled", 3, 0)]
    assert lei_v1.SUBTYPES == ("LS_bottom", "LS_top", "LS_bottom_scaled", "LS_top_scaled") and list(result.states[3]) == [1, 0, 1, 0]
    assert detail(result.events[0])["size_atr"] == pytest.approx(2.5) and detail(result.events[0])["scale_ok"] is True
    small = bars_from_ohlc(BOTTOM, atr=2.0)  # 1.25 ATR: still a raw landmark, a near miss of the filter
    assert [e.subtype_id for e in lei_v1.scan(small).events] == ["LS_bottom"]
    (miss,) = [m for m in lei_v1.near_misses(small) if m.failed_rule == "too_small"]
    assert (miss.subtype_id, miss.decision_day) == ("LS_bottom_scaled", 3) and detail(miss)["size_atr"] == pytest.approx(1.25)
    assert not [m for m in lei_v1.near_misses(bars_from_ohlc(BOTTOM, atr=3.0)) if m.failed_rule == "too_small"]
    no_atr = lei_v1.scan(bars_from_ohlc(BOTTOM, atr=np.nan))
    assert list(no_atr.states[3]) == [1, 0, -1, 0] and no_atr.unknown_reasons == (("LS_bottom_scaled", 3, "atr14_missing"),)


def test_superseded_candidates_are_the_raw_near_misses() -> None:
    misses = lei_v1.near_misses(bars_from_ohlc(hl([(12, 10), (10, 7), (10, 6.5), (11, 8)])))
    assert [(m.subtype_id, m.decision_day, m.failed_rule, detail(m)["x"]) for m in misses] == [("LS_bottom", 2, "superseded", 1)]


def test_top_landmark_is_the_exact_mirror() -> None:
    (b,) = find_structures(bars_from_ohlc(BOTTOM)).bottoms
    top = find_structures(bars_from_ohlc(mirror(BOTTOM))).tops
    assert spans(top) == spans((b,))
    assert top[0].level == pytest.approx(200 - 8.0) and top[0].extent == pytest.approx(200 - 10.5)


W_POINTS = [110.0, 100.0, 110.0, 101.0, 112.0]  # L1 99.8, T high 110.2, L2 100.8 (higher), then breakout


def test_w_bottom_fires_on_the_first_close_above_the_neckline() -> None:
    bars = bars_from_ohlc(zigzag(W_POINTS))
    (event,) = w_bottom.scan(bars).events
    details = detail(event)
    assert details["neckline"] == pytest.approx(110.2) and details["l1_level"] == pytest.approx(99.8) and details["l2_level"] == pytest.approx(100.8)
    assert bars.values("Close")[event.t0] > 110.2 and bars.values("Close")[event.t0 - 1] <= 110.2
    assert details["l1_x"] < details["t_x"] < details["l2_x"] and details["l1_z"] < details["t_x"] and details["t_z"] < details["l2_x"]


def test_w_bottom_does_not_stitch_across_a_missing_bar_between_structures() -> None:
    clean = bars_from_ohlc(zigzag(W_POINTS))
    (event,) = w_bottom.scan(clean).events
    l2_z, breakout = detail(event)["l2_z"], event.t0
    assert breakout - l2_z >= 2
    for hole in range(l2_z + 1, breakout):  # between L2's confirmation and the breakout close
        bars = bars_from_ohlc(zigzag(W_POINTS), gaps=(hole,))
        result = w_bottom.scan(bars)
        assert not result.events and result.states.min() == -1, hole
        assert {reason for _, _, reason in result.unknown_reasons} == {"missing_or_invalid_bar_in_pattern"}
        assert not [m for m in w_bottom.near_misses(bars) if m.failed_rule != "no_breakout_in_60"]
    between = detail(event)["t_z"] + 1
    assert between < detail(event)["l2_x"]
    mid = bars_from_ohlc(zigzag(W_POINTS), gaps=(between,))  # between T's confirmation and L2's low
    assert not w_bottom.scan(mid).events


def test_w_bottom_no_visible_breakout_with_a_gap_in_the_chain_is_unknown_not_false() -> None:
    rows = [*zigzag([110.0, 100.0, 110.0, 101.0, 109.0]), *[(109.0, 109.4, 108.6, 109.0)] * 70]
    clean = bars_from_ohlc(rows)
    (miss,) = [m for m in w_bottom.near_misses(clean) if m.failed_rule == "no_breakout_in_60"]
    deadline, l2_z = miss.decision_day, detail(miss)["l2_z"]
    assert w_bottom.scan(clean).states[deadline, 0] == 0  # fully observed, no breakout: a proven negative
    for hole in (l2_z + 1, deadline - 1):
        gapped = bars_from_ohlc(rows, gaps=(hole,))
        result = w_bottom.scan(gapped)
        assert not result.events and result.states[deadline, 0] == -1 and (result.states == -1).sum() == 1
        assert result.unknown_reasons == (("LW", deadline, "missing_or_invalid_bar_in_pattern"),)
        assert not [m for m in w_bottom.near_misses(gapped) if m.failed_rule == "no_breakout_in_60"]
        assert_same_day_truncation(lambda b: w_bottom.scan(b), rows, (hole,), hole)


def test_a_lower_second_bottom_is_its_own_column_not_a_failure() -> None:
    # 〈頂底構造〉15:07-15:16 shows the variant whose second bottom is lower
    bars = bars_from_ohlc(zigzag([110.0, 100.0, 110.0, 98.0, 112.0]))
    (event,) = w_bottom.scan(bars).events
    assert event.subtype_id == "LW_lower_second" and detail(event)["second_lower"] is True and detail(event)["l2_level"] == pytest.approx(97.8)
    assert list(w_bottom.scan(bars).states[event.t0]) == [0, 1]
    (typical,) = w_bottom.scan(bars_from_ohlc(zigzag(W_POINTS))).events
    assert typical.subtype_id == "LW" and detail(typical)["second_lower"] is False


def test_six_bars_means_two_landmarks_sharing_no_bar_not_six_bars_between_the_extremes() -> None:
    # bottom (9, 10, 11) and top (13, 14, 15): extremes four bars apart, six bars in the two landmarks
    rows = [*zigzag([110.0, 100.0, 104.0]), *zigzag([104.0, 101.0, 112.0], step=0.5)[1:]]
    (event,) = w_bottom.scan(bars_from_ohlc(rows)).events
    d = detail(event)
    assert (d["l1_start"], d["l1_x"], d["l1_z"], d["t_start"], d["t_x"], d["t_z"]) == (9, 10, 11, 13, 14, 15)
    assert d["t_x"] - d["l1_x"] == 4


def test_each_w_column_keeps_its_own_chain_on_the_same_breakout_day() -> None:
    # two L1 candidates (Low 7 at bar 1, Low 9 at bar 4) both join T (High 15 at bar 7) and share no bar with it;
    # with L2 (Low 8 at bar 10) one chain is a typical W, the other a lower second bottom, both breaking out on bar 12
    pairs: list[tuple[float, float]] = [
        (12, 11),
        (10, 7),
        (11, 8),
        (12, 10),
        (11, 9),
        (12, 10),
        (13, 11),
        (15, 12),
        (14, 11),
        (13, 10),
        (11, 8),
        (12, 9),
        (16, 13),
    ]
    rows = hl(pairs)
    rows[-1] = (14.0, 16.0, 13.0, 16.0)
    result = w_bottom.scan(bars_from_ohlc(rows))
    events = {e.subtype_id: detail(e) for e in result.events}
    assert {e.t0 for e in result.events} == {12} and list(result.states[12]) == [1, 1]
    assert (events["LW"]["l1_x"], events["LW"]["l2_x"]) == (1, 10) and (events["LW_lower_second"]["l1_x"], events["LW_lower_second"]["l2_x"]) == (4, 10)


def test_an_invalid_row_never_decides_a_wave_or_an_undercut() -> None:
    # the same 13 bars with an invalid row (no Open, High 1000) after the first L1's confirmation:
    # its High must not break the wave, so the chain through it is unknown and the chain after it still fires
    pairs: list[tuple[float, float]] = [
        (12, 11),
        (10, 7),
        (11, 8),
        (12, 10),
        (11, 9),
        (12, 10),
        (13, 11),
        (15, 12),
        (14, 11),
        (13, 10),
        (11, 8),
        (12, 9),
        (16, 13),
    ]
    rows = hl(pairs)
    rows[-1] = (14.0, 16.0, 13.0, 16.0)
    rows.insert(3, (np.nan, 1000.0, 9.0, 10.0))
    result = w_bottom.scan(bars_from_ohlc(rows))
    last = len(rows) - 1
    assert list(result.states[last]) == [-1, 1]
    assert [(e.subtype_id, detail(e)["l1_x"]) for e in result.events] == [("LW_lower_second", 5)]
    assert result.unknown_reasons == (("LW", last, "missing_or_invalid_bar_in_pattern"),)


def test_landmarks_that_share_a_bar_are_not_a_wave() -> None:
    # bottom (9, 10, 11) and top (11, 12, 13) share bar 11: no complete wave between the bottoms
    rows = [*zigzag([110.0, 100.0, 102.0]), *[(c, c + 0.2, c - 0.2, c) for c in (101.5, 101.2, 100.9, 101.6, 102.3, 103.0)]]
    bars = bars_from_ohlc(rows)
    assert not w_bottom.scan(bars).events
    assert [(m.subtype_id, m.failed_rule, m.decision_day) for m in w_bottom.near_misses(bars)] == [("LW", "shares_bars", 17)]


def test_an_undercut_before_the_breakout_is_a_near_miss() -> None:
    # the dip below both bottoms is confirmed only by the breakout bar itself, so it cannot serve as L2
    rows = [*zigzag([110.0, 100.0, 110.0, 101.0, 105.0]), (100.0, 104.2, 99.5, 100.0), (110.5, 111.0, 100.5, 110.5)]
    bars = bars_from_ohlc(rows)
    assert not w_bottom.scan(bars).events
    assert [(m.failed_rule, m.decision_day) for m in w_bottom.near_misses(bars)] == [("undercut", len(rows) - 1)]


def test_w_bottom_waits_at_most_sixty_sessions_after_l2() -> None:
    rows = zigzag([110.0, 100.0, 110.0, 101.0, 109.0])
    quiet = [(109.0, 109.4, 108.6, 109.0)] * 70
    bars = bars_from_ohlc([*rows, *quiet, (109.0, 113.0, 108.9, 112.9)])
    assert not w_bottom.scan(bars).events
    (miss,) = [m for m in w_bottom.near_misses(bars) if m.failed_rule == "no_breakout_in_60"]
    assert miss.decision_day == detail(miss)["l2_z"] + 60


def bounce_rows(rise_bars: int, drop: list[float], reclaim: list[float], high: float = 108.0) -> list[tuple[float, float, float, float]]:
    """Fall to A (99.8), rise `rise_bars` bars to `high`, then `drop` closes (the last undercuts A) and `reclaim` closes."""
    rows = zigzag([112.0, 100.0])
    step = (high - 100.0) / rise_bars
    rows += [(c, c + 0.2, c - 0.2, c) for c in (100.0 + step * k for k in range(1, rise_bars + 1))]
    rows += [(c, c + 0.2, c - 0.2, c) for c in (*drop, *reclaim)]
    return rows


def cell(side: str, mode: str, bc: int, ca: int, deviation: bool = False) -> str:
    return two_b.subtype_id(side, mode, bc, ca, deviation)


def fired(result: object) -> set[str]:
    return {event.subtype_id for event in result.events}  # type: ignore[attr-defined]


def test_fast_drop_is_a_strict_and_loose_2b_and_names_its_key_points() -> None:
    rows = bounce_rows(7, [96.0], [97.0, 101.0])  # B at 108, one bar to C (low 95.8), reclaim on the 2nd bar after C
    result = two_b.scan(bars_from_ohlc(rows))
    assert {cell("bottom", "strict", 5, 3), cell("bottom", "loose", 5, 3), cell("bottom", "strict", 3, 2), cell("bottom", "loose", 10, 5)} <= fired(result)
    event = next(e for e in result.events if e.subtype_id == cell("bottom", "strict", 5, 3))
    d = detail(event)
    assert d["a_level"] == pytest.approx(99.8) and d["c_price"] == pytest.approx(95.8) and d["c"] == d["b"] + 1 and d["reclaim"] == event.t0 == d["c"] + 2
    assert d["rebound_atr"] == pytest.approx(8.4, abs=0.01) and event.window_start == d["a_x"] - 1
    assert d["variant"] == "cross" and d["reverse_wave"] is False and d["c_mark_x"] == d["c"] and d["c_mark_z"] == d["c"] + 1


def test_slow_drop_forms_a_top_structure_so_only_loose_fires() -> None:
    rows = bounce_rows(7, [104.0, 100.5, 96.0], [101.0])
    result = two_b.scan(bars_from_ohlc(rows))
    assert cell("bottom", "loose", 5, 3) in fired(result) and cell("bottom", "strict", 5, 3) not in fired(result)
    misses = two_b.near_misses(bars_from_ohlc(rows))
    assert {(m.subtype_id, m.failed_rule) for m in misses} >= {(cell("bottom", "strict", 5, 3), "b_reverse_wave")}


def test_long_bounce_fails_the_loose_version_only() -> None:
    rows = bounce_rows(12, [96.0], [101.0])
    result = two_b.scan(bars_from_ohlc(rows))
    assert cell("bottom", "strict", 5, 3) in fired(result) and cell("bottom", "loose", 5, 3) not in fired(result)
    assert (cell("bottom", "loose", 5, 3), "bounce_too_long") in {(m.subtype_id, m.failed_rule) for m in two_b.near_misses(bars_from_ohlc(rows))}


def test_c_must_come_within_n_bc_bars_of_b() -> None:
    rows = bounce_rows(7, [107.5, 107.0, 106.5, 106.0, 105.0, 104.0, 99.0, 96.0], [101.0])  # B..C is 8 bars
    result = two_b.scan(bars_from_ohlc(rows))
    assert cell("bottom", "loose", 10, 3) in fired(result) and cell("bottom", "loose", 5, 3) not in fired(result)
    assert any(m.failed_rule == "bc_window" for m in two_b.near_misses(bars_from_ohlc(rows)))


def test_reclaim_must_come_within_n_ca_bars_after_c() -> None:
    rows = bounce_rows(7, [96.0], [96.5, 97.0, 98.0, 101.0])  # first close above A is the 4th bar after C
    result = two_b.scan(bars_from_ohlc(rows))
    assert cell("bottom", "strict", 5, 5) in fired(result) and cell("bottom", "strict", 5, 3) not in fired(result)
    (miss,) = [m for m in two_b.near_misses(bars_from_ohlc(rows)) if m.subtype_id == cell("bottom", "strict", 5, 3)]
    assert miss.failed_rule == "reclaim_window" and miss.decision_day == detail(miss)["c"] + 3


def test_rebound_is_measured_after_the_landmark_is_confirmed() -> None:
    # A's confirming bar reaches 102.2 (2.4 ATR over A, which alone would have passed); afterwards the highest High
    # is 101.2, a rebound of only 1.4 ATR over A (99.8): the 2B fails on `rebound` and nothing else.
    def rows_with(peak: float) -> list[tuple[float, float, float, float]]:
        return [*zigzag([112.0, 100.0]), (101.0, 102.2, 100.5, 101.0), (101.0, peak, 100.8, 101.0), (99.0, 99.2, 98.8, 99.0), (101.0, 101.2, 100.8, 101.0)]

    bars = bars_from_ohlc(rows_with(101.2))
    assert not fired(two_b.scan(bars))
    misses = {(m.subtype_id, m.failed_rule) for m in two_b.near_misses(bars)}
    assert {(cell("bottom", "strict", 5, 3), "rebound"), (cell("bottom", "loose", 5, 3), "rebound")} <= misses
    assert cell("bottom", "loose", 5, 3) in fired(two_b.scan(bars_from_ohlc(rows_with(101.4))))  # 1.6 ATR
    top = two_b.scan(bars_from_ohlc(mirror(rows_with(101.2))), "top")
    assert not fired(top) and any(m.failed_rule == "rebound" for m in two_b.near_misses(bars_from_ohlc(mirror(rows_with(101.2))), "top"))


def test_no_event_without_a_reclaim() -> None:
    assert not fired(two_b.scan(bars_from_ohlc(bounce_rows(7, [96.0], [96.5, 97.0, 97.5, 98.0, 98.5, 99.0]))))


C_BAR = 13 + 7  # first bar of `drop` in bounce_rows(7, ...): the break below A


def unknown_cells(result: Any) -> set[str]:
    return {sid for sid, _, _ in result.unknown_reasons}


def test_a_valid_no_reclaim_is_a_proven_negative_not_unknown() -> None:
    bars = bars_from_ohlc(bounce_rows(7, [96.0], [96.5, 97.0, 97.5, 98.0]))
    result = two_b.scan(bars)
    assert not fired(result) and not result.unknown_reasons and not (result.states == -1).any()
    assert (cell("bottom", "strict", 5, 3), "reclaim_window") in {(m.subtype_id, m.failed_rule) for m in two_b.near_misses(bars)}


@pytest.mark.parametrize("side", ["bottom", "top"])
def test_a_missing_bar_between_c_and_the_reclaim_is_unknown_never_stitched(side: str) -> None:
    rows = bounce_rows(7, [96.0], [97.0, 101.0])  # reclaim on C + 2
    clean = bars_from_ohlc(rows if side == "bottom" else mirror(rows))
    assert cell(side, "strict", 5, 3) in fired(two_b.scan(clean, side))
    mid = bars_from_ohlc(rows if side == "bottom" else mirror(rows), gaps=(C_BAR + 1,))  # the bar between C and the reclaim
    result = two_b.scan(mid, side)
    assert not fired(result)
    assert cell(side, "strict", 5, 3) in unknown_cells(result) and cell(side, "loose", 5, 3) in unknown_cells(result)
    assert {sid for sid, d, _ in result.unknown_reasons if d == C_BAR + 1} == unknown_cells(result)  # on the first missing bar itself
    assert (result.states == -1).sum() == len(result.unknown_reasons)
    assert not two_b.near_misses(mid, side)  # an undeterminable case is never a negative example


def test_a_missing_bar_before_a_late_reclaim_or_before_the_deadline_is_unknown() -> None:
    rows = bounce_rows(7, [96.0], [96.5, 97.0, 98.0, 101.0, 101.5])  # reclaim on C + 4: only the n_CA = 5 cells see it
    assert cell("bottom", "strict", 5, 5) in fired(two_b.scan(bars_from_ohlc(rows)))
    gapped = two_b.scan(bars_from_ohlc(rows, gaps=(C_BAR + 2,)))
    assert cell("bottom", "strict", 5, 5) not in fired(gapped) and cell("bottom", "strict", 5, 5) in unknown_cells(gapped)
    # without any reclaim, a missing bar before the n_CA = 3 deadline is unknown while the clean version is a valid negative
    nothing = bounce_rows(7, [96.0], [96.5, 97.0, 97.5, 98.0])
    assert cell("bottom", "strict", 5, 3) not in unknown_cells(two_b.scan(bars_from_ohlc(nothing)))
    cut = two_b.scan(bars_from_ohlc(nothing, gaps=(C_BAR + 2,)))
    assert cell("bottom", "strict", 5, 3) in unknown_cells(cut) and not fired(cut)
    # a reclaim that arrives before the missing bar still counts (the later hole is past the event)
    early = two_b.scan(bars_from_ohlc(bounce_rows(7, [96.0], [101.0, 101.5, 102.0]), gaps=(C_BAR + 3,)))
    assert cell("bottom", "strict", 5, 3) in fired(early)


def assert_same_day_truncation(scan_fn: Any, rows: list[tuple[float, float, float, float]], gaps: tuple[int, ...], start: int) -> Any:
    """Extend the data one bar at a time: every already decided day keeps its state and its reason."""
    full = scan_fn(bars_from_ohlc(rows, gaps=gaps))
    full_reasons = {(sid, day): why for sid, day, why in full.unknown_reasons}
    for end in range(start, len(rows)):
        cut = scan_fn(bars_from_ohlc(rows[: end + 1], gaps=tuple(g for g in gaps if g <= end)))
        assert np.array_equal(cut.states[: end + 1], full.states[: end + 1]), end
        assert {(sid, day): why for sid, day, why in cut.unknown_reasons} == {k: v for k, v in full_reasons.items() if k[1] <= end}, end
    return full


@pytest.mark.parametrize("side", ["bottom", "top"])
@pytest.mark.parametrize(
    ("reclaim", "gap_offset"),
    [([97.0, 101.0], 1), ([96.5, 97.0, 98.0, 101.0, 101.5], 2), ([96.5, 97.0, 97.5, 98.0, 98.5, 99.0], 1), ([96.5, 97.0, 97.5, 98.0, 98.5, 99.0], 2)],
)
def test_unknown_sits_on_the_first_missing_bar_and_never_moves_with_later_data(side: str, reclaim: list[float], gap_offset: int) -> None:
    rows = bounce_rows(7, [96.0], reclaim)
    rows = rows if side == "bottom" else mirror(rows)
    gap = C_BAR + gap_offset
    full = assert_same_day_truncation(lambda b: two_b.scan(b, side), rows, (gap,), gap)
    assert unknown_cells(full) and {day for _, day, _ in full.unknown_reasons} == {gap}
    assert (full.states[gap] == -1).any() and not (full.states[gap + 1 :] == -1).any()


def test_deviation_flavor_needs_the_close_at_c_below_half_of_sma240() -> None:
    rows = bounce_rows(7, [96.0], [97.0, 101.0])
    assert cell("bottom", "strict", 5, 3, True) in fired(two_b.scan(bars_from_ohlc(rows, sma240=200.0)))
    assert cell("bottom", "strict", 5, 3, True) not in fired(two_b.scan(bars_from_ohlc(rows, sma240=150.0)))
    assert cell("bottom", "strict", 5, 3) in fired(two_b.scan(bars_from_ohlc(rows, sma240=150.0)))
    assert not np.isfinite(bars_from_ohlc(rows).values("SMA240")).any()
    assert cell("bottom", "strict", 5, 3, True) not in fired(two_b.scan(bars_from_ohlc(rows)))  # no SMA240: not true


def test_the_cmark_flavor_also_waits_for_the_landmark_at_c() -> None:
    # C (a wide bar) breaks A; the next bar sits inside C but already closes back above A (fast reclaim);
    # C's own bottom landmark is confirmed only by the bar after that.
    wide_c = (99.0, 101.0, 95.8, 96.5)
    inside_reclaim = (100.5, 100.9, 96.0, 100.5)
    rows = [*bounce_rows(7, [], []), wide_c, inside_reclaim, (101.5, 102.0, 100.0, 101.5)]
    events = {e.subtype_id: e for e in two_b.scan(bars_from_ohlc(rows)).events}
    plain, marked = events[cell("bottom", "strict", 5, 2)], events[two_b.subtype_id("bottom", "strict", 5, 2, cmark=True)]
    assert (plain.t0, marked.t0) == (C_BAR + 1, C_BAR + 2)
    assert detail(plain)["c_mark_z"] is None and detail(marked)["c_mark_z"] == C_BAR + 2  # never a confirmation from a later day
    late = [*bounce_rows(7, [], []), wide_c, inside_reclaim, (100.8, 100.9, 99.9, 100.8), (101.5, 102.0, 100.0, 101.5)]
    fired_late = fired(two_b.scan(bars_from_ohlc(late)))
    assert cell("bottom", "strict", 5, 2) in fired_late and two_b.subtype_id("bottom", "strict", 5, 2, cmark=True) not in fired_late
    assert two_b.subtype_id("bottom", "strict", 5, 3, cmark=True) in fired_late


def test_the_near_a_variant_turns_close_to_a_without_crossing_it() -> None:
    # 〈2B結構〉03:15-03:28: the second low (100.0) stays within 0.5 ATR above A (99.8) and turns up there
    rows = bounce_rows(7, [104.0, 100.2], [101.0])
    result = two_b.scan(bars_from_ohlc(rows))
    near = [e for e in result.events if "_near_" in e.subtype_id]
    assert near and {e.t0 for e in near} == {C_BAR + 2} and all(detail(e)["variant"] == "near_a" for e in near)
    assert two_b.near_subtype_id("bottom", "loose", 5) in fired(result)
    assert not [e for e in result.events if "_near_" not in e.subtype_id]  # A never crossed: no typical 2B
    far = two_b.scan(bars_from_ohlc(bounce_rows(7, [104.0, 101.2], [102.0])))  # 1.2 ATR above A: not near
    assert not [e for e in far.events if "_near_" in e.subtype_id]


def test_the_move_before_a_is_recorded_not_gated() -> None:
    rows = [(112.0, 112.2, 111.8, 112.0)] * 60 + bounce_rows(7, [96.0], [97.0, 101.0])
    event = next(e for e in two_b.scan(bars_from_ohlc(rows)).events if e.subtype_id == cell("bottom", "strict", 5, 3))
    d = detail(event)
    assert d["prior_move_atr"] == pytest.approx(12.4) and d["swing_ratio"] == pytest.approx(8.4 / 12.4, abs=1e-3)


def test_top_2b_is_the_mirror_image() -> None:
    rows = bounce_rows(7, [96.0], [97.0, 101.0])
    bottom = two_b.scan(bars_from_ohlc(rows))
    top = two_b.scan(bars_from_ohlc(mirror(rows)), "top")
    assert {s.replace("_top_", "_bottom_") for s in fired(top)} == {s for s in fired(bottom) if not s.endswith("_dev")}
    assert {(e.t0) for e in top.events} == {e.t0 for e in bottom.events if not e.subtype_id.endswith("_dev")}
    assert two_b.pattern_id("top") == "LEI_2B_TOP" and len(two_b.subtype_ids("bottom")) == 78 and len(two_b.subtype_ids("top")) == 42


def test_ema_restart_warms_up_and_restarts_after_a_gap() -> None:
    close = np.full(700, 10.0)
    valid = np.ones(700, dtype=bool)
    valid[400] = False
    out = ema_restart(close, valid, 120, 240)
    assert np.isnan(out[:240]).all() and out[240] == pytest.approx(10.0)
    assert np.isnan(out[400:641]).all() and out[641] == pytest.approx(10.0)
    ramp = ema_restart(np.arange(1.0, 301.0, dtype=np.float64), np.ones(300, dtype=bool), 120, 240)
    alpha = 2 / 121
    expected = 1.0
    for value in range(2, 242):
        expected = alpha * value + (1 - alpha) * expected
    assert ramp[240] == pytest.approx(expected)


def walk(seed: int, n: int = 1600) -> pd.DataFrame:
    """A random walk with ranges, volume and a few missing days, in the shape `detector_frame` reads."""
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    spread = rng.uniform(0.002, 0.03, n)
    high = close * (1 + spread * rng.uniform(0.2, 1, n))
    low = close * (1 - spread * rng.uniform(0.2, 1, n))
    open_ = low + (high - low) * rng.uniform(0.1, 0.9, n)
    frame = pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "VolumeLots": rng.uniform(500, 1500, n), "Quality": True},
        index=pd.date_range("2010-01-04", periods=n, freq="B"),
    )
    for position in rng.choice(np.arange(300, n - 5), size=3, replace=False):
        frame.iloc[position, frame.columns.get_loc("Quality")] = False
    return frame


def squeeze_walk(seed: int) -> pd.DataFrame:
    """Flat stretches with a tight cluster of averages, each ended by one large volume breakout day."""
    rng = np.random.default_rng(seed)
    closes: list[float] = []
    volume: list[float] = []
    price = 100.0
    for _ in range(9):
        for _ in range(170):
            price *= 1 + rng.normal(0, 0.003)
            closes.append(price)
            volume.append(float(rng.uniform(800, 1200)))
        price *= 1.06
        closes.append(price)
        volume.append(4000.0)
    close = np.array(closes)
    n = len(close)
    prev = np.concatenate(([close[0]], close[:-1]))
    frame = pd.DataFrame(
        {
            "Open": prev,
            "High": np.maximum(close, prev) * 1.0005,
            "Low": np.minimum(close, prev) * 0.9995,
            "Close": close,
            "VolumeLots": volume,
            "Quality": True,
        },
        index=pd.date_range("2010-01-04", periods=n, freq="B"),
    )
    return frame


def detector_inputs(prepared: pd.DataFrame) -> Bars:
    return Bars.from_frame(detector_frame("9999", prepared))


def all_events(bars: Bars) -> list[object]:
    from research_core.patterns import squeeze_v1

    found: list[object] = [
        *lei_v1.scan(bars).events,
        *entry_rows.scan(bars).events,
        *w_bottom.scan(bars).events,
        *two_b.scan(bars, "bottom").events,
        *two_b.scan(bars, "top").events,
    ]
    for key in squeeze_v1.VARIANTS:
        found += squeeze_v1.scan(bars, key).events
    return found


def all_near_misses(bars: Bars) -> list[object]:
    from research_core.patterns import squeeze_v1

    found: list[object] = [
        *lei_v1.near_misses(bars),
        *entry_rows.near_misses(bars),
        *w_bottom.near_misses(bars),
        *two_b.near_misses(bars, "bottom"),
        *two_b.near_misses(bars, "top"),
    ]
    for key in squeeze_v1.VARIANTS:
        found += squeeze_v1.near_misses(bars, key)
    return found


def test_events_and_near_misses_do_not_use_data_after_their_day() -> None:
    """Cut the rows after the event day, recompute the indicators and rerun: the same record comes back."""
    checked: dict[str, int] = {}
    for prepared in (walk(1), walk(2), walk(3), squeeze_walk(4), squeeze_walk(5)):
        bars = detector_inputs(prepared)
        for kind, records in (("event", all_events(bars)), ("near_miss", all_near_misses(bars))):
            families: dict[str, list[object]] = {}
            for record in records:
                families.setdefault(re.sub(r"_bc\d+(_ca\d+)?", "", getattr(record, "subtype_id")), []).append(record)
            for family, members in families.items():
                chosen = [members[i] for i in sorted({0, len(members) // 3, 2 * len(members) // 3, len(members) - 1})]
                for record in chosen:
                    day = record.t0 if kind == "event" else record.decision_day  # type: ignore[attr-defined]
                    cut = detector_inputs(prepared.iloc[: day + 1])
                    assert record in (all_events(cut) if kind == "event" else all_near_misses(cut)), (kind, day, record)
                    checked[f"{kind}:{family}"] = checked.get(f"{kind}:{family}", 0) + 1
    seen = {key.split(":")[1] for key in checked if key.startswith("event")}
    assert (
        {"LS_bottom", "LS_top", entry_rows.LS_ID, entry_rows.LP_ID, "LW", "SQ-L"} <= seen
        and any(s.startswith("2B_bottom") for s in seen)
        and any(s.startswith("2B_top") for s in seen)
    )
    assert {"SQ-W", "SQ-F"} <= seen, seen
    assert {"LS_bottom_scaled", "LW_lower_second"} <= seen and any("_near_" in s for s in seen) and any(s.endswith("_cmark") for s in seen), seen
    assert any(key.startswith("near_miss") for key in checked)


ENTRY_TAIL = [*BOTTOM[:3], (8.8, 11.5, 8.6, 11.0)]  # a bottom landmark (X Low 8) confirmed on the last bar, Close 11


def entry_bars(prefix_low_at: int | None, sma60: list[float] | None = None, n_prefix: int = 65, gaps: tuple[int, ...] = ()) -> Bars:
    """Flat bars (Low 19.8) followed by `ENTRY_TAIL` (X Low 8, Z Close 11).

    With `prefix_low_at`, a small earlier structure (Low 5, already confirmed three bars later) sits there,
    so the final structure's Low of 8 is not the lowest Low of the 60 sessions ending at its X.
    """
    prefix = [(20.0, 20.2, 19.8, 20.0)] * n_prefix
    if prefix_low_at is not None:
        prefix[prefix_low_at : prefix_low_at + 3] = [(6.0, 7.0, 5.0, 6.0), (6.5, 7.0, 6.0, 6.5), (7.0, 12.0, 6.5, 11.5)]
    rows = [*prefix, *ENTRY_TAIL]
    frame = pd.DataFrame(rows, columns=pd.Index(["Open", "High", "Low", "Close"]), index=pd.date_range("2010-01-04", periods=len(rows), freq="B"))
    frame["Volume"] = 100.0
    frame["ATR14"] = 1.0
    frame["SMA60"] = np.linspace(5.0, 10.5, len(rows)) if sma60 is None else sma60
    for position in gaps:
        frame.iloc[position, :4] = np.nan
    return Bars.from_frame(frame)


def test_ls_after_decline_needs_the_structure_low_to_be_the_60_session_lowest() -> None:
    bars = entry_bars(None)
    (event,) = entry_rows.scan(bars).events
    assert event.subtype_id == entry_rows.LS_ID and event.t0 == len(bars) - 1 and detail(event)["low60"] == 8.0
    assert not entry_rows.near_misses(bars)


def test_lp_needs_a_non_lowest_low_close_above_sma60_and_a_rising_sma60() -> None:
    bars = entry_bars(60)  # a Low of 5 inside the 60 sessions ending at X
    last = len(bars) - 1
    (event,) = [e for e in entry_rows.scan(bars).events if e.t0 == last]
    assert event.subtype_id == entry_rows.LP_ID and detail(event)["low60"] == 5.0 and detail(event)["sma60_rising"] is True
    misses = [m for m in entry_rows.near_misses(bars) if m.decision_day == last]
    assert [(m.subtype_id, m.failed_rule) for m in misses] == [(entry_rows.LS_ID, "not_lowest_in_60")]


def test_lp_near_misses_name_the_failed_trend_rule() -> None:
    n = 65 + len(ENTRY_TAIL)
    flat = entry_bars(60, [10.0] * n)
    last = n - 1

    def at_last(bars: Bars) -> set[tuple[str, str]]:
        return {(m.subtype_id, m.failed_rule) for m in entry_rows.near_misses(bars) if m.decision_day == last}

    assert not [e for e in entry_rows.scan(flat).events if e.t0 == last]
    assert at_last(flat) == {(entry_rows.LS_ID, "not_lowest_in_60"), (entry_rows.LP_ID, "sma60_not_rising")}
    below = entry_bars(60, list(np.linspace(8.0, 12.0, n)))  # rising but Close (11) below SMA60 (12)
    assert not [e for e in entry_rows.scan(below).events if e.t0 == last]
    assert (entry_rows.LP_ID, "close_below_sma60") in at_last(below)
    both_fail = entry_bars(60, list(np.linspace(14.0, 12.0, n)))  # falling and below: two rules fail, so no LP near miss
    assert entry_rows.LP_ID not in {subtype for subtype, _ in at_last(both_fail)}


def reasons_at(scan: Any, day: int) -> dict[str, str]:
    return {sid: reason for sid, d, reason in scan.unknown_reasons if d == day}


def test_a_structure_without_60_earlier_sessions_is_unknown_not_false() -> None:
    bars = entry_bars(None, n_prefix=40)
    scan = entry_rows.scan(bars)
    last = len(bars) - 1
    assert not scan.events and not entry_rows.near_misses(bars)
    assert list(scan.states[last]) == [-1, -1]
    assert reasons_at(scan, last) == dict.fromkeys(entry_rows.SUBTYPES, entry_rows.UNKNOWN_SHORT)


def test_a_missing_bar_in_the_60_window_makes_both_rows_unknown() -> None:
    n = 65 + len(ENTRY_TAIL)
    last = n - 1
    x = 65 + 1  # the structure low bar of BOTTOM
    for broken in (x - 59, x - 30, 64):  # first bar of the window, the middle, the last flat bar before the shape
        for prefix_low_at in (None, 60):
            bars = entry_bars(prefix_low_at, gaps=(broken,))
            scan = entry_rows.scan(bars)
            assert not [e for e in scan.events if e.t0 == last] and not [m for m in entry_rows.near_misses(bars) if m.decision_day == last]
            assert list(scan.states[last]) == [-1, -1], (broken, prefix_low_at)
            assert set(reasons_at(scan, last).values()) == {entry_rows.UNKNOWN_GAP}
    outside = entry_bars(None, gaps=(x - 60,))  # one bar before the window: it does not matter
    assert [e.subtype_id for e in entry_rows.scan(outside).events if e.t0 == last] == [entry_rows.LS_ID]


def test_a_gap_cannot_hide_a_lower_low_so_ls_is_not_reported() -> None:
    # The Low of 5 sits at bars 60..62; blanking one of them must not turn the structure into a proven LS.
    clean = entry_bars(60)
    last = len(clean) - 1
    assert [e.subtype_id for e in entry_rows.scan(clean).events if e.t0 == last] == [entry_rows.LP_ID]
    hidden = entry_bars(60, gaps=(60,))
    scan = entry_rows.scan(hidden)
    assert not [e for e in scan.events if e.t0 == last] and scan.states[last, 0] == -1 and scan.states[last, 1] == -1


def test_missing_sma60_makes_only_lp_unknown_and_keeps_ls_verdicts() -> None:
    n = 65 + len(ENTRY_TAIL)
    last = n - 1
    for hole in (last, last - 20):  # SMA60 at t0, SMA60 at t0 - 20
        sma = list(np.linspace(5.0, 10.5, n))
        sma[hole] = np.nan
        lp_case = entry_bars(60, sma)  # not the 60-session lowest: LS is proven false, LP cannot be decided
        scan = entry_rows.scan(lp_case)
        assert list(scan.states[last]) == [0, -1] and reasons_at(scan, last) == {entry_rows.LP_ID: entry_rows.UNKNOWN_SMA}
        assert not [e for e in scan.events if e.t0 == last]
        assert {m.subtype_id for m in entry_rows.near_misses(lp_case) if m.decision_day == last} == {entry_rows.LS_ID}  # LP is not a near miss
        ls_case = entry_bars(None, sma)  # lowest: LS stays true whatever the SMA, LP is proven false by exclusion
        scan = entry_rows.scan(ls_case)
        assert list(scan.states[last]) == [1, 0] and [e.subtype_id for e in scan.events if e.t0 == last] == [entry_rows.LS_ID]


def test_undeterminable_structures_are_never_near_misses_even_on_a_full_walk() -> None:
    bars = detector_inputs(walk(1))
    structures = find_structures(bars)
    scan = entry_rows.scan(bars, structures)
    unknown = {(sid, day) for sid, day, _ in scan.unknown_reasons}
    assert unknown, "the walk should contain structures whose 60-session window is incomplete or short"
    for m in entry_rows.near_misses(bars, structures):
        assert (m.subtype_id, m.decision_day) not in unknown


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_ls_and_lp_are_mutually_exclusive_and_follow_their_rules(seed: int) -> None:
    bars = detector_inputs(walk(seed))
    structures = find_structures(bars)
    scan = entry_rows.scan(bars, structures)
    assert not ((scan.states[:, 0] == 1) & (scan.states[:, 1] == 1)).any()
    ls = {e.t0 for e in scan.events if e.subtype_id == entry_rows.LS_ID}
    lp = {e.t0 for e in scan.events if e.subtype_id == entry_rows.LP_ID}
    assert ls and lp and not ls & lp
    sma, close, low = bars.values("SMA60"), bars.values("Close"), bars.values("Low")
    by_z = {s.z: s for s in structures.bottoms}
    for z in ls:
        assert by_z[z].level <= np.nanmin(low[by_z[z].x - 59 : by_z[z].x + 1])
    for z in lp:
        assert by_z[z].level > np.nanmin(low[by_z[z].x - 59 : by_z[z].x + 1])
        assert close[z] > sma[z] > sma[z - 20]
    for m in entry_rows.near_misses(bars, structures):
        assert m.decision_day not in ls or m.subtype_id != entry_rows.LS_ID
        assert m.decision_day not in lp or m.subtype_id != entry_rows.LP_ID


def test_ls_and_lp_events_are_unchanged_when_the_rows_after_t0_are_cut() -> None:
    prepared = walk(2)
    bars = detector_inputs(prepared)
    for event in entry_rows.scan(bars).events:
        assert event in entry_rows.scan(detector_inputs(prepared.iloc[: event.t0 + 1])).events
    for miss in entry_rows.near_misses(bars):
        assert miss in entry_rows.near_misses(detector_inputs(prepared.iloc[: miss.decision_day + 1]))
