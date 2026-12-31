"""Both rulers, the events and the counting step of the LP study on hand-made and synthetic prices; no market data."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import lei_bottom_v1 as lei
from research_core import lp_support_counts_v1 as counts
from research_core import lp_support_model_v1 as model
from research_core import lp_support_v1 as lp
from research_core import ma_bull_terrain_v1 as mbt
from research_core import scratch_runs
from research_core import study_steps_v1 as steps
from research_core.evidence import validate_registry
from research_core.lp_support_study_v1 import STUDY
from research_core.patterns.lei_v1.structure import Structure, StructureSet
from research_core.patterns.scan_contract_v1 import Bars

REPO = Path(__file__).resolve().parents[2]
X, T0, N = 200, 203, 260  # the pullback low, its confirmation, rows
ATR0 = 2.0


def _bars(close: float = 100.0, **changes: Any) -> Bars:
    """Flat days at `close`, High and Low 1 away; `changes` maps `dayNNN` to that day's close (nan = missing)."""
    c = np.full(N, close)
    for name, value in changes.items():
        c[int(name[3:])] = value
    frame = pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": 1.0}, index=pd.bdate_range("2012-01-02", periods=N))
    return Bars.from_frame(frame)


def _mark(side: str, x: int, level: float, *, z: int | None = None, size: float = 3.0) -> Structure:
    z = x + 2 if z is None else z
    extent = level + size if side == "bottom" else level - size
    return Structure(side, x - 1, x, z, "three_bar", level, extent, 1.0, None, None)


LOW = _mark("bottom", X, 97.0, z=T0)


def _ruler(*marks: Structure, bars: Bars | None = None, low: Structure = LOW, atr0: float = ATR0) -> lp.Ruler:
    bottoms, tops = (tuple(m for m in (*marks, low) if m.side == side) for side in ("bottom", "top"))
    return lp.price_ruler(bars or _bars(), StructureSet(bottoms, tops, (), np.zeros(N, dtype=np.int64)), low, atr0)


# --- the pattern's own prices ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("distance", "cell"), [(0.0, 0), (1.0, 0), (1.0 + 1e-12, 0), (1.01, 1), (2.0, 1), (2.01, 2), (4.0, 2), (4.01, 3), (50.0, 3), (None, 4)]
)
def test_a_distance_on_an_edge_belongs_to_the_nearer_cell(distance: float | None, cell: int) -> None:
    assert lp.distance_cell(distance) == cell


def test_the_last_top_and_bottom_before_the_low_give_the_distances() -> None:
    ruler = _ruler(_mark("top", 150, 130.0), _mark("top", 190, 103.0), _mark("bottom", 140, 50.0), _mark("bottom", 180, 91.0))
    assert ruler == lp.Ruler(up=1, down=3, on=0)  # 3 / 2 = 1.5 ATR above, 9 / 2 = 4.5 below, the low is 6 above that bottom


def test_nothing_above_or_below_is_a_known_answer_and_not_unknown() -> None:
    assert _ruler() == lp.Ruler(up=4, down=4, on=0)
    beyond = _ruler(_mark("top", 190, 99.0), _mark("bottom", 180, 101.0))  # the close is past both
    assert (beyond.up, beyond.down, beyond.unknown) == (4, 4, None)
    at_the_line = _ruler(_mark("top", 190, 100.0), _mark("bottom", 180, 100.0))
    assert (at_the_line.up, at_the_line.down) == (0, 0)


def test_a_landmark_confirmed_after_t0_is_not_filled_back() -> None:
    assert _ruler(_mark("top", 195, 101.0, z=T0 + 1)).up == 4
    assert _ruler(_mark("top", 195, 101.0, z=T0)).up == 0
    assert _ruler(_mark("bottom", 195, 97.5, z=T0 + 5)).on == 0


def test_small_old_and_later_landmarks_do_not_count() -> None:
    old = X - lp.LOOKBACK
    assert _ruler(_mark("top", old, 101.0)).up == 0
    assert _ruler(_mark("top", old - 1, 101.0)).up == 4
    assert _ruler(_mark("top", 190, 101.0, size=1.4)).up == 4  # under 1.5 ATR14 of its own day
    assert _ruler(_mark("top", X, 101.0, z=T0)).up == 4  # the low's own bar is not before the low


