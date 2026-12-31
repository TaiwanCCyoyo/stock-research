"""The squeeze study on invented purchases: costs, denominators, the agreed words, and the runner from start to end."""

from __future__ import annotations

import importlib.util
import json
import math
import subprocess
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import ma_bull_terrain_counts_v1 as wp1
from research_core import ma_bull_terrain_wp2_v1 as wp2
from research_core import study_steps_v1 as steps
from research_core.kit import compare
from research_core.studies.ma_squeeze_breakout import summary
from research_core.studies.ma_squeeze_breakout.summary import STUDY

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "tasks/20261228-ma-squeeze-breakout/run.py"
KEEPS = 0.999 / 1.001  # what the registered slippage leaves of a purchase and its sale


def saved(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """The saved table with the given columns set; by default a settled, comparable, ordinary alignment."""
    base = {
        "code": "1101",
        "date": "2015-03-02",
        "group": "G0",
        "liq": 1.0,
        "w1": 1,
        "trade": "settled",
        "net": 0.0,
        "bench": 0.0,
        "comparable": True,
        "holding": 10,
    }
    table = pd.DataFrame([{**base, "t0": day, **row} for day, row in enumerate(rows)])
    table["date"] = pd.to_datetime(table["date"])
    lost = ~table["comparable"].astype(bool)
    table.loc[lost, "bench"] = math.nan
    return table.assign(year=table["date"].dt.year, excess=table["net"] - table["bench"])


def many(picked: float, others: float, noise: float = 0.02, per_month: int = 6, shift: float = 0.0, years: int = 10, seed: int = 0) -> pd.DataFrame:
    """Every month of `years`: squeezed and other purchases with these average gaps to 0050 (points, before slippage is taken)."""
    rng, rows = np.random.default_rng(seed), []
    for flag, mean in ((1, picked), (0, others)):
        months = [(2012 + k // 12, 1 + k % 12) for k in range(12 * years) for _ in range(per_month)]
        error = rng.normal(0, noise, len(months))
        net = (1 + (mean + shift) / 100 + error - error.mean()) / KEEPS - 1
        rows += [
            {"w1": flag, "code": str(1101 + k % 80), "date": f"{y}-{m:02d}-05", "net": net[k], "bench": shift / 100, "group": f"G{k % 3}"}
            for k, (y, m) in enumerate(months)
        ]
    return saved(rows)


def told(table: pd.DataFrame) -> dict[str, Any]:
    return summary.summarize(summary.purchases(table))


# --- one purchase and the denominators --------------------------------------------------------------------------------


def test_costs_by_hand() -> None:
    row = summary.purchases(saved([{"net": 0.05, "bench": 0.02}])).iloc[0]
    assert row["net"] == pytest.approx(100 * (1.05 * KEEPS - 1)) and row["net"] == pytest.approx(4.7902, abs=1e-4)
    assert row["gap"] == pytest.approx(row["net"] - 2)  # 0050 pays nothing in the main number
    after_costs = 1.02 * 0.999 * (1 - 0.001425 - 0.001) / (1.001 * 1.001425)
    assert row["gap_fund_costs"] == pytest.approx(row["net"] - 100 * (after_costs - 1))
    assert row["month"] == 201503


def test_every_alignment_ends_in_one_fate_and_an_unknown_one_is_not_an_other() -> None:
    lost: dict[str, Any] = {"net": math.nan, "comparable": False}
    fates: list[dict[str, Any]] = [
        {"trade": "no_entry", **lost},
        {"trade": "decided_before_entry", **lost},
        {"trade": "unsettled", **lost},
        {"comparable": False},
        {},
    ]
    found = told(saved([{**fate, "w1": flag} for flag in (1, 0, 0, -1) for fate in fates]))
    want = {"no_entry": 1, "decided_before_entry": 1, "unsettled": 1, "fund_missing": 1, "compared": 1}
    assert found["fates"] == {
        "squeezed": {"alignments": 5, **want},
        "others": {"alignments": 10, **{name: 2 for name in want}},
        "unknown": {"alignments": 5, **want},
    }
    assert [found["groups"][name]["trades"] for name in ("squeezed", "others", "unknown")] == [1, 2, 1]
    json.dumps(found, allow_nan=False)


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"trade": "lost"}, "does not know"),
        ({"w1": 2}, "does not know"),
        ({"net": math.nan}, "has no result"),
        ({"trade": "unsettled"}, "has no result"),
        ({"excess": 0.5}, "not the net return minus 0050"),
        ({"year": 2014}, "not the year"),
        ({"t0": 1}, "repeats"),
    ],
)
def test_a_table_that_contradicts_itself_stops(change: dict[str, Any], says: str) -> None:
    table = saved([{}, {}])
    for name, value in change.items():
        table.loc[0, name] = value
    with pytest.raises(steps.StudyStop, match=says):
        summary.purchases(table)


