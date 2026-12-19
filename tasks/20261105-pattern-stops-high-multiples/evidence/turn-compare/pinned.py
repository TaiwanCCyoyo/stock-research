"""Load the compared code from its exact commits, without copying it into this branch.

The files are unpacked with ``git archive`` into ``.tmp/turn-compare/pinned/<sha>`` and put at
the front of ``sys.path``. Fetch the commits first in a clone that lacks them::

    git fetch origin 44818a61ce25e5ef6e5fcb67a4d0fc9872e56235 98c542f759b0b2c1ff12c68fd2581c06adb5ccc1
"""

from __future__ import annotations

import io
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
LEI = "44818a61ce25e5ef6e5fcb67a4d0fc9872e56235"  # #177 pattern detectors  # pragma: allowlist secret
GEN8 = "98c542f759b0b2c1ff12c68fd2581c06adb5ccc1"  # #196 eighth-generation handoff  # pragma: allowlist secret
WAVES = "tasks/20261105-pattern-stops-high-multiples/evidence/astra-waves"


def _unpack(sha: str, path: str) -> Path:
    target = ROOT / ".tmp" / "turn-compare" / "pinned" / sha[:8]
    if (target / path).is_dir():
        return target
    if subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=ROOT, capture_output=True).returncode:
        raise SystemExit(f"commit {sha} is missing; run: git fetch origin {LEI} {GEN8}")
    data = subprocess.run(["git", "archive", "--format=tar", sha, path], cwd=ROOT, capture_output=True, check=True).stdout
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(target, filter="data")
    return target


def activate() -> dict[str, str]:
    """Put #177's research_core and #196's wave modules first on sys.path. Returns short commit ids."""
    lei = _unpack(LEI, "research_core")
    gen8 = _unpack(GEN8, WAVES)
    for entry in (str(gen8 / WAVES), str(lei)):
        if entry in sys.path:
            sys.path.remove(entry)
        sys.path.insert(0, entry)
    return {"lei_177": LEI[:8], "gen8_196": GEN8[:8]}
