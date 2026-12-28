"""Runner of the CORE stop study: count what is known at t0, then trade, then tell. Steps in `runbook.md`, in this order:

- `check`: the registration and every program are merged and unchanged here; prints the current generation;
- `probe`: 20 stocks counted with 1, 2 and 4 workers (the tables must be equal), with times;
- `count`: the cooled CORE events of every stock, from days up to t0 only;
- `exposure`: prints the registry event to commit before anything below;
- `trade`: buys and sells every counted event; prints and writes only how much is known (`known.json`), no money;
- `summary`: the averages and everything else the registration lists, once, with a receipt.

Reads, all read-only: `reference_factor_adjusted` of one `adjusted-daily-v1` generation with `as_of=2026-10-12`. No step
keeps per-stock files; an interrupted one is run again into a new folder.

Usage:
    PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py check
    PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py probe --generation <g>
    PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py count --generation <g> --run-id <run> --out <new folder> --workers N
    PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py exposure --counts <folder>
    PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py trade --counts <folder> --out <new folder> --workers N
    PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py summary --counts <folder> --trades <folder> --out <new folder>
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

import pandas as pd
from pandas.testing import assert_frame_equal

from research_core import core_stop_summary_v1 as report
from research_core import core_stop_trades_v1 as trades
from research_core import momentum_only_v1 as mo
from research_core import study_counting_v1 as shared
from research_core import study_steps_v1 as steps
from research_core.core_stop_study_v1 import COMPARISON, CUTOFF, SIDE, STUDY
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import current_generation
from research_core.run_receipt import REPO_ROOT, code_identity, fingerprint_inputs, write_run_receipt
from research_core.strength_flags_run_v1 import representative_codes

SCRIPT = Path(__file__).resolve()
CAL = mo.pr17_calendar()
BASIS = "reference_factor_adjusted"
FUND = "0050"
WORKER_COUNTS = (1, 2, 4)
KEY = ("comparison", "side", "code", "t0")
TRADES = "trades"  # the table with every set of rules, beside `labels`, which has the main rules' unknown reasons


class CountJob(NamedTuple):
    code: str
    generation: str


class TradeJob(NamedTuple):
    code: str
    events: tuple[tuple[int, float], ...]
    fund: tuple[Any, Any]
    permit: steps.OutcomePermit


def _read(code: str, generation: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    return shared.read_on_calendar(code, BASIS, generation, CUTOFF, CAL)


def count_job(job: CountJob) -> tuple[pd.DataFrame, dict[str, int]]:
    return trades.core_events(job.code, _read(job.code, job.generation)[0])


def trade_job(job: TradeJob) -> pd.DataFrame:
    return trades.trade_stock(job.permit, job.code, _read(job.code, str(job.permit.about["generation"]))[0], job.events, job.fund)


def _new_folder(out: Path) -> None:
    if out.exists() and any(out.iterdir()):
        raise steps.RedoStep(f"{out} is not empty; use a new folder")


def _counts(folder: Path) -> steps.Step:
    return steps.read_steps(STUDY, {steps.COUNTS: folder})[steps.COUNTS]


# --- modes ----------------------------------------------------------------------------------------------------------------


def run_check() -> dict[str, Any]:
    status = current_generation()
    return {"merged_commits": steps.merged_commits(STUDY, REPO_ROOT), "generation": status["generation"], "asof": status["asof"]}


def run_probe(generation: str) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    codes = representative_codes(mo.pr17_codes())
    jobs = [CountJob(code, generation) for code in codes]
    tried, first = [], None
    for workers in WORKER_COUNTS:
        started = time.perf_counter()
        results = shared.run_in_chunks(count_job, jobs, workers, idle=assert_producer_idle)
        wall = time.perf_counter() - started
        first = first or results
        for (table, tally), (other, again) in zip(first, results, strict=True):
            assert_frame_equal(table, other, check_exact=True)
            if tally != again:
                raise AssertionError(f"tallies differ with {workers} workers")
        tried.append({"workers": workers, "wall_seconds": round(wall, 1), "full_run_minutes": round(wall * len(mo.pr17_codes()) / len(codes) / 60, 1)})
    return {"stocks": len(codes), "equal_with_every_worker_count": True, "count": tried}


def run_count(generation: str, run_id: str, out: Path, workers: int) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    _new_folder(out)
    commit = str(code_identity(REPO_ROOT)["commit"])
    codes, started = mo.pr17_codes(), time.perf_counter()
    _, record = _read(codes[0], generation)  # a wrong generation stops here, before a folder exists
    steps.start_step(out, steps.COUNTS, steps.about(STUDY, run_id=run_id, generation=generation), commit=commit)
    results = shared.run_in_chunks(count_job, [CountJob(code, generation) for code in codes], workers, idle=assert_producer_idle)
    events = pd.concat([table for table, _ in results], ignore_index=True)
    first, last = trades.sample_days(CAL)
    summary = {
        "run_id": run_id, "generation": generation, "commit": commit, "shared_data": record, "workers": workers,
        "wall_seconds": round(time.perf_counter() - started, 1), "first_t0": str(CAL[first].date()), "last_t0": str(CAL[last].date()),
        "stocks_read": len(codes), "events": len(events), "stocks_with_events": int(events["code"].nunique()),
        "events_by_year": {str(k): int(v) for k, v in events["year"].value_counts().sort_index().items()},
        **{name: sum(tally[name] for _, tally in results) for name in results[0][1]},
    }  # fmt: skip
    shared.write_json(out / "summary.json", summary)
    planned = events[["code", "t0"]].assign(comparison=COMPARISON, side=SIDE, weight=1.0)
    steps.finish_step(out, {"events": (events, ("code", "t0")), steps.PLANNED: (planned, KEY)})
    return {**summary, "out": str(out)}


def run_exposure(folder: Path) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    note = (
        "Describes only: net result of buying cooled CORE events and holding a year, or selling by S02, S05 or S11, beside 0050. "
        "No test, no ranking, no candidate. Already seen before: all prices of the window; that CORE was chosen on it; "
        "the shares of later doublers that had shown an S02 or S05 signal first "
        "(20261024-strength-weakening-flags). Not seen: any purchase, sale or net result of these events. Dates after 2026-10-12 are not read."
    )
    return steps.exposure_event(STUDY, _counts(folder).about, recorded_on=date.today().isoformat(), note=note)


def run_trade(folder: Path, out: Path, workers: int) -> dict[str, Any]:
    counts = _counts(folder)
    permit = steps.open_outcomes(STUDY, counts, REPO_ROOT)
    _new_folder(out)
    commit, generation = str(code_identity(REPO_ROOT)["commit"]), str(permit.about["generation"])
    events, started = counts.table("events"), time.perf_counter()
    reference, record = _read(FUND, generation)
    fund, light = trades.fund_opens(reference), replace(permit, planned=permit.planned.head(0))
    steps.start_step(out, steps.LABELS, permit.about, commit=commit)
    jobs = [TradeJob(str(code), tuple(zip(part["t0"].tolist(), part["close0"].tolist(), strict=True)), fund, light) for code, part in events.groupby("code")]
    found = pd.concat(shared.run_in_chunks(trade_job, jobs, workers, idle=assert_producer_idle), ignore_index=True)
    table = found.merge(events[["code", "t0", "year"]], on=["code", "t0"], how="left", validate="many_to_one")
    main = table.loc[table["rules"].eq("main")]
    labels = main[["code", "t0"]].assign(comparison=COMPARISON, side=SIDE, unknown_reason=main["status"].where(main["status"].isin(report.NOT_KNOWN), None))
    known = report.known_report(main)
    shared.write_json(out / "known.json", {
        **permit.about, "commit": commit, "shared_data": record, "workers": workers, "wall_seconds": round(time.perf_counter() - started, 1),
        "planned": steps.unknown_rates(permit, labels), **known,
    })  # fmt: skip
    steps.finish_step(out, {steps.LABELS: (labels, permit.key), TRADES: (table, ("rules", "code", "t0"))})
    return {**known, "out": str(out)}


def run_summary(folder: Path, trades_folder: Path, out: Path) -> dict[str, Any]:
    counts = _counts(folder)
    permit = steps.open_outcomes(STUDY, counts, REPO_ROOT)
    _new_folder(out)
    traded = steps.read_steps(STUDY, {steps.COUNTS: folder, steps.LABELS: trades_folder})[steps.LABELS]
    steps.comparable_labels(permit, traded)  # the same run, after its exposure, and every counted event is there
    expected = code_identity(REPO_ROOT)
    summary = {**permit.about, "commit": expected["commit"], "counts_commit": counts.commit, "trades_commit": traded.commit}
    summary |= report.summarize(traded.table(TRADES), CAL)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "summary.json"
    shared.write_json(path, summary)
    write_run_receipt(
        out / "run_receipt.json",
        run_id=f"{permit.about['run_id']}-summary",
        definition=STUDY.definition,
        parameters=dict(permit.about),
        inputs=fingerprint_inputs([]),
        results={"summary": path},
        preregistration=REPO_ROOT / STUDY.registration,
        shared_data=[shared.read_json(trades_folder / "known.json")["shared_data"]],
        sources=[SCRIPT],
        expected_code=expected,
        repo_root=REPO_ROOT,
    )
    return {"headline": summary["headline"], "out": str(out)}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    needs: Mapping[str, tuple[str, ...]] = {
        "check": (), "probe": ("generation",), "count": ("generation", "run-id", "out", "workers"), "exposure": ("counts",),
        "trade": ("counts", "out", "workers"), "summary": ("counts", "trades", "out"),
    }  # fmt: skip
    for name, options in needs.items():
        mode = modes.add_parser(name)
        for option in options:
            mode.add_argument(f"--{option}", required=True, type={"workers": int, "generation": str, "run-id": str}.get(option, Path))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stderr)
    values = {name.replace("-", "_"): getattr(args, name.replace("-", "_")) for name in needs[args.mode]}
    if args.mode == "check":
        result = run_check()
    elif args.mode == "probe":
        result = run_probe(**values)
    elif args.mode == "count":
        result = run_count(**values)
    elif args.mode == "exposure":
        result = run_exposure(values["counts"])
    elif args.mode == "trade":
        result = run_trade(values["counts"], values["out"], values["workers"])
    else:
        result = run_summary(values["counts"], values["trades"], values["out"])
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
