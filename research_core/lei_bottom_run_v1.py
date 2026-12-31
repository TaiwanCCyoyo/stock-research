"""Run order of the Lei bottom study: what must be true before WP1 counts and before WP2 reads an outcome.

Mission `tasks/20261223-lei-bottom-patterns/mission.md`, 生效條件, V0 and V10.

- `registration_evidence`: WP1 starts only from a clean checkout that contains the merged registration, with
  the direction draft agreed and both confirmation links present, that contains the merged WP0 program and
  whose branch changed neither `research_core`, the runner nor the registration (so the reviewed code runs).
- `locked_evidence`: what runs after WP1 (the D1 counts, WP2) also needs the merged definition lock.
- `open_outcomes`: WP2's labels need an `OutcomePermit`, and only this function gives one. It checks everything itself and
  trusts no caller: `locked_evidence` for WP2's runner with the records of WP1, the near-miss diagnostic and the D1 counts,
  the exposure event committed in the registry, the six tables as those records hash them, and the generation still held.
- `run_jobs`: per-stock jobs in fixed order, serial or a bounded pool.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import yaml

from research_core import ma_bull_terrain_run_v1 as shared
from research_core.run_receipt import REPO_ROOT, code_identity

LOGGER = logging.getLogger(__name__)
TASK_ID = "20261223-lei-bottom-patterns"
HOLDER = "lei-bottom-patterns"
HOLD_REASON = "Lei bottom study WP1 and WP2 read this one generation; release after WP2 with wp1_counts.py release --study-done"
MISSION = f"tasks/{TASK_ID}/mission.md"
DRAFT = f"tasks/{TASK_ID}/direction-draft.md"
RUNNER = f"tasks/{TASK_ID}/wp1_counts.py"
LOCK = f"tasks/{TASK_ID}/cards/two-b-definition-lock.md"
D1_RUNNER = f"tasks/{TASK_ID}/d1_counts.py"
WP2_RUNNER = f"tasks/{TASK_ID}/wp2_run.py"
WP1_RECORD = f"tasks/{TASK_ID}/wp1/run_receipt.json"
NEAR_MISS_RECORD = f"tasks/{TASK_ID}/diagnostics/2b-near-misses/summary.json"
D1_RECORD = f"tasks/{TASK_ID}/d1/run_receipt.json"
WP2_RECORDS = (WP1_RECORD, NEAR_MISS_RECORD, D1_RECORD)
# What each counts receipt must say it is, and its three tables that decide which stock-days get a label.
COUNTS_RECEIPTS = {
    WP1_RECORD: ("lei-bottom.v1/wp1-counts (full)", ("events", "status", "pairs")),
    D1_RECORD: ("lei-bottom.v1/d1-leg-only-counts", ("d1_events", "d1_status", "d1_pairs")),
}
FIRST_STEP = f"tasks/{TASK_ID}/wp2/first_step.json"  # committed before any difference is computed
UNKNOWN_REVIEW = f"tasks/{TASK_ID}/wp2-unknown-review.md"  # only when a main comparison is over the unknown limit
CHECKED = ("source", "generation", "eligibility", "matching")
REGISTRY = "docs/en/research-registry.json"
EXPOSURE_ID = "lei-bottom-patterns-wp2-exposure"
EXPOSURE_WINDOW = {"start": "2011-01-03", "end": "2026-10-12"}
# The PRs that fixed the v0.3 formulas and this registration, with their merge commits on main.
REGISTRATION_MERGES = {218: "49c4dff33fe3", 219: "71e39d3c878d"}
REVIEWED_PATHS = ("research_core", RUNNER, MISSION, DRAFT)
CONFIRMATIONS = ("owner_purpose_confirmed", "fake_headline_approved")
CONFIRMATION_LINK = re.compile(r"https://github\.com/TaiwanCCyoyo/stock-research/(pull|issues)/\d+#\S+", re.IGNORECASE)

J = TypeVar("J")
R = TypeVar("R")


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", check=True, timeout=120).stdout.strip()


def _is_ancestor(root: Path, commit: str) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=root, capture_output=True, check=False, timeout=30).returncode == 0


def draft_confirmations(draft: Path) -> dict[str, str]:
    """The two confirmation links of an agreed direction draft; anything else stops the run."""
    text = draft.read_text(encoding="utf-8")
    front = yaml.safe_load(text.split("---", 2)[1]) if text.startswith("---") else None
    if not isinstance(front, dict) or front.get("stage") != "agreed":
        raise SystemExit(f"{draft.name}: stage is not agreed; WP1 must not start")
    links = {name: str(front.get(name) or "") for name in CONFIRMATIONS}
    if missing := [name for name, link in links.items() if not CONFIRMATION_LINK.fullmatch(link)]:
        raise SystemExit(f"{draft.name}: no confirmation link in {missing}; WP1 must not start")
    return links


def registration_evidence(root: Path = REPO_ROOT, *, fetch: bool = True, merges: Mapping[int, str] = REGISTRATION_MERGES) -> dict[str, Any]:
    """The three facts the mission wants recorded before WP1, plus the merged WP0; stops when one is missing."""
    links = draft_confirmations(root / DRAFT)
    if code_identity(root)["dirty"]:
        raise SystemExit("the checkout has uncommitted changes to tracked files; run from a clean commit")
    if fetch:
        _git(root, "fetch", "origin", "main")
    if absent := [f"#{pr} ({commit[:8]})" for pr, commit in merges.items() if not _is_ancestor(root, commit)]:
        raise SystemExit(f"HEAD does not contain the merged registration {', '.join(absent)}")
    program = _git(root, "log", "-1", "--format=%H", "origin/main", "--", RUNNER)
    if not program:
        raise SystemExit("origin/main has no WP1 runner: the WP0 pull request is not merged yet")
    if not _is_ancestor(root, program):
        raise SystemExit(f"HEAD does not contain the merged WP1 program {program[:8]}; start from the latest origin/main")
    if changed := _git(root, "diff", "--name-only", "origin/main...HEAD", "--", *REVIEWED_PATHS).splitlines():
        raise SystemExit(f"this branch changed reviewed code or the registration: {changed}")
    return {
        "stage": "agreed",
        "confirmations": links,
        "registration_merges": {f"#{pr}": _git(root, "rev-parse", commit) for pr, commit in merges.items()},
        "program_commit_on_main": program,
        "head": _git(root, "rev-parse", "HEAD"),
    }


def locked_evidence(
    runner: str, root: Path = REPO_ROOT, *, records: Sequence[str] = (), fetch: bool = True, merges: Mapping[int, str] = REGISTRATION_MERGES
) -> dict[str, Any]:
    """`registration_evidence`, plus: the definition lock, `runner` and every file of `records` are merged, in HEAD, and unchanged by this branch."""
    evidence = registration_evidence(root, fetch=fetch, merges=merges)
    commits = {}
    for name in (LOCK, runner, *records):
        if not _git(root, "ls-tree", "origin/main", "--", name):
            raise SystemExit(f"origin/main has no {name}: its pull request is not merged yet")
        commits[name] = _git(root, "log", "-1", "--format=%H", "origin/main", "--", name)
        if not _is_ancestor(root, commits[name]):
            raise SystemExit(f"HEAD does not contain the merged {name} ({commits[name][:8]}); start from the latest origin/main")
    if changed := _git(root, "diff", "--name-only", "origin/main...HEAD", "--", *commits).splitlines():
        raise SystemExit(f"this branch changed the definition lock, its runner or a record: {changed}")
    return {**evidence, "definition_lock_commit": commits[LOCK], "runner_commit": commits[runner], "record_commits": {name: commits[name] for name in records}}


def recorded_sha256(name: str, generation: str, root: Path = REPO_ROOT) -> dict[str, str]:
    """SHA-256 by file name of every result in a counts receipt of `COUNTS_RECEIPTS`, which must be about `generation`."""
    receipt = json.loads((root / name).read_text(encoding="utf-8"))
    definition, tables = COUNTS_RECEIPTS[name]
    if not str(receipt.get("definition", "")).startswith(definition) or receipt.get("parameters", {}).get("generation") != generation:
        raise SystemExit(f"{name} is not the record of {definition} on generation {generation}")
    results = receipt["results"]
    if missing := [table for table in tables if table not in results]:
        raise SystemExit(f"{name} records no {missing}")
    return {f"{key}.{'parquet' if key in tables else 'json'}": str(row["sha256"]) for key, row in results.items()}


def require_committed(name: str, root: Path = REPO_ROOT) -> Path:
    """A file of this checkout that is part of HEAD exactly as it stands on disk."""
    if not _git(root, "ls-tree", "HEAD", "--", name):
        raise SystemExit(f"commit {name} first")
    if _git(root, "status", "--porcelain", "--", name):
        raise SystemExit(f"{name} differs from the committed one")
    return root / name


def tree_id(folder: str, root: Path = REPO_ROOT) -> str:
    """The git tree of `folder` in HEAD: equal exactly when every committed file in it is."""
    return _git(root, "rev-parse", f"HEAD:{folder}")


def independence_link(record: Path, *, generation: str, first_step_sha256: str, stopped: Sequence[str]) -> str:
    """The review link of the finding that unlocks the comparison that is not over the unknown limit (V5).

    The caller has checked that `record` is merged. Its front matter must be about this very first step, name the
    comparison that stays closed and the one it unlocks, give the cause, and say for each of the four shared
    places (`CHECKED`) what was looked at; a link alone unlocks nothing.
    """
    text = record.read_text(encoding="utf-8")
    front = yaml.safe_load(text.split("---", 2)[1]) if text.startswith("---") else None
    if not isinstance(front, dict):
        raise SystemExit(f"{record.name}: no front matter")
    unlocked = sorted({"P1", "P2"} - set(stopped))
    want = {"generation": generation, "first_step_sha256": first_step_sha256, "over_limit": sorted(stopped), "unaffected": unlocked}
    if wrong := [key for key, value in want.items() if front.get(key) != value]:
        raise SystemExit(f"{record.name}: {wrong} are not this first step's")
    if not unlocked:
        raise SystemExit(f"{record.name}: both main comparisons are over the limit, so there is nothing to unlock")
    checked = front.get("checked")
    if absent := [name for name in CHECKED if not isinstance(checked, dict) or not str(checked.get(name) or "").strip()]:
        raise SystemExit(f"{record.name}: says nothing on {absent}")
    if not str(front.get("cause") or "").strip():
        raise SystemExit(f"{record.name}: no cause")
    link = str(front.get("review") or "")
    if not CONFIRMATION_LINK.fullmatch(link):
        raise SystemExit(f"{record.name}: no link to the review that agreed")
    return link


@dataclass(frozen=True)
class OutcomePermit:
    """Proof that WP2's conditions held; made by `open_outcomes` only."""

    exposure_id: str
    generation: str
    files: tuple[tuple[str, str], ...]
    runner_commit: str


