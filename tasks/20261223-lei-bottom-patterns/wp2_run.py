"""WP2 of the Lei bottom study: label once, publish the unknown rates, then compare. The first program here to read an outcome.

One-off runner (steps in `wp2-runbook.md`; logic in `research_core/lei_bottom_wp2_v1.py`). Modes, in this order:

- `check`: what must be merged and present; reads no price;
- `exposure`: prints the registry event to commit before anything else, with the SHA-256 of every input;
- `probe`: 20 stocks labelled with 1 and 4 workers (identical files), and the whole scoring rehearsed on random
  outcomes. Reports times only, and leaves the record that `first-step` asks for;
- `first-step`: labels every stock-day of the comparisons the counts left open once, and reports denominators and unknown rates only;
- `compare`: P1 and P2 together with every registered family, from the saved labels. Needs the committed
  `wp2/first_step.json`; when a main comparison is over 10% unknown it also needs the merged `wp2-unknown-review.md`.

Usage (`--wp1` and `--d1` are the two full output folders):
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp2_run.py check --wp1 <folder> --d1 <folder>
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp2_run.py exposure --wp1 <folder> --d1 <folder>
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp2_run.py probe --wp1 <folder> --d1 <folder> --out <new folder>
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp2_run.py first-step --wp1 <folder> --d1 <folder> --probe <probe folder> \
        --out <new folder> --workers N
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp2_run.py compare --wp1 <folder> --d1 <folder> --first <first-step folder> \
        --out <new folder> --workers N
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, cast

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from research_core import lei_bottom_io_v1 as io
from research_core import lei_bottom_outcomes_v1 as outcomes
from research_core import lei_bottom_run_v1 as study
from research_core import lei_bottom_scoring_v1 as scoring
from research_core import lei_bottom_wp2_v1 as wp2
from research_core import ma_bull_terrain_run_v1 as shared_run
from research_core import momentum_only_v1 as mo
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import family_dir
from research_core.research_measurement_v1 import phase_receipt, resource_sample
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, file_digest, fingerprint_inputs, write_run_receipt
from research_core.scratch_runs import create_run, open_run
from research_core.strength_flags_run_v1 import representative_codes

LOGGER = logging.getLogger("lei_bottom.wp2")
SCRIPT = Path(__file__).resolve()
CAL = mo.pr17_calendar()
BENCHMARK = "0050"
FILES = (".labels.parquet", ".events.parquet")  # both must exist for a stock to count as done
PROBE_WORKERS = (1, 4)
PROBE_RECORD = "probe_passed.json"
PROBE_ROUNDS = (2, 22)  # two sizes, so the time per round is separated from the set-up

Bench = tuple[np.ndarray, np.ndarray]


class Setup(NamedTuple):
    evidence: dict[str, Any]
    expected: dict[str, Any]
    codes: list[str]
    tables: wp2.Tables
    prior: dict[str, wp2.Prior]
    price_files: dict[Path, str]  # the six tables that decide what is labelled, with their recorded SHA-256
    industries: dict[str, str | None]


class Job(NamedTuple):
    code: str
    directory: str
    key: str
    permit: study.OutcomePermit
    days: pd.DataFrame
    events: pd.DataFrame
    bench: Bench


# --- what must be true first ---------------------------------------------------------------------------------------------


def d1_files(directory: Path) -> dict[str, tuple[Path, str]]:
    """D1's four files, each with the SHA-256 of the merged D1 receipt."""
    recorded = study.recorded_sha256(study.D1_RECORD, io.GENERATION)
    return {name: (directory / name, shared_run.require_sha256(directory / name, digest)) for name, digest in recorded.items()}


