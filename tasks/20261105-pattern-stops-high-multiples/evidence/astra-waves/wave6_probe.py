"""Phase samples on the specified twenty stocks."""

import json
import os
import pickle
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from itertools import batched
from pathlib import Path
from typing import Any

import numpy as np
from wave6_input import Job, probe_compare, scale_rows, unpack
from wave_reader import Archive

from research_core.live_producer import assert_producer_idle
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.strength_flags_run_v1 import representative_codes

Worker = Callable[[Job], tuple[object, ...]]


def timed(pair: tuple[Worker, Job]):
    fn, job = pair
    z = resource_sample()
    x = fn(job)
    return x, phase_receipt("worker", z, resource_sample())


def ready():
    return os.getpid()


def bench(jobs: Sequence[Job], fn: Worker) -> dict[str, Any]:
    h = host_resources()
    rows = {}
    ref: list[tuple[object, ...]] = []
    args = [(fn, j) for j in jobs]
    for n in (1, 2, 4):
        start = resource_sample()
        if n == 1:
            hot = resource_sample()
            result = list(map(timed, args))
        else:
            with ProcessPoolExecutor(max_workers=n) as pool:
                [f.result() for f in [pool.submit(ready) for _ in range(n)]]
                hot = resource_sample()
                result = [r for group in batched(args, n) for r in pool.map(timed, group)]
        end = resource_sample()
        data = [r[0] for r in result]
        if n == 1:
            ref = data
        else:
            for expected, v in zip(ref, data, strict=True):
                for a, b in zip(expected, v, strict=True):
                    np.testing.assert_equal(a, b)
        native = [v["native"] for _, v in result if v["native"]]
        rows[n] = dict(
            startup=hot["wall"] - start["wall"],
            elapsed=phase_receipt("trial", hot, end),
            worker_cpu=sum(k["cpu_seconds"] for _, k in result),
            peak=max((k["peak_working_set_process_lifetime_bytes"] for k in native), default=None),
            worker_io={key: sum(k["io_delta"][key] for k in native) for key in native[0]["io_delta"]} if native else None,
        )
    t = resource_sample()
    size = len(pickle.dumps((args, ref), protocol=5))
    return dict(host=h, workers=rows, parity=True, pickle_bytes=size, serialization=phase_receipt("wire", t, resource_sample()))


def run():
    assert_producer_idle()
    with Archive(motion=False) as a:
        codes = sorted(representative_codes(a.codes))
        direct, rec = probe_compare(a, codes)
        t = resource_sample()
        jobs = [unpack(a, c) for c in codes]
        read = phase_receipt("archive", t, resource_sample())
        results = bench(jobs, scale_rows)
        results.update(codes=codes, asof=rec["as_of"], generation=rec["generation"], read=read, check=direct)
        print(direct, read["wall_seconds"])
        print([(n, d["elapsed"]["wall_seconds"], d["startup"], d["peak"]) for n, d in results["workers"].items()])
        Path(__file__).resolve().with_name("wave6_probe.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    run()
