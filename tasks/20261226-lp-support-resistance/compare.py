"""Comparison step of the LP x support/resistance study: labels first, unknown shares alone next, then the verdicts.

One-off runner of this study (steps in `compare-runbook.md`), and its first program that reads an outcome. Every mode
takes `--counts`, the finished counting step; the run, the generation and the cutoff are read from it, never typed. In
this order:

- `check`: everything is merged, these counts are the reviewed ones, their generation is still there; reads no price;
- `exposure`: prints the registry event to commit before anything below;
- `probe`: the whole comparison rehearsed on invented outcomes, then 20 stocks labelled with 1, 2 and 4 workers (the
  tables must be equal). Reports times only;
- `label`: every planned event once, as one finished step, and `unknown.json`: shares and reasons of the unknown ones,
  never how the known ones ended;
- `compare`: both rulers with everything the registration lists, from the saved tables, once `HEAD` holds that
  `unknown.json`; `summary.json` and its receipt.

`probe` and `label` read `reference_factor_adjusted` of the counts' own generation with `as_of=2026-10-12`, read-only.

Usage:
    PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/compare.py check --counts <folder>
    PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/compare.py exposure --counts <folder>
    PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/compare.py probe --counts <folder>
    PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/compare.py label --counts <folder> --out <labels folder> --workers N
    PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/compare.py compare --counts <folder> --labels <labels folder> --out <new folder>
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, cast

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from research_core import lp_support_counts_v1 as counts
from research_core import lp_support_labels_v1 as labels
from research_core import lp_support_model_v1 as model
from research_core import lp_support_report_v1 as report
from research_core import momentum_only_v1 as mo
from research_core import study_steps_v1 as steps
from research_core.evidence import read_json
from research_core.live_producer import assert_producer_idle
from research_core.lp_support_study_v1 import CUTOFF, STUDY, TASK_ID
from research_core.maintained_adjusted_daily import FAMILY, current_generation, read_adjusted_daily
from research_core.run_receipt import REPO_ROOT, code_identity, fingerprint_inputs, write_run_receipt
from research_core.scratch_runs import RUN_PATTERN, ScratchRunError, create_run, open_run
from research_core.strength_flags_run_v1 import representative_codes

LOGGER = logging.getLogger("lp_support.compare")
SCRIPT = Path(__file__).resolve()
CAL = mo.pr17_calendar()
REFERENCE = "reference_factor_adjusted"
UNKNOWN_REPORT = f"tasks/{TASK_ID}/compare/unknown.json"  # where the labelling's report is committed before the comparison
WORKER_COUNTS = (1, 2, 4)
CHUNK = 40  # stocks between two looks at the producer
GONE = (
    "the counts' generation {} is not there any more ({}); count again on the current one with a new --run-id, and give that run its own exposure event. "
    "An exposure already committed stays"
)


class Job(NamedTuple):
    code: str
    days: tuple[tuple[int, float], ...]  # t0 and the ATR14 the counts saved
    permit: steps.OutcomePermit
    directory: str | None  # None keeps the result in memory (probe)


# --- what every mode starts from -------------------------------------------------------------------------------------


def read_counts(folder: Path) -> steps.Step:
    return steps.read_steps(STUDY, {steps.COUNTS: folder})[steps.COUNTS]


def require_generation(generation: str) -> None:
    """Stop, before any folder is made, when the prices the counts read are gone."""
    try:
        current_generation(generation=generation)
    except FileNotFoundError as error:
        raise steps.RedoStep(GONE.format(generation, error)) from error


def first_sessions() -> dict[int, int]:
    """Calendar position of the first session of every scored year."""
    years = mo.calendar_years(CAL)
    return {year: int(np.searchsorted(years, year)) for year in range(model.FIRST_SCORED, model.LAST_SCORED + 1)}


def _in_git(revision: str, path: str) -> Any | None:
    """The JSON file `path` as committed in `revision`, or None when it is not there."""
    found = subprocess.run(["git", "show", f"{revision}:{path}"], cwd=REPO_ROOT, check=False, capture_output=True, timeout=60)
    return None if found.returncode else json.loads(found.stdout.decode("utf-8"))


def require_reviewed_counts(step: steps.Step) -> None:
    """Stop unless the counts in this folder are the ones whose summary a reviewed pull request merged. Call it after a fetch.

    By meaning, not by hash: the run, generation, cutoff and commit; the planned rows and closed comparisons that the
    registered rule makes of the saved events; and every number of the merged summary that those events decide. A
    count made again keeps the old summary and adds its own as `counts/<run id>/summary.json`.
    """
    run = str(step.about["run_id"])
    paths = [f"tasks/{TASK_ID}/{name}/summary.json" for name in ("counts", f"counts/{run}")]
    merged = next((found for path in paths if (found := _in_git("origin/main", path)) is not None and found.get("run_id") == run), None)
    if merged is None:
        raise steps.StudyStop(f"origin/main has no summary of the counts {run}: have them reviewed and merged first ({' or '.join(paths)})")
    events, planned = step.table("events"), step.table(steps.PLANNED)
    cause = merged.get("unknown_cause")
    due, closed = counts.plan(events, cause, step.about)
    again = plain(counts.summarize(events, {}, CAL, closed, cause))
    del again["universe"]  # the tallies of whole stocks are not in the event table; what can be told is compared below
    universe = merged.get("universe", {})
    here = {
        **again, "run_id": run, "generation": step.about["generation"], "commit": step.commit, "cutoff": step.about["cutoff"],
        "stocks read": len(mo.pr17_codes()), "events of all stocks": len(events),
    }  # fmt: skip
    there = {
        **merged, "cutoff": merged.get("shared_data", {}).get("as_of"), "stocks read": universe.get("stocks"), "events of all stocks": universe.get("events"),
    }  # fmt: skip
    differs = [key for key, value in here.items() if there.get(key) != value]
    differs += ["closed in step.json"] if dict(step.closed) != closed else []
    key = ["comparison", "code", "t0", "side", "weight"]
    rows = [set(frame.loc[:, key].itertuples(index=False, name=None)) for frame in (due, planned)]
    differs += ["planned rows"] if rows[0] != rows[1] or len(due) != len(planned) else []
    if differs:
        raise steps.StudyStop(f"these counts are not the merged ones: {differs} differ; use the folder of the merged run, or have this one reviewed")


def require_reported_unknown(labelled: steps.Step, permit: steps.OutcomePermit, sample: pd.DataFrame, saved: pd.DataFrame) -> dict[str, Any]:
    """The unknown report of these very labels, once `HEAD` holds it; called before anything is learned or compared.

    Everything in it that decides is worked out again from the labels about to be scored, so an edited share or
    denominator, or the report of another labelling, does not pass.
    """
    path = labelled.folder / "unknown.json"
    if not path.is_file():
        raise steps.RedoStep(f"{labelled.folder} has no unknown.json; label again")
    report_here = read_json(path)
    if _in_git("HEAD", UNKNOWN_REPORT) != report_here:
        raise steps.StudyStop(f"HEAD does not hold this labelling's unknown report; commit {path} as {UNKNOWN_REPORT} before any comparison")
    want = plain({**permit.about, "commit": labelled.commit, "planned": steps.unknown_rates(permit, saved), **labels.unknown_report(permit, sample)})
    if differs := [key for key, value in want.items() if report_here.get(key) != value]:
        raise steps.StudyStop(f"{UNKNOWN_REPORT}: {differs} are not what these labels give; label again")
    prices = report_here.get("shared_data")
    due = {"family": FAMILY, "basis": REFERENCE, "generation": permit.about["generation"], "as_of": permit.about["cutoff"]}
    if differs := [key for key, value in due.items() if not isinstance(prices, dict) or prices.get(key) != value]:
        raise steps.StudyStop(f"{UNKNOWN_REPORT}: its record of the prices read has another {differs}; label again")
    if report_here["stop"]:
        raise steps.StudyStop(f"unknown outcomes over {model.MAX_UNKNOWN:.0%} in {report_here['stop']}; report the reasons, compare nothing")
    return dict(cast(dict[str, Any], prices))


def exposure_note(step: steps.Step) -> str:
    """The rules fixed and what was already seen, for the registry; the event itself names the run, generation and cutoff."""
    rows = step.tables[steps.PLANNED]["rows"]
    return (
        f"Recorded before the first outcome of the preregistered {STUDY.definition} study. Fixed before any outcome was read: the events and both rulers' "
        f"cells of the finished counts ({step.tables['events']['rows']} events after the cooldown, {rows} planned rows"
        f"{'' if not step.closed else f', closed: {dict(step.closed)}'}). Outcome: first close 4 ATR14 above or below the t0 close within 120 sessions. "
        "Lists for 2014-2026 learn only from events whose window ended before the year. Main comparisons: the picked third of each ruler against all events of "
        "the same month, beyond an eight-input baseline; Holm over two at 0.05; helpful needs 3 pp and 1.5 pp in both 2014-2017 and 2018-2026; stock-by-year "
        "resampling, 10,000 rounds, seed 20261226, widened 1.19 times. Unknown outcomes over 10% in any registered group stop everything. Already seen: all "
        "prices of the window, by earlier studies, three of whose reports were read before this direction was chosen; the counts of #177 on how many bottom "
        "landmarks of every kind were closed below within 20 sessions; ten example charts of LP days, which end at t0. No LP result by support or resistance "
        "was seen. So results describe history and confirm nothing. Dates after 2026-10-12 are not read."
    )


def _opened(folder: Path) -> tuple[steps.OutcomePermit, pd.DataFrame]:
    """The permit and the counts' event table; refuses until this very run's counts are merged and its exposure event is committed."""
    step = read_counts(folder)
    permit = steps.open_outcomes(STUDY, step, REPO_ROOT)
    require_reviewed_counts(step)
    return permit, step.table("events")


# --- one stock ---------------------------------------------------------------------------------------------------------


def _read(code: str, generation: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    rows, record = read_adjusted_daily(REFERENCE, codes=[code], generation=generation, as_of=CUTOFF, calendar=CAL)
    return rows.drop(columns="Code").set_index("Date").reindex(CAL), record


def stock_job(job: Job) -> pd.DataFrame:
    """The labels of one stock; with a directory also `<code>.parquet`, whose presence means done."""
    reference, _ = _read(job.code, str(job.permit.about["generation"]))
    table = labels.label_stock(job.permit, job.code, reference, job.days)
    if job.directory is not None:
        temporary = Path(job.directory) / f"{job.code}.partial"
        table.to_parquet(temporary, compression="zstd", index=False)
        temporary.replace(Path(job.directory) / f"{job.code}.parquet")
    return table


def _jobs(permit: steps.OutcomePermit, events: pd.DataFrame, directory: Path | None) -> list[Job]:
    """One job per stock with planned events, in code order; the workers get the permit without its rows."""
    planned = permit.planned[["code", "t0"]].drop_duplicates()
    wanted = planned.merge(events[["code", "t0", "atr0"]], on=["code", "t0"], how="left", validate="one_to_one").sort_values(["code", "t0"])
    if wanted["atr0"].isna().to_numpy().any():
        raise steps.RedoStep("planned events are missing from the counts' event table; count again")
    light = replace(permit, planned=permit.planned.head(0))
    where = None if directory is None else str(directory)
    return [Job(str(code), tuple(zip(part["t0"].tolist(), part["atr0"].tolist(), strict=True)), light, where) for code, part in wanted.groupby("code")]


def _run(jobs: Sequence[Job], workers: int) -> list[pd.DataFrame]:
    """Results in job order; looks at the producer before every chunk of stocks."""
    results: list[pd.DataFrame] = []
    started = time.perf_counter()
    pool = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        for start in range(0, len(jobs), CHUNK):
            assert_producer_idle()
            part = jobs[start : start + CHUNK]
            results.extend(pool.map(stock_job, part) if pool else map(stock_job, part))
            LOGGER.info("%d/%d stocks, %.0fs", len(results), len(jobs), time.perf_counter() - started)
    except FileNotFoundError as error:  # cleaned up while this ran; finished stocks stay in the scratch run
        raise steps.RedoStep(GONE.format(jobs[0].permit.about["generation"], error)) from error
    finally:
        if pool:
            pool.shutdown()
    return results


# --- modes -------------------------------------------------------------------------------------------------------------


def run_check(folder: Path) -> dict[str, Any]:
    commits = steps.merged_commits(STUDY, REPO_ROOT)
    step = read_counts(folder)
    require_reviewed_counts(step)
    require_generation(str(step.about["generation"]))
    events = read_json(REPO_ROOT / steps.REGISTRY)["events"]
    want = steps.exposure_event(STUDY, step.about, recorded_on="", note="")["id"]
    return {
        "merged_commits": commits,
        "counts": {**step.about, "commit": step.commit, "rows": {name: len(step.table(name)) for name in step.tables}, "closed": dict(step.closed)},
        "counts_are_the_merged_ones": True,
        "generation_available": True,
        "exposure_event": {"id": want, "in_registry": any(event["id"] == want for event in events)},
    }


def run_exposure(folder: Path) -> dict[str, Any]:
    steps.merged_commits(STUDY, REPO_ROOT)
    step = read_counts(folder)
    require_reviewed_counts(step)
    return steps.exposure_event(STUDY, step.about, recorded_on=datetime.now().date().isoformat(), note=exposure_note(step))


def rehearse(permit: steps.OutcomePermit, events: pd.DataFrame) -> float:
    """Seconds of the whole comparison on invented outcomes for the real events; says nothing about their numbers.

    A program that would break on the real tables breaks here, before an outcome exists. The invented rulers help, so
    the branches that need a helpful ruler run as well.
    """
    started = time.perf_counter()
    blank = permit.planned[list(permit.key)].assign(kind=1, unknown_reason=None, day=1, kind_skip=1)
    sample = report.pretend(labels.labelled_events(permit, events, blank))
    counts_closed = {r: ("closed by the counts",) for r in STUDY.comparisons if r not in permit.comparisons}
    result = model.compare(sample, first_sessions(), counts_closed)
    plain(report.summarize(sample, first_sessions(), result))
    return time.perf_counter() - started


def run_probe(folder: Path) -> dict[str, Any]:
    permit, events = _opened(folder)
    require_generation(str(permit.about["generation"]))
    assert_producer_idle()
    rehearsal = rehearse(permit, events)
    jobs = _jobs(permit, events, None)
    chosen = set(representative_codes([job.code for job in jobs]))
    some = [job for job in jobs if job.code in chosen]
    tried: list[dict[str, Any]] = []
    serial: list[pd.DataFrame] = []
    for workers in WORKER_COUNTS:
        started = time.perf_counter()
        results = _run(some, workers)
        wall = time.perf_counter() - started
        serial = serial or results
        for one, other in zip(serial, results, strict=True):
            assert_frame_equal(one, other, check_exact=True)
        tried.append({"workers": workers, "wall_seconds": round(wall, 1), "full_run_hours": round(wall * len(jobs) / len(some) / 3600, 2)})
    return {
        "note": "times only; no outcome is shown, and the comparison ran on invented outcomes",
        "stocks": len(some),
        "equal_with_every_worker_count": True,
        "labels": tried,
        "comparison_seconds": round(rehearsal),
    }


def scratch_name(run_id: str, generation: str, commit: str) -> str:
    """Where one labelling keeps its per-stock files; another run, generation or commit never shares them."""
    name = f"labels-{run_id}-{generation.lower()}-{commit[:12]}"  # scratch names are lowercase, generations hold a T and a Z
    if not RUN_PATTERN.fullmatch(name):
        raise SystemExit(f"no scratch folder can be called {name!r}; the counts' run id must be lowercase and at most 16 characters")
    return name


def run_label(folder: Path, out: Path, workers: int) -> dict[str, Any]:
    permit, events = _opened(folder)
    generation, run_id = str(permit.about["generation"]), str(permit.about["run_id"])
    require_generation(generation)
    assert_producer_idle()
    commit = str(code_identity(REPO_ROOT)["commit"])
    name = scratch_name(run_id, generation, commit)  # before any folder is made
    steps.start_step(out, steps.LABELS, permit.about, commit=commit)
    try:
        scratch = open_run(TASK_ID, name)
    except ScratchRunError:
        scratch = create_run(TASK_ID, name, purpose="LP outcome labels per stock, before pooling", owner="compare.py label")
    with scratch as run:
        stocks = run.path / "stocks"
        stocks.mkdir(exist_ok=True)
        jobs = _jobs(permit, events, stocks)
        todo = [job for job in jobs if not (stocks / f"{job.code}.parquet").is_file()]
        LOGGER.info("%d stocks, %d to do, %d workers", len(jobs), len(todo), workers)
        started = time.perf_counter()
        _run(todo, workers)
        wall = time.perf_counter() - started
        table = pd.concat([pd.read_parquet(stocks / f"{job.code}.parquet") for job in jobs], ignore_index=True)
        planned = labels.planned_labels(permit, table)
        unknown = labels.unknown_report(permit, labels.labelled_events(permit, events, planned))
        _, record = _read(jobs[0].code, generation)
        write_json(out / "unknown.json", {
            **permit.about, "commit": commit, "shared_data": record, "stocks": len(jobs), "stocks_this_time": len(todo), "workers": workers,
            "wall_seconds": round(wall, 1), "planned": steps.unknown_rates(permit, planned), **unknown,
        })  # fmt: skip
        steps.finish_step(out, {steps.LABELS: (planned, permit.key)})
        run.mark("complete")
    return {**{key: unknown[key] for key in ("groups", "reasons", "stop")}, "out": str(out)}


def run_compare(folder: Path, labels_folder: Path, out: Path) -> dict[str, Any]:
    permit, events = _opened(folder)
    if out.exists() and any(out.iterdir()):
        raise steps.RedoStep(f"{out} is not empty; a comparison is written once, into a new folder")
    saved = steps.read_steps(STUDY, {steps.COUNTS: folder, steps.LABELS: labels_folder})
    expected = code_identity(REPO_ROOT, sources=[SCRIPT])
    covered = steps.comparable_labels(permit, saved[steps.LABELS])
    sample = labels.labelled_events(permit, events, covered)
    prices = require_reported_unknown(saved[steps.LABELS], permit, sample, saved[steps.LABELS].table(steps.LABELS))
    started = time.perf_counter()
    closed = {r: (why,) for r, why in saved[steps.COUNTS].closed.items()}
    result = model.compare(sample, first_sessions(), closed)
    summary = report.summarize(sample, first_sessions(), result)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "summary.json"
    write_json(path, {
        **permit.about, "commit": expected["commit"], "counts_commit": saved[steps.COUNTS].commit, "labels_commit": saved[steps.LABELS].commit,
        "rounds": model.ROUNDS, "refit_rounds": model.REFIT_ROUNDS, "seed": model.SEED, "wall_seconds": round(time.perf_counter() - started, 1), **summary,
    })  # fmt: skip
    write_run_receipt(
        out / "run_receipt.json",
        run_id=f"{permit.about['run_id']}-compare",
        definition=f"{STUDY.definition} (comparison)",
        parameters={**permit.about, "rounds": model.ROUNDS, "refit_rounds": model.REFIT_ROUNDS, "seed": model.SEED},
        inputs=fingerprint_inputs([]),
        results={"summary": path},
        preregistration=REPO_ROOT / STUDY.registration,
        shared_data=[prices],
        sources=[SCRIPT],
        expected_code=expected,
        repo_root=REPO_ROOT,
    )
    return {"stopped": summary["stopped"], "headline": summary.get("headline", {}).get("text"), "out": str(out)}


def plain(value: Any) -> Any:
    """What JSON can hold: text keys, lists, Python numbers, and null for a number that does not exist."""
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, np.generic):
        value = value.item()
    return None if isinstance(value, float) and not math.isfinite(value) else value


def write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(plain(payload), ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    for name in ("check", "exposure", "probe", "label", "compare"):
        mode = modes.add_parser(name)
        mode.add_argument("--counts", type=Path, required=True, help="the finished counting step")
        if name in ("label", "compare"):
            mode.add_argument("--out", type=Path, required=True)
        if name == "label":
            mode.add_argument("--workers", type=int, required=True)
        if name == "compare":
            mode.add_argument("--labels", type=Path, required=True, help="the finished labelling step")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stderr)
    if args.mode == "label":
        if args.workers < 1:
            raise SystemExit("--workers must be at least 1")
        result = run_label(args.counts, args.out, args.workers)
    elif args.mode == "compare":
        result = run_compare(args.counts, args.labels, args.out)
    else:
        result = {"check": run_check, "exposure": run_exposure, "probe": run_probe}[args.mode](args.counts)
    print(json.dumps(plain(result), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