def test_the_low_stands_on_the_last_bottom_or_on_a_top_already_passed() -> None:
    assert _ruler(_mark("bottom", 180, 95.1)).on == 1 and _ruler(_mark("bottom", 180, 98.9)).on == 1
    assert _ruler(_mark("bottom", 180, 95.0)).on == 0  # exactly 1 ATR is not less than 1 ATR
    top = _mark("top", 150, 96.5)
    assert _ruler(top, bars=_bars(96.0)).on == 0  # never passed
    assert _ruler(top, bars=_bars(96.0, day170=96.6)).on == 1
    assert _ruler(top, bars=_bars(96.0, day200=96.6)).on == 0  # passed only on the low's own day: not before it
    assert _ruler(top, bars=_bars(96.0, day151=96.6)).on == 0  # before the top was confirmed
    # the last top that was passed counts, not an earlier one that would fit
    assert _ruler(top, _mark("top", 175, 90.0), bars=_bars(96.0, day170=96.6)).on == 0


def test_a_missing_day_or_a_short_history_is_unknown_never_no_band() -> None:
    marks = (_mark("top", 190, 101.0),)
    unknown = lp.Ruler(-1, -1, -1, "gap")
    assert _ruler(*marks, bars=_bars(day80=np.nan)) == unknown and _ruler(*marks, bars=_bars(day203=np.nan)) == unknown
    assert _ruler(*marks, bars=_bars(day79=np.nan)).up == 0 and _ruler(*marks, bars=_bars(day204=np.nan)).up == 0
    assert _ruler(low=_mark("bottom", 119, 97.0)).unknown == "history" and _ruler(atr0=np.nan).unknown == "atr"


# --- volume bands ------------------------------------------------------------------------------------------------


def _volume(view: mbt.BandView, before: mbt.BandView, lows: float = 99.0) -> lp.Ruler:
    c = np.full(60, 100.0)
    bars = mbt.Bars.from_arrays(c, c + 1, np.full(60, lows), c)
    return lp.volume_ruler(bars, lambda day: {50: view, 30: before}[day], 50, ATR0)


def test_bands_are_measured_to_their_near_edge_and_no_band_is_known() -> None:
    zone = mbt.Zone
    around = mbt.BandView(True, below=zone(90.0, 97.0), above=zone(105.0, 110.0))
    assert _volume(around, around) == lp.Ruler(up=2, down=1, on=0)  # 2.5 ATR and 1.5 ATR; lows of 99 never touched 97
    assert _volume(around, mbt.BandView(True, below=zone(98.0, 99.5))).on == 1
    assert _volume(mbt.BandView(True), mbt.BandView(True)) == lp.Ruler(up=4, down=4, on=0)
    assert _volume(mbt.UNKNOWN, around) == lp.Ruler(-1, -1, -1, "bands")
    assert _volume(around, mbt.UNKNOWN) == lp.Ruler(-1, -1, -1, "support_window")


# --- events of whole stocks ---------------------------------------------------------------------------------------

DAYS = 1100
CAL = pd.bdate_range("2010-01-04", periods=DAYS)
PERIOD = counts.Period.of(CAL)


def _stock(seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 50 * np.exp(np.cumsum(rng.normal(0.0008, 0.016, DAYS)))
    open_ = close * np.exp(rng.normal(0, 0.006, DAYS))
    high = np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.007, DAYS)))
    low = np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.007, DAYS)))
    lots = 1000.0 * (1 + rng.random(DAYS))
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "VolumeLots": lots, "RawClose": close, "Quality": True}, index=CAL)


def _market(frame: pd.DataFrame) -> counts.Market:
    return counts.Market.of(frame["Close"].to_numpy(), frame["Quality"].to_numpy(dtype=bool))


INDEX = _stock(999)
STOCKS = {str(1101 + i): _stock(i) for i in range(12)}


