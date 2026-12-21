"""Measure confirmed turn timestamps and daily response lengths in the archived, no-label sample."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from wave6_input import Job, restore, unpack
from wave6_probe import bench
from wave6_scales import Floats, Turn, measure, timestamps, turns
from wave6_time import SmoothTurn, learn, smooth
from wave_reader import Archive

from research_core.strength_flags_run_v1 import representative_codes

HERE = Path(__file__).resolve().parent


ClockResult = tuple[str, Floats, Floats]


def compute(job: Job) -> ClockResult:
    c, runs = restore(job)
    n = len(c)
    q = np.full((8, n), np.nan)
    events = []
    for lo, hi in runs:
        if hi - lo < 157:
            continue
        v = c[lo:hi]
        a = job[3][lo:hi]
        low, mid, high = [measure(v, a, h)[1] for h in (4, 16, 64)]
        sc = dict(atr=a, q16=mid, main=mid * a)
        curves, w, met = learn(v, sc)
        mask = np.isfinite(high) & (low > 0) & (mid > 0) & (high > 0) & (w > 0) & (sc["main"] > 0)
        # Ignore the first 20 reconstructed points. The earliest Q16 and time estimates
        # depend on data known much later. Require complete prices through each center.
        flag, anchor, lock, span = timestamps(v, sc)
        q[:, lo:hi] = np.array([low, mid, high, w, met, span, flag, lock])
        candidates: list[Sequence[Turn | SmoothTurn]] = [
            smooth(curves, w, sc["main"], mask),
            smooth(curves, np.full(len(v), 4), a * 2, mask),
            turns(v, a * 2, mask),
        ]
        for j, observed in enumerate(candidates):
            for e in observed:
                events.append((j, lo + e.peak, lo + e.decision, e.sign, getattr(e, "radius", 0), e.distance))
    return job[0], q, np.asarray(events, dtype=float).reshape((-1, 6))


def summarize(archive: Archive, code: str):
    job = unpack(archive, code)
    _, q, ev = compute(job)
    eligible = job[2] & (q[3] > 0) & np.isfinite(q[2]) & (q[0] > 0)
    valid = q[3, eligible]
    duration = q[5, eligible]

    def quant(arr: Floats):
        return np.nanquantile(arr, [0.1, 0.5, 0.9]).tolist() if np.isfinite(arr).any() else None

    stats: dict[str, Any] = dict(
        eligible=int(eligible.sum()), radius=quant(valid), wave_days=quant(duration), missed=int((q[4, eligible] == 0).sum()), q=quant(q[1, eligible])
    )
    for idx, key in enumerate(["time", "fixed9", "raw"]):
        keep = ev[(ev[:, 0] == idx) & eligible[ev[:, 2].astype(int)]]
        stats[key] = dict(n=len(keep), median_lag=float(np.median(keep[:, 2] - keep[:, 1])) if len(keep) else None)
    return stats, ev, eligible, q


def run():
    with Archive(motion=False) as a:
        sample = sorted(representative_codes(a.codes))
        metrics = bench([unpack(a, c) for c in sample], compute)
        by_stock = {}
        visits: list[list[float]] = [[], [], []]
        radii = []
        waves = []
        for c in sample:
            stats, ev, mask, q = summarize(a, c)
            by_stock[c] = stats
            radii.extend(q[3, mask].tolist())
            waves.extend(q[5, mask].tolist())
            for j in range(3):
                f = ev[(ev[:, 0] == j) & mask[ev[:, 2].astype(int)]]
                visits[j].extend((f[:, 2] - f[:, 1]).tolist())
        total = dict(
            n=len(radii),
            widths={str(2 * w + 1): int(radii.count(w)) for w in [1, 2, 4, 8, 16]},
            fallback=sum(v["missed"] for v in by_stock.values()),
            typical_intervals=np.nanquantile(waves, [0.1, 0.5, 0.9]).tolist(),
            events=[dict(count=len(r), median=float(np.median(r))) for r in visits],
        )
        print(total)
        print([(n, v["elapsed"]["wall_seconds"], v["startup"]) for n, v in metrics["workers"].items()])
        result = dict(sample=sample, total=total, stocks=by_stock, measure=metrics)
        (HERE / "wave6_clock.json").write_text(json.dumps(result, indent=1))


if __name__ == "__main__":
    run()
