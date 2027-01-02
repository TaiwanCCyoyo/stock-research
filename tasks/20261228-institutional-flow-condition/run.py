"""Runner of the institutional study: who had been buying before each saved bull alignment, and did buying those beat 0050? Steps in `runbook.md`.

- `check`: everything is merged, the saved purchases are the published ones, which daily reports are missing, and the monthly reports to save;
- `verify`: may a stock missing from a daily report count as zero? the saved monthly reports against the daily ones; prints no return;
- `exposure`: prints the registry event to commit before the last step;
- `run`: once; repeats `verify`, saves who was buying, and only then reads the returns.

Reads, all read-only: `outcomes.parquet` of 20261221-ma-bull-terrain, and of the producer `institutional.sqlite`, the market,
day, code and shares traded of `official_daily.sqlite`, and the splits and capital reductions of `corporate_actions.sqlite`.
No price is read and no purchase is made again. Nothing after 2026-10-12 is read.

Usage:
    PYTHONPATH=. uv run python tasks/20261228-institutional-flow-condition/run.py check --outcomes <file>
    PYTHONPATH=. uv run python tasks/20261228-institutional-flow-condition/run.py verify --months <folder>
    PYTHONPATH=. uv run python tasks/20261228-institutional-flow-condition/run.py exposure --run-id <run>
    PYTHONPATH=. uv run python tasks/20261228-institutional-flow-condition/run.py run --outcomes <file> --months <folder> --run-id <run> --out <new folder>
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from research_core import study_steps_v1 as steps
from research_core.evidence import read_json, validate_registry
from research_core.institutional_flow_v1 import assert_institutional_idle
from research_core.kit import alignments, market
from research_core.producer_data import producer_data_root
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, fingerprint_inputs, write_run_receipt
from research_core.studies.institutional_buying import flows, months, summary
from research_core.studies.institutional_buying.summary import STUDY

SCRIPT = Path(__file__).resolve()
SOURCES = [SCRIPT, *(Path(str(module.__file__)).resolve() for module in (flows, months, summary))]
FILES = ("institutional.sqlite", "official_daily.sqlite", "corporate_actions.sqlite")
NOTE = (
    "Exploratory, no test: the saved purchases of all 78,878 first days of a bull alignment (20261221-ma-bull-terrain, outcomes.parquet), split by whether "
    "the three institutions had been buying for the 60 sessions before (at least 36 days and 5% of the shares traded). Main number: that group's average net "
    "return after slippage minus 0050, with a 99% range that takes the signal year as the only independent piece; worth confirming needs 1 point or more, a "
    "range above zero and better than the other alignments of the same month and size; below 1 point throughout is short of useful; anything else cannot be "
    "told. Already seen: all prices of the window, the average against 0050 of all alignments, of the six support groups and of the squeezed ones. Not seen "
    "in this repository: what the purchases made split by institutional buying. Dates after 2026-10-12 are not read."
)


def _paths() -> list[Path]:
    root = producer_data_root()
    if missing := [name for name in FILES if not (root / name).is_file()]:
        raise steps.StudyStop(f"{root} has no {missing}")
    return [root / name for name in FILES]


def _verified(folder: Path, unavailable: Sequence[str], institutional: Any, found: flows.Flows, reports: flows.Reports) -> dict[str, Any]:
    """Version -> what its monthly report says."""
    known = {version for versions in flows.VERSIONS.values() for version in versions}
    if strange := sorted(set(unavailable) - known):
        raise steps.StudyStop(f"no such version of the daily report: {strange}")
    return {
        version: {"passed": False, "because": "the exchange gives no monthly report"}
        if version in unavailable
        else months.compare(version, month, folder, institutional, found, reports, producer_data_root())
        for version, month in months.chosen(reports).items()
    }


def _read(folder: Path, unavailable: Sequence[str]) -> tuple[flows.Flows, flows.Reports, dict[str, Any]]:
    """The producer's tables once, and the verdict on each version."""

    def everything(institutional: Any, official: Any, actions: Any) -> tuple[flows.Flows, flows.Reports, dict[str, Any]]:
        reports = flows.read_reports(institutional, market.calendar())
        found = flows.read_flows(institutional, official, actions, market.codes(), market.calendar())
        return found, reports, _verified(folder, unavailable, institutional, found, reports)

    return flows.read_only(_paths(), everything, idle=assert_institutional_idle)


# --- modes ----------------------------------------------------------------------------------------------------------------


