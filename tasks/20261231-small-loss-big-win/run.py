"""Runner of the small-loss study: read every stock once, buy and sell by the agreed rule, put it beside 0050. Steps in `runbook.md`.

- `check`: the registration and programs are merged and unchanged here; which year-end share counts there are; prints no price;
- `probe`: 20 stocks read with 1, 2 and 4 workers (the values must be equal), with times; nothing is bought;
- `exposure`: prints the registry event to commit before the last step;
- `run`: once; every purchase, the numbers of the report, the headline and the receipt.

Reads, all read-only: `reference_factor_adjusted` and the split factors of `permanent_adjusted` of one `adjusted-daily-v1`
generation with `as_of=2026-10-12`, and the producer's `issued_shares.sqlite`. Nothing after 2026-10-12 is read.

Usage:
    PYTHONPATH=. uv run python tasks/20261231-small-loss-big-win/run.py check
    PYTHONPATH=. uv run python tasks/20261231-small-loss-big-win/run.py probe --generation <g>
    PYTHONPATH=. uv run python tasks/20261231-small-loss-big-win/run.py exposure --generation <g> --run-id <run>
    PYTHONPATH=. uv run python tasks/20261231-small-loss-big-win/run.py run --generation <g> --run-id <run> --workers N --out <new folder>

`--without-shares` on `exposure` and `run` is the draft's fallback for share counts that cannot be had: step 1 keeps only
the traded value and P5 is not made. Each refuses the other case, so a failed download never changes the rule in silence.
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
from research_core.kit import market, trades
from research_core.live_producer import assert_producer_idle, readonly_sqlite
from research_core.maintained_adjusted_daily import current_generation
from research_core.producer_data import producer_data_root
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, fingerprint_inputs, write_run_receipt
from research_core.strength_flags_run_v1 import representative_codes
from research_core.studies.small_loss_big_win import purchases, rules, summary
from research_core.studies.small_loss_big_win.summary import STUDY

SCRIPT = Path(__file__).resolve()
MARKETS = ("TWSE", "TPEx")
WORKER_COUNTS = (1, 2, 4)
NOTE = (
    "Exploratory, no test: the weekly pullback rule of the direction draft (#279), bought and sold after costs, minus 0050 on the same days, per planned "
    "loss. Holds needs 0.1 or more on average, a 99% range (the signal year is the only independent piece) above zero, and more than look-alikes of the same "
    "week for at least half of the purchases; a range wholly below 0.1 fails; anything else cannot be told. Already seen: all prices of the window, and that "
    "the three stops of the CORE study made less than holding. Not seen: any purchase of this weekly rule. Dates after 2026-10-12 are not read."
)


class Job(NamedTuple):
    code: str
    generation: str
    shares: Mapping[int, int]


def _days() -> pd.DatetimeIndex:
    return market.calendar()


def stock_job(job: Job) -> rules.Stock:
    days = _days()
    reference = shared.read_on_calendar(job.code, market.ADJUSTED, job.generation, market.CUTOFF, days)[0]
    factor = shared.read_on_calendar(job.code, "permanent_adjusted", job.generation, market.CUTOFF, days)[0]["restatement_factor"]
    return rules.read_bars(job.code, reference, factor.to_numpy(dtype=np.float64, na_value=np.nan), job.shares, days)


# --- shares issued ------------------------------------------------------------------------------------------------------


def shares_file() -> Path:
    return producer_data_root() / "issued_shares.sqlite"


def share_years() -> range:
    """The year ends the signals need: the year before the first one with 52 weeks behind it, to the year before the last."""
    years = market.years(_days())
    return range(int(years[0]), int(years[purchases.last_signal(_days())]))


def read_shares(path: Path) -> tuple[dict[str, dict[int, int]], list[str]]:
    """code -> year -> shares of the year's end, and the market-years that are not there."""
    needed = [(name, year) for year in share_years() for name in MARKETS]
    if not path.is_file():
        return {}, [f"{name} {year}" for name, year in needed]
    with closing(readonly_sqlite(path)) as connection:
        table = pd.read_sql_query("SELECT market, code, date, shares FROM issued_shares", connection)
    table = table.assign(year=table["date"].str[:4].astype(int))
    if table.duplicated(["code", "year"]).any():
        raise steps.StudyStop("a stock has two share counts for one year end")
    have = set(zip(table["market"], table["year"], strict=True))
    found: dict[str, dict[int, int]] = {}
    for code, year, count in zip(table["code"], table["year"], table["shares"], strict=True):
        found.setdefault(str(code), {})[int(year)] = int(count)
    return found, [f"{name} {year}" for name, year in needed if (name, year) not in have]


def _shares(without: bool) -> dict[str, dict[int, int]]:
    found, missing = read_shares(shares_file())
    if missing and not without:
        raise steps.StudyStop(f"no share counts for {missing}; fetch them, or use the draft's fallback --without-shares")
    if without and not missing:
        raise steps.StudyStop("every share count is there; the fallback is only for counts that cannot be had")
    return {} if without else found


# --- modes ----------------------------------------------------------------------------------------------------------------


