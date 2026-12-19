"""Offline comparisons. No new downloads. Reads only cache entries named by the sampling plan."""

import argparse
import csv
import json
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import coda_sizes as old
import numpy as np
import wave3_math as m
from wave3_questions import questions


def one(b: m.Prices, s: int, idx: int | np.int64 = 0) -> dict[str, float]:
    a = m.atr(b)
    c = b[3]
    result: dict[str, float] = {}
    for name, ts in m.filters(c).items():
        events = m.crossings(ts, a, s)
        result[name] = int(bool(events) and events[-1].t >= len(c) - 4)
        result[name + "_early"] = int(any(idx <= e.t < len(c) - 4 for e in events))
    _, ev = old.run(b, True, (1, 2, 4))
    hit = [e for e in ev if e["kind"] == ("W底" if s == 1 else "M頭")]
    for key, k in [("mid", 2), ("any", None)]:
        result[key] = int(any(e["t"] >= len(c) - 4 and (k is None or k == e["k"]) for e in hit))
        result[key + "_early"] = int(any(idx <= e["t"] < len(c) - 4 and (k is None or k == e["k"]) for e in hit))
    for name in ("pos60", "z60"):
        result[name] = max(
            float(s * (c[t] - b[2, t - 59 : t + 1].min()) / np.ptp([b[1, t - 59 : t + 1].max(), b[2, t - 59 : t + 1].min()]))
            if name == "pos60"
            else float(s * (c[t] - np.mean(c[t - 59 : t + 1])) / a[t])
            for t in range(len(c) - 4, len(c))
        )
    return result


NAMES = (*m.METHODS, "mid", "any", "pos60", "z60")


def compare(rows: list[dict[str, Any]], key: str) -> dict[str, Any]:
    positive = np.array([r[key] for r in rows if r["kind"] == "double"])
    negative = np.array([r[key] for r in rows if r["kind"] != "double"])
    p = np.sort(positive)
    auc = float(np.mean(1 - (np.searchsorted(p, negative, "left") + np.searchsorted(p, negative, "right")) / (2 * len(p))))
    out: dict[str, Any] = {"auc": auc}
    if key not in ("pos60", "z60"):
        tp = int(sum(positive))
        fp = int(sum(negative))
        out.update(
            sensitivity=tp / len(p),
            fpr=fp / len(negative),
            precision=tp / max(tp + fp, 1),
            tp=tp,
            fp=fp,
            early=sum(r[key + "_early"] for r in rows if r["kind"] == "double"),
            negatives={kind: sum(r[key] for r in rows if r["kind"] == kind) for kind in ("snap", "range", "lower", "opposite", "short")},
        )
    return out


def synthetic() -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for b, s, kind, d, r, start, _ in questions():
        res = one(b, s, start)
        rows.append(dict(kind=kind, length=d, noise=r, sign=s, **res))
    out: dict[str, Any] = {"total": len(rows), "main": {name: compare(rows, name) for name in NAMES}}
    for key in ("length", "noise", "sign"):
        out[key] = {str(k): {name: compare([r for r in rows if r[key] == k], name)["auc"] for name in NAMES} for k in sorted({r[key] for r in rows})}
    # Group resampling. Positive and five paired foils have identical multiplicities.
    rng = np.random.default_rng(20261218)
    y = np.array([r["kind"] == "double" for r in rows])
    assert y.reshape(-1, 6)[:, 0].all() and sum(y) * 6 == len(rows)
    q = len(rows) // 6
    rankings = {name: np.unique(np.array([r[name] for r in rows]), return_inverse=True)[1] for name in NAMES}
    boot = []
    for _ in range(1000):
        w = np.repeat(np.bincount(rng.integers(q, size=q), minlength=q), 6)
        scores = {}
        for name, rank in rankings.items():
            pos = np.bincount(rank, weights=w * y)
            neg = np.bincount(rank, weights=w * (~y))
            scores[name] = np.sum(pos * (np.cumsum(neg) - neg * 0.5)) / (q * q * 5)
        boot.append([scores["raw"] - scores[name] for name in NAMES])
    out["difference_95"] = {name: np.quantile(v, [0.025, 0.975]).tolist() for name, v in zip(NAMES, np.asarray(boot).T)}
    out["examples"] = [dict(index=i, **r) for i, r in enumerate(rows) if r["kind"] == "double" and r["raw"] == 0][:3] + [
        dict(index=i, **r) for i, r in enumerate(rows) if r["kind"] != "double" and r["raw"] == 1
    ][:3]
    return out


