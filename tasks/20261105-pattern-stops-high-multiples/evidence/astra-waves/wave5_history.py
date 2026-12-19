"""Full-market conditional motion at already known crossing dates. No price after the crossing enters a leg."""

import argparse
import pickle
from concurrent.futures import ProcessPoolExecutor
from itertools import batched
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from wave3_history import CAL, dump, load
from wave5_motion import motion, passed
from wave_paths import evidence_input
from wave_reader import CUTOFF, TASK, Archive

from research_core import scratch_runs
from research_core.live_producer import assert_producer_idle
from research_core.pattern_stops_events_v1 import cooled_days
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import InputSpec, changed_results, code_identity, fingerprint_inputs, write_run_receipt
from research_core.strength_flags_run_v1 import representative_codes

KEYS = ["all", "J", "other", "mid_J", "up_J", "down_J", "flat_J", "inner_J", "three_J", "outer_inner_J", "coda_J", "older_legs"]
HEAD = ["Code", "Date", "eligible"]
BASE = ["all", "mid", "up", "down", "flat", "inner", "three", "outer_inner", "coda"]
COLS = HEAD + [s + "_" + k for s in ("w", "m") for k in BASE + ["left", "neck", "right", "line", "left_price", "right_price"]]


Job = tuple[str, NDArray[np.float64], pd.DataFrame]
EventRow = tuple[str, pd.Timestamp, str, *tuple[float, ...], bool, bool]
Score = tuple[list[EventRow], list[tuple[int, int, int]], dict[str, Any]]


def jobs(archive: Archive, codes: list[str]) -> tuple[list[Job], dict[str, Any]]:
    generation = archive.report["generation"]
    frames, record = load(codes, generation)
    batch: list[Job] = []
    for code, p, _ in frames:
        prev = archive.reader.read_row_group(archive.groups[code], columns=COLS).to_pandas()
        if not prev.Code.eq(code).all() or not pd.DatetimeIndex(prev.Date).equals(CAL):
            raise ValueError("mismatched dates")
        batch.append((code, p.Close.to_numpy(dtype=float), prev))
    return batch, record


def score(job: Job) -> Score:
    start = resource_sample()
    code, c, d = job
    eligible = d.eligible.to_numpy(bool)
    out: list[EventRow] = []
    counts = []
    for s in ("w", "m"):
        key = s + "_"
        original = {k: d[key + k].to_numpy() == 1 for k in BASE}
        hits = np.flatnonzero(original["all"])
        points = [CAL.get_indexer(d[key + column].iloc[hits]) for column in ("left", "neck", "right")]
        keep = np.zeros(len(c), bool)
        older = keep.copy()
        for h, t in enumerate(hits):
            i, j, k = (int(v[h]) for v in points)
            if not (0 <= i < j < k < t):
                raise ValueError("noncausal event")
            if not (c[i] == d[key + "left_price"].iat[t] and c[j] == d[key + "line"].iat[t] and c[k] == d[key + "right_price"].iat[t]):
                raise ValueError("price drift")
            v = motion(c, [i, j, k, t])
            keep[t] = passed(v)
            older[t] = passed(v[:2])
            out.append((code, cast(pd.Timestamp, CAL[t]), s, *v, bool(keep[t]), bool(eligible[t])))
        labels = [original["all"], keep, original["all"] & ~keep, *[original[k] & keep for k in BASE[1:]], older]
        if len(labels) != len(KEYS):
            raise ValueError("columns")
        counts.extend([(int(x.sum()), int((x & eligible).sum()), int(cooled_days(x, eligible).sum())) for x in labels])
    return out, counts, phase_receipt("motion", start, resource_sample())


def pool_calc(items: list[Job], n: int) -> list[Score]:
    if n == 1:
        return [score(j) for j in items]
    with ProcessPoolExecutor(max_workers=n) as p:
        return [val for group in batched(items, n) for val in p.map(score, group)]