def test_the_published_groups_must_come_back() -> None:
    table = summary.purchases(saved([{"net": 0.03, "bench": 0.01}, {"net": 0.01, "bench": 0.01}, {"group": "G2", "net": -0.02}]))
    right: dict[str, Any] = {
        "G0": {"comparable": 2, "excess_mean": 0.01},
        "G2": {"comparable": 1, "excess_mean": -0.02},
        "G3": {"comparable": 0, "excess_mean": None},
    }
    summary.require_published(table, right)
    for wrong in (
        {"G0": {"comparable": 2, "excess_mean": 0.0101}},
        {"G2": {"comparable": 2, "excess_mean": -0.02}},
        {"G3": {"comparable": 1, "excess_mean": 0.0}},
    ):
        with pytest.raises(steps.StudyStop, match="differ from the published"):
            summary.require_published(table, {**right, **wrong})


def test_a_table_made_by_the_earlier_study_is_read_as_it_describes_it(tmp_path: Path) -> None:
    """Invented stocks through that study's own program and a parquet file: same groups, fates and averages as its own summary."""
    n, parts = 900, []
    index = pd.bdate_range("2012-01-02", periods=n)
    for seed in range(4):
        rng = np.random.default_rng(seed)
        close = np.maximum(90 + np.cumsum(rng.normal(0, 1.2, n) + 0.6 * np.sin(np.arange(n) / 25)), 10)
        prices = pd.DataFrame({"Open": close, "High": close + 0.6, "Low": close - 0.6, "Close": close, "RawClose": close}, index=index)
        prices = prices.assign(VolumeLots=1000.0 * (1 + 0.5 * rng.random(n)), Quality=True, quality_reason=None, volume_status="observed")
        fund, seen = np.linspace(50, 80, n), np.ones(n, dtype=bool)
        seen[::9] = False
        common: dict[str, Any] = {"industry": "半導體業", "bench_close": fund, "bench_valid": np.ones(n, dtype=bool), "last": n - 1}
        factor = pd.Series(1.0, index=index)
        events, _ = wp1.event_rows(str(seed), prices, factor, **common)
        events.to_parquet(tmp_path / "events.parquet", index=False)
        events = pd.read_parquet(tmp_path / "events.parquet")
        parts.append(wp2.stock_outcomes(str(seed), prices, factor, events, bench_open=fund, bench_open_valid=seen, **common))
    whole = pd.concat(parts, ignore_index=True)
    whole.to_parquet(tmp_path / "outcomes.parquet", index=False)
    table = summary.purchases(pd.read_parquet(tmp_path / "outcomes.parquet", columns=list(summary.COLUMNS)))
    theirs = wp2.trade_summary(whole, rounds=1)["all"]["per_group"]
    summary.require_published(table, theirs)
    counted = summary.fates(table)
    assert counted["alignments"] == len(whole) > 10 and counted["fund_missing"] == sum(group["not_comparable"] for group in theirs.values()) > 0
    assert set(table["picked"]) == {"squeezed", "others"}


# --- the numbers and the words ----------------------------------------------------------------------------------------


