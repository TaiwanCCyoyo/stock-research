"""Generate daily diagnostics for all stocks. No calibration outcomes in these tables."""

import argparse
import json
import shutil
from collections import deque
from concurrent.futures import Future, ProcessPoolExecutor

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from wave6_calibrate import write
from wave6_clock import HERE, ClockResult, compute, unpack
from wave6_input import Job
from wave6_scales import Floats
from wave_paths import evidence_input
from wave_reader import CUTOFF, TASK, Archive

from research_core import scratch_runs
from research_core.live_producer import assert_producer_idle
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import InputSpec, changed_results, code_identity, fingerprint_inputs, write_run_receipt

RUN = "astra-wave6-daily-20261218-a"
DEFINITION = "astra-scale-daily.6"
KINDS = ("adaptive", "smooth9", "raw2")
FIELDS = ("Code", "method", "extreme", "confirmed_at", "side", "half_width", "distance")


def ordered(a: Archive):
    with ProcessPoolExecutor(max_workers=2) as pool:
        queue: deque[tuple[Job, Future[ClockResult]]] = deque()
        for code in a.codes:
            job = unpack(a, code)
            queue.append((job, pool.submit(compute, job)))
            if len(queue) >= 2:
                inp, fut = queue.popleft()
                yield inp, fut.result()
        while queue:
            inp, fut = queue.popleft()
            yield inp, fut.result()


def daily_frame(job: Job, values: Floats, days: pd.DatetimeIndex):
    code, quality, eligible, atr = job[:4]
    low, mid, high, w, met, span, flag, lock = values
    return pd.DataFrame(
        dict(
            Code=code,
            Date=days,
            quality=quality,
            eligible=eligible,
            atr=atr,
            q4=low,
            q16=mid,
            q64=high,
            small=np.minimum(low, mid) * atr,
            main=mid * atr,
            large=np.maximum(mid, high) * atr,
            half_width=np.where(w > 0, w, -1).astype("int8"),
            halved=np.nan_to_num(met, nan=-1).astype("int8"),
            typical_days=span,
            raw_turn=np.nan_to_num(flag, nan=-2).astype("int8"),
            lock=lock,
        )
    )


def event_frame(code: str, values: Floats, days: pd.DatetimeIndex):
    k, at, known, side, w, dist = values.T
    frame = pd.DataFrame(
        dict(
            Code=pd.Series([code] * len(k), dtype="string"),
            method=pd.Series(np.array(KINDS)[k.astype(int)], dtype="string"),
            extreme=days[at.astype(int)],
            confirmed_at=days[known.astype(int)],
            side=side.astype("int8"),
            half_width=w.astype("int8"),
            distance=dist,
        )
    )
    if not ((frame.extreme < frame.confirmed_at) & (frame.distance > 0)).all():
        raise ValueError("turn order")
    return frame