def run_check(outcomes: Path) -> dict[str, Any]:
    merged = steps.merged_commits(STUDY, REPO_ROOT)
    saved = alignments.read(outcomes, ("code", "t0", "date"))

    def reports_of(institutional: Any) -> tuple[flows.Reports, dict[str, Any]]:
        reports = flows.read_reports(institutional, market.calendar())
        return reports, months.total_is(institutional, reports)

    reports, total = flows.read_only(_paths()[:1], reports_of, idle=assert_institutional_idle)
    spans = {}
    for name in flows.MARKETS:
        for k, version in enumerate(flows.VERSIONS[name]):
            days = reports.days[reports.version[name] == k]
            spans[version] = [str(days[0])[:10], str(days[-1])[:10], len(days)] if len(days) else None
    return {
        "merged_commits": merged, "outcomes_sha256": "as published", "alignments": len(saved),
        "versions_first_last_and_days": spans, "sessions_without_a_whole_report": {name: reports.missing(name) for name in flows.MARKETS},
        "the_total_adds_up_with": total, "save_these_monthly_reports": months.downloads(reports),
    }  # fmt: skip


def run_verify(folder: Path, unavailable: Sequence[str]) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    return _read(folder, unavailable)[2]


def _about(run_id: str) -> dict[str, Any]:
    return steps.about(STUDY, run_id=run_id, generation=alignments.GENERATION)


def _event(run_id: str, recorded_on: str) -> dict[str, Any]:
    return steps.exposure_event(STUDY, _about(run_id), recorded_on=recorded_on, note=NOTE)


def run_exposure(run_id: str) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    return _event(run_id, date.today().isoformat())


def run_study(outcomes: Path, folder: Path, unavailable: Sequence[str], run_id: str, out: Path) -> dict[str, Any]:
    merged = steps.merged_commits(STUDY, REPO_ROOT)  # refuses a registry that is not committed
    want = _event(run_id, "")
    event: Mapping[str, Any] = next((one for one in validate_registry(read_json(REPO_ROOT / steps.REGISTRY))["events"] if one["id"] == want["id"]), {})
    if any(event.get(key) != value for key, value in want.items() if key != "recorded_on"):
        raise steps.StudyStop(f"no exposure event {want['id']} as `exposure` prints it; commit it before the returns are read")
    if out.exists():
        raise steps.RedoStep(f"{out} exists; use a new folder")
    started, expected = time.perf_counter(), code_identity(REPO_ROOT, sources=SOURCES)
    inputs = fingerprint_inputs([  # taken before the read, checked again by the receipt
        InputSpec("saved_purchases", outcomes, live_producer=False),
        InputSpec("monthly_reports", folder, pattern="*.json", live_producer=False),
        *(InputSpec(path.stem, path, live_producer=True) for path in _paths()),
    ])
    rows = alignments.read(outcomes, ("code", "t0", "date"))
    found, reports, verified = _read(folder, unavailable)
    passed = [version for version, verdict in verified.items() if verdict["passed"]]
    if not passed:
        raise steps.StudyStop(f"no version of the daily report passed, so no return is read: {json.dumps(verified, ensure_ascii=False)}")
    judged = flows.judge(found, reports, rows["code"].astype(str).tolist(), flows.days_of(rows["date"]), passed)
    judged = judged.assign(date=pd.to_datetime(rows["date"]).to_numpy(), year=pd.to_datetime(rows["date"]).dt.year.to_numpy())
    told = {"reports": verified, "counts": summary.counts(judged)}
    out.mkdir(parents=True)
    results = {"states": out / "states.parquet", "summary": out / "summary.json"}
    judged.to_parquet(results["states"], compression="zstd", index=False)  # who was buying is on disk before any return is read
    table = alignments.purchases(alignments.read(outcomes))
    alignments.require_published(table, read_json(REPO_ROOT / alignments.PUBLISHED)["V6"]["all"]["per_group"])
    told = {**summary.summarize(summary.join(table, judged)), **told}
    about, wall = _about(run_id), round(time.perf_counter() - started, 1)
    head = {**about, "commit": expected["commit"], "merged_commits": merged, "wall_seconds": wall}
    results["summary"].write_text(json.dumps({**head, **told}, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    write_run_receipt(
        out / "run_receipt.json",
        run_id=run_id,
        definition=STUDY.definition,
        parameters={**about, "unavailable": sorted(unavailable)},
        inputs=inputs,
        results=results,
        preregistration=REPO_ROOT / STUDY.registration,
        sources=SOURCES,
        expected_code=expected,
        repo_root=REPO_ROOT,
    )
    return {"headline": told["headline"], "out": str(out), "wall_seconds": wall}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    check, verify, exposure, run = (modes.add_parser(name) for name in ("check", "verify", "exposure", "run"))
    for mode in (check, run):
        mode.add_argument("--outcomes", type=Path, required=True)
    for mode in (verify, run):
        mode.add_argument("--months", type=Path, required=True)
        mode.add_argument("--unavailable", nargs="*", default=[])
    for mode in (exposure, run):
        mode.add_argument("--run-id", required=True)
    run.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    if args.mode == "check":
        found = run_check(args.outcomes)
    elif args.mode == "verify":
        found = run_verify(args.months, args.unavailable)
    elif args.mode == "exposure":
        found = run_exposure(args.run_id)
    else:
        found = run_study(args.outcomes, args.months, args.unavailable, args.run_id, args.out)
    print(json.dumps(found, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
