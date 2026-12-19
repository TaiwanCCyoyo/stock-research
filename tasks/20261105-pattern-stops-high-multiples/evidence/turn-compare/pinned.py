"""Load the compared code from its exact commits, without copying it into this branch.

Both pins come from pull requests that were open when this comparison ran (#177 and #196).
Reproducing needs both commits to stay fetchable; that is not guaranteed once those branches
are closed or cleaned up. Fetch them first in a clone that lacks them::

    git fetch origin 44818a61ce25e5ef6e5fcb67a4d0fc9872e56235 98c542f759b0b2c1ff12c68fd2581c06adb5ccc1

Every run unpacks both commits with ``git archive`` into a new directory under
``.tmp/turn-compare/pinned/``, and only a fully unpacked tree is used. A directory left by an
earlier or interrupted run is never reused, so edited or partial files cannot stand in for the
pinned code. Worker processes receive the finished directories from the parent and only add
them to ``sys.path``; ``check_loaded`` confirms every compared module was imported from them.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
import tarfile
import uuid
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[4]
BASE = ROOT / ".tmp" / "turn-compare" / "pinned"
LEI = "44818a61ce25e5ef6e5fcb67a4d0fc9872e56235"  # #177 pattern detectors  # pragma: allowlist secret
GEN8 = "98c542f759b0b2c1ff12c68fd2581c06adb5ccc1"  # #196 eighth-generation handoff  # pragma: allowlist secret
WAVES = "tasks/20261105-pattern-stops-high-multiples/evidence/astra-waves"


def _unpack(sha: str, path: str, run: Path) -> Path:
    if subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=ROOT, capture_output=True).returncode:
        raise SystemExit(f"commit {sha} is missing; run: git fetch origin {LEI} {GEN8}")
    data = subprocess.run(["git", "archive", "--format=tar", sha, path], cwd=ROOT, capture_output=True, check=True).stdout
    partial = run / f"{sha[:8]}.partial"
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(partial, filter="data")
    done = run / sha[:8]
    partial.rename(done)  # only a complete extraction gets the final name
    return done


def prepare() -> list[str]:
    """Unpack both commits into a fresh run directory and return the sys.path entries to use."""
    BASE.mkdir(parents=True, exist_ok=True)
    for old in BASE.iterdir():  # only earlier runs of this script write here
        if old.is_dir():
            shutil.rmtree(old)
        else:
            old.unlink()
    run = BASE / uuid.uuid4().hex[:12]
    run.mkdir()
    lei = _unpack(LEI, "research_core", run)
    gen8 = _unpack(GEN8, WAVES, run)
    return [str(gen8 / WAVES), str(lei)]


def use(entries: list[str]) -> None:
    """Put the prepared trees first on sys.path (also the worker-process initializer)."""
    for entry in reversed(entries):
        if entry in sys.path:
            sys.path.remove(entry)
        sys.path.insert(0, entry)


def check_loaded(modules: dict[str, ModuleType], entries: list[str]) -> None:
    """Every compared module must come from one of the prepared trees."""
    roots = [Path(e).resolve() for e in entries]
    for name, module in modules.items():
        origin = Path(module.__file__ or "").resolve()
        if not any(origin.is_relative_to(r) for r in roots):
            raise RuntimeError(f"{name} was imported from {origin}, not from the pinned commits")


def commits() -> dict[str, str]:
    """Short commit ids for results.json; the full ids are above."""
    return {"lei_177": LEI[:8], "gen8_196": GEN8[:8]}
