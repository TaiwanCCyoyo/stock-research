"""Counting step of the volume-gap study: finds the events, splits them, asks whether they are enough. Steps in `runbook.md`.

- `check`: the registration and every program are merged and unchanged here; prints the current `adjusted-daily-v1` generation;
- `probe`: 20 stocks with 1, 2 and 4 workers (the tables must be equal), with the time a full run would take;
- `count`: every stock of the fixed universe; writes the events, the planned rows and `summary.json`;
- `charts`: from a finished `count`, a fixed random draw of events, each chart ending on the event's own day.

Reads, all read-only: `reference_factor_adjusted` and the `restatement_factor` of `permanent_adjusted` of one generation with
`as_of=2026-10-12`. No price after an event's day is compared with anything; the only thing taken from that time is whether the
250 sessions can be followed. A run that breaks off starts again in a new folder.

Usage:
    PYTHONPATH=. uv run python tasks/20261228-volume-gap-target/run.py check
    PYTHONPATH=. uv run python tasks/20261228-volume-gap-target/run.py probe --generation <g>
    PYTHONPATH=. uv run python tasks/20261228-volume-gap-target/run.py count --generation <g> --run-id <run> --out <new folder> --workers N
    PYTHONPATH=. uv run python tasks/20261228-volume-gap-target/run.py charts --out <the same folder>
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple, cast

import pandas as pd
from pandas.testing import assert_frame_equal

from research_core import study_counting_v1 as shared
from research_core import study_steps_v1 as steps
from research_core.kit import market
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import current_generation
from research_core.run_receipt import REPO_ROOT, code_identity
from research_core.strength_flags_run_v1 import representative_codes
from research_core.studies.volume_gap import charts, counts, rules
from research_core.studies.volume_gap.counts import CUTOFF, STUDY

LOGGER = logging.getLogger("volume_gap.count")
CAL = market.calendar()
FIRST, LAST = rules.WINDOW, len(CAL) - 1 - rules.HORIZON
SHARES = "permanent_adjusted"
WORKER_COUNTS = (1, 2, 4)


class Job(NamedTuple):
    code: str
    generation: str


class Counted(NamedTuple):
    events: pd.DataFrame
    days: dict[str, int]
    level_changes: list[str]


def _read(code: str, generation: str) -> tuple[rules.Stock, dict[str, Any]]:
    reference, record = shared.read_on_calendar(code, market.ADJUSTED, generation, CUTOFF, CAL)
    factor, _ = shared.read_on_calendar(code, SHARES, generation, CUTOFF, CAL)
    return rules.stock(reference, cast(pd.Series, factor["restatement_factor"])), record


def stock_job(job: Job) -> Counted:
    one, _ = _read(job.code, job.generation)
    found = rules.scan(job.code, one, FIRST, LAST)
    return Counted(found.events, found.days, counts.level_change_dates(one, CAL, LAST + rules.HORIZON))


# --- modes ----------------------------------------------------------------------------------------------------------------------


def run_check() -> dict[str, Any]:
    merged, status = steps.merged_commits(STUDY, REPO_ROOT), current_generation()
    span = {"first_day": str(CAL[FIRST])[:10], "last_day": str(CAL[LAST])[:10]}
    return {"merged_commits": merged, "generation": status["generation"], "asof": status["asof"], **span}


def run_probe(generation: str) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    codes = representative_codes(market.codes())
    jobs = [Job(code, generation) for code in codes]
    tried, first = [], None
    for workers in WORKER_COUNTS:
        started = time.perf_counter()
        results = shared.run_in_chunks(stock_job, jobs, workers, idle=assert_producer_idle)
        wall = time.perf_counter() - started
        first = first or results
        for one, other in zip(first, results, strict=True):
            assert_frame_equal(one.events, other.events, check_exact=True)
            if (one.days, one.level_changes) != (other.days, other.level_changes):
                raise AssertionError(f"the counts differ with {workers} workers")
        tried.append({"workers": workers, "wall_seconds": round(wall, 1), "full_run_minutes": round(wall * len(market.codes()) / len(codes) / 60, 1)})
    return {"stocks": len(codes), "equal_with_every_worker_count": True, "tried": tried}


def run_count(generation: str, run_id: str, out: Path, workers: int) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    if out.exists() and any(out.iterdir()):
        raise steps.RedoStep(f"{out} is not empty; use a new folder")
    assert_producer_idle()
    commit, codes, started = str(code_identity(REPO_ROOT)["commit"]), sorted(market.codes()), time.perf_counter()
    _, record = _read(codes[0], generation)  # a wrong generation stops here
    steps.start_step(out, steps.COUNTS, steps.about(STUDY, run_id=run_id, generation=generation), commit=commit)
    results = shared.run_in_chunks(stock_job, [Job(code, generation) for code in codes], workers, idle=assert_producer_idle)
    affected = counts.affected_stocks({code: result.level_changes for code, result in zip(codes, results, strict=True)})
    LOGGER.info("%d stocks change their price level without a known reason", len(affected))
    found = [result.events for result in results if len(result.events)]
    if not found:
        raise steps.StudyStop("not one breakdown in the whole market: the program or the data is wrong")
    events = counts.with_dates(cast(pd.DataFrame, pd.concat(found, ignore_index=True)), CAL)
    days: Counter[str] = Counter()
    for result in results:
        days.update(result.days)
    gates = counts.judge(events, days)
    closed = {counts.COMPARISON: "; ".join(gates["problems"])} if gates["problems"] else {}
    rows = counts.planned(events) if not closed else counts.planned(events).head(0)
    shared.write_json(out / "summary.json", {
        "run_id": run_id, "generation": generation, "commit": commit, "shared_data": record, "workers": workers,
        "wall_seconds": round(time.perf_counter() - started, 1), "stocks_read": len(codes),
        "price_level_changes": affected, "found": counts.describe(events, days), "gates": gates, "closed": closed,
    })  # fmt: skip
    steps.finish_step(out, {"events": (events, ("code", "t0")), steps.PLANNED: (rows, ("comparison", "side", "code", "t0"))}, closed=closed)
    return {"found": counts.describe(events, days)["states"], "gates": gates, "closed": closed, "out": str(out)}


def run_charts(out: Path) -> dict[str, Any]:
    step = steps.read_steps(STUDY, {steps.COUNTS: out})[steps.COUNTS]
    assert_producer_idle()
    generation, events = str(step.about["generation"]), step.table("events")
    about = {"run": str(step.about["run_id"]), "資料世代": generation, "計數的 commit": step.commit[:12], "亂數種子": str(charts.SEED)}
    target = out / "charts.html"
    shared.save_text(charts.render(events, lambda code: _read(code, generation)[0], CAL, about), target)
    return {"charts": str(target), "drawn": len(charts.pick(events))}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("check")
    modes.add_parser("probe").add_argument("--generation", required=True)
    count = modes.add_parser("count")
    count.add_argument("--generation", required=True)
    count.add_argument("--run-id", required=True)
    count.add_argument("--out", type=Path, required=True)
    count.add_argument("--workers", type=int, required=True)
    modes.add_parser("charts").add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stderr)
    if args.mode == "check":
        result = run_check()
    elif args.mode == "probe":
        result = run_probe(args.generation)
    elif args.mode == "charts":
        result = run_charts(args.out)
    else:
        result = run_count(args.generation, args.run_id, args.out, args.workers)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