def generate(a: Archive, r: scratch_runs.ScratchRun):
    out = r.path
    identity = code_identity()
    files = [a.folder / "daily.parquet", a.folder / "run-receipt.json"] + [
        evidence_input(k)
        for k in (
            "wave6_clock.json",
            "wave6_plan.md",
            "wave6_time_plan.md",
            "wave6_input.md",
            "wave6_daily.py",
            "wave6_clock.py",
            "wave6_input.py",
            "wave6_time.py",
            "wave6_scales.py",
        )
    ]
    fp = fingerprint_inputs([InputSpec(p.name, p, live_producer=False) for p in files])
    profile = json.loads((HERE / "wave6_clock.json").read_bytes())
    if not profile["measure"]["parity"]:
        raise ValueError("missing measurement")
    stats = host_resources()
    if (stats["physical_available_bytes"] or 0) < 4 * 1024**3 or shutil.disk_usage(out).free < 2 * 1024**3:
        raise MemoryError("insufficient headroom")
    start = resource_sample()
    writer = ev_writer = None
    selected = set(profile["sample"]) | {"4506", "6152", "1618", "5484", "4971", "6719"}
    ref = {}
    samples = []
    totals = np.zeros(3, int)
    flags = np.zeros(5, int)
    fallback = 0
    with_interval = 0
    dates = a.calendar
    try:
        for j, (job, (code, values, events)) in enumerate(ordered(a)):
            if code != a.codes[j]:
                raise ValueError("stock order")
            daily = daily_frame(job, values, dates)
            ev = event_frame(code, events, dates)
            if code in selected:
                ref[code] = (daily, ev)
            tab = pa.Table.from_pandas(daily, preserve_index=False)
            tab2 = pa.Table.from_pandas(ev, preserve_index=False)
            if writer is None:
                writer = pq.ParquetWriter(out / "daily.parquet", tab.schema, compression="zstd")
                ev_writer = pq.ParquetWriter(out / "turns.parquet", tab2.schema, compression="zstd")
            writer.write_table(tab)
            assert ev_writer is not None
            ev_writer.write_table(tab2)
            mask = daily.eligible & (daily.half_width > 0) & daily.q64.notna() & (daily.q4 > 0)
            widths = values[3, mask.to_numpy()]
            flags += np.array([np.sum(widths == i) for i in (1, 2, 4, 8, 16)])
            fallback += int((daily.halved[mask] == 0).sum())
            with_interval += int(daily.typical_days[mask].notna().sum())
            usable = mask.to_numpy()[events[:, 2].astype(int)]
            totals += np.bincount(events[usable, 0].astype(int), minlength=3)
            x = daily.q16[mask]
            if len(x):
                samples.append((code, len(x), np.quantile(x, [0.1, 0.5, 0.9]), len(set(widths))))
            if (j + 1) % 500 == 0:
                print(j + 1, flush=True)
    finally:
        if writer:
            writer.close()
        if ev_writer:
            ev_writer.close()
    end = resource_sample()
    with pq.ParquetFile(out / "daily.parquet") as f, pq.ParquetFile(out / "turns.parquet") as g:
        if f.metadata.num_rows != len(dates) * len(a.codes) or f.num_row_groups != len(a.codes):
            raise ValueError("census")
        for code, (d, e) in ref.items():
            if not f.read_row_group(a.groups[code]).to_pandas().equals(d):
                raise ValueError("daily readback")
            other = (
                g.read_row_group(a.groups[code]).to_pandas()
                if g.num_row_groups == len(a.codes)
                else pd.read_parquet(out / "turns.parquet", filters=[("Code", "=", code)])
            )
            if not other.equals(e):
                raise ValueError("events readback " + code)
        nturn = g.metadata.num_rows
    detail = dict(
        definition=DEFINITION,
        as_of=CUTOFF,
        generation=a.report["generation"],
        parent=a.folder.name,
        stock_count=len(a.codes),
        daily_rows=len(dates) * len(a.codes),
        turn_rows=nturn,
        eligible_counts=dict(zip(KINDS, map(int, totals))),
        width_counts=dict(zip((3, 5, 9, 17, 33), map(int, flags))),
        width_fallback=fallback,
        known_typical_days=with_interval,
        stock_sample=len(samples),
        multiple_widths=sum(int(k > 1) for c, n, v, k in samples),
        cross_section_q16=np.quantile([v[1] for c, n, v, k in samples], [0.1, 0.5, 0.9]).tolist(),
        probes=sorted(ref),
        timing=[phase_receipt("generate", start, end), phase_receipt("readback", end, resource_sample())],
        host=stats,
        limits=dict(workers=2, queued=2, ram_planning=4 * 1024**3),
        bench=profile["measure"],
    )
    print({k: v for k, v in detail.items() if k not in ("bench", "host", "timing", "probes")}, flush=True)
    write(out / "report.json", detail)
    receipt = out / "run-receipt.json"
    write_run_receipt(
        receipt,
        run_id=out.name,
        definition=DEFINITION,
        inputs=fp,
        expected_code=identity,
        parameters=dict(parent=a.folder.name, generation=a.report["generation"], as_of=CUTOFF, workers=2, scope="Local v6. Dependency commit only."),
        results={k: out / k for k in ("report.json", "daily.parquet", "turns.parquet")},
    )
    if changed_results(receipt):
        raise ValueError("receipt")
    r.mark("complete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    assert_producer_idle()
    with Archive(motion=False) as a:
        with scratch_runs.create_run(
            TASK, args.run, owner="astra-wave6", purpose="Local diagnostic widths and delayed turns. No outcomes.", depends_on=[str(a.folder)]
        ) as r:
            try:
                generate(a, r)
            except Exception:
                r.mark("abandoned", reason="failed verification")
                raise
