"""The steps of a new study that counts first and reads outcomes later, under the results-only hash rule.

`docs/en/artifact-integrity.md` section 0 is the rule; `docs/en/templates/study-runbook.md` is the matching runbook.
What protects a preregistered comparison is the order (registered, counted, exposure committed, unknown rate within
the limit, only then compared) and that all steps are about the same study and the same rows. Neither needs a file hash:

- `merged_commits`: the registration and the reviewed programs are the merged ones, by Git;
- `start_step` / `finish_step` / `read_steps`: each step leaves a small `step.json` saying which study, run, data
  generation and cutoff it is about and what its tables look like; the next step compares those meanings;
- the counts' `planned` table: every row the comparisons are about (comparison, side, the study's own key, weight).
  It is the denominator, fixed before any outcome;
- `open_outcomes`: gives the `OutcomePermit` that a study's label function asks for, once this run's exposure event is
  committed and its finished counts left a main comparison open;
- `comparable_labels`: the only way from labels to scoring; the labels must cover exactly the planned rows, and the
  unknown rate is worked out from them, per side, with the planned weights.

A step that is missing, incomplete or about another run is redone in a new folder (`RedoStep`); it does not end the
study. If the generation is gone before the labels are finished, start again from the counts on the current one, as a
new run with its own exposure event: generations are never mixed, and an earlier exposure stays recorded.
Final results get their SHA-256 once, from `run_receipt.write_run_receipt`.

It fits comparisons with fixed sides whose rows are known from the counts. Another design keeps the same guards in its
own runner, still without hashes between steps.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pandas as pd

from research_core.evidence import read_json, validate_registry
from research_core.run_receipt import REPO_ROOT, code_identity

REGISTRY = "docs/en/research-registry.json"
STEP_FILE = "step.json"
COUNTS, LABELS, PLANNED = "counts", "labels", "planned"
SAME = ("task", "definition", "run_id", "generation", "cutoff")  # what every step of one comparison shares


class StudyStop(SystemExit):
    """A condition of the registration does not hold; nothing further may be read."""


class RedoStep(StudyStop):
    """A step's working files are missing, incomplete or about something else: run that step again, in a new folder."""


@dataclass(frozen=True)
class Study:
    """What the registration fixes; one constant per study."""

    task: str
    definition: str  # a new version whenever the registration changes what is counted
    registration: str  # repository path of the mission
    counting: tuple[str, ...]  # repository paths of the reviewed code that decides the counts
    labelling: tuple[str, ...]  # ... and of the code that decides the labels
    programs: tuple[str, ...]  # the reviewed code that compares the labels; may be empty while the study only counts
    comparisons: tuple[str, ...]  # the main comparisons
    window: Mapping[str, str]
    cutoff: str
    sides: tuple[str, ...] = ("control", "event")
    scope: str = "taiwan-price-strategy"
    unknown_limit: float = 0.10


@dataclass(frozen=True)
class Step:
    """One finished step: what it is about, and its tables."""

    folder: Path
    name: str
    commit: str
    about: Mapping[str, Any]
    tables: Mapping[str, Mapping[str, Any]]
    closed: Mapping[str, str]  # comparison -> why the counts closed it

    def table(self, name: str) -> pd.DataFrame:
        """The saved table; its row count and unique key must still be what the step recorded."""
        want = self.tables.get(name)
        if want is None:
            raise RedoStep(f"step {self.name} has no table {name}; run that step again")
        try:
            frame = pd.read_parquet(self.folder / f"{name}.parquet")
        except (OSError, ValueError) as error:  # missing, cut short or not a parquet file
            raise RedoStep(f"{self.name}/{name} cannot be read ({type(error).__name__}); run that step again") from error
        _check_key(frame, want["key"], f"{self.name}/{name}")
        if len(frame) != want["rows"]:
            raise RedoStep(f"{self.name}/{name} has {len(frame)} rows, the step wrote {want['rows']}; run that step again")
        return frame


@dataclass(frozen=True)
class OutcomePermit:
    """Leave to read outcomes for the `planned` rows of `comparisons`; made by `open_outcomes` only."""

    study: Study
    about: Mapping[str, Any]
    comparisons: tuple[str, ...]
    planned: pd.DataFrame
    key: tuple[str, ...]
    root: Path


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", check=True, timeout=120).stdout.strip()


def _check_key(frame: pd.DataFrame, key: Sequence[str], label: str) -> None:
    if missing := [column for column in key if column not in frame]:
        raise RedoStep(f"{label} has no column {missing}; run that step again")
    if frame[list(key)].isna().to_numpy().any() or frame.duplicated(list(key)).any():
        raise RedoStep(f"{label}: {list(key)} is not a unique key; run that step again")


