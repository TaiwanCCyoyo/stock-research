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
