"""Counter-examples for `research_core.study_steps_v1` on synthetic data and throwaway repositories; no market data."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from research_core import study_steps_v1 as steps

TASK = "20991231-synthetic"
MISSION, COUNTING, LABELLING, PROGRAM = (f"tasks/{TASK}/{name}" for name in ("mission.md", "count.py", "label.py", "score.py"))
STUDY = steps.Study(
    task=TASK, definition="synthetic.v1", registration=MISSION, counting=(COUNTING,), labelling=(LABELLING,), programs=(PROGRAM,), comparisons=("P1", "P2"),
    window={"start": "2011-01-03", "end": "2026-10-12"}, cutoff="2026-10-12",
)  # fmt: skip
ABOUT = steps.about(STUDY, run_id="synthetic-1", generation="g1")
AGAIN = steps.about(STUDY, run_id="synthetic-2", generation="g2")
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


def exposure(about: dict[str, Any]) -> dict[str, Any]:
    return steps.exposure_event(STUDY, about, recorded_on="2099-12-31", note="synthetic")


EXPOSURE = exposure(ABOUT)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """The registration and the programs are merged; the task branch has committed the exposure of run synthetic-1."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "task")
    commit(root, {MISSION: "m", COUNTING: "n", LABELLING: "l", PROGRAM: "p", steps.REGISTRY: registry()}, merge=True)
    commit(root, {steps.REGISTRY: registry(EXPOSURE)})
    return root


def planned_rows(comparisons: tuple[str, ...] = ("P1", "P2")) -> pd.DataFrame:
    rows = [
        {"comparison": name, "side": side, "code": "1101", "t": t, "weight": 1.0} for name in comparisons for side in ("control", "event") for t in range(20)
    ]
    return pd.DataFrame(rows)


def label_rows(*, unknown_controls: int = 0, comparisons: tuple[str, ...] = ("P1", "P2")) -> pd.DataFrame:
    frame = planned_rows(comparisons).drop(columns="weight").assign(up_first=True)
    unknown = frame["side"].eq("control") & frame["t"].lt(unknown_controls)
    return frame.assign(unknown_reason=unknown.map({True: "price_gap", False: None}))


def counts(root: Path, folder: Path, about: dict[str, Any] = ABOUT, closed: dict[str, str] | None = None, planned: pd.DataFrame | None = None) -> Path:
    steps.start_step(folder, steps.COUNTS, about, commit=git(root, "rev-parse", "HEAD"))
    events = pd.DataFrame({"code": ["1101", "1102"], "t": [5, 9]})
    tables = {"events": (events, ["code", "t"]), steps.PLANNED: (planned_rows() if planned is None else planned, KEY)}
    steps.finish_step(folder, tables, closed=closed)
    return folder


def labelled(root: Path, folder: Path, frame: pd.DataFrame, about: dict[str, Any] = ABOUT) -> steps.Step:
    steps.start_step(folder, steps.LABELS, about, commit=git(root, "rev-parse", "HEAD"))
    steps.finish_step(folder, {steps.LABELS: (frame, KEY)})
    return steps.read_steps(STUDY, {steps.LABELS: folder})[steps.LABELS]


def opened(root: Path, folder: Path, study: steps.Study = STUDY) -> steps.OutcomePermit:
    return steps.open_outcomes(study, steps.read_steps(study, {steps.COUNTS: folder})[steps.COUNTS], root, fetch=False)


def permit(root: Path, folder: Path, **kwargs: Any) -> steps.OutcomePermit:
    return opened(root, counts(root, folder, **kwargs))


# --- the order --------------------------------------------------------------------------------------------------------


def test_registered_counted_exposed_and_known_enough_gives_the_labels(repo: Path, tmp_path: Path) -> None:
    """2 of 20 is the limit; the unknown rows stay in, with their reason and weight, so nobody rebuilds the denominator."""
    allowed = permit(repo, tmp_path / "counts")
    assert allowed.comparisons == ("P1", "P2")
    frame = steps.comparable_labels(allowed, labelled(repo, tmp_path / "labels", label_rows(unknown_controls=2)))
    assert len(frame) == 80
    assert int(frame["unknown_reason"].notna().sum()) == 4
    assert float(frame["weight"].sum()) == 80


