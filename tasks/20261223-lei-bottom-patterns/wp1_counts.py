"""WP1 of the Lei bottom study: events, same-day controls and counts over the universe; reads no outcome.

One-off runner of this study (mission V10 row "WP1 數事件"; steps in `wp1-runbook.md`). Modes:

- `check`: the three facts the mission wants recorded before WP1 (`registration_evidence`), nothing else;
- `probe`: 20 stocks, serial and with 2 and 4 workers (the per-stock files must be identical), with the
  extrapolation to the whole universe; matching runs on the 20 only to show that it runs;
- `full`: every PR17 stock through `lei_bottom_counts_v1.stock_rows`, then same-day ranks, matching and the
  counts; writes the events, their status and the pairs that WP2 reads back;
- `release`: ends the generation hold, only with `--study-done`.

Reads, all read-only: both adjusted bases of the generation passed with `--generation`, `as_of=2026-10-12`
on `pr17_calendar()`; 0050 of the same generation for the market state; `symbol_meta.industry_category`.

Usage:
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp1_counts.py check
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp1_counts.py probe --generation <g> --out <new folder>
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp1_counts.py full --generation <g> --out <new folder> --workers N
    PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp1_counts.py release --generation <g> --study-done
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, cast

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from research_core import lei_bottom_counts_v1 as wp1
from research_core import lei_bottom_run_v1 as study
from research_core import ma_bull_terrain_run_v1 as shared_run
from research_core import ma_bull_terrain_v1 as mbt
from research_core import momentum_only_v1 as mo
from research_core.live_producer import ProducerChangedError, assert_producer_idle, readonly_sqlite, stat_identity
from research_core.maintained_adjusted_daily import family_dir, read_adjusted_daily
from research_core.producer_data import producer_data_root
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, fingerprint_inputs, write_run_receipt
from research_core.scratch_runs import ScratchRun, create_run, open_run
from research_core.strength_flags_run_v1 import representative_codes

LOGGER = logging.getLogger("lei_bottom.wp1")
SCRIPT = Path(__file__).resolve()
CUTOFF = cast(pd.Timestamp, pd.Timestamp("2026-10-12"))
CAL = mo.pr17_calendar()
BENCHMARK = "0050"
WORKER_COUNTS = (1, 2, 4)
MEMORY_SHARE = 0.5
HOLD_CHECK_EVERY = 100
LOG_EVERY = 50
STOCK_FILES = (".parquet", ".events.parquet")  # both must exist for a stock to count as done
REFERENCE, PERMANENT = "reference_factor_adjusted", "permanent_adjusted"


class Job(NamedTuple):
    code: str
    generation: str
    directory: str
    industry: str | None
    market: np.ndarray
    key: str


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%dt%H%M%S")


def _prepare_out(path: Path) -> Path:
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise SystemExit(f"--out must be a new or empty folder: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


# --- reads ---------------------------------------------------------------------------------------------


def _read(code: str, basis: str, generation: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    rows, record = read_adjusted_daily(basis, codes=[code], generation=generation, as_of=CUTOFF, calendar=CAL)
    prepared = rows.drop(columns="Code").set_index("Date").reindex(CAL)
    if not prepared.index.equals(CAL):
        raise AssertionError(f"{code} {basis}: index differs from the calendar")
    return prepared, record


def read_market(generation: str) -> tuple[np.ndarray, dict[str, Any]]:
    """Every day's 0050 state (above its SMA200: 1, 0, or -1 unknown); stops when the generation has no 0050."""
    frame, record = _read(BENCHMARK, REFERENCE, generation)
    close = frame["Close"].to_numpy(dtype=np.float64, na_value=np.nan)
    valid = frame["Quality"].eq(True).fillna(False).to_numpy(dtype=bool) & np.isfinite(close) & (close > 0)
    if not valid.any():
        raise SystemExit(f"{BENCHMARK} has no valid row in generation {generation}; stop and report")
    states = [mbt.market_up(close, valid, day) for day in range(len(close))]
    return np.array([-1 if s is None else int(s) for s in states], dtype=np.int8), record


def read_industries() -> tuple[dict[str, str | None], dict[str, Any]]:
    """Current `symbol_meta.industry_category` per code (read-only; fails if the file changes mid-read)."""
    path = producer_data_root() / "symbol_meta.sqlite"
    wal = path.with_name(path.name + "-wal")

    def identity() -> tuple[Any, Any]:
        return stat_identity(path), stat_identity(wal) if wal.exists() else None

    before = identity()
    with closing(readonly_sqlite(path)) as connection:
        frame = pd.read_sql_query("SELECT code, industry_category FROM symbol_meta", connection)
    if before != identity():
        raise ProducerChangedError(f"producer database/WAL changed during read: {path}")
    if frame["code"].duplicated().any():
        raise ValueError("duplicate codes in symbol_meta")
    industries = {str(c): (None if pd.isna(v) else str(v)) for c, v in zip(frame["code"], frame["industry_category"], strict=True)}
    return industries, {"path": str(path), "rows": len(frame)}


