"""Counter-examples for `research_core.study_steps_v1` on synthetic data and throwaway repositories; no market data."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from research_core import study_steps_v1 as steps

TASK = "20991231-synthetic"
MISSION, PROGRAM = f"tasks/{TASK}/mission.md", f"tasks/{TASK}/run.py"
STUDY = steps.Study(
    task=TASK, definition="synthetic.v1", registration=MISSION, programs=(PROGRAM,), comparisons=("P1", "P2"),
    window={"start": "2011-01-03", "end": "2026-10-12"}, exposure_id="synthetic-exposure",
)  # fmt: skip
ABOUT = steps.about(STUDY, run_id="synthetic-1", generation="g1", cutoff="2026-10-12")
KEY = ["comparison", "side", "code", "t"]


def git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *identity, *args], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def commit(root: Path, files: dict[str, str], *, merge: bool = False) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-m", "x")
    if merge:
        git(root, "update-ref", "refs/remotes/origin/main", "HEAD")


def registry(*events: dict[str, Any]) -> str:
    return json.dumps({"schema_version": "research-registry.v1", "history_complete": False, "events": list(events)})


EXPOSURE = steps.exposure_event(STUDY, recorded_on="2099-12-31", note="synthetic")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """The registration and the program are merged; the task branch has committed the exposure."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "task")
    commit(root, {MISSION: "m", PROGRAM: "p", steps.REGISTRY: registry()}, merge=True)
    commit(root, {steps.REGISTRY: registry(EXPOSURE)})
    return root


def counts(folder: Path, about: dict[str, Any] = ABOUT, closed: dict[str, str] | None = None) -> Path:
    steps.start_step(folder, steps.COUNTS, about, commit="c")
    steps.finish_step(folder, {"events": (pd.DataFrame({"code": ["1101", "1102"], "t": [5, 9]}), ["code", "t"])}, closed=closed)
    return folder


def label_rows(*, unknown_controls: int = 0, comparisons: tuple[str, ...] = ("P1", "P2")) -> pd.DataFrame:
    rows = [
        {"comparison": name, "side": side, "code": "1101", "t": t, "unknown_reason": "price_gap" if side == "control" and t < unknown_controls else None}
        for name in comparisons
        for side in ("control", "event")
        for t in range(20)
    ]
    return pd.DataFrame(rows).assign(up_first=True)


def labelled(folder: Path, frame: pd.DataFrame, about: dict[str, Any] = ABOUT) -> steps.Step:
    steps.start_step(folder, steps.LABELS, about, commit="c")
    steps.finish_step(folder, {steps.LABELS: (frame, KEY)})
    return steps.read_steps(STUDY, {steps.LABELS: folder})[steps.LABELS]


def permit(root: Path, folder: Path, **kwargs: Any) -> steps.OutcomePermit:
    return steps.open_outcomes(STUDY, steps.read_steps(STUDY, {steps.COUNTS: counts(folder, **kwargs)})[steps.COUNTS], root, fetch=False)


# --- the order --------------------------------------------------------------------------------------------------------


def test_registered_counted_exposed_and_known_enough_gives_the_labels(repo: Path, tmp_path: Path) -> None:
    allowed = permit(repo, tmp_path / "counts")
    assert allowed.comparisons == ("P1", "P2")
    frame = steps.scorable_labels(allowed, labelled(tmp_path / "labels", label_rows(unknown_controls=2)))  # 2 of 20 is the limit
    assert len(frame) == 76
    assert not frame["unknown_reason"].notna().to_numpy().any()


def test_no_file_hash_is_written_between_steps(repo: Path, tmp_path: Path) -> None:
    permit(repo, tmp_path / "counts")
    labelled(tmp_path / "labels", label_rows())
    for folder in ("counts", "labels"):
        text = (tmp_path / folder / steps.STEP_FILE).read_text(encoding="utf-8")
        assert "sha256" not in text and "digest" not in text