def execute(a: Archive, r: scratch_runs.ScratchRun, identity: dict[str, Any], fp: dict[str, Any]) -> None:
    codes = a.codes
    before = resource_sample()
    probe, rec = jobs(a, sorted(representative_codes(codes)))
    timing: dict[str, Any] = {"read20": phase_receipt("read", before, resource_sample())}
    ref = None
    for n in (1, 2, 4):
        start = resource_sample()
        results = pool_calc(probe, n)
        report = phase_receipt("workers_with_startup", start, resource_sample())
        seq = [z[:2] for z in results]
        if ref is None:
            ref = seq
        elif seq != ref:
            raise ValueError("worker differences")
        report["sum_stock_cpu"] = sum(z[2]["cpu_seconds"] for z in results)
        report["peak_rss"] = max((z[2]["native"] or {}).get("peak_working_set_process_lifetime_bytes", 0) for z in results) or None
        timing[str(n)] = report
    prev = resource_sample()
    timing["proxy_bytes"] = len(pickle.dumps((probe, ref), protocol=5))
    timing["packing"] = phase_receipt("pickle", prev, resource_sample())
    timing["host"] = host_resources()
    timing["forecast_seconds_serial"] = (timing["1"]["wall_seconds"] + timing["read20"]["wall_seconds"]) * len(codes) / 20
    timing["compute_policy"] = (
        "One compute call at a time, 40 symbols per source read. Output is small. "
        "Spawn cost included in worker timing. Parent I/O in native. Startup CPU unavailable."
    )
    print("worker seconds", [(k, round(timing[k]["wall_seconds"], 3)) for k in ("1", "2", "4")], flush=True)
    data = []
    matrix = []
    records = [rec]
    start = resource_sample()
    for group in batched(codes, 40):
        batch, record = jobs(a, list(group))
        records.append(record)
        for job in batch:
            out, counts, t = score(job)
            data.extend(out)
            matrix.append(counts)
        if len(matrix) % 400 == 0:
            print(len(matrix), flush=True)
    table = pd.DataFrame(data, columns=pd.Index(["Code", "Date", "side", "J1", "J2", "J3", "persistent", "eligible"]))
    stem = r.path
    table.to_parquet(stem / "events.parquet", compression="zstd", index=False)
    timing["compute_and_store"] = phase_receipt("table", start, resource_sample())
    if not table.equals(pd.read_parquet(stem / "events.parquet")):
        raise ValueError("parquet drift")
    keys = [s + "_" + k for s in ("w", "m") for k in KEYS]
    result = {}
    values = np.array(matrix)
    for i, k in enumerate(keys):
        raw, eligible, cool = map(int, values[:, i].sum(axis=0))
        stocks = int((values[:, i, 2] > 0).sum())
        result[k] = dict(raw=raw, qualified=eligible, cooled=cool, stocks=stocks, coverage=cool >= 100 and stocks >= 30)
        if k.endswith("_all") and any(result[k][f] != a.report["counts"][k][f] for f in result[k]):
            raise ValueError("parent mismatch")
    dump(
        stem / "report.json",
        dict(parent=a.folder.name, generation=a.report["generation"], as_of=CUTOFF, stock_count=len(codes), rows=len(table), timing=timing, counts=result),
    )
    receipt = stem / "run-receipt.json"
    write_run_receipt(
        receipt,
        run_id=stem.name,
        definition="astra-motion-local-20261218",
        parameters=dict(
            parent=a.folder.name,
            formula="minimum deleted-step J > 1 (+1e-9)",
            cutoff=CUTOFF,
            scope="ignored local WP0 scripts, Git commit represents only dependencies",
        ),
        expected_code=identity,
        inputs=fp,
        shared_data=records,
        results={k: stem / k for k in ("events.parquet", "report.json")},
    )
    if changed_results(receipt):
        raise ValueError("invalid receipt")
    r.mark("complete")
    print("verified", len(table), stem, flush=True)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--run", required=True)
    p.add_argument("--parent", type=Path)
    args = p.parse_args()
    assert_producer_idle()
    identity = code_identity()
    with Archive(args.parent, motion=False) as a:
        files = [a.folder / "daily.parquet", a.folder / "run-receipt.json"] + [
            evidence_input(f) for f in ("wave_reader.py", "wave3_history.py", "wave5_plan.md", "wave5_market_plan.md", "wave5_motion.py", "wave5_history.py")
        ]
        fp = fingerprint_inputs([InputSpec(f.name, f, live_producer=False) for f in files])
        with scratch_runs.create_run(
            TASK, args.run, purpose="WP0 conditional continuous motion, before outcome alignment", owner="astra-wave5", depends_on=[str(a.folder)]
        ) as r:
            try:
                execute(a, r, identity, fp)
            except Exception:
                r.mark("abandoned", reason="failed before handoff")
                raise


if __name__ == "__main__":
    main()