def test_no_file_hash_is_written_between_steps(repo: Path, tmp_path: Path) -> None:
    permit(repo, tmp_path / "counts")
    labelled(repo, tmp_path / "labels", label_rows())
    for folder in ("counts", "labels"):
        text = (tmp_path / folder / steps.STEP_FILE).read_text(encoding="utf-8")
        assert "sha256" not in text and "digest" not in text


@pytest.mark.parametrize("missing", [MISSION, COUNTING, LABELLING, PROGRAM])
def test_an_unmerged_registration_or_program_opens_nothing(tmp_path: Path, missing: str) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "task")
    commit(root, {name: "x" for name in (MISSION, COUNTING, LABELLING, PROGRAM) if name != missing}, merge=True)
    commit(root, {missing: "x", steps.REGISTRY: registry(EXPOSURE)})
    with pytest.raises(steps.StudyStop, match="not merged yet"):
        permit(root, tmp_path / "counts")


def test_a_study_without_a_reviewed_comparison_program_only_counts(repo: Path, tmp_path: Path) -> None:
    """Everything else is in place: merged registration, finished counts, committed exposure."""
    folder = counts(repo, tmp_path / "counts")
    counting_only = replace(STUDY, programs=())
    assert steps.read_steps(counting_only, {steps.COUNTS: folder}) and steps.merged_commits(counting_only, repo, fetch=False)
    with pytest.raises(steps.StudyStop, match="no comparison program"):
        opened(repo, folder, counting_only)
    commit(repo, {"tasks/late.py": "not merged"})
    with pytest.raises(steps.StudyStop, match="not merged yet"):
        opened(repo, folder, replace(STUDY, programs=("tasks/late.py",)))
    assert opened(repo, folder).comparisons == ("P1", "P2")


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


def test_a_missing_or_uncommitted_exposure_opens_nothing(repo: Path, tmp_path: Path) -> None:
    folder = counts(repo, tmp_path / "counts")
    commit(repo, {steps.REGISTRY: registry()})
    with pytest.raises(steps.StudyStop, match="no exposure event"):
        opened(repo, folder)
    (repo / steps.REGISTRY).write_text(registry(EXPOSURE), encoding="utf-8")
    with pytest.raises(steps.StudyStop, match="uncommitted"):
        opened(repo, folder)


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"window": {"start": "2015-01-01", "end": "2026-10-12"}}, "window"),
        ({"run": {**ABOUT, "generation": "g2"}}, "run"),
        ({"run": {**ABOUT, "cutoff": "2026-12-01"}}, "run"),
        ({"run": None}, "run"),
    ],
)
def test_an_exposure_that_says_something_else_opens_nothing(repo: Path, tmp_path: Path, change: dict[str, Any], field: str) -> None:
    commit(repo, {steps.REGISTRY: registry({**EXPOSURE, **change})})
    with pytest.raises(steps.StudyStop, match=rf"\['{field}'\] differ"):
        permit(repo, tmp_path / "counts")


def test_a_comparison_the_counts_closed_is_never_opened(repo: Path, tmp_path: Path) -> None:
    allowed = permit(repo, tmp_path / "one", closed={"P2": "fewer than 300 events"})
    assert allowed.comparisons == ("P1",)
    with pytest.raises(steps.RedoStep, match="40 that were not planned"):
        steps.comparable_labels(allowed, labelled(repo, tmp_path / "labels", label_rows()))
    with pytest.raises(steps.StudyStop, match="closed every main comparison"):
        permit(repo, tmp_path / "both", closed={"P1": "few", "P2": "few"})
    with pytest.raises(steps.StudyStop, match="names only the main comparisons"):
        permit(repo, tmp_path / "typo", closed={"P3": "few"})


