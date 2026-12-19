"""Scoring only. Latent series are kept out of the production path."""

import json
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from wave3_math import ema
from wave6_blind_eval import evaluate, summary
from wave6_independent import cases as old
from wave6_scales import measure, turns
from wave6_time import RADII, learn, methods
from wave7 import lag, model
from wave7_blind import Case, cases


def compare(c: np.ndarray, a: np.ndarray):
    x = model(c, a)

    def rule(v: np.ndarray):
        delta = (v - lag(v, 10)) / a
        return np.where(abs(delta) >= 1.5, np.sign(delta), 0)

    d = dict(stage=x["trend"], raw10=rule(c), avg10=rule(x["sma9"]), instant=x["instant"])
    candidates = [x[k] for k in ("level", "linear", "quick")]

    def delayed(n: int):
        choices = lag(x["route"], n)
        return np.where(np.isfinite(choices), np.choose(np.nan_to_num(choices).astype(int), candidates), np.nan)

    curves, w, _ = learn(c, dict(atr=a, q16=measure(c, a, 16)[1]))
    own = np.select([w == r for r in RADII], list(curves), np.nan)
    lines = dict(
        switch=x["line"],
        level=x["level"],
        linear=x["linear"],
        quick=x["quick"],
        equal=np.mean(candidates, axis=0),
        raw=c,
        ema3=ema(c, 3),
        sma9=x["sma9"],
        v6=own,
        main=np.where(x["trend"] == 0, x["level"], x["linear"]),
        lag1=delayed(1),
        lag16=delayed(16),
    )
    return d, lines


def scores(y: np.ndarray, p: np.ndarray):
    mat = np.bincount((3 * (y + 1) + p + 1).astype(int), minlength=9).reshape(3, 3)
    changes = np.flatnonzero(np.diff(p) != 0) + 1
    undo = sum(p[i - 1] == p[j] and j - i <= 3 for i, j in zip(changes, changes[1:]))
    onsets = np.flatnonzero(np.diff(y) != 0) + 1
    lag_days = []
    for i, j in zip(onsets, [*onsets[1:], len(y)]):
        good = p[i:j] == y[i]
        h = np.flatnonzero(good[1:] & good[:-1])
        if len(h):
            lag_days.append(int(h[0] + 1))
    return mat, len(changes), int(undo), len(onsets) - len(lag_days), lag_days


def macro(m: np.ndarray):
    return (2 * m.diagonal(axis1=-1, axis2=-2) / np.maximum(1, m.sum(axis=-1) + m.sum(axis=-2))).mean(axis=-1)


def grade(source: Callable[[], Iterable[Case]], fn: Callable[[np.ndarray, np.ndarray], tuple[dict[str, np.ndarray], dict[str, np.ndarray]]]) -> dict[str, Any]:
    dirs: dict[str, list[tuple[np.ndarray, int, int, int, list[int]]]] = {}
    vals: dict[str, list[np.ndarray]] = {}
    groups = []
    sizes = []
    for g, variant, c, a, center, truth in source():
        groups.append(g)
        d, lines = fn(c, a)
        y = truth[256:].astype(int)
        assert np.isin(y, [-1, 0, 1]).all()
        for key, p in d.items():
            assert np.isin(p[256:], [-1, 0, 1]).all()
            dirs.setdefault(key, []).append(scores(y, p[256:]))
        early = np.convolve(np.r_[False, np.diff(truth) != 0], np.ones(10), mode="full")[: len(c)][256:] > 0
        masks = np.stack([np.ones(len(y), bool), y == -1, y == 0, y == 1, early, ~early])
        sizes.append(masks.sum(axis=1))
        err = {k: abs(z[256:] - center[256:]) / a[256:] for k, z in lines.items()}
        err["oracle"] = np.minimum.reduce([err[k] for k in ("level", "linear", "quick")])
        for k, x in err.items():
            assert np.isfinite(x).all(), (g, variant, k)
            vals.setdefault(k, []).append(masks @ x)
    keys, idx = np.unique(groups, return_inverse=True)
    resample = np.random.default_rng(71218).integers(0, len(keys), (2000, len(keys)))

    def boot(rows: Sequence[np.ndarray]):
        return np.stack([np.array(rows)[idx == i].sum(axis=0) for i in range(len(keys))])[resample].sum(axis=1)

    def ci(x: np.ndarray):
        return np.quantile(x, [0.025, 0.975]).tolist()

    denom = np.sum(sizes, axis=0)
    out: dict[str, Any] = dict(
        groups=len(keys), cases=len(groups), counts=dict(zip(("total", "down", "flat", "up", "early", "later"), map(int, denom))), direction={}, lines={}
    )
    ref = macro(boot([entry[0] for entry in dirs["stage"]]))
    for k, records in dirs.items():
        m, z, u, miss, lags = zip(*records)
        allm = np.sum(m, axis=0)
        b = macro(boot(m))
        delays = [day for leg in lags for day in leg]
        out["direction"][k] = dict(
            macro=float(macro(allm)),
            matrix=allm.tolist(),
            delta=ci(ref - b),
            changes100=100 * sum(z) / int(denom[0]),
            undo3=sum(u),
            miss=sum(miss),
            hit=len(delays),
            delay=float(np.median(delays)),
        )
    total = boot(sizes)[:, 0]
    ref = boot(vals["switch"])[:, 0] / total
    for k, rows in vals.items():
        b = boot(rows)[:, 0] / total
        loss = np.sum(rows, axis=0) / denom
        out["lines"][k] = dict(mae=float(loss[0]), strata=loss[1:].tolist(), delta=ci(ref - b))
    return out


def transfer(b: np.ndarray):
    sc, det = methods(b)
    ok = np.isfinite(sc["q64"]) & (sc["q4"] > 0) & (sc["q16"] > 0) & (sc["q64"] > 0) & (sc["w"] > 0)
    x = model(b[3], sc["atr"])
    combo = {k: det[k] for k in ("both_fixed", "time", "fixed2")}
    for key in ("line", "level", "linear", "quick", "sma9"):
        combo[key] = turns(x[key], 2 * sc["atr"], ok)
    return sc, combo


if __name__ == "__main__":
    out = grade(cases, compare)
    out["old"] = {k: summary(v) for k, v in evaluate(transfer, old, 5).items()}
    Path(__file__).resolve().with_name("wave7_eval.json").write_text(json.dumps(out, indent=1))
    print(out["counts"], out["direction"])
    for k, v in out["lines"].items():
        print(k, round(v["mae"], 4), np.round(v["delta"], 4), np.round(v["strata"], 3))
    print("Old", [(k, round(v["f1"], 3) if v["f1"] is not None else None, v["lag"]) for k, v in out["old"].items()])
