"""Run from the directory containing this file with project research_core on PYTHONPATH."""

import argparse
import json
import os
import pickle
import shutil
from collections import deque
from collections.abc import Iterator
from concurrent.futures import Future, ProcessPoolExecutor
from contextlib import nullcontext as NoPool
from itertools import batched
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from wave3_stock import FLAGS, OHLC, Computed, Job, compute, totals
from wave_paths import evidence_input

from research_core import maintained_adjusted_daily as src
from research_core import scratch_runs
from research_core.live_producer import assert_producer_idle
from research_core.momentum_only_v1 import CUTOFF, PR17_PINS, PR17_UNIVERSE, pr17_calendar, pr17_codes
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import InputSpec, changed_results, code_identity, fingerprint_inputs, write_run_receipt
from research_core.strength_flags_run_v1 import representative_codes

TASK = "20261105-pattern-stops-high-multiples"
BASIS = "reference_factor_adjusted"
HERE = Path(__file__).resolve().parent
GEN = "2026-12-17-20261217T123103Z"
CAL = pr17_calendar()
COLS = ["Code", "Date", *OHLC, "Quality", "RawClose", "VolumeLots"]
DEFINITION = "astra-wave3-local-20261218"


def dump(p: Path, d: object) -> None:
    with p.open("x", encoding="utf8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1, default=str)


def load(codes: list[str], gen: str) -> tuple[list[Job], dict[str, Any]]:
    p, r = src.read_adjusted_daily(BASIS, codes=codes, as_of=CUTOFF, calendar=CAL, generation=gen, columns=COLS)
    if r["generation"] != gen or r["as_of"] != CUTOFF or len(p) != len(codes) * len(CAL) or p.Code.drop_duplicates().tolist() != list(codes):
        raise ValueError("wrong generation, dates or universe")
    jobs: list[Job] = []
    for code, df in p.groupby("Code", sort=False):
        frame = df.drop(columns="Code").set_index("Date")
        if not frame.index.equals(CAL):
            raise ValueError("calendar " + str(code))
        jobs.append((str(code), frame, False))
    return jobs, r


def ping() -> int:
    return os.getpid()


def ordered(jobs: list[Job], pool: ProcessPoolExecutor | None, n: int) -> Iterator[Computed]:
    if pool is None:
        for j in jobs:
            yield compute(j)
        return
    pending: deque[Future[Computed]] = deque()
    for job in jobs:
        pending.append(pool.submit(compute, job))
        if len(pending) >= n:
            yield pending.popleft().result()
    for f in pending:
        yield f.result()


def summary(ticks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    data: dict[str, dict[str, Any]] = {}
    for r in ticks:
        d = data.setdefault(r["phase"], dict(wall=0.0, cpu=0.0, rss=None, read=None, write=None))
        d["wall"] += r["wall_seconds"]
        d["cpu"] += r["cpu_seconds"]
        if r["native"]:
            d["rss"] = max(d["rss"] or 0, r["native"]["peak_working_set_process_lifetime_bytes"])
            for k, name in [("read", "ReadTransferCount"), ("write", "WriteTransferCount")]:
                if name in r["native"]["io_delta"]:
                    d[k] = (d[k] or 0) + r["native"]["io_delta"][name]
    return data


def measure(jobs: list[Job], path: Path) -> tuple[dict[str, Any], list[pd.DataFrame]]:
    ref: list[pd.DataFrame] = []
    stats: dict[int, dict[str, Any]] = {}
    for n in (1, 2, 4):
        begin = resource_sample()
        pool = ProcessPoolExecutor(max_workers=n) if n > 1 else None
        if pool:
            list(f.result() for f in [pool.submit(ping) for _ in range(n)])
        ready = resource_sample()
        ticks: list[dict[str, Any]] = []
        size = 0
        try:
            for i, (df, t, _) in enumerate(ordered(jobs, pool, n)):
                ticks.extend(t)
                if n == 1:
                    ref.append(df)
                elif not ref[i].equals(df):
                    raise ValueError(f"worker mismatch {n}/{i}")
                size += df.memory_usage(index=True, deep=True).sum()
        finally:
            if pool:
                pool.shutdown()
        after = resource_sample()
        phases = summary(ticks)
        rss = max([r["rss"] or 0 for r in phases.values()])
        stats[n] = dict(
            startup=phase_receipt("launch", begin, ready),
            elapsed=phase_receipt("compute", ready, after),
            phases=phases,
            stock_ram_avg=int(size / len(jobs)),
            max_worker_peak=rss or None,
        )
        print(n, "workers", round(after["wall"] - begin["wall"], 2), "s", rss, "peak", flush=True)
    before = resource_sample()
    serialized = sum(len(pickle.dumps((job, v), protocol=5)) for job, v in zip(jobs, ref))
    serialization = phase_receipt("wire_proxy", before, resource_sample())
    before = resource_sample()
    size = 0
    for df in ref:
        table = pa.Table.from_pandas(df, preserve_index=False)
        sink = pa.BufferOutputStream()
        pq.write_table(table, sink, compression="zstd")
        buf = sink.getvalue()
        size += len(buf)
        if not df.equals(pq.ParquetFile(pa.BufferReader(buf)).read().to_pandas()):
            raise ValueError("parquet parity")
    parquet = phase_receipt("parquet_memory_roundtrip", before, resource_sample())
    before = resource_sample()
    for i, (code, stock, _) in enumerate(jobs):
        old = compute((code, stock.iloc[:-1], False))[0]
        if not old.equals(ref[i].iloc[:-1]):
            raise ValueError("prefix mismatch " + code)
    last = phase_receipt("one_day_shorter_full_recompute", before, resource_sample())
    host = host_resources()
    # Fail closed for parallelism without Windows measurements. Bound queues and forecasts.
    budget = min(int((host["physical_available_bytes"] or 0) * 0.5), 8 * 1024**3)
    allowed = [n for n, v in stats.items() if v["max_worker_peak"] and n * (v["max_worker_peak"] + v["stock_ram_avg"] * 3) + 1024**3 < budget]
    if budget and not allowed:
        raise MemoryError("insufficient free memory")
    n = min(allowed or [1], key=lambda k: stats[k]["elapsed"]["wall_seconds"])
    print("bounded workers", n, flush=True)
    return dict(
        workers=n,
        in_flight=n,
        host=host,
        ram_planning_budget=budget,
        worker_measurements=stats,
        stock_codes=[j[0] for j in jobs],
        exact_worker_and_prefix_parity=True,
        pickle_bytes=serialized,
        pickle=serialization,
        parquet=parquet,
        bytes_probe=size,
        previous_day=last,
        notes="Peak RSS lifetime per process. I/O is Windows transfer count. "
        "Pool warm-up wall separate; native spawn CPU not isolated. "
        "One extra day uses full rebuild, no incremental maintenance. Memory is planned, not OS-enforced.",
    ), ref


def execute(args: argparse.Namespace, run: scratch_runs.ScratchRun, identity: dict[str, Any], inputs: dict[str, Any]) -> None:
    path = run.path
    all_codes = pr17_codes()
    if len(all_codes) != 1942 or len(CAL) != 4110:
        raise ValueError("wrong PR17 inputs")
    sample = sorted(representative_codes(all_codes))
    start = resource_sample()
    _, native, quote = src.read_official_quotes(codes=["2330"], generation=args.generation, as_of=CUTOFF)
    if not pd.DatetimeIndex(native[native >= CAL[0]]).equals(CAL):
        raise ValueError("calendar mismatch")
    jobs, record = load(sample, args.generation)
    read = phase_receipt("probe_read", start, resource_sample())
    print("loaded", len(jobs), len(CAL), args.generation, flush=True)
    bench, ref = measure(jobs, path)
    n = bench["workers"]
    bench["probe_read"] = read
    ratio = len(all_codes) / len(sample)
    bench["forecast_seconds"] = (read["wall_seconds"] + bench["worker_measurements"][n]["elapsed"]["wall_seconds"] + bench["parquet"]["wall_seconds"]) * ratio
    bench["forecast_bytes"] = int(bench["bytes_probe"] * ratio)
    if shutil.disk_usage(path).free < 2 * bench["forecast_bytes"] + 2**30:
        raise OSError("insufficient free space")
    dump(path / "measure.json", bench)
    print("projected seconds/MiB", round(bench["forecast_seconds"]), round(bench["forecast_bytes"] / 1024**2), flush=True)
    start = resource_sample()
    with ProcessPoolExecutor(max_workers=n) if n > 1 else NoPool() as pool:
        controls = np.zeros((6, 4), dtype=np.int64)
        for i, (d, _, cm) in enumerate(ordered([(c, g, True) for c, g, _ in jobs], pool, n)):
            names = ["w_all", "m_all", "w_coda", "m_coda"]
            real = totals(d)[[FLAGS.index(k) for k in names], 3]
            assert cm is not None
            if not d.equals(ref[i]) or not np.array_equal(real, cm[0]):
                raise ValueError(f"null mismatch {i} {real} {cm[0]}")
            controls += cm
        control_time = phase_receipt("controls", start, resource_sample())
        print("controls", controls.tolist(), flush=True)
        codes = all_codes if args.mode == "build" else sample
        reference = dict(zip(sample, ref))
        by_stock = []
        before = resource_sample()
        writer = None
        batch_records = []
        phases = []
        try:
            for group in batched(codes, 40):
                t = resource_sample()
                batch, r = load(list(group), args.generation)
                batch_records.append(r)
                phases.append(phase_receipt("batch_read", t, resource_sample()))
                for (code, _, _), (df, ticks, _) in zip(batch, ordered(batch, pool, n), strict=True):
                    if code in reference and not df.equals(reference[code]):
                        raise ValueError("batch parity " + code)
                    if df.Code.iat[0] != code:
                        raise ValueError("misordered " + code)
                    phases.extend(ticks)
                    t = resource_sample()
                    by_stock.append(totals(df))
                    table = pa.Table.from_pandas(df, preserve_index=False)
                    if writer is None:
                        writer = pq.ParquetWriter(path / "daily.parquet", table.schema, compression="zstd")
                    writer.write_table(table)
                    phases.append(phase_receipt("reduce_write", t, resource_sample()))
                print("completed", len(by_stock), "/", len(codes), flush=True)
        finally:
            if writer:
                writer.close()
        elapsed = phase_receipt("stream", before, resource_sample())
    counts = np.array(by_stock)
    tallies = counts.sum(axis=0)
    result = {}
    for i, key in enumerate(FLAGS):
        raw, valid, unknown, cool = map(int, tallies[i])
        stocks = int((counts[:, i, 3] > 0).sum())
        result[key] = dict(raw=raw, qualified=valid, unknown_eligible=unknown, cooled=cool, stocks=stocks, coverage=cool >= 100 and stocks >= 30)
    start = resource_sample()
    with pq.ParquetFile(path / "daily.parquet") as f:
        if f.num_row_groups != len(codes) or f.metadata.num_rows != len(codes) * len(CAL):
            raise ValueError("parquet census")
        for c, df in reference.items():
            if not df.equals(f.read_row_group(codes.index(c)).to_pandas()):
                raise ValueError("parquet data " + c)
    report = dict(
        mode=args.mode,
        generation=args.generation,
        as_of=CUTOFF,
        definition=DEFINITION,
        codes=codes,
        rows=len(codes) * len(CAL),
        workers=n,
        size=(path / "daily.parquet").stat().st_size,
        counts=result,
        null_order=["w_all", "m_all", "w_coda", "m_coda"],
        null_real_then_flips=controls.tolist(),
        timing=dict(controls=control_time, stream=elapsed, phases=summary(phases), verification=phase_receipt("readback", start, resource_sample())),
    )
    dump(path / "report.json", report)
    names = ["measure.json", "daily.parquet", "report.json"]
    receipt = path / "run-receipt.json"
    write_run_receipt(
        receipt,
        run_id=args.run,
        definition=DEFINITION,
        parameters=dict(
            mode=args.mode,
            code_scope="Git identity for project dependencies only. Local ignored scripts described by input stats; not a frozen study.",
            as_of=CUTOFF,
            eligibility="PR17",
            cooldown=20,
            batch=40,
            depth=1.0,
            gap=0.2,
            seed=20261218,
            workers=n,
        ),
        inputs=inputs,
        expected_code=identity,
        shared_data=[quote, record, *batch_records],
        results={k: path / k for k in names},
    )
    if changed_results(receipt):
        raise ValueError("receipt mismatch")
    run.mark("complete")
    print("ready", path, flush=True)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["measure", "build"])
    p.add_argument("--run", required=True)
    p.add_argument("--generation", default=GEN)
    args = p.parse_args()
    assert_producer_idle()
    identity = code_identity()
    files = [PR17_UNIVERSE, PR17_PINS] + [
        evidence_input(k)
        for k in (
            "wave3_plan.md",
            "wave3_context_plan.md",
            "wave3_math.py",
            "wave3_stock.py",
            "wave3_history.py",
            "price_area_v1.py",
            "lei_turns_v2.py",
            "coda_sizes.py",
            "coda_levels.py",
        )
    ]
    inputs = fingerprint_inputs([InputSpec(p.name, p, live_producer=False) for p in files])
    with scratch_runs.create_run(TASK, args.run, purpose="WP0 price shapes, no labels. Local method check only", owner="astra-wave3") as run:
        print("building", run.path, flush=True)
        try:
            execute(args, run, identity, inputs)
        except Exception:
            run.mark("abandoned", reason="Failed before delivery; see local diagnostic log")
            raise


if __name__ == "__main__":
    main()