def test_too_many_unknown_on_one_side_stops_every_comparison(repo: Path, tmp_path: Path) -> None:
    """3 of 20 controls is 15%, although only 7.5% of all rows; and P1 alone is not scored either."""
    allowed = permit(repo, tmp_path / "counts")
    frame = pd.concat([label_rows(comparisons=("P1",)), label_rows(unknown_controls=3, comparisons=("P2",))])
    with pytest.raises(steps.StudyStop, match=r"P2/control': 0\.15"):
        steps.comparable_labels(allowed, labelled(repo, tmp_path / "labels", frame))
    rates = {(r["comparison"], r["side"]): r for r in steps.unknown_rates(allowed, frame)}
    assert rates["P2", "control"]["reasons"] == {"price_gap": 3} and rates["P1", "control"]["unknown"] == 0
    assert all("up" not in key for r in rates.values() for key in r)


# --- the counts that open the outcomes --------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["events", steps.PLANNED])
def test_counts_whose_tables_are_gone_open_nothing(repo: Path, tmp_path: Path, name: str) -> None:
    folder = counts(repo, tmp_path / "counts")
    (folder / f"{name}.parquet").unlink()
    with pytest.raises(steps.RedoStep, match=f"counts/{name} cannot be read"):
        opened(repo, folder)


@pytest.mark.parametrize("change", [{"task": "20991231-other"}, {"definition": "synthetic.v0"}, {"cutoff": "2026-12-01"}, {"run_id": ""}, {"generation": ""}])
def test_counts_of_another_study_open_nothing_even_when_handed_over_directly(repo: Path, tmp_path: Path, change: dict[str, str]) -> None:
    step = steps.read_steps(STUDY, {steps.COUNTS: counts(repo, tmp_path / "counts")})[steps.COUNTS]
    with pytest.raises(steps.RedoStep, match=next(iter(change))):
        steps.open_outcomes(STUDY, replace(step, about={**ABOUT, **change}), repo, fetch=False)


def test_counts_of_other_counting_code_are_counted_again(repo: Path, tmp_path: Path) -> None:
    """The counts ran the old code, then a changed one was reviewed and merged; a change to the scoring program is fine."""
    folder = counts(repo, tmp_path / "counts")
    commit(repo, {PROGRAM: "p2"}, merge=True)
    assert opened(repo, folder).comparisons == ("P1", "P2")
    commit(repo, {COUNTING: "n2"}, merge=True)
    with pytest.raises(steps.RedoStep, match=r"count\.py'\] changed since step counts"):
        opened(repo, folder)
    step = steps.read_steps(STUDY, {steps.COUNTS: folder})[steps.COUNTS]
    with pytest.raises(steps.RedoStep, match="unknown here"):
        steps.open_outcomes(STUDY, replace(step, commit="0" * 40), repo, fetch=False)


def test_steps_from_before_a_changed_registration_or_labelling_are_done_again(repo: Path, tmp_path: Path) -> None:
    """Same run name and definition, but the registration or the labelling program was amended and merged afterwards."""
    folder = counts(repo, tmp_path / "counts")
    step = labelled(repo, tmp_path / "labels", label_rows())
    commit(repo, {PROGRAM: "scoring only", "unrelated.txt": "x"}, merge=True)
    assert len(steps.comparable_labels(opened(repo, folder), step)) == 80
    commit(repo, {LABELLING: "l2"}, merge=True)
    with pytest.raises(steps.RedoStep, match=r"label\.py'\] changed since step labels"):
        steps.comparable_labels(opened(repo, folder), step)
    commit(repo, {MISSION: "m2"}, merge=True)
    with pytest.raises(steps.RedoStep, match=r"mission\.md'\] changed since step counts"):
        opened(repo, folder)
    with pytest.raises(steps.RedoStep, match=r"mission\.md'\] changed since step labels"):
        steps.comparable_labels(permit(repo, tmp_path / "recounted"), step)