def _scan(code: str, frame: pd.DataFrame, market: pd.DataFrame = INDEX) -> tuple[pd.DataFrame, dict[str, Any]]:
    return counts.stock_events(code, frame, pd.Series(1.0, index=CAL), industry="半導體業", market=_market(market), period=PERIOD)


@pytest.fixture(scope="module")
def scanned() -> dict[str, tuple[pd.DataFrame, dict[str, Any]]]:
    return {code: _scan(code, frame) for code, frame in STOCKS.items()}


@pytest.fixture(scope="module")
def events(scanned: dict[str, tuple[pd.DataFrame, dict[str, Any]]]) -> pd.DataFrame:
    return pd.concat([table for table, _ in scanned.values()], ignore_index=True)


def test_events_are_lp_days_in_the_sample_with_the_cooldown(events: pd.DataFrame) -> None:
    assert len(events) > 30 and events["t0"].between(PERIOD.first, PERIOD.stop).all()
    for code, group in events.groupby("code"):
        assert (np.diff(group["t0"]) > lei.COOLDOWN).all()
        close = STOCKS[str(code)]["Close"].to_numpy()
        for t0, low in zip(group["t0"], group["low_day"], strict=True):
            assert low < t0 and close[t0] > close[t0 - 59 : t0 + 1].mean() > close[t0 - 79 : t0 - 19].mean()
    assert {c: len(np.unique(events[c])) for c in ("price_up", "volume_up", "price_on")}["price_up"] > 2
    assert np.isfinite(events[list(model.BASELINE)].to_numpy()).all()


def test_a_rewritten_future_changes_nothing_known_at_t0(events: pd.DataFrame) -> None:
    cut = 700
    changed = []
    for i, (code, frame) in enumerate(STOCKS.items()):
        other = _stock(500 + i)
        columns = ["Open", "High", "Low", "Close", "RawClose"]
        other[columns] *= float(frame["Close"].iloc[cut]) / float(other["Close"].iloc[cut])
        changed.append(
            _scan(code, pd.concat([frame.iloc[: cut + 1], other.iloc[cut + 1 :]]), pd.concat([INDEX.iloc[: cut + 1], _stock(77).iloc[cut + 1 :]]))[0]
        )
    after = pd.concat(changed, ignore_index=True)
    a, b = (f.loc[f["t0"] <= cut].reset_index(drop=True) for f in (events, after))
    assert len(a) > 15
    pd.testing.assert_frame_equal(a, b, check_exact=True)


def test_a_missing_day_makes_the_rulers_unknown_and_is_counted(events: pd.DataFrame) -> None:
    code, t0 = str(events["code"].iloc[-1]), int(events["t0"].iloc[-1])
    frame = STOCKS[code].copy()
    frame.iloc[t0 - 100, frame.columns.get_loc("Quality")] = False
    table, _ = _scan(code, frame)
    row = table.loc[table["t0"].eq(t0)].iloc[0]
    assert row["price_unknown"] == "gap" and row["volume_unknown"] == "bands" and row["price_up"] == -1
    assert counts.unknown_shares(table.loc[table["t0"].eq(t0)])["price"] == {"events": 1, "unknown": 1, "share": 1.0, "passes": False}


# --- pooling: unknown shares, the planned rows, minimum counts -----------------------------------------------------


def _pool(n: int = 13_000) -> pd.DataFrame:
    """Known events spread over 400 stocks and 2011..2026."""
    i = np.arange(n)
    year = 2011 + i % 16
    row: dict[str, Any] = {"code": (1000 + i % 400).astype(str), "t0": i, "year": year, "month": year * 100 + 1, "low_day": i, "atr0": 1.0}
    row |= dict.fromkeys(model.BASELINE, 0.5) | {c: i % 2 for r in model.RULERS for c in model.RULERS[r]}
    row |= {"price_unknown": "", "volume_unknown": "", "electronics": 1, "market_up": 1}
    return counts.event_table([]).astype(object).reindex(range(n)).assign(**row).astype(counts.event_table([]).dtypes.to_dict())