def test_the_three_answers_in_the_agreed_words() -> None:
    good = told(many(2.0, 0.0))
    assert good["headline"]["answer"] == "worth_confirming" and good["headline"]["reasons"] == []
    assert good["beside_fund"]["mean"] == pytest.approx(2.0) and good["same_month"]["gap"] == pytest.approx(2.0)
    assert "比同期 0050 多 2.00 個百分點" in good["headline"]["text"] and "還不能照著買" in good["headline"]["text"]
    assert good["headline"]["text"].endswith("還不能照著買。")
    bad = told(many(-0.65, 0.0))["headline"]
    assert bad["answer"] == "short_of_useful" and "平均每筆比同期 0050 差 −0.65 個百分點" in bad["text"] and "不是沒用" not in bad["text"]
    small = told(many(0.5, 0.0, noise=0.005))["headline"]
    assert small["answer"] == "short_of_useful" and "差 +0.50 個百分點" in small["text"] and "不是沒用" in small["text"]
    worse = told(many(2.0, 3.0))["headline"]
    assert (worse["answer"], worse["reasons"]) == ("cannot_tell", ["同一個月裡沒有比較好"])
    wide = told(many(0.9, 0.0, noise=0.3))["headline"]
    assert wide["answer"] == "cannot_tell" and wide["reasons"] == ["範圍太寬", "估計不到 1 點"] and "範圍太寬／估計不到 1 點" in wide["text"]


def test_ahead_of_a_falling_fund_is_not_called_a_gain() -> None:
    down = told(many(2.0, 0.0, shift=-8.0))
    assert down["headline"]["answer"] == "worth_confirming" and down["groups"]["squeezed"]["net_mean"] == pytest.approx(-6.0)
    assert down["headline"]["text"].endswith("多數單子虧損，平均仍虧損，只是比 0050 少跌。")
    same = many(2.0, 0.0, shift=-8.0, noise=0.0)  # every squeezed purchase loses the same 6 percent: no large gain anywhere
    all_lose = told(same)
    assert all_lose["groups"]["squeezed"]["losing_share"] == 100 and all_lose["headline"]["answer"] == "worth_confirming"
    assert all_lose["headline"]["text"].endswith("多數單子虧損，平均仍虧損，只是比 0050 少跌。")
    skewed = many(2.0, 0.0, noise=0.0)
    row = skewed.index.to_numpy() % 6
    skewed["net"] += np.where(row == 0, 0.25, -0.05)  # five of six lose, the average stays
    skewed["excess"] = skewed["net"] - skewed["bench"]
    mixed = told(skewed)
    assert mixed["groups"]["squeezed"]["net_mean"] > 0 > mixed["groups"]["squeezed"]["net_median"]
    assert mixed["headline"]["answer"] == "worth_confirming" and mixed["headline"]["text"].endswith("多數單子虧損，但平均為正。")


def test_too_few_to_compare_inside_a_month_is_said() -> None:
    table = many(2.0, 0.0)
    few = table.loc[table["w1"].eq(1) | (table["date"].dt.month.eq(1))]
    assert told(few)["headline"]["reasons"] == ["同月能比的太少"]
    short = many(-1.0, 0.0)
    assert "只供參考" in told(short.loc[short["w1"].eq(1) | short["date"].dt.month.eq(1)])["headline"]["text"]
    alone = told(short.loc[short["w1"].eq(1)])
    assert alone["same_month"]["gap"] is None and "同月沒有其他多頭排列可以比" in alone["headline"]["text"]
    assert told(table.iloc[:0])["headline"]["reasons"] == ["能比的買賣太少"]


def test_every_reason_has_words() -> None:
    assert summary.REASONS[compare.THIN_MONTH] == "同月能比的太少"
    source = (REPO / "research_core/kit/compare.py").read_text(encoding="utf-8")
    assert all(name == compare.THIN_MONTH or f'"{name}"' in source for name in summary.REASONS)


def test_one_year_ten_purchases_and_the_larger_stocks() -> None:
    limit = math.log1p(30_000_000.0)
    rows = [{"date": "2014-01-06", "bench": 0.0, "net": 1.01 / KEEPS - 1, "liq": np.nextafter(limit, 0)} for _ in range(30)]
    rows += [{"date": "2015-01-06", "net": 1.5 / KEEPS - 1, "liq": limit, "code": "2330"} for _ in range(12)]
    found = told(saved(rows))
    assert found["without_the_best"] == {"year": 2015, "without_year": pytest.approx(1.0), "without_ten": pytest.approx((30 + 100) / 32)}
    assert found["by_year"]["squeezed"] == {2014: {"trades": 30, "mean": pytest.approx(1.0)}, 2015: {"trades": 12, "mean": pytest.approx(50.0)}}
    assert found["liquid"]["mean"] == pytest.approx(50.0) and found["liquid"]["squeezed"]["trades"] == 12
    bars = found["distribution"]
    assert sum(bars["squeezed"]["gap"]) == 42 and bars["squeezed"]["gap"][-1] == 12
    assert bars["squeezed"]["net"][bars["edges"].index(0) + 1] == 30  # one percent lies between the edges 0 and 2