@pytest.mark.parametrize("missing", [MISSION, PROGRAM])
def test_an_unmerged_registration_or_program_opens_nothing(tmp_path: Path, missing: str) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "task")
    commit(root, {name: "x" for name in (MISSION, PROGRAM, "other.txt") if name != missing}, merge=True)
    commit(root, {missing: "x", steps.REGISTRY: registry(EXPOSURE)})
    with pytest.raises(steps.StudyStop, match="not merged yet"):
        permit(root, tmp_path / "counts")


def test_a_branch_that_changed_the_registration_opens_nothing(repo: Path, tmp_path: Path) -> None:
    commit(repo, {MISSION: "an easier threshold"})
    with pytest.raises(steps.StudyStop, match="changed the registration"):
        permit(repo, tmp_path / "counts")


def test_a_branch_that_lacks_the_merged_program_opens_nothing(repo: Path, tmp_path: Path) -> None:
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "later", "origin/main")
    commit(repo, {PROGRAM: "p2"}, merge=True)
    git(repo, "checkout", "-q", "-B", "task", head)
    with pytest.raises(steps.StudyStop, match="does not contain the merged"):
        permit(repo, tmp_path / "counts")


def test_a_missing_uncommitted_or_different_exposure_opens_nothing(repo: Path, tmp_path: Path) -> None:
    commit(repo, {steps.REGISTRY: registry()})
    with pytest.raises(steps.StudyStop, match="no exposure event"):
        permit(repo, tmp_path / "a")
    (repo / steps.REGISTRY).write_text(registry(EXPOSURE), encoding="utf-8")
    with pytest.raises(steps.StudyStop, match="uncommitted"):
        permit(repo, tmp_path / "b")
    commit(repo, {steps.REGISTRY: registry({**EXPOSURE, "window": {"start": "2015-01-01", "end": "2026-10-12"}})})
    with pytest.raises(steps.StudyStop, match="window"):
        permit(repo, tmp_path / "c")


def test_a_comparison_the_counts_closed_is_never_opened(repo: Path, tmp_path: Path) -> None:
    allowed = permit(repo, tmp_path / "one", closed={"P2": "fewer than 300 events"})
    assert allowed.comparisons == ("P1",)
    with pytest.raises(steps.RedoStep, match="outcomes are open for"):
        steps.scorable_labels(allowed, labelled(tmp_path / "labels", label_rows()))
    with pytest.raises(steps.StudyStop, match="closed every main comparison"):
        permit(repo, tmp_path / "both", closed={"P1": "few", "P2": "few"})
    with pytest.raises(steps.StudyStop, match="names only its main comparisons"):
        permit(repo, tmp_path / "typo", closed={"P3": "few"})


def test_too_many_unknown_on_one_side_stops_every_comparison(repo: Path, tmp_path: Path) -> None:
    """3 of 20 controls is 15%, although only 7.5% of all rows; and P1 alone is not scored either."""
    allowed = permit(repo, tmp_path / "counts")
    frame = pd.concat([label_rows(comparisons=("P1",)), label_rows(unknown_controls=3, comparisons=("P2",))])
    step = labelled(tmp_path / "labels", frame)
    with pytest.raises(steps.StudyStop, match=r"P2/control': 0\.15"):
        steps.scorable_labels(allowed, step)
    rates = {(r["comparison"], r["side"]): r for r in steps.unknown_rates(allowed, frame)}
    assert rates["P2", "control"]["reasons"] == {"price_gap": 3} and rates["P1", "control"]["unknown"] == 0
    assert all("up" not in key for r in rates.values() for key in r)


# --- the same study, run and generation -------------------------------------------------------------------------------


@pytest.mark.parametrize("change", [{"run_id": "synthetic-2"}, {"generation": "g2"}, {"cutoff": "2026-12-01"}])
def test_steps_of_another_run_or_generation_are_not_combined(repo: Path, tmp_path: Path, change: dict[str, str]) -> None:
    allowed = permit(repo, tmp_path / "counts")
    step = labelled(tmp_path / "labels", label_rows(), {**ABOUT, **change})
    with pytest.raises(steps.RedoStep, match="not from the run"):
        steps.scorable_labels(allowed, step)
    with pytest.raises(steps.RedoStep, match=next(iter(change))):
        steps.read_steps(STUDY, {steps.COUNTS: tmp_path / "counts", steps.LABELS: tmp_path / "labels"})


