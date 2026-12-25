"""The definition lock of the Lei bottom study: the leg-only 2B (D1), the I family's condition gate and the merged-lock check.

Synthetic bars, stocks and tables only; no market data and no outcome is read.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from argparse import Namespace
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import lei_bottom_counts_v1 as wp1
from research_core import lei_bottom_io_v1 as io
from research_core import lei_bottom_leg_only_v1 as leg_only
from research_core import lei_bottom_outcomes_v1 as wp2
from research_core import lei_bottom_run_v1 as study
from research_core import lei_bottom_scoring_v1 as sc
from research_core.lei_bottom_v1 import DOWN, UNDECIDED, UNKNOWN, UP
from research_core.patterns.lei_source_examples_v1 import Row, bar, examples, path, upside_down
from research_core.patterns.lei_v1 import two_b_source
from research_core.patterns.lei_v1.legs import Legs
from research_core.patterns.lei_v1.structure import find_structures
from research_core.patterns.scan_contract_v1 import Bars
from scripts.tests import test_lei_bottom_counts_v1 as counts
from scripts.tests.test_pattern_scan_lei_v1 import bars_from_ohlc, detector_inputs, walk

REPO = Path(__file__).resolve().parents[2]
SEEDS = range(1, 13)
SIDES = ("bottom", "top")

# --- the one rule that differs, on bars drawn by hand (card `two-b-definition-lock.md`, section 3) ------------------------

BEFORE = tuple(path((50.0, 0.0), (100.0, 5.0), (60.0, 2.0)))  # a decline of 40 into A (Low 59.8)
TURN = (bar(58.0, 59.0, 61.0), bar(59.2, 63.5))  # the cross, then the close back above A that confirms C
BOUNCES: dict[str, tuple[tuple[Row, ...], str, int, int]] = {  # name -> (bars of the bounce, b_state, main, leg-only)
    "shares_bars": ((bar(61.0, 62.0), bar(62.5, 63.5), bar(61.5, 62.5)), "shares_bars", 1, 1),
    "complete_leg": ((bar(61.0, 62.0), bar(62.0, 63.0), bar(62.8, 63.8), bar(61.8, 62.8)), "complete_leg", 0, 0),
    # A's confirming bar already has the highest High: the later top has three bars of its own, but no leg from A ends there
    "landmark_only": ((bar(61.0, 64.0, 66.0), bar(60.8, 62.0), bar(61.2, 62.9), bar(61.0, 62.5)), "landmark_only", 0, 1),
}


def _bars(rows: tuple[Row, ...], side: str, gaps: tuple[int, ...] = ()) -> Bars:
    return bars_from_ohlc(list(rows if side == "bottom" else upside_down(rows)), gaps=gaps)


def _states(bars: Bars, side: str) -> tuple[np.ndarray, np.ndarray]:
    main = two_b_source.scan(bars, side)
    leg = two_b_source.scan_leg_only(bars, side)
    assert leg.subtype_ids == (f"2BS_{side}_main_leg",) and leg.subtype_ids[0] not in main.subtype_ids
    return main.states[:, 0], leg.states[:, 0]


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("name", BOUNCES)
def test_only_a_complete_leg_rejects_the_leg_only_version(name: str, side: str) -> None:
    bounce, state, main_answer, leg_answer = BOUNCES[name]
    rows = (*BEFORE, *bounce, *TURN)
    bars = _bars(rows, side)
    main, leg = _states(bars, side)
    assert (main[-1], leg[-1]) == (main_answer, leg_answer)
    found = [dict(e.details) for e in two_b_source.scan_leg_only(bars, side).events] + [dict(m.details) for m in two_b_source.near_misses(bars, side)]
    assert {d["b_state"] for d in found if d["a_x"] == len(BEFORE) - 1} == {state}
    if main_answer == 0:  # nothing else is wrong with either rejected shape
        misses = [m for m in two_b_source.near_misses(bars, side) if dict(m.details)["a_x"] == len(BEFORE) - 1]
        assert [(m.failed_rule, m.decision_day) for m in misses] == [("b_reverse_wave", len(rows) - 1)]


def test_the_other_fixed_examples_get_the_main_answer() -> None:
    """Size, prior move, C and reclaim rules, unknown history and missing bars: the answer is the main version's on every day."""
    seen = 0
    for example in examples():
        if example.family.startswith("2B_"):
            main, leg = _states(example.bars(), example.family.removeprefix("2B_"))
            assert np.array_equal(main, leg), example.name
            seen += 1
    assert seen == 22


