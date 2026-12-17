"""Maintain the shared full-market adjusted daily prices and their technical tables (no downloads).

update   build a new generation (3 price bases + technical-daily.v1) from live producer data and make it current;
         waits for a busy producer only as long as the time limit leaves room to build, else defers
status   print the current generation's status and the generations studies hold
hold     keep a generation through later updates while a study still reads it
release  drop a study's hold so the next update can prune that generation
measure  time N symbols x 3 bases + technical tables without writing anything; with --workers 1,4
         also check that every worker count builds byte-identical files
compare-layouts  build single-file and partitioned generations under --scratch (never the shared root)
         and compare every cell through the readers; exit 0 only if identical
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from datetime import datetime, timedelta
from datetime import time as clock_time
from pathlib import Path

from research_core import maintained_adjusted_daily as family
from research_core.live_producer import ProducerBusyError, default_wait_deadline, producer_time, wait_for_producer_idle
from research_core.producer_data import producer_data_root
from research_core.run_receipt import code_identity

LOGGER = logging.getLogger(__name__)
# StockResearch-SharedDerivedUpdate's Task Scheduler ExecutionTimeLimit (docs/en/research-derived-data.md).
DEFAULT_TIME_LIMIT_MINUTES = 120
EXIT_PRODUCER_BUSY = 1
EXIT_DEFERRED = 3


def _wait_deadline(wait_until: str | None, no_wait: bool, now: datetime | None = None, *, budget_seconds: float | None = None) -> datetime | None:
    """Deadline for waiting on a busy producer; None checks once.

    `--wait-until HH:MM` (Asia/Taipei), else 22:00 today, and never later than `budget_seconds`
    after `now`: the time a run may spend waiting before too little of its time limit is left
    to build.
    """
    if no_wait:
        return None
    clock = default_wait_deadline(now) if wait_until is None else default_wait_deadline(now, at=clock_time.fromisoformat(wait_until))
    if budget_seconds is None:
        return clock
    return min(clock, producer_time(now) + timedelta(seconds=max(0.0, budget_seconds)))


def _startup_commit() -> str:
    try:
        return str(code_identity()["commit"])
    except Exception as error:  # noqa: BLE001 - a startup line must never stop the run
        return f"unavailable ({type(error).__name__})"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    update_parser = sub.add_parser("update")
    update_parser.add_argument("--wait-until", metavar="HH:MM", help="wait for a busy producer until this Asia/Taipei time (default 22:00)")
    update_parser.add_argument("--no-wait", action="store_true", help="fail at once when the producer is busy")
    update_parser.add_argument("--force", action="store_true", help="rebuild even when inputs and code are unchanged since the current generation")
    update_parser.add_argument(
        "--workers", type=int, default=None, metavar="N", help="build processes (default: 4, fewer on a smaller machine); the files do not depend on it"
    )
    update_parser.add_argument(
        "--layout",
        choices=family.LAYOUTS,
        default=family.LAYOUT_SINGLE,
        help=f"{family.parts.LAYOUT}: store tables as bucket/year parts and hard-link parts unchanged since the previous "
        "partitioned generation, so a day writes only what changed; readers return the same rows (default: single)",
    )
    update_parser.add_argument("--no-reuse", action="store_true", help=f"with --layout {family.parts.LAYOUT}: write every part, link nothing")
    update_parser.add_argument(
        "--time-limit",
        type=float,
        default=DEFAULT_TIME_LIMIT_MINUTES,
        metavar="MINUTES",
        help=f"the whole run's time limit (default {DEFAULT_TIME_LIMIT_MINUTES}, the scheduled task's); waiting stops early enough "
        f"to leave a build its reserve, and a build that would not fit is deferred (exit {EXIT_DEFERRED}); 0 disables the budget",
    )
    sub.add_parser("status")
    hold = sub.add_parser("hold")
    hold.add_argument("--generation", required=True)
    hold.add_argument("--holder", required=True, help="short study id, e.g. pr17-pattern-scan")
    hold.add_argument("--reason", required=True)
    release = sub.add_parser("release")
    release.add_argument("--holder", required=True)
    measure = sub.add_parser("measure")
    measure.add_argument("--codes", type=int, default=50, help="number of symbols, taken evenly across the sorted list")
    measure.add_argument(
        "--workers",
        default=None,
        metavar="N[,N...]",
        help="one count: time with that many processes; several (e.g. 1,4): build each in memory and compare SHA-256",
    )
    compare = sub.add_parser("compare-layouts")
    compare.add_argument("--scratch", required=True, type=Path, help="an empty directory outside the shared root; three full builds go there")
    compare.add_argument("--workers", type=int, default=None, metavar="N", help="build processes (default: 4)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    LOGGER.info("starting %s pid=%d code_commit=%s", args.command, os.getpid(), _startup_commit())
    if args.command == "update":
        run_started = time.monotonic()
        finish_by: float | None = None
        budget_seconds: float | None = None
        if args.time_limit > 0:
            finish_by = run_started + args.time_limit * 60
            reserve = family.build_reserve_seconds()
            wait_budget = float(args.time_limit * 60 - reserve)
            budget_seconds = wait_budget
            LOGGER.info("time limit %.0f min, build reserve %.0fs: waiting for the producer at most %.0fs", args.time_limit, reserve, max(0.0, wait_budget))
        deadline = _wait_deadline(args.wait_until, args.no_wait, budget_seconds=budget_seconds)
        try:
            wait_for_producer_idle(deadline)
        except ProducerBusyError:
            LOGGER.error("finished update: producer still busy after %.0fs; exit %d", time.monotonic() - run_started, EXIT_PRODUCER_BUSY)
            return EXIT_PRODUCER_BUSY
        waited = time.monotonic() - run_started
        LOGGER.info("producer idle after waiting %.0fs", waited)
        try:
            result = family.update(
                producer_root=producer_data_root(),
                skip_unchanged=not args.force,
                waited_seconds=waited,
                finish_by=finish_by,
                workers=args.workers or family.default_workers(),
                layout=args.layout,
                reuse=not args.no_reuse,
            )
        except family.BuildBudgetError as error:
            LOGGER.error("finished update: deferred after %.0fs (%s); exit %d", time.monotonic() - run_started, error, EXIT_DEFERRED)
            return EXIT_DEFERRED
        LOGGER.info("finished update in %.0fs (waited %.0fs)", time.monotonic() - run_started, waited)
    elif args.command == "status":
        status = family.current_generation()
        result = {
            key: status[key]
            for key in ("generation", "asof", "codes", "calendar", "definition", "source_policy", "actions", "bases", "timings_seconds", "path")
        }
        result["io"] = status.get("io")  # absent on generations built before io was recorded
        technical = status.get("technical")
        result["technical"] = None if technical is None else {"definition": technical["definition"]["version"], "tables": technical["tables"]}
        result["holds"] = family.held_generations()
    elif args.command == "hold":
        result = family.hold_generation(args.generation, holder=args.holder, reason=args.reason)
    elif args.command == "release":
        result = {"released": family.release_generation(args.holder)}
    elif args.command == "compare-layouts":
        wait_for_producer_idle(None)
        result = family.compare_layouts(producer_data_root(), args.scratch, workers=args.workers or family.default_workers())
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))  # noqa: T201 - CLI receipt on stdout
        return 0 if result["identical"] else 1
    else:
        started = time.monotonic()
        bars, actions, _, _ = family.load_inputs(producer_data_root())
        loaded = time.monotonic()
        everything = sorted(bars["Code"].unique())
        step = max(1, len(everything) // args.codes)
        chosen = everything[::step][: args.codes]
        counts = [family.default_workers()] if args.workers is None else [int(value) for value in str(args.workers).split(",")]
        if len(counts) > 1:
            comparison = family.compare_workers(bars, actions, chosen, counts)
            print(json.dumps({"symbols_total": len(everything), **comparison}, ensure_ascii=False, indent=2))  # noqa: T201 - CLI receipt on stdout
            return 0 if comparison["identical"] else 1
        summary = family.compute(bars, actions, codes=chosen, workers=counts[0])
        elapsed = time.monotonic() - loaded
        result = {
            "symbols_measured": len(chosen),
            "workers": counts[0],
            "symbols_total": len(everything),
            "load_seconds": round(loaded - started, 1),
            "compute_seconds": round(elapsed, 1),
            "estimated_full_compute_seconds": round(elapsed / len(chosen) * len(everything), 0),
            "rows_per_basis": {basis: tally["rows"] for basis, tally in summary["bases"].items()},
            "technical_rows": {name: tally["rows"] for name, tally in summary["technical"]["tables"].items()},
        }
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))  # noqa: T201 - CLI receipt on stdout
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