# --- the runner -------------------------------------------------------------------------------------------------------


def _git(root: Path, *args: str) -> None:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
    subprocess.run(["git", *who, *args], cwd=root, check=True, capture_output=True)


def _commit(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "x")


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("squeeze_run", RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    table = many(-0.65, 0.0)
    table.assign(y=1).to_parquet(tmp_path / "outcomes.parquet", index=False)  # the real file has more columns
    groups = {name: {"comparable": len(part), "excess_mean": float(part["excess"].mean())} for name, part in table.groupby("group")}
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "task")
    empty = {"schema_version": "research-registry.v1", "history_complete": False, "events": []}
    files = {name: name for name in (STUDY.registration, *STUDY.programs)}
    _commit(root, {**files, steps.REGISTRY: json.dumps(empty), module.PUBLISHED: json.dumps({"V6": {"all": {"per_group": groups}}})})
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    changes = {
        "REPO_ROOT": root,
        "SCRIPT": root / STUDY.programs[1],
        "RULES": root / STUDY.programs[2],
        "SHA256": module.hashlib.sha256((tmp_path / "outcomes.parquet").read_bytes()).hexdigest(),
        "ALIGNMENTS": {"squeezed": 720, "others": 720, "unknown": 0},
    }
    for name, value in changes.items():
        monkeypatch.setattr(module, name, value)
    monkeypatch.setattr(module.steps, "merged_commits", partial(steps.merged_commits, fetch=False))
    return module


def test_from_check_to_the_result(runner: Any, tmp_path: Path) -> None:
    root, outcomes, out = runner.REPO_ROOT, tmp_path / "outcomes.parquet", tmp_path / "result"
    checked = runner.run_check(outcomes)
    assert checked["alignments"] == runner.ALIGNMENTS and not {"net", "gap"} & set(json.dumps(checked).split('"'))
    with pytest.raises(steps.StudyStop, match="commit it before the results are read"):
        runner.run_study(outcomes, out)
    registry = json.loads((root / steps.REGISTRY).read_text(encoding="utf-8"))
    registry["events"].append(runner.run_exposure())
    (root / steps.REGISTRY).write_text(json.dumps(registry), encoding="utf-8")
    with pytest.raises(steps.StudyStop, match="uncommitted changes"):
        runner.run_study(outcomes, out)
    _commit(root, {})
    assert not out.exists()
    found = runner.run_study(outcomes, out)
    kept = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert kept["headline"] == found["headline"] and kept["headline"]["answer"] == "short_of_useful" and kept["run_id"] == "squeeze-saved-20261222"
    receipt = json.loads((out / "run_receipt.json").read_text(encoding="utf-8"))
    assert list(receipt["results"]) == ["summary"] and "code_drift" not in receipt
    with pytest.raises(steps.RedoStep, match="new folder"):
        runner.run_study(outcomes, out)


def test_another_file_or_other_numbers_stop(runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes = tmp_path / "outcomes.parquet"
    monkeypatch.setattr(runner, "ALIGNMENTS", {"squeezed": 719, "others": 721, "unknown": 0})
    with pytest.raises(steps.StudyStop, match="the report published"):
        runner.run_check(outcomes)
    outcomes.write_bytes(outcomes.read_bytes() + b" ")
    with pytest.raises(steps.StudyStop, match="is not the published"):
        runner.run_check(outcomes)


def test_the_registration_names_files_and_numbers_that_exist() -> None:
    assert all((REPO / path).is_file() for path in (STUDY.registration, *STUDY.programs))
    text = RUNNER.read_text(encoding="utf-8")
    report = (REPO / "tasks/20261221-ma-bull-terrain/wp2.md").read_text(encoding="utf-8")
    digest = text.split('SHA256 = "')[1].split('"')[0]
    assert digest in report and "17,490" in report and "61,388" in report
    published = json.loads((REPO / "tasks/20261221-ma-bull-terrain/wp2/full/summary.json").read_text(encoding="utf-8"))
    assert sum(group["events"] for group in published["V6"]["all"]["per_group"].values()) == 17_490 + 61_388
