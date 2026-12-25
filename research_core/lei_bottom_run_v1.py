"""Run order of the Lei bottom study: what must be true before WP1 counts and before WP2 reads an outcome.

Mission `tasks/20261223-lei-bottom-patterns/mission.md`, 生效條件, V0 and V10.

- `registration_evidence`: WP1 starts only from a clean checkout that contains the merged registration, with
  the direction draft agreed and both confirmation links present, that contains the merged WP0 program and
  whose branch changed neither `research_core`, the runner nor the registration (so the reviewed code runs).
- `locked_evidence`: what runs after WP1 (the D1 counts, WP2) also needs the merged definition lock.
- `open_outcomes`: WP2's labels need an `OutcomePermit`, and only this function gives one: clean checkout,
  the exposure event committed in the registry, WP1's saved files unchanged and the generation still held.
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


def locked_evidence(runner: str, root: Path = REPO_ROOT, *, fetch: bool = True, merges: Mapping[int, str] = REGISTRATION_MERGES) -> dict[str, Any]:
    """`registration_evidence`, plus: the definition lock and `runner` are merged, in HEAD, and unchanged by this branch."""
    evidence = registration_evidence(root, fetch=fetch, merges=merges)
    commits = {}
    for name in (LOCK, runner):
        if not _git(root, "ls-tree", "origin/main", "--", name):
            raise SystemExit(f"origin/main has no {name}: its pull request is not merged yet")
        commits[name] = _git(root, "log", "-1", "--format=%H", "origin/main", "--", name)
        if not _is_ancestor(root, commits[name]):
            raise SystemExit(f"HEAD does not contain the merged {name} ({commits[name][:8]}); start from the latest origin/main")
    if changed := _git(root, "diff", "--name-only", "origin/main...HEAD", "--", LOCK, runner).splitlines():
        raise SystemExit(f"this branch changed the definition lock or its runner: {changed}")
    return {**evidence, "definition_lock_commit": commits[LOCK], "runner_commit": commits[runner]}


@dataclass(frozen=True)
class OutcomePermit:
    """Proof that WP2's conditions held; made by `open_outcomes` only."""

    exposure_id: str
    generation: str
    files: tuple[tuple[str, str], ...]


def open_outcomes(generation: str, wp1_files: Mapping[Path, str], root: Path = REPO_ROOT) -> OutcomePermit:
    """V0 gate 2: the exposure event is committed, WP1's files are the recorded ones, the generation is held."""
    if code_identity(root)["dirty"]:
        raise SystemExit("commit the exposure event first: the checkout has uncommitted changes to tracked files")
    entry = shared.require_exposure(root / REGISTRY, EXPOSURE_ID, window=EXPOSURE_WINDOW, source=MISSION)
    note = str(entry.get("note", ""))
    if "#218" not in note:
        raise SystemExit(f"exposure {EXPOSURE_ID} must state the neckline exposure of #218 (mission V0)")
    if not wp1_files:
        raise SystemExit("WP2 needs WP1's saved events and pairs with their SHA-256")
    files = tuple((path.name, shared.require_sha256(path, digest)) for path, digest in wp1_files.items())
    if absent := [name for name, digest in files if digest not in note]:
        raise SystemExit(f"exposure {EXPOSURE_ID} must record the SHA-256 of {absent}")
    shared.require_held(generation, HOLDER)
    return OutcomePermit(EXPOSURE_ID, generation, files)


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