def merged_commits(study: Study, root: Path = REPO_ROOT, *, fetch: bool = True) -> dict[str, str]:
    """Stop unless the registration and programs are merged, in HEAD and unchanged by this branch; their commits."""
    if code_identity(root)["dirty"]:
        raise StudyStop("the checkout has uncommitted changes to tracked files; run from a clean commit")
    if fetch:
        _git(root, "fetch", "origin", "main")
    commits: dict[str, str] = {}
    for path in (study.registration, *study.counting, *study.labelling, *study.programs):
        if not _git(root, "ls-tree", "origin/main", "--", path):
            raise StudyStop(f"origin/main has no {path}: its pull request is not merged yet")
        commits[path] = _git(root, "log", "-1", "--format=%H", "origin/main", "--", path)
        if subprocess.run(["git", "merge-base", "--is-ancestor", commits[path], "HEAD"], cwd=root, check=False, capture_output=True, timeout=30).returncode:
            raise StudyStop(f"HEAD does not contain the merged {path}; start from the latest origin/main")
    if changed := _git(root, "diff", "--name-only", "origin/main...HEAD", "--", *commits).splitlines():
        raise StudyStop(f"this branch changed the registration or a reviewed program: {changed}")
    return commits


# --- steps ------------------------------------------------------------------------------------------------------------


def about(study: Study, *, run_id: str, generation: str) -> dict[str, Any]:
    """What a step is about. Choose `run_id` once, at the counts; the labels take `OutcomePermit.about`."""
    return {"task": study.task, "definition": study.definition, "run_id": run_id, "generation": generation, "cutoff": study.cutoff}


def start_step(folder: Path, name: str, identity: Mapping[str, Any], *, commit: str) -> None:
    """Label an empty folder with what it is for, or resume an unfinished one with exactly the same label.

    `commit` is the clean `HEAD` that runs the step: later steps compare the registration and the step's code with it.
    """
    path, record = folder / STEP_FILE, {"step": name, "state": "running", "commit": commit, **identity}
    if path.is_file():
        stored = _record(folder)
        if differs := sorted(key for key, value in record.items() if stored.get(key) != value):
            raise RedoStep(f"cannot resume {folder}: {differs} differ; use a new folder")
        return
    if folder.is_dir() and any(folder.iterdir()):
        raise RedoStep(f"{folder} has files but no {STEP_FILE}; use a new folder")
    folder.mkdir(parents=True, exist_ok=True)
    _write(path, record)


def finish_step(folder: Path, tables: Mapping[str, tuple[pd.DataFrame, Sequence[str]]], *, closed: Mapping[str, str] | None = None) -> None:
    """Save the step's tables (`name -> (frame, unique key)`) and mark it done: once, and last, so a half step never reads as done."""
    record = _record(folder)
    if record.get("state") != "running":
        raise RedoStep(f"{folder} is already finished; a rerun needs a new folder")
    for name, (frame, key) in tables.items():
        _check_key(frame, key, name)
    for name, (frame, _) in tables.items():
        temporary = folder / f"{name}.parquet.partial"
        frame.to_parquet(temporary, compression="zstd", index=False)
        temporary.replace(folder / f"{name}.parquet")
    described = {name: {"rows": len(frame), "key": list(key)} for name, (frame, key) in tables.items()}
    _write(folder / STEP_FILE, {**record, "state": "done", "tables": described, "closed": dict(closed or {})})


def read_steps(study: Study, folders: Mapping[str, Path]) -> dict[str, Step]:
    """The finished steps in `folders` (`name -> folder`), all about one run of this study on one generation and cutoff."""
    steps: dict[str, Step] = {}
    for name, folder in folders.items():
        record = _record(folder)
        if record.get("step") != name or record.get("state") != "done":
            raise RedoStep(f"{folder} is not a finished step {name}; run that step again")
        try:
            step = Step(folder, name, record["commit"], {key: record[key] for key in SAME}, record["tables"], record["closed"])
            whole = isinstance(step.closed, dict) and all({"rows", "key"} <= set(table) for table in step.tables.values())
        except (KeyError, TypeError, AttributeError) as error:
            raise RedoStep(f"{folder / STEP_FILE} is incomplete ({error}); run that step again") from error
        if not whole:
            raise RedoStep(f"{folder / STEP_FILE} is incomplete; run that step again")
        _require_about(study, step)
        if steps and step.about != (first := next(iter(steps.values()))).about:
            raise RedoStep(f"steps {first.name} and {name} differ in {[key for key in SAME if step.about[key] != first.about[key]]}; redo the later step")
        steps[name] = step
    return steps


