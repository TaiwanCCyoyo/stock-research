"""The LP study's labels, descriptions, words and comparison runner on invented prices and outcomes; no market data."""

from __future__ import annotations

import importlib.util
import json
import math
import pickle
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import lei_bottom_v1 as lei
from research_core import lp_support_calibration_v1 as calibrate
from research_core import lp_support_counts_v1 as counts
from research_core import lp_support_labels_v1 as labels
from research_core import lp_support_model_v1 as model
from research_core import lp_support_report_v1 as report
from research_core import momentum_only_v1 as mo
from research_core import scratch_runs
from research_core import study_steps_v1 as steps
from research_core import technical_daily_v1 as tech
from research_core.lei_bottom_v1 import DOWN, UNDECIDED, UNKNOWN, UP
from research_core.lp_support_study_v1 import STUDY
from research_core.ma_bull_terrain_counts_v1 import prepared_valid

REPO = Path(__file__).resolve().parents[2]
FIRST = calibrate.FIRST_SESSION
GENERATION = "2026-12-24-20261225T123048Z"  # the shape `maintained_adjusted_daily` gives every generation
RUN = "lp-20990101-2"
ABOUT = steps.about(STUDY, run_id=RUN, generation=GENERATION)
KEY = ("comparison", "code", "t0")


def _permit(planned: pd.DataFrame, comparisons: tuple[str, ...] = STUDY.comparisons) -> steps.OutcomePermit:
    return steps.OutcomePermit(STUDY, ABOUT, comparisons, planned, KEY, REPO)


def _planned(sample: pd.DataFrame, comparisons: tuple[str, ...] = STUDY.comparisons) -> pd.DataFrame:
    return pd.concat([sample[["code", "t0"]].assign(comparison=r, side="all", weight=1.0) for r in comparisons], ignore_index=True)


# --- labels of one stock -------------------------------------------------------------------------------------------------

DAYS = pd.bdate_range("2012-01-02", periods=400)


def _prices(close: np.ndarray, index: pd.DatetimeIndex = DAYS) -> pd.DataFrame:
    frame = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "RawClose": close}, index=index)
    return frame.assign(VolumeLots=1000.0, Quality=True, quality_reason="", volume_status="positive")


def _atr(frame: pd.DataFrame) -> np.ndarray:
    return tech.compute_technical("1101", prepared_valid(frame)[0])[0]["ATR14"].to_numpy(dtype=np.float64)


def _label(frame: pd.DataFrame, t0: int = 100, atr0: float | None = None) -> pd.Series:
    table = labels.label_stock(_permit(pd.DataFrame()), "1101", frame, [(t0, float(_atr(frame)[t0]) if atr0 is None else atr0)])
    assert len(table) == 1
    return table.iloc[0]


def test_each_outcome_by_hand_and_only_the_unknown_have_a_reason() -> None:
    flat = np.full(400, 100.0)  # ATR14 is 2, so the lines are 108 and 92
    up, down = flat.copy(), flat.copy()
    up[105:], down[107:] = 108.0, 92.0
    assert _label(_prices(up))[["kind", "day", "kind_skip"]].tolist() == [UP, 5, UP]
    assert _label(_prices(down))[["kind", "day"]].tolist() == [DOWN, 7]
    found = _label(_prices(flat))
    assert found["kind"] == UNDECIDED and found["day"] == -1 and found["unknown_reason"] is None
    late = flat.copy()
    late[100 + lei.HORIZON + 1 :] = 120.0  # the first close after the window
    assert _label(_prices(late))["kind"] == UNDECIDED


def test_a_missing_day_before_the_line_is_unknown_and_r3_steps_over_it() -> None:
    up = np.full(400, 100.0)
    up[110:] = 108.0
    frame = _prices(up)
    frame.iloc[105, frame.columns.get_loc("Quality")] = False
    found = _label(frame)
    assert found[["kind", "day", "unknown_reason", "kind_skip"]].tolist() == [UNKNOWN, 5, "missing", UP]
    after = _prices(up)
    after.iloc[111, after.columns.get_loc("Quality")] = False
    assert _label(after)["kind"] == UP
    halted = frame.copy()
    halted.iloc[105, halted.columns.get_loc("volume_status")] = "zero"
    assert _label(halted)["unknown_reason"] == "suspended"
    ended = frame.copy()
    ended.iloc[105:, ended.columns.get_loc("Quality")] = False
    assert _label(ended)[["kind", "unknown_reason", "kind_skip"]].tolist() == [UNKNOWN, "ended", UNDECIDED]