def open_outcomes(
    generation: str, files: Sequence[Path], root: Path = REPO_ROOT, *, fetch: bool = True, merges: Mapping[int, str] = REGISTRATION_MERGES
) -> OutcomePermit:
    """V0 gate 2, checked here and nowhere else; `files` are the three tables of WP1 and the three of D1.

    No permit while the lock, WP2's reviewed runner or one of `WP2_RECORDS` is not merged, whatever the exposure says.
    The hashes come from the two merged receipts, never from the caller.
    """
    if code_identity(root)["dirty"]:
        raise SystemExit("commit the exposure event first: the checkout has uncommitted changes to tracked files")
    evidence = locked_evidence(WP2_RUNNER, root, records=WP2_RECORDS, fetch=fetch, merges=merges)
    recorded = {name: digest for record in COUNTS_RECEIPTS for name, digest in recorded_sha256(record, generation, root).items() if name.endswith(".parquet")}
    if sorted(path.name for path in files) != sorted(recorded):
        raise SystemExit(f"WP2 needs exactly {sorted(recorded)}, got {sorted(path.name for path in files)}")
    entry = shared.require_exposure(root / REGISTRY, EXPOSURE_ID, window=EXPOSURE_WINDOW, source=MISSION)
    note = str(entry.get("note", ""))
    if "#218" not in note:
        raise SystemExit(f"exposure {EXPOSURE_ID} must state the neckline exposure of #218 (mission V0)")
    if absent := [name for name, digest in recorded.items() if digest not in note]:
        raise SystemExit(f"exposure {EXPOSURE_ID} must record the SHA-256 of {absent}")
    checked = tuple((path.name, shared.require_sha256(path, recorded[path.name])) for path in files)
    shared.require_held(generation, HOLDER)
    return OutcomePermit(EXPOSURE_ID, generation, checked, evidence["runner_commit"])


