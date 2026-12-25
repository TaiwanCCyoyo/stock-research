"""WP2 of the Lei bottom study on synthetic stocks: order of the gates, the full list of comparisons and the runner. No market data."""

from __future__ import annotations

import importlib.util
import json
import sys
from argparse import Namespace
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import lei_bottom_counts_v1 as wp1
from research_core import lei_bottom_leg_only_v1 as leg_only
from research_core import lei_bottom_outcomes_v1 as outcomes
from research_core import lei_bottom_run_v1 as study
from research_core import lei_bottom_scoring_v1 as sc
from research_core import lei_bottom_v1 as lei
from research_core import lei_bottom_wp2_v1 as wp2
from research_core import ma_bull_terrain_v1 as mbt
from scripts.tests import test_lei_bottom_counts_v1 as counts
from scripts.tests import test_lei_bottom_leg_only_v1 as d1_tests

REPO = Path(__file__).resolve().parents[2]
RUNNER = study.WP2_RUNNER
PERMIT = study.OutcomePermit("test", "g", (), "commit")
LINK = "https://github.com/TaiwanCCyoyo/stock-research/pull/999#issuecomment-1"
LAST = counts.N - 1
ROUNDS = 40
repo = counts.repo
SMALL = {"MIN_EVENTS": 4, "MIN_STOCKS": 2, "MIN_YEARS": 1, "MIN_YEAR_EVENTS": 1, "MIN_HALF_EVENTS": 0, "MIN_HALF_YEARS": 0, "MIN_EACH_OUTCOME": 0}
REGISTERED = {name: getattr(sc, name) for name in SMALL}


@pytest.fixture(scope="module", autouse=True)
def small_study() -> Iterator[None]:
    """24 stocks over two years: a wide caliper so that pairs exist, and minimums that such a sample can reach."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(lei, "CALIPER", 1.0)
        for name, value in SMALL.items():
            patch.setattr(sc, name, value)
        yield


@pytest.fixture(scope="module")
def stocks() -> dict[str, pd.DataFrame]:
    return {code: counts._stock(i + 1) for i, code in enumerate(counts.CODES)}  # noqa: SLF001


class World:
    """What WP1 and D1 leave behind for WP2."""

    def __init__(self, stocks: dict[str, pd.DataFrame]) -> None:
        built = counts._build(stocks)  # noqa: SLF001
        ranked, events, status, pairs, tallies = built
        pooled, d1_tallies = d1_tests._pool(stocks, built)  # noqa: SLF001
        self.saved = wp2.Tables(events, status, pairs)
        self.leg_only = wp2.Tables(pooled.events, pooled.status, pooled.pairs)
        self.tables = wp2.combine(self.saved, self.leg_only)
        self.wp1_counts = wp1.summarize(ranked, events, status, pairs, tallies, counts.CAL)
        self.d1_counts = leg_only.summarize(pooled, events, d1_tallies)
        self.open = {name: wp2.Prior("comparable", True) for name in wp2.prior_gates(self.wp1_counts, self.d1_counts, events)}

    @classmethod
    def balanced(cls, value: Any) -> Any:
        """The counts as a full-size study would give them: 24 stocks cannot balance five inputs or reach V4's minimum."""
        clear = {"comparability": "comparable", "enough": True, "unknown_over_10pct": False, "not_comparable": False, "below_minimum": False}
        if isinstance(value, dict):
            return {str(k): clear[k] if k in clear else cls.balanced(v) for k, v in value.items()}
        return value


@pytest.fixture(scope="module")
def world(stocks: dict[str, pd.DataFrame]) -> World:
    return World(stocks)


@pytest.fixture(scope="module")
def drawn(world: World) -> wp2.Inputs:
    return wp2.pretend(world.tables, world.open, counts.N)


def _outcomes(stocks: dict[str, pd.DataFrame], world: World) -> tuple[pd.DataFrame, pd.DataFrame]:
    days, events = wp2.wanted_days(world.tables), wp2.main_events(world.tables)
    bench = wp2.bench_opens(stocks[counts.CODES[0]])
    parts = [
        wp2.stock_outcomes(PERMIT, code, frame, days.loc[days["code"].eq(code)], events.loc[events["code"].eq(code)], bench, LAST)
        for code, frame in stocks.items()
    ]
    return pd.concat([a for a, _ in parts], ignore_index=True), pd.concat([b for _, b in parts], ignore_index=True)


# --- tables and labels --------------------------------------------------------------------------------------------------------


