"""Contracts of the Lei v0.3 formulas: the shared leg record, the M top and the source-faithful 2B."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import pattern_example_charts_v1 as charts
from research_core import pattern_lei_source_charts_v1 as lei_charts
from research_core.pattern_example_charts_v1 import Case
from research_core.patterns.indicator_frame_v1 import detector_frame
from research_core.patterns.lei_source_examples_v1 import Example, Row, bar, examples, path, upside_down
from research_core.patterns.lei_v1 import m_top, two_b, two_b_source, w_bottom
from research_core.patterns.lei_v1.legs import Legs
from research_core.patterns.lei_v1.structure import Structure, StructureSet, find_structures
from research_core.patterns.scan_contract_v1 import Bars, DetectorScan
from scripts import pattern_example_charts
from scripts.tests.test_pattern_scan_lei_v1 import bars_from_ohlc, detector_inputs, walk

SEEDS = (1, 2, 3, 4)


@lru_cache(maxsize=None)
def walked(seed: int) -> tuple[Bars, StructureSet, Legs]:
    bars = detector_inputs(walk(seed))
    structures = find_structures(bars)
    return bars, structures, Legs(bars, structures)


def cut(bars: Bars, end: int) -> Bars:
    """The same rows up to and including `end`: what was known at that close."""
    frame = pd.DataFrame({name: values[: end + 1] for name, values in bars.columns.items()}, index=pd.DatetimeIndex(bars.dates[: end + 1]))
    return Bars.from_frame(frame)


def flipped(bars: Bars) -> Bars:
    """The same bars upside down, with the same ATR14; prices stay positive."""
    o, h, low, c = (bars.values(name) for name in ("Open", "High", "Low", "Close"))
    pivot = 2 * float(np.nanmax(h))
    frame = pd.DataFrame({name: values for name, values in bars.columns.items()}, index=pd.DatetimeIndex(bars.dates))
    frame["Open"], frame["High"], frame["Low"], frame["Close"] = pivot - o, pivot - low, pivot - h, pivot - c
    return Bars.from_frame(frame)


def detail(record: object) -> dict[str, Any]:
    return dict(record.details)  # type: ignore[attr-defined]


def scan_of(example: Example) -> tuple[DetectorScan, list[Any]]:
    bars = example.bars()
    if example.family in ("W", "M"):
        module = w_bottom if example.family == "W" else m_top
        return module.scan(bars), list(module.near_misses(bars))
    side = example.family.removeprefix("2B_")
    return two_b_source.scan(bars, side), list(two_b_source.near_misses(bars, side))


# --- fixed examples


@pytest.mark.parametrize("example", examples(), ids=lambda e: e.name)
def test_every_fixed_example_gets_its_written_answer(example: Example) -> None:
    result, misses = scan_of(example)
    got = {column: int(state) for column, state in zip(result.subtype_ids, result.states[example.day], strict=True) if state}
    assert got == {column: state for column, state in example.expected if state}
    assert [m.failed_rule for m in misses if m.decision_day == example.day] == ([example.failed_rule] if example.failed_rule else [])


def test_the_example_set_names_every_rule_and_both_sides() -> None:
    names = [e.name for e in examples()]
    assert len(set(names)) == len(names) == 30 and {e.family for e in examples()} == {"W", "M", "2B_bottom", "2B_top"}
    failed = {e.failed_rule for e in examples() if e.family == "2B_bottom"} - {None}
    assert failed == {"swing_too_large", "no_prior_move", "b_reverse_wave", "c_not_landmark", "reclaim_window"}


def test_the_size_and_pace_numbers_behind_the_fixed_limits() -> None:
    facts = {}
    for example in examples():
        if example.family != "2B_bottom":
            continue
        result, misses = scan_of(example)
        record = next((r for r in (*result.events, *misses) if getattr(r, "t0", getattr(r, "decision_day", None)) == example.day), None)
        if record is not None:
            d = detail(record)
            facts[example.name] = (d["swing_ratio"], d["time_ratio"], d["prior_accelerated"])
    assert facts["2b_fifth"] == (pytest.approx(0.1955), pytest.approx(0.119), True)
    assert facts["2b_quarter"] == (pytest.approx(0.2822), pytest.approx(0.2692), False)
    assert facts["2b_slow"] == (pytest.approx(0.2079), pytest.approx(0.9), False)
    assert facts["2b_half"][0] == pytest.approx(0.505) and facts["2b_chopped"][0] == pytest.approx(0.375)
    assert facts["2b_no_prior"] == (None, None, None)


# --- shared legs


def plain_legs(bars: Bars, structures: StructureSet) -> set[tuple[int, int, str, bool]]:
    """The leg rule written out with plain loops: every pair of opposite landmarks, no early stop."""
    ok = [bars.complete(i, i) for i in range(len(bars))]
    high, low = bars.values("High"), bars.values("Low")
    found = set()
    for bottom in structures.bottoms:
        for top in structures.tops:
            if bottom.x == top.x:
                continue
            first, last = sorted((bottom.x, top.x))
            inside = [i for i in range(first, last + 1) if ok[i]]
            if min(low[i] for i in inside) >= low[bottom.x] and max(high[i] for i in inside) <= high[top.x]:
                start, end = (bottom, top) if bottom.x < top.x else (top, bottom)
                found.add((start.x, end.x, "up" if start is bottom else "down", end.start > start.z))
    return found


def test_legs_match_the_rule_written_out_and_read_the_same_from_both_ends() -> None:
    for seed in (1, 2):
        bars = cut(walked(seed)[0], 420)  # contains a missing bar for at least one seed
        structures = find_structures(bars)
        legs = Legs(bars, structures)
        marks = (*structures.bottoms, *structures.tops)
        into = {(leg.start.x, leg.end.x, leg.direction, leg.separate) for m in marks for leg in legs.into(m)}
        out_of = {(leg.start.x, leg.end.x, leg.direction, leg.separate) for m in marks for leg in legs.out_of(m)}
        assert into == out_of == plain_legs(bars, structures) and any(c for *_, c in into) and not all(c for *_, c in into)


def test_a_leg_keeps_both_extremes_and_confirmations_and_never_uses_one_bar_twice() -> None:
    bars, structures, legs = walked(1)
    checked = 0
    for top in structures.tops[:200]:
        for leg in legs.into(top):
            assert leg.known_at == leg.end.z and leg.sessions == leg.last_bar - leg.first_bar > 0
            assert leg.height == pytest.approx(bars.values("High")[top.x] - bars.values("Low")[leg.start.x])
            if leg.separate:
                checked += 1
                assert not set(range(leg.start.start, leg.start.z + 1)) & set(range(leg.end.start, leg.end.z + 1))
    assert checked
    a = structures.bottoms[40]
    known = [leg for leg in legs.out_of(a) if leg.known_at < a.z + 12]
    assert legs.out_of(a, before=a.z + 12) == known


def test_an_invalid_row_never_decides_a_leg() -> None:
    rows: list[Row] = path((112, 0), (100, 1), (110, 1), (102, 1))
    rows.insert(16, (float("nan"), 1000.0, 1.0, 50.0))
    bars = bars_from_ohlc(rows)
    structures = find_structures(bars)
    legs = Legs(bars, structures)
    (bottom,) = structures.bottoms
    assert [(leg.start.x, leg.end.x) for leg in legs.out_of(bottom)] == [(12, 23)] and not bars.complete(12, 23)


# --- M top


@pytest.mark.parametrize("seed", SEEDS)
def test_the_m_top_is_the_exact_mirror_of_the_w_bottom(seed: int) -> None:
    bars, structures, legs = walked(seed)
    top = m_top.scan(bars, structures, legs)
    bottom = w_bottom.scan(flipped(bars))
    assert top.events and np.array_equal(top.states, bottom.states)
    names = {"LM": "LW", "LM_higher_second": "LW_lower_second"}
    keys = ("x", "z", "start")
    for mine, other in zip(top.events, bottom.events, strict=True):
        m, w = detail(mine), detail(other)
        assert (names[mine.subtype_id], mine.t0, mine.window_start) == (other.subtype_id, other.t0, other.window_start)
        assert [m[f"h{i}_{k}"] for i in (1, 2) for k in keys] == [w[f"l{i}_{k}"] for i in (1, 2) for k in keys]
        assert m["breakdown"] == w["breakout"] and m["second_higher"] == w["second_lower"]
    assert [(names[a.subtype_id], a.decision_day, a.failed_rule) for a in m_top.near_misses(bars, structures, legs)] == [
        (b.subtype_id, b.decision_day, b.failed_rule) for b in w_bottom.near_misses(flipped(bars))
    ]


def test_an_m_top_event_satisfies_its_written_rules() -> None:
    bars, structures, legs = walked(2)
    high, low, close = (bars.values(name) for name in ("High", "Low", "Close"))
    for event in m_top.scan(bars, structures, legs).events:
        d = detail(event)
        h1, t, h2, day = d["h1_x"], d["t_x"], d["h2_x"], event.t0
        assert d["t_start"] > d["h1_z"] and d["h2_start"] > d["t_z"] and d["h2_z"] < day <= d["h2_z"] + 60
        assert high[h1 : t + 1].max() == high[h1] and low[h1 : t + 1].min() == low[t] == low[t : h2 + 1].min() and high[t : h2 + 1].max() == high[h2]
        assert high[d["h1_z"] + 1 : day + 1].max() <= max(d["h1_level"], d["h2_level"])
        assert close[day] < d["neckline"] and (close[d["t_z"] + 1 : day] >= d["neckline"]).all()
        assert d["second_higher"] == (d["h2_level"] > d["h1_level"]) == (event.subtype_id == "LM_higher_second")
        assert (event.pivot, event.support, event.lower) == (d["neckline"], d["h2_level"], max(d["h1_level"], d["h2_level"]))


W_ROWS = tuple(path((112, 0), (100, 1), (110, 1), (102, 1), (111, 1)))  # neckline 110.2, closes above it on the last bar


@pytest.mark.parametrize("side", ["bottom", "top"])
def test_neckline_failure_and_pattern_break_are_separate_dated_records(side: str) -> None:
    module = w_bottom if side == "bottom" else m_top

    def state(tail: tuple[Row, ...], gaps: tuple[int, ...] = ()) -> Any:
        rows = (*W_ROWS, *tail)
        bars = bars_from_ohlc(list(rows if side == "bottom" else upside_down(rows)), gaps=gaps)
        (event,) = module.scan(bars).events
        return module.after_breakout(bars, event)

    d = len(W_ROWS) - 1
    back = state((bar(109.0, 110.5), bar(108.0, 109.0), bar(99.0, 99.5)))  # an intraday dip is not a failure
    assert (back.breakout, back.failed_at, back.broken_at, back.gap_at) == (d, d + 2, d + 3, None)
    assert [back.state_at(t) for t in range(d - 1, d + 4)] == ["none", "neckline_held", "neckline_held", "neckline_failed", "pattern_broken"]
    held = state((bar(110.6, 111.0), bar(110.6, 111.5)))
    assert (held.failed_at, held.broken_at) == (None, None) and held.state_at(d + 2) == "neckline_held"
    gapped = state((bar(110.6, 111.0), bar(110.6, 111.0), bar(108.0, 109.0)), gaps=(d + 1,))
    assert (gapped.failed_at, gapped.failed_seen_at, gapped.gap_at) == (None, d + 3, d + 1)
    assert [gapped.state_at(d + k) for k in range(4)] == ["neckline_held", "unknown", "unknown", "neckline_failed"]


# --- 2B


def clear(record: object) -> bool:
    """No later low after the first break of A: then the event day is the v0.2 one."""
    return bool(detail(record)["c_x"] == detail(record)["cross"])


def cmark_strict(side: str) -> str:
    return two_b.subtype_id(side, "strict", two_b_source.N_BC, two_b_source.N_CA, cmark=True)


@pytest.mark.parametrize("side", ["bottom", "top"])
def test_the_main_version_is_the_strict_c_landmark_version_plus_the_move_before_a(side: str) -> None:
    dropped = 0
    for seed in SEEDS:
        bars, structures, legs = walked(seed)
        result = two_b_source.scan(bars, side, structures, legs)
        on = {column: set(np.flatnonzero(result.states[:, k] == 1)) for k, column in enumerate(result.subtype_ids)}
        old = {e.t0: e for e in two_b.scan(bars, side, structures).events if e.subtype_id == cmark_strict(side)}
        main = on[two_b_source.subtype_id(side, "main")]
        same = {e.t0 for e in result.events if e.subtype_id.endswith("_main") and clear(e)}
        assert same and same <= set(old)
        dropped += len(set(old) - main)
        for version in ("amp5", "time3", "accel"):
            assert on[two_b_source.subtype_id(side, version)] <= main
        for event in result.events:
            d = detail(event)
            assert d["b_state"] in ("none", "shares_bars") and d["swing_ratio"] <= 1 / 3 and d["rebound_atr"] >= 1.5 and d["prior_atr"] >= 4.5 - 1e-6
            near = bars.values("Low") if side == "bottom" else -bars.values("High")
            first: int = d["c_x"] if d["cross"] is None else d["cross"]
            assert d["prior_z"] < d["a_x"] < d["a_z"] < d["b"] < first <= d["c_x"] < d["c_z"] <= event.t0 and bars.complete(d["prior_x"], event.t0)
            assert (d["c_x"], d["c_z"]) in {(s.x, s.z) for s in (structures.bottoms if side == "bottom" else structures.tops)}
            assert event.lower == d["c_price"] and abs(near[first : event.t0 + 1].min()) == d["c_price"]  # C is the real extreme up to the event day
            if d["variant"] == "cross":
                assert event.t0 == max(d["reclaim"], d["c_z"]) <= first + 3 and first - d["b"] <= 5 and d["reclaim"] > d["c_x"]
            else:
                assert event.t0 == d["c_z"] and d["reclaim"] is None and event.subtype_id.endswith("_near")
            rank = structures.kept_rank
            straight_down = rank[first] - rank[d["b"]] == 1  # C is the next kept bar after B: any pause would have confirmed a top
            assert straight_down or (d["b_state"] == "shares_bars" and rank[d["b"]] - rank[d["a_z"]] <= 1)
    assert dropped


def plain_prior(bars: Bars, structures: StructureSet, a: Structure) -> tuple[int | None, str]:
    """`prior_move` for a bottom A with plain loops: (start bar of the leg or None, why the search ended)."""
    high, low = bars.values("High"), bars.values("Low")
    first, stop = 0, "data_start"
    for i in range(a.x - 1, -1, -1):
        if not bars.complete(i, i) or low[i] < a.level:
            first, stop = i + 1, "lower_low" if bars.complete(i, i) else "missing_bar"
            break
    best: tuple[float, int] | None = None
    for top in structures.tops:
        if not (first <= top.x < a.x and a.start > top.z and high[top.x : a.x + 1].max() <= top.level):
            continue
        counter = max((high[j] - low[i] for i in range(top.x + 1, a.x) for j in range(i + 1, a.x + 1)), default=0.0)
        if counter <= (top.level - a.level) / 3 and (best is None or (top.level, top.x) > best):
            best = (top.level, top.x)
    return (None if best is None else best[1]), stop


def test_the_move_before_a_matches_the_rule_written_out() -> None:
    seen: set[tuple[bool, str]] = set()
    for seed in SEEDS:
        frame = pd.DataFrame(dict(walked(seed)[0].columns), index=pd.DatetimeIndex(walked(seed)[0].dates)).iloc[:420]
        frame.iloc[200, :4] = np.nan  # one missing bar in the middle
        bars = Bars.from_frame(frame)
        structures = find_structures(bars)
        legs = Legs(bars, structures)
        for a in structures.bottoms:
            got = two_b_source.prior_move(bars, legs, a)
            assert (None if got.leg is None else got.leg.start.x, got.stop) == plain_prior(bars, structures, a), (seed, a.x)
            seen.add((got.leg is not None, got.stop))
    assert {(True, "lower_low"), (False, "lower_low"), (True, "data_start")} <= seen and any(stop == "missing_bar" for _, stop in seen)


def test_more_history_can_only_settle_an_unknown_and_never_undo_a_pass() -> None:
    by_name = {e.name: e for e in examples()}
    half = by_name["2b_half"]
    higher = (*path((50, 0), (130, 8), (101, 4)), *half.rows[10:])  # the decline now starts at 130: 20.4 / 70.4
    bars = bars_from_ohlc(list(higher))
    (event,) = [e for e in two_b_source.scan(bars).events if e.subtype_id == "2BS_bottom_main"]
    assert detail(event)["swing_ratio"] == pytest.approx(20.4 / 70.4, abs=1e-4) and detail(event)["prior_stop"] == "lower_low"
    fifth = by_name["2b_fifth"]
    from_the_top = Example("x", "x", "2B_bottom", fifth.rows[9:], fifth.day - 9, ())
    states = dict(zip(two_b_source.subtype_ids("bottom"), scan_of(from_the_top)[0].states[from_the_top.day], strict=True))
    # the ratios already pass on what is visible, so they are proven; the acceleration of a longer move is not
    assert states == {"2BS_bottom_main": 1, "2BS_bottom_amp5": 1, "2BS_bottom_time3": 1, "2BS_bottom_accel": -1, "2BS_bottom_near": 0}


BEFORE = ((50.0, 0.0), (100.0, 5.0), (60.0, 2.0))  # a plain decline of 40 into A (Low 59.8)


def bounce_of(rows: tuple[Row, ...]) -> tuple[set[str], str]:
    bars = bars_from_ohlc([*path(*BEFORE), *rows])
    result = two_b_source.scan(bars)
    misses = two_b_source.near_misses(bars)
    a = len(path(*BEFORE)) - 1  # the 2B on the landmark at 59.8, not on a smaller one inside the bounce
    records = [r for r in (*result.events, *misses) if detail(r)["a_x"] == a]
    return {e.subtype_id for e in result.events if detail(e)["a_x"] == a}, detail(records[-1])["b_state"]


def test_leg_landmark_and_shared_bar_bounces_are_told_apart() -> None:
    turn = (bar(58.0, 59.0, 61.0), bar(59.2, 63.5))
    # A's confirming bar is also the top landmark's first bar: they share it, so B is no reverse structure
    shared, state = bounce_of((bar(61.0, 62.0), bar(62.5, 63.5), bar(61.5, 62.5), *turn))
    assert state == "shares_bars" and "2BS_bottom_main" in shared
    # one more rising bar, and the top landmark has three bars of its own, joined to A: a complete reverse leg
    complete, state = bounce_of((bar(61.0, 62.0), bar(62.0, 63.0), bar(62.8, 63.8), bar(61.8, 62.8), *turn))
    assert state == "complete_leg" and not complete
    # the confirming bar itself reaches highest: the later top has its own bars but A's leg does not end there
    alone, state = bounce_of((bar(61.0, 64.0, 66.0), bar(60.8, 62.0), bar(61.2, 62.9), bar(61.0, 62.5), *turn))
    assert state == "landmark_only" and not alone


def test_unknown_reasons_keep_missing_inputs_apart_from_no_prior_move() -> None:
    fifth = next(e for e in examples() if e.name == "2b_fifth")
    main = two_b_source.subtype_id("bottom", "main")
    no_atr = fifth.frame().assign(ATR14=np.nan)
    result = two_b_source.scan(Bars.from_frame(no_atr))
    assert (main, fifth.day, "atr14_missing_at_a") in result.unknown_reasons and not result.events
    event = next(e for e in scan_of(fifth)[0].events if e.subtype_id == main)
    hole = detail(event)["a_z"] + 1  # a missing bar right after A: C cannot be there, there was no bounce yet
    gapped = Example("x", "x", "2B_bottom", fifth.rows, fifth.day, (), gaps=(hole,))
    result, misses = scan_of(gapped)
    assert not result.events and not misses and {why for _, _, why in result.unknown_reasons} == {two_b_source.GAP_BEFORE_C}
    no_prior = next(e for e in examples() if e.name == "2b_no_prior")
    assert not scan_of(no_prior)[0].unknown_reasons  # proven, not unknown


# A = 52, confirmed on 53; B on 56, the break on 57, the event on 58; three more bars complete the deadline.
TAIL = (bar(62.0, 64.0), bar(63.0, 65.0), bar(64.0, 66.0))


@pytest.mark.parametrize("side", ["bottom", "top"])
@pytest.mark.parametrize("holes", [(54,), (55,), (56,), (57,), (58,), (54, 55), (55, 56), (56, 57), (54, 56), (54, 55, 56), (55, 56, 57), (54, 55, 56, 57)])
def test_a_missing_bar_anywhere_between_a_and_the_event_is_unknown_never_silently_false(side: str, holes: tuple[int, ...]) -> None:
    fifth = next(e for e in examples() if e.name == "2b_fifth")
    rows = (*fifth.rows, *TAIL)
    rows = rows if side == "bottom" else upside_down(rows)
    clean = two_b_source.scan(bars_from_ohlc(list(rows)), side)
    cross_columns = [k for k, column in enumerate(clean.subtype_ids) if not column.endswith("_near")]
    assert (clean.states[58, cross_columns] == 1).all()
    result = two_b_source.scan(bars_from_ohlc(list(rows), gaps=holes), side)
    assert not result.events
    for k in cross_columns:
        days = set(np.flatnonzero(result.states[:, k] == -1))
        # with the break hidden, day 58 (Low 59.2, still below A) is the first break that was seen: its case would complete on 59
        assert days and days <= {*holes, 58, *((59,) if 57 in holes else ())}, (result.subtype_ids[k], days)
        if max(holes) < 57:  # the break itself was seen, so the unknown is also written on the day the case completes
            assert 58 in days
    for end in range(min(holes), len(rows)):  # and every day keeps what it said at its own close
        cut_off = two_b_source.scan(bars_from_ohlc(list(rows[: end + 1]), gaps=tuple(h for h in holes if h <= end)), side)
        assert np.array_equal(cut_off.states, result.states[: end + 1]), end


def test_what_a_missing_bar_cannot_change_stays_false() -> None:
    by_name = {e.name: e for e in examples()}
    half = by_name["2b_half"]  # the visible bounce is already half of the prior move
    result = scan_of(by_name["2b_proven_gap"])[0]
    assert not result.states[half.day].any() and not scan_of(by_name["2b_proven_gap"])[1]
    wave = by_name["2b_wave"]  # a complete reverse leg was confirmed before the missing bar
    assert detail(scan_of(wave)[1][-1])["b_state"] == "complete_leg"
    a_side = [e for e in scan_of(Example("x", "x", "2B_bottom", wave.rows, wave.day, (), gaps=(wave.day - 2,)))[0].unknown_reasons if e[1] >= wave.day - 2]
    assert not a_side
    no_prior = by_name["2b_no_prior"]  # nothing after A can create a move before it
    for hole in range(no_prior.day - 3, no_prior.day + 1):
        gapped = scan_of(Example("x", "x", "2B_bottom", no_prior.rows, no_prior.day, (), gaps=(hole,)))[0]
        assert not gapped.states.any(), hole


@pytest.mark.parametrize("seed", range(6))
def test_no_way_of_filling_the_missing_bars_contradicts_a_false(seed: int) -> None:
    """Hide bars after A, then fill them in many ways: whenever a filled series has the 2B, the hidden scan did not say 0."""
    rng = np.random.default_rng(seed)
    side = "bottom" if seed % 2 else "top"

    def turn(rows: list[Row]) -> list[Row]:
        return rows if side == "bottom" else list(upside_down(rows))

    def step(close: float) -> Row:
        c = float(np.clip(close + rng.normal(0, 2.0), 55, 75))
        return (c, c + rng.exponential(1.0), c - rng.exponential(1.0), c)

    before = [*path(*BEFORE), bar(60.2, 61.0, 61.6)]
    checked = 0
    for _ in range(40):
        rows, close = list(before), 61.0 + rng.uniform(0, 5)
        for _ in range(12):
            rows.append(step(close))
            close = rows[-1][3]
        first = int(rng.integers(len(before), len(rows) - 2))
        holes = sorted({first, first + int(rng.integers(0, 3))})
        hidden = two_b_source.scan(bars_from_ohlc(turn(rows), gaps=tuple(holes)), side)
        for attempt in range(10):
            filled = list(rows)
            for hole in holes if attempt else ():
                filled[hole] = step(filled[hole - 1][3])
            for event in two_b_source.scan(bars_from_ohlc(turn(filled)), side).events:
                if detail(event)["a_z"] >= first:
                    continue  # this A was itself hidden or rebuilt
                column = hidden.subtype_ids.index(event.subtype_id)
                answers = hidden.states[first : event.t0 + 1, column] if event.t0 >= first else hidden.states[event.t0 : event.t0 + 1, column]
                assert answers.any(), (holes, event)
                checked += 1
    assert checked > 20


@pytest.mark.parametrize("side", ["bottom", "top"])
def test_c_is_the_real_turning_point_and_the_clock_starts_at_the_first_break(side: str) -> None:
    by_name = {e.name: e for e in examples()}
    name = "2b_extended" if side == "bottom" else "2b_top_extended"
    result, _ = scan_of(by_name[name])
    event = next(e for e in result.events if e.subtype_id == two_b_source.subtype_id(side, "main"))
    d = detail(event)
    price = (lambda p: p) if side == "bottom" else (lambda p: 200 - p)
    assert (d["cross"], d["c_x"], d["c_z"], d["reclaim"], event.t0) == (57, 58, 59, 59, 59)
    assert (d["cross_price"], d["c_price"], event.lower) == (price(58.0), price(55.0), price(55.0))
    late = by_name["2b_extended_late"].rows
    rows = list(late if side == "bottom" else upside_down(late))
    result = two_b_source.scan(bars_from_ohlc(rows), side)
    assert not result.states.any()  # C's landmark comes on the 4th session after the first break: the clock is not restarted
    (miss,) = [m for m in two_b_source.near_misses(bars_from_ohlc(rows), side) if m.failed_rule == "c_not_landmark"]
    assert (detail(miss)["cross"], detail(miss)["c_x"], detail(miss)["c_z"], miss.decision_day) == (57, 59, None, 60)


def test_a_reclaim_before_the_final_low_does_not_count_and_a_true_case_wins_over_an_unknown_one() -> None:
    fifth = next(e for e in examples() if e.name == "2b_fifth")
    # break, a close back above A inside the break bar, then a lower low: the reclaim has to come again
    again = (*fifth.rows[:57], bar(58.0, 59.0, 63.0), bar(58.5, 61.0, 62.0), bar(57.0, 58.0, 62.5), bar(57.5, 61.0, 63.0), *TAIL)
    event = next(e for e in two_b_source.scan(bars_from_ohlc(list(again))).events if e.subtype_id == "2BS_bottom_main")
    assert (detail(event)["c_x"], detail(event)["reclaim"], event.t0) == (59, 60, 60)
    bars, structures, legs = walked(1)
    scan = two_b_source.scan(bars, "bottom", structures, legs)
    assert not {(e.subtype_id, e.t0) for e in scan.events} & {(sid, day) for sid, day, _ in scan.unknown_reasons}


@pytest.mark.parametrize("seed", SEEDS)
def test_the_top_2b_is_the_exact_mirror(seed: int) -> None:
    bars, structures, legs = walked(seed)
    top = two_b_source.scan(bars, "top", structures, legs)
    bottom = two_b_source.scan(flipped(bars), "bottom")
    assert np.array_equal(top.states, bottom.states) and top.events
    assert [(e.t0, detail(e)["a_x"], detail(e)["prior_x"], detail(e)["b_state"]) for e in top.events] == [
        (e.t0, detail(e)["a_x"], detail(e)["prior_x"], detail(e)["b_state"]) for e in bottom.events
    ]


@pytest.mark.parametrize("seed", SEEDS)
def test_nothing_changes_when_the_rows_after_the_decision_day_are_cut(seed: int) -> None:
    """Every state, reason, event and near miss of day t comes back from the rows up to t alone."""
    bars, structures, legs = walked(seed)
    if seed > 2:  # half of the walks get many more missing bars, single and in runs
        frame = pd.DataFrame(dict(bars.columns), index=pd.DatetimeIndex(bars.dates))
        lost = np.random.default_rng(seed).choice(np.arange(20, len(bars) - 3), size=60, replace=False)
        frame.iloc[np.unique(np.concatenate([lost, lost[:20] + 1])), :4] = np.nan
        bars = Bars.from_frame(frame)
        structures = find_structures(bars)
        legs = Legs(bars, structures)

    def everything(b: Bars, s: StructureSet, g: Legs) -> list[tuple[DetectorScan, list[Any]]]:
        return [
            (m_top.scan(b, s, g), list(m_top.near_misses(b, s, g))),
            *((two_b_source.scan(b, side, s, g), list(two_b_source.near_misses(b, side, s, g))) for side in ("bottom", "top")),
        ]

    full = everything(bars, structures, legs)
    days: set[int] = set()
    for scan, misses in full:
        picks = [e.t0 for e in scan.events], [day for _, day, _ in scan.unknown_reasons], [m.decision_day for m in misses]
        for pool in picks:
            days |= {sorted(pool)[i] for i in np.linspace(0, len(pool) - 1, min(len(pool), 6)).astype(int)}
    assert len(days) > 20
    for day in sorted(days):
        short = cut(bars, day)
        found = find_structures(short)
        for (scan, misses), (again, near) in zip(full, everything(short, found, Legs(short, found)), strict=True):
            assert np.array_equal(again.states, scan.states[: day + 1]), day
            assert again.events == tuple(e for e in scan.events if e.t0 <= day)
            assert set(again.unknown_reasons) == {u for u in scan.unknown_reasons if u[1] <= day}
            assert near == [m for m in misses if m.decision_day <= day]


# --- example page


def lei_cases(seed: int) -> tuple[pd.DataFrame, list[Case]]:
    frame = detector_frame("9999", walk(seed))
    return frame, lei_charts.collect_cases("9999", frame)


def test_every_chart_type_has_cases_that_end_on_their_decision_day() -> None:
    keys: set[tuple[str, str]] = set()
    for seed in SEEDS:
        frame, cases = lei_cases(seed)
        keys |= {(c.type_id, c.polarity) for c in cases}
        for case in cases[:: max(1, len(cases) // 12)]:
            assert all(mark.index <= case.t for mark in case.marks) and case.caption and (case.failed_rule in lei_charts.TEXT or case.failed_rule is None)
            later = frame.copy()
            later.iloc[case.t + 1 :] = np.nan  # a different future must not change the picture
            assert charts.chart_svg(later, case) == charts.chart_svg(frame, case)
            assert (case.decided_at is not None) == case.type_id.endswith("_after") == case.caption.startswith("事後觀察圖")
    assert keys == set(lei_charts.WAIT_ON)


def test_the_lei_page_is_self_contained_and_the_card_page_types_are_untouched(tmp_path: Path) -> None:
    out = tmp_path / "page.html"
    assert pattern_example_charts.main(["--group", "lei-source", "--synthetic", str(out), "--per-type", "1"]) == 0
    page = out.read_text(encoding="utf-8")
    assert all(f"id='{t}'" in page for t in lei_charts.TYPE_IDS) and all(e.title in page for e in examples())
    assert "http" not in page and "src=" not in page and "<script" not in page and "不是影片的規定" in page
    assert not set(lei_charts.TYPE_IDS) & set(charts.TYPE_IDS)