def run_check() -> dict[str, Any]:
    status, merged = current_generation(), steps.merged_commits(STUDY, REPO_ROOT)
    found, missing = read_shares(shares_file())
    universe = market.codes()
    return {
        "merged_commits": merged, "generation": status["generation"], "asof": status["asof"], "last_signal": str(_days()[purchases.last_signal(_days())])[:10],
        "share_counts_missing": missing,
        "stocks_of_the_universe_with_a_count": {year: sum(year in found.get(code, {}) for code in universe) for year in share_years()},
    }  # fmt: skip


def run_probe(generation: str) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    codes, found = representative_codes(market.codes()), read_shares(shares_file())[0]
    jobs = [Job(code, generation, found.get(code, {})) for code in codes]
    tried, first = [], None
    for workers in WORKER_COUNTS:
        started = time.perf_counter()
        results = shared.run_in_chunks(stock_job, jobs, workers, idle=assert_producer_idle)
        wall = time.perf_counter() - started
        first = first or results
        for one, other in zip(first, results, strict=True):
            for speed in one.bars:
                for name in ("day", "event", "low", "noise", "turnover"):
                    np.testing.assert_array_equal(getattr(one.bars[speed], name), getattr(other.bars[speed], name))
        tried.append({"workers": workers, "wall_seconds": round(wall, 1), "full_read_minutes": round(wall * len(market.codes()) / len(codes) / 60, 1)})
    return {"stocks": len(codes), "equal_with_every_worker_count": True, "read": tried}


def _about(generation: str, run_id: str) -> dict[str, Any]:
    return steps.about(STUDY, run_id=run_id, generation=generation)


def _note(without: bool) -> str:
    return NOTE + (" Share counts could not be had: step 1 uses the traded value only, and P5 is not made." if without else " Step 1 uses the share counts.")


def run_exposure(generation: str, run_id: str, without: bool) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    _shares(without)
    return steps.exposure_event(STUDY, _about(generation, run_id), recorded_on=date.today().isoformat(), note=_note(without))


def _require_exposure(about: Mapping[str, Any], without: bool) -> None:
    """The event of this run, made for this way of step 1, is in the registry; `merged_commits` has already refused one that is not committed."""
    want = steps.exposure_event(STUDY, about, recorded_on="", note=_note(without))
    found = next((event for event in validate_registry(read_json(REPO_ROOT / steps.REGISTRY))["events"] if event["id"] == want["id"]), None)
    if found is None or any(found.get(key) != value for key, value in want.items() if key != "recorded_on"):
        raise steps.StudyStop(f"no exposure event {want['id']} as `exposure` prints it for these options; commit it before the results are made")


def run_study(generation: str, run_id: str, workers: int, out: Path, without: bool) -> dict[str, Any]:
    merged = steps.merged_commits(STUDY, REPO_ROOT)
    about = _about(generation, run_id)
    _require_exposure(about, without)
    if out.exists():
        raise steps.RedoStep(f"{out} exists; use a new folder")
    started, days = time.perf_counter(), _days()
    sources = [SCRIPT, *(Path(str(module.__file__)).resolve() for module in (rules, purchases, summary))]
    expected = code_identity(REPO_ROOT, sources=sources)
    inputs = fingerprint_inputs([] if without else [InputSpec("issued_shares", shares_file())])  # taken before the read, checked again by the receipt
    found = _shares(without)
    fund_rows, record = shared.read_on_calendar(market.FUND, market.ADJUSTED, generation, market.CUTOFF, days)
    fund = trades.fund_prices(fund_rows)
    jobs = [Job(code, generation, found.get(code, {})) for code in market.codes()]
    stocks = {one.code: one for one in shared.run_in_chunks(stock_job, jobs, workers, idle=assert_producer_idle)}
    made = purchases.everything(stocks, fund, days, not without)
    told = summary.summarize(made)
    out.mkdir(parents=True)
    results = {"summary": out / "summary.json"}
    for name in ("main", "thirds", "daily"):
        if made[name] is not None:
            results[name] = out / f"{name}.parquet"
            made[name].to_parquet(results[name], compression="zstd", index=False)
    head = {
        **about, "commit": expected["commit"], "merged_commits": merged, "turnover_used": not without, "stocks_read": len(stocks),
        "wall_seconds": round(time.perf_counter() - started, 1),
    }  # fmt: skip
    results["summary"].write_text(json.dumps({**head, **told}, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    write_run_receipt(
        out / "run_receipt.json",
        run_id=run_id,
        definition=STUDY.definition,
        parameters={**about, "turnover_used": not without},
        inputs=inputs,
        results=results,
        preregistration=REPO_ROOT / STUDY.registration,
        shared_data=[record],
        sources=sources,
        expected_code=expected,
        repo_root=REPO_ROOT,
    )
    return {"headline": told["headline"], "out": str(out), "wall_seconds": head["wall_seconds"]}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    _, probe, exposure, run = (modes.add_parser(name) for name in ("check", "probe", "exposure", "run"))
    for mode in (probe, exposure, run):
        mode.add_argument("--generation", required=True)
    for mode in (exposure, run):
        mode.add_argument("--run-id", required=True)
        mode.add_argument("--without-shares", action="store_true")
    run.add_argument("--workers", type=int, required=True)
    run.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    if args.mode == "check":
        found = run_check()
    elif args.mode == "probe":
        found = run_probe(args.generation)
    elif args.mode == "exposure":
        found = run_exposure(args.generation, args.run_id, args.without_shares)
    else:
        found = run_study(args.generation, args.run_id, args.workers, args.out, args.without_shares)
    print(json.dumps(found, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
