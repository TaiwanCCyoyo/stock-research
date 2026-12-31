"""Runner of the CORE entry study: add two conditions to the saved purchases, count, then join the money. Steps in `runbook.md`.

- `check`: the registration and every program are merged and unchanged here, and the finished study's tables are whole;
- `probe`: 20 stocks read with 1, 2 and 4 workers (the values must be equal), with times;
- `count`: ranks every eligible stock of every day, gives each of the 5,503 events its two conditions, counts each group;
- `what_would_show.py --counts … --out …` (its own file): how far apart luck alone puts groups of these sizes;
- `exposure`: prints the registry event to commit before the last step;
- `summary`: joins the saved results, once, and writes the numbers, the headline and the receipt.

Reads, all read-only: `reference_factor_adjusted` of one `adjusted-daily-v1` generation with `as_of=2026-10-12`, today's
official industries, and the finished study's `counts-core-20261228` and `trades-core-20261228` under `--saved`. The
earlier purchases, sales and results are never made again or changed. No step keeps per-stock files.

Usage:
    PYTHONPATH=. uv run python tasks/20261228-core-entry-conditions/run.py check --saved <folder>
    PYTHONPATH=. uv run python tasks/20261228-core-entry-conditions/run.py probe --saved <folder> --generation <g>
    PYTHONPATH=. uv run python tasks/20261228-core-entry-conditions/run.py count --saved <folder> --generation <g> --run-id <run> --out <new folder> --workers N
    PYTHONPATH=. uv run python tasks/20261228-core-entry-conditions/run.py exposure --counts <folder>
    PYTHONPATH=. uv run python tasks/20261228-core-entry-conditions/run.py summary --counts <folder> --saved <folder> --luck <file> --out <new folder>
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import pandas as pd

from research_core import core_entry_conditions_v1 as conditions
from research_core import core_entry_summary_v1 as report
from research_core import momentum_only_v1 as mo
from research_core import study_counting_v1 as shared
from research_core import study_steps_v1 as steps
from research_core.core_entry_conditions_v1 import COMPARISON, CUTOFF, SIDE, STUDY
from research_core.core_stop_study_v1 import STUDY as SAVED_STUDY
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import current_generation
from research_core.run_receipt import REPO_ROOT, code_identity, fingerprint_inputs, write_run_receipt
from research_core.strength_flags_run_v1 import representative_codes

SCRIPT = Path(__file__).resolve()
CAL = mo.pr17_calendar()
BASIS = "reference_factor_adjusted"
FUND = "0050"
WORKER_COUNTS = (1, 2, 4)
SAVED_RUN = "core-20261228"
EVENTS, COMPARABLE = 5503, 5406  # published in tasks/20261228-core-stop-net-return/report.md
PUBLISHED = "tasks/20261228-core-stop-net-return/results/summary.json"
KEY = ("comparison", "side", "code", "t0")
TABLE = "conditions"


class Job(NamedTuple):
    code: str
    generation: str
    t0: tuple[int, ...]


def _read(code: str, generation: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    return shared.read_on_calendar(code, BASIS, generation, CUTOFF, CAL)


def stock_job(job: Job) -> conditions.StockDays:
    return conditions.stock_days(job.code, _read(job.code, job.generation)[0], job.t0)


# --- the finished study's tables ------------------------------------------------------------------------------------------------


def _saved(folder: Path) -> dict[str, steps.Step]:
    found = steps.read_steps(SAVED_STUDY, {steps.COUNTS: folder / f"counts-{SAVED_RUN}", steps.LABELS: folder / f"trades-{SAVED_RUN}"})
    if (run := found[steps.COUNTS].about["run_id"]) != SAVED_RUN:
        raise steps.StudyStop(f"{folder} holds run {run}, the registration names {SAVED_RUN}")
    return found


def _saved_events(folder: Path) -> pd.DataFrame:
    """Every counted event of the finished study and whether its year's result can be put beside 0050; no amounts."""
    saved = _saved(folder)
    trades = _saved_trades(saved)
    ready = trades[["code", "t0"]].assign(comparable=trades["status"].eq("complete") & trades["fund"].notna())
    events = saved[steps.COUNTS].table("events").merge(ready, on=["code", "t0"], how="outer", validate="one_to_one")
    have = (len(events), int(events["comparable"].eq(True).sum()))
    if have != (EVENTS, COMPARABLE) or events.isna().to_numpy().any():
        raise steps.StudyStop(f"the saved tables have {have} events and comparable ones, the report published {(EVENTS, COMPARABLE)}")
    return events.astype({"t0": np.int64, "year": np.int64, "comparable": bool}).sort_values(["code", "t0"]).reset_index(drop=True)