def test_another_studys_step_is_refused(tmp_path: Path) -> None:
    folder = counts(tmp_path / "counts", {**ABOUT, "definition": "other.v1"})
    with pytest.raises(steps.RedoStep, match=r"other\.v1"):
        steps.read_steps(STUDY, {steps.COUNTS: folder})


def test_starting_again_on_a_new_generation_works_after_an_exposure(repo: Path, tmp_path: Path) -> None:
    """The old generation is gone: new counts and labels on the current one, the exposure stays as recorded."""
    again = {**ABOUT, "run_id": "synthetic-2", "generation": "g2"}
    allowed = permit(repo, tmp_path / "counts", about=again)
    assert len(steps.scorable_labels(allowed, labelled(tmp_path / "labels", label_rows(), again))) == 80


# --- lost, partial and repeated work ----------------------------------------------------------------------------------


def test_missing_or_partial_working_files_ask_for_that_step_again(tmp_path: Path) -> None:
    with pytest.raises(steps.RedoStep, match="not a finished step"):
        steps.read_steps(STUDY, {steps.COUNTS: tmp_path / "nowhere"})
    steps.start_step(tmp_path / "half", steps.COUNTS, ABOUT, commit="c")
    with pytest.raises(steps.RedoStep, match="not a finished step"):
        steps.read_steps(STUDY, {steps.COUNTS: tmp_path / "half"})
    step = steps.read_steps(STUDY, {steps.COUNTS: counts(tmp_path / "counts")})[steps.COUNTS]
    assert len(step.table("events")) == 2
    path = tmp_path / "counts" / "events.parquet"
    pd.read_parquet(path).head(1).to_parquet(path, index=False)
    with pytest.raises(steps.RedoStep, match="1 rows, the step wrote 2"):
        step.table("events")
    path.unlink()
    with pytest.raises(steps.RedoStep, match="no table events"):
        step.table("events")


def test_a_repeated_or_empty_key_is_not_a_finished_table(tmp_path: Path) -> None:
    steps.start_step(tmp_path / "a", steps.COUNTS, ABOUT, commit="c")
    for frame in (pd.DataFrame({"code": ["1101", "1101"], "t": [5, 5]}), pd.DataFrame({"code": ["1101", None], "t": [5, 6]})):
        with pytest.raises(steps.RedoStep, match="not a unique key"):
            steps.finish_step(tmp_path / "a", {"events": (frame, ["code", "t"])})
    with pytest.raises(steps.RedoStep, match="not a finished step"):
        steps.read_steps(STUDY, {steps.COUNTS: tmp_path / "a"})


def test_a_resume_needs_the_same_label_and_a_rerun_gives_the_same_answer(tmp_path: Path) -> None:
    folder = tmp_path / "counts"
    steps.start_step(folder, steps.COUNTS, ABOUT, commit="c")
    steps.start_step(folder, steps.COUNTS, ABOUT, commit="c")  # resumed
    for commit_id, about in (("d", ABOUT), ("c", {**ABOUT, "generation": "g2"})):
        with pytest.raises(steps.RedoStep, match="cannot resume"):
            steps.start_step(folder, steps.COUNTS, about, commit=commit_id)
    first = steps.read_steps(STUDY, {steps.COUNTS: counts(folder)})[steps.COUNTS].table("events")
    second = steps.read_steps(STUDY, {steps.COUNTS: counts(tmp_path / "again")})[steps.COUNTS].table("events")
    pd.testing.assert_frame_equal(first, second)
    stray = tmp_path / "stray"
    stray.mkdir()
    (stray / "old.parquet").write_bytes(b"x")
    with pytest.raises(steps.RedoStep, match="use a new folder"):
        steps.start_step(stray, steps.COUNTS, ABOUT, commit="c")