def _lose(pool: pd.DataFrame, column: str, share: float, value: Any = "gap") -> pd.DataFrame:
    rows = np.random.default_rng(1).permutation(len(pool))[: int(round(share * len(pool)))]
    out = pool.copy()
    out.loc[rows, column] = value
    return out


GENERATION = "2026-12-24-20261225T123048Z"  # the shape `maintained_adjusted_daily` gives every generation
IDENTITY = steps.about(STUDY, run_id="lp-1", generation="g1")
LINK = "https://github.com/TaiwanCCyoyo/stock-research/pull/999#issuecomment-1"


def _cause(pool: pd.DataFrame, **change: Any) -> dict[str, Any]:
    share = counts.unknown_shares(pool)["volume"]
    found = {**IDENTITY, "ruler": "volume", "events": share["events"], "unknown": share["unknown"]}
    return {**found, "cause": "no band 20 sessions back", "why_the_other_is_untouched": "price needs no band", "review": LINK, **change}


def test_both_rulers_open_on_the_same_common_sample() -> None:
    pool = _lose(_lose(_pool(), "price_unknown", 0.05), "volume_unknown", 0.08)
    planned, closed = counts.plan(pool)
    sides = [planned.loc[planned["comparison"].eq(r), ["code", "t0"]].reset_index(drop=True) for r in model.RULERS]
    pd.testing.assert_frame_equal(*sides)
    assert not closed and len(sides[0]) == len(counts.sample_of(pool)) and set(planned["side"]) == {"all"}


def test_one_ruler_over_the_limit_stops_both_until_the_cause_is_reviewed() -> None:
    pool = _lose(_pool(), "volume_unknown", 0.11)
    planned, closed = counts.plan(pool)
    assert set(closed) == set(model.RULERS) and planned.empty
    planned, closed = counts.plan(pool, _cause(pool), IDENTITY)
    assert set(closed) == {"volume"} and len(planned) == len(pool)  # the other ruler keeps the events where it is known itself
    assert set(planned["comparison"]) == {"price"}


@pytest.mark.parametrize(
    "change",
    [
        {"run_id": "lp-2"}, {"generation": "g2"}, {"task": "another"}, {"definition": "lp-support.v0"}, {"cutoff": "2026-10-13"},
        {"ruler": "price"}, {"events": 12_999}, {"unknown": 0}, {"cause": " "}, {"why_the_other_is_untouched": None},
        {"review": "looked fine"}, {"review": "https://github.com/someone/else/pull/1#anything"},
    ],
)  # fmt: skip
def test_a_finding_about_anything_else_opens_no_ruler(change: dict[str, Any]) -> None:
    pool = _lose(_pool(), "volume_unknown", 0.11)
    planned, closed = counts.plan(pool, _cause(pool, **change), IDENTITY)
    assert set(closed) == set(model.RULERS) and planned.empty
    assert "price" in closed and closed["price"].startswith("volume is over the limit: the reviewed cause")


@pytest.mark.parametrize("identity", [None, {}, {"task": STUDY.task}, {**IDENTITY, "run_id": ""}])
def test_a_count_that_does_not_say_what_it_is_opens_no_ruler(identity: dict[str, Any] | None) -> None:
    pool = _lose(_pool(), "volume_unknown", 0.11)
    bare = {key: value for key, value in _cause(pool).items() if key not in IDENTITY}
    for cause in (bare, _cause(pool), {**bare, **(identity or {})}):
        planned, closed = counts.plan(pool, cause, identity)
        assert set(closed) == set(model.RULERS) and planned.empty


def test_the_unknown_share_keeps_unknown_events_in_the_denominator() -> None:
    assert counts.unknown_shares(_lose(_pool(1000), "price_unknown", 0.10))["price"]["passes"]
    assert not counts.unknown_shares(_lose(_pool(1000), "price_unknown", 0.101))["price"]["passes"]
    pool = _lose(_pool(), "liq", 0.12, np.nan)
    assert counts.unknown_shares(pool)["baseline"]["share"] == pytest.approx(0.12) and len(counts.plan(pool, _cause(pool), IDENTITY)[1]) == 2
    assert not counts.unknown_shares(counts.event_table([]))["baseline"]["passes"]  # no event proves nothing