# --- the order: counted, exposed, known enough, compared --------------------------------------------------------------


def exposure_event(study: Study, identity: Mapping[str, Any], *, recorded_on: str, note: str) -> dict[str, Any]:
    """The registry event of one run, to commit before its first outcome. `note`: the rules fixed and what was already seen."""
    return {
        "id": f"{study.task}-exposure-{identity['run_id']}", "kind": "exposure", "scope": study.scope, "state": "viewed", "window": dict(study.window),
        "recorded_on": recorded_on, "source": study.registration, "run": {key: identity[key] for key in SAME}, "note": note,
    }  # fmt: skip


def open_outcomes(study: Study, counts: Step, root: Path = REPO_ROOT, *, fetch: bool = True) -> OutcomePermit:
    """Leave to read outcomes, after checking that

    - the study names the program that will compare the labels: until that is reviewed, no outcome is opened;
    - the registration and programs are merged, and the registration and counting code are still what these counts ran;
    - the counts are this study's, whole, and plan every side of each comparison they left open;
    - the exposure event of this very run is committed.
    """
    if not study.programs:
        raise StudyStop("this study names no comparison program yet; review and merge it before any outcome is read")
    merged_commits(study, root, fetch=fetch)  # also refuses an exposure that is written but not committed
    _require_about(study, counts)
    if counts.name != COUNTS or set(counts.closed) - set(study.comparisons):
        raise StudyStop("outcomes open on finished counts, whose `closed` names only the main comparisons")
    _require_same_code(root, counts, (study.registration, *study.counting))
    tables = {name: counts.table(name) for name in counts.tables}  # every table of the counts is there and whole
    if PLANNED not in tables:
        raise RedoStep(f"the counts have no {PLANNED} table; count again")
    comparisons = tuple(name for name in study.comparisons if name not in counts.closed)
    if not comparisons:
        raise StudyStop(f"the counts closed every main comparison: {dict(counts.closed)}")
    planned = _planned(study, tables[PLANNED], comparisons)
    if problem := _exposure_problem(study, counts.about, read_json(root / REGISTRY)):
        raise StudyStop(f"{problem}; commit it before any outcome of this run is read")
    return OutcomePermit(study, counts.about, comparisons, planned, tuple(counts.tables[PLANNED]["key"]), root)


def unknown_rates(permit: OutcomePermit, labels: pd.DataFrame) -> list[dict[str, Any]]:
    """Planned rows, unknown rows, weighted unknown rate and reasons, per open comparison and side; reads no outcome.

    `labels` has the planned key and `unknown_reason` (null = known) and must cover the planned rows exactly, so a row
    that could not be labelled is reported as unknown, never left out. Sides are kept apart, because a poor control
    side must not hide behind a clean event side.
    """
    return _rates(_covered(permit, labels))


def _rates(covered: pd.DataFrame) -> list[dict[str, Any]]:
    rates: list[dict[str, Any]] = []
    for group, part in covered.groupby(["comparison", "side"], sort=True):
        name, side = cast(tuple[Any, Any], group)
        unknown = part["unknown_reason"].notna()
        rate = float(part.loc[unknown, "weight"].sum() / part["weight"].sum())
        reasons = {str(reason): int(count) for reason, count in cast(pd.Series, part["unknown_reason"]).value_counts().items()}
        rates.append({"comparison": str(name), "side": str(side), "rows": len(part), "unknown": int(unknown.sum()), "rate": rate, "reasons": reasons})
    return rates


def comparable_labels(permit: OutcomePermit, labels: Step) -> pd.DataFrame:
    """Every planned row of the open comparisons with its label and planned `weight`, unknown ones included.

    The labels must come from a commit that already held this run's exposure event, with the registration and labelling
    code still in `HEAD`. Stops while any side is over the registered limit: by default none of the comparisons is scored until the cause is
    known. A registration that lets one go on alone says how in its own runner; doing so afterwards is an amendment.
    """
    if labels.name != LABELS or labels.about != permit.about:
        raise RedoStep("these labels are not from the run whose outcomes were opened; label again")
    _require_same_code(permit.root, labels, (permit.study.registration, *permit.study.labelling))
    if problem := _exposure_problem(permit.study, labels.about, json.loads(_git(permit.root, "show", f"{labels.commit}:{REGISTRY}"))):
        raise RedoStep(f"the labels were made at {labels.commit[:12]}, before the exposure was committed ({problem}); label again")
    covered = _covered(permit, labels.table(LABELS))
    over = {f"{r['comparison']}/{r['side']}": round(r["rate"], 4) for r in _rates(covered) if r["rate"] > permit.study.unknown_limit}
    if over:
        raise StudyStop(f"unknown rate over {permit.study.unknown_limit:.0%}: {over}; report the reasons, compare nothing")
    return covered


