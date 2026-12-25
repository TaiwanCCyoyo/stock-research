"""D1 counts of the Lei bottom study: events and controls of the leg-only 2B; reads no outcome.

One-off runner (mission V6 "D1", steps in `d1-runbook.md`). WP1 is not counted again: the days, matching inputs
and states come from WP1's saved panels, and only D1's own column is scanned. Modes:

- `check`: what must be merged and present before a run, nothing else;
- `probe`: 20 stocks, serial and with 4 workers (identical files), with the time extrapolated to the universe;
- `full`: every PR17 stock, then D1's matching; rebuilds P1's pairs on the way and stops unless they equal WP1's.

Usage:
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/d1_counts.py check --wp1 <WP1 full folder>
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/d1_counts.py probe --wp1 <WP1 full folder> --out <new folder>
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/d1_counts.py full --wp1 <WP1 full folder> --out <new folder> --workers N
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple, cast

import pandas as pd
from pandas.testing import assert_frame_equal

from research_core import lei_bottom_counts_v1 as wp1
from research_core import lei_bottom_io_v1 as io
from research_core import lei_bottom_leg_only_v1 as leg_only
from research_core import lei_bottom_run_v1 as study
from research_core import ma_bull_terrain_run_v1 as shared_run
from research_core import momentum_only_v1 as mo
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import family_dir
from research_core.research_measurement_v1 import phase_receipt, resource_sample
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, fingerprint_inputs, write_run_receipt
from research_core.scratch_runs import create_run, open_run
from research_core.strength_flags_run_v1 import representative_codes

SCRIPT = Path(__file__).resolve()
CAL = mo.pr17_calendar()
FILES = (".d1.parquet", ".d1events.parquet")  # both must exist for a stock to count as done
PROBE_WORKERS = (1, 4)


class Job(NamedTuple):
    code: str
    panels: str
    directory: str
    key: str


class Setup(NamedTuple):
    evidence: dict[str, Any]
    expected: dict[str, Any]
    files: dict[str, Path]
    codes: list[str]
    panels: Path
    industries: dict[str, str | None]


def _setup(args: argparse.Namespace) -> Setup:
    if cast(pd.Timestamp, CAL[-1]) != io.CUTOFF:
        raise SystemExit(f"the PR17 calendar does not end on {io.CUTOFF.date()}")
    evidence = study.locked_evidence(study.D1_RUNNER, records=(study.WP1_RECORD, study.NEAR_MISS_RECORD))
    assert_producer_idle()
    shared_run.require_held(io.GENERATION, study.HOLDER)
    codes = sorted(mo.pr17_codes())
    files = io.wp1_files(args.wp1)
    industries = json.loads(files["industries.json"].read_text(encoding="utf-8"))
    return Setup(evidence, code_identity(sources=[SCRIPT]), files, codes, io.wp1_panels(codes, industries), industries)


def stock_job(job: Job) -> dict[str, Any]:
    started = resource_sample()
    reference, record = io.read_basis(job.code, io.REFERENCE, CAL)
    panel = pd.read_parquet(Path(job.panels) / f"{job.code}.parquet", columns=["t", "B"])
    states, events, tally = leg_only.stock_days(job.code, reference, panel, wp1.Period.of(CAL))
    for frame, suffix in ((events, FILES[1]), (states, FILES[0])):
        io.save(frame, Path(job.directory) / f"{job.code}{suffix}")
    return {"code": job.code, "identity": job.key, "tally": tally, "measurement": phase_receipt("stock", started, resource_sample()), "shared": [record]}


def _identity(s: Setup, codes: Sequence[str]) -> dict[str, Any]:
    return shared_run.run_identity(leg_only.DEFINITION_ID, io.GENERATION, io.CUTOFF.date().isoformat(), codes, s.industries)


def _jobs(s: Setup, codes: Sequence[str], directory: Path, key: str) -> list[Job]:
    return [Job(code, str(s.panels), str(directory), key) for code in codes]


def run_check(args: argparse.Namespace) -> dict[str, Any]:
    s = _setup(args)
    return {**s.evidence, "generation": io.GENERATION, "wp1_files": sorted(s.files), "wp1_panels": len(s.codes)}


def run_probe(args: argparse.Namespace) -> dict[str, Any]:
    s = _setup(args)
    out = io.prepare_out(args.out)
    codes = representative_codes(s.codes)
    key = shared_run.identity_key(_identity(s, codes))
    tried = []
    with create_run(study.TASK_ID, f"d1-probe-{io.stamp()}", purpose="D1 counts on 20 stocks", owner="d1_counts.py probe", depends_on=[str(s.panels)]) as run:
        for workers in PROBE_WORKERS:
            directory = run.path / f"workers-{workers}"
            directory.mkdir()
            before = resource_sample()
            study.run_jobs(stock_job, _jobs(s, codes, directory, key), workers, io.progress(f"probe workers={workers}", run))
            wall = float(phase_receipt("probe", before, resource_sample())["wall_seconds"])
            for name in (f"{code}{suffix}" for code in codes for suffix in FILES):
                assert_frame_equal(
                    pd.read_parquet(run.path / f"workers-{PROBE_WORKERS[0]}" / name), pd.read_parquet(directory / name), check_exact=True, obj=name
                )
            tried.append({"workers": workers, "wall_seconds": wall, "extrapolated_full_wall_seconds": wall * len(s.codes) / len(codes)})
        run.mark("complete")
    summary = {"prerequisites": s.evidence, "generation": io.GENERATION, "codes": codes, "measurement": tried, "main_2b_equals_wp1": True}
    study.write_json(out / "summary.json", summary)
    return {"measurement": tried, "out": str(out)}


def run_full(args: argparse.Namespace) -> dict[str, Any]:
    if args.workers < 1:
        raise SystemExit("--workers must be at least 1")
    s = _setup(args)
    out = io.prepare_out(args.out)
    identity = _identity(s, s.codes)
    key = shared_run.identity_key(identity)
    run = (
        open_run(study.TASK_ID, args.resume_run)
        if args.resume_run
        else create_run(
            study.TASK_ID,
            f"d1-full-{io.stamp()}",
            purpose="D1 events and pairs over the whole universe",
            owner="d1_counts.py full",
            depends_on=[str(s.panels)],
        )
    )
    with run:
        shared_run.check_resume(run.path, identity)
        directory, sink = run.path / "stocks", run.path / "measurements.jsonl"
        directory.mkdir(exist_ok=True)
        done = shared_run.done_codes(directory, sink, key, FILES)
        started = resource_sample()
        todo = [code for code in s.codes if code not in done]
        study.run_jobs(stock_job, _jobs(s, todo, directory, key), args.workers, io.progress("full", run, sink))
        scanned = resource_sample()
        records = io.finished(sink, s.codes, key)
        parts = []
        for code in s.codes:
            panel, states = pd.read_parquet(s.panels / f"{code}.parquet"), pd.read_parquet(directory / f"{code}{FILES[0]}")
            if not panel["t"].equals(states["t"]):
                raise AssertionError(f"{code}: D1's days differ from WP1's panel")
            parts.append(panel.assign(**{leg_only.NAME: states[leg_only.NAME].to_numpy()}))
        found = [f for code in s.codes if len(f := pd.read_parquet(directory / f"{code}{FILES[1]}"))]
        wp1_events, wp1_pairs = (pd.read_parquet(s.files[name]) for name in ("events.parquet", "pairs.parquet"))
        pooled = leg_only.pool(pd.concat(parts, ignore_index=True), pd.concat(found, ignore_index=True) if found else wp1.empty_events(), wp1_events, wp1_pairs)
        counts = leg_only.summarize(pooled, wp1_events, [records[code]["tally"] for code in s.codes])
        tables = {f"d1_{name}": out / f"d1_{name}.parquet" for name in ("events", "status", "pairs")}
        for (name, path), frame in zip(tables.items(), (pooled.events, pooled.status, pooled.pairs), strict=True):
            io.save(frame, path)
            logging.info("%s: %d rows", name, len(frame))
        summary = {
            "prerequisites": s.evidence,
            "generation": io.GENERATION,
            "workers": args.workers,
            "scratch_run": run.path.name,
            "wp1_sha256": io.WP1_SHA256,
            "counts": counts,
            "measurement": {"stocks": phase_receipt("stocks", started, scanned), "match": phase_receipt("match", scanned, resource_sample())},
        }
        study.write_json(out / "summary.json", summary)
        write_run_receipt(
            out / "run_receipt.json",
            run_id=f"lei-bottom-d1-full-{io.stamp()}",
            definition=f"{leg_only.DEFINITION_ID}; counts and pairs only, no outcome",
            parameters={"generation": io.GENERATION, "cutoff": io.CUTOFF.date().isoformat(), "codes": len(s.codes), "workers": args.workers},
            inputs=fingerprint_inputs([InputSpec("actions", family_dir() / "generations" / io.GENERATION / "actions.parquet", live_producer=False)]),
            results={"summary": out / "summary.json", **tables},
            preregistration=REPO_ROOT / study.MISSION,
            shared_data=records[s.codes[0]]["shared"],
            sources=[SCRIPT],
            expected_code=s.expected,
        )
        run.mark("complete")
    return {"against_p1": counts["against_p1"], "waterfall": counts["matching"]["waterfall"], "closed": counts["closed"], "out": str(out)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    for name in ("check", "probe", "full"):
        p = sub.add_parser(name)
        p.add_argument("--wp1", type=Path, required=True, help="WP1's full output folder")
        if name != "check":
            p.add_argument("--out", type=Path, required=True)
        if name == "full":
            p.add_argument("--workers", type=int, required=True)
            p.add_argument("--resume-run", default=None, help="a D1 full run with the same identity")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stderr)
    print(json.dumps({"check": run_check, "probe": run_probe, "full": run_full}[args.mode](args), ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
