"""The steps of a new study that counts first and reads outcomes later, under the results-only hash rule.

`docs/en/artifact-integrity.md` section 0 is the rule; `docs/en/templates/study-runbook.md` is the matching runbook.
What protects a preregistered comparison is the order (registered, counted, exposure committed, unknown rate within
the limit, only then compared) and that all steps are about the same study. Neither needs a file hash:

- `merged_commits`: the registration and the reviewed programs are the merged ones, by Git;
- `start_step` / `finish_step` / `read_steps`: each step leaves a small `step.json` saying which study, run, data
  generation and cutoff it is about and what its tables look like; the next step compares those meanings;
- `open_outcomes`: gives the `OutcomePermit` that a study's label function asks for, once the exposure event is
  committed and a finished count left a main comparison open;
- `scorable_labels`: the only way from labels to scoring; works out the unknown rate from the very rows it returns.

A step that is missing, incomplete or about another run is redone (`RedoStep`); it does not end the study. If the
generation is gone before the labels are finished, start again from the counts on the current one: generations are
never mixed, and an exposure that was recorded stays recorded. Final results get their SHA-256 once, from `run_receipt.write_run_receipt`.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn, cast

import pandas as pd

from research_core.evidence import read_json, validate_registry
from research_core.run_receipt import REPO_ROOT, code_identity

REGISTRY = "docs/en/research-registry.json"
STEP_FILE = "step.json"
COUNTS, LABELS = "counts", "labels"
SAME = ("task", "definition", "run_id", "generation", "cutoff")  # what every step of one comparison shares


class StudyStop(SystemExit):
    """A condition of the registration does not hold; nothing further may be read."""


class RedoStep(StudyStop):
    """A step's working files are missing, incomplete or about another run: run that step again."""


@dataclass(frozen=True)
class Study:
    """What the registration fixes; one constant per study."""

    task: str
    definition: str
    registration: str  # repository path of the mission
    programs: tuple[str, ...]  # repository paths of the reviewed code this study runs
    comparisons: tuple[str, ...]  # the main comparisons
    window: Mapping[str, str]
    exposure_id: str
    scope: str = "taiwan-price-strategy"
    unknown_limit: float = 0.10


@dataclass(frozen=True)
class Step:
    """One finished step: what it is about, and its tables."""

    folder: Path
    name: str
    about: Mapping[str, Any]
    tables: Mapping[str, Mapping[str, Any]]
    closed: Mapping[str, str] = field(default_factory=dict)  # comparison -> why the counts closed it

    def table(self, name: str) -> pd.DataFrame:
        """The saved table; its row count and unique key must still be what the step recorded."""
        path, want = self.folder / f"{name}.parquet", self.tables.get(name)
        if want is None or not path.is_file():
            raise RedoStep(f"step {self.name} has no table {name}; run that step again")
        frame = pd.read_parquet(path)
        _check_key(frame, want["key"], f"{self.name}/{name}")
        if len(frame) != want["rows"]:
            raise RedoStep(f"{self.name}/{name} has {len(frame)} rows, the step wrote {want['rows']}; run that step again")
        return frame


@dataclass(frozen=True)
class OutcomePermit:
    """Leave to read outcomes for `comparisons`; made by `open_outcomes` only."""

    study: Study
    about: Mapping[str, Any]
    comparisons: tuple[str, ...]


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
    for path in (study.registration, *study.programs):
        if not _git(root, "ls-tree", "origin/main", "--", path):
            raise StudyStop(f"origin/main has no {path}: its pull request is not merged yet")
        commits[path] = _git(root, "log", "-1", "--format=%H", "origin/main", "--", path)
        if subprocess.run(["git", "merge-base", "--is-ancestor", commits[path], "HEAD"], cwd=root, check=False, capture_output=True, timeout=30).returncode:
            raise StudyStop(f"HEAD does not contain the merged {path}; start from the latest origin/main")
    if changed := _git(root, "diff", "--name-only", "origin/main...HEAD", "--", *commits).splitlines():
        raise StudyStop(f"this branch changed the registration or a reviewed program: {changed}")
    return commits


# --- steps ------------------------------------------------------------------------------------------------------------


def about(study: Study, *, run_id: str, generation: str, cutoff: str) -> dict[str, Any]:
    """What a step is about. Choose `run_id` once, at the counts, and pass it on to every later step."""
    return {"task": study.task, "definition": study.definition, "run_id": run_id, "generation": generation, "cutoff": cutoff}


def start_step(folder: Path, name: str, identity: Mapping[str, Any], *, commit: str) -> None:
    """Label an empty folder with what it is for, or resume one with exactly the same label."""
    path, record = folder / STEP_FILE, {"step": name, "state": "running", "commit": commit, **identity}
    if path.is_file():
        stored = json.loads(path.read_text(encoding="utf-8"))
        if differs := sorted(key for key, value in record.items() if stored.get(key) != value):
            raise RedoStep(f"cannot resume {folder}: {differs} differ; use a new folder")
        return
    if folder.is_dir() and any(folder.iterdir()):
        raise RedoStep(f"{folder} has files but no {STEP_FILE}; use a new folder")
    folder.mkdir(parents=True, exist_ok=True)
    _write(path, record)


def finish_step(folder: Path, tables: Mapping[str, tuple[pd.DataFrame, Sequence[str]]], *, closed: Mapping[str, str] | None = None) -> None:
    """Save the step's tables (`name -> (frame, unique key)`) and mark it done; written last, so a half step never reads as done."""
    path = folder / STEP_FILE
    record = json.loads(path.read_text(encoding="utf-8"))
    described = {}
    for name, (frame, key) in tables.items():
        _check_key(frame, key, name)
        temporary = folder / f"{name}.parquet.partial"
        frame.to_parquet(temporary, compression="zstd", index=False)
        temporary.replace(folder / f"{name}.parquet")
        described[name] = {"rows": len(frame), "key": list(key)}
    _write(path, {**record, "state": "done", "tables": described, "closed": dict(closed or {})})


