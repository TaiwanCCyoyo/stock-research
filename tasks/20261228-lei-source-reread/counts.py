"""Counting step of the bottom-2B follow-up study: waits, controls and gates; reads no result.

One-off runner of this study (steps in `runbook.md`). Modes:

- `check`: the registration and every program are merged and unchanged here; prints their commits and the current
  `adjusted-daily-v1` generation;
- `probe`: 20 stocks, serial and with 2 and 4 workers (the tables must be equal), with time and memory for the plan;
- `full`: every PR17 stock, then the controls and gates; writes one finished step and `summary.json`;
- `charts`: from a finished `full`, a fixed random draw of 2Bs, each chart ending on the day its wait ended.

Reads, all read-only: `reference_factor_adjusted` of `--generation` with `as_of=2026-10-12` on `pr17_calendar()`, and
`symbol_meta.industry_category`.

Usage:
    PYTHONPATH=. uv run python tasks/20261228-lei-source-reread/counts.py check
    PYTHONPATH=. uv run python tasks/20261228-lei-source-reread/counts.py probe --generation <g>
    PYTHONPATH=. uv run python tasks/20261228-lei-source-reread/counts.py full --generation <g> --run-id <run> --out <folder> --workers N
    PYTHONPATH=. uv run python tasks/20261228-lei-source-reread/counts.py charts --out <the same folder>
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, cast

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from research_core import lei_2b_followup_charts_v1 as charts
from research_core import lei_2b_followup_counts_v1 as counts
from research_core import lei_2b_followup_v1 as rules
from research_core import ma_bull_terrain_v1 as mbt
from research_core import momentum_only_v1 as mo
from research_core import study_counting_v1 as shared
from research_core import study_steps_v1 as steps
from research_core.lei_2b_followup_study_v1 import CUTOFF, STUDY, TASK_ID
from research_core.lei_bottom_counts_v1 import Period
from research_core.live_producer import assert_producer_idle
from research_core.ma_bull_terrain_counts_v1 import prepared_valid
from research_core.maintained_adjusted_daily import current_generation
from research_core.patterns.indicator_frame_v1 import detector_frame
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import code_identity
from research_core.scratch_runs import ScratchRunError, create_run, open_run
from research_core.strength_flags_run_v1 import representative_codes

LOGGER = logging.getLogger("lei_2b_followup.counts")
CAL = mo.pr17_calendar()
BASIS = "reference_factor_adjusted"
WORKER_COUNTS = (1, 2, 4)
MONTHS = np.asarray(CAL.strftime("%Y%m"), dtype=np.int64)


class Job(NamedTuple):
    code: str
    generation: str
    industry: str | None
    directory: str | None  # None keeps the result in memory (probe)


class Stock(NamedTuple):
    """One stock's result; the two tables stay on disk when the job had a directory."""

    code: str
    tables: tuple[pd.DataFrame, pd.DataFrame] | None
    tally: dict[str, Any]
    measurement: dict[str, Any]