def test_labels_made_before_the_exposure_was_committed_are_not_scored(repo: Path, tmp_path: Path) -> None:
    commit(repo, {steps.REGISTRY: registry()})
    folder = counts(repo, tmp_path / "counts")
    early = labelled(repo, tmp_path / "early", label_rows())
    commit(repo, {steps.REGISTRY: registry({**EXPOSURE, "run": {**ABOUT, "generation": "g0"}})})
    other = labelled(repo, tmp_path / "other", label_rows())
    commit(repo, {steps.REGISTRY: registry(EXPOSURE)})
    allowed = opened(repo, folder)
    for step in (early, other):
        with pytest.raises(steps.RedoStep, match="before the exposure was committed"):
            steps.comparable_labels(allowed, step)
    assert len(steps.comparable_labels(allowed, labelled(repo, tmp_path / "labels", label_rows()))) == 80


def test_counts_must_plan_every_side_of_an_open_comparison(repo: Path, tmp_path: Path) -> None:
    rows = planned_rows()
    no_controls = rows.loc[~(rows["comparison"].eq("P2") & rows["side"].eq("control"))]
    with pytest.raises(steps.RedoStep, match=r"sides without rows \[\('P2', 'control'\)\]"):
        permit(repo, tmp_path / "a", planned=no_controls)
    assert permit(repo, tmp_path / "b", planned=no_controls, closed={"P2": "no comparable control"}).comparisons == ("P1",)
    with pytest.raises(steps.RedoStep, match="unregistered"):
        permit(repo, tmp_path / "c", planned=rows.assign(side=rows["side"].replace("event", "Event")))
    folder = tmp_path / "d"
    steps.start_step(folder, steps.COUNTS, ABOUT, commit=git(repo, "rev-parse", "HEAD"))
    steps.finish_step(folder, {"events": (pd.DataFrame({"code": ["1101"]}), ["code"])})
    with pytest.raises(steps.RedoStep, match="no planned table"):
        opened(repo, folder)


@pytest.mark.parametrize("weight", [0.0, -1.0, float("nan"), float("inf"), "x"])
def test_a_planned_weight_must_be_positive_and_finite(repo: Path, tmp_path: Path, weight: Any) -> None:
    rows = planned_rows()
    with pytest.raises(steps.RedoStep, match="positive and finite"):
        permit(repo, tmp_path / "counts", planned=rows.assign(weight=[weight] * len(rows)))
    with pytest.raises(steps.RedoStep, match="no column"):
        permit(repo, tmp_path / "none", planned=rows.drop(columns="weight"))


# --- the labels cover the planned rows --------------------------------------------------------------------------------


def test_labels_that_miss_or_add_planned_rows_are_not_scored(repo: Path, tmp_path: Path) -> None:
    allowed, whole = permit(repo, tmp_path / "counts"), label_rows()
    no_controls = whole.loc[~(whole["comparison"].eq("P1") & whole["side"].eq("control"))]
    dropped = label_rows(unknown_controls=5).loc[lambda f: f["unknown_reason"].isna()]  # the unknown left out: 0% unknown
    extra = pd.concat([whole, whole.head(1).assign(t=99)])
    cases = {"no_controls": (no_controls, "miss 20"), "dropped": (dropped, "miss 10"), "extra": (extra, "have 1 that")}
    for name, (frame, message) in cases.items():
        with pytest.raises(steps.RedoStep, match=message):
            steps.comparable_labels(allowed, labelled(repo, tmp_path / name, frame))
        with pytest.raises(steps.RedoStep, match=message):
            steps.unknown_rates(allowed, frame)


def test_labels_cannot_bring_their_own_weights_or_another_key_type(repo: Path, tmp_path: Path) -> None:
    allowed, whole = permit(repo, tmp_path / "counts"), label_rows()
    with pytest.raises(steps.RedoStep, match="repeat the planned columns"):
        steps.unknown_rates(allowed, whole.assign(weight=1.0))
    with pytest.raises(steps.RedoStep, match="key does not match"):
        steps.unknown_rates(allowed, whole.assign(code=1101))
    with pytest.raises(steps.RedoStep, match="unknown_reason"):
        steps.unknown_rates(allowed, whole.drop(columns="unknown_reason"))


