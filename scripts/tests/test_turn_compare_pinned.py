"""The turn-comparison loader isolates each run's unpacked code and cleans only its own directory."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

PINNED = Path(__file__).resolve().parents[2] / "tasks/20261105-pattern-stops-high-multiples/evidence/turn-compare/pinned.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("turn_compare_pinned_under_test", PINNED)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_unpack(sha: str, path: str, run: Path) -> Path:
    """Stand-in for git archive: a tree whose file names the commit."""
    done = run / sha[:8]
    target = done / path
    target.mkdir(parents=True)
    (target / "marker.txt").write_text(sha, encoding="utf-8")
    return done


def test_second_run_keeps_first_runs_files(tmp_path: Path) -> None:
    pinned = _load()
    base = tmp_path / "pinned"
    run_a, entries_a = pinned.prepare(base, _fake_unpack)
    leftover = base / "interrupted-run" / "partial.txt"  # a run that stopped half-way, kept for debugging
    leftover.parent.mkdir()
    leftover.write_text("partial", encoding="utf-8")

    run_b, entries_b = pinned.prepare(base, _fake_unpack)

    assert run_a != run_b
    assert set(entries_a).isdisjoint(entries_b)
    assert len(list(run_a.rglob("marker.txt"))) == 2
    assert leftover.is_file()

    pinned.cleanup(run_b, base)
    assert not run_b.exists()
    assert run_a.is_dir() and leftover.is_file()


def test_cleanup_refuses_paths_outside_base(tmp_path: Path) -> None:
    pinned = _load()
    base = tmp_path / "pinned"
    base.mkdir()
    other = tmp_path / "user-data"
    other.mkdir()
    with pytest.raises(ValueError):
        pinned.cleanup(other, base)
    assert other.is_dir()