@pytest.fixture(scope="module")
def walks() -> list[Bars]:
    """Random walks; every third gets many more missing bars, single and in runs."""
    out = []
    for seed in SEEDS:
        bars = detector_inputs(walk(seed))
        if seed % 3 == 0:
            frame = pd.DataFrame(dict(bars.columns), index=pd.DatetimeIndex(bars.dates))
            lost = np.random.default_rng(seed).choice(np.arange(20, len(bars) - 3), size=60, replace=False)
            frame.iloc[np.unique(np.concatenate([lost, lost[:20] + 1])), :4] = np.nan
            bars = Bars.from_frame(frame)
        out.append(bars)
    return out


@pytest.mark.parametrize("side", SIDES)
def test_the_difference_from_the_main_version_is_exactly_the_lone_landmarks(walks: list[Bars], side: str) -> None:
    """Near misses are the independent record: those rejected only for a lone landmark come in, those with a leg stay out."""
    changes: Counter[str] = Counter()
    for bars in walks:
        structures = find_structures(bars)
        legs = Legs(bars, structures)
        main = two_b_source.scan(bars, side, structures, legs)
        leg = two_b_source.scan_leg_only(bars, side, structures, legs)
        b, d = main.states[:, 0], leg.states[:, 0]
        assert (d[b == 1] == 1).all() and (d[b == -1] != 0).all()  # the rule only got looser
        rejected = [
            m
            for m in two_b_source.near_misses(bars, side, structures, legs)
            if m.subtype_id.endswith("_main") and m.failed_rule == "b_reverse_wave" and b[m.decision_day] != 1
        ]
        lone = {m.decision_day for m in rejected if dict(m.details)["b_state"] == "landmark_only"}
        assert set(np.flatnonzero((d == 1) & (b != 1))) == lone
        assert {dict(e.details)["b_state"] for e in leg.events} <= {"none", "shares_bars", "landmark_only"}
        changes["added"] += len(lone)
        changes["leg stays out"] += sum(dict(m.details)["b_state"] == "complete_leg" for m in rejected)
    assert changes["added"] >= 2 and changes["leg stays out"] >= 5, changes


@pytest.mark.parametrize("side", SIDES)
def test_a_later_day_never_changes_what_was_said_at_a_close(walks: list[Bars], side: str) -> None:
    for bars in (walks[0], walks[2]):  # one of them with many missing bars
        whole = two_b_source.scan_leg_only(bars, side)
        interesting = [int(t) for t in np.flatnonzero(whole.states[:, 0])]
        frame = pd.DataFrame(dict(bars.columns), index=pd.DatetimeIndex(bars.dates))
        assert interesting
        for end in sorted({*interesting[:12], *(t - 1 for t in interesting[:12]), *range(100, len(bars), 90)}):
            cut = two_b_source.scan_leg_only(Bars.from_frame(frame.iloc[: end + 1]), side)
            assert np.array_equal(cut.states, whole.states[: end + 1]), end
            assert list(cut.events) == [e for e in whole.events if e.t0 <= end]


@pytest.mark.parametrize("side", SIDES)
def test_missing_bars_follow_the_same_proof_rule(side: str) -> None:
    """A leg confirmed before the first missing bar stays a proven 0; a lone landmark leaves the case open: unknown, never 1."""
    a_z = len(BEFORE)
    for name, first_hole in (("complete_leg", 4), ("landmark_only", 4)):
        bounce = BOUNCES[name][0]
        rows = (*BEFORE, *bounce, bar(61.5, 62.0, 62.3), *TURN, bar(62.0, 64.0), bar(63.0, 65.0))
        hole = a_z + first_hole  # the extra bar, after the top landmark was confirmed
        event_day = hole + 2
        _, clean = _states(_bars(rows, side), side)
        _, gapped = _states(_bars(rows, side, gaps=(hole,)), side)
        assert clean[event_day] == (name == "landmark_only")
        if name == "complete_leg":
            assert not gapped[hole:].any()
        else:
            assert gapped[event_day] == -1 and not (gapped == 1).any()


def test_no_filling_of_missing_bars_contradicts_a_zero() -> None:
    rng = np.random.default_rng(7)
    before = [*BEFORE, bar(61.0, 64.0, 66.0)]  # A's confirming bar reaches high, so lone landmarks are common
    checked = 0

    def step(close: float) -> Row:
        c = float(np.clip(close + rng.normal(0, 2.0), 55, 75))
        return (c, c + rng.exponential(0.7), c - rng.exponential(0.7), c)

    for _ in range(60):
        rows, close = list(before), 63.0
        for _ in range(10):
            rows.append(step(close))
            close = rows[-1][3]
        first = int(rng.integers(len(before), len(rows) - 2))
        holes = tuple(sorted({first, first + int(rng.integers(0, 3))}))
        hidden = two_b_source.scan_leg_only(bars_from_ohlc(rows, gaps=holes)).states[:, 0]
        for attempt in range(8):
            filled = list(rows)
            for hole in holes if attempt else ():
                filled[hole] = step(filled[hole - 1][3])
            for event in two_b_source.scan_leg_only(bars_from_ohlc(filled)).events:
                if int(str(dict(event.details)["a_z"])) < first:
                    assert hidden[min(first, event.t0) : event.t0 + 1].any(), (holes, event)
                    checked += 1
    assert checked > 20