def _setup(args: argparse.Namespace) -> Setup:
    if cast(pd.Timestamp, CAL[-1]) != io.CUTOFF:
        raise SystemExit(f"the PR17 calendar does not end on {io.CUTOFF.date()}")
    evidence = study.locked_evidence(study.WP2_RUNNER, records=study.WP2_RECORDS)
    assert_producer_idle()
    shared_run.require_held(io.GENERATION, study.HOLDER)
    saved, d1 = io.wp1_files(args.wp1), d1_files(args.d1)
    names = wp2.Tables._fields
    tables = wp2.combine(
        wp2.Tables(*(pd.read_parquet(saved[f"{name}.parquet"]) for name in names)),
        wp2.Tables(*(pd.read_parquet(d1[f"d1_{name}.parquet"][0]) for name in names)),
    )
    counts = [json.loads(path.read_text(encoding="utf-8"))["counts"] for path in (saved["summary.json"], d1["summary.json"][0])]
    prior = wp2.prior_gates(counts[0], counts[1], tables.events)
    if stops := wp2.main_stops(counts[0], prior):
        raise SystemExit(f"the counts already stop a main comparison: {stops}; report before any outcome (mission V2, V4, V5)")
    prices = {saved[f"{name}.parquet"]: io.WP1_SHA256[f"{name}.parquet"] for name in names} | dict(d1[f"d1_{name}.parquet"] for name in names)
    industries = json.loads(saved["industries.json"].read_text(encoding="utf-8"))
    return Setup(evidence, code_identity(sources=[SCRIPT]), sorted(mo.pr17_codes()), wp2.open_tables(tables, prior), prior, prices, industries)


def exposure_event(s: Setup, today: str) -> dict[str, Any]:
    """The registry event of mission V0: what is read, and everything fixed before the first outcome."""
    files = ", ".join(f"{path.name} {digest}" for path, digest in s.price_files.items())
    note = (
        "Recorded before the first outcome of the preregistered lei-bottom.v1 study (WP2: V3 labels, P1 and P2, S1-S11, the A, O and I families, "
        "descriptive D1, V7 failure and trades). Fixed before any outcome was read: adjusted-daily-v1 generation "
        f"{io.GENERATION} (held as {study.HOLDER}), as_of {io.CUTOFF.date()}, the PR17 universe and calendar, and the events, statuses and pairs of WP1 and D1 "
        f"(SHA-256: {files}). Outcome: first close 4 ATR14 above or below the t0 close within 120 sessions, against same-day matched controls; Holm over P1 "
        "and P2 at 0.05; helpful needs 3 pp and 1.5 pp in both 2011-2017 and 2018-2026; stock-by-year bootstrap, 2,000 rounds, seed 20261223. Known before: "
        "the example charts of #218 showed prices up to 20 sessions after t0 and the counts of failed and held necklines on 20 stocks, so neckline failure is "
        "secondary; the leg-only 2B and the unknown-condition gate were added after WP1's counts and before any outcome. All prices in the window were "
        "viewed by earlier studies, so results describe history and confirm nothing (V8). Dates after 2026-10-12 are not read."
    )
    return {
        "id": study.EXPOSURE_ID, "kind": "exposure", "scope": shared_run.EXPOSURE_SCOPE, "state": "viewed", "window": study.EXPOSURE_WINDOW,
        "recorded_on": today, "source": study.MISSION, "note": note,
    }  # fmt: skip


# --- labels of one stock ----------------------------------------------------------------------------------------------------


def stock_job(job: Job) -> dict[str, Any]:
    started = resource_sample()
    reference, record = io.read_basis(job.code, io.REFERENCE, CAL)
    labels, side = wp2.stock_outcomes(job.permit, job.code, reference, job.days, job.events, job.bench, len(CAL) - 1)
    for frame, suffix in ((side, FILES[1]), (labels, FILES[0])):
        io.save(frame, Path(job.directory) / f"{job.code}{suffix}")
    return {"code": job.code, "identity": job.key, "rows": len(labels), "measurement": phase_receipt("stock", started, resource_sample()), "shared": [record]}


def _jobs(s: Setup, permit: study.OutcomePermit, codes: Sequence[str], directory: Path, key: str, bench: Bench) -> list[Job]:
    days, events = wp2.wanted_days(s.tables), wp2.main_events(s.tables)
    by_code = [{str(code): part for code, part in frame.groupby("code")} for frame in (days, events)]
    return [Job(code, str(directory), key, permit, by_code[0].get(code, days.head(0)), by_code[1].get(code, events.head(0)), bench) for code in codes]


def _identity(s: Setup, codes: Sequence[str]) -> dict[str, Any]:
    identity = shared_run.run_identity(wp2.DEFINITION_ID, io.GENERATION, io.CUTOFF.date().isoformat(), codes, s.industries)
    return {**identity, "inputs": {path.name: digest for path, digest in s.price_files.items()}}


