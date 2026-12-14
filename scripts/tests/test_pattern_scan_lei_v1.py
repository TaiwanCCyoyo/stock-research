"""Synthetic contracts for the Lei structure, W bottom and 2B detectors (cards LS/LW/2B v0.1)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core.patterns import lei_v1
from research_core.patterns.indicator_frame_v1 import detector_frame, ema_restart
from research_core.patterns.lei_v1 import two_b, w_bottom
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


def test_bottom_structure_skips_contained_bar_and_confirms_at_z() -> None:
    structures = find_structures(bars_from_ohlc(BOTTOM, atr=1.0))
    (s,) = structures.bottoms
    # bar 2 sits inside bar 1 (High 9.0 <= 9.5, Low 8.5 >= 8.0): it cannot be Y.
    assert (s.x, s.y, s.z, s.confirmed_at) == (1, 3, 4, 4)
    assert s.level == 8.0 and s.extent == 11.5 and s.size_atr == pytest.approx(3.5)
    assert not structures.tops


def test_equal_high_and_low_counts_as_contained() -> None:
    rows = [BOTTOM[0], BOTTOM[1], (8.7, 9.5, 8.0, 8.8), *BOTTOM[3:]]
    assert [(s.x, s.y, s.z) for s in find_structures(bars_from_ohlc(rows)).bottoms] == [(1, 3, 4)]


def test_scale_gate_records_a_too_small_near_miss() -> None:
    structures = find_structures(bars_from_ohlc(BOTTOM, atr=3.0))  # needs 4.5, range is 3.5 (>= 3.0)
    assert not structures.bottoms
    (miss,) = structures.near_misses
    assert (miss.decision_day, miss.failed_rule, miss.subtype_id) == (4, "too_small", "LS_bottom")
    assert detail(miss)["size_atr"] == pytest.approx(3.5 / 3.0, abs=1e-3)
    assert not find_structures(bars_from_ohlc(BOTTOM, atr=4.0)).near_misses  # below 1.0 ATR: not even a near miss


def test_lower_low_restarts_the_search_and_a_missing_row_resets_the_series() -> None:
    rows = [BOTTOM[0], BOTTOM[1], (8.6, 9.2, 7.5, 7.8), *BOTTOM[3:]]  # bar 2 undercuts X: it becomes the new X
    rows = [*rows[:3], (8.0, 9.4, 7.7, 8.8), (9.0, 11.0, 8.5, 10.5), (10.0, 12.0, 9.5, 11.5)]
    found = find_structures(bars_from_ohlc(rows)).bottoms
    assert [(s.x, s.y, s.z) for s in found] == [(2, 3, 4)]
    assert not find_structures(bars_from_ohlc(BOTTOM, gaps=(3,))).bottoms


def test_top_structure_is_the_exact_mirror() -> None:
    (b,) = find_structures(bars_from_ohlc(BOTTOM)).bottoms
    top = find_structures(bars_from_ohlc(mirror(BOTTOM))).tops
    assert [(s.x, s.y, s.z) for s in top] == [(b.x, b.y, b.z)]
    assert top[0].level == pytest.approx(200 - 8.0) and top[0].extent == pytest.approx(200 - 11.5)


def test_invalid_at_is_the_first_later_close_beyond_the_level() -> None:
    rows = [*BOTTOM, (11.0, 11.2, 10.0, 10.5), (10.5, 10.6, 7.9, 7.95), (8.0, 8.1, 7.0, 7.5)]
    (s,) = find_structures(bars_from_ohlc(rows)).bottoms
    assert s.pierced_at == 6 and s.invalid_at == 6  # close 7.95 < 8.0


def test_ls_scan_events_use_the_confirmation_day() -> None:
    result = lei_v1.scan(bars_from_ohlc(BOTTOM))
    (event,) = result.events
    assert (event.subtype_id, event.t0, event.window_start) == ("LS_bottom", 4, 1)
    assert detail(event)["level"] == 8.0 and result.states[4, 0] == 1


W_POINTS = [110.0, 100.0, 110.0, 101.0, 112.0]  # L1 99.8, T high 110.2, L2 100.8 (higher), then breakout


def test_w_bottom_fires_on_the_first_close_above_the_neckline() -> None:
    bars = bars_from_ohlc(zigzag(W_POINTS))
    (event,) = w_bottom.scan(bars).events
    details = detail(event)
    assert details["neckline"] == pytest.approx(110.2) and details["l1_level"] == pytest.approx(99.8) and details["l2_level"] == pytest.approx(100.8)
    assert bars.values("Close")[event.t0] > 110.2 and bars.values("Close")[event.t0 - 1] <= 110.2
    assert details["l1_x"] < details["t_x"] < details["l2_x"] and details["l1_z"] < details["t_x"] and details["t_z"] < details["l2_x"]


def test_w_bottom_requires_a_second_bottom_not_below_the_first() -> None:
    bars = bars_from_ohlc(zigzag([110.0, 100.0, 110.0, 98.0, 112.0]))
    assert not w_bottom.scan(bars).events
    assert {m.failed_rule for m in w_bottom.near_misses(bars)} == {"second_bottom_lower"}


def test_w_bottom_legs_need_six_kept_bars() -> None:
    bars = bars_from_ohlc([*zigzag([110.0, 100.0, 104.0]), *zigzag([104.0, 101.0, 112.0], step=0.5)[1:]])  # L1 -> T is four bars, T -> L2 six
    assert not w_bottom.scan(bars).events
    assert "leg_too_short" in {m.failed_rule for m in w_bottom.near_misses(bars)}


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
    assert d["rebound_atr"] == pytest.approx(8.4, abs=0.01) and event.window_start == d["a_x"]


def test_slow_drop_forms_a_top_structure_so_only_loose_fires() -> None:
    rows = bounce_rows(7, [104.0, 100.5, 96.0], [101.0])
    result = two_b.scan(bars_from_ohlc(rows))
    assert cell("bottom", "loose", 5, 3) in fired(result) and cell("bottom", "strict", 5, 3) not in fired(result)
    misses = two_b.near_misses(bars_from_ohlc(rows))
    assert {(m.subtype_id, m.failed_rule) for m in misses} >= {(cell("bottom", "strict", 5, 3), "b_is_structure")}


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


def test_rebound_is_measured_after_the_structure_is_confirmed() -> None:
    # A is confirmed at 102.2 (range 2.4 ATR, which alone would have passed); afterwards the highest High is
    # 101.2, a rebound of only 1.4 ATR over A (99.8): the 2B fails on `rebound` and nothing else.
    rows = [*zigzag([112.0, 100.0, 102.0]), (101.0, 101.2, 100.8, 101.0), (99.0, 99.2, 98.8, 99.0), (101.0, 101.2, 100.8, 101.0)]
    bars = bars_from_ohlc(rows)
    assert not fired(two_b.scan(bars))
    misses = {(m.subtype_id, m.failed_rule) for m in two_b.near_misses(bars)}
    assert {(cell("bottom", "strict", 5, 3), "rebound"), (cell("bottom", "loose", 5, 3), "rebound")} <= misses
    ok = [*zigzag([112.0, 100.0, 102.0]), (101.0, 101.4, 100.8, 101.0), (99.0, 99.2, 98.8, 99.0), (101.0, 101.2, 100.8, 101.0)]  # 1.6 ATR
    assert cell("bottom", "loose", 5, 3) in fired(two_b.scan(bars_from_ohlc(ok)))
    top = two_b.scan(bars_from_ohlc(mirror(rows)), "top")
    assert not fired(top) and any(m.failed_rule == "rebound" for m in two_b.near_misses(bars_from_ohlc(mirror(rows)), "top"))


def test_no_event_without_a_reclaim() -> None:
    assert not fired(two_b.scan(bars_from_ohlc(bounce_rows(7, [96.0], [96.5, 97.0, 97.5, 98.0, 98.5, 99.0]))))


def test_deviation_flavor_needs_the_close_at_c_below_half_of_sma240() -> None:
    rows = bounce_rows(7, [96.0], [97.0, 101.0])
    assert cell("bottom", "strict", 5, 3, True) in fired(two_b.scan(bars_from_ohlc(rows, sma240=200.0)))
    assert cell("bottom", "strict", 5, 3, True) not in fired(two_b.scan(bars_from_ohlc(rows, sma240=150.0)))
    assert cell("bottom", "strict", 5, 3) in fired(two_b.scan(bars_from_ohlc(rows, sma240=150.0)))
    assert not np.isfinite(bars_from_ohlc(rows).values("SMA240")).any()
    assert cell("bottom", "strict", 5, 3, True) not in fired(two_b.scan(bars_from_ohlc(rows)))  # no SMA240: not true


def test_top_2b_is_the_mirror_image() -> None:
    rows = bounce_rows(7, [96.0], [97.0, 101.0])
    bottom = two_b.scan(bars_from_ohlc(rows))
    top = two_b.scan(bars_from_ohlc(mirror(rows)), "top")
    assert {s.replace("_top_", "_bottom_") for s in fired(top)} == {s for s in fired(bottom) if not s.endswith("_dev")}
    assert {(e.t0) for e in top.events} == {e.t0 for e in bottom.events if not e.subtype_id.endswith("_dev")}
    assert two_b.pattern_id("top") == "LEI_2B_TOP" and len(two_b.subtype_ids("bottom")) == 36 and len(two_b.subtype_ids("top")) == 18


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

    found: list[object] = [*lei_v1.scan(bars).events, *w_bottom.scan(bars).events, *two_b.scan(bars, "bottom").events, *two_b.scan(bars, "top").events]
    for key in squeeze_v1.VARIANTS:
        found += squeeze_v1.scan(bars, key).events
    return found


def all_near_misses(bars: Bars) -> list[object]:
    from research_core.patterns import squeeze_v1

    found: list[object] = [*find_structures(bars).near_misses, *w_bottom.near_misses(bars), *two_b.near_misses(bars, "bottom"), *two_b.near_misses(bars, "top")]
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
                families.setdefault(getattr(record, "subtype_id").split("_bc")[0], []).append(record)
            for family, members in families.items():
                chosen = [members[i] for i in sorted({0, len(members) // 3, 2 * len(members) // 3, len(members) - 1})]
                for record in chosen:
                    day = record.t0 if kind == "event" else record.decision_day  # type: ignore[attr-defined]
                    cut = detector_inputs(prepared.iloc[: day + 1])
                    assert record in (all_events(cut) if kind == "event" else all_near_misses(cut)), (kind, day, record)
                    checked[f"{kind}:{family}"] = checked.get(f"{kind}:{family}", 0) + 1
    seen = {key.split(":")[1] for key in checked if key.startswith("event")}
    assert {"LS_bottom", "LS_top", "LW", "SQ-L"} <= seen and any(s.startswith("2B_bottom") for s in seen) and any(s.startswith("2B_top") for s in seen)
    assert {"SQ-W", "SQ-F"} <= seen, seen
    assert any(key.startswith("near_miss") for key in checked)