def _saved_trades(saved: Mapping[str, steps.Step]) -> pd.DataFrame:
    table = saved[steps.LABELS].table("trades")
    return table.loc[table["rules"].eq("main")].reset_index(drop=True)


# --- modes ----------------------------------------------------------------------------------------------------------------------


def _jobs(codes: Sequence[str], generation: str, events: pd.DataFrame) -> list[Job]:
    days = {str(code): tuple(int(day) for day in part["t0"]) for code, part in events.groupby("code")}
    return [Job(code, generation, days.get(code, ())) for code in codes]


def _new_folder(out: Path) -> None:
    if out.exists() and any(out.iterdir()):
        raise steps.RedoStep(f"{out} is not empty; use a new folder")


def run_check(saved: Path) -> dict[str, Any]:
    status, merged = current_generation(), steps.merged_commits(STUDY, REPO_ROOT)
    return {"merged_commits": merged, "generation": status["generation"], "asof": status["asof"], "saved_events": len(_saved_events(saved))}


def run_probe(saved: Path, generation: str) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    codes = representative_codes(mo.pr17_codes())
    jobs = _jobs(codes, generation, _saved_events(saved))
    tried, first = [], None
    for workers in WORKER_COUNTS:
        started = time.perf_counter()
        results = shared.run_in_chunks(stock_job, jobs, workers, idle=assert_producer_idle)
        wall = time.perf_counter() - started
        first = first or results
        for one, other in zip(first, results, strict=True):
            for name in ("eligible", "ret120", "close0", "core"):
                np.testing.assert_array_equal(getattr(one, name), getattr(other, name))
        tried.append({"workers": workers, "wall_seconds": round(wall, 1), "full_run_minutes": round(wall * len(mo.pr17_codes()) / len(codes) / 60, 1)})
    return {"stocks": len(codes), "equal_with_every_worker_count": True, "read": tried}


def run_count(saved: Path, generation: str, run_id: str, out: Path, workers: int) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    _new_folder(out)
    commit = str(code_identity(REPO_ROOT)["commit"])
    events, codes, started = _saved_events(saved), mo.pr17_codes(), time.perf_counter()
    if strangers := sorted(set(events["code"]) - set(codes)):
        raise steps.StudyStop(f"saved events of stocks outside the universe: {strangers[:5]}")
    fund, record = _read(FUND, generation)  # a wrong generation, or 0050 without its split, stops here
    up = conditions.market_states(fund, sorted(set(events["t0"].tolist())))
    known_industries = shared.read_industries()
    industries = {code: known_industries.get(code) or "unknown" for code in codes}
    steps.start_step(out, steps.COUNTS, steps.about(STUDY, run_id=run_id, generation=generation), commit=commit)
    stocks = shared.run_in_chunks(stock_job, _jobs(codes, generation, events), workers, idle=assert_producer_idle)
    strength = conditions.industry_strength(stocks, CAL, industries)
    table = conditions.with_conditions(events, stocks, strength, industries, up, CAL)
    summary = {
        "run_id": run_id, "generation": generation, "commit": commit, "shared_data": record, "workers": workers,
        "wall_seconds": round(time.perf_counter() - started, 1), "stocks_read": len(stocks), "industries_read_on": date.today().isoformat(),
        "stocks_without_industry": sum(value in conditions.UNKNOWN_INDUSTRIES for value in industries.values()),
        "saved": dict(_saved(saved)[steps.LABELS].about), "known": conditions.known_report(table),
    }  # fmt: skip
    shared.write_json(out / "summary.json", summary)
    planned = table[["code", "t0"]].assign(comparison=COMPARISON, side=SIDE, weight=1.0)
    listed = pd.DataFrame({"code": list(industries), "industry": list(industries.values())})
    steps.finish_step(out, {TABLE: (table, ("code", "t0")), "industries": (listed, ("code",)), steps.PLANNED: (planned, KEY)})
    return {**summary, "out": str(out)}


