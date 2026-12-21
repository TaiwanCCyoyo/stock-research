"""Fresh unequal timing with a separate final-breakout control."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import wave3_math as m
from coda_sizes import run
from wave3_questions import questions
from wave4_speed import bars, progression
from wave5_motion import motion, passed

NAMES = ["raw", "coda", "N", "J", "J12"]


def exam() -> Iterator[tuple[int, list[m.Prices]]]:
    gen = np.random.default_rng(20261220)
    for s in (1, -1):
        for _ in range(500):
            height = gen.uniform(4, 9)
            nodes = height * np.array([1.8, 0, 1, gen.uniform(-0.12, 0.12), 1.18])
            head = gen.normal(0, 0.35, 140).cumsum()
            head += nodes[0] - head[-1]
            curve = [head]
            delay = [head]
            sudden = [head]
            real = [head]
            leg = gen.integers(1, 3)
            sigma = gen.uniform(0.08, 0.58)
            for k in range(4):
                length = gen.integers(4, 21)
                w = gen.lognormal(0, 0.45, size=length)
                pct = np.cumsum(w) / w.sum()
                err = gen.normal(0, sigma, length)
                err[-1] = 0
                spike = np.zeros(length)
                spike[gen.integers(0, length) :] = 1
                late = np.zeros(length)
                late[-1] = 1
                actual = 0.45 * pct / pct[-2]
                actual[-1] = 1
                for seq, vec in zip((curve, delay, sudden, real), (pct, spike if k == leg else pct, late if k == 3 else pct, actual if k == 3 else pct)):
                    seq.append(nodes[k] + (nodes[k + 1] - nodes[k]) * vec + err)
            yield s, [bars(150 + s * np.concatenate(seq)) for seq in (curve, delay, sudden, real)]


def evaluate(b: m.Prices, s: int) -> list[bool]:
    c = b[3]
    hit = [e for e in m.crossings(c, m.atr(b), s) if e.t >= len(c) - 4]
    old = run(b, ks=(2,))[1]
    mid = any(e["kind"] == ("W底" if s == 1 else "M頭") and e["t"] >= len(c) - 4 for e in old)
    nodes = [[e.left, e.neck, e.right, e.t] for e in hit]
    vals = [motion(c, k) for k in nodes]
    return [bool(hit), mid, any(progression(c, k) > 1 + 1e-9 for k in nodes), any(passed(v) for v in vals), any(passed(v[:2]) for v in vals)]


if __name__ == "__main__":
    samples = []
    example: dict[str, Any] | None = None
    for i, (s, group) in enumerate(exam()):
        res = np.array([evaluate(b, s) for b in group])
        samples.append(res)
        if example is None and res[:, 0].all() and res[:, 1].all() and list(res[:, 3]) == [True, False, False, True]:
            example = dict(index=i, panels=[])
            for b in group:
                c = b[3]
                e = m.crossings(c, m.atr(b), s)[-1]
                nodes = [e.left, e.neck, e.right, e.t]
                example["panels"].append(dict(c=c[139:].tolist(), nodes=[j - 139 for j in nodes], J=motion(c, nodes)))
    counts = np.asarray(samples)
    y = counts == np.array([1, 0, 0, 1])[None, :, None]
    boot = np.random.default_rng(20261220)
    comp = y.mean(axis=1)
    delta = comp[:, 3:4] - comp
    bands = np.quantile([delta[boot.integers(0, len(counts), len(counts))].mean(axis=0) for _ in range(2000)], [0.025, 0.975], axis=0)
    r = {key: dict(hits=counts[:, :, j].sum(axis=0).tolist(), balanced=comp[:, j].mean(), diff_J=bands[:, j].tolist()) for j, key in enumerate(NAMES)}
    print(r, flush=True)
    Path(__file__).resolve().with_name("wave5_exam.json").write_text(json.dumps(dict(pairs=len(counts), results=r, example=example), indent=2))
    rows = [evaluate(b, s) + [kind == "double"] for b, s, kind, *_ in questions()]
    data = np.array(rows)
    print("old questions", data[data[:, -1], :-1].sum(0), data[~data[:, -1], :-1].sum(0))
    Path(__file__).resolve().with_name("wave5_tradeoff.json").write_text(
        json.dumps({k: [int(data[data[:, -1], i].sum()), int(data[~data[:, -1], i].sum())] for i, k in enumerate(NAMES)})
    )