def external(root: Path, observer: Callable[[str, m.Prices, int], None] | None = None) -> dict[str, Any]:
    tf = {"15M": ("15m", 900), "1H": ("1h", 3600), "4H": ("4h", 14400), "1D": ("1d", 86400)}

    def stamp(s: str) -> int:
        return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())

    def key(r: dict[str, str]) -> tuple[str, ...]:
        return tuple(r[k] for k in ("asset", "tf", "class_id", "start_ts", "end_ts"))

    def read(f: str) -> list[dict[str, str]]:
        with (root / "mahdi" / f).open(encoding="utf-8") as h:
            return [r for r in csv.DictReader(h) if r["asset"].endswith("USDT") and r["class_id"] in ("3", "4")]

    sel = read("labels_patterns.csv")
    chosen = set(map(key, sel))
    rest = [r for r in read("det.csv") if key(r) not in chosen]
    rng = np.random.default_rng(20261217)
    want = [(rest[i], 0) for i in rng.permutation(len(rest))[:200]]
    rnd = [(r, -int(i)) for r in sel for i in rng.integers(150, 2000, 3)]
    report: dict[str, Any] = {}
    case: list[dict[str, Any]] = []
    for name, items in [("selected", [(r, 0) for r in sel]), ("candidate", want), ("random", rnd)]:
        rows: list[dict[str, Any]] = []
        for r, shift in items:
            iv, sec = tf[r["tf"]]
            t = stamp(r["end_ts"]) + shift * sec
            start = stamp(r["start_ts"]) + shift * sec
            path = root / "klines" / f"{r['asset']}_{iv}_{t}.json"
            if not path.is_file() or t + sec > stamp("2026-10-13 00:00:00"):
                continue
            quotes = json.loads(path.read_text(encoding="utf8"))
            stamps = [q[0] // 1000 for q in quotes]
            if len(stamps) < 150 or stamps[-1] != t or start not in stamps or np.any(np.diff(stamps) != sec):
                continue
            b = np.asarray([q[1:5] for q in quotes], float).T
            left = stamps.index(start)
            if name == "selected" and (
                abs(b[2, left:].min() / float(r["price_lo"]) - 1) >= 0.002 or abs(b[1, left:].max() / float(r["price_hi"]) - 1) >= 0.002
            ):
                continue
            s = 1 if r["class_id"] == "4" else -1
            if observer is not None:
                observer(name, b, s)
            rows.append(dict(kind="double" if name == "selected" else "foil", **one(b, s, left)))
        if not rows:
            raise ValueError("empty external group")
        report[name] = {"n": len(rows), "requested": len(items), **{k: sum(r[k] for r in rows) for k in NAMES[:-2]}}
        if name == "selected":
            case = rows
        else:
            report[name]["auc"] = {key: compare(case + rows, key)["auc"] for key in NAMES}
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--external", type=Path)
    args = ap.parse_args()
    t0 = time.perf_counter()
    for key, fn in [("external", lambda: external(args.external)), ("synthetic", synthetic)]:
        if key == "external" and args.external is None:
            continue
        obj = fn()
        Path(__file__).resolve().with_name("wave3_" + key + ".json").write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf8")
        print(key, round(time.perf_counter() - t0, 2), str(obj)[:380], flush=True)