def _counts(folder: Path) -> steps.Step:
    return steps.read_steps(STUDY, {steps.COUNTS: folder})[steps.COUNTS]


def run_exposure(counts: Path) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    note = (
        "Exploratory, no test: the saved one-year net results of the cooled CORE events (20261228-core-stop-net-return) minus 0050, split by "
        "whether their industry was strong together (HOT) and whether 0050 was above its 200-day average. Only HOT may be called worth confirming, "
        "by the rule fixed in the registration. Already seen: all prices of the window; that CORE was chosen on it; the average of all events and of "
        "each year. Not seen: any result split by either condition. After this, CORE with HOT of 20261024-tenbagger-drivers counts as seen too. "
        "Dates after 2026-10-12 are not read."
    )
    return steps.exposure_event(STUDY, _counts(counts).about, recorded_on=date.today().isoformat(), note=note)


def run_summary(counts: Path, saved: Path, luck: Path, out: Path) -> dict[str, Any]:
    step = _counts(counts)
    permit = steps.open_outcomes(STUDY, step, REPO_ROOT)
    _new_folder(out)
    counted, chance = shared.read_json(counts / "summary.json"), shared.read_json(luck)
    if chance["run_id"] != permit.about["run_id"]:
        raise steps.RedoStep(f"{luck} is about run {chance['run_id']}; run what_would_show.py again on these counts")
    before = _saved(saved)
    if dict(before[steps.LABELS].about) != counted["saved"]:
        raise steps.RedoStep("the saved trades are not the ones these counts used; count again")
    expected = code_identity(REPO_ROOT)
    told = report.summarize(step.table(TABLE), counted["known"], _saved_trades(before), chance)
    published = shared.read_json(REPO_ROOT / PUBLISHED)["groups"]["hold"]["same_events_as_fund"]
    have = (told["all"]["trades"], told["all"]["excess_mean"])
    if have[0] != published["n"] or not math.isclose(have[1], published["mean_minus_fund"], rel_tol=1e-9):
        raise steps.StudyStop(f"all events together give {have}, the finished study published {(published['n'], published['mean_minus_fund'])}")
    out.mkdir(parents=True, exist_ok=True)
    path = out / "summary.json"
    shared.write_json(path, {**permit.about, "commit": expected["commit"], "counts_commit": step.commit, "saved": counted["saved"], **told})
    write_run_receipt(
        out / "run_receipt.json",
        run_id=f"{permit.about['run_id']}-summary",
        definition=STUDY.definition,
        parameters={**permit.about, "saved": counted["saved"]},
        inputs=fingerprint_inputs([]),
        results={"summary": path},
        preregistration=REPO_ROOT / STUDY.registration,
        shared_data=[counted["shared_data"]],
        sources=[SCRIPT],
        expected_code=expected,
        repo_root=REPO_ROOT,
    )
    return {"headline": told["headline"], "out": str(out)}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    needs: dict[str, tuple[Callable[..., dict[str, Any]], tuple[str, ...]]] = {
        "check": (run_check, ("saved",)),
        "probe": (run_probe, ("saved", "generation")),
        "count": (run_count, ("saved", "generation", "run_id", "out", "workers")),
        "exposure": (run_exposure, ("counts",)),
        "summary": (run_summary, ("counts", "saved", "luck", "out")),
    }
    for name, (_, options) in needs.items():
        mode = modes.add_parser(name)
        for option in options:
            mode.add_argument(f"--{option.replace('_', '-')}", required=True, type={"workers": int, "generation": str, "run_id": str}.get(option, Path))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stderr)
    function, options = needs[args.mode]
    print(json.dumps(function(**{name: getattr(args, name) for name in options}), ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
