"""Generation pin and resume identity of the ma-bull-terrain runs; no market data is read."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from research_core import ma_bull_terrain_run_v1 as study

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "tasks" / "20261221-ma-bull-terrain" / "wp1_counts.py"


def _identity(**changes: Any) -> dict[str, Any]:
    base = {
        "definition": "ma-bull-terrain.v1/wp1-counts",
        "generation": "g1",
        "cutoff": "2026-10-12",
        "commit": "abc",
        "universe_sha256": "u",
        "industries_sha256": "i",
    }
    return {**base, **changes}


def test_a_new_run_stores_its_identity_and_a_resume_must_match(tmp_path: Path) -> None:
    study.check_resume(tmp_path, _identity())
    assert json.loads((tmp_path / study.IDENTITY_FILE).read_text(encoding="utf-8")) == _identity()
    study.check_resume(tmp_path, _identity())  # same identity resumes
    for field, value in (("generation", "g2"), ("commit", "def"), ("industries_sha256", "j"), ("universe_sha256", "v")):
        with pytest.raises(SystemExit, match=field):
            study.check_resume(tmp_path, _identity(**{field: value}))


def test_stock_files_without_an_identity_are_refused(tmp_path: Path) -> None:
    (tmp_path / "stocks").mkdir()
    (tmp_path / "stocks" / "1101.parquet").write_bytes(b"")
    with pytest.raises(SystemExit, match="no identity"):
        study.check_resume(tmp_path, _identity())


def test_a_stock_is_done_only_with_its_parquet_and_a_tally_of_this_identity(tmp_path: Path) -> None:
    sink = tmp_path / "measurements.jsonl"
    lines = [
        {"code": "1101", "identity": "k"},  # done
        {"code": "1102", "identity": "old"},  # another identity
        {"code": "1103", "identity": "k"},  # no parquet
        {"code": "1104", "identity": "k"},
        {"code": "1104", "identity": "old"},  # the last line per code wins
    ]
    sink.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    for code in ("1101", "1102", "1104", "1105"):  # 1105: parquet published but its batch never logged a tally
        (tmp_path / f"{code}.parquet").write_bytes(b"")
    assert study.done_codes(tmp_path, sink, "k") == {"1101"}
    assert study.done_codes(tmp_path, tmp_path / "none.jsonl", "k") == set()


def test_the_identity_key_changes_with_any_field() -> None:
    keys = {study.identity_key(_identity(**{field: "x"})) for field in _identity()}
    assert len(keys) == len(_identity()) and study.identity_key(_identity()) not in keys


def test_the_study_pins_one_generation(monkeypatch: pytest.MonkeyPatch) -> None:
    held: dict[str, list[dict[str, Any]]] = {}
    calls: list[str] = []
    monkeypatch.setattr(study.mad, "held_generations", lambda: held)
    monkeypatch.setattr(study.mad, "current_generation", lambda generation: {"generation": generation})
    monkeypatch.setattr(study.mad, "hold_generation", lambda generation, **_: calls.append(generation))
    study.pin_generation("g1")
    held["g1"] = [{"holder": study.HOLDER}]
    study.pin_generation("g1")  # the same generation again is fine
    assert calls == ["g1", "g1"]
    with pytest.raises(SystemExit, match="already holds"):
        study.pin_generation("g2")
    held["g0"] = [{"holder": "someone-else"}]
    study.pin_generation("g1")


def test_release_needs_the_flag_and_the_held_generation(monkeypatch: pytest.MonkeyPatch) -> None:
    released: list[str] = []

    def release(holder: str) -> dict[str, str]:
        released.append(holder)
        return {"holder": holder}

    monkeypatch.setattr(study.mad, "held_generations", lambda: {"g1": [{"holder": study.HOLDER}]})
    monkeypatch.setattr(study.mad, "release_generation", release)
    with pytest.raises(SystemExit, match="study-done"):
        study.release_study("g1", study_done=False)
    with pytest.raises(SystemExit, match="nothing released"):
        study.release_study("g2", study_done=True)
    assert released == []
    study.release_study("g1", study_done=True)
    assert released == [study.HOLDER]


def test_the_runner_cli_refuses_a_release_without_study_done() -> None:
    """The one-off runner's own CLI: release stops before touching any hold."""
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    result = subprocess.run(
        [sys.executable, str(RUNNER), "release", "--generation", "g1"], cwd=REPO, env=env, capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode != 0
    assert "study-done" in result.stderr


WP2_RUNNER = REPO / "tasks" / "20261221-ma-bull-terrain" / "wp2_run.py"


def _registry(tmp_path: Path, **changes: Any) -> Path:
    entry = {
        "id": "ma-bull-terrain-wp2-exposure",
        "kind": "exposure",
        "scope": "taiwan-price-strategy",
        "state": "viewed",
        "window": {"start": "2010-01-04", "end": "2026-10-12"},
        "source": "tasks/20261221-ma-bull-terrain/mission.md",
        **changes,
    }
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"schema_version": 1, "events": [entry]}), encoding="utf-8")
    return path


