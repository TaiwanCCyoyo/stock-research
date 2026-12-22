"""Run-identity and generation-pin rules of the WP1 runner; no market data is read."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

RUNNER = Path(__file__).resolve().parents[2] / "tasks" / "20261221-ma-bull-terrain" / "wp1_counts.py"


def _runner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ma_bull_terrain_wp1_counts", RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wp1_run = _runner()


def _identity(**changes: Any) -> dict[str, Any]:
    base = {
        "definition": "ma-bull-terrain.v1/wp1-counts",
        "generation": "g1",
        "cutoff": "2026-10-12",
        "commit": "abc",
        "sources": {"a.py": "1"},
        "universe_sha256": "u",
        "industries_sha256": "i",
    }
    return {**base, **changes}


def test_a_new_run_stores_its_identity_and_a_resume_must_match(tmp_path: Path) -> None:
    run = SimpleNamespace(path=tmp_path)
    wp1_run.check_resume(run, _identity())
    assert json.loads((tmp_path / wp1_run.IDENTITY_FILE).read_text(encoding="utf-8")) == _identity()
    wp1_run.check_resume(run, _identity())  # same identity resumes
    for field, value in (("generation", "g2"), ("commit", "def"), ("industries_sha256", "j"), ("sources", {"a.py": "2"})):
        with pytest.raises(SystemExit, match=field):
            wp1_run.check_resume(run, _identity(**{field: value}))


def test_stock_files_without_an_identity_are_refused(tmp_path: Path) -> None:
    (tmp_path / "stocks").mkdir()
    (tmp_path / "stocks" / "1101.parquet").write_bytes(b"")
    with pytest.raises(SystemExit, match="no identity"):
        wp1_run.check_resume(SimpleNamespace(path=tmp_path), _identity())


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
    assert wp1_run._done_codes(tmp_path, sink, "k") == {"1101"}  # noqa: SLF001
    assert wp1_run._done_codes(tmp_path, tmp_path / "none.jsonl", "k") == set()  # noqa: SLF001


def test_the_study_pins_one_generation(monkeypatch: pytest.MonkeyPatch) -> None:
    held: dict[str, list[dict[str, Any]]] = {}
    calls: list[str] = []
    monkeypatch.setattr(wp1_run, "held_generations", lambda: held)
    monkeypatch.setattr(wp1_run, "current_generation", lambda generation: {"generation": generation})
    monkeypatch.setattr(wp1_run, "hold_generation", lambda generation, **_: calls.append(generation))
    wp1_run.pin_generation("g1")
    held["g1"] = [{"holder": wp1_run.HOLDER}]
    wp1_run.pin_generation("g1")  # same generation again is fine
    assert calls == ["g1", "g1"]
    with pytest.raises(SystemExit, match="already holds"):
        wp1_run.pin_generation("g2")
    held["g0"] = [{"holder": "someone-else"}]
    wp1_run.pin_generation("g1")


def test_release_needs_the_flag_and_the_held_generation(monkeypatch: pytest.MonkeyPatch) -> None:
    released: list[str] = []
    monkeypatch.setattr(wp1_run, "held_generations", lambda: {"g1": [{"holder": wp1_run.HOLDER}]})

    def release(holder: str) -> dict[str, str]:
        released.append(holder)
        return {"holder": holder}

    monkeypatch.setattr(wp1_run, "release_generation", release)
    with pytest.raises(SystemExit, match="study-done"):
        wp1_run.run_release(SimpleNamespace(generation="g1", study_done=False))
    with pytest.raises(SystemExit, match="nothing released"):
        wp1_run.run_release(SimpleNamespace(generation="g2", study_done=True))
    assert released == []
    wp1_run.run_release(SimpleNamespace(generation="g1", study_done=True))
    assert released == [wp1_run.HOLDER]