def _receipt(s: Setup, out: Path, mode: str, definition: str, parameters: dict[str, Any], results: dict[str, Path], shared: list[dict[str, Any]]) -> None:
    write_run_receipt(
        out / "run_receipt.json",
        run_id=f"lei-bottom-wp2-{mode}-{io.stamp()}",
        definition=f"{wp2.DEFINITION_ID} ({mode}); {definition}",
        parameters={"generation": io.GENERATION, "cutoff": io.CUTOFF.date().isoformat(), "mode": mode, **parameters},
        inputs=fingerprint_inputs([InputSpec("actions", family_dir() / "generations" / io.GENERATION / "actions.parquet", live_producer=False)]),
        results=results,
        preregistration=REPO_ROOT / study.MISSION,
        shared_data=shared,
        sources=[SCRIPT],
        expected_code=s.expected,
    )


def closed_by_counts(s: Setup) -> dict[str, list[str]]:
    """What is not labelled at all, and why."""
    return {name: reasons for name in wp2.MATCHINGS if (reasons := wp2.closed_by_counts(s.prior, name))}


# --- modes ------------------------------------------------------------------------------------------------------------------------


def run_check(args: argparse.Namespace) -> dict[str, Any]:
    s = _setup(args)
    days = wp2.wanted_days(s.tables)
    return {
        **s.evidence,
        "generation": io.GENERATION,
        "inputs": {p.name: d for p, d in s.price_files.items()},
        "stock_days": len(days),
        "closed_by_counts": closed_by_counts(s),
    }


def run_exposure(args: argparse.Namespace) -> dict[str, Any]:
    return exposure_event(_setup(args), datetime.now().date().isoformat())


def _probe_identity(s: Setup, permit: study.OutcomePermit) -> dict[str, Any]:
    """What a probe is valid for: the inputs, the reviewed runner and the exact `research_core` it ran with."""
    return {
        "definition": f"{wp2.DEFINITION_ID} (probe)",
        "generation": io.GENERATION,
        "inputs_sha256": {path.name: digest for path, digest in s.price_files.items()},
        "runner_commit": permit.runner_commit,
        "research_core_tree": study.tree_id("research_core"),
    }


def rehearse(s: Setup) -> dict[str, Any]:
    """The whole scoring on random outcomes: proves that it runs on the real tables and says how long 2,000 rounds take."""
    before = time.perf_counter()
    x = wp2.pretend(s.tables, s.prior, len(CAL))
    setup = time.perf_counter() - before
    seconds: dict[str, float] = {}
    raw: dict[str, Any] = {}
    for job in wp2.JOBS:
        spent = []
        for rounds in PROBE_ROUNDS:
            started = time.perf_counter()
            raw[job] = wp2.score(x, job, rounds)
            spent.append(time.perf_counter() - started)
        slope = max(0.0, (spent[1] - spent[0]) / (PROBE_ROUNDS[1] - PROBE_ROUNDS[0]))
        seconds[job] = spent[0] + slope * scoring.ROUNDS
    wp2.assemble(raw, x.step)
    return {"outcomes": "random, no price was read for them", "setup_seconds": setup, "full_seconds": seconds, "full_seconds_one_worker": sum(seconds.values())}


def run_probe(args: argparse.Namespace) -> dict[str, Any]:
    s = _setup(args)
    permit = study.open_outcomes(io.GENERATION, list(s.price_files))
    out = io.prepare_out(args.out)
    rehearsal = rehearse(s)  # before the first outcome: a scoring that breaks on the real tables shows here
    codes = representative_codes(s.codes)
    key = shared_run.identity_key(_identity(s, codes))
    bench = wp2.bench_opens(io.read_basis(BENCHMARK, io.REFERENCE, CAL)[0])
    tried = []
    with create_run(study.TASK_ID, f"wp2-probe-{io.stamp()}", purpose="WP2 labels of 20 stocks, for timing", owner="wp2_run.py probe") as run:
        for workers in PROBE_WORKERS:
            directory = run.path / f"workers-{workers}"
            directory.mkdir()
            before = resource_sample()
            study.run_jobs(stock_job, _jobs(s, permit, codes, directory, key, bench), workers, io.progress(f"probe workers={workers}", run))
            wall = float(phase_receipt("probe", before, resource_sample())["wall_seconds"])
            for name in (f"{code}{suffix}" for code in codes for suffix in FILES):
                assert_frame_equal(
                    pd.read_parquet(run.path / f"workers-{PROBE_WORKERS[0]}" / name), pd.read_parquet(directory / name), check_exact=True, obj=name
                )
            tried.append({
                "workers": workers,
                "identical_to_serial": True,
                "wall_seconds": wall,
                "extrapolated_full_wall_seconds": wall * len(s.codes) / len(codes),
            })
        run.mark("complete")
    passed = {**_probe_identity(s, permit), "codes": codes, "labels": tried, "scoring": rehearsal, "reports": "times only"}
    study.write_json(out / PROBE_RECORD, passed)  # written last: it exists only when every step above went through
    return {"labels": tried, "scoring_seconds_one_worker": rehearsal["full_seconds_one_worker"], "out": str(out)}


