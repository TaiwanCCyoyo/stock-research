"""Runner of the dense-zone study: read every stock once, buy and sell by the agreed rule, put it beside 0050. Steps in `runbook.md`.

- `check`: the registration and programs are merged and unchanged here, and every share count is there; prints no price;
- `exposure`: prints the registry event to commit before the last step;
- `run`: once; every purchase, its look-alikes, the numbers of the report, the headline and the receipt.

Reads, all read-only: `reference_factor_adjusted` and the split factors of `permanent_adjusted` of one `adjusted-daily-v1`
generation with `as_of=2026-10-12`, and the producer's `issued_shares.sqlite`. Nothing after 2026-10-12 is read.

Usage:
    PYTHONPATH=. uv run python tasks/20270101-dense-zone-entry/run.py check
    PYTHONPATH=. uv run python tasks/20270101-dense-zone-entry/run.py exposure --generation <g> --run-id <run>
    PYTHONPATH=. uv run python tasks/20270101-dense-zone-entry/run.py run --generation <g> --run-id <run> --workers N --out <new folder>
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections.abc import Mapping, Sequence
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import pandas as pd

from research_core import study_counting_v1 as shared
from research_core import study_steps_v1 as steps
from research_core.evidence import read_json, validate_registry
from research_core.kit import market, trades, turnover
from research_core.live_producer import assert_producer_idle, readonly_sqlite
from research_core.maintained_adjusted_daily import current_generation
from research_core.producer_data import producer_data_root
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, fingerprint_inputs, write_run_receipt
from research_core.studies.dense_zone_entry import purchases, rules, summary
from research_core.studies.dense_zone_entry.summary import STUDY

SCRIPT = Path(__file__).resolve()
NOTE = (
    "Exploratory, no test: the first daily bounce from a dense volume zone with the stop under it (#285), after costs, per planned loss. The place helps "
    "when purchases beat bounces of the same week from a low in no zone by 0.15 or more on average, each minus 0050 over its own days, with a 99% range "
    "(the signal year is the only independent piece) above zero and look-alikes for at least half; a range wholly below 0.15 says it does not; anything "
    "else cannot be told. Beside 0050 is told first and apart. Already seen: all prices of the window, and the weekly version of the rule (#284). "
    "Not seen: any purchase of this one."
)


class Job(NamedTuple):
    code: str
    generation: str
    issued: Mapping[int, int]


def _days() -> pd.DatetimeIndex:
    return market.calendar()


def stock_job(job: Job) -> rules.Stock:
    days = _days()
    reference = shared.read_on_calendar(job.code, market.ADJUSTED, job.generation, market.CUTOFF, days)[0]
    factor = shared.read_on_calendar(job.code, "permanent_adjusted", job.generation, market.CUTOFF, days)[0]["restatement_factor"]
    return rules.read(job.code, reference, factor.to_numpy(dtype=np.float64, na_value=np.nan), job.issued, days)


def shares_file() -> Path:
    return producer_data_root() / "issued_shares.sqlite"


def share_counts() -> dict[str, dict[int, int]]:
    """Of every year end before a year that can have a signal; the study has no version without them."""
    days = _days()
    years = market.years(days)
    assert_producer_idle()
    with closing(readonly_sqlite(shares_file())) as connection:
        found, missing = turnover.read_issued(connection, range(int(years[0]), int(years[rules.last_signal(days)])))
    if missing:
        raise steps.StudyStop(f"no share counts for {missing}")
    return found


# --- modes ----------------------------------------------------------------------------------------------------------------


def run_check() -> dict[str, Any]:
    status, merged, days = current_generation(), steps.merged_commits(STUDY, REPO_ROOT), _days()
    found = share_counts()
    return {
        "merged_commits": merged, "generation": status["generation"], "asof": status["asof"], "last_signal": str(days[rules.last_signal(days)])[:10],
        "stocks_of_the_universe_with_a_count": sum(code in found for code in market.codes()),
    }  # fmt: skip


def _event(generation: str, run_id: str, recorded_on: str) -> dict[str, Any]:
    return steps.exposure_event(STUDY, steps.about(STUDY, run_id=run_id, generation=generation), recorded_on=recorded_on, note=NOTE)


def run_exposure(generation: str, run_id: str) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    share_counts()
    return _event(generation, run_id, date.today().isoformat())


def run_study(generation: str, run_id: str, workers: int, out: Path) -> dict[str, Any]:
    merged = steps.merged_commits(STUDY, REPO_ROOT)  # refuses a registry that is not committed
    want = _event(generation, run_id, "")
    event: Mapping[str, Any] = next((one for one in validate_registry(read_json(REPO_ROOT / steps.REGISTRY))["events"] if one["id"] == want["id"]), {})
    if any(event.get(key) != value for key, value in want.items() if key != "recorded_on"):
        raise steps.StudyStop(f"no exposure event {want['id']} as `exposure` prints it; commit it before the results are made")
    if out.exists():
        raise steps.RedoStep(f"{out} exists; use a new folder")
    started, days, about = time.perf_counter(), _days(), steps.about(STUDY, run_id=run_id, generation=generation)
    sources = [SCRIPT, *(Path(str(module.__file__)).resolve() for module in (rules, purchases, summary))]
    expected = code_identity(REPO_ROOT, sources=sources)
    inputs = fingerprint_inputs([InputSpec("issued_shares", shares_file())])  # taken before the read, checked again by the receipt
    issued = share_counts()
    fund_rows, record = shared.read_on_calendar(market.FUND, market.ADJUSTED, generation, market.CUTOFF, days)
    jobs = [Job(code, generation, issued.get(code, {})) for code in market.codes()]
    stocks = {one.code: one for one in shared.run_in_chunks(stock_job, jobs, workers, idle=assert_producer_idle)}
    found = purchases.everything(stocks, trades.fund_prices(fund_rows), days)
    told = summary.summarize(found)
    out.mkdir(parents=True)
    results = {"summary": out / "summary.json"}
    for name in ("main", "others", "bounces"):
        results[name] = out / f"{name}.parquet"
        getattr(found, name).to_parquet(results[name], compression="zstd", index=False)
    wall = round(time.perf_counter() - started, 1)
    head = {**about, "commit": expected["commit"], "merged_commits": merged, "stocks_read": len(stocks), "wall_seconds": wall}
    results["summary"].write_text(json.dumps({**head, **told}, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    write_run_receipt(
        out / "run_receipt.json",
        run_id=run_id,
        definition=STUDY.definition,
        parameters=about,
        inputs=inputs,
        results=results,
        preregistration=REPO_ROOT / STUDY.registration,
        shared_data=[record],
        sources=sources,
        expected_code=expected,
        repo_root=REPO_ROOT,
    )
    return {"headline": told["headline"], "out": str(out), "wall_seconds": wall}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    _, exposure, run = (modes.add_parser(name) for name in ("check", "exposure", "run"))
    for mode in (exposure, run):
        mode.add_argument("--generation", required=True)
        mode.add_argument("--run-id", required=True)
    run.add_argument("--workers", type=int, required=True)
    run.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    if args.mode == "check":
        found = run_check()
    elif args.mode == "exposure":
        found = run_exposure(args.generation, args.run_id)
    else:
        found = run_study(args.generation, args.run_id, args.workers, args.out)
    print(json.dumps(found, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