def test_too_few_events_close_the_comparison_and_change_no_rule() -> None:
    planned, closed = counts.plan(_pool(6_000))
    assert planned.empty and all("scored events" in reason for reason in closed.values())


def test_the_summary_adds_up_and_reads_no_outcome(scanned: dict[str, tuple[pd.DataFrame, dict[str, Any]]], events: pd.DataFrame) -> None:
    summary = counts.summarize(events, {code: tally for code, (_, tally) in scanned.items()}, CAL, counts.plan(events)[1])
    common = summary["common"]["events"]
    assert summary["outcome_labels_made"] is False and summary["events"]["after_cooldown"] == len(events) == summary["universe"]["events"]
    for ruler in model.RULERS:
        assert sum(summary["cells"][ruler]["up"]) == sum(summary["cells"][ruler]["down"]) == common
        assert summary["unknown"][ruler]["unknown"] == sum(summary["unknown_reasons"][ruler].values())
    assert set(summary["closed"]) == set(model.RULERS)  # twelve stocks are far too few
    assert not any(word in json.dumps(summary) for word in ('"kind"', '"up_share"', '"gap"'))


# --- the runner -----------------------------------------------------------------------------------------------------


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """`counts.py` with synthetic prices in place of every read, and a scratch root under tmp_path."""
    path = REPO / "tasks" / STUDY.task / "counts.py"
    spec = importlib.util.spec_from_file_location("lp_support_counts_runner", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)

    def read(code: str, basis: str, generation: str) -> tuple[pd.DataFrame, dict[str, Any]]:
        frame = INDEX if code == module.BENCHMARK else STOCKS[code]
        return frame.assign(restatement_factor=1.0), {"family": "synthetic", "generation": generation}

    monkeypatch.setattr(module, "CAL", CAL)
    monkeypatch.setattr(module, "_read", read)
    monkeypatch.setattr(module, "read_industries", lambda: {code: "半導體業" for code in STOCKS})
    monkeypatch.setattr(module, "assert_producer_idle", lambda: None)
    monkeypatch.setattr(module, "representative_codes", lambda codes: list(codes)[:3])
    monkeypatch.setattr(module, "WORKER_COUNTS", (1,))
    monkeypatch.setattr(module.mo, "pr17_codes", lambda: list(STOCKS))
    monkeypatch.setattr(module.steps, "merged_commits", lambda study: {})
    monkeypatch.setattr(module, "code_identity", lambda: {"commit": "c" * 40})
    root = tmp_path / "scratch"
    root.mkdir()
    for name in ("create_run", "open_run"):
        original = getattr(module, name)
        monkeypatch.setattr(module, name, lambda *a, _f=original, **k: _f(*a, root=root, **k))
    return module


def test_the_runner_finishes_one_step_that_the_shared_steps_can_read(runner: Any, tmp_path: Path, events: pd.DataFrame) -> None:
    probe = runner.run_probe(GENERATION)
    assert probe["events"] > 0 and probe["tried"][0]["workers"] == 1
    out = tmp_path / "counts"
    runner.run_full(GENERATION, "lp-20990101", out, 1)
    step = steps.read_steps(STUDY, {steps.COUNTS: out})[steps.COUNTS]
    order = ["code", "t0"]
    pd.testing.assert_frame_equal(step.table("events").sort_values(order).reset_index(drop=True), events.sort_values(order).reset_index(drop=True))
    assert step.about["generation"] == GENERATION and set(step.closed) == set(model.RULERS)
    assert json.loads((out / "summary.json").read_text(encoding="utf-8"))["outcome_labels_made"] is False
    with pytest.raises(steps.RedoStep, match="new folder"):
        runner.run_full(GENERATION, "lp-20990101", out, 1)  # a finished step is never written over