def test_labels_need_a_permit_and_the_prices_of_the_counts() -> None:
    frame = _prices(np.full(400, 100.0))
    with pytest.raises(PermissionError, match="open_outcomes"):
        labels.label_stock(None, "1101", frame, [])  # type: ignore[arg-type]
    with pytest.raises(steps.RedoStep, match="count again"):
        _label(frame, atr0=float(np.nextafter(_atr(frame)[100], 3)))
    frame.iloc[100, frame.columns.get_loc("Quality")] = False
    with pytest.raises(steps.RedoStep, match="count again"):
        _label(frame, atr0=2.0)


# --- from labels to the sample --------------------------------------------------------------------------------------------


def _sample(seed: int = 3, stocks: int = 500, **world: Any) -> pd.DataFrame:
    """An invented history in the columns that labels and counts give together."""
    events = calibrate.history(seed, stocks=stocks, **{"shock": 0.3, **world})
    lost = events["kind"].eq(UNKNOWN)
    code = events["code"].astype(int)
    return events.drop(columns="lasting").assign(
        unknown_reason=["missing" if one else None for one in lost], day=1, kind_skip=events["kind"].where(~lost, UP),
        electronics=code % 2, market_up=np.where(events["year"].ge(2025), -1, (events["month"] % 3 > 0).astype(int)),
    )  # fmt: skip


@pytest.fixture(scope="module")
def sample() -> pd.DataFrame:
    return _sample()