def test_d1_is_added_beside_wp1_and_changes_none_of_it(world: World) -> None:
    for before, after in zip(world.saved, world.tables, strict=True):
        pd.testing.assert_frame_equal(after.head(len(before)), before, check_dtype=False)
    assert len(world.leg_only.pairs) and set(world.tables.pairs["matching"]) <= set(wp2.MATCHINGS)
    days = wp2.wanted_days(world.tables)
    assert not days.duplicated(["code", "t"]).any()
    assert set(zip(world.tables.pairs["code"], world.tables.pairs["t"], strict=True)) <= set(zip(days["code"], days["t"], strict=True))
    with pytest.raises(ValueError, match="D1 only"):
        wp2.combine(world.saved, world.saved)
    with pytest.raises(ValueError, match="D1 only"):
        wp2.combine(world.tables, world.leg_only)
    twice = world.tables.pairs.copy()
    twice.loc[0, "atr0"] = 99.0
    row = twice.iloc[[0]].assign(atr0=1.0)
    with pytest.raises(ValueError, match="two ATR14"):
        wp2.wanted_days(world.tables._replace(pairs=pd.concat([twice, row])))


def test_labels_come_from_wp1s_own_prices_or_not_at_all(stocks: dict[str, pd.DataFrame], world: World) -> None:
    labels, side = _outcomes(stocks, world)
    assert len(labels) == len(wp2.wanted_days(world.tables)) and set(side["event_id"]) == set(wp2.main_events(world.tables)["event_id"])
    row = labels.iloc[7]
    frame = stocks[row["code"]]
    close, t = frame["Close"].to_numpy(), int(row["t"])
    atr0 = float(wp2.wanted_days(world.tables).iloc[7]["atr0"])
    assert row["kind"] == lei.race(close, np.ones(len(close), dtype=bool), t, atr0, LAST).kind
    code = counts.CODES[3]
    days, events = wp2.wanted_days(world.tables), wp2.main_events(world.tables)
    mine = days.loc[days["code"].eq(code)], events.loc[events["code"].eq(code)]
    bench = wp2.bench_opens(frame)
    with pytest.raises(PermissionError):
        wp2.stock_outcomes(None, code, stocks[code], *mine, bench, LAST)  # type: ignore[arg-type]
    moved = stocks[code].copy()
    moved.loc[moved.index[300], "High"] *= 1.05  # another price before the event moves ATR14
    with pytest.raises(AssertionError, match="not WP1's inputs"):
        wp2.stock_outcomes(PERMIT, code, moved, *mine, bench, LAST)


def test_failure_and_trade_of_hand_made_bars() -> None:
    close = np.full(200, 100.0)
    close[21:24] = 101.0
    close[24:] = 90.0  # closes below 95 on the fourth session
    low = close - 1
    low[22] = 94.0  # crosses 95 inside the second session only
    bars = mbt.Bars.from_arrays(close, close + 1, low, close)
    event = {"event_id": 5, "comparison": "P1", "code": "X", "year": 2011, "t0": 20, "turnover20": 1.0, "atr0": 5.0, "failure_price": 95.0,
             "lower_price": 95.0, "neckline": np.nan}  # fmt: skip
    bench = (np.linspace(10, 20, 200), np.ones(200, dtype=bool))
    row = wp2.event_side(bars, pd.DataFrame([event]), bench, 199).iloc[0]
    assert (row["failure_price|Low|20|state"], row["failure_price|Low|20|days"]) == ("failed", 2)
    assert (row["failure_price|Close|120|state"], row["failure_price|Close|120|days"]) == ("failed", 4)
    assert row["neckline|Close|20|state"] == ""  # 2B has no neckline
    assert (row["status"], row["signal"], row["entry"], row["exit"]) == ("settled", "failure", 21, 25)
    assert row["net"] == pytest.approx(lei.net_return(101.0, 90.0)) and row["below_reference"] == pytest.approx(1 - 90 / 95)
    w = wp2.event_side(bars, pd.DataFrame([event | {"comparison": "P2", "neckline": 100.5}]), bench, 199).iloc[0]
    assert (w["neckline|Close|20|state"], w["neckline|Close|20|days"]) == ("failed", 4)


# --- what the counts and the first step close ---------------------------------------------------------------------------------------


def test_the_counts_close_their_own_comparisons_before_any_outcome(world: World) -> None:
    wp1_counts = world.balanced(world.wp1_counts)
    wp1_counts["unknown"]["A3"]["over_limit"] = ["event_shape"]
    wp1_counts["matchings"]["S8:P2"]["comparability"] = "not_comparable"
    wp1_counts["matchings"]["A1"]["control"]["enough"] = False
    wp1_counts["conditions"]["resistance:P1"]["1"]["comparability"] = "not_comparable"
    wp1_counts["conditions"]["resistance:P1"]["1"]["event"]["enough"] = False
    wp1_counts["conditions"]["electronics:P2"]["0"]["event"]["enough"] = False
    prior = wp2.prior_gates(wp1_counts, world.balanced(world.d1_counts), world.tables.events)
    x = wp2.pretend(world.tables, prior, counts.N)
    for name, reasons in {
        "A3": ["unknown_over_limit"],
        "S8:P2": ["not_comparable"],
        "A1": ["below_minimum"],
        "resistance:P1": ["not_comparable", "below_minimum"],
        "electronics:P2": ["below_minimum"],
    }.items():
        assert wp2.closed_by_counts(prior, name) == reasons
        assert wp2.score(x, name, 5) == {"determinable": False, "enough_rounds": False, "p": 1.0, "closed": reasons}
    assert "closed" not in wp2.score(x, "S8:P1", 5) and "closed" not in wp2.score(x, "P2", 5)["main"]
    assert not {"A3", "S8:P2", "A1", "resistance:P1"} & {*x.tables.pairs["matching"], *x.step["gates"]} and "P2" in set(x.tables.pairs["matching"])