def _read(code: str, generation: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    return shared.read_on_calendar(code, BASIS, generation, CUTOFF, CAL)


def stock_job(job: Job) -> Stock:
    """With a directory: `<code>.days.parquet`, `<code>.json`, then `<code>.parquet` (the 2Bs), whose presence means done."""
    started = resource_sample()
    reference, _ = _read(job.code, job.generation)
    panel, episodes, tally = counts.stock_rows(job.code, reference, industry=job.industry, period=Period.of(CAL))
    measurement = phase_receipt("stock", started, resource_sample())
    if job.directory is None:
        return Stock(job.code, (panel, episodes), tally, measurement)
    folder = Path(job.directory)
    shared.save_table(panel, folder / f"{job.code}.days.parquet")
    shared.save_text(json.dumps(tally), folder / f"{job.code}.json")
    shared.save_table(episodes, folder / f"{job.code}.parquet")
    return Stock(job.code, None, tally, measurement)


def _same_sides(done: Sequence[str], industries: Mapping[str, str | None], folder: Path) -> None:
    """Stop a resumed run when a finished stock would now be on another electronics side: one pool, one classification."""
    moved = []
    for code in done:
        now = mbt.electronics(industries.get(code))
        if shared.read_json(folder / f"{code}.json")["electronics"] != (-1 if now is None else int(now)):
            moved.append(code)
    if moved:
        raise steps.RedoStep(f"the electronics side of {moved} changed since this run began: use a new --run-id and a new folder")


def _pooled(tables: Sequence[pd.DataFrame]) -> pd.DataFrame:
    found = [t for t in tables if len(t)]
    return pd.concat(found, ignore_index=True) if found else tables[0].head(0)


def _decision_days(episodes: pd.DataFrame) -> list[int]:
    return sorted({int(day) for day in episodes.loc[episodes["ending"].eq(rules.REACHED), "end_day"]})


def _peak(results: Sequence[Stock]) -> int | None:
    native = [r.measurement.get("native") for r in results]
    return max((int(n["peak_working_set_process_lifetime_bytes"]) for n in native if n), default=None)


# --- modes ----------------------------------------------------------------------------------------------------------------


def run_check() -> dict[str, Any]:
    status = current_generation()
    return {"merged_commits": steps.merged_commits(STUDY), "generation": status["generation"], "asof": status["asof"]}


def run_probe(generation: str) -> dict[str, Any]:
    steps.merged_commits(STUDY)
    assert_producer_idle()
    codes = representative_codes(mo.pr17_codes())
    industries = shared.read_industries()
    jobs = [Job(code, generation, industries.get(code), None) for code in codes]
    tried: list[dict[str, Any]] = []
    serial: list[Stock] = []
    for workers in WORKER_COUNTS:
        started = time.perf_counter()
        results = shared.run_in_chunks(stock_job, jobs, workers, idle=assert_producer_idle)
        wall = time.perf_counter() - started
        serial = serial or results
        for one, other in zip(serial, results, strict=True):
            for a, b in zip(cast(tuple[pd.DataFrame, ...], one.tables), cast(tuple[pd.DataFrame, ...], other.tables), strict=True):
                assert_frame_equal(a, b, check_exact=True)
            if one.tally != other.tally:
                raise AssertionError(f"{one.code}: tallies differ with {workers} workers")
        full_hours = wall * len(mo.pr17_codes()) / len(codes) / 3600
        tried.append({"workers": workers, "wall_seconds": round(wall, 1), "full_run_hours": round(full_hours, 2), "peak_bytes": _peak(results)})
    return {
        "note": "20 stocks: shows that the program runs, not what the counts will be",
        "generation": generation,
        "two_b": sum(len(cast(tuple[pd.DataFrame, pd.DataFrame], r.tables)[1]) for r in serial),
        "equal_with_every_worker_count": True,
        "tried": tried,
        "host": host_resources(),
    }


def run_full(generation: str, run_id: str, out: Path, workers: int) -> dict[str, Any]:
    steps.merged_commits(STUDY)
    assert_producer_idle()
    commit = str(code_identity()["commit"])
    identity = steps.about(STUDY, run_id=run_id, generation=generation)
    name = shared.scratch_name(run_id, generation, commit)  # before any folder is made
    steps.start_step(out, steps.COUNTS, identity, commit=commit)
    industries = shared.read_industries()
    codes = sorted(mo.pr17_codes())
    try:
        scratch = open_run(TASK_ID, name)
    except ScratchRunError:
        scratch = create_run(TASK_ID, name, purpose="2B waits and daily rows per stock, before pooling", owner="counts.py full")
    with scratch as run:
        folder = run.path / "stocks"
        folder.mkdir(exist_ok=True)
        todo = [code for code in codes if not (folder / f"{code}.parquet").is_file()]
        _same_sides(sorted(set(codes) - set(todo)), industries, folder)
        LOGGER.info("%d stocks, %d to do, %d workers", len(codes), len(todo), workers)
        started = time.perf_counter()
        shared.run_in_chunks(stock_job, [Job(code, generation, industries.get(code), str(folder)) for code in todo], workers, idle=assert_producer_idle)
        scanned = time.perf_counter()
        episodes = _pooled([pd.read_parquet(folder / f"{code}.parquet") for code in codes])
        tallies = {code: shared.read_json(folder / f"{code}.json") for code in codes}
        days = _decision_days(episodes)  # only these days are ranked: the ranks of a day use that day alone
        parts = []
        for code in codes:
            panel = pd.read_parquet(folder / f"{code}.days.parquet")
            parts.append(panel.loc[panel["t"].isin(days)])
        events, controls = counts.match(counts.ranked_days(_pooled(parts)), episodes, MONTHS)
        gates = counts.judge(episodes, events, controls, tallies)
        planned, closed = counts.plan(events, controls, gates["problems"])
        summary = counts.summarize(episodes, events, controls, tallies, CAL, gates)
        _, record = _read(codes[0], generation)
        shared.write_json(out / "summary.json", {
            "run_id": run_id, "generation": generation, "commit": commit, "shared_data": record, "stocks_this_time": len(todo), "workers": workers,
            "wall_seconds": {"stocks": round(scanned - started, 1), "pooling": round(time.perf_counter() - scanned, 1)}, **summary, "closed": closed,
        })  # fmt: skip
        tables = {
            "episodes": (episodes, ("code", "known")),
            "events": (events, ("event",)),
            "controls": (controls, ("event", "code")),
            steps.PLANNED: (planned, ("comparison", "side", "event", "code")),
        }
        steps.finish_step(out, tables, closed=closed)
        run.mark("complete")
    return {
        "endings": summary["two_b"]["endings"],
        "waterfall": summary["waterfall"],
        "problems": gates["problems"],
        "closed": closed,
        "generation": generation,
        "out": str(out),
    }


def run_charts(out: Path) -> dict[str, Any]:
    step = steps.read_steps(STUDY, {steps.COUNTS: out})[steps.COUNTS]
    assert_producer_idle()
    generation = str(step.about["generation"])
    frames: dict[str, pd.DataFrame] = {}

    def frame_of(code: str) -> pd.DataFrame:
        if code not in frames:
            frames[code] = detector_frame(code, prepared_valid(_read(code, generation)[0])[0])  # the days the count used
        return frames[code]

    about = {"run": str(step.about["run_id"]), "共用資料世代": generation, "計數的 commit": step.commit[:12], "亂數種子": str(charts.SEED)}
    target = out / "charts.html"
    shared.save_text(charts.render(step.table("episodes"), step.table("controls"), step.table("events"), frame_of, about), target)
    return {"charts": str(target), "drawn": len(charts.pick(step.table("episodes")))}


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
        if args.workers < 1:
            raise SystemExit("--workers must be at least 1")
        result = run_full(args.generation, args.run_id, args.out, args.workers)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
