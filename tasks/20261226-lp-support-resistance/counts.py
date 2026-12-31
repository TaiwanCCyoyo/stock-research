"""Counting step of the LP x support/resistance study: events, both rulers and the baseline; makes no outcome label.

One-off runner of this study (steps in `runbook.md`). Modes:

- `check`: the registration and every program are merged and unchanged here; prints their commits and the current
  `adjusted-daily-v1` generation;
- `probe`: 20 stocks, serial and with 2 and 4 workers (the tables must be equal), with time and memory for the plan;
- `full`: every PR17 stock, then the counts; writes `events` and `planned` as one finished step, and `summary.json`.

Reads, all read-only: both adjusted bases of `--generation` with `as_of=2026-10-12` on `pr17_calendar()`, 0050 of the
same generation, and `symbol_meta.industry_category`; and, only when a reviewed pull request added it, the finding on
one ruler's unknown share (`lp_support_study_v1.UNKNOWN_CAUSE`).

Usage:
    PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/counts.py check
    PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/counts.py probe --generation <g>
    PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/counts.py full --generation <g> --run-id <run> --out <folder> --workers N
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sys
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple, cast

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from research_core import lp_support_counts_v1 as counts
from research_core import momentum_only_v1 as mo
from research_core import study_steps_v1 as steps
from research_core.live_producer import ProducerChangedError, assert_producer_idle, readonly_sqlite, stat_identity
from research_core.lp_support_study_v1 import CUTOFF, STUDY, TASK_ID, UNKNOWN_CAUSE
from research_core.maintained_adjusted_daily import current_generation, read_adjusted_daily
from research_core.producer_data import producer_data_root
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import REPO_ROOT, code_identity
from research_core.scratch_runs import RUN_PATTERN, ScratchRunError, create_run, open_run
from research_core.strength_flags_run_v1 import representative_codes

LOGGER = logging.getLogger("lp_support.counts")
CAL = mo.pr17_calendar()
BENCHMARK = "0050"
REFERENCE, PERMANENT = "reference_factor_adjusted", "permanent_adjusted"
WORKER_COUNTS = (1, 2, 4)
CHUNK = 40  # stocks between two looks at the producer


class Job(NamedTuple):
    code: str
    generation: str
    industry: str | None
    market: counts.Market
    directory: str | None  # None keeps the result in memory (probe)


Result = tuple[str, pd.DataFrame, dict[str, Any], dict[str, Any]]  # code, events, tally, measurement


# --- reads ---------------------------------------------------------------------------------------------


def _read(code: str, basis: str, generation: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    rows, record = read_adjusted_daily(basis, codes=[code], generation=generation, as_of=CUTOFF, calendar=CAL)
    return rows.drop(columns="Code").set_index("Date").reindex(CAL), record


def read_market(generation: str) -> tuple[counts.Market, dict[str, Any]]:
    frame, record = _read(BENCHMARK, REFERENCE, generation)
    close = frame["Close"].to_numpy(dtype=np.float64, na_value=np.nan)
    valid = frame["Quality"].eq(True).fillna(False).to_numpy(dtype=bool) & np.isfinite(close) & (close > 0)
    if not valid.any():
        raise SystemExit(f"{BENCHMARK} has no valid row in generation {generation}; stop and report")
    return counts.Market.of(close, valid), record


def read_industries() -> dict[str, str | None]:
    """Current `symbol_meta.industry_category` per code; fails if the database changes while it is read."""
    path = producer_data_root() / "symbol_meta.sqlite"
    wal = path.with_name(path.name + "-wal")

    def identity() -> tuple[Any, Any]:
        return stat_identity(path), stat_identity(wal) if wal.exists() else None

    before = identity()
    with closing(readonly_sqlite(path)) as connection:
        frame = pd.read_sql_query("SELECT code, industry_category FROM symbol_meta", connection)
    if before != identity():
        raise ProducerChangedError(f"producer database/WAL changed during read: {path}")
    return {str(c): (None if pd.isna(v) else str(v)) for c, v in zip(frame["code"], frame["industry_category"], strict=True)}


def merged_cause(root: Path = REPO_ROOT) -> dict[str, Any] | None:
    """The finding that lets one ruler go on alone, or None; a file that is not the merged one stops the run."""
    path = root / UNKNOWN_CAUSE
    if not path.is_file():
        return None
    steps.merged_commits(replace(STUDY, programs=(*STUDY.programs, UNKNOWN_CAUSE)), root, fetch=False)
    found = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(found, dict):
        raise SystemExit(f"{UNKNOWN_CAUSE} is not a JSON object")
    return found


# --- one stock -------------------------------------------------------------------------------------------


def stock_job(job: Job) -> Result:
    """(code, events, tally, measurement); with a directory also `<code>.json` and then `<code>.parquet`, whose presence means done."""
    started = resource_sample()
    reference, _ = _read(job.code, REFERENCE, job.generation)
    permanent, _ = _read(job.code, PERMANENT, job.generation)
    events, tally = counts.stock_events(
        job.code, reference, cast(pd.Series, permanent["restatement_factor"]), industry=job.industry, market=job.market, period=counts.Period.of(CAL)
    )
    measurement = phase_receipt("stock", started, resource_sample())
    if job.directory is not None:
        folder = Path(job.directory)
        (folder / f"{job.code}.json").write_text(json.dumps(tally), encoding="utf-8")
        temporary = folder / f"{job.code}.partial"
        events.to_parquet(temporary, compression="zstd", index=False)
        temporary.replace(folder / f"{job.code}.parquet")
    return job.code, events, tally, measurement


def _run(jobs: Sequence[Job], workers: int) -> list[Result]:
    """Results in job order; looks at the producer before every chunk of stocks."""
    results: list[Result] = []
    started = time.perf_counter()
    pool = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        for start in range(0, len(jobs), CHUNK):
            assert_producer_idle()
            part = jobs[start : start + CHUNK]
            results.extend(pool.map(stock_job, part) if pool else map(stock_job, part))
            LOGGER.info("%d/%d stocks, %.0fs", len(results), len(jobs), time.perf_counter() - started)
    finally:
        if pool:
            pool.shutdown()
    return results


def _peak(results: Sequence[Result]) -> int | None:
    native = [r[3].get("native") for r in results]
    return max((int(n["peak_working_set_process_lifetime_bytes"]) for n in native if n), default=None)


def _events(tables: Sequence[pd.DataFrame]) -> pd.DataFrame:
    found = [t for t in tables if len(t)]
    return pd.concat(found, ignore_index=True) if found else counts.event_table([])


# --- modes ----------------------------------------------------------------------------------------------


def run_check() -> dict[str, Any]:
    status = current_generation()
    return {"merged_commits": steps.merged_commits(STUDY), "generation": status["generation"], "asof": status["asof"]}


def run_probe(generation: str) -> dict[str, Any]:
    steps.merged_commits(STUDY)
    assert_producer_idle()
    codes = representative_codes(mo.pr17_codes())
    market, _ = read_market(generation)
    industries = read_industries()
    jobs = [Job(code, generation, industries.get(code), market, None) for code in codes]
    tried: list[dict[str, Any]] = []
    serial: list[Result] = []
    for workers in WORKER_COUNTS:
        started = time.perf_counter()
        results = _run(jobs, workers)
        wall = time.perf_counter() - started
        if workers == 1:
            serial = results
        for one, other in zip(serial, results, strict=True):
            assert_frame_equal(one[1], other[1], check_exact=True)
            if one[2] != other[2]:
                raise AssertionError(f"{one[0]}: tallies differ with {workers} workers")
        full_hours = wall * len(mo.pr17_codes()) / len(codes) / 3600
        tried.append({"workers": workers, "wall_seconds": round(wall, 1), "full_run_hours": round(full_hours, 2), "peak_bytes": _peak(results)})
    return {
        "note": "20 stocks: shows that the program runs, not what the counts will be",
        "generation": generation,
        "events": len(_events([r[1] for r in serial])),
        "equal_with_every_worker_count": True,
        "tried": tried,
        "host": host_resources(),
    }


def scratch_name(run_id: str, generation: str, commit: str) -> str:
    """Where one count keeps its per-stock files; another run, generation or commit never shares them.

    Generation names end in a UTC stamp such as `20261225T123048Z`, and scratch names are lowercase only. The stamp's two
    letters are the same in every name, so lowering them keeps different generations apart.
    """
    name = f"counts-{run_id}-{generation.lower()}-{commit[:12]}"
    if not RUN_PATTERN.fullmatch(name):
        raise SystemExit(f"no scratch folder can be called {name!r}: use a --run-id such as lp-20990101-2, lowercase and at most 16 characters")
    return name


def run_full(generation: str, run_id: str, out: Path, workers: int) -> dict[str, Any]:
    steps.merged_commits(STUDY)
    cause = merged_cause()
    assert_producer_idle()
    commit = str(code_identity()["commit"])
    identity = steps.about(STUDY, run_id=run_id, generation=generation)
    name = scratch_name(run_id, generation, commit)  # before any folder is made
    steps.start_step(out, steps.COUNTS, identity, commit=commit)
    market, record = read_market(generation)
    industries = read_industries()
    codes = sorted(mo.pr17_codes())
    try:
        scratch = open_run(TASK_ID, name)
    except ScratchRunError:
        scratch = create_run(TASK_ID, name, purpose="LP events per stock, before pooling", owner="counts.py full")
    with scratch as run:
        folder = run.path / "stocks"
        folder.mkdir(exist_ok=True)
        todo = [code for code in codes if not (folder / f"{code}.parquet").is_file()]
        LOGGER.info("%d stocks, %d to do, %d workers", len(codes), len(todo), workers)
        started = time.perf_counter()
        _run([Job(code, generation, industries.get(code), market, str(folder)) for code in todo], workers)
        wall = time.perf_counter() - started
        events = _events([pd.read_parquet(folder / f"{code}.parquet") for code in codes])
        tallies = {code: json.loads((folder / f"{code}.json").read_text(encoding="utf-8")) for code in codes}
        planned, closed = counts.plan(events, cause, identity)
        summary = counts.summarize(events, tallies, CAL, closed, cause)
        write_json(out / "summary.json", {
            "run_id": run_id, "generation": generation, "commit": commit, "shared_data": record,
            "stocks_this_time": len(todo), "workers": workers, "wall_seconds": round(wall, 1), **summary,
        })  # fmt: skip
        steps.finish_step(out, {"events": (events, ("code", "t0")), steps.PLANNED: (planned, ("comparison", "code", "t0"))}, closed=closed)
        run.mark("complete")
    keys = ("events", "unknown", "common", "size_problems", "closed")
    return {**{k: summary[k] for k in keys}, "generation": generation, "out": str(out)}


def write_json(path: Path, payload: Mapping[str, Any]) -> None:
    def plain(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {str(k): plain(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [plain(v) for v in value]
        return None if isinstance(value, float) and not math.isfinite(value) else value

    path.write_text(json.dumps(plain(payload), ensure_ascii=False, indent=2, allow_nan=False, default=str) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("check")
    modes.add_parser("probe").add_argument("--generation", required=True)
    full = modes.add_parser("full")
    full.add_argument("--generation", required=True)
    full.add_argument("--run-id", required=True)
    full.add_argument("--out", type=Path, required=True)
    full.add_argument("--workers", type=int, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stderr)
    if args.mode == "check":
        result = run_check()
    elif args.mode == "probe":
        result = run_probe(args.generation)
    else:
        if args.workers < 1:
            raise SystemExit("--workers must be at least 1")
        result = run_full(args.generation, args.run_id, args.out, args.workers)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