def test_the_scratch_name_fits_real_generations_and_keeps_runs_apart(runner: Any) -> None:
    generations = (GENERATION, "2026-12-24-20261225T123049Z", "2026-12-23-20261225T123048Z")
    names = [runner.scratch_name(run, g, c * 40) for run in ("lp-20990101", "lp-20990101-2", "lp-20990101-abcd") for g in generations for c in "ab"]
    assert len(set(names)) == len(names) and all(scratch_runs.RUN_PATTERN.fullmatch(name) for name in names)
    assert max(map(len, names)) == 64  # sixteen characters of run id is the most that fits


@pytest.mark.parametrize("run_id", ["LP-20990101", "lp-20990101-abcde", "lp 1"])
def test_a_run_id_that_no_scratch_folder_can_carry_leaves_nothing_behind(runner: Any, tmp_path: Path, run_id: str) -> None:
    with pytest.raises(SystemExit, match="--run-id"):
        runner.run_full(GENERATION, run_id, tmp_path / "counts", 1)
    assert not (tmp_path / "counts").exists() and not any((tmp_path / "scratch").iterdir())


def test_only_the_merged_finding_is_read(runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert runner.merged_cause(tmp_path) is None
    path = tmp_path / runner.UNKNOWN_CAUSE
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"ruler": "volume"}), encoding="utf-8")
    asked: list[tuple[str, ...]] = []

    def merged(study: Any, root: Path, *, fetch: bool) -> dict[str, str]:
        asked.append(study.programs)
        if len(asked) > 1:
            raise steps.StudyStop("not merged yet")
        return {}

    monkeypatch.setattr(runner.steps, "merged_commits", merged)
    assert runner.merged_cause(tmp_path) == {"ruler": "volume"} and asked == [(*STUDY.programs, runner.UNKNOWN_CAUSE)]
    with pytest.raises(steps.StudyStop, match="not merged"):
        runner.merged_cause(tmp_path)


def test_an_interrupted_run_goes_on_from_the_finished_stocks(runner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    done: list[str] = []
    job = runner.stock_job

    def breaks(one: Any) -> Any:
        if len(done) == 5:
            raise RuntimeError("power cut")
        done.append(one.code)
        return job(one)

    monkeypatch.setattr(runner, "stock_job", breaks)
    out = tmp_path / "counts"
    with pytest.raises(RuntimeError, match="power cut"):
        runner.run_full(GENERATION, "lp-20990101", out, 1)
    monkeypatch.setattr(runner, "stock_job", job)
    runner.run_full(GENERATION, "lp-20990101", out, 1)
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["stocks_this_time"] == len(STOCKS) - 5 and summary["universe"]["stocks"] == len(STOCKS)
    kept = list((tmp_path / "scratch" / STUDY.task).iterdir())  # the same command came back to the same folder
    assert [path.name for path in kept] == [runner.scratch_name("lp-20990101", GENERATION, "c" * 40)]
    assert scratch_runs.read_run(kept[0])["state"] == "complete" and summary["generation"] == GENERATION


def test_the_exposure_event_of_a_real_run_is_a_valid_registry_entry() -> None:
    about = steps.about(STUDY, run_id="lp-20990101-2", generation=GENERATION)
    event = steps.exposure_event(STUDY, about, recorded_on="2099-01-01", note="synthetic")
    registry = {"schema_version": "research-registry.v1", "history_complete": False, "events": [event]}
    assert validate_registry(registry)["events"][0]["run"]["generation"] == GENERATION


def test_the_study_names_files_that_exist_and_the_model_it_counts_for() -> None:
    assert {f"tasks/{STUDY.task}/compare.py", "research_core/lp_support_report_v1.py", "research_core/lp_support_model_v1.py"} <= set(STUDY.programs)
    assert "research_core/lp_support_labels_v1.py" in STUDY.labelling and not set(STUDY.counting) & {p for p in STUDY.programs if "report" in p}
    assert STUDY.comparisons == tuple(model.RULERS) and STUDY.unknown_limit == model.MAX_UNKNOWN
    assert all((REPO / path).is_file() for path in (STUDY.registration, *STUDY.counting, *STUDY.labelling, *STUDY.programs))
    assert dataclasses.is_dataclass(STUDY)