def require_probe(s: Setup, permit: study.OutcomePermit, folder: Path) -> str:
    """SHA-256 of the record of a finished probe on these inputs and this code; reads no price."""
    path = folder / PROBE_RECORD
    if not path.is_file():
        raise SystemExit(f"no {PROBE_RECORD} in {folder}: run the probe first, and go on only when it passes")
    record = json.loads(path.read_text(encoding="utf-8"))
    if wrong := [key for key, value in _probe_identity(s, permit).items() if record.get(key) != value]:
        raise SystemExit(f"{path.name}: {wrong} are not this run's; run the probe again")
    labels, seconds = record.get("labels", []), record.get("scoring", {}).get("full_seconds", {})
    if (
        record.get("codes") != list(representative_codes(s.codes))
        or [row.get("workers") for row in labels] != list(PROBE_WORKERS)
        or not all(row.get("identical_to_serial") is True for row in labels)
        or set(seconds) != set(wp2.JOBS)
        or not all(isinstance(value, (int, float)) for value in seconds.values())
    ):
        raise SystemExit(f"{path.name}: the probe did not finish all its checks")
    return file_digest(path)


def run_first_step(args: argparse.Namespace) -> dict[str, Any]:
    s = _setup(args)
    permit = study.open_outcomes(io.GENERATION, list(s.price_files))
    probe = require_probe(s, permit, args.probe)  # before any price is read
    out = io.prepare_out(args.out)
    identity = _identity(s, s.codes)
    key = shared_run.identity_key(identity)
    benchmark, bench_record = io.read_basis(BENCHMARK, io.REFERENCE, CAL)
    run = (
        open_run(study.TASK_ID, args.resume_run)
        if args.resume_run
        else create_run(study.TASK_ID, f"wp2-first-{io.stamp()}", purpose="WP2 labels of every stock-day of WP1 and D1", owner="wp2_run.py first-step")
    )
    with run:
        shared_run.check_resume(run.path, identity)
        directory, sink = run.path / "stocks", run.path / "measurements.jsonl"
        directory.mkdir(exist_ok=True)
        done = shared_run.done_codes(directory, sink, key, FILES)
        todo = [code for code in s.codes if code not in done]
        started = resource_sample()
        study.run_jobs(stock_job, _jobs(s, permit, todo, directory, key, wp2.bench_opens(benchmark)), args.workers, io.progress("labels", run, sink))
        records = io.finished(sink, s.codes, key)
        parts = [[f for code in s.codes if len(f := pd.read_parquet(directory / f"{code}{suffix}"))] for suffix in FILES]
        labels, side = (pd.concat(part, ignore_index=True) for part in parts)
        wanted = len(wp2.wanted_days(s.tables))
        if len(labels) != wanted or labels.duplicated(["code", "t"]).any() or len(side) != len(wp2.main_events(s.tables)):
            raise AssertionError(f"{len(labels)} labels for {wanted} stock-days, {len(side)} event rows: the labels are not complete")
        paths = {"labels": out / "labels.parquet", "event_side": out / "event_side.parquet"}
        for frame, path in ((labels, paths["labels"]), (side, paths["event_side"])):
            io.save(frame, path)
        step = outcomes.first_step(labels, s.tables.events, s.tables.pairs, s.tables.status, wp2.open_matchings(s.prior))
        paths["first_step"] = out / "first_step.json"
        study.write_json(paths["first_step"], {
            "definition": wp2.DEFINITION_ID,
            "generation": io.GENERATION,
            "exposure": permit.exposure_id,
            "probe_sha256": probe,
            "stock_days": wanted,
            "closed_by_counts": closed_by_counts(s),
            "inputs_sha256": {path.name: digest for path, digest in s.price_files.items()},
            "sha256": {name: file_digest(paths[name]) for name in ("labels", "event_side")},
            "step": step,
        })  # fmt: skip
        spent = phase_receipt("labels", started, resource_sample())
        parameters = {"codes": len(s.codes), "workers": args.workers, "scratch_run": run.path.name, "measurement": spent}
        _receipt(s, out, "first-step", "denominators and unknown rates only", parameters, paths, [*records[s.codes[0]]["shared"], bench_record])
        run.mark("complete")
    closed = {name: gate for name, gate in step["conditions"].items() if not gate["passes"]}
    over = sorted(name for name, gate in step["gates"].items() if not gate["passes"])
    return {"stop": step["stop"], "gates_not_passed": over, "conditions_not_passed": sorted(closed), "out": str(out)}