def test_the_merged_wp1_counts_let_both_main_comparisons_on_and_close_the_known_items(world: World) -> None:
    """The real, committed WP1 summary (counts only), with a table that has its numbers of events and unknown conditions."""
    real = json.loads((REPO / study.WP1_RECORD).with_name("summary.json").read_text(encoding="utf-8"))["counts"]
    parts = []
    for main in wp2.MAIN:
        n = real["matchings"][main]["events_after_cooldown"]
        columns = {c: np.r_[np.full(k := real["conditions"][f"{c}:{main}"]["unknown"], -1), np.zeros(n - k, dtype=int)] for c in outcomes.CELL_CONDITIONS}
        parts.append(pd.DataFrame({"comparison": main, "year": 2020, **columns}))
    prior = wp2.prior_gates(real, world.balanced(world.d1_counts), pd.concat(parts, ignore_index=True))
    assert wp2.main_stops(real, prior) == {}
    assert {name: reasons for name in wp2.JOBS if (reasons := wp2.closed_by_counts(prior, name))} == {
        "A3": ["unknown_over_limit"],
        "S8:P2": ["not_comparable"],
        "resistance:P1": ["not_comparable", "below_minimum"],
        "market_up:P1": ["condition_unknown_over_limit"],
    }


def test_a_main_comparison_stops_on_any_flag_or_side_the_counts_reported(world: World) -> None:
    def stops(**change: Any) -> dict[str, list[str]]:
        found = world.balanced(world.wp1_counts)
        found["stop_before_wp2"]["P2"] |= change.get("flags", {})
        for side in change.get("small", ()):
            found["matchings"]["P2"][side]["enough"] = False
        return wp2.main_stops(found, wp2.prior_gates(found, world.balanced(world.d1_counts), world.tables.events))

    assert stops() == {}
    for flag in ("unknown_over_10pct", "not_comparable", "below_minimum"):
        assert stops(flags={flag: True}) == {"P2": [f"stop_before_wp2.{flag}"]}
    for side in ("event", "control"):  # the flag alone is not trusted either
        assert stops(small=(side,)) == {"P2": ["below_minimum"]}
    assert stops(flags={"below_minimum": None}) == {"P2": ["stop_before_wp2.below_minimum"]}