# --- D1's events and controls on WP1's saved panels -------------------------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
def wide_caliper() -> Iterator[None]:
    """With 24 synthetic stocks a day, the study's caliper leaves the few 2B events unmatched; the caliper itself is tested elsewhere."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(wp1.lei, "CALIPER", 1.0)
        yield


@pytest.fixture(scope="module")
def stocks() -> dict[str, pd.DataFrame]:
    return {code: counts._stock(i + 1) for i, code in enumerate(counts.CODES)}  # noqa: SLF001


@pytest.fixture(scope="module")
def built(stocks: dict[str, pd.DataFrame]) -> counts.Built:
    return counts._build(stocks)  # noqa: SLF001


Pooled = tuple[leg_only.Pooled, list[dict[str, Any]]]


def _pool(stocks: dict[str, pd.DataFrame], built: counts.Built) -> Pooled:
    ranked, wp1_events, _, pairs, _ = built
    parts, events, tallies = [], [], []
    for code, frame in stocks.items():
        panel = ranked.loc[ranked["code"].eq(code)].reset_index(drop=True)
        states, own, tally = leg_only.stock_days(code, frame, panel, counts.PERIOD)
        parts.append(panel.assign(D1=states["D1"]))
        events.append(own)
        tallies.append(tally)
    return leg_only.pool(pd.concat(parts, ignore_index=True), pd.concat(events, ignore_index=True), wp1_events, pairs), tallies


@pytest.fixture(scope="module")
def pooled(stocks: dict[str, pd.DataFrame], built: counts.Built) -> Pooled:
    return _pool(stocks, built)


def test_d1_uses_the_same_days_cooldown_and_matching_as_the_main_version(built: counts.Built, pooled: Pooled) -> None:
    data, tallies = pooled
    wp1_events = built[1]
    assert len(data.events) and set(data.events["comparison"]) == {"D1"} and set(data.events["column"]) == {"2BS_bottom_main_leg"}
    assert not set(data.events["event_id"]) & set(wp1_events["event_id"])  # both tables can be read together
    assert set(data.events.columns) == set(wp1_events.columns) and set(data.pairs.columns) == set(built[3].columns)
    for _, group in data.events.groupby("code"):
        assert (np.diff(np.sort(group["t0"].to_numpy())) > 120).all()
    rows = data.ranked.set_index(["code", "t"])
    assert len(data.pairs) >= 3
    for code, t in zip(data.pairs["code"], data.pairs["t"], strict=True):
        assert tuple(rows.loc[(code, t), ["B", "W", "D1"]]) == (0, 0, 0)
    summary = leg_only.summarize(data, wp1_events, tallies)
    against = summary["against_p1"]
    assert against["same_stock_and_day"] + against["d1_events_not_in_p1"] == against["d1_events"] == len(data.events)
    assert against["same_stock_and_day"] + against["p1_events_not_in_d1"] == against["p1_events"]
    assert set(against["added_true_days_by_b_state"]) <= {"landmark_only"}
    assert summary["closed"] and summary["outcome_read"] is False  # 24 stocks are far below the minimum
    assert not {"kind", "estimate", "p", "verdict", "up", "down"} & set(summary)


def test_an_added_day_takes_the_cooldown_of_a_later_main_event_and_is_no_control() -> None:
    """The added near misses are never appended to P1: D1 has its own cooldown and its own controls."""
    letters = counts.LETTERS
    panel = counts._panel([500, 560], letters).assign(D1=0)  # noqa: SLF001
    counts._set(panel, "A", 560, B=1, D1=1)  # noqa: SLF001
    counts._set(panel, "A", 500, D1=1)  # noqa: SLF001
    counts._set(panel, "B", 500, D1=1)  # noqa: SLF001
    ranked = wp1.add_ranks(panel)
    p1 = wp1.number_events(counts._events(("P1", "A", 560)), ranked)  # noqa: SLF001
    _, p1_pairs = wp1.match(ranked, p1, (wp1.Matching("P1", "P1"),))
    own = counts._events(("D1", "A", 500))  # noqa: SLF001
    out = leg_only.pool(panel, own, p1, p1_pairs)
    assert out.pairs["code"].tolist() == list("CDEFG")  # B's own D1 day is no control, though P1 could use it
    assert out.events["event_id"].tolist() == [1]
    state = np.zeros(700, dtype=np.int8)
    state[[500, 560]] = 1
    assert wp1.lei.select_events(state, np.ones(700, dtype=bool), 0, 650) == (500,)
    broken = p1_pairs.assign(distance=p1_pairs["distance"] + 1e-6)
    with pytest.raises(AssertionError, match="P1 pairs"):
        leg_only.pool(panel, own, p1, broken)


def test_other_inputs_than_wp1_are_refused(stocks: dict[str, pd.DataFrame], built: counts.Built) -> None:
    code = str(built[1].loc[built[1]["comparison"].eq("P1"), "code"].iloc[0])
    panel = built[0].loc[built[0]["code"].eq(code)].reset_index(drop=True)
    leg_only.stock_days(code, stocks[code], panel, counts.PERIOD)
    with pytest.raises(AssertionError, match="differs from WP1"):
        leg_only.stock_days(code, stocks[code], panel.assign(B=0), counts.PERIOD)


def test_a_changed_future_changes_no_earlier_d1_event_or_control(stocks: dict[str, pd.DataFrame], pooled: Pooled) -> None:
    cut = 520
    changed = {}
    for i, (code, frame) in enumerate(stocks.items()):
        other = counts._stock(1000 + i)  # noqa: SLF001
        columns = ["Open", "High", "Low", "Close", "RawClose"]
        other[columns] *= float(frame["Close"].iloc[cut]) / float(other["Close"].iloc[cut])
        changed[code] = pd.concat([frame.iloc[: cut + 1], other.iloc[cut + 1 :]])
    after = _pool(changed, counts._build(changed))[0]  # noqa: SLF001

    def known(data: leg_only.Pooled) -> tuple[pd.DataFrame, pd.DataFrame]:
        events = data.events.loc[data.events["t0"] <= cut]
        pairs = events[["event_id", "code", "t0"]].rename(columns={"code": "event_code"}).merge(data.pairs, on="event_id")
        return events.drop(columns="event_id").reset_index(drop=True), pairs.drop(columns="event_id").reset_index(drop=True)

    for a, b in zip(known(pooled[0]), known(after), strict=True):
        assert len(a)
        pd.testing.assert_frame_equal(a, b, check_exact=True)


# --- D1 only describes --------------------------------------------------------------------------------------------------------------


def _sample(n: int, seed: int = 3) -> sc.Sample:
    rng = np.random.default_rng(seed)
    kinds = (UP, DOWN, UNDECIDED, UNKNOWN)
    ranks = {name: 0.5 for name in sc.RANKS}
    year = 2011 + np.arange(n) % 16
    events = pd.DataFrame({"event_id": np.arange(n), "code": [f"E{i % 90}" for i in range(n)], "t0": np.arange(n), "year": year,
                           "kind": rng.choice(kinds, n, p=(0.5, 0.4, 0.07, 0.03)), "reason": "missing", **ranks})  # fmt: skip
    pairs = pd.DataFrame({"event_id": np.repeat(np.arange(n), 3), "code": [f"C{i % 200}" for i in range(3 * n)], "t": np.repeat(np.arange(n), 3),
                          "year": np.repeat(year, 3), "weight": 1 / 3, "kind": rng.choice(kinds, 3 * n, p=(0.44, 0.46, 0.07, 0.03)),
                          "reason": "missing", **ranks})  # fmt: skip
    return sc.Sample.build(events, pairs)


def test_d1_reports_the_same_numbers_without_a_p_or_a_verdict() -> None:
    s = _sample(900)
    record = sc.describe_only(s, comparability="limited", unknown_passes=True, counts_enough=True, rounds=100)
    main = sc.evaluate(s, sc.difference(sc.DECIDED), comparability="limited", unknown_passes=True, rounds=100, score=sc.DECIDED)
    assert record["decided"]["difference"] == pytest.approx(main["estimate"])
    assert (record["decided"]["low"], record["decided"]["high"]) == (main["low"], main["high"])
    assert sum(record["raw_shares"]["event"].values()) == pytest.approx(1)
    keys = {*record, *record["decided"], *record["all_known"]}
    assert not {"p", "verdict", "determinable", "holm_rejected", "rules_out_benefit"} & keys
    with pytest.raises(KeyError):
        sc.judge({"P1": main, "D1": record})
    with pytest.raises(ValueError, match="needs P1 and P2"):
        sc.headline({"P1": main, "D1": record}, {"P1": main, "D1": record})
    assert "D1" not in sc.SUFFIX_ITEMS and "D1" not in wp1.COMPARISONS


def test_a_closed_or_small_d1_shows_no_share_and_no_difference(monkeypatch: pytest.MonkeyPatch) -> None:
    """Below the minimum only the check itself is shown: not the four shares, nor how many went up or down."""
    small = sc.describe_only(_sample(100), comparability="comparable", unknown_passes=True, counts_enough=True, rounds=10)
    assert set(small) == {"descriptive_only", "closed", "comparability", "minimum"} and small["closed"] == ["below_minimum"]
    for side in ("event", "control"):
        assert small["minimum"][side]["count"] > 0 and not {"up", "down"} & set(small["minimum"][side])
        assert isinstance(small["minimum"][side]["enough_of_each_outcome"], bool)
    for name in ("weights", "bootstrap", "minimum", "sides", "raw_shares"):
        monkeypatch.setattr(sc, name, lambda *_, **__: pytest.fail("a closed description must not read an outcome"))
    closed = sc.describe_only(_sample(900), comparability="not_comparable", unknown_passes=False, counts_enough=True)
    assert closed == {"descriptive_only": True, "closed": ["unknown_over_limit", "not_comparable"]}
    counted = sc.describe_only(_sample(900), comparability="comparable", unknown_passes=True, counts_enough=False)
    assert counted == {"descriptive_only": True, "closed": ["below_minimum"]}  # the D1 counts already said so


# --- the I family's condition gate (V5) -----------------------------------------------------------------------------------------------------


def _condition_events(**unknown: tuple[int, int]) -> pd.DataFrame:
    """`P1=(315, 3063)`: 3,063 events of which 315 have an unknown market state; the other conditions are all known."""
    parts = []
    for main, (missing, total) in unknown.items():
        state = np.where(np.arange(total) < missing, -1, np.arange(total) % 2)
        parts.append(
            pd.DataFrame({"comparison": main, "year": np.where(state == -1, 2025, 2015), "market_up": state, "electronics": 1, "resistance": 0, "support": 0})
        )
    return pd.concat(parts, ignore_index=True)


def test_the_condition_gate_uses_every_event_after_the_cooldown() -> None:
    gates = wp2.condition_gates(_condition_events(P1=(315, 3063), P2=(1961, 28674)))
    assert set(gates) == {f"{c}:{p}" for c in ("electronics", "market_up", "resistance", "support") for p in ("P1", "P2")}  # the eight items
    p1, p2 = gates["market_up:P1"], gates["market_up:P2"]
    assert (p1["unknown"], p1["events"], round(p1["unknown_rate"], 4), p1["passes"]) == (315, 3063, 0.1028, False)
    assert (p2["unknown"], p2["events"], round(p2["unknown_rate"], 4), p2["passes"]) == (1961, 28674, 0.0684, True)
    assert p1["unknown_by_year"] == {2025: 315}
    assert all(g["passes"] and g["unknown"] == 0 for name, g in gates.items() if not name.startswith("market_up"))


@pytest.mark.parametrize(("missing", "total", "passes"), [(10, 100, True), (11, 100, False), (0, 5, True)])
def test_the_condition_gate_edge(missing: int, total: int, passes: bool) -> None:
    assert wp2.condition_gates(_condition_events(P1=(missing, total), P2=(0, 1)))["market_up:P1"]["passes"] is passes


def test_the_condition_gate_does_not_shrink_its_denominator_or_pass_without_events() -> None:
    events = _condition_events(P1=(11, 100), P2=(0, 10))
    known_only = events.loc[events["market_up"].ge(0)]
    assert wp2.condition_gates(known_only)["market_up:P1"]["passes"]  # what a filtered table would have hidden
    assert not wp2.condition_gates(events)["market_up:P1"]["passes"]
    assert not wp2.condition_gates(events.loc[events["comparison"].eq("P2")])["market_up:P1"]["passes"]
    with pytest.raises(ValueError, match="1, 0 or -1"):
        wp2.condition_gates(events.assign(market_up=2))


def _step(p1: bool = True, d1: bool = True, market: bool = True) -> dict[str, Any]:
    cells = [f"{c}:{p}={v}" for c in ("market_up", "support") for p in ("P1", "P2") for v in (1, 0)]
    gates = {name: {"passes": True} for name in ("P1", "P2", "D1", *cells)}
    gates["P1"]["passes"], gates["D1"]["passes"] = p1, d1
    conditions = {f"{c}:{p}": {"passes": True} for c in ("market_up", "support") for p in ("P1", "P2")}
    conditions["market_up:P1"]["passes"] = market
    return {"gates": gates, "conditions": conditions, "stop": [] if p1 else ["P1"]}


def test_an_unknown_condition_closes_its_own_item_only() -> None:
    step = _step(market=False)
    opened = {name for name in step["gates"] if wp2.may_compare(step, name)}
    assert set(step["gates"]) - opened == {"market_up:P1=1", "market_up:P1=0"}


def test_d1_never_stands_in_for_a_closed_p1() -> None:
    assert wp2.may_compare(_step(), "D1") and not wp2.may_compare(_step(d1=False), "D1") and wp2.may_compare(_step(d1=False), "P1")
    step = _step(p1=False)
    assert not wp2.may_compare(step, "D1") and not wp2.may_compare(step, "D1", counts.LINK) and wp2.may_compare(step, "P2", counts.LINK)


def test_a_closed_condition_keeps_its_place_among_the_eight(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _sample(100)
    for name in ("weights", "bootstrap", "minimum", "difference"):
        monkeypatch.setattr(sc, name, lambda *_, **__: pytest.fail("a closed item must not read an outcome"))
    item = sc.interaction(s, np.arange(100) < 50, comparability=("comparable", "comparable"), unknown_passes=(True, True), condition_passes=False)
    assert item == {"determinable": False, "enough_rounds": False, "p": 1.0, "closed": ["condition_unknown_over_limit"]}
    good = {"estimate": 0.05, "early": 0.05, "late": 0.05, "low": 0.01, "high": 0.09, "p": 0.0065, "determinable": True, "enough_rounds": True}
    family = {f"I{k}": dict(good, p=0.5) for k in range(2, 8)}
    assert sc.judge_interactions({"I1": item, "I8": good, **family})["I8"]["verdict"] == "no_difference"  # 0.05 / 8, not 0.05 / 7
    assert sc.judge_interactions({"I1": item, "I8": dict(good, p=0.006), **family})["I8"]["verdict"] == "better"


# --- what may run after the lock is merged -----------------------------------------------------------------------------------------------------

RUNNER = study.D1_RUNNER
repo = counts.repo


def test_later_steps_wait_for_the_merged_lock_and_an_unchanged_runner(repo: tuple[Path, dict[int, str]]) -> None:  # noqa: F811
    root, merges = repo
    with pytest.raises(SystemExit, match="two-b-definition-lock.md: its pull request is not merged"):
        study.locked_evidence(RUNNER, root, fetch=False, merges=merges)
    before = counts._git(root, "rev-parse", "HEAD")  # noqa: SLF001
    for name in (study.LOCK, RUNNER):
        counts._write(root, name, "locked\n")  # noqa: SLF001
    counts._git(root, "add", "-A")  # noqa: SLF001
    counts._git(root, "commit", "-qm", "lock")  # noqa: SLF001
    with pytest.raises(SystemExit, match="not merged"):  # a commit on the branch is not a merge
        study.locked_evidence(RUNNER, root, fetch=False, merges=merges)
    lock = counts._git(root, "rev-parse", "HEAD")  # noqa: SLF001
    counts._git(root, "update-ref", "refs/remotes/origin/main", lock)  # noqa: SLF001
    evidence = study.locked_evidence(RUNNER, root, fetch=False, merges=merges)
    assert evidence["definition_lock_commit"] == evidence["runner_commit"] == lock
    counts._git(root, "checkout", "-q", before)  # noqa: SLF001
    with pytest.raises(SystemExit, match="HEAD does not contain the merged"):
        study.locked_evidence(RUNNER, root, fetch=False, merges=merges)
    counts._git(root, "checkout", "-q", lock)  # noqa: SLF001
    counts._write(root, study.LOCK, "loosened after the fact\n")  # noqa: SLF001
    counts._git(root, "commit", "-qam", "edit the lock")  # noqa: SLF001
    with pytest.raises(SystemExit, match="changed the definition lock"):
        study.locked_evidence(RUNNER, root, fetch=False, merges=merges)


def test_a_record_counts_only_once_it_is_merged_and_unchanged(repo: tuple[Path, dict[int, str]]) -> None:  # noqa: F811
    root, merges = repo
    main = {name: "merged\n" for name in (study.LOCK, RUNNER)}
    _merge(root, main)
    counts._write(root, study.WP1_RECORD, "{}")  # noqa: SLF001
    with pytest.raises(SystemExit, match="wp1/run_receipt.json: its pull request is not merged"):  # a local file is not a merged record
        study.locked_evidence(RUNNER, root, records=(study.WP1_RECORD,), fetch=False, merges=merges)
    _merge(root, {study.WP1_RECORD: "{}"})
    evidence = study.locked_evidence(RUNNER, root, records=(study.WP1_RECORD,), fetch=False, merges=merges)
    assert evidence["record_commits"] == {study.WP1_RECORD: counts._git(root, "rev-parse", "HEAD")}  # noqa: SLF001
    counts._write(root, study.WP1_RECORD, "{ }")  # noqa: SLF001
    counts._git(root, "commit", "-qam", "another record")  # noqa: SLF001
    with pytest.raises(SystemExit, match="or a record"):
        study.locked_evidence(RUNNER, root, records=(study.WP1_RECORD,), fetch=False, merges=merges)


def _merge(root: Path, files: dict[str, str]) -> None:
    """Commit `files` and move origin/main there, as a merged pull request would."""
    for name, text in files.items():
        counts._write(root, name, text)  # noqa: SLF001
    counts._git(root, "add", "-A")  # noqa: SLF001
    counts._git(root, "commit", "-qm", "merged")  # noqa: SLF001
    counts._git(root, "update-ref", "refs/remotes/origin/main", "HEAD")  # noqa: SLF001


def _receipt(record: str, tables: dict[str, Path], generation: str = "g1") -> str:
    definition = study.COUNTS_RECEIPTS[record][0]
    results = {name: {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for name, path in tables.items()}
    return json.dumps({"definition": f"{definition}; counts", "parameters": {"generation": generation}, "results": {**results, "summary": {"sha256": "s"}}})


def test_a_committed_exposure_opens_nothing_before_the_last_merge(
    repo: tuple[Path, dict[int, str]],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exposure, the files and the hold are all right from the start; each missing merge still refuses the permit."""
    root, merges = repo
    held = {"g1": [{"holder": study.HOLDER}]}
    monkeypatch.setattr(study.shared.mad, "held_generations", lambda: held)
    monkeypatch.setattr(study.shared.mad, "current_generation", lambda generation: {"generation": generation})
    tables: dict[str, dict[str, Path]] = {}
    for record, (_, names) in study.COUNTS_RECEIPTS.items():
        tables[record] = {name: tmp_path / f"{name}.parquet" for name in names}
        for name, file in tables[record].items():
            file.write_text(name, encoding="utf-8")
    files = [file for own in tables.values() for file in own.values()]
    digests = [hashlib.sha256(file.read_bytes()).hexdigest() for file in files]

    def expose(**changes: Any) -> None:
        counts._exposure(root, " ".join(digests), **changes)  # noqa: SLF001

    def opened(paths: list[Path] = files, generation: str = "g1") -> study.OutcomePermit:
        return study.open_outcomes(generation, paths, root, fetch=False, merges=merges)

    expose()
    steps = (
        (study.LOCK, "locked\n"),
        (study.WP2_RUNNER, "reviewed\n"),
        (study.WP1_RECORD, _receipt(study.WP1_RECORD, tables[study.WP1_RECORD])),
        (study.NEAR_MISS_RECORD, "{}"),
        (study.D1_RECORD, _receipt(study.D1_RECORD, tables[study.D1_RECORD])),
    )
    for name, text in steps:
        with pytest.raises(SystemExit, match=f"origin/main has no {name}"):
            opened()
        _merge(root, {name: text})
    permit = opened()
    assert permit.files == tuple((path.name, digest) for path, digest in zip(files, digests, strict=True))
    assert permit.runner_commit == counts._git(root, "log", "-1", "--format=%H", "--", study.WP2_RUNNER)  # noqa: SLF001

    with pytest.raises(SystemExit, match="exactly"):
        opened(files[:3])  # WP1's tables without D1's
    with pytest.raises(SystemExit, match="not the record of"):
        opened(generation="g2")
    files[1].write_text("rematched", encoding="utf-8")
    with pytest.raises(SystemExit, match="status.parquet: SHA-256"):
        opened()
    files[1].write_text("status", encoding="utf-8")
    held.clear()
    with pytest.raises(SystemExit, match="does not re-create the hold"):
        opened()
    held["g1"] = [{"holder": study.HOLDER}]
    good = counts._git(root, "rev-parse", "HEAD")  # noqa: SLF001
    counts._write(root, study.WP2_RUNNER, "edited after review\n")  # noqa: SLF001
    with pytest.raises(SystemExit, match="uncommitted"):
        opened()
    counts._git(root, "commit", "-qam", "edit the runner")  # noqa: SLF001
    with pytest.raises(SystemExit, match="changed the definition lock, its runner"):
        opened()
    counts._git(root, "checkout", "-q", good)  # noqa: SLF001
    for changes, message in (({"note": " ".join(digests)}, "#218"), ({"note": "#218 only"}, "SHA-256"), ({"window": {}}, "unexpected fields")):
        expose(**changes)
        with pytest.raises(SystemExit, match=message):
            opened()
    counts._write(root, study.REGISTRY, json.dumps({"events": []}))  # noqa: SLF001
    counts._git(root, "commit", "-qam", "no exposure")  # noqa: SLF001
    with pytest.raises(SystemExit, match="no exposure event"):
        opened()