def saved_step(s: Setup, first: Path) -> tuple[dict[str, Any], dict[str, Path], str | None]:
    """The committed first step, the labels it names, and the review link when a main comparison is over the limit."""
    committed = study.require_committed(study.FIRST_STEP)
    digest = shared_run.require_sha256(first / "first_step.json", file_digest(committed))
    saved = json.loads(committed.read_text(encoding="utf-8"))
    want = {"definition": wp2.DEFINITION_ID, "generation": io.GENERATION, "inputs_sha256": {path.name: d for path, d in s.price_files.items()}}
    if wrong := [key for key, value in want.items() if saved.get(key) != value]:
        raise SystemExit(f"{committed.name}: {wrong} differ from this run")
    paths = {name: first / f"{name}.parquet" for name in ("labels", "event_side")}
    for name, path in paths.items():
        shared_run.require_sha256(path, saved["sha256"][name])
    stop = saved["step"]["stop"]
    if not stop:
        return saved["step"], paths, None
    study.locked_evidence(study.WP2_RUNNER, records=(study.UNKNOWN_REVIEW,))  # stops while the review is not merged
    link = study.independence_link(REPO_ROOT / study.UNKNOWN_REVIEW, generation=io.GENERATION, first_step_sha256=digest, stopped=stop)
    return saved["step"], paths, link


def run_compare(args: argparse.Namespace) -> dict[str, Any]:
    s = _setup(args)
    permit = study.open_outcomes(io.GENERATION, list(s.price_files))
    step, paths, link = saved_step(s, args.first)
    out = io.prepare_out(args.out)
    started = resource_sample()
    x = wp2.Inputs(s.tables, pd.read_parquet(paths["labels"]), pd.read_parquet(paths["event_side"]), step, s.prior, link)
    result = wp2.assemble(wp2.score_all(x, args.workers), step)
    summary = {
        "prerequisites": s.evidence,
        "generation": io.GENERATION,
        "exposure": permit.exposure_id,
        "unknown_review": link,
        "rounds": scoring.ROUNDS,
        "seed": scoring.SEED,
        "workers": args.workers,
        "first_step": {"gates": step["gates"], "stop": step["stop"]},
        "results": result,
        "measurement": phase_receipt("score", started, resource_sample()),
    }
    path = out / "summary.json"
    study.write_json(path, summary)
    parameters = {"rounds": scoring.ROUNDS, "seed": scoring.SEED, "workers": args.workers, "labels_sha256": file_digest(paths["labels"])}
    _receipt(s, out, "compare", "every registered comparison", parameters, {"summary": path}, [])
    return {"headline": result["headline"], "main": {name: item["verdict"] for name, item in result["main"].items()}, "out": str(out)}


MODES = {"check": run_check, "exposure": run_exposure, "probe": run_probe, "first-step": run_first_step, "compare": run_compare}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    for name in MODES:
        p = sub.add_parser(name)
        p.add_argument("--wp1", type=Path, required=True, help="WP1's full output folder")
        p.add_argument("--d1", type=Path, required=True, help="D1's full output folder")
        if name in ("probe", "first-step", "compare"):
            p.add_argument("--out", type=Path, required=True)
        if name in ("first-step", "compare"):
            p.add_argument("--workers", type=int, required=True)
        if name == "first-step":
            p.add_argument("--probe", type=Path, required=True, help="the probe output folder; its record must be about these inputs and this code")
            p.add_argument("--resume-run", default=None, help="a first-step run with the same identity")
        if name == "compare":
            p.add_argument("--first", type=Path, required=True, help="the first-step output folder")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stderr)
    if getattr(args, "workers", 1) < 1:
        raise SystemExit("--workers must be at least 1")
    print(json.dumps(MODES[args.mode](args), ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