# --- one stock -------------------------------------------------------------------------------------------


def _save(frame: pd.DataFrame, path: Path) -> None:
    temporary = path.with_suffix(".partial")
    frame.to_parquet(temporary, compression="zstd", index=False)
    temporary.replace(path)


def stock_job(job: Job) -> dict[str, Any]:
    """Read both bases, build the rows, write `<code>.events.parquet` and then `<code>.parquet` (the daily panel)."""
    started = resource_sample()
    reference, record = _read(job.code, REFERENCE, job.generation)
    permanent, permanent_record = _read(job.code, PERMANENT, job.generation)
    read_done = resource_sample()
    panel, events, tally = wp1.stock_rows(
        job.code, reference, cast(pd.Series, permanent["restatement_factor"]), industry=job.industry, market=job.market, period=wp1.Period.of(CAL)
    )
    rows_done = resource_sample()
    directory = Path(job.directory)
    _save(events, directory / f"{job.code}.events.parquet")
    _save(panel, directory / f"{job.code}.parquet")
    ended = resource_sample()
    return {
        "code": job.code,
        "identity": job.key,
        "tally": tally,
        "phases": [phase_receipt("read", started, read_done), phase_receipt("rows", read_done, rows_done), phase_receipt("write", rows_done, ended)],
        "measurement": phase_receipt("stock_total", started, ended),
        "shared": [record, permanent_record],
    }


def _progress(label: str, run: ScratchRun, sink: Path | None = None) -> Callable[[int, int, list[dict[str, Any]]], None]:
    """Append finished stocks to `sink`, log every 50 and re-check the producer every 100."""
    state, started = {"last": 0}, time.perf_counter()

    def report(done: int, total: int, chunk: list[dict[str, Any]]) -> None:
        if sink is not None:
            with sink.open("a", encoding="utf-8") as handle:
                handle.writelines(json.dumps(record, ensure_ascii=False, default=str) + "\n" for record in chunk)
        if done // HOLD_CHECK_EVERY > state["last"] // HOLD_CHECK_EVERY:
            assert_producer_idle()
        if done // LOG_EVERY > state["last"] // LOG_EVERY or done == total:
            LOGGER.info("%s %d/%d stocks, %.0fs elapsed", label, done, total, time.perf_counter() - started)
            run.heartbeat(progress={"step": done, "total": total, "label": label})
        state["last"] = done

    return report


def _peak(records: Sequence[dict[str, Any]]) -> int | None:
    peaks = [int(native["peak_working_set_process_lifetime_bytes"]) for r in records if (native := r["measurement"].get("native")) is not None]
    return max(peaks, default=None)