def test_the_unknown_rate_uses_the_planned_weights(repo: Path, tmp_path: Path) -> None:
    """1 of 20 controls is 5% of the rows, but it carries 21 of 40 of the weight."""
    rows = planned_rows()
    allowed = permit(repo, tmp_path / "counts", planned=rows.assign(weight=[21.0 if t == 0 else 1.0 for t in rows["t"]]))
    frame = label_rows(unknown_controls=1)
    rate = next(r for r in steps.unknown_rates(allowed, frame) if r["side"] == "control")
    assert (rate["unknown"], rate["rate"]) == (1, 21 / 40)
    with pytest.raises(steps.StudyStop, match="unknown rate over"):
        steps.comparable_labels(allowed, labelled(repo, tmp_path / "labels", frame))


# --- the same study, run and generation -------------------------------------------------------------------------------


@pytest.mark.parametrize("change", [{"run_id": "synthetic-2"}, {"generation": "g2"}])
def test_steps_of_another_run_or_generation_are_not_combined(repo: Path, tmp_path: Path, change: dict[str, str]) -> None:
    allowed = permit(repo, tmp_path / "counts")
    step = labelled(repo, tmp_path / "labels", label_rows(), {**ABOUT, **change})
    with pytest.raises(steps.RedoStep, match="not from the run"):
        steps.comparable_labels(allowed, step)
    with pytest.raises(steps.RedoStep, match=next(iter(change))):
        steps.read_steps(STUDY, {steps.COUNTS: tmp_path / "counts", steps.LABELS: tmp_path / "labels"})


@pytest.mark.parametrize("change", [{"definition": "other.v1"}, {"cutoff": "2026-12-01"}])
def test_another_studys_step_is_refused(repo: Path, tmp_path: Path, change: dict[str, str]) -> None:
    folder = counts(repo, tmp_path / "counts", {**ABOUT, **change})
    with pytest.raises(steps.RedoStep, match=next(iter(change))):
        steps.read_steps(STUDY, {steps.COUNTS: folder})


def test_starting_again_on_a_new_generation_needs_its_own_exposure_and_keeps_the_old_one(repo: Path, tmp_path: Path) -> None:
    folder = counts(repo, tmp_path / "counts", AGAIN)
    with pytest.raises(steps.StudyStop, match="no exposure event 20991231-synthetic-exposure-synthetic-2"):
        opened(repo, folder)
    commit(repo, {steps.REGISTRY: registry(EXPOSURE, exposure(AGAIN))})
    assert len(steps.comparable_labels(opened(repo, folder), labelled(repo, tmp_path / "labels", label_rows(), AGAIN))) == 80


# --- lost, partial and repeated work ----------------------------------------------------------------------------------