# --- helpers ----------------------------------------------------------------------------------------------------------


def _require_about(study: Study, step: Step) -> None:
    want = {"task": study.task, "definition": study.definition, "cutoff": study.cutoff}
    if wrong := {key: step.about[key] for key, value in want.items() if step.about[key] != value}:
        raise RedoStep(f"step {step.name} is about {wrong}, this study is {want}; run that step again")
    if empty := [key for key in ("run_id", "generation") if not step.about[key]]:
        raise RedoStep(f"step {step.name} names no {empty}; run that step again")


def _require_same_code(root: Path, step: Step, paths: Sequence[str]) -> None:
    """The step ran the registration and code that `HEAD` has now; unrelated commits in between do not matter."""
    found = subprocess.run(["git", "diff", "--name-only", step.commit, "HEAD", "--", *paths], cwd=root, check=False, capture_output=True, text=True, timeout=60)
    if found.returncode:
        raise RedoStep(f"commit {step.commit[:12]} of step {step.name} is unknown here; run that step again")
    if changed := found.stdout.splitlines():
        raise RedoStep(f"{changed} changed since step {step.name} ran at {step.commit[:12]}; run that step again")


def _exposure_problem(study: Study, identity: Mapping[str, Any], registry: Any) -> str | None:
    want = exposure_event(study, identity, recorded_on="", note="")
    found = next((event for event in validate_registry(registry)["events"] if event["id"] == want["id"]), None)
    if found is None:
        return f"no exposure event {want['id']}"
    wrong = sorted(key for key, value in want.items() if key not in ("recorded_on", "note") and found.get(key) != value)
    return f"exposure event {want['id']}: {wrong} differ from the registration or this run" if wrong else None


def _planned(study: Study, planned: pd.DataFrame, comparisons: Sequence[str]) -> pd.DataFrame:
    """The planned rows of the open comparisons; each has every registered side and positive finite weights."""
    if missing := [column for column in ("comparison", "side", "weight") if column not in planned]:
        raise RedoStep(f"{PLANNED} has no column {missing}; count again")
    rows = cast(pd.DataFrame, planned.loc[planned["comparison"].isin(list(comparisons))].reset_index(drop=True))
    want = {(name, side) for name in comparisons for side in study.sides}
    have = set(zip(rows["comparison"], rows["side"], strict=True))
    if have != want:
        raise RedoStep(
            f"{PLANNED}: sides without rows {sorted(want - have)}, unregistered {sorted(map(str, have - want))}; close the comparison or count again"
        )
    weight = cast(pd.Series, pd.to_numeric(rows["weight"], errors="coerce"))
    if not (weight.gt(0) & weight.lt(float("inf"))).to_numpy().all():
        raise RedoStep(f"{PLANNED}: every weight must be positive and finite; count again")
    return rows


def _covered(permit: OutcomePermit, labels: pd.DataFrame) -> pd.DataFrame:
    """The planned rows with their labels; stops unless `labels` has exactly those rows."""
    key = list(permit.key)
    if missing := [column for column in (*key, "unknown_reason") if column not in labels]:
        raise RedoStep(f"the labels have no column {missing}; label again")
    if clash := [column for column in permit.planned if column not in key and column in labels]:
        raise RedoStep(f"the labels repeat the planned columns {clash}; label again without them")
    _check_key(labels, key, LABELS)
    try:
        joined = permit.planned.merge(labels, on=key, how="outer", indicator=True, validate="one_to_one")
    except ValueError as error:  # key columns of different types
        raise RedoStep(f"the labels' key does not match the planned rows ({error}); label again") from error
    lost, extra = int(joined["_merge"].eq("left_only").sum()), int(joined["_merge"].eq("right_only").sum())
    if lost or extra:
        raise RedoStep(f"the labels miss {lost} planned rows and have {extra} that were not planned; label again")
    return joined.drop(columns="_merge")


def _record(folder: Path) -> dict[str, Any]:
    path = folder / STEP_FILE
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise RedoStep(f"{folder} is not a finished step: no {STEP_FILE}; run that step again") from error
    except ValueError as error:
        raise RedoStep(f"{path} is damaged; run that step again") from error
    if not isinstance(value, dict):
        raise RedoStep(f"{path} is damaged; run that step again")
    return value


def _write(path: Path, payload: Mapping[str, Any]) -> None:
    temporary = path.with_name(path.name + ".partial")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)