def _measurement(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    return {
        "stocks": len(records),
        "stock_wall_max_seconds": max((float(r["measurement"]["wall_seconds"]) for r in records), default="unknown"),
        "stock_cpu_total_seconds": sum(float(r["measurement"]["cpu_seconds"]) for r in records),
        "peak_working_set_bytes": _peak(records) or "unknown",
    }


def _pool(directory: Path, codes: Sequence[str]) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(ranked panel, events, status, pairs) of every stock file in `directory`."""
    ranked = wp1.add_ranks(pd.concat([pd.read_parquet(directory / f"{code}.parquet") for code in codes], ignore_index=True))
    found = [f for code in codes if len(f := pd.read_parquet(directory / f"{code}.events.parquet"))]
    events = wp1.number_events(pd.concat(found, ignore_index=True) if found else wp1.empty_events(), ranked)
    status, pairs = wp1.match(ranked, events)
    return ranked, events, status, pairs


# --- modes --------------------------------------------------------------------------------------------------


class Setup(NamedTuple):
    evidence: dict[str, Any]
    expected: dict[str, Any]
    generation: str
    codes: list[str]
    out: Path
    market: np.ndarray
    industries: dict[str, str | None]
    records: list[dict[str, Any]]
    identity: dict[str, Any]


def _setup(args: argparse.Namespace, codes: list[str]) -> Setup:
    if cast(pd.Timestamp, CAL[-1]) != CUTOFF:
        raise SystemExit(f"the PR17 calendar does not end on {CUTOFF.date()}")
    evidence = study.registration_evidence()
    assert_producer_idle()
    out = _prepare_out(args.out)
    shared_run.pin_generation(args.generation, study.HOLDER, study.HOLD_REASON)  # kept to the end of WP2
    market, market_record = read_market(args.generation)
    industries, meta = read_industries()
    identity = shared_run.run_identity(wp1.DEFINITION_ID, args.generation, CUTOFF.date().isoformat(), codes, industries)
    return Setup(evidence, code_identity(sources=[SCRIPT]), args.generation, codes, out, market, industries, [market_record, {"symbol_meta": meta}], identity)


def _jobs(s: Setup, codes: Sequence[str], directory: Path) -> list[Job]:
    key = shared_run.identity_key(s.identity)
    return [Job(code, s.generation, str(directory), s.industries.get(code), s.market, key) for code in codes]


def _receipt(s: Setup, mode: str, parameters: dict[str, Any], results: dict[str, Path], shared: list[dict[str, Any]]) -> None:
    write_run_receipt(
        s.out / "run_receipt.json",
        run_id=f"lei-bottom-wp1-{mode}-{_stamp()}",
        definition=f"{wp1.DEFINITION_ID} ({mode}); counts and pairs only, no outcome",
        parameters={"generation": s.generation, "cutoff": CUTOFF.date().isoformat(), "mode": mode, **parameters},
        inputs=fingerprint_inputs([InputSpec("actions", family_dir() / "generations" / s.generation / "actions.parquet", live_producer=False)]),
        results=results,
        preregistration=REPO_ROOT / study.MISSION,
        shared_data=shared,
        sources=[SCRIPT],
        expected_code=s.expected,
    )


def _write_common(s: Setup, summary: dict[str, Any]) -> dict[str, Path]:
    paths = {"summary": s.out / "summary.json", "industries": s.out / "industries.json"}
    study.write_json(paths["summary"], {"prerequisites": s.evidence, "generation": s.generation, "symbol_meta": s.records[1]["symbol_meta"], **summary})
    study.write_json(paths["industries"], {code: s.industries.get(code) for code in s.codes})
    return paths


def run_probe(args: argparse.Namespace) -> dict[str, Any]:
    universe = mo.pr17_codes()
    s = _setup(args, representative_codes(universe))
    with create_run(study.TASK_ID, f"wp1-probe-{_stamp()}", purpose="WP1 compute measurement on 20 stocks", owner="wp1_counts.py probe") as run:
        tried: list[dict[str, Any]] = []
        serial: list[dict[str, Any]] = []
        for workers in WORKER_COUNTS:
            available, peak = host_resources()["physical_available_bytes"], _peak(serial)
            if workers > 1 and (peak is None or available is None or workers * peak > MEMORY_SHARE * available):
                tried.append({"workers": workers, "status": "not_run", "reason": f"serial peak {peak}, available {available} bytes"})
                continue
            directory = run.path / f"workers-{workers}"
            directory.mkdir()
            assert_producer_idle()
            before = resource_sample()
            records = study.run_jobs(stock_job, _jobs(s, s.codes, directory), workers, _progress(f"probe workers={workers}", run))
            wall = float(phase_receipt("probe", before, resource_sample())["wall_seconds"])
            if workers == 1:
                serial = records
            else:
                for name in (f"{code}{suffix}" for code in s.codes for suffix in STOCK_FILES):
                    assert_frame_equal(pd.read_parquet(run.path / "workers-1" / name), pd.read_parquet(directory / name), check_exact=True)
            tried.append({"workers": workers, "status": "run", "identical_to_serial": True, "wall_seconds": wall,
                          "extrapolated_full_wall_seconds": wall * len(universe) / len(s.codes), **_measurement(records)})  # fmt: skip
        before = resource_sample()
        ranked, events, status, _ = _pool(run.path / "workers-1", s.codes)
        pooled = phase_receipt("rank_and_match", before, resource_sample())
        fastest = min((m for m in tried if m["status"] == "run"), key=lambda m: m["wall_seconds"])
        summary = {
            "note": "20 stocks: matching only shows that the program runs; its counts and balance mean nothing at this size",
            "codes": s.codes,
            "host": host_resources(),
            "measurement": tried,
            "recommended_workers": fastest["workers"],
            "recommended_extrapolated_full_wall_seconds": fastest["extrapolated_full_wall_seconds"],
            "rank_and_match": pooled,
            "eligible_days": len(ranked),
            "events": {name: int(events["comparison"].eq(name).sum()) for name in wp1.COMPARISONS},
            "matching_status": {str(k): int(v) for k, v in status["status"].value_counts().items()},
            "quality_true_bad_ohlc": sum(int(r["tally"]["quality_true_bad_ohlc"]) for r in serial),
            "suspended_rows": sum(int(r["tally"]["suspended_rows"]) for r in serial),
            "scratch_run": run.path.name,
        }
        _receipt(s, "probe", {"codes": s.codes}, _write_common(s, summary), [*serial[0]["shared"], s.records[0]])
        run.mark("complete")
    keys = ("recommended_workers", "recommended_extrapolated_full_wall_seconds", "events", "quality_true_bad_ohlc")
    return {**{k: summary[k] for k in keys}, "held_generation": s.generation, "out": str(s.out)}


def run_full(args: argparse.Namespace) -> dict[str, Any]:
    if args.workers < 1:
        raise SystemExit("--workers must be at least 1")
    s = _setup(args, sorted(mo.pr17_codes()))
    key = shared_run.identity_key(s.identity)
    run = (
        open_run(study.TASK_ID, args.resume_run)
        if args.resume_run
        else create_run(study.TASK_ID, f"wp1-full-{_stamp()}", purpose="WP1 events and pairs over the whole universe", owner="wp1_counts.py full")
    )
    with run:
        shared_run.check_resume(run.path, s.identity)
        directory, sink = run.path / "stocks", run.path / "measurements.jsonl"
        directory.mkdir(exist_ok=True)
        done = shared_run.done_codes(directory, sink, key, STOCK_FILES)
        todo = [code for code in s.codes if code not in done]
        LOGGER.info("full: %d codes, %d to do, %d workers, scratch run %s", len(s.codes), len(todo), args.workers, run.path)
        started = resource_sample()
        study.run_jobs(stock_job, _jobs(s, todo, directory), args.workers, _progress("full", run, sink))
        stocks_done = resource_sample()
        lines = (json.loads(line) for line in sink.read_text(encoding="utf-8").splitlines() if line.strip())
        records = {line["code"]: line for line in lines if line.get("identity") == key}
        if missing := sorted(set(s.codes) - set(records)):
            raise AssertionError(f"no tally with this run's identity for {len(missing)} codes, e.g. {missing[:5]}")
        ranked, events, status, pairs = _pool(directory, s.codes)
        counts = wp1.summarize(ranked, events, status, pairs, {code: records[code]["tally"] for code in s.codes}, CAL)
        tables = {"events": s.out / "events.parquet", "status": s.out / "status.parquet", "pairs": s.out / "pairs.parquet"}
        for name, frame in (("events", events), ("status", status), ("pairs", pairs)):
            _save(frame, tables[name])
        ended = resource_sample()
        summary = {
            "workers": args.workers,
            "scratch_run": run.path.name,
            "counts": counts,
            "measurement": {"stocks": phase_receipt("stocks", started, stocks_done), "rank_match_count": phase_receipt("pool", stocks_done, ended),
                            "per_stock": _measurement(list(records.values()))},
        }  # fmt: skip
        results = {**_write_common(s, summary), **tables}
        first = records[s.codes[0]]
        _receipt(s, "full", {"codes": len(s.codes), "workers": args.workers, "scratch_run": run.path.name}, results, [*first["shared"], s.records[0]])
        run.mark("complete")
    main = {name: counts["matchings"][name] for name in wp1.MAIN}
    return {
        "events_after_cooldown": {name: m["events_after_cooldown"] for name, m in main.items()},
        "matched": {name: m["waterfall"]["matched"] for name, m in main.items()},
        "stop_before_wp2": counts["stop_before_wp2"],
        "quality_true_bad_ohlc": counts["universe"]["quality_true_bad_ohlc"],
        "held_generation": s.generation,
        "out": str(s.out),
    }


def run_release(args: argparse.Namespace) -> dict[str, Any]:
    return {"released": shared_run.release_study(args.generation, study_done=args.study_done, holder=study.HOLDER)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("check")
    for name in ("probe", "full"):
        p = sub.add_parser(name)
        p.add_argument("--generation", required=True)
        p.add_argument("--out", type=Path, required=True)
        if name == "full":
            p.add_argument("--workers", type=int, required=True)
            p.add_argument("--resume-run", default=None, help="a full run of this script with the same identity")
    p = sub.add_parser("release")
    p.add_argument("--generation", required=True)
    p.add_argument("--study-done", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stderr)
    modes = {"check": lambda _: study.registration_evidence(), "probe": run_probe, "full": run_full, "release": run_release}
    print(json.dumps(modes[args.mode](args), ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