def test_the_merged_wp1_record_names_the_files_the_program_expects() -> None:
    assert study.recorded_sha256(study.WP1_RECORD, io.GENERATION) == io.WP1_SHA256


def test_the_daily_panels_must_be_the_recorded_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    codes, industries = ["1101", "2330"], {"1101": "水泥工業", "2330": "半導體業"}
    run = tmp_path / study.TASK_ID / io.WP1_SCRATCH
    (run / "stocks").mkdir(parents=True)
    for code in codes:
        (run / "stocks" / f"{code}.parquet").write_bytes(b"")
    monkeypatch.setattr(io, "scratch_root", lambda: tmp_path)
    monkeypatch.setattr(io.shared_run, "code_identity", lambda: {"dirty": False, "commit": io.WP1_COMMIT})
    identity = io.shared_run.run_identity(wp1.DEFINITION_ID, io.GENERATION, io.CUTOFF.date().isoformat(), codes, industries)
    path = run / io.shared_run.IDENTITY_FILE
    path.write_text(json.dumps(identity), encoding="utf-8")
    assert io.wp1_panels(codes, industries) == run / "stocks"
    for key in identity:
        path.write_text(json.dumps({**identity, key: "other"}), encoding="utf-8")
        with pytest.raises(SystemExit, match=key):
            io.wp1_panels(codes, industries)
    path.write_text(json.dumps(identity), encoding="utf-8")
    with pytest.raises(SystemExit, match="industries_sha256"):
        io.wp1_panels(codes, {**industries, "1101": "半導體業"})


