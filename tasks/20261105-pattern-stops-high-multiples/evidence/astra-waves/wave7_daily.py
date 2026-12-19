"""Single-process WP0 phase diagnostics on the verified archive."""

import argparse
import json
import shutil
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from wave6_calibrate import HERE, write
from wave6_input import prefix_subset, unpack
from wave7b import FIELDS, compute
from wave_paths import evidence_input
from wave_reader import CUTOFF, TASK, Archive

from research_core import scratch_runs
from research_core.live_producer import assert_producer_idle
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import InputSpec, changed_results, code_identity, fingerprint_inputs, write_run_receipt

RUN = "astra-wave7-stage-20261218-a"
DEFINITION = "astra-stage.7ab"
CASES = {"4506": "2011-08-29", "6152": "2023-02-16", "1618": "2023-06-01", "5484": "2021-05-20", "4971": "2023-06-09", "6719": "2023-03-01"}


def frame(job: tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray], dates: pd.DatetimeIndex):
    code, values = compute(job)
    data: dict[str, object] = dict(Code=code, Date=dates, quality=job[1], eligible=job[2], atr=job[3])
    for k, v in zip(FIELDS, values, strict=True):
        data[k] = pd.array(v, dtype="Int8" if k != "age" else "Int16") if k in (*FIELDS[:7], "instant") else v
    return pd.DataFrame(data)


def counts(d: pd.DataFrame):
    valid = (d.eligible & d.trend.notna()).to_numpy(bool)
    tr = d.trend.to_numpy(float, na_value=np.nan)
    route = d.route.to_numpy(float, na_value=np.nan)
    stage = d.stage.to_numpy(float, na_value=np.nan)
    before = valid[:-1] & valid[1:]

    def changes(x: np.ndarray):
        return np.sum((x[:-1] != x[1:]) & before)

    return np.array(
        [
            d.eligible.sum(),
            valid.sum(),
            int(valid.any()),
            np.sum(before),
            changes(tr),
            changes(route),
            int(changes(tr) > 0),
            int(changes(route) > 0),
            int(len(np.unique(route[valid])) == 3),
            *(np.sum(valid & (tr == k)) for k in (-1, 0, 1)),
            *(np.sum(valid & (route == k)) for k in range(3)),
            *(np.sum(valid & (stage == k)) for k in range(-4, 5)),
            d.shock[valid].sum(),
        ],
        dtype=np.int64,
    )


KEYS = (
    "eligible",
    "known",
    "stocks",
    "pairs",
    "changes",
    "route_changes",
    "changing_stocks",
    "routing_stocks",
    "three_routes",
    "down",
    "flat",
    "up",
    "level",
    "linear",
    "quick",
    *(f"stage_{k}" for k in range(-4, 5)),
    "shock",
)


def generate(a: Archive, r: scratch_runs.ScratchRun):
    out = r.path
    identity = code_identity()
    files = [a.folder / "daily.parquet", a.folder / "run-receipt.json"] + [
        evidence_input(k)
        for k in ("wave7b_probe.json", "wave7_plan.md", "wave7b_plan.md", "wave6_input.md", "wave6_input.py", "wave7.py", "wave7b.py", "wave7_daily.py")
    ]
    inputs = fingerprint_inputs([InputSpec(p.name, p, live_producer=False) for p in files])
    profile = json.loads((HERE / "wave7b_probe.json").read_bytes())
    if not profile["measure"]["parity"]:
        raise ValueError("bench")
    stats = host_resources()
    if (stats["physical_available_bytes"] or 0) < 4 * 1024**3 or shutil.disk_usage(out).free < 2 * 1024**3:
        raise MemoryError("insufficient headroom")
    start = resource_sample()
    writer = None
    totals = np.zeros(len(KEYS), np.int64)
    ref = {}
    try:
        for j, code in enumerate(a.codes):
            job = unpack(a, code)
            d = frame(job, a.calendar)
            if code in profile["sample"] or code in CASES:
                ref[code] = d
            tab = pa.Table.from_pandas(d, preserve_index=False)
            if writer is None:
                writer = pq.ParquetWriter(out / "daily.parquet", tab.schema, compression="zstd")
            writer.write_table(tab)
            totals += counts(d)
            if (j + 1) % 500 == 0:
                print(j + 1, flush=True)
    finally:
        if writer:
            writer.close()
    stop = resource_sample()
    checks = 0
    with pq.ParquetFile(out / "daily.parquet") as f:
        if f.metadata.num_rows != len(a.calendar) * len(a.codes) or f.num_row_groups != len(a.codes):
            raise ValueError("census")
        for code, d in ref.items():
            if not f.read_row_group(a.groups[code]).to_pandas().equals(d):
                raise ValueError("readback")
            job = unpack(a, code)
            idx = np.flatnonzero(d.trend.notna().to_numpy())
            for n in sorted({
                *([int(i) + 1 for i in idx[::500]]),
                int(np.searchsorted(a.calendar.to_numpy(), np.datetime64(CASES.get(code, "2018-06-28")), side="right")),
            }):
                cut = frame(prefix_subset(job, n), a.calendar[:n])
                if not cut.equals(d.iloc[:n]):
                    raise ValueError("prefix " + code + " " + str(n))
                checks += 1
    report: dict[str, Any] = dict(
        definition=DEFINITION,
        as_of=CUTOFF,
        generation=a.report["generation"],
        parent=a.folder.name,
        stock_count=len(a.codes),
        daily_rows=len(a.calendar) * len(a.codes),
        counts=dict(zip(KEYS, map(int, totals))),
        prefixes=checks,
        timing=[phase_receipt("generate", start, stop), phase_receipt("verify", stop, resource_sample())],
        host=stats,
        limits=dict(workers=1, queued=1, ram_planning=4 * 1024**3),
        bench=profile["measure"],
    )
    print(report["counts"], checks, report["timing"][0]["wall_seconds"], flush=True)
    write(out / "report.json", report)
    receipt = out / "run-receipt.json"
    write_run_receipt(
        receipt,
        run_id=out.name,
        definition=DEFINITION,
        inputs=inputs,
        expected_code=identity,
        parameters=dict(parent=a.folder.name, generation=a.report["generation"], as_of=CUTOFF, workers=1, scope="Local WP0 v7. Dependency commit only."),
        results={k: out / k for k in ("report.json", "daily.parquet")},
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
            TASK, args.run, owner="astra-wave7", purpose="Local stage classification and filters. No market outcomes.", depends_on=[str(a.folder)]
        ) as r:
            try:
                generate(a, r)
            except Exception:
                r.mark("abandoned", reason="failed verification")
                raise