def test_missing_or_partial_working_files_ask_for_that_step_again(repo: Path, tmp_path: Path) -> None:
    with pytest.raises(steps.RedoStep, match="not a finished step"):
        steps.read_steps(STUDY, {steps.COUNTS: tmp_path / "nowhere"})
    steps.start_step(tmp_path / "half", steps.COUNTS, ABOUT, commit="c")
    with pytest.raises(steps.RedoStep, match="not a finished step"):
        steps.read_steps(STUDY, {steps.COUNTS: tmp_path / "half"})
    step = steps.read_steps(STUDY, {steps.COUNTS: counts(repo, tmp_path / "counts")})[steps.COUNTS]
    assert len(step.table("events")) == 2
    path = tmp_path / "counts" / "events.parquet"
    whole = path.read_bytes()
    pd.read_parquet(path).head(1).to_parquet(path, index=False)
    with pytest.raises(steps.RedoStep, match="1 rows, the step wrote 2"):
        step.table("events")
    for broken in (whole[: len(whole) // 2], b"", b"not a parquet file"):
        path.write_bytes(broken)
        with pytest.raises(steps.RedoStep, match="cannot be read"):
            step.table("events")
    path.unlink()
    with pytest.raises(steps.RedoStep, match="cannot be read"):
        step.table("events")
    with pytest.raises(steps.RedoStep, match="has no table other"):
        step.table("other")


@pytest.mark.parametrize("text", ["", "{", "[]", "null", "\udcff"])
def test_a_damaged_step_record_asks_for_that_step_again(repo: Path, tmp_path: Path, text: str) -> None:
    folder = counts(repo, tmp_path / "counts")
    (folder / steps.STEP_FILE).write_bytes(text.encode("utf-8", "surrogateescape"))
    with pytest.raises(steps.RedoStep, match="damaged"):
        steps.read_steps(STUDY, {steps.COUNTS: folder})
    with pytest.raises(steps.RedoStep, match="damaged"):
        steps.start_step(folder, steps.COUNTS, ABOUT, commit="c")


@pytest.mark.parametrize(
    "change", [*({name: ...} for name in (*steps.SAME, "commit", "tables", "closed")), {"tables": []}, {"tables": {"events": {}}}, {"closed": None}]
)
def test_an_incomplete_step_record_asks_for_that_step_again(repo: Path, tmp_path: Path, change: dict[str, Any]) -> None:
    """`...` = the field is missing."""
    path = counts(repo, tmp_path / "counts") / steps.STEP_FILE
    record = {key: value for key, value in {**json.loads(path.read_text(encoding="utf-8")), **change}.items() if value is not ...}
    path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(steps.RedoStep, match="incomplete"):
        steps.read_steps(STUDY, {steps.COUNTS: path.parent})


def test_a_repeated_or_empty_key_writes_nothing(tmp_path: Path) -> None:
    """The first table is fine; it is still not written when the second one is not."""
    folder, good = tmp_path / "a", pd.DataFrame({"code": ["1101"]})
    steps.start_step(folder, steps.COUNTS, ABOUT, commit="c")
    for frame in (pd.DataFrame({"code": ["1101", "1101"], "t": [5, 5]}), pd.DataFrame({"code": ["1101", None], "t": [5, 6]})):
        with pytest.raises(steps.RedoStep, match="not a unique key"):
            steps.finish_step(folder, {"good": (good, ["code"]), "events": (frame, ["code", "t"])})
    assert [path.name for path in folder.iterdir()] == [steps.STEP_FILE]
    with pytest.raises(steps.RedoStep, match="not a finished step"):
        steps.read_steps(STUDY, {steps.COUNTS: folder})


def test_a_finished_step_is_never_written_again(repo: Path, tmp_path: Path) -> None:
    folder = counts(repo, tmp_path / "counts")
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    with pytest.raises(steps.RedoStep, match="already finished"):
        steps.finish_step(folder, {"events": (pd.DataFrame({"code": ["9999"], "t": [1]}), ["code", "t"])})
    with pytest.raises(steps.RedoStep, match="'state'"):
        steps.start_step(folder, steps.COUNTS, ABOUT, commit=git(repo, "rev-parse", "HEAD"))
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before


def test_a_resume_needs_the_same_label_and_a_rerun_gives_the_same_answer(repo: Path, tmp_path: Path) -> None:
    folder, head = tmp_path / "counts", git(repo, "rev-parse", "HEAD")
    steps.start_step(folder, steps.COUNTS, ABOUT, commit=head)
    for commit_id, about in (("d", ABOUT), (head, AGAIN)):
        with pytest.raises(steps.RedoStep, match="cannot resume"):
            steps.start_step(folder, steps.COUNTS, about, commit=commit_id)
    first = steps.read_steps(STUDY, {steps.COUNTS: counts(repo, folder)})[steps.COUNTS].table("events")  # resumed
    second = steps.read_steps(STUDY, {steps.COUNTS: counts(repo, tmp_path / "again")})[steps.COUNTS].table("events")
    pd.testing.assert_frame_equal(first, second)
    stray = tmp_path / "stray"
    stray.mkdir()
    (stray / "old.parquet").write_bytes(b"x")
    with pytest.raises(steps.RedoStep, match="use a new folder"):
        steps.start_step(stray, steps.COUNTS, ABOUT, commit="c")
