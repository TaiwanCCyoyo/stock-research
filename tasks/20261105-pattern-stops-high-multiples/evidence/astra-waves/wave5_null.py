"""Conditional random sign diagnostic. See wave5_null_plan.md. No future outcomes."""

import json
from concurrent.futures import ProcessPoolExecutor
from itertools import batched
from typing import Any

import numpy as np
from numpy.typing import NDArray
from wave3_history import HERE, load
from wave3_math import atr, crossings
from wave3_stock import OHLC, reflect, valid_runs
from wave5_motion import motion, passed
from wave_reader import Archive

from research_core.live_producer import assert_producer_idle
from research_core.pattern_stops_events_v1 import cooled_days
from research_core.research_measurement_v1 import phase_receipt, resource_sample

Job = tuple[str, NDArray[np.float64], NDArray[np.bool_], NDArray[np.bool_], int]


def calc(job: Job) -> NDArray[np.int64]:
    code, b, valid, eligible, n = job
    rng = np.random.default_rng(20261218 + int(code))
    by_rep = []
    for i in range(n + 1):
        hits = np.zeros((4, len(valid)), bool)
        for x, y in valid_runs(valid):
            if y - x < 14:
                continue
            p = b[:, x:y] if i == 0 else reflect(b[:, x:y], rng)
            a = atr(p)
            for j, s in enumerate([1, -1]):
                for e in crossings(p[3], a, s):
                    if a[e.t] > 0:
                        hits[j, x + e.t] = True
                        hits[j + 2, x + e.t] = passed(motion(p[3], [e.left, e.neck, e.right, e.t]))
        by_rep.append([int(cooled_days(bits, eligible).sum()) for bits in hits])
    return np.array(by_rep)


def work(jobs: list[Job], n: int) -> NDArray[np.int64]:
    if n == 1:
        return np.array(list(map(calc, jobs)))
    with ProcessPoolExecutor(max_workers=n) as pool:
        return np.array([r for batch in batched(jobs, n) for r in pool.map(calc, batch)])


if __name__ == "__main__":
    assert_producer_idle()
    with Archive() as a:
        codes = json.loads((a.folder / "measure.json").read_bytes())["stock_codes"]
        src, rec = load(codes, a.report["generation"])
        jobs: list[Job] = []
        for c, p, _ in src:
            d = a.stock(c)
            jobs.append((c, p[OHLC].to_numpy(float).T, d.quality.to_numpy(bool), d.eligible.to_numpy(bool), 5))
        timing: dict[int | str, dict[str, Any]] = {}
        reference = None
        for n in (1, 2, 4):
            t = resource_sample()
            x = work(jobs, n)
            timing[n] = phase_receipt("trial", t, resource_sample())
            if n == 1:
                reference = x
            else:
                assert reference is not None
                np.testing.assert_array_equal(x, reference)
        assert reference is not None
        np.testing.assert_array_equal(reference.sum(0)[:, :2], np.array(a.report["null_real_then_flips"])[:, :2])
        print("matched", flush=True)
        t = resource_sample()
        x = work([(*job[:4], 99) for job in jobs], 4)
        timing["full"] = phase_receipt("99 replications", t, resource_sample())
        np.testing.assert_array_equal(x[:, :6], reference)
        rows = x.sum(axis=0)
        vals = {}
        for key, v in [("w", rows[:, 2]), ("m", rows[:, 3]), ("both", rows[:, 2:].sum(1)), ("fraction", rows[:, 2:].sum(1) / rows[:, :2].sum(1))]:
            vals[key] = dict(real=float(v[0]), percentiles=np.quantile(v[1:], [0.05, 0.5, 0.95]).tolist(), ge=int(np.sum(v[1:] >= v[0])))
        print(vals)
        (HERE / "wave5_null.json").write_text(
            json.dumps(dict(summary=vals, rows=rows.tolist(), timing=timing, codes=codes, generation=rec["generation"], cutoff=rec["as_of"]), indent=1)
        )