def test_the_real_lock_card_is_where_the_program_looks() -> None:
    assert (REPO / study.LOCK).is_file() and (REPO / RUNNER).is_file()


def test_the_runner_counts_d1_from_wp1_files_and_resumes(
    stocks: dict[str, pd.DataFrame], built: counts.Built, pooled: Pooled, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = importlib.util.spec_from_file_location("lei_bottom_d1_counts", REPO / RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    saved, panels = tmp_path / "wp1", tmp_path / "panels"
    saved.mkdir()
    panels.mkdir()
    for code in counts.CODES:
        built[0].loc[built[0]["code"].eq(code)].drop(columns=["known", *wp1.RANKS, "rank_ret5"]).to_parquet(panels / f"{code}.parquet", index=False)
    for name, frame in (("events", built[1]), ("pairs", built[3])):
        frame.to_parquet(saved / f"{name}.parquet", index=False)
    (saved / "industries.json").write_text("{}", encoding="utf-8")
    files = {name: saved / name for name in ("events.parquet", "pairs.parquet", "industries.json")}
    receipts: list[dict[str, Any]] = []

    class Run:
        def __init__(self, name: str) -> None:
            self.path = tmp_path / "scratch" / name
            self.path.mkdir(parents=True, exist_ok=True)

        def __enter__(self) -> Run:
            return self

        def __exit__(self, *_: object) -> None: ...

        def heartbeat(self, **_: object) -> None: ...

        def mark(self, *_: object, **__: object) -> None: ...

    monkeypatch.setattr(module, "CAL", counts.CAL)
    monkeypatch.setattr(module.io, "CUTOFF", counts.CAL[-1])
    monkeypatch.setattr(module.io, "read_basis", lambda code, basis, calendar: (stocks[code], {"basis": basis}))
    monkeypatch.setattr(module.io, "wp1_files", lambda directory: files)
    monkeypatch.setattr(module.io, "wp1_panels", lambda codes, industries: panels)
    monkeypatch.setattr(module.io, "assert_producer_idle", lambda: None)
    monkeypatch.setattr(module, "assert_producer_idle", lambda: None)
    monkeypatch.setattr(module, "PROBE_WORKERS", (1,))
    monkeypatch.setattr(module.mo, "pr17_codes", lambda: counts.CODES)
    monkeypatch.setattr(module, "representative_codes", lambda codes: codes[:3])
    monkeypatch.setattr(module.study, "locked_evidence", lambda runner, records: {"stage": "agreed", "records": records})
    monkeypatch.setattr(module.shared_run, "require_held", lambda *_: None)
    monkeypatch.setattr(module.shared_run, "code_identity", lambda: {"dirty": False, "commit": "abc"})
    monkeypatch.setattr(module, "fingerprint_inputs", lambda _: {})
    monkeypatch.setattr(module, "family_dir", lambda: tmp_path)
    monkeypatch.setattr(module, "write_run_receipt", lambda path, **kw: receipts.append(kw))
    monkeypatch.setattr(module, "create_run", lambda task, name, **_: Run(name.split("-")[1]))
    monkeypatch.setattr(module, "open_run", lambda task, name: Run(name))
    assert module.run_probe(Namespace(wp1=saved, out=tmp_path / "probe"))["measurement"][0]["workers"] == 1
    result = module.run_full(Namespace(wp1=saved, out=tmp_path / "full", workers=1, resume_run=None))
    assert result["against_p1"]["d1_events"] == len(pooled[0].events) and set(receipts[-1]["results"]) == {"summary", "d1_events", "d1_status", "d1_pairs"}
    pd.testing.assert_frame_equal(pd.read_parquet(tmp_path / "full" / "d1_pairs.parquet"), pooled[0].pairs, check_dtype=False)
    (tmp_path / "scratch" / "full" / "stocks" / f"{counts.CODES[2]}.d1.parquet").unlink()
    module.run_full(Namespace(wp1=saved, out=tmp_path / "again", workers=1, resume_run="full"))
    for name in ("events", "status", "pairs"):
        assert (tmp_path / "again" / f"d1_{name}.parquet").read_bytes() == (tmp_path / "full" / f"d1_{name}.parquet").read_bytes()