def test_an_unknown_condition_closes_its_own_pairs_before_labels_and_keeps_every_event(world: World) -> None:
    """Over 10% unknown: the item's own controls get no label; the shared main pairs and the raw denominator stay."""
    events = world.tables.events.copy()
    own = events.index[events["comparison"].eq("P1")]
    events.loc[own[: len(own) // 5 + 1], ["support", "market_up"]] = -1
    tables = world.tables._replace(events=events)
    prior = wp2.prior_gates(world.balanced(world.wp1_counts), world.balanced(world.d1_counts), events)
    for item in ("support:P1", "market_up:P1"):
        assert wp2.closed_by_counts(prior, item) == ["condition_unknown_over_limit"]
    left = wp2.open_tables(tables, prior)
    assert "support:P1" in set(tables.pairs["matching"]) and "support:P1" not in set(left.pairs["matching"])
    assert left.pairs["matching"].eq("P1").sum() == tables.pairs["matching"].eq("P1").sum() > 0
    pd.testing.assert_frame_equal(left.events, events)
    x = wp2.pretend(tables, prior, counts.N)
    assert x.step["conditions"]["support:P1"]["events"] == len(own) and not x.step["conditions"]["support:P1"]["passes"]
    assert "closed" not in wp2.score(x, "P1", 5)["main"] and wp2.score(x, "market_up:P1", 5)["p"] == 1.0


def test_what_the_counts_closed_is_never_labelled(stocks: dict[str, pd.DataFrame], world: World) -> None:
    """D1 below its minimum: its own stock-days get no label and no gate, and P1 stays exactly as it was."""
    prior = {**world.open, "D1": wp2.Prior("comparable", True, enough=False), "A5": wp2.Prior("comparable", False)}
    left = wp2.open_tables(world.tables, prior)
    assert {"D1", "A5"} & set(world.tables.pairs["matching"]) == {"D1", "A5"} and not {"D1", "A5"} & {*left.pairs["matching"], *left.status["matching"]}
    pd.testing.assert_frame_equal(left.events, world.tables.events)
    days = wp2.wanted_days(left)
    needed = {(c, t) for name in wp2.open_matchings(prior) for c, t in left.pairs.loc[left.pairs["matching"].eq(name), ["code", "t"]].itertuples(index=False)}
    kept = left.status.loc[left.status["status"].eq("matched"), "event_id"]
    needed |= set(left.events.loc[left.events["event_id"].isin(kept), ["code", "t0"]].itertuples(index=False, name=None))
    assert set(days[["code", "t"]].itertuples(index=False, name=None)) == needed and len(days) < len(wp2.wanted_days(world.tables))
    x = wp2.pretend(world.tables, prior, counts.N)
    assert not {"D1", "A5"} & set(x.step["gates"])
    assert wp2.score(x, "D1", 5) == {"descriptive_only": True, "closed": ["below_minimum"]} and wp2.score(x, "A5", 5)["closed"] == ["unknown_over_limit"]
    result = wp2.assemble(wp2.score_all(x, rounds=5), x.step)
    assert result["A"]["A5"]["verdict"] == "undeterminable" and "closed" not in result["main"]["P1"]
    both = {**world.open, "P1": wp2.Prior("not_comparable", True)}
    closed = wp2.score(wp2.pretend(world.tables, both, counts.N), "P1", 5)
    assert closed["main"]["closed"] == ["not_comparable"] and set(closed["sensitivities"]) == set(sc.MAIN_PAIR_ITEMS)


def _over(x: wp2.Inputs, *names: str) -> wp2.Inputs:
    """The same inputs whose first step found these main comparisons over the unknown limit."""
    step = json.loads(json.dumps(x.step, default=str))
    for name in names:
        step["gates"][name] |= {"passes": False, "stop": True}
    return x._replace(step={**step, "stop": list(names)})


def test_one_comparison_over_the_limit_stops_all_and_a_record_opens_only_the_other(drawn: wp2.Inputs) -> None:
    stopped = _over(drawn, "P2")
    with pytest.raises(PermissionError, match="P2"):
        wp2.score_all(stopped, rounds=5)
    for job in ("P1", "A1", "O20:P1", "electronics:P1", "D1"):  # even asked one by one
        raw = wp2.score(stopped, job, 5)
        assert (raw["main"] if job == "P1" else raw)["closed"] == ["unknown_over_limit"], job
    assert wp2.score(stopped, "describe:P1", 5) == {"closed": ["unknown_over_limit"]}
    result = wp2.assemble(wp2.score_all(stopped._replace(record=LINK), rounds=ROUNDS), stopped.step)
    assert "closed" not in result["main"]["P1"] and result["main"]["P2"]["closed"] == ["unknown_over_limit"]
    assert result["main"]["P2"]["verdict"] == "undeterminable" and result["headline"]["shape"] != "not_supported"
    assert all("closed" in pair["P2"] and "closed" not in pair["P1"] for pair in result["sensitivities"].values())
    assert all("closed" in result["I"][f"{c}:P2"] for c in outcomes.CELL_CONDITIONS) and "closed" in result["O"]["OMA:P2"]
    assert result["describe"]["P2"] == {"closed": ["unknown_over_limit"]} and "failure" in result["describe"]["P1"]


def test_a_closed_condition_keeps_its_place_and_says_why(drawn: wp2.Inputs) -> None:
    step = json.loads(json.dumps(drawn.step, default=str))
    assert "closed" not in wp2.score(drawn, "support:P2", 5)
    step["conditions"]["support:P2"]["passes"] = False
    x = drawn._replace(step=step)
    assert wp2.score(x, "support:P2", 5) == {"determinable": False, "enough_rounds": False, "p": 1.0, "closed": ["condition_unknown_over_limit"]}
    assert "closed" not in wp2.score(x, "resistance:P2", 5) and "closed" not in wp2.score(x, "P2", 5)["main"]


# --- the registered list, and what is reported ----------------------------------------------------------------------------------------


def test_the_list_is_the_registered_one() -> None:
    assert wp2.SENSITIVITIES == tuple(f"S{i}" for i in range(1, 12))
    assert (len(wp2.A_FAMILY), len(wp2.O_FAMILY), len(wp2.I_FAMILY), len(wp2.JOBS)) == (8, 4, 8, 2 + 6 + 8 + 4 + 8 + 1 + 2)
    assert set(wp2.MATCHINGS) == {m.name for m in wp1.matchings()} | {"D1"}
    assert set(sc.MAIN_PAIR_ITEMS) | set(wp2.OWN_PAIR_ITEMS) == set(wp2.SENSITIVITIES)


def test_every_registered_comparison_is_there_and_nothing_else_enters(drawn: wp2.Inputs) -> None:
    raw = wp2.score_all(drawn, rounds=ROUNDS)
    result = wp2.assemble(raw, drawn.step)
    assert set(result["main"]) == {"P1", "P2"} and all(set(pair) == {"P1", "P2"} for pair in result["sensitivities"].values())
    assert all("holm_rejected" in item for family in ("main", "A", "O", "I") for item in result[family].values())
    assert result["D1"]["descriptive_only"] and not {"p", "verdict"} & set(result["D1"])
    counted_small = drawn._replace(prior={**drawn.prior, "D1": wp2.Prior("comparable", True, enough=False)})
    assert wp2.score(counted_small, "D1", 5) == {"descriptive_only": True, "closed": ["below_minimum"]}
    for job in ("P1", "P2", "S7:P1", "A5", "support:P2", "D1", "describe:P2"):
        with pytest.raises(ValueError, match=job):
            wp2.assemble({k: v for k, v in raw.items() if k != job}, drawn.step)
    with pytest.raises(ValueError, match="unregistered"):
        wp2.assemble({**raw, "A9": raw["A1"]}, drawn.step)


def test_the_number_of_workers_changes_no_value(drawn: wp2.Inputs, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in REGISTERED.items():  # a new process has the registered minimums, never this file's smaller ones
        monkeypatch.setattr(sc, name, value)
    serial, parallel = (wp2.score_all(drawn, workers=workers, rounds=ROUNDS) for workers in (1, 2))
    assert np.isfinite(serial["P2"]["main"]["estimate"]) and np.isfinite(serial["P2"]["main"]["low"])
    assert json.dumps(parallel, default=str) == json.dumps(serial, default=str)


def test_the_main_answer_is_the_plain_evaluation_and_a_planted_effect_is_found(world: World, drawn: wp2.Inputs) -> None:
    kept, mine = outcomes.attach(drawn.labels, *world.saved[:1], world.saved.pairs, world.saved.status, "P2")
    sample = sc.Sample.build(kept, mine)
    direct = sc.evaluate(sample, sc.difference(sc.DECIDED), comparability="comparable", unknown_passes=True, rounds=ROUNDS, score=sc.DECIDED)
    assert json.dumps(wp2.score(drawn, "P2", ROUNDS)["main"], default=str) == json.dumps(direct, default=str)
    # the stock-days of W events go up, every other day goes either way
    events = pd.DataFrame({"code": kept["code"], "t": kept["t0"], "hit": True})
    hit = drawn.labels[["code", "t"]].merge(events, on=["code", "t"], how="left")["hit"].eq(True).to_numpy()
    planted = drawn._replace(labels=drawn.labels.assign(kind=np.where(hit, lei.UP, drawn.labels["kind"])))
    main = wp2.score(planted, "P2", ROUNDS)["main"]
    assert main["estimate"] > 0.2 and main["low"] > 0


def test_descriptions_cover_both_sides_and_the_event_side(stocks: dict[str, pd.DataFrame], world: World) -> None:
    labels, side = _outcomes(stocks, world)
    step = outcomes.first_step(labels, world.tables.events, world.tables.pairs, world.tables.status, wp2.MATCHINGS)
    assert step["stop"] == []  # the synthetic stocks miss no price
    x = wp2.Inputs(world.tables, labels, side, step, world.open)
    two_b, w = (wp2.score(x, f"describe:{name}", ROUNDS) for name in ("P1", "P2"))
    for record in (two_b, w):
        for name in ("event", "control"):
            assert sum(record[name]["raw_shares"].values()) == pytest.approx(1)
            assert set(record[name]["sessions_to_line"]) == {"up", "down"} and set(record[name]["later_return"]) == {"20", "60", "120"}
        assert sum(record["trades"]["all"]["flow"].values()) == record["trades"]["all"]["events"]
        flow = record["events_by_matching_status"]
        assert flow["matched"] == record["trades"]["all"]["events"]
    extra = pd.DataFrame([{"matching": "P1", "event_id": -1, "status": "unmatched", "in_caliper": 2}])
    more = x._replace(tables=world.tables._replace(status=pd.concat([world.tables.status, extra], ignore_index=True)))
    assert wp2.score(more, "describe:P1", 5)["events_by_matching_status"]["unmatched"] == 1  # said, though not described
    assert "prior_length_groups" in two_b and "prior_length_groups" not in w
    assert len(two_b["failure"]) == 4 and len(w["failure"]) == 10
    quarter = w["oma_by_quarter_line"]
    assert quarter["at_or_above"]["events"] + quarter["below"]["events"] == w["trades"]["all"]["events"]
    with pytest.raises(ValueError, match="do not cover"):
        wp2.score(x._replace(side=side.loc[side.index != int(np.flatnonzero(side["comparison"].eq("P1"))[0])]), "describe:P1", 5)


def test_what_the_counts_closed_is_said_beside_the_headline_and_is_no_flip(drawn: wp2.Inputs) -> None:
    """S8:P2 is known to be not comparable before any outcome: with a helpful P2 the headline says so, and D1 never appears."""
    raw = wp2.score_all(drawn, rounds=5)
    good = {"determinable": True, "enough_rounds": True, "estimate": 0.05, "early": 0.04, "late": 0.04, "low": 0.03, "high": 0.07, "p": 0.001}
    for main in wp2.MAIN:
        raw[main] = {"main": good, "sensitivities": dict.fromkeys(sc.MAIN_PAIR_ITEMS, good)}
        for item in wp2.OWN_PAIR_ITEMS:
            raw[f"{item}:{main}"] = good
    assert wp2.assemble(raw, drawn.step)["headline"]["warnings"] == []
    raw["S8:P2"] = sc.placeholder(["not_comparable"])
    raw["D1"] = {"descriptive_only": True, "closed": ["below_minimum"]}
    headline = wp2.assemble(raw, drawn.step)["headline"]
    assert [(w["comparison"], w["item"], w["kind"]) for w in headline["warnings"]] == [("P2", "S8", "undeterminable")]
    assert headline["sentences"] == ["底部 2B：比較常先漲", "W 底：比較常先漲（其中 S8 判定不了）"] and "D1" not in json.dumps(headline)


# --- the review that may unlock the other comparison -----------------------------------------------------------------------------------------


def _record(path: Path, **changes: Any) -> Path:
    front = {"generation": "g1", "first_step_sha256": "abc", "over_limit": ["P2"], "unaffected": ["P1"], "cause": "one delisted group", "review": LINK,
             "checked": dict.fromkeys(study.CHECKED, "looked at")} | changes  # fmt: skip
    path.write_text(f"---\n{json.dumps(front)}\n---\n\n# text\n", encoding="utf-8")
    return path


def test_a_review_record_must_be_about_this_first_step_and_say_why(tmp_path: Path) -> None:
    args: dict[str, Any] = {"generation": "g1", "first_step_sha256": "abc", "stopped": ["P2"]}
    path = tmp_path / "review.md"
    assert study.independence_link(_record(path), **args) == LINK
    for changes, message in (
        ({"generation": "g2"}, "generation"),
        ({"first_step_sha256": "other"}, "first_step_sha256"),
        ({"over_limit": ["P1"]}, "over_limit"),
        ({"unaffected": ["P1", "P2"]}, "unaffected"),
        ({"cause": " "}, "no cause"),
        ({"checked": {"source": "x", "generation": "x", "eligibility": "x"}}, "matching"),
        ({"review": "https://example.com/pull/1#x"}, "no link"),
    ):
        with pytest.raises(SystemExit, match=message):
            study.independence_link(_record(path, **changes), **args)
    path.write_text(f"see {LINK}", encoding="utf-8")
    with pytest.raises(SystemExit, match="front matter"):
        study.independence_link(path, **args)
    with pytest.raises(SystemExit, match="nothing to unlock"):
        study.independence_link(_record(path, over_limit=["P1", "P2"], unaffected=[]), generation="g1", first_step_sha256="abc", stopped=["P1", "P2"])


def test_the_first_step_must_be_committed_as_it_stands(repo: tuple[Path, dict[int, str]]) -> None:  # noqa: F811
    root, _ = repo
    git, write = counts._git, counts._write  # noqa: SLF001
    with pytest.raises(SystemExit, match="commit .*first_step.json first"):
        study.require_committed(study.FIRST_STEP, root)
    write(root, study.FIRST_STEP, "{}")
    with pytest.raises(SystemExit, match="first_step.json first"):  # on disk is not enough
        study.require_committed(study.FIRST_STEP, root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "step")
    assert study.require_committed(study.FIRST_STEP, root).read_text(encoding="utf-8") == "{}"
    write(root, study.FIRST_STEP, "{ }")
    with pytest.raises(SystemExit, match="differs"):
        study.require_committed(study.FIRST_STEP, root)


# --- the runner, from saved counts to a summary ---------------------------------------------------------------------------------------------------


@pytest.fixture
def runner(stocks: dict[str, pd.DataFrame], world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    spec = importlib.util.spec_from_file_location("lei_bottom_wp2_run", REPO / RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    root = tmp_path / "repo"
    saved, d1 = tmp_path / "wp1", tmp_path / "d1"
    for folder in (saved, d1, (root / study.FIRST_STEP).parent):
        folder.mkdir(parents=True)
    for name in wp2.Tables._fields:
        getattr(world.saved, name).to_parquet(saved / f"{name}.parquet", index=False)
        getattr(world.leg_only, name).to_parquet(d1 / f"d1_{name}.parquet", index=False)
    study.write_json(saved / "summary.json", {"counts": world.balanced(world.wp1_counts)})
    study.write_json(d1 / "summary.json", {"counts": world.balanced(world.d1_counts)})
    (saved / "industries.json").write_text("{}", encoding="utf-8")
    files = {name: saved / name for name in module.io.WP1_SHA256}
    monkeypatch.setattr(module.io, "WP1_SHA256", {name: module.file_digest(path) for name, path in files.items()})
    recorded = {study.WP1_RECORD: module.io.WP1_SHA256, study.D1_RECORD: {path.name: module.file_digest(path) for path in d1.iterdir()}}

    class Run:
        def __init__(self, name: str) -> None:
            self.path = tmp_path / "scratch" / name
            self.path.mkdir(parents=True, exist_ok=True)

        def __enter__(self) -> Run:
            return self

        def __exit__(self, *_: object) -> None: ...

        def heartbeat(self, **_: object) -> None: ...

        def mark(self, *_: object, **__: object) -> None: ...

    registry: list[dict[str, Any]] = []

    def opened(generation: str, files: list[Path]) -> study.OutcomePermit:
        if not registry:
            raise SystemExit("no exposure event")
        assert len(files) == 6 and all(module.file_digest(file) in registry[0]["note"] for file in files) and "#218" in registry[0]["note"]
        return study.OutcomePermit(study.EXPOSURE_ID, generation, (), "commit")

    merged: list[tuple[str, ...]] = []

    def evidence(runner: str, records: tuple[str, ...] = ()) -> dict[str, Any]:
        merged.append(records)
        return {"stage": "agreed"}

    receipts: list[dict[str, Any]] = []
    for target, name, value in (
        (module, "CAL", counts.CAL),
        (module, "REPO_ROOT", root),
        (module, "PROBE_WORKERS", (1,)),
        (module, "PROBE_ROUNDS", (2, 4)),
        (module, "assert_producer_idle", lambda: None),
        (module.io, "assert_producer_idle", lambda: None),
        (module.io, "CUTOFF", counts.CAL[-1]),
        (module.io, "read_basis", lambda code, basis, calendar: (stocks.get(code, stocks[counts.CODES[0]]), {"basis": basis})),
        (module.mo, "pr17_codes", lambda: counts.CODES),
        (module, "representative_codes", lambda codes: codes[:3]),
        (module.study, "locked_evidence", evidence),
        (module.study, "open_outcomes", opened),
        (module.study, "recorded_sha256", lambda record, generation: recorded[record]),
        (module.study, "require_committed", lambda name: root / name),
        (module.study, "tree_id", lambda folder: f"tree of {folder}"),
        (module.shared_run, "require_held", lambda *_: None),
        (module.shared_run, "code_identity", lambda: {"dirty": False, "commit": "abc"}),
        (module.scoring, "ROUNDS", ROUNDS),
        (module, "fingerprint_inputs", lambda _: {}),
        (module, "family_dir", lambda: tmp_path),
        (module, "write_run_receipt", lambda path, **kw: receipts.append(kw)),
        (module, "create_run", lambda task, name, **_: Run(name.split("-")[1])),
        (module, "open_run", lambda task, name: Run(name)),
    ):
        monkeypatch.setattr(target, name, value)
    monkeypatch.setattr(module, "test", Namespace(root=root, saved=saved, d1=d1, registry=registry, receipts=receipts, merged=merged), raising=False)
    return module


OUTCOME_WORDS = ("estimate", "raw_shares", "difference", "verdict", "headline", "event_share")


def test_the_runner_goes_from_exposure_to_first_step_to_comparison(runner: Any, tmp_path: Path) -> None:
    t = runner.test
    base = {"wp1": t.saved, "d1": t.d1}
    assert runner.run_check(Namespace(**base))["stock_days"] > 0 and study.WP2_RECORDS in t.merged
    with pytest.raises(SystemExit, match="no exposure"):
        runner.run_probe(Namespace(**base, out=tmp_path / "early"))
    event = runner.run_exposure(Namespace(**base))
    assert (event["id"], event["window"], event["source"]) == (study.EXPOSURE_ID, study.EXPOSURE_WINDOW, study.MISSION)
    t.registry.append(event)
    runner.run_probe(Namespace(**base, out=tmp_path / "probe"))
    probe = (tmp_path / "probe" / runner.PROBE_RECORD).read_text(encoding="utf-8")
    assert not [word for word in OUTCOME_WORDS if f'"{word}"' in probe] and set(json.loads(probe)["scoring"]["full_seconds"]) == set(wp2.JOBS)

    answer = runner.run_first_step(Namespace(**base, probe=tmp_path / "probe", out=tmp_path / "first", workers=1, resume_run=None))
    assert answer["stop"] == []
    text = (tmp_path / "first" / "first_step.json").read_text(encoding="utf-8")
    assert not [word for word in (*OUTCOME_WORDS, "up", "down", "undecided") if f'"{word}"' in text]
    (tmp_path / "scratch" / "first" / "stocks" / f"{counts.CODES[2]}.events.parquet").unlink()
    runner.run_first_step(Namespace(**base, probe=tmp_path / "probe", out=tmp_path / "again", workers=1, resume_run="first"))
    for name in ("labels.parquet", "event_side.parquet", "first_step.json"):
        assert (tmp_path / "again" / name).read_bytes() == (tmp_path / "first" / name).read_bytes()

    compare = Namespace(**base, first=tmp_path / "first", out=tmp_path / "compare", workers=1)
    committed = t.root / study.FIRST_STEP
    committed.write_text(text.replace(runner.io.GENERATION, "another"), encoding="utf-8")
    with pytest.raises(SystemExit, match="first_step.json"):
        runner.run_compare(compare)
    committed.write_text(text, encoding="utf-8")
    runner.run_compare(compare)
    results = json.loads((tmp_path / "compare" / "summary.json").read_text(encoding="utf-8"))["results"]
    assert set(results["main"]) == {"P1", "P2"} and len(results["sensitivities"]) == 11
    assert [r["parameters"]["mode"] for r in t.receipts] == ["first-step", "first-step", "compare"]

    labels = pd.read_parquet(tmp_path / "first" / "labels.parquet")
    labels.assign(kind=lei.UP).to_parquet(tmp_path / "first" / "labels.parquet", index=False)
    with pytest.raises(SystemExit, match="labels.parquet"):  # the labels are the first step's or nothing
        runner.run_compare(Namespace(**{**vars(compare), "out": tmp_path / "other"}))


def test_the_runner_reads_no_price_when_a_main_sample_is_too_small(runner: Any, world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = runner.test
    small = world.balanced(world.wp1_counts)
    small["matchings"]["P2"]["event"]["enough"] = False
    small["stop_before_wp2"]["P2"]["below_minimum"] = True
    study.write_json(t.saved / "summary.json", {"counts": small})
    monkeypatch.setitem(runner.io.WP1_SHA256, "summary.json", runner.file_digest(t.saved / "summary.json"))
    monkeypatch.setattr(runner.io, "read_basis", lambda *_: pytest.fail("a price was read"))
    monkeypatch.setattr(runner.study, "open_outcomes", lambda *_: pytest.fail("a permit was asked for"))
    args = Namespace(wp1=t.saved, d1=t.d1, probe=tmp_path, first=tmp_path, out=tmp_path / "out", workers=1, resume_run=None)
    for mode in runner.MODES.values():
        with pytest.raises(SystemExit, match="P2.*below_minimum"):
            mode(args)
    assert not (tmp_path / "out").exists()


def test_the_first_step_needs_a_finished_probe_of_these_inputs_and_this_code(runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = {"wp1": runner.test.saved, "d1": runner.test.d1}
    runner.test.registry.append(runner.run_exposure(Namespace(**base)))
    probe = tmp_path / "probe"
    runner.run_probe(Namespace(**base, out=probe))
    path = probe / runner.PROBE_RECORD
    good = json.loads(path.read_text(encoding="utf-8"))
    monkeypatch.setattr(runner.io, "read_basis", lambda *_: pytest.fail("a price was read"))

    def first(folder: Path = probe) -> None:
        runner.run_first_step(Namespace(**base, probe=folder, out=tmp_path / "first", workers=1, resume_run=None))

    with pytest.raises(SystemExit, match="run the probe first"):
        first(tmp_path)
    for key in ("definition", "generation", "inputs_sha256", "runner_commit", "research_core_tree"):
        path.write_text(json.dumps({**good, key: "another"}), encoding="utf-8")
        with pytest.raises(SystemExit, match=key):
            first()
    row = good["labels"][0]
    unfinished: tuple[dict[str, Any], ...] = (
        {"codes": good["codes"][:2]},
        {"labels": []},
        {"labels": [row, {**row, "workers": 4}]},  # not the worker counts the probe must compare
        {"labels": [{**row, "identical_to_serial": False}]},
        {"scoring": {"full_seconds": {k: v for k, v in good["scoring"]["full_seconds"].items() if k != "P2"}}},
        {"scoring": {"full_seconds": {**good["scoring"]["full_seconds"], "P1": None}}},
    )
    for change in unfinished:
        path.write_text(json.dumps({**good, **change}), encoding="utf-8")
        with pytest.raises(SystemExit, match="did not finish"):
            first()
    assert not (tmp_path / "first").exists()


def test_the_runner_waits_for_the_review_when_a_comparison_is_over_the_limit(runner: Any, tmp_path: Path) -> None:
    t = runner.test
    base = {"wp1": t.saved, "d1": t.d1}
    t.registry.append(runner.run_exposure(Namespace(**base)))
    first = tmp_path / "first"
    runner.run_probe(Namespace(**base, out=tmp_path / "probe"))
    runner.run_first_step(Namespace(**base, probe=tmp_path / "probe", out=first, workers=1, resume_run=None))
    saved = json.loads((first / "first_step.json").read_text(encoding="utf-8"))
    saved["step"]["stop"] = ["P2"]
    saved["step"]["gates"]["P2"] |= {"passes": False, "stop": True}
    for path in (first / "first_step.json", t.root / study.FIRST_STEP):
        path.write_text(json.dumps(saved), encoding="utf-8")
    review = t.root / study.UNKNOWN_REVIEW
    digest = runner.file_digest(first / "first_step.json")
    _record(review, generation=runner.io.GENERATION, first_step_sha256="another first step")
    compare = Namespace(**base, first=first, out=tmp_path / "compare", workers=1)
    with pytest.raises(SystemExit, match="first_step_sha256"):
        runner.run_compare(compare)
    assert (study.UNKNOWN_REVIEW,) in t.merged and not (tmp_path / "compare").exists()
    _record(review, generation=runner.io.GENERATION, first_step_sha256=digest)
    runner.run_compare(compare)
    summary = json.loads((tmp_path / "compare" / "summary.json").read_text(encoding="utf-8"))
    assert summary["unknown_review"] == LINK and summary["results"]["main"]["P2"]["closed"] == ["unknown_over_limit"]
    assert "closed" not in summary["results"]["main"]["P1"]