def read_steps(study: Study, folders: Mapping[str, Path]) -> dict[str, Step]:
    """The finished steps in `folders` (`name -> folder`), all about one run of this study on one generation and cutoff."""
    steps: dict[str, Step] = {}
    for name, folder in folders.items():
        path = folder / STEP_FILE
        record = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if record.get("step") != name or record.get("state") != "done":
            raise RedoStep(f"{folder} is not a finished step {name}; run that step again")
        same = {key: record.get(key) for key in SAME}
        if (same["task"], same["definition"]) != (study.task, study.definition):
            raise RedoStep(f"step {name} is about {same['task']} / {same['definition']}, not {study.task} / {study.definition}")
        if steps and same != (first := next(iter(steps.values()))).about:
            raise RedoStep(f"steps {first.name} and {name} differ in {[key for key in SAME if same[key] != first.about[key]]}; redo the later step")
        steps[name] = Step(folder, name, same, record["tables"], record["closed"])
    return steps


# --- the order: counted, exposed, known enough, compared --------------------------------------------------------------


def exposure_event(study: Study, *, recorded_on: str, note: str) -> dict[str, Any]:
    """The registry event to commit before the first outcome is read. `note` says what is fixed and what was already seen."""
    return {
        "id": study.exposure_id, "kind": "exposure", "scope": study.scope, "state": "viewed", "window": dict(study.window),
        "recorded_on": recorded_on, "source": study.registration, "note": note,
    }  # fmt: skip


def open_outcomes(study: Study, counts: Step, root: Path = REPO_ROOT, *, fetch: bool = True) -> OutcomePermit:
    """Leave to read outcomes: everything merged, the exposure committed, and a comparison the counts left open."""
    merged_commits(study, root, fetch=fetch)  # also refuses an exposure that is written but not committed
    if counts.name != COUNTS or set(counts.closed) - set(study.comparisons):
        raise StudyStop("outcomes open on this study's finished counts, whose `closed` names only its main comparisons")
    events = validate_registry(read_json(root / REGISTRY))["events"]
    found = next((event for event in events if event["id"] == study.exposure_id), None)
    if found is None:
        raise StudyStop(f"no exposure event {study.exposure_id}; commit it before any outcome is read")
    want = exposure_event(study, recorded_on=found["recorded_on"], note=found["note"])
    if wrong := sorted(key for key, value in want.items() if found.get(key) != value):
        raise StudyStop(f"exposure event {study.exposure_id}: {wrong} differ from the registration")
    still_open = tuple(name for name in study.comparisons if name not in counts.closed)
    if not still_open:
        raise StudyStop(f"the counts closed every main comparison: {dict(counts.closed)}")
    return OutcomePermit(study, counts.about, still_open)


def unknown_rates(permit: OutcomePermit, labels: pd.DataFrame) -> list[dict[str, Any]]:
    """Rows, unknown rows and reasons per open comparison and side; reads no outcome.

    `labels` has `comparison`, `side` (for example event and control) and `unknown_reason` (null = known).
    Sides are kept apart, because a poor control side must not hide behind a clean event side.
    """
    _require_rows(permit, labels)
    rates: list[dict[str, Any]] = []
    for group, part in labels.groupby(["comparison", "side"], sort=True):
        name, side = cast(tuple[Any, Any], group)
        reasons = cast(pd.Series, part["unknown_reason"])
        unknown = int(reasons.notna().sum())
        why = {str(reason): int(count) for reason, count in reasons.value_counts().items()}
        rates.append({"comparison": str(name), "side": str(side), "rows": len(part), "unknown": unknown, "rate": unknown / len(part), "reasons": why})
    return rates


def scorable_labels(permit: OutcomePermit, labels: Step) -> pd.DataFrame:
    """The known labels of the open comparisons, for scoring.

    Stops while any open comparison is over the registered limit: the comparisons share one correction and one source,
    so none is scored until the cause is known. Letting one go on alone, or another limit, is an amendment.
    """
    if labels.name != LABELS or labels.about != permit.about:
        raise RedoStep("these labels are not from the run whose outcomes were opened; label again")
    frame = labels.table(LABELS)
    over = {f"{r['comparison']}/{r['side']}": round(r["rate"], 4) for r in unknown_rates(permit, frame) if r["rate"] > permit.study.unknown_limit}
    if over:
        raise StudyStop(f"unknown rate over {permit.study.unknown_limit:.0%}: {over}; report the reasons, compare nothing")
    return cast(pd.DataFrame, frame.loc[frame["unknown_reason"].isna()].reset_index(drop=True))


def _require_rows(permit: OutcomePermit, labels: pd.DataFrame) -> None:
    if missing := [column for column in ("comparison", "side", "unknown_reason") if column not in labels]:
        _wrong(f"the labels have no column {missing}")
    if labels[["comparison", "side"]].isna().to_numpy().any():
        _wrong("some labels name no comparison or side")
    present = set(labels["comparison"].unique())
    if present != set(permit.comparisons):
        _wrong(f"the labels are about {sorted(map(str, present))}, outcomes are open for {list(permit.comparisons)}")


def _wrong(message: str) -> NoReturn:
    raise RedoStep(f"{message}; label again")


def _write(path: Path, payload: Mapping[str, Any]) -> None:
    temporary = path.with_name(path.name + ".partial")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)