def _split(sample: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    outcome = [c for c in labels.LABEL_COLUMNS if c not in ("code", "t0")]
    return sample.drop(columns=outcome), sample.loc[:, list(labels.LABEL_COLUMNS)]


def test_every_planned_event_gets_its_label_once_for_each_ruler(sample: pd.DataFrame) -> None:
    events, table = _split(sample)
    permit = _permit(_planned(sample))
    rows = labels.planned_labels(permit, table)
    assert len(rows) == 2 * len(sample) and not rows.duplicated(list(KEY)).any()
    assert {r["unknown"] for r in steps.unknown_rates(permit, rows)} == {int(np.count_nonzero(sample["kind"] == UNKNOWN))}
    joined = labels.labelled_events(permit, events, rows)
    order = ["code", "t0"]
    pd.testing.assert_frame_equal(joined[sample.columns], sample.sort_values(order).reset_index(drop=True), check_dtype=False)
    alone = _permit(_planned(sample, ("volume",)), ("volume",))
    assert len(labels.labelled_events(alone, events, labels.planned_labels(alone, table))) == len(sample)


def test_a_missing_an_extra_or_an_unexplained_label_stops(sample: pd.DataFrame) -> None:
    events, table = _split(sample)
    permit = _permit(_planned(sample))
    for wrong in (table.iloc[1:], pd.concat([table, table.head(1).assign(t0=1)])):
        with pytest.raises(steps.RedoStep, match="exactly the planned events"):
            labels.planned_labels(permit, wrong)
    rows = labels.planned_labels(permit, table)
    with pytest.raises(steps.RedoStep, match="not about the same events"):
        labels.labelled_events(permit, events, rows.iloc[1:])
    with pytest.raises(steps.RedoStep, match="event table"):
        labels.labelled_events(permit, events.iloc[1:], rows)
    with pytest.raises(steps.RedoStep, match="without a reason"):
        labels.labelled_events(permit, events, rows.assign(unknown_reason=None))


def test_the_unknown_report_never_says_how_the_known_events_ended(sample: pd.DataFrame) -> None:
    permit = _permit(_planned(sample))
    found = labels.unknown_report(permit, sample)
    swapped = sample.assign(kind=sample["kind"].replace({UP: DOWN, DOWN: UP, UNDECIDED: UP}))
    assert labels.unknown_report(permit, swapped) == found and found["stop"] == []
    assert len(found["groups"]) == 6 and all(set(g) == {"events", "unknown", "share", "passes"} for g in found["groups"].values())
    late = sample["year"].ge(2014) & sample["price_on"].eq(1) & (np.arange(len(sample)) % 8 == 0)
    spoiled = sample.assign(kind=sample["kind"].mask(late, UNKNOWN), unknown_reason=sample["unknown_reason"].mask(late, "ended"))
    assert "on:price" in labels.unknown_report(permit, spoiled)["stop"]


# --- the descriptions and sensitivities -------------------------------------------------------------------------------------

QUICK = {"rounds": 200, "refits": 2}


@pytest.fixture(scope="module")
def judged(sample: pd.DataFrame) -> tuple[dict[str, Any], dict[str, Any]]:
    result = model.compare(sample, FIRST, rounds=200)
    return result, report.describe(sample, FIRST, result, **QUICK)


def _numbers(sample: pd.DataFrame, result: dict[str, Any], ruler: str) -> tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    rows = sample["year"].ge(model.FIRST_SCORED).to_numpy()
    lists = result["lists"].loc[rows]
    return sample.loc[rows], lists[f"pick_{ruler}"].to_numpy(dtype=bool), lists["p_base"].to_numpy(dtype=np.float64)


def _direction(now: pd.DataFrame) -> np.ndarray:
    kind = now["kind"].to_numpy()
    return np.where(kind == UP, 1.0, np.where(kind == DOWN, 0.0, np.nan))


def test_the_descriptions_use_the_main_comparisons_own_list_and_draws(sample: pd.DataFrame, judged: Any) -> None:
    result, found = judged
    for r in model.RULERS:
        now, pick, base = _numbers(sample, result, r)
        y = _direction(now)
        main, raw = result["main"][r], found["raw"][r]
        assert raw["estimate"] == pytest.approx(result["raw"][r]) and raw["picked"] == int((pick & np.isfinite(y)).sum())
        plain = {k: i for k, i in found["sensitivities"][r].items()}
        assert plain["R6"]["estimate"] == pytest.approx(main.estimate) and plain["R6"]["low"] != pytest.approx(main.low)
        # nothing changes when the change does nothing: the same draws give the same range
        draws = model.gap_draws(now, {"a": pick}, {"a": y - base}, 200, model.SEED)["a"]
        assert model.ranged(main.estimate, draws).low == pytest.approx(main.low)


def test_no_item_beside_the_verdicts_has_a_p_or_a_verdict(judged: Any) -> None:
    def keys(value: Any) -> set[str]:
        if isinstance(value, dict):
            return set(map(str, value)) | set().union(*(keys(v) for v in value.values()), set())
        return set().union(*(keys(v) for v in value), set()) if isinstance(value, list) else set()

    assert not {"p", "verdict", "rejected"} & keys(judged[1])
    assert set(judged[1]["sensitivities"]["price"]) == {
        "R1", "R2", "R3", "R4 picked unknown down, others up", "R4 picked unknown up, others down", "R5 ridge 0.1", "R5 ridge 10", "R6", "R7",
    }  # fmt: skip


def test_the_sensitivities_by_their_literal_definition(sample: pd.DataFrame, judged: Any) -> None:
    result, found = judged
    now, pick, base = _numbers(sample, result, "price")
    kind, month, own = now["kind"].to_numpy(), now["month"].to_numpy(), found["sensitivities"]["price"]
    y = np.where(kind == UP, 1.0, np.where(kind == DOWN, 0.0, np.nan))
    lost = kind == UNKNOWN
    worst, best = y.copy(), y.copy()
    worst[lost & pick], worst[lost & ~pick], best[lost & pick], best[lost & ~pick] = 0, 1, 1, 0
    assert own["R4 picked unknown down, others up"]["estimate"] == pytest.approx(model.gap(month, pick, worst - base))
    assert own["R4 picked unknown up, others down"]["estimate"] == pytest.approx(model.gap(month, pick, best - base))
    assert own["R4 picked unknown down, others up"]["estimate"] < result["main"]["price"].estimate < own["R4 picked unknown up, others down"]["estimate"]
    seen = np.where(lost, 1.0, y)  # the invented R3 outcome of every unknown event is up
    assert own["R3"]["estimate"] == pytest.approx(model.gap(month, pick, seen - base))
    again, _ = model.walk_forward(sample, FIRST, undecided_as_down=True)
    again = again.loc[now.index]
    assert own["R1"]["estimate"] == pytest.approx(model.gap(month, again["pick_price"], np.where(lost, np.nan, kind == UP) - again["p_base"].to_numpy()))
    weak, _ = model.walk_forward(sample, FIRST, ridge=10.0)
    weak = weak.loc[now.index]
    assert own["R5 ridge 10"]["estimate"] == pytest.approx(model.gap(month, weak["pick_price"], y - weak["p_base"].to_numpy()))


def test_small_months_leave_only_r7() -> None:
    few = _sample(stocks=60)
    result = model.compare(few, FIRST, rounds=50)
    result["main"] = {r: model.Reading("uncertain", ("range includes no difference",), 0.01, -0.02, 0.04, 0.5, 0.01, 0.01) for r in model.RULERS}
    found = report.describe(few, FIRST, result, rounds=50, refits=1)["sensitivities"]["price"]["R7"]
    now, pick, base = _numbers(few, result, "price")
    y = _direction(now)
    month = now["month"].to_numpy()
    size = np.array([np.isfinite(y[month == one]).sum() for one in np.unique(month)])
    large = np.isin(month, np.unique(month)[size >= 10])
    assert 0 < found["months_left_out"] == int((size < 10).sum())
    assert found["estimate"] == pytest.approx(model.gap(month[large], pick[large], (y - base)[large]))


def test_a_group_is_compared_inside_itself_and_a_small_one_only_counted(sample: pd.DataFrame, judged: Any) -> None:
    result, found = judged
    now, pick, base = _numbers(sample, result, "volume")
    y = _direction(now) - base
    inside = now["electronics"].eq(1).to_numpy()
    own = found["groups"]["electronics"]["electronics"]["volume"]
    assert own["gap"]["estimate"] == pytest.approx(model.gap(now["month"].to_numpy()[inside], pick[inside], y[inside]))
    assert found["groups"]["electronics"]["unclassified"]["volume"] == {"events": 0, "picked_events": 0, "picked_and_decided": 0, "gap": None}
    small = found["groups"]["market_up"]["unknown"]["volume"]
    assert small["picked_and_decided"] < report.MIN_GROUP_PICKED and small["gap"] is None and small["events"] > 0


def test_a_group_seen_in_two_years_only_has_no_range(sample: pd.DataFrame) -> None:
    """A round that draws neither year cannot estimate it, and too many such rounds leave no range rather than a narrow one."""
    crowd = _sample(stocks=1_900)
    result = model.compare(crowd, FIRST, rounds=100)
    own = report.describe(crowd, FIRST, result, rounds=100, refits=1)["groups"]["market_up"]["unknown"]["price"]
    assert own["picked_and_decided"] >= report.MIN_GROUP_PICKED
    assert math.isfinite(own["gap"]["estimate"]) and math.isnan(own["gap"]["low"]) and own["gap"]["rounds"] < 95


def test_the_four_outcomes_and_the_coverage_add_up(sample: pd.DataFrame, judged: Any) -> None:
    result, found = judged
    now, pick, _ = _numbers(sample, result, "price")
    four = found["four_outcomes"]["price"]
    for side in ("picked", "same_months", "all"):
        assert sum(four[k][side] for k in report.KINDS) == pytest.approx(1)
    months = now["month"].to_numpy()
    up = now["kind"].eq(UP).to_numpy()
    assert four["up"]["same_months"] == pytest.approx(np.mean([up[months == one].mean() for one in months[pick]]))
    covered = report.coverage(now.loc[now["month"].ne(201403)], {"price": pick[now["month"].ne(201403).to_numpy()]})
    assert [m["month"] for m in covered["months"]][:4] == [201401, 201402, 201403, 201404] and covered["months"][-1]["month"] == int(months.max())
    assert covered["months"][2]["events"] == 0 and math.isnan(covered["months"][2]["price"]["share"])
    assert sum(y["events"] for y in found["coverage"]["years"]) == sum(m["events"] for m in found["coverage"]["months"]) == len(now)


def test_the_cells_belong_to_the_fit_that_made_the_list(sample: pd.DataFrame, judged: Any) -> None:
    result, found = judged
    years = found["cells"]["volume"]
    assert [y["year"] for y in years] == list(range(2014, 2027)) and [len(years[0][q]["coefficient"]) for q in ("up", "down", "on")] == [5, 5, 2]
    assert sum(years[3]["on"]["training_events"]) == result["fits"][3].train_decided
    moved = result["lists"].assign(score_volume=result["lists"]["score_volume"] + 1e-6)
    with pytest.raises(AssertionError, match="not the one that made the list"):
        report.cell_effects(sample, FIRST, "volume", moved)


def test_ten_parts_and_brier_are_over_the_decided_events(sample: pd.DataFrame, judged: Any) -> None:
    result, found = judged
    now, _, base = _numbers(sample, result, "price")
    y = _direction(now)
    own, known = found["calibration"], np.isfinite(y)
    assert len(own["tenths"]) == 10 and sum(t["events"] for t in own["tenths"]) == own["decided_events"] == known.sum()
    assert own["brier"]["base"] == pytest.approx(np.mean((base - y)[known] ** 2)) and set(own["brier"]) == {"base", *model.RULERS}


def test_a_difference_from_the_main_comparison_is_named() -> None:
    main = {"estimate": 0.035, "low": 0.005, "high": 0.065, "early": 0.03, "late": 0.04}
    assert report.marks(main) == dict.fromkeys(
        ("above_zero", "at_least_3_points", "range_above_zero", "range_reaches_3_points", "both_halves_1.5_points"), True
    )
    beside = report._beside({**main, "estimate": 0.02, "low": -0.001}, main)  # noqa: SLF001
    assert beside["differs_from_main_in"] == ["at_least_3_points", "range_above_zero"]
    assert "both_halves_1.5_points" not in report.marks({"estimate": 0.1, "low": math.nan, "high": 0.2})


def test_both_rulers_together_only_when_each_helps(judged: Any) -> None:
    assert judged[1]["both_rulers"]["done"] is False
    strong = _sample(11, 1_900, effect=0.5)
    result = model.compare(strong, FIRST, rounds=200)
    summary = report.summarize(strong, FIRST, result, **QUICK)
    found = summary["secondary"]["both_rulers"]
    assert found["done"] and set(found["more_than_alone"]) == set(model.RULERS)
    for r, more in found["more_than_alone"].items():
        assert more["estimate"] == pytest.approx(found["gap"]["estimate"] - result["main"][r].estimate) and more["low"] < more["estimate"] < more["high"]
    assert summary["headline"]["which"] == "full" and all(line.startswith("成立：") for line in summary["headline"]["text"])
    assert summary["up_or_not_up"]["price"]["verdict"] == "helpful"


def test_a_stopped_comparison_publishes_shares_and_reasons_only(sample: pd.DataFrame) -> None:
    result = model.compare(sample.assign(kind=UNKNOWN), FIRST)
    assert set(report.summarize(sample, FIRST, result)) == {"definition", "stopped", "unknown"}
    with pytest.raises(ValueError, match="unknown shares only"):
        report.describe(sample, FIRST, result)


def test_a_ruler_that_picks_too_few_shows_what_it_picked_and_no_gap(sample: pd.DataFrame) -> None:
    flat = _sample(stocks=1_900).assign(price_up=4, price_down=4, price_on=0)
    result = model.compare(flat, FIRST, rounds=50)
    found = report.summarize(flat, FIRST, result, rounds=50, refits=1)
    assert found["main"]["price"]["verdict"] == "undeterminable" and found["main"]["price"]["picked_share"] == 0
    own = found["secondary"]
    assert set(own["sensitivities"]) == set(own["raw"]) == set(own["four_outcomes"]) == {"volume"} and set(own["cells"]) == set(model.RULERS)
    assert own["coverage"]["years"][0]["price"]["picked"] == 0
    shut = report.summarize(flat, FIRST, model.compare(flat, FIRST, {"price": ("over the limit",)}, rounds=50), rounds=50, refits=1)
    assert set(shut["secondary"]["cells"]) == {"volume"} and shut["main"]["price"]["why"] == ("over the limit",)
    assert "判定不了（over the limit）" in "".join(shut["headline"]["text"])


# --- the words ------------------------------------------------------------------------------------------------------------------


def _result(price: model.Reading, volume: model.Reading, raw: tuple[float, float] = (0.03, 0.02), second: tuple[str, str] = ("helpful", "helpful")) -> Any:
    main = {"price": price, "volume": volume}
    other = {r: model.Reading(v, (), 0.012, -0.01, 0.034) for r, v in zip(model.RULERS, second, strict=True)}
    gaps = dict(zip(model.RULERS, raw, strict=True))
    return {"main": main, "raw": gaps, "up_or_not": other, **model.headline(main, gaps, other)}


HELPFUL = model.Reading("helpful", (), 0.041, 0.012, 0.07, 0.001, 0.03, 0.05)
EXCLUDED = model.Reading("excluded", (), -0.004, -0.03, 0.021)
UNCERTAIN = model.Reading("uncertain", ("range includes no difference", "halves disagree"), 0.012, -0.02, 0.044)
SHUT = model.Reading("undeterminable", ("picked and decided: 3 < 1500",))


@pytest.mark.parametrize(
    ("result", "starts", "says"),
    [
        (_result(HELPFUL, EXCLUDED), "成立：", "實際挑了 31%"),
        (_result(HELPFUL, EXCLUDED, second=("uncertain", "excluded")), "成立（只有方向）：", "未確認優勢（+1.2 個百分點，範圍 -1.0 到 +3.4）"),
        (_result(HELPFUL, UNCERTAIN, raw=(-0.001, 0.0)), "成立（只有增量）：", "差 -0.1 個百分點"),
        (_result(EXCLUDED, EXCLUDED), "不成立：", "大量帶 -0.4 個百分點，範圍 -3.0 到 +2.1"),
        (_result(EXCLUDED, UNCERTAIN), "分不出來：", "大量帶不能確定。"),
        (_result(SHUT, EXCLUDED), "分不出來：", "型態自己的價位不能確定。"),
    ],
)
def test_the_five_headlines_are_the_drafts_with_numbers(result: Any, starts: str, says: str) -> None:
    text = report.headline_text(result, {"price": 0.312, "volume": 0.3})
    assert text[0].startswith(starts) and says in text[0]
    if result["headline"] != "not_supported":
        assert any("大量帶：" in line for line in text[1:])  # the other ruler's own answer comes right after
    if starts.startswith("成立"):
        assert report.HISTORY in text[0] and "會賺錢" not in text[0]


def test_every_open_reason_of_the_model_has_words() -> None:
    reasons = [
        *model.verdict(0.01, model.Draws(-0.1, 0.1, 1.0, 10, 10), False, 0.0, 0.0).why,
        *model.verdict(math.nan, model.Draws(0, 0, 1, 0, 10), False, 0, 0).why,
    ]
    assert set(reasons) == set(report.WHY)


# --- the runner, on invented prices and a throwaway repository -----------------------------------------------------------------

CAL = mo.pr17_calendar()
CODES = [str(1101 + i) for i in range(45)]


def _walk(seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    frame = _prices(50 * np.exp(np.cumsum(rng.normal(0, 0.016, len(CAL)))), CAL)
    lost = rng.random(len(CAL)) < 0.0002
    return frame.assign(Quality=~lost)


STOCKS = {code: _walk(i) for i, code in enumerate(CODES)}


@pytest.fixture(scope="module")
def counted() -> pd.DataFrame:
    """Events every 25 sessions of 45 invented stocks, with cells that know a part of the outcome, so that both rulers help."""
    rng, rows = np.random.default_rng(5), []
    for code, frame in STOCKS.items():
        atr, close, valid = _atr(frame), frame["Close"].to_numpy(), frame["Quality"].to_numpy()
        for t0 in range(260 + int(code) % 25, len(CAL) - lei.HORIZON, 25):
            if valid[t0] and np.isfinite(atr[t0]):
                up = lei.race(close, valid, t0, float(atr[t0]), len(CAL) - 1).kind == UP
                rows.append({"code": code, "t0": t0, "atr0": float(atr[t0]), "up": up})
    table = pd.DataFrame(rows)
    day = pd.Series(CAL[table["t0"]])
    on = {f"{r}_on": np.where(rng.random(len(table)) < 0.8, table["up"], ~table["up"]).astype(int) for r in model.RULERS}
    cells = {c: rng.integers(0, 5, len(table)) for r in model.RULERS for c in model.RULERS[r][:2]}
    base = {c: rng.standard_normal(len(table)) for c in model.BASELINE}
    known = {f"{r}_unknown": "" for r in model.RULERS}
    full = table.assign(
        year=day.dt.year, month=day.dt.year * 100 + day.dt.month, low_day=table["t0"] - 3, **on, **cells, **base, **known, electronics=1, market_up=1
    )
    return full.loc[:, list(counts.EVENT_COLUMNS)].astype(counts.event_table([]).dtypes.to_dict())


def _git(root: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
    return subprocess.run(["git", *who, *args], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def _commit(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "x")


# the same study with fewer reviewed files, since every one of them costs three Git calls each time outcomes are opened
SMALL = replace(STUDY, counting=STUDY.counting[-1:], labelling=STUDY.labelling[:1], programs=STUDY.programs[-1:])


class Bench:
    """The runner with its repository, its finished counts and the folders it writes."""

    def __init__(self, module: Any, root: Path, folder: Path) -> None:
        self.module, self.root, self.folder = module, root, folder
        self.counts, self.labels, self.out = (folder / name for name in ("counts", "labels", "result"))

    def expose(self) -> None:
        registry = json.loads((self.root / steps.REGISTRY).read_text(encoding="utf-8"))
        registry["events"].append(self.module.run_exposure(self.counts))
        _commit(self.root, {steps.REGISTRY: json.dumps(registry)})


@pytest.fixture
def bench(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, counted: pd.DataFrame) -> Bench:
    path = REPO / "tasks" / STUDY.task / "compare.py"
    spec = importlib.util.spec_from_file_location("lp_support_compare_runner", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)

    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "task")
    reviewed = (SMALL.registration, *SMALL.counting, *SMALL.labelling, *SMALL.programs)
    empty = {"schema_version": "research-registry.v1", "history_complete": False, "events": []}
    _commit(root, {**{name: name for name in reviewed}, steps.REGISTRY: json.dumps(empty)})
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")

    monkeypatch.setattr(module, "STUDY", SMALL)
    monkeypatch.setattr(module, "REPO_ROOT", root)
    monkeypatch.setattr(module, "SCRIPT", root / "tasks" / STUDY.task / "compare.py")
    for name in ("merged_commits", "open_outcomes"):  # there is no remote to fetch from
        monkeypatch.setattr(module.steps, name, partial(getattr(steps, name), fetch=False))
    monkeypatch.setattr(module, "_read", lambda code, generation: (STOCKS[code], {"family": "invented", "generation": generation, "asof": "2026-12-24"}))
    monkeypatch.setattr(module, "current_generation", lambda *, generation: {"generation": generation})
    monkeypatch.setattr(module, "assert_producer_idle", lambda: None)
    monkeypatch.setattr(module, "representative_codes", lambda codes: list(codes)[:3])
    monkeypatch.setattr(module, "WORKER_COUNTS", (1,))
    monkeypatch.setattr(module.model, "compare", partial(model.compare, rounds=100))
    monkeypatch.setattr(module.report, "describe", partial(report.describe, rounds=100, refits=1))
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    for name in ("create_run", "open_run"):
        original = getattr(module, name)
        monkeypatch.setattr(module, name, lambda *a, _f=original, **k: _f(*a, root=scratch, **k))

    made = Bench(module, root, tmp_path)
    steps.start_step(made.counts, steps.COUNTS, ABOUT, commit=_git(root, "rev-parse", "HEAD"))
    steps.finish_step(made.counts, {"events": (counted, ("code", "t0")), steps.PLANNED: (_planned(counted), KEY)})
    return made


def test_the_whole_order_ends_in_one_result_with_one_hash(bench: Bench) -> None:
    run = bench.module
    checked = run.run_check(bench.counts)
    assert checked["counts"]["generation"] == GENERATION and checked["exposure_event"]["in_registry"] is False
    for early in (run.run_probe, partial(run.run_label, out=bench.labels, workers=1)):
        with pytest.raises(steps.StudyStop, match="commit it before any outcome"):
            early(bench.counts)
    assert not bench.labels.exists()
    bench.expose()
    assert run.run_check(bench.counts)["exposure_event"]["in_registry"] is True
    probe = run.run_probe(bench.counts)
    assert probe["stocks"] == 3 and set(probe) == {"note", "stocks", "equal_with_every_worker_count", "labels", "comparison_seconds"}

    shown = run.run_label(bench.counts, bench.labels, 1)
    assert set(shown) == {"groups", "reasons", "stop", "out"} and shown["stop"] == []
    text = (bench.labels / "unknown.json").read_text(encoding="utf-8")
    assert not any(word in text for word in ('"up"', '"down"', '"undecided"', '"kind"', "sha256")) and json.loads(text)["generation"] == GENERATION
    with pytest.raises(steps.RedoStep, match="new folder"):
        run.run_label(bench.counts, bench.labels, 1)  # a finished step is never written over

    done = run.run_compare(bench.counts, bench.labels, bench.out)
    summary = json.loads((bench.out / "summary.json").read_text(encoding="utf-8"))
    assert done["stopped"] == [] and summary["headline"]["which"] == "full" and summary["generation"] == GENERATION and summary["run_id"] == RUN
    receipt = json.loads((bench.out / "run_receipt.json").read_text(encoding="utf-8"))
    assert list(receipt["results"]) == ["summary"] and receipt["shared_data"][0]["generation"] == GENERATION
    with pytest.raises(steps.RedoStep, match="not empty"):
        run.run_compare(bench.counts, bench.labels, bench.out)


def test_the_labels_are_those_of_the_same_prices_read_directly(bench: Bench, counted: pd.DataFrame) -> None:
    bench.expose()
    bench.module.run_label(bench.counts, bench.labels, 1)
    saved = steps.read_steps(STUDY, {steps.LABELS: bench.labels})[steps.LABELS].table(steps.LABELS)
    assert len(saved) == 2 * len(counted) and saved["unknown_reason"].notna().sum() > 0
    some = saved.sample(40, random_state=1)
    for code, t0, kind in zip(some["code"], some["t0"], some["kind"], strict=True):
        frame, atr0 = STOCKS[code], float(counted.loc[counted["code"].eq(code) & counted["t0"].eq(t0), "atr0"].iloc[0])
        assert kind == lei.race(frame["Close"].to_numpy(), frame["Quality"].to_numpy(), t0, atr0, len(CAL) - 1).kind


def test_an_interrupted_labelling_goes_on_with_the_same_command(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    run = bench.module
    done: list[str] = []
    bench.expose()
    job = run.stock_job

    def breaks(one: Any) -> pd.DataFrame:
        if len(done) == 7:
            raise RuntimeError("power cut")
        done.append(one.code)
        return job(one)

    monkeypatch.setattr(run, "stock_job", breaks)
    with pytest.raises(RuntimeError, match="power cut"):
        run.run_label(bench.counts, bench.labels, 1)
    with pytest.raises(steps.RedoStep, match="not a finished step"):
        run.run_compare(bench.counts, bench.labels, bench.out)  # half a labelling compares nothing
    monkeypatch.setattr(run, "stock_job", job)
    run.run_label(bench.counts, bench.labels, 1)
    record = json.loads((bench.labels / "unknown.json").read_text(encoding="utf-8"))
    assert (record["stocks"], record["stocks_this_time"]) == (len(CODES), len(CODES) - 7)
    kept = list((bench.folder / "scratch" / STUDY.task).iterdir())
    assert [p.name for p in kept] == [run.scratch_name(RUN, GENERATION, _git(bench.root, "rev-parse", "HEAD"))]
    assert scratch_runs.read_run(kept[0])["state"] == "complete"


def test_a_generation_that_is_gone_stops_before_and_during_the_labels(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    run = bench.module
    bench.expose()
    here = run.current_generation

    def gone(*_: Any, **__: Any) -> Any:
        raise FileNotFoundError(f"generation {GENERATION} is not available; it may have been pruned")

    monkeypatch.setattr(run, "current_generation", gone)
    steps_that_read: tuple[Callable[[], Any], ...] = (
        lambda: run.run_check(bench.counts), lambda: run.run_probe(bench.counts), lambda: run.run_label(bench.counts, bench.labels, 1),
    )  # fmt: skip
    for step in steps_that_read:
        with pytest.raises(steps.RedoStep, match="count again on the current one"):
            step()
    assert not bench.labels.exists() and not any((bench.folder / "scratch").iterdir())
    monkeypatch.setattr(run, "current_generation", here)
    read = run._read
    seen: list[str] = []

    def pruned(code: str, generation: str) -> Any:
        seen.append(code)
        return gone() if len(seen) > 5 else read(code, generation)

    monkeypatch.setattr(run, "_read", pruned)
    with pytest.raises(steps.RedoStep, match="count again on the current one"):
        run.run_label(bench.counts, bench.labels, 1)
    # once the labels are finished, the generation is no longer needed
    monkeypatch.setattr(run, "_read", read)
    run.run_label(bench.counts, bench.labels, 1)
    monkeypatch.setattr(run, "current_generation", gone)
    monkeypatch.setattr(run, "_read", gone)
    assert run.run_compare(bench.counts, bench.labels, bench.out)["stopped"] == []


def test_too_many_unknown_outcomes_leave_only_the_shares(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    run = bench.module
    bench.expose()
    real = labels.label_stock

    def holes(*args: Any) -> pd.DataFrame:
        table = real(*args)
        lost = np.arange(len(table)) % 8 == 0
        return table.assign(kind=table["kind"].mask(lost, UNKNOWN), unknown_reason=table["unknown_reason"].mask(lost, "missing"))

    monkeypatch.setattr(run.labels, "label_stock", holes)
    assert "common" in run.run_label(bench.counts, bench.labels, 1)["stop"]
    monkeypatch.setattr(run.model, "compare", lambda *_, **__: pytest.fail("nothing may be compared"))
    with pytest.raises(steps.StudyStop, match="compare nothing"):
        run.run_compare(bench.counts, bench.labels, bench.out)
    assert not bench.out.exists()


def test_labels_made_before_the_exposure_or_for_other_counts_are_refused(bench: Bench, counted: pd.DataFrame) -> None:
    run, before = bench.module, _git(bench.root, "rev-parse", "HEAD")
    bench.expose()
    run.run_label(bench.counts, bench.labels, 1)
    record = json.loads((bench.labels / steps.STEP_FILE).read_text(encoding="utf-8"))
    (bench.labels / steps.STEP_FILE).write_text(json.dumps({**record, "commit": before}), encoding="utf-8")
    with pytest.raises(steps.RedoStep, match="before the exposure was committed"):
        run.run_compare(bench.counts, bench.labels, bench.out)
    again = bench.folder / "counts-again"
    steps.start_step(again, steps.COUNTS, {**ABOUT, "run_id": "lp-20990102"}, commit=before)
    steps.finish_step(again, {"events": (counted, ("code", "t0")), steps.PLANNED: (_planned(counted), KEY)})
    with pytest.raises(steps.StudyStop, match="no exposure event 20261226-lp-support-resistance-exposure-lp-20990102"):
        run.run_compare(again, bench.labels, bench.out)


def test_a_job_travels_to_a_worker_without_the_planned_rows(bench: Bench) -> None:
    bench.expose()
    permit, events = bench.module._opened(bench.counts)
    jobs = bench.module._jobs(permit, events, None)
    assert [job.code for job in jobs] == CODES and sum(len(job.days) for job in jobs) == len(events)
    permit_there = pickle.loads(pickle.dumps(jobs[0].permit))  # noqa: S301
    assert permit_there.about == ABOUT and len(permit_there.planned) == 0 and len(permit.planned) == 2 * len(events)


def test_the_scratch_name_of_the_labels_fits_a_real_generation(bench: Bench) -> None:
    names = [bench.module.scratch_name(run, GENERATION, c * 40) for run in ("lp-20261227-2", "lp-20990101-abcd") for c in "ab"]
    assert len(set(names)) == 4 and max(map(len, names)) == 64 and all(scratch_runs.RUN_PATTERN.fullmatch(n) for n in names)
    with pytest.raises(SystemExit, match="lowercase"):
        bench.module.scratch_name("LP-1", GENERATION, "a" * 40)
