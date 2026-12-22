"""WP1 of the ma-bull-terrain study: count events, groups and flags over the universe; read no outcome.

One-off runner of this study (mission V9 row "WP1 數事件"). Two modes, neither of which computes any
outcome (`label_outcome`, `trade` and the scoring functions of `ma_bull_terrain_v1` are never called):

- `probe`: 20-stock compute measurement (serial, 2 and 4 workers; the per-stock parquets must be
  identical) and the extrapolation to the 1,942-code universe, plus the same counts on the 20 codes.
- `full`: the whole PR17 universe through `ma_bull_terrain_counts_v1.event_rows`, then
  `summarize` for the counts the mission lists for WP1.

Reads, all read-only, on the generation passed with `--generation`: every code of `reference_factor_adjusted` and `permanent_adjusted` with
`as_of=2026-10-12` on `pr17_calendar()`; 0050's `reference_factor_adjusted` closes for the market
subgroup; the producer's current `symbol_meta.industry_category` for the industry subgroup.

One generation for the whole study (WP1 and WP2): the first run holds it as `ma-bull-terrain`; every
later run refuses another generation, and nothing here releases the hold except `release`, run
deliberately once WP2 has read it or the study is given up. A resumed `full` run must have the same
identity (generation, cutoff, commit, source hashes, universe, industry mapping) as the run it
resumes, and a stock is skipped only when both its parquet and its tally carry that identity.

Usage:
    PYTHONPATH=. uv run python tasks/20261221-ma-bull-terrain/wp1_counts.py probe --generation <g> --out <new folder>
    PYTHONPATH=. uv run python tasks/20261221-ma-bull-terrain/wp1_counts.py full --generation <g> --out <new folder> --workers N
    PYTHONPATH=. uv run python tasks/20261221-ma-bull-terrain/wp1_counts.py release --generation <g> --study-done
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from research_core import ma_bull_terrain_counts_v1 as wp1
from research_core import momentum_only_v1 as mo
from research_core.live_producer import ProducerChangedError, assert_producer_idle, readonly_sqlite, stat_identity
from research_core.maintained_adjusted_daily import current_generation, family_dir, held_generations, hold_generation, read_adjusted_daily, release_generation
from research_core.producer_data import producer_data_root
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, fingerprint_inputs, write_run_receipt
from research_core.scratch_runs import ScratchRun, create_run, open_run
from research_core.strength_flags_run_v1 import representative_codes

LOGGER = logging.getLogger("ma_bull_terrain.wp1")
SCRIPT = Path(__file__).resolve()
TASK_ID = "20261221-ma-bull-terrain"
HOLDER = "ma-bull-terrain"
MISSION = REPO_ROOT / "tasks" / TASK_ID / "mission.md"
CUTOFF = cast(pd.Timestamp, pd.Timestamp("2026-10-12"))
CAL = mo.pr17_calendar()
LAST = len(CAL) - 1
BENCHMARK = "0050"
WORKER_COUNTS = (1, 2, 4)
MEMORY_SHARE = 0.5
HOLD_CHECK_EVERY = 100
LOG_EVERY = 50
REFERENCE_BASIS, PERMANENT_BASIS = "reference_factor_adjusted", "permanent_adjusted"

IDENTITY_FILE = "identity.json"
SINK_KEYS = ("code", "identity", "events", "tally", "phases", "measurement", "shared")
SOURCES = (SCRIPT, REPO_ROOT / "research_core" / "ma_bull_terrain_counts_v1.py", REPO_ROOT / "research_core" / "ma_bull_terrain_v1.py")

Job = tuple[str, str, str, str | None, np.ndarray, np.ndarray, str]


def _jsonable(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, (Path, pd.Timedelta)):
        return str(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)


def _dump(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=_jsonable) + "\n", encoding="utf-8")


def _prepare_out(path: Path) -> Path:
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise SystemExit(f"--out must be a new or empty folder: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%dt%H%M%S")


def _check_cutoff() -> None:
    final = cast(pd.Timestamp, CAL[LAST])
    if final != CUTOFF:
        raise SystemExit(f"the PR17 calendar ends {final.date()}, not {CUTOFF.date()}")


# --- one generation for the study, run identity ---------------------------------------------------


def pin_generation(generation: str) -> None:
    """Hold `generation` for the study; refuse when this study already holds another one."""
    held = [g for g, records in held_generations().items() if any(r.get("holder") == HOLDER for r in records)]
    if held and held != [generation]:
        raise SystemExit(f"{HOLDER} already holds generation {held}; the study reads one generation (release it deliberately first)")
    current_generation(generation=generation)
    hold_generation(generation, holder=HOLDER, reason="ma-bull-terrain WP1 and WP2 read this one generation; release after WP2 with wp1_counts.py release")


def _digest(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=_jsonable).encode("utf-8")).hexdigest()


def run_identity(generation: str, codes: Sequence[str], industries: dict[str, str | None]) -> dict[str, Any]:
    """Everything a stock's rows depend on; a resumed run must match it exactly."""
    code = code_identity()
    if code["dirty"]:
        raise SystemExit("the checkout has uncommitted changes to tracked files; run from a clean commit")
    return {
        "definition": wp1.DEFINITION_ID,
        "generation": generation,
        "cutoff": CUTOFF.date().isoformat(),
        "commit": code["commit"],
        "sources": {str(path.relative_to(REPO_ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in SOURCES},
        "universe_sha256": _digest(list(codes)),
        "industries_sha256": _digest({c: industries.get(c) for c in codes}),
    }


def _identity_key(identity: dict[str, Any]) -> str:
    return _digest(identity)


def check_resume(run: ScratchRun, identity: dict[str, Any]) -> None:
    """Write the identity on a new run; on a resumed one, stop unless it is the same."""
    path = run.path / IDENTITY_FILE
    if not path.exists():
        stocks = run.path / "stocks"
        if stocks.is_dir() and any(stocks.glob("*.parquet")):
            raise SystemExit(f"{run.path.name} has stock files but no {IDENTITY_FILE}; start a new run")
        _dump(path, identity)
        return
    stored = json.loads(path.read_text(encoding="utf-8"))
    if stored != json.loads(json.dumps(identity, default=_jsonable)):
        differs = sorted(k for k in set(stored) | set(identity) if stored.get(k) != identity.get(k))
        raise SystemExit(f"cannot resume {run.path.name}: its identity differs in {differs}; start a new run")


def _done_codes(directory: Path, sink: Path, key: str) -> set[str]:
    """Codes whose parquet exists and whose tally line carries `key` (the last line per code wins)."""
    if not sink.exists():
        return set()
    latest: dict[str, str | None] = {}
    for line in sink.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            latest[record["code"]] = record.get("identity")
    return {code for code, stamp in latest.items() if stamp == key and (directory / f"{code}.parquet").exists()}


# --- reads -------------------------------------------------------------------------------------


def _read(code: str, basis: str, generation: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    rows, record = read_adjusted_daily(basis, codes=[code], generation=generation, as_of=CUTOFF, calendar=CAL)
    prepared = rows.drop(columns="Code").set_index("Date").reindex(CAL)
    if not prepared.index.equals(CAL):
        raise AssertionError(f"{code} {basis}: index differs from the calendar")
    return prepared, record


def read_benchmark(generation: str) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """0050's adjusted closes and validity on the calendar; stops when the generation has no 0050."""
    frame, record = _read(BENCHMARK, REFERENCE_BASIS, generation)
    close = frame["Close"].to_numpy(dtype=np.float64, na_value=np.nan)
    valid = frame["Quality"].eq(True).fillna(False).to_numpy(dtype=bool) & np.isfinite(close) & (close > 0)
    if not valid.any():
        raise SystemExit(f"{BENCHMARK} has no valid row in generation {generation}; stop and report")
    return close, valid, record


def read_industries() -> tuple[dict[str, str | None], dict[str, Any]]:
    """Current `symbol_meta.industry_category` per code (read-only; fails if the file changes mid-read)."""
    path = producer_data_root() / "symbol_meta.sqlite"
    wal = path.with_name(path.name + "-wal")
    before = (stat_identity(path), stat_identity(wal) if wal.exists() else None)
    with closing(readonly_sqlite(path)) as connection:
        frame = pd.read_sql_query("SELECT code, industry_category FROM symbol_meta", connection)
    if before != (stat_identity(path), stat_identity(wal) if wal.exists() else None):
        raise ProducerChangedError(f"producer database/WAL changed during read: {path}")
    if frame["code"].duplicated().any():
        raise ValueError("duplicate codes in symbol_meta")
    industries = {str(c): (None if pd.isna(v) else str(v)) for c, v in zip(frame["code"], frame["industry_category"], strict=True)}
    return industries, {"path": str(path), "rows": len(frame)}


# --- one stock -----------------------------------------------------------------------------------


def stock_job(job: Job) -> dict[str, Any]:
    """One stock: read both bases, build the event rows, write `<code>.parquet`."""
    code, generation, directory, industry, bench_close, bench_valid, key = job
    started = resource_sample()
    reference, ref_record = _read(code, REFERENCE_BASIS, generation)
    permanent, perm_record = _read(code, PERMANENT_BASIS, generation)
    read_done = resource_sample()
    events, tally = wp1.event_rows(
        code, reference, cast(pd.Series, permanent["restatement_factor"]), industry=industry, bench_close=bench_close, bench_valid=bench_valid, last=LAST
    )
    rows_done = resource_sample()
    path = Path(directory) / f"{code}.parquet"
    temporary = path.with_suffix(".partial.parquet")
    events.to_parquet(temporary, compression="zstd", index=False)
    temporary.replace(path)
    ended = resource_sample()
    return {
        "code": code,
        "identity": key,
        "events": len(events),
        "tally": tally,
        "phases": [phase_receipt("read", started, read_done), phase_receipt("rows", read_done, rows_done), phase_receipt("write", rows_done, ended)],
        "measurement": phase_receipt("stock_total", started, ended),
        "shared": [ref_record, perm_record],
    }


def bounded_jobs(jobs: Sequence[Job], workers: int, progress: Callable[[int, int, list[dict[str, Any]]], None] | None = None) -> list[dict[str, Any]]:
    """Serial in-process for one worker; else a pool fed `workers` jobs at a time, in fixed input order."""
    records: list[dict[str, Any]] = []
    if workers == 1:
        for position, job in enumerate(jobs, 1):
            records.append(stock_job(job))
            if progress is not None:
                progress(position, len(jobs), records[-1:])
        return records
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(jobs), workers):
            chunk = list(pool.map(stock_job, jobs[start : start + workers]))
            records.extend(chunk)
            if progress is not None:
                progress(min(start + workers, len(jobs)), len(jobs), chunk)
    return records


def _progress(label: str, run: ScratchRun | None, started: float, sink: Path | None = None) -> Callable[[int, int, list[dict[str, Any]]], None]:
    """Log every `LOG_EVERY` stocks and re-check the producer every `HOLD_CHECK_EVERY` in the main process."""
    state = {"last": 0}

    def report(done: int, total: int, chunk: list[dict[str, Any]]) -> None:
        if sink is not None and chunk:
            with sink.open("a", encoding="utf-8") as handle:
                for record in chunk:
                    line = {k: record[k] for k in SINK_KEYS}
                    handle.write(json.dumps(line, default=_jsonable) + "\n")
        if done // HOLD_CHECK_EVERY > state["last"] // HOLD_CHECK_EVERY:
            assert_producer_idle()
        if done // LOG_EVERY > state["last"] // LOG_EVERY or done == total:
            LOGGER.info("%s %d/%d stocks, %.0fs elapsed", label, done, total, time.perf_counter() - started)
            if run is not None:
                run.heartbeat(progress={"step": done, "total": total, "label": label})
        state["last"] = done

    return report


def _peak(record: dict[str, Any]) -> int | None:
    native = record["measurement"].get("native")
    return None if native is None else int(native["peak_working_set_process_lifetime_bytes"])


def _measurement_summary(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    walls = [float(r["measurement"]["wall_seconds"]) for r in records]
    peaks = [p for r in records if (p := _peak(r)) is not None]
    return {
        "stocks": len(records),
        "stock_wall_mean_seconds": float(np.mean(walls)) if walls else "unknown",
        "stock_wall_max_seconds": float(np.max(walls)) if walls else "unknown",
        "stock_cpu_total_seconds": float(sum(r["measurement"]["cpu_seconds"] for r in records)),
        "max_peak_working_set_bytes": max(peaks) if peaks else "unknown",
        "peak_scope": "process lifetime peak at stock end (a pool worker's peak spans every job it ran)",
    }


def _read_events(directory: Path, codes: Sequence[str]) -> pd.DataFrame:
    frames = [pd.read_parquet(directory / f"{code}.parquet") for code in codes]
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _receipt(
    out: Path, mode: str, parameters: dict[str, Any], generation: str, results: dict[str, Path], shared: list[dict[str, Any]], expected: dict[str, Any]
) -> None:
    write_run_receipt(
        out / "run_receipt.json",
        run_id=f"ma-bull-terrain-wp1-{mode}-{_stamp()}",
        definition=f"{wp1.DEFINITION_ID} ({mode}); counts only, no outcome",
        parameters={"generation": generation, "cutoff": CUTOFF.date().isoformat(), "mode": mode, **parameters},
        inputs=fingerprint_inputs([InputSpec("actions", family_dir() / "generations" / generation / "actions.parquet", live_producer=False)]),
        results=results,
        preregistration=MISSION,
        shared_data=shared,
        sources=[SCRIPT],
        expected_code=expected,
    )


def _jobs(
    codes: Sequence[str], generation: str, directory: Path, industries: dict[str, str | None], bench: tuple[np.ndarray, np.ndarray], key: str
) -> list[Job]:
    return [(code, generation, str(directory), industries.get(code), bench[0], bench[1], key) for code in codes]


def _tallies(records: Sequence[dict[str, Any]]) -> dict[str, dict[str, int]]:
    return {r["code"]: r["tally"] for r in records}


# --- probe ----------------------------------------------------------------------------------------


def measure_workers(
    run: ScratchRun, codes: Sequence[str], generation: str, industries: dict[str, str | None], bench: tuple[np.ndarray, np.ndarray], key: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Serial, then 2 and 4 workers on the same codes; the parallel parquets must equal the serial ones exactly."""
    results: list[dict[str, Any]] = []
    serial: list[dict[str, Any]] = []
    serial_peak: int | None = None
    n_universe = len(mo.pr17_codes())
    for workers in WORKER_COUNTS:
        if workers > 1:
            available = host_resources()["physical_available_bytes"]
            if serial_peak is None or available is None:
                results.append({"workers": workers, "status": "not_run", "reason": "serial peak or available memory unknown"})
                continue
            if workers * serial_peak > MEMORY_SHARE * available:
                reason = f"{workers} x serial peak {serial_peak} exceeds {MEMORY_SHARE:.0%} of available {available} bytes"
                results.append({"workers": workers, "status": "not_run", "reason": reason})
                continue
        target = run.path / f"workers-{workers}"
        target.mkdir(exist_ok=True)
        assert_producer_idle()
        before = resource_sample()
        jobs = _jobs(codes, generation, target, industries, bench, key)
        records = bounded_jobs(jobs, workers, _progress(f"probe workers={workers}", run, time.perf_counter()))
        batch = phase_receipt("probe_total", before, resource_sample())
        if workers == 1:
            serial = records
            serial_peak = max((p for r in records if (p := _peak(r)) is not None), default=None)
        else:
            for code in codes:
                assert_frame_equal(pd.read_parquet(run.path / "workers-1" / f"{code}.parquet"), pd.read_parquet(target / f"{code}.parquet"), check_exact=True)
        wall = float(batch["wall_seconds"])
        results.append({
            "workers": workers,
            "status": "run",
            "identical": True if workers > 1 else "reference",
            "probe_wall_seconds": wall,
            "probe_cpu_seconds": float(batch["cpu_seconds"]),
            "summary": _measurement_summary(records),
            "extrapolated_full_wall_seconds": wall * n_universe / len(codes),
        })
        LOGGER.info("workers=%d wall=%.1fs cpu=%.1fs", workers, wall, batch["cpu_seconds"])
    return results, serial, serial[0]["shared"] if serial else []


def _codes(args: argparse.Namespace, default: Sequence[str]) -> list[str]:
    universe = mo.pr17_codes()
    codes = list(args.codes) if args.codes else list(default)
    if not_in := [c for c in codes if c not in set(universe)]:
        raise SystemExit(f"codes not in the PR17 universe: {not_in}")
    return codes


def run_probe(args: argparse.Namespace) -> dict[str, Any]:
    assert_producer_idle()
    _check_cutoff()
    generation: str = args.generation
    codes = _codes(args, representative_codes(mo.pr17_codes()))
    out = _prepare_out(args.out)
    expected = code_identity(sources=[SCRIPT])
    pin_generation(generation)  # kept after the run: WP1 full and WP2 read the same generation
    bench_close, bench_valid, bench_record = read_benchmark(generation)
    industries, meta_record = read_industries()
    identity = run_identity(generation, codes, industries)
    key = _identity_key(identity)
    with create_run(TASK_ID, f"wp1-probe-{_stamp()}", purpose="WP1 compute measurement and 20-stock counts", owner="wp1_counts.py probe") as run:
        check_resume(run, identity)
        started = time.perf_counter()
        measurement, serial, shared = measure_workers(run, codes, generation, industries, (bench_close, bench_valid), key)
        events = _read_events(run.path / "workers-1", codes)
        admitted = [m for m in measurement if m["status"] == "run"]
        fastest = min(admitted, key=lambda m: m["probe_wall_seconds"])
        summary = {
            "identity": identity,
            "codes": codes,
            "universe_codes": len(mo.pr17_codes()),
            "host": host_resources(),
            "measurement": measurement,
            "recommended_workers": fastest["workers"],
            "recommended_extrapolated_full_wall_seconds": fastest["extrapolated_full_wall_seconds"],
            "benchmark": {"code": BENCHMARK, "valid_rows": int(bench_valid.sum())},
            "symbol_meta": meta_record,
            "counts": wp1.summarize(events, _tallies(serial), LAST) if len(events) else "no events",
            "scratch_run": run.path.name,
            "wall_seconds": time.perf_counter() - started,
        }
        summary_path, industries_path = out / "summary.json", out / "industries.json"
        _dump(summary_path, summary)
        _dump(industries_path, {c: industries.get(c) for c in codes})
        parameters = {"codes": codes, "workers_tried": list(WORKER_COUNTS), "identity": identity}
        results = {"summary": summary_path, "industries": industries_path}
        _receipt(out, "probe", parameters, generation, results, [*shared, bench_record], expected)
        run.mark("complete")
    return {
        "recommended_workers": summary["recommended_workers"],
        "extrapolated_full_wall_seconds": summary["recommended_extrapolated_full_wall_seconds"],
        "workers": {str(m["workers"]): m.get("probe_wall_seconds", m.get("reason")) for m in measurement},
        "held_generation": generation,
        "out": str(out),
    }


def run_full(args: argparse.Namespace) -> dict[str, Any]:
    assert_producer_idle()
    _check_cutoff()
    generation: str = args.generation
    codes = sorted(set(_codes(args, mo.pr17_codes())))
    out = _prepare_out(args.out)
    expected = code_identity(sources=[SCRIPT])
    pin_generation(generation)  # kept after the run: WP2 reads the same generation
    bench_close, bench_valid, bench_record = read_benchmark(generation)
    industries, meta_record = read_industries()
    identity = run_identity(generation, codes, industries)
    key = _identity_key(identity)
    run = (
        open_run(TASK_ID, args.resume_run)
        if args.resume_run
        else create_run(TASK_ID, f"wp1-full-{_stamp()}", purpose="WP1 counts over the whole universe", owner="wp1_counts.py full")
    )
    with run:
        check_resume(run, identity)
        directory = run.path / "stocks"
        directory.mkdir(exist_ok=True)
        sink = run.path / "measurements.jsonl"
        done = _done_codes(directory, sink, key)
        todo = [code for code in codes if code not in done]
        LOGGER.info("full: %d codes, %d to do, %d workers, scratch run %s", len(codes), len(todo), args.workers, run.path)
        wall0, cpu0 = time.perf_counter(), time.process_time()
        bounded_jobs(_jobs(todo, generation, directory, industries, (bench_close, bench_valid), key), args.workers, _progress("full", run, wall0, sink))
        wall, cpu = time.perf_counter() - wall0, time.process_time() - cpu0
        lines = [json.loads(line) for line in sink.read_text(encoding="utf-8").splitlines() if line.strip()] if sink.exists() else []
        by_code = {line["code"]: line for line in lines if line["code"] in set(codes) and line.get("identity") == key}
        if missing := sorted(set(codes) - set(by_code)):
            raise AssertionError(f"no tally with this run's identity for {len(missing)} codes, e.g. {missing[:5]}")
        events = _read_events(directory, codes)
        wp1.assert_no_outcome(events)
        events_path = out / "events.parquet"
        events.to_parquet(events_path, compression="zstd", index=False)
        records = list(by_code.values())
        summary = {
            "identity": identity,
            "workers": args.workers,
            "scratch_run": run.path.name,
            "benchmark": {"code": BENCHMARK, "valid_rows": int(bench_valid.sum())},
            "symbol_meta": meta_record,
            "counts": wp1.summarize(events, _tallies(records), LAST),
            "measurement": {"parent_wall_seconds": wall, "parent_cpu_seconds": cpu, **_measurement_summary(records)},
        }
        summary_path, industries_path = out / "summary.json", out / "industries.json"
        _dump(summary_path, summary)
        _dump(industries_path, {c: industries.get(c) for c in codes})
        parameters = {"codes": len(codes), "workers": args.workers, "scratch_run": run.path.name, "identity": identity}
        shared = [*records[0]["shared"], bench_record] if records else [bench_record]
        results = {"summary": summary_path, "events": events_path, "industries": industries_path}
        _receipt(out, "full", parameters, generation, results, shared, expected)
        run.mark("complete")
    counts = summary["counts"]
    gates = {name: {"a": c["side_a"]["event_part_of_minimum"], "b": c["side_b"]["event_part_of_minimum"]} for name, c in counts["comparisons"].items()}
    return {
        "events": counts["waterfall"]["events_after_cooldown"],
        "main_sample": counts["waterfall"]["main_sample"],
        "event_part_of_minimum": gates,
        "quality_true_bad_ohlc": counts["universe"]["quality_true_bad_ohlc"],
        "held_generation": generation,
        "wall_seconds": wall,
        "out": str(out),
    }


def run_release(args: argparse.Namespace) -> dict[str, Any]:
    """Release the study's hold, only for the generation named and only when told the study is done."""
    if not args.study_done:
        raise SystemExit("release needs --study-done: WP2 has read the generation, or the study is given up")
    held = [g for g, records in held_generations().items() if any(r.get("holder") == HOLDER for r in records)]
    if held != [args.generation]:
        raise SystemExit(f"{HOLDER} holds {held}, not {args.generation}; nothing released")
    return {"released": release_generation(HOLDER)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    for name in ("probe", "full"):
        p = sub.add_parser(name)
        p.add_argument("--generation", required=True)
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--codes", nargs="+", default=None)
        if name == "full":
            p.add_argument("--workers", type=int, required=True)
            p.add_argument("--resume-run", default=None, help="a full run of this script with the same identity")
    p = sub.add_parser("release")
    p.add_argument("--generation", required=True)
    p.add_argument("--study-done", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stderr)
    if args.mode == "full" and args.workers < 1:
        raise SystemExit("--workers must be at least 1")
    result = {"probe": run_probe, "full": run_full, "release": run_release}[args.mode](args)
    print(json.dumps(result, ensure_ascii=False, default=_jsonable))


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    main()