def test_wp2_needs_the_exposure_event_first(tmp_path: Path) -> None:
    assert study.require_exposure(_registry(tmp_path), "ma-bull-terrain-wp2-exposure")["kind"] == "exposure"
    with pytest.raises(SystemExit, match="no exposure event"):
        study.require_exposure(_registry(tmp_path), "another-id")
    with pytest.raises(SystemExit, match="unexpected fields"):
        study.require_exposure(_registry(tmp_path, window={"start": "2010-01-04", "end": "2026-12-21"}), "ma-bull-terrain-wp2-exposure")
    with pytest.raises(SystemExit, match="unexpected fields"):
        study.require_exposure(_registry(tmp_path, kind="pre_registration"), "ma-bull-terrain-wp2-exposure")


def test_wp1_inputs_must_carry_their_recorded_sha256(tmp_path: Path) -> None:
    path = tmp_path / "events.parquet"
    path.write_bytes(b"abc")
    digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"  # pragma: allowlist secret
    assert study.require_sha256(path, digest) == digest
    with pytest.raises(SystemExit, match="not WP1's"):
        study.require_sha256(path, "0" * 64)


def test_the_wp2_runner_cli_reads_nothing_before_the_exposure_is_registered(tmp_path: Path) -> None:
    """Until the exposure event is committed, the WP2 runner stops before reading WP1's files or any price."""
    registry = json.loads((REPO / "docs" / "en" / "research-registry.json").read_text(encoding="utf-8"))
    if any(e.get("id") == "ma-bull-terrain-wp2-exposure" for e in registry["events"]):
        pytest.skip("the exposure is registered; this guard is covered by test_wp2_needs_the_exposure_event_first")
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    command = [sys.executable, str(WP2_RUNNER), "probe", "--wp1", str(tmp_path / "missing"), "--out", str(tmp_path / "out")]
    result = subprocess.run(command, cwd=REPO, env=env, capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode != 0
    assert "no exposure event" in result.stderr
    assert not (tmp_path / "out").exists()


def test_wp2_stops_when_the_hold_is_gone_or_moved(monkeypatch: pytest.MonkeyPatch) -> None:
    held: dict[str, list[dict[str, Any]]] = {}
    monkeypatch.setattr(study.mad, "held_generations", lambda: held)
    monkeypatch.setattr(study.mad, "current_generation", lambda generation: {"generation": generation})
    monkeypatch.setattr(study.mad, "hold_generation", lambda *a, **k: pytest.fail("WP2 must not re-create the hold"))
    with pytest.raises(SystemExit, match="does not re-create"):
        study.require_held("g1")
    held["g2"] = [{"holder": study.HOLDER}]
    with pytest.raises(SystemExit, match="does not re-create"):
        study.require_held("g1")
    held.clear()
    held["g1"] = [{"holder": study.HOLDER}]
    study.require_held("g1")


def _wp2_runner() -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location("ma_bull_terrain_wp2_run", WP2_RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_wp2_full_scores_only_the_whole_wp1_population() -> None:
    import pandas as pd

    runner = _wp2_runner()
    codes = [f"{i:04d}" for i in range(runner.WP1_UNIVERSE)]
    events = pd.DataFrame({"unknown_reason": [None] * runner.WP1_MAIN_SAMPLE + ["group_unknown"] * 5})
    runner.require_full_sample(codes, events)
    runner.require_full_sample(codes, events, runner.WP1_MAIN_SAMPLE)
    with pytest.raises(SystemExit, match="whole WP1 population"):
        runner.require_full_sample(codes[:20], events)
    with pytest.raises(SystemExit, match="whole WP1 population"):
        runner.require_full_sample(codes, events.iloc[100:])
    with pytest.raises(AssertionError, match="labelled"):
        runner.require_full_sample(codes, events, runner.WP1_MAIN_SAMPLE - 1)


def test_wp2_reads_stage_a_files_with_empty_stocks(tmp_path: Path) -> None:
    import pandas as pd

    from research_core import ma_bull_terrain_wp2_v1 as wp2

    runner = _wp2_runner()
    wp2.empty_outcomes(["code", "t0"]).to_parquet(tmp_path / "0001.parquet", index=False)
    pd.DataFrame({"code": ["0002"], "t0": [5], **{c: [0] for c in wp2.OUTCOME_COLUMNS}}).to_parquet(tmp_path / "0002.parquet", index=False)
    events = runner._read_outcomes(tmp_path, ["0001", "0002"])  # noqa: SLF001
    assert events["code"].tolist() == ["0002"]
