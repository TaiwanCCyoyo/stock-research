"""Runner of the squeeze study: read the saved purchases of 20261221-ma-bull-terrain once, group them, average. Steps in `runbook.md`.

- `check`: the registration and programs are merged and unchanged here, the saved file is the published one; prints numbers of rows, no money;
- `exposure`: prints the registry event to commit before the next step;
- `run`: everything the report may use, the headline and the receipt.

`--outcomes` is that study's `outcomes.parquet`, read only. No price is read, no purchase is made again.

Usage:
    PYTHONPATH=. uv run python tasks/20261228-ma-squeeze-breakout/run.py check --outcomes <file>
    PYTHONPATH=. uv run python tasks/20261228-ma-squeeze-breakout/run.py exposure
    PYTHONPATH=. uv run python tasks/20261228-ma-squeeze-breakout/run.py run --outcomes <file> --out <new folder>
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from research_core import study_steps_v1 as steps
from research_core.evidence import read_json, validate_registry
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, fingerprint_inputs, write_run_receipt
from research_core.studies.ma_squeeze_breakout import summary
from research_core.studies.ma_squeeze_breakout.summary import STUDY

SCRIPT, RULES = Path(__file__).resolve(), Path(summary.__file__).resolve()
SHA256 = "883c625e85b6a9ac3555cac9cf37fd7d35baf52fb23e84d9d4da1ac1d7fe7252"  # pragma: allowlist secret (tasks/20261221-ma-bull-terrain/wp2.md)
PUBLISHED = "tasks/20261221-ma-bull-terrain/wp2/full/summary.json"
ALIGNMENTS = {summary.SQUEEZED: 17_490, summary.OTHERS: 61_388, summary.UNKNOWN: 0}  # published there
ABOUT = steps.about(STUDY, run_id="squeeze-saved-20261222", generation="2026-12-21-20261221T123054Z")  # the generation those purchases were made on
NOTE = (
    "Exploratory, no test: the saved purchases of all 78,878 first days of a bull alignment (20261221-ma-bull-terrain, outcomes.parquet), split by W1, "
    "averages squeezed and then spreading. Main number: the squeezed group's average net return after slippage minus 0050, with a 99% range that takes "
    "the signal year as the only independent piece; worth confirming needs 1 point or more, a range above zero and better than the other alignments of "
    "the same month; below 1 point throughout is short of useful; anything else cannot be told. Already seen: all prices of the window, how often W1 "
    "rises first (+3.3 points), the average against 0050 of all alignments and of the six support groups. Not seen: what the W1 group made. Dates after "
    "2026-10-12 are not read."
)


def _saved(outcomes: Path) -> pd.DataFrame:
    """The saved purchases, from exactly the bytes whose SHA-256 was published."""
    content = outcomes.read_bytes()
    if (found := hashlib.sha256(content).hexdigest()) != SHA256:
        raise steps.StudyStop(f"{outcomes}: SHA-256 {found} is not the published {SHA256}; stop and report, do not make the purchases again")
    table = summary.purchases(pd.read_parquet(io.BytesIO(content), columns=list(summary.COLUMNS)))
    have = {name: int(table["picked"].eq(name).sum()) for name in ALIGNMENTS}
    if have != ALIGNMENTS:
        raise steps.StudyStop(f"the saved table has {have} alignments, the report published {ALIGNMENTS}")
    return table


def run_check(outcomes: Path) -> dict[str, Any]:
    merged = steps.merged_commits(STUDY, REPO_ROOT)
    table = _saved(outcomes)
    return {"merged_commits": merged, "alignments": {name: int(table["picked"].eq(name).sum()) for name in ALIGNMENTS}, "outcomes_sha256": "as published"}


def run_exposure() -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    return steps.exposure_event(STUDY, ABOUT, recorded_on=date.today().isoformat(), note=NOTE)


def _require_exposure() -> None:
    """The event of this run is in the registry; `merged_commits` has already refused one that is not committed."""
    want = steps.exposure_event(STUDY, ABOUT, recorded_on="", note="")
    found = next((event for event in validate_registry(read_json(REPO_ROOT / steps.REGISTRY))["events"] if event["id"] == want["id"]), None)
    if found is None or any(found.get(key) != value for key, value in want.items() if key not in ("recorded_on", "note")):
        raise steps.StudyStop(f"no exposure event {want['id']} as `exposure` prints it; commit it before the results are read")


def run_study(outcomes: Path, out: Path) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    _require_exposure()
    if out.exists():
        raise steps.RedoStep(f"{out} exists; use a new folder")
    expected = code_identity(REPO_ROOT, sources=[SCRIPT, RULES])
    inputs = fingerprint_inputs([InputSpec("saved_purchases", outcomes, live_producer=False)])
    table = _saved(outcomes)
    summary.require_published(table, read_json(REPO_ROOT / PUBLISHED)["V6"]["all"]["per_group"])
    told = summary.summarize(table)
    out.mkdir(parents=True)
    path = out / "summary.json"
    path.write_text(
        json.dumps({**ABOUT, "commit": expected["commit"], **told}, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n"
    )
    write_run_receipt(
        out / "run_receipt.json",
        run_id=str(ABOUT["run_id"]),
        definition=STUDY.definition,
        parameters=ABOUT,
        inputs=inputs,
        results={"summary": path},
        preregistration=REPO_ROOT / STUDY.registration,
        sources=[SCRIPT, RULES],
        expected_code=expected,
        repo_root=REPO_ROOT,
    )
    return {"headline": told["headline"], "out": str(out)}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    check, _, run = (modes.add_parser(name) for name in ("check", "exposure", "run"))
    for mode in (check, run):
        mode.add_argument("--outcomes", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    found = run_exposure() if args.mode == "exposure" else run_check(args.outcomes) if args.mode == "check" else run_study(args.outcomes, args.out)
    print(json.dumps(found, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
