"""Directional persistence on paired paths. Equal endpoints, different motion."""

import json
from collections.abc import Iterator, Sequence
from pathlib import Path

import numpy as np
import wave3_math as wm
from coda_sizes import run
from numpy.typing import NDArray


def progression(c: wm.Prices, nodes: Sequence[int] | NDArray[np.int64]) -> float:
    q = []
    for i, j in zip(nodes, nodes[1:]):
        steps = np.diff(c[i : j + 1])
        power = steps @ steps
        q.append(float((c[j] - c[i]) ** 2 / power) if power else 0.0)
    return min(q)


def bars(c: wm.Prices) -> wm.Prices:
    o = np.r_[c[0], c[:-1]]
    return np.vstack((o, np.maximum(o, c) + 0.35, np.minimum(o, c) - 0.35, c))


def pairs() -> Iterator[tuple[int, NDArray[np.int64], wm.Prices, wm.Prices, int, int]]:
    gen = np.random.default_rng(20261219)
    for sign in (1, -1):
        for n in (4, 8, 12):
            for noise in (0.15, 0.55):
                for j in range(50):
                    height = gen.uniform(5, 8)
                    y = np.array([1.7, 0, 1, gen.uniform(-0.1, 0.1), 1.17]) * height
                    u = np.arange(4 * n + 1)
                    knots = np.arange(5) * n
                    path = np.interp(u, knots, y)
                    prior = gen.normal(0, 0.35, 144).cumsum()
                    prior -= prior[-1] - y[0]
                    change = gen.normal(0, noise, len(path))
                    change[knots] = 0
                    k = int(gen.integers(1, 4))
                    jump = gen.integers(1, n + 1) if k < 3 else n
                    abrupt = path.copy()
                    abrupt[k * n : (k + 1) * n] = np.where(np.arange(n) < jump, y[k], y[k + 1])
                    normal, sharp = [bars(150 + sign * np.r_[prior, p + change]) for p in [path, abrupt]]
                    assert np.array_equal(normal[3, 144 + knots], sharp[3, 144 + knots])
                    yield sign, 144 + knots[1:], normal, sharp, k, n


def judge(b: wm.Prices, s: int, nodes: NDArray[np.int64]) -> tuple[int, int, int, int]:
    c = b[3]
    events = [e for e in wm.crossings(c, wm.atr(b), s) if e.t >= len(c) - 4]
    old = run(b, ks=(2,))[1]
    mid = any(e["kind"] == ("W底" if s == 1 else "M頭") and e["t"] >= len(c) - 4 for e in old)
    speed = max([progression(c, [e.left, e.neck, e.right, e.t]) for e in events], default=0.0)
    return (int(bool(events)), int(mid), int(speed > 1 + 1e-9), int(progression(c, nodes) > 1 + 1e-9))


def twin() -> dict[str, list[int]]:
    gen = np.random.default_rng(20261219)
    tallies = {k: [0, 0, 0] for k in ("right", "flat", "wrong", "unknown")}
    for s, _, b, _, _, _ in pairs():
        common = b[3, -60:]
        slope = gen.uniform(0.1, 0.32)
        drift = np.arange(-180, 0) * slope
        err = gen.normal(0, 0.25, len(drift))
        twins = []
        for trend in (1, -1):
            c = np.r_[common[0] + trend * drift + err, common]
            q = bars(c)
            q[:, 180:] = b[:, -60:]
            fields = wm.turn_context(q, wm.atr(q))
            assert np.isnan(fields["pos250"][-1])
            twins.append(fields["pos60"][-1])
            value = fields["large"][-1] * trend
            label = "unknown" if not np.isfinite(value) else "right" if value > 1 else "wrong" if value < -1 else "flat"
            tallies[label][0] += 1
            tallies[label][1 if s == 1 else 2] += 1
        assert twins[0] == twins[1]
    return tallies


if __name__ == "__main__":
    results = []
    picked = None
    for s, nodes, a, b, k, n in pairs():
        ra = judge(a, s, nodes)
        rb = judge(b, s, nodes)
        results.append([ra, rb])
        if picked is None and ra[2] and not rb[2] and rb[0] and k == 3 and n == 8:
            picked = dict(
                smooth=a[3, 144:].tolist(),
                jump=b[3, 144:].tolist(),
                nodes=(nodes - 144).tolist(),
                smooth_N=progression(a[3], nodes),
                jump_N=progression(b[3], nodes),
            )
    scores = np.array(results)
    summary = {
        name: dict(
            slow=int(hits[:, 0].sum()),
            fast=int(hits[:, 1].sum()),
            only_slow=int((hits[:, 0] > hits[:, 1]).sum()),
            only_fast=int((hits[:, 0] < hits[:, 1]).sum()),
        )
        for name, hits in zip(("raw", "mid", "gate", "oracle"), scores.transpose(2, 0, 1))
    }
    out = dict(pairs=len(results), methods=summary, twins=twin(), example=picked)
    print(str(out)[:530])
    Path(__file__).resolve().with_name("wave4_speed.json").write_text(json.dumps(out, indent=2))
