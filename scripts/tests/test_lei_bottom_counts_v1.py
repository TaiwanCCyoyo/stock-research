"""WP1 rows, matching and run order of the Lei bottom study on synthetic stocks; no market data is read."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from argparse import Namespace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import lei_bottom_counts_v1 as wp1
from research_core import lei_bottom_outcomes_v1 as wp2
from research_core import lei_bottom_run_v1 as study
from research_core import lei_bottom_scoring_v1 as sc
from research_core import lei_bottom_v1 as lei
from research_core import ma_bull_terrain_v1 as mbt
from research_core.ma_bull_terrain_counts_v1 import prepared_valid
from research_core.patterns.lei_source_examples_v1 import examples

REPO = Path(__file__).resolve().parents[2]
N = 760
CAL = pd.bdate_range("2010-01-04", periods=N)
PERIOD = wp1.Period.of(CAL)
CODES = [str(1101 + i) for i in range(24)]
MARKET = np.ones(N, dtype=np.int8)


def _stock(seed: int, n: int = N) -> pd.DataFrame:
    rng, common = np.random.default_rng(seed), np.random.default_rng(0)
    close = 50 * np.exp(np.cumsum(common.normal(0, 0.012, n) + rng.normal(0, 0.012, n)))
    open_ = close * np.exp(rng.normal(0, 0.005, n))
    high = np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.005, n)))
    low = np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.005, n)))
    lots = 1000.0 * (1 + rng.random(n))
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "VolumeLots": lots, "RawClose": close, "Quality": True}, index=CAL[:n])


def _rows(code: str, reference: pd.DataFrame, industry: str | None = "半導體業") -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    return wp1.stock_rows(code, reference, pd.Series(1.0, index=reference.index), industry=industry, market=MARKET, period=PERIOD)


Built = tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, Any]]


def _build(stocks: dict[str, pd.DataFrame], wanted: list[wp1.Matching] | None = None) -> Built:
    out = {code: _rows(code, frame) for code, frame in stocks.items()}
    ranked = wp1.add_ranks(pd.concat([panel for panel, _, _ in out.values()], ignore_index=True))
    events = wp1.number_events(pd.concat([e for _, e, _ in out.values()], ignore_index=True), ranked)
    status, pairs = wp1.match(ranked, events, wanted)
    return ranked, events, status, pairs, {code: tally for code, (_, _, tally) in out.items()}


@pytest.fixture(scope="module")
def stocks() -> dict[str, pd.DataFrame]:
    return {code: _stock(i + 1) for i, code in enumerate(CODES)}


@pytest.fixture(scope="module")
def built(stocks: dict[str, pd.DataFrame]) -> Built:
    return _build(stocks)


# --- rows of one stock ---------------------------------------------------------------------------------


def test_the_sample_runs_from_2011_to_the_last_full_window() -> None:
    assert (PERIOD.stop, PERIOD.last) == (N - 1 - lei.HORIZON, N - 1)
    assert CAL.strftime("%Y-%m-%d")[PERIOD.first] == "2011-01-03"


def test_events_keep_the_cooldown_and_carry_the_prices_known_at_t0(stocks: dict[str, pd.DataFrame], built: Built) -> None:
    _, events, status, _, _ = built
    assert set(events["comparison"]) >= {"P1", "P2", "A5", "A7", "A8"}
    for _, group in events.groupby(["comparison", "code"]):
        assert (np.diff(np.sort(group["t0"].to_numpy())) > lei.COOLDOWN).all()
    assert events["t0"].between(PERIOD.first, PERIOD.stop).all() and events["event_id"].is_unique
    w = events.loc[events["comparison"].eq("P2")]
    for row in w.to_dict("records"):
        frame = stocks[row["code"]]
        assert frame["Close"].iloc[row["t0"]] > row["neckline"] > row["failure_price"] >= row["lower_price"]
        assert row["failure_price"] in frame["Low"].iloc[: row["t0"] + 1].tolist()  # the second bottom's own low
    b = events.loc[events["comparison"].eq("P1")]
    assert len(b) and b["failure_price"].tolist() == b["lower_price"].tolist()
    assert b["neckline"].isna().to_numpy().all() and b["prior_sessions"].min() > 0
    # events later excluded (unmatched here) went through the same cooldown and are never replaced
    assert status["status"].eq("unmatched").to_numpy().any()


def test_both_w_columns_on_one_day_make_one_event_with_the_lw_record() -> None:
    lw = next(e for e in examples() if e.name == "w_typical")
    bars = lw.bars()
    scan = wp1.w_bottom.scan(bars)
    event = next(e for e in scan.events if e.subtype_id == "LW")
    twin = type(event)(event.pattern_id, "LW_lower_second", event.t0, event.window_start, event.pivot, 1.0, 1.0, (("l2_level", 1.0),))
    found = {(e.subtype_id, e.t0): e for e in (event, twin)}
    details = wp1._details("P2", event.t0, found)  # noqa: SLF001
    assert details["both_w_columns"] and details["column"] == "LW" and details["failure_price"] == dict(event.details)["l2_level"]


def test_a_changed_future_changes_nothing_known_before_it(stocks: dict[str, pd.DataFrame], built: Built) -> None:
    """Rewrite every price after a day: days, events, ranks and pairs up to it stay the same."""
    cut = 520
    changed = {}
    for i, (code, frame) in enumerate(stocks.items()):
        other = _stock(1000 + i)
        columns = ["Open", "High", "Low", "Close", "RawClose"]
        other[columns] *= float(frame["Close"].iloc[cut]) / float(other["Close"].iloc[cut])
        changed[code] = pd.concat([frame.iloc[: cut + 1], other.iloc[cut + 1 :]])
    after = _build(changed)
    for before_table, after_table, day in zip(built[:2], after[:2], ("t", "t0"), strict=True):
        drop = [c for c in ("event_id",) if c in before_table]
        a, b = (f.loc[f[day] <= cut].drop(columns=drop).reset_index(drop=True) for f in (before_table, after_table))
        pd.testing.assert_frame_equal(a, b, check_exact=True)

    def known(data: Built) -> pd.DataFrame:
        _, events, status, pairs, _ = data
        names = events.loc[events["t0"] <= cut, ["event_id", "comparison", "code", "t0"]].rename(columns={"code": "event_code"})
        same_day = pairs.loc[~pairs["matching"].str.startswith("S7")]  # S7 may look at later dates by design
        assert set(status["event_id"]) == set(events["event_id"])
        return names.merge(same_day, on="event_id").drop(columns="event_id").reset_index(drop=True)

    assert len(known(built)) > 50
    pd.testing.assert_frame_equal(known(built), known(after), check_exact=True)


def test_rounding_past_high_or_low_keeps_one_table_of_valid_days() -> None:
    reference = _stock(3)
    day = 400
    reference.iloc[day, reference.columns.get_loc("High")] = float(reference[["Open", "Close"]].iloc[day].max()) * (1 - 1e-12)
    panel, _, tally = _rows("9999", reference)
    assert tally["widened_high_low"] == 1 and tally["quality_true_bad_ohlc"] == 0 and (panel["t"] == day).any()
    reference.iloc[day, reference.columns.get_loc("High")] = float(reference["Low"].iloc[day]) * 0.9
    assert _rows("9999", reference)[2]["quality_true_bad_ohlc"] == 1


def test_a_missing_day_ends_eligibility_and_unknown_industry_cannot_be_matched() -> None:
    reference = _stock(4)
    reference.iloc[450, reference.columns.get_loc("Quality")] = False
    panel, _, _ = _rows("9999", reference, industry=None)
    assert not set(range(450, 510)) & set(panel["t"]) and 510 in set(panel["t"])
    assert set(panel["electronics"]) == {-1} and set(wp1.add_ranks(panel)["known"]) == {False}


# --- controls --------------------------------------------------------------------------------------------------


def _panel(days: list[int], codes: list[str], **columns: Any) -> pd.DataFrame:
    """Hand panel: every stock on every day, inputs rising with the code, no signal anywhere."""
    frame = pd.DataFrame([(c, d) for d in days for c in codes], columns=pd.Index(["code", "t"]))
    frame["year"] = 2015
    for name in ("B", "W", *wp1.VARIANTS, "resistance", "support"):
        frame[name] = 0
    frame["quiet"], frame["atr_ok"], frame["atr0"], frame["electronics"], frame["market_up"] = True, True, 1.0, 1, 1
    for name in (*lei.COVARIATES, "ret5", "day_return", "sma60_gap", "raw_close"):
        frame[name] = 0.0  # all tied: every rank is 0.5
    return frame.assign(**columns)


def _events(*rows: tuple[str, str, int]) -> pd.DataFrame:
    base = {"year": 2015, "half": 0, "column": "x", "both_w_columns": False, "failure_price": 1.0, "lower_price": 1.0, "neckline": 1.0}
    return pd.DataFrame([{"comparison": m, "code": c, "t0": t, **base, "prior_sessions": 30.0, "window_start": 0} for m, c, t in rows])


def _set(frame: pd.DataFrame, code: str, day: int, **values: Any) -> None:
    frame.loc[frame["code"].eq(code) & frame["t"].eq(day), list(values)] = list(values.values())


def _controls(panel: pd.DataFrame, events: pd.DataFrame, matching: str) -> list[tuple[str, int]]:
    ranked = wp1.add_ranks(panel)
    wanted = [m for m in wp1.matchings() if m.name == matching]
    _, pairs = wp1.match(ranked, wp1.number_events(events, ranked), wanted)
    assert set(pairs.groupby("event_id")["weight"].sum().round(12)) <= {1.0}
    return list(zip(pairs["code"], pairs["t"], strict=True))


LETTERS = list("ABCDEFGH")


def test_controls_are_the_same_day_proven_without_signal_and_the_same_kind_of_industry() -> None:
    panel = _panel([500, 501], LETTERS)
    _set(panel, "H", 500, B=1)
    _set(panel, "A", 500, B=-1)  # unknown is not a proven absence
    _set(panel, "B", 500, W=1)
    _set(panel, "C", 500, electronics=0)
    _set(panel, "D", 501, B=1)  # a signal the next day does not matter
    assert _controls(panel, _events(("P1", "H", 500)), "P1") == [("D", 500), ("E", 500), ("F", 500), ("G", 500)]
    _set(panel, "E", 500, atr_ok=False)
    assert _controls(panel, _events(("P1", "H", 500)), "P1") == [("D", 500), ("F", 500), ("G", 500)]
    _set(panel, "F", 500, liq=np.nan)
    assert _controls(panel, _events(("P1", "H", 500)), "P1") == []  # two left: unmatched


def test_equal_distances_take_the_smaller_codes_and_controls_may_repeat() -> None:
    panel = _panel([500], LETTERS)
    _set(panel, "G", 500, B=1)
    _set(panel, "H", 500, W=1)
    events = _events(("P1", "G", 500), ("P2", "H", 500))
    assert _controls(panel, events, "P1") == _controls(panel, events, "P2") == [(c, 500) for c in "ABCDE"]


def test_an_event_without_its_inputs_is_counted_by_its_first_reason() -> None:
    panel = _panel([500], LETTERS)
    cases: dict[str, dict[str, Any]] = {"A": {"atr_ok": False, "atrp": np.nan}, "B": {"ret60": np.nan}, "C": {"electronics": -1}, "D": {"support": -1}}
    for code, values in cases.items():
        _set(panel, code, 500, B=1, **values)
    ranked = wp1.add_ranks(panel)
    events = wp1.number_events(_events(*[("P1", c, 500) for c in "ABCD"]), ranked)
    status, _ = wp1.match(ranked, events, [m for m in wp1.matchings() if m.name in ("P1", "support:P1")])
    assert status.loc[status["matching"].eq("P1"), "status"].tolist() == ["atr", "matching_input", "matching_input", "matched"]
    assert status.loc[status["matching"].eq("support:P1"), "status"].tolist()[-1] == "condition_unknown"


def test_same_stock_controls_stay_121_to_500_sessions_away_and_inside_the_sample() -> None:
    days = [500 + k for k in (-501, -500, -130, -121, -120, 0, 121, 130, 499, 501)]
    panel = _panel(days, ["A", "B"])
    _set(panel, "A", 500, B=1)
    _set(panel, "A", 370, W=1)
    found = _controls(panel, _events(("P1", "A", 500)), "S7:P1")
    assert found == [("A", 379), ("A", 621), ("A", 630), ("A", 999), ("A", 0)]  # nearest first, the earlier on a tie
    # the panel holds sample days only, so a date past the last full window can never be picked
    assert _rows("9999", _stock(9))[0]["t"].max() <= PERIOD.stop


def test_quiet_condition_and_variant_matchings_add_their_own_rule() -> None:
    panel = _panel([500], LETTERS)
    _set(panel, "H", 500, B=1, support=1, A1=1)
    _set(panel, "A", 500, quiet=False)
    for code in "ABC":
        _set(panel, code, 500, support=1)
    _set(panel, "D", 500, A1=1)
    events = _events(("P1", "H", 500), ("A1", "H", 500))
    assert [c for c, _ in _controls(panel, events, "S8:P1")] == list("BCDEF")
    assert [c for c, _ in _controls(panel, events, "support:P1")] == list("ABC")
    assert [c for c, _ in _controls(panel, events, "A1")] == list("ABCEF")
    for i, code in enumerate(LETTERS):
        _set(panel, code, 500, ret5=float(i))
    assert [c for c, _ in _controls(panel, events, "S10:P1")] == []  # with ret5 only F and G are near H


# --- the report -----------------------------------------------------------------------------------------------------


def _unknown(panel: pd.DataFrame, events: pd.DataFrame) -> dict[str, Any]:
    ranked = wp1.add_ranks(panel)
    status, _ = wp1.match(ranked, wp1.number_events(events, ranked), [m for m in wp1.matchings() if m.name == "P1"])
    return wp1.unknown_rates(ranked, status)["P1"]


def test_shape_unknown_rate_uses_unknown_and_true_days_before_the_cooldown() -> None:
    panel = _panel(list(range(500, 520)), LETTERS)
    for day in range(500, 509):
        _set(panel, "A", day, B=1)
    _set(panel, "B", 510, B=-1)
    events = _events(("P1", "A", 500))
    out = _unknown(panel, events)
    assert (out["true_days"], out["unknown_days"], out["event_shape"]) == (9, 1, 0.1) and out["passes"]["event_shape"]
    assert out["control_shape"] == 1 / 160 and out["unknown_share_of_all_days"] == 1 / 160 and out["over_limit"] == []
    _set(panel, "B", 511, B=-1)
    assert _unknown(panel, events)["over_limit"] == ["event_shape"]


def test_repeated_true_days_do_not_dilute_the_input_gate() -> None:
    """Review case: 21 true days, one without its inputs (4.8%), but of the two events left by the cooldown one is excluded."""
    panel = _panel(list(range(500, 520)), LETTERS)
    for day in range(500, 520):
        _set(panel, "A", day, B=1)
    _set(panel, "B", 500, B=1, ret60=np.nan)
    out = _unknown(panel, _events(("P1", "A", 500), ("P1", "B", 500)))
    assert out["event_inputs"] == 0.5 and out["event_inputs_of_true_days"] == 1 / 21 and out["over_limit"] == ["event_inputs"]


def _only(events: pd.DataFrame, *comparisons: str) -> pd.DataFrame:
    kept = events.loc[events["comparison"].isin(comparisons)]
    return kept[list(wp1.EVENT_COLUMNS)] if len(kept) else wp1.empty_events()


@pytest.mark.parametrize("present", [("P2",), ("P1",), ()])
def test_a_comparison_without_events_still_reports_zeros_and_stays_closed(built: Built, present: tuple[str, ...], tmp_path: Path) -> None:
    ranked, events, _, _, tallies = built
    some = wp1.number_events(_only(events, *present), ranked)
    status, pairs = wp1.match(ranked, some)
    filled: dict[str, pd.DataFrame] = {"events": built[1], "status": built[2], "pairs": built[3]}
    for name, frame in (("events", some), ("status", status), ("pairs", pairs)):
        frame.to_parquet(tmp_path / f"{name}.parquet", index=False)
        assert list(pd.read_parquet(tmp_path / f"{name}.parquet").columns) == list(frame.columns)
        assert set(frame.columns) == set(filled[name].columns)
    counts = wp1.summarize(ranked, some, status, pairs, tallies, CAL)
    study.write_json(tmp_path / "summary.json", counts)
    assert set(counts["matchings"]) == {m.name for m in wp1.matchings()}
    for name in {"P1", "P2"} - set(present):
        empty = counts["matchings"][name]
        assert empty["events_after_cooldown"] == 0 == empty["event"]["count"] and empty["comparability"] == "not_comparable"
        assert counts["stop_before_wp2"][name] == {"unknown_over_10pct": False, "not_comparable": True, "below_minimum": True}
        assert counts["unknown"][name]["passes"]["event_inputs"] is False  # no denominator, so nothing passes
    for name in present:
        assert counts["matchings"][name]["waterfall"] == wp1.summarize(*built, CAL)["matchings"][name]["waterfall"]


def test_events_without_any_control_are_reported_as_unmatched() -> None:
    panel = _panel([500], ["A", "B", "C"])
    _set(panel, "A", 500, B=1)
    ranked = wp1.add_ranks(panel)
    events = wp1.number_events(_events(("P1", "A", 500)), ranked)
    status, pairs = wp1.match(ranked, events)
    counts = wp1.summarize(ranked, events, status, pairs, {}, CAL)
    assert len(pairs) == 0 and counts["matchings"]["P1"]["waterfall"]["unmatched"] == 1
    assert counts["matchings"]["P1"]["unmatched_share"] == 1 and counts["stop_before_wp2"]["P1"]["not_comparable"]


def test_a_stock_that_is_never_eligible_changes_nothing(stocks: dict[str, pd.DataFrame]) -> None:
    dead = _stock(77).assign(Quality=False)
    panel, events, tally = _rows("0001", dead)
    assert len(panel) == 0 == len(events) and tally["last_valid"] == -1 and list(events.columns) == list(wp1.EVENT_COLUMNS)
    few = {code: stocks[code] for code in CODES[:6]}
    pd.testing.assert_frame_equal(_build({**few, "0001": dead})[1], _build(few)[1])


def test_the_summary_reports_counts_and_no_outcome(built: Built, tmp_path: Path) -> None:
    ranked, events, status, pairs, tallies = built
    counts = wp1.summarize(ranked, events, status, pairs, tallies, CAL)
    assert counts["outcome_read"] is False and counts["universe"]["stocks_read"] == len(CODES)
    for name, matching in counts["matchings"].items():
        assert sum(matching["waterfall"].values()) == matching["events_after_cooldown"], name
        assert matching["event"]["count"] == matching["waterfall"]["matched"], name
    assert set(counts["matchings"]) == {m.name for m in wp1.matchings()} and len(counts["matchings"]) == 20
    assert set(counts["conditions"]) == {f"{c}:{p}" for c in (*wp1.SHARED_CONDITIONS, *wp1.CONDITIONS) for p in ("P1", "P2")}
    assert counts["stop_before_wp2"]["P1"]["below_minimum"] and set(counts["tops_shape_only"]) >= {"M:LM", "2B_top:2BS_top_main"}
    assert not {"kind", "decision", "outcome", "net", "ret20_after"} & {*events.columns, *pairs.columns, *status.columns}
    study.write_json(tmp_path / "summary.json", counts)
    text = (tmp_path / "summary.json").read_text(encoding="utf-8")
    assert "NaN" not in text and "Infinity" not in text and json.loads(text)["definition"] == wp1.DEFINITION_ID


def test_window_overlap_counts() -> None:
    events = _events(("P1", "A", 500), ("P1", "B", 500), ("P1", "C", 500), ("P2", "A", 500), ("P2", "B", 620), ("P2", "C", 621))
    assert wp1.overlaps(events) == {"same_day": 1, "windows_overlap": 2}


# --- WP2's first step on synthetic pairs --------------------------------------------------------------------------------


PERMIT = study.OutcomePermit("synthetic", "synthetic", ())


def _labels(stocks: dict[str, pd.DataFrame], events: pd.DataFrame, pairs: pd.DataFrame) -> pd.DataFrame:
    days = pd.concat([events[["code", "atr0"]].assign(t=events["t0"]), pairs[["code", "t", "atr0"]]]).drop_duplicates()
    parts = []
    for code, group in days.groupby("code"):
        masked, _ = prepared_valid(stocks[str(code)])
        o, h, lo, c = (masked[name].to_numpy(dtype=np.float64) for name in ("Open", "High", "Low", "Close"))
        parts.append(wp2.label_stock(PERMIT, str(code), mbt.Bars.from_arrays(o, h, lo, c), zip(group["t"], group["atr0"], strict=True), N - 1))
    return pd.concat(parts, ignore_index=True)


def test_labels_cover_every_pair_once_and_the_first_step_shows_only_unknown_rates(stocks: dict[str, pd.DataFrame], built: Built) -> None:
    _, events, status, pairs, _ = built
    broken = {code: frame.copy() for code, frame in stocks.items()}
    broken[CODES[0]].iloc[600:, broken[CODES[0]].columns.get_loc("Quality")] = False  # one stock stops trading
    labels = _labels(broken, events, pairs)
    assert not labels.duplicated(["code", "t"]).any()
    step = wp2.first_step(labels, events, pairs, status, [m.name for m in wp1.matchings()])
    text = json.dumps(step)
    assert not any(f'"{word}"' in text for word in ("up", "down", "undecided", "estimate"))
    cells = {f"{c}:{p}={v}" for c in (*wp1.SHARED_CONDITIONS, *wp1.CONDITIONS) for p in ("P1", "P2") for v in (0, 1)}
    assert set(step["gates"]) == {m.name for m in wp1.matchings()} | {"O20:P1", "O20:P2"} | cells
    parts = [step["gates"][f"resistance:P2={v}"]["event"] for v in (0, 1)]
    assert sum(p["rows"] for p in parts) == step["gates"]["resistance:P2"]["event"]["rows"]
    kept, mine = wp2.attach(labels, events, pairs, status, "P2")
    s = sc.Sample.build(kept, mine)
    item = sc.evaluate(s, sc.difference(sc.DECIDED), comparability="comparable", unknown_passes=True, rounds=20, score=sc.DECIDED)
    assert -1 <= item["estimate"] <= 1 and not item["determinable"]  # far below the minimum sample
    with pytest.raises(ValueError, match="do not cover"):
        wp2.attach(labels.iloc[:5], events, pairs, status, "P2")


def _step(**rates: float) -> dict[str, Any]:
    names = ("P1", "P2", "S7:P1", "S7:P2", "A1", "O20:P1", "support:P1=1", "support:P2=1")
    over = {name: rates.get(name.replace(":", "_").replace("=1", ""), 0.03) > 0.10 for name in names}
    conditions = {f"support:{p}": {"passes": True} for p in ("P1", "P2")}
    return {"gates": {n: {"passes": not bad, "stop": bad} for n, bad in over.items()}, "conditions": conditions, "stop": [n for n in ("P1", "P2") if over[n]]}


def test_one_main_comparison_over_the_limit_pauses_all_until_a_reviewed_record() -> None:
    names = ("P1", "P2", "S7:P1", "S7:P2", "A1", "O20:P1", "support:P1=1", "support:P2=1")
    assert all(wp2.may_compare(_step(), name) for name in names)
    step = _step(P1=0.12)  # 2B's event side 12% unknown, W 3% on both sides
    assert not any(wp2.may_compare(step, name) for name in names)
    assert not any(wp2.may_compare(step, name, "looked fine to me") for name in names)
    opened = {name for name in names if wp2.may_compare(step, name, LINK)}
    assert opened == {"P2", "S7:P2", "A1", "O20:P1", "support:P2=1"}  # nothing brings P1 back
    assert not wp2.may_compare(_step(A1=0.2), "A1") and wp2.may_compare(_step(A1=0.2), "P1")  # a secondary column closes itself only
    with pytest.raises(KeyError):
        wp2.may_compare(step, "P3")


def test_labels_stay_closed_without_a_permit() -> None:
    bars = mbt.Bars.from_arrays(*(np.full(N, v) for v in (10.0, 11.0, 9.0, 10.0)))
    with pytest.raises(PermissionError, match="exposure"):
        wp2.label_stock(None, "1101", bars, [(300, 1.0)], N - 1)  # type: ignore[arg-type]
    assert wp2.label_stock(PERMIT, "1101", bars, [(300, 1.0)], N - 1)["kind"].tolist() == [lei.UNDECIDED]


# --- run order: registration before WP1, exposure before WP2 --------------------------------------------------------------------


def _git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "-c", "core.hooksPath="]
    return subprocess.run(["git", *identity, *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


DRAFT = """---
stage: {stage}
owner_purpose_confirmed: "{link}"
fake_headline_approved: "https://github.com/TaiwanCCyoyo/stock-research/pull/219#issuecomment-1"
---
"""
LINK = "https://github.com/TaiwanCCyoyo/stock-research/pull/219#issuecomment-1"


def _write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, dict[int, str]]:
    """A small repository whose origin/main holds the registration and then the WP0 program."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _write(root, study.DRAFT, DRAFT.format(stage="agreed", link=LINK))
    _write(root, study.MISSION, "mission\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "registration")
    merges = {219: _git(root, "rev-parse", "HEAD")}
    _write(root, study.RUNNER, "runner\n")
    _write(root, "research_core/lei_bottom_v1.py", "rules\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "program")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    return root, merges


def test_wp1_starts_only_with_the_merged_and_agreed_registration(repo: tuple[Path, dict[int, str]]) -> None:
    root, merges = repo
    evidence = study.registration_evidence(root, fetch=False, merges=merges)
    assert evidence["registration_merges"] == {"#219": merges[219]} and evidence["confirmations"]["owner_purpose_confirmed"] == LINK
    _write(root, "tasks/note.md", "the branch's own file\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "wp1 notes")
    assert study.registration_evidence(root, fetch=False, merges=merges)["head"] != evidence["head"]
    _write(root, "research_core/lei_bottom_v1.py", "changed\n")
    with pytest.raises(SystemExit, match="uncommitted"):
        study.registration_evidence(root, fetch=False, merges=merges)
    _git(root, "commit", "-qam", "change a rule")
    with pytest.raises(SystemExit, match="changed reviewed code"):
        study.registration_evidence(root, fetch=False, merges=merges)


def test_wp1_refuses_a_checkout_without_the_registration_or_the_program(repo: tuple[Path, dict[int, str]]) -> None:
    root, merges = repo
    _git(root, "checkout", "-q", merges[219])
    with pytest.raises(SystemExit, match="does not contain the merged WP1 program"):
        study.registration_evidence(root, fetch=False, merges=merges)
    _git(root, "update-ref", "refs/remotes/origin/main", merges[219])
    with pytest.raises(SystemExit, match="WP0 pull request is not merged"):
        study.registration_evidence(root, fetch=False, merges=merges)
    with pytest.raises(SystemExit, match="merged registration #219"):
        study.registration_evidence(root, fetch=False, merges={219: "0" * 40})


@pytest.mark.parametrize(("stage", "link", "message"), [("discussing", LINK, "not agreed"), ("agreed", "待補", "no confirmation link")])
def test_wp1_refuses_a_draft_that_is_not_confirmed(tmp_path: Path, stage: str, link: str, message: str) -> None:
    _write(tmp_path, "direction-draft.md", DRAFT.format(stage=stage, link=link))
    with pytest.raises(SystemExit, match=message):
        study.draft_confirmations(tmp_path / "direction-draft.md")


def test_the_real_draft_is_confirmed() -> None:
    assert set(study.draft_confirmations(REPO / study.DRAFT)) == set(study.CONFIRMATIONS)


def _exposure(root: Path, digest: str, **changes: Any) -> None:
    event = {"id": study.EXPOSURE_ID, "kind": "exposure", "scope": "taiwan-price-strategy", "state": "viewed", "window": study.EXPOSURE_WINDOW,
             "source": study.MISSION, "note": f"neckline outcomes of #218 were seen; pairs {digest}", **changes}  # fmt: skip
    _write(root, study.REGISTRY, json.dumps({"events": [event]}))
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "exposure")


def test_outcomes_open_only_after_the_exposure_is_committed(repo: tuple[Path, dict[int, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _ = repo
    pairs = tmp_path / "pairs.parquet"
    pairs.write_bytes(b"pairs")
    digest = hashlib.sha256(b"pairs").hexdigest()
    monkeypatch.setattr(study.shared.mad, "held_generations", lambda: {"g1": [{"holder": study.HOLDER}]})
    monkeypatch.setattr(study.shared.mad, "current_generation", lambda generation: {"generation": generation})
    _write(root, study.REGISTRY, json.dumps({"events": []}))
    with pytest.raises(SystemExit, match="commit the exposure event first|no exposure event"):
        study.open_outcomes("g1", {pairs: digest}, root)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "registry")
    with pytest.raises(SystemExit, match="no exposure event"):
        study.open_outcomes("g1", {pairs: digest}, root)
    for changes, message in (
        ({"note": f"pairs {digest}"}, "#218"),
        ({"note": "#218 only"}, "SHA-256"),
        ({"window": {"start": "2012-01-02"}}, "unexpected fields"),
    ):
        _exposure(root, digest, **changes)
        with pytest.raises(SystemExit, match=message):
            study.open_outcomes("g1", {pairs: digest}, root)
    _exposure(root, digest)
    assert study.open_outcomes("g1", {pairs: digest}, root).files == (("pairs.parquet", digest),)
    with pytest.raises(SystemExit, match="does not re-create the hold"):
        study.open_outcomes("g2", {pairs: digest}, root)
    pairs.write_bytes(b"other pairs")
    with pytest.raises(SystemExit, match="is not WP1's"):
        study.open_outcomes("g1", {pairs: digest}, root)


# --- the runner, end to end on synthetic stocks -----------------------------------------------------------------------------------------


@pytest.fixture
def runner(stocks: dict[str, pd.DataFrame], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    spec = importlib.util.spec_from_file_location("lei_bottom_wp1_counts", REPO / study.RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    receipts: list[dict[str, Any]] = []

    def read(code: str, basis: str, generation: str) -> tuple[pd.DataFrame, dict[str, Any]]:
        return stocks[CODES[0] if code == module.BENCHMARK else code].assign(restatement_factor=1.0), {"basis": basis, "generation": generation}

    root = tmp_path / "scratch"

    class Run:
        def __init__(self, name: str) -> None:
            self.path = root / name
            self.path.mkdir(parents=True, exist_ok=True)

        def __enter__(self) -> Run:
            return self

        def __exit__(self, *_: object) -> None: ...

        def heartbeat(self, **_: object) -> None: ...

        def mark(self, *_: object, **__: object) -> None: ...

    monkeypatch.setattr(module, "CAL", CAL)
    monkeypatch.setattr(module, "CUTOFF", CAL[-1])
    monkeypatch.setattr(module, "WORKER_COUNTS", (1,))
    monkeypatch.setattr(module, "_read", read)
    monkeypatch.setattr(module, "read_industries", lambda: ({c: "半導體業" for c in CODES}, {"rows": len(CODES)}))
    monkeypatch.setattr(module.mo, "pr17_codes", lambda: CODES)
    monkeypatch.setattr(module, "assert_producer_idle", lambda: None)
    monkeypatch.setattr(module.study, "registration_evidence", lambda: {"stage": "agreed"})
    monkeypatch.setattr(module.shared_run, "pin_generation", lambda *_: None)
    monkeypatch.setattr(module.shared_run, "code_identity", lambda: {"dirty": False, "commit": "abc"})
    monkeypatch.setattr(module, "_receipt", lambda s, mode, parameters, results, shared: receipts.append({"mode": mode, "results": results}))
    monkeypatch.setattr(module, "create_run", lambda task, name, **_: Run(name.split("-")[1]))
    monkeypatch.setattr(module, "open_run", lambda task, name: Run(name))
    monkeypatch.setattr(module, "receipts", receipts, raising=False)
    return module


def test_the_runner_probes_counts_and_resumes_to_the_same_files(runner: Any, built: Built, tmp_path: Path) -> None:
    probe = runner.run_probe(Namespace(generation="g1", out=tmp_path / "probe"))
    assert probe["recommended_workers"] == 1 and probe["quality_true_bad_ohlc"] == 0
    full = runner.run_full(Namespace(generation="g1", out=tmp_path / "full", workers=1, resume_run=None))
    assert full["events_after_cooldown"] == {p: int((built[1]["comparison"] == p).sum()) for p in ("P1", "P2")}
    assert set(runner.receipts[-1]["results"]) == {"summary", "industries", "events", "status", "pairs"}
    pd.testing.assert_frame_equal(pd.read_parquet(tmp_path / "full" / "pairs.parquet"), built[3], check_dtype=False)
    calls: list[str] = []
    again = runner.stock_job

    def counted(job: Any) -> Any:
        calls.append(job.code)
        return again(job)

    runner.stock_job = counted
    saved = tmp_path / "scratch" / "full" / "stocks"
    (saved / f"{CODES[3]}.parquet").unlink()
    (saved / f"{CODES[5]}.events.parquet").unlink()  # either file missing means the stock is not done
    runner.run_full(Namespace(generation="g1", out=tmp_path / "again", workers=1, resume_run="full"))
    assert calls == [CODES[3], CODES[5]]
    for name in ("events", "status", "pairs"):
        assert (tmp_path / "again" / f"{name}.parquet").read_bytes() == (tmp_path / "full" / f"{name}.parquet").read_bytes()
    with pytest.raises(SystemExit, match="new or empty"):
        runner.run_full(Namespace(generation="g1", out=tmp_path / "again", workers=1, resume_run="full"))


def test_a_pool_returns_the_serial_results_in_order() -> None:
    jobs = list(range(7))
    assert study.run_jobs(abs, jobs, 2) == study.run_jobs(abs, jobs, 1) == jobs