def run_jobs(function: Callable[[J], R], jobs: Sequence[J], workers: int, progress: Callable[[int, int, list[R]], None] | None = None) -> list[R]:
    """Results in job order; one worker runs in this process, more use a pool fed `workers` jobs at a time."""
    if workers < 1:
        raise ValueError("workers must be at least 1")
    results: list[R] = []
    if workers == 1:
        for job in jobs:
            results.append(function(job))
            if progress is not None:
                progress(len(results), len(jobs), results[-1:])
        return results
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(jobs), workers):
            chunk = list(pool.map(function, jobs[start : start + workers]))
            results.extend(chunk)
            if progress is not None:
                progress(len(results), len(jobs), chunk)
    return results


def write_json(path: Path, payload: Any) -> None:
    """UTF-8 JSON; numpy scalars become numbers, NaN and infinity become null and the strings "inf"/"-inf"."""

    def clean(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {str(k): clean(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [clean(v) for v in value]
        if hasattr(value, "item") and not isinstance(value, (str, bytes)):
            value = value.item()
        if isinstance(value, float) and value != value:
            return None
        if value in (float("inf"), float("-inf")):
            return str(value)
        return value

    path.write_text(json.dumps(clean(payload), ensure_ascii=False, indent=2, allow_nan=False, default=str) + "\n", encoding="utf-8")
