"""Runner of the revenue momentum study: count what the revenue can carry, then buy the 40 a month and put them beside 0050. Steps in `runbook.md`.

- `count`: prints the draft's five counts and the stop lines they cross; reads prices up to each deciding close, makes no return;
- `exposure`: prints the registry event to commit before the last step;
- `run`: once; counts again, stops if a line is crossed, and only then makes the returns.

Reads, all read-only: `reference_factor_adjusted` of one `adjusted-daily-v1` generation with `as_of=2026-10-12`, and of the
producer `monthly_revenue.sqlite` and the splits and capital reductions of `corporate_actions.sqlite`. Nothing is downloaded.

Usage:
    PYTHONPATH=. uv run python tasks/20270102-revenue-momentum/run.py count --workers N --out <file.json>
    PYTHONPATH=. uv run python tasks/20270102-revenue-momentum/run.py exposure --generation <g> --run-id <run>
    PYTHONPATH=. uv run python tasks/20270102-revenue-momentum/run.py run --generation <g> --run-id <run> --workers N --out <new folder>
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
from typing import Any, NamedTuple, cast

import pandas as pd

from research_core import study_counting_v1 as shared
from research_core import study_steps_v1 as steps
from research_core.evidence import read_json, validate_registry
from research_core.kit import market, trades
from research_core.live_producer import assert_producer_idle, readonly_sqlite
from research_core.maintained_adjusted_daily import current_generation
from research_core.producer_data import producer_data_root
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, fingerprint_inputs, write_run_receipt
from research_core.studies.revenue_momentum import portfolio, revenue, rules, summary
from research_core.studies.revenue_momentum.summary import STUDY
from StockProject.engine.data_loader import SHARE_COUNT_EVENTS

SCRIPT = Path(__file__).resolve()
FILES = ("monthly_revenue.sqlite", "corporate_actions.sqlite")
NOTE = (
    "Exploratory, no test: FinLab's revenue momentum, 40 stocks a month (#290), after costs, months bought 2015-02 to 2026-08. Main number: the average of "
    "(portfolio month minus 0050 month) times 12, its 95% range with each six months as one piece. Worth confirming: 5 points or more and a range above "
    "zero; short of useful: the whole range below 5; anything else cannot be told. Beside it, as an order of size only, the source's own lead of about 13. "
    "Already seen: all prices of the window and the source's published results. Not seen in this repository: any return split by revenue. Revenue is the "
    "latest version, known from the legal deadline on; the counts of `count` came first and crossed no stop line."
)


class Job(NamedTuple):
    code: str
    generation: str
    factors: Mapping[pd.Timestamp, float]


class Read(NamedTuple):
    stocks: list[rules.Stock]
    known: revenue.Revenue
    counts: dict[str, Any]
    unclear: list[str]


def stock_job(job: Job) -> rules.Stock:
    days = market.calendar()
    return rules.read(
        job.code, shared.read_on_calendar(job.code, market.ADJUSTED, job.generation, market.CUTOFF, days)[0], job.factors, days, rules.dates(days)
    )


def _paths() -> list[Path]:
    root = producer_data_root()
    if missing := [name for name in FILES if not (root / name).is_file()]:
        raise steps.StudyStop(f"{root} has no {missing}")
    return [root / name for name in FILES]


def split_factors(actions: pd.DataFrame) -> tuple[dict[str, dict[pd.Timestamp, float]], list[str]]:
    """Code -> day -> factor, and the events without one clear factor: those stay a jump in the price."""
    found: dict[str, dict[pd.Timestamp, float]] = {}
    unclear = []
    events: dict[tuple[str, str], set[float]] = {}
    for code, day, factor in zip(actions["code"].astype(str), actions["ex_date"].astype(str), actions["price_factor"].astype("float64"), strict=True):
        events.setdefault((code, day), set()).add(factor)
    for (code, day), factors in events.items():
        factor = factors.pop()
        if factors or not 0 < factor < float("inf"):
            unclear.append(f"{code} {day}")
        else:
            found.setdefault(code, {})[cast(pd.Timestamp, pd.Timestamp(day))] = factor
    return found, unclear


def _read(generation: str, workers: int) -> Read:
    """Everything up to the lists and the counts; no return is made here."""
    assert_producer_idle()
    with closing(readonly_sqlite(_paths()[0])) as connection:
        rows, versions = revenue.read_table(connection)
    marks = ", ".join("?" * len(SHARE_COUNT_EVENTS))
    query = f"SELECT code, ex_date, price_factor FROM corporate_actions WHERE event_type IN ({marks}) AND ex_date <= ?"  # noqa: S608
    with closing(readonly_sqlite(_paths()[1])) as connection:
        actions = pd.read_sql_query(query, connection, params=[*sorted(SHARE_COUNT_EVENTS), market.CUTOFF])
    factors, unclear = split_factors(actions)
    jobs = [Job(code, generation, factors.get(code, {})) for code in market.codes()]
    stocks = shared.run_in_chunks(stock_job, jobs, workers, idle=assert_producer_idle)
    known = revenue.grids(rows, [stock.code for stock in stocks])
    when = rules.dates(market.calendar())
    return Read(stocks, known, revenue.counts(stocks, known, rows, versions, when), [one for one in unclear if one.split()[0] in set(market.codes())])


# --- modes ----------------------------------------------------------------------------------------------------------------


def run_count(workers: int, out: Path) -> dict[str, Any]:
    status, merged = current_generation(), steps.merged_commits(STUDY, REPO_ROOT)
    found = _read(status["generation"], workers)
    told = {"generation": status["generation"], "merged_commits": merged, **found.counts, "splits_without_a_clear_factor": found.unclear}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(told, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    short = {**told, "3_enough_names": {name: value for name, value in told["3_enough_names"].items() if name != "by_month"}}
    return {"may_returns_be_read": not told["stop"], **short, "all_of_it": str(out)}


def _event(generation: str, run_id: str, recorded_on: str) -> dict[str, Any]:
    return steps.exposure_event(STUDY, steps.about(STUDY, run_id=run_id, generation=generation), recorded_on=recorded_on, note=NOTE)


def run_exposure(generation: str, run_id: str) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    return _event(generation, run_id, date.today().isoformat())


def run_study(generation: str, run_id: str, workers: int, out: Path) -> dict[str, Any]:
    merged = steps.merged_commits(STUDY, REPO_ROOT)  # refuses a registry that is not committed
    want = _event(generation, run_id, "")
    event: Mapping[str, Any] = next((one for one in validate_registry(read_json(REPO_ROOT / steps.REGISTRY))["events"] if one["id"] == want["id"]), {})
    if any(event.get(key) != value for key, value in want.items() if key != "recorded_on"):
        raise steps.StudyStop(f"no exposure event {want['id']} as `exposure` prints it; commit it before the returns are made")
    if out.exists():
        raise steps.RedoStep(f"{out} exists; use a new folder")
    started, days, about = time.perf_counter(), market.calendar(), steps.about(STUDY, run_id=run_id, generation=generation)
    sources = [SCRIPT, *(Path(str(module.__file__)).resolve() for module in (rules, revenue, portfolio, summary))]
    expected = code_identity(REPO_ROOT, sources=sources)
    inputs = fingerprint_inputs([InputSpec(path.stem, path, live_producer=True) for path in _paths()])  # before the read, checked again by the receipt
    found = _read(generation, workers)
    if found.counts["stop"]:
        raise steps.StudyStop(f"the revenue cannot carry the question, so no return is made: {found.counts['stop']}")
    fund, record = shared.read_on_calendar(market.FUND, market.ADJUSTED, generation, market.CUTOFF, days)
    told, picks = summary.summarize(found.stocks, found.known, rules.dates(days), trades.fund_prices(fund), days)
    out.mkdir(parents=True)
    results = {"picks": out / "picks.parquet", "summary": out / "summary.json"}
    picks.to_parquet(results["picks"], compression="zstd", index=False)
    wall = round(time.perf_counter() - started, 1)
    head = {**about, "commit": expected["commit"], "merged_commits": merged, "stocks_read": len(found.stocks), "wall_seconds": wall}
    text = json.dumps({**head, **told, "counts": found.counts}, ensure_ascii=False, indent=2, allow_nan=False)
    results["summary"].write_text(text + "\n", encoding="utf-8", newline="\n")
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
    count, exposure, run = (modes.add_parser(name) for name in ("count", "exposure", "run"))
    for mode in (exposure, run):
        mode.add_argument("--generation", required=True)
        mode.add_argument("--run-id", required=True)
    for mode in (count, run):
        mode.add_argument("--workers", type=int, required=True)
        mode.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    if args.mode == "count":
        found = run_count(args.workers, args.out)
    elif args.mode == "exposure":
        found = run_exposure(args.generation, args.run_id)
    else:
        found = run_study(args.generation, args.run_id, args.workers, args.out)
    print(json.dumps(found, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
