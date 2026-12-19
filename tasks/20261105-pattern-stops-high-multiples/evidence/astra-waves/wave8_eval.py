"""Reproduce the four synthetic comparisons. Truth stays on the scoring side."""

from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from typing import Any

import numpy as np
from wave6_blind_eval import Event, State, f1, match, summary
from wave6_independent import cases as old
from wave6_scales import turns
from wave6_time import smooth, trailing
from wave8 import check_clock, combine, compute, gates, signals, structure_events, supplement, synthetic
from wave8_blind import Case, cases
from wave8_second import cases as second

Marks = list[tuple[int, int]]
Sample = tuple[str, Marks, Marks, dict[str, list[Event]]]
Report = dict[str, Any]
Windows = tuple[np.ndarray, np.ndarray]


def align(markers: Marks, events: Sequence[Event], tol: int):
    states: list[State] = [(0, 0, ())] * (len(events) + 1)
    for date, side in markers:
        nxt: list[State] = [(0, 0, ())]
        for j, e in enumerate(events):
            best = max(nxt[-1], states[j + 1])
            err = abs(e.peak - date)
            if e.sign == side and err <= tol and e.decision >= date:
                n, cost, pairs = states[j]
                best = max(best, (n + 1, cost - err, pairs + ((date, j),)))
            nxt.append(best)
        states = nxt
    return states[-1][2]


def hits(points: Marks, ev: Sequence[Event], k: int):
    return sum(any(s == e.sign and abs(e.peak - i) <= 5 and i <= e.decision <= i + k for e in ev) for i, s in points)


def score(samples: list[Sample], tol: int, prior: bool = False) -> Report:
    grouped: dict[str, list[Report]] = defaultdict(list)
    groups = []
    for g, major, minor, obs in samples:
        groups.append(g)
        for k, ev in obs.items():
            pairs = (match if prior else align)(major, ev, tol)
            paired = {int(i): int(ev[j].decision) for i, j in pairs}
            grouped[k].append(
                dict(
                    tp=len(pairs),
                    fp=len(ev) - len(pairs),
                    fn=len(major) - len(pairs),
                    empty=not len(major),
                    delay=[int(ev[j].decision - i) for i, j in pairs],
                    extreme_delay=[int(ev[j].decision - ev[j].peak) for i, j in pairs],
                    paired=paired,
                    rate=[[hits(points, ev, h) for h in (10, 20, 30)] for points in (major, minor)],
                )
            )
    unique, ix = np.unique(groups, return_inverse=True)
    choices = np.random.default_rng(81218).integers(0, len(unique), (2000, len(unique)))

    def draw(seq: list[Report]):
        raw = np.array([[v["tp"], v["fp"], v["fn"]] for v in seq])
        summed = np.stack([raw[ix == i].sum(0) for i in range(len(unique))])
        return f1(summed[choices].sum(1))

    ref = draw(grouped["six"])
    result = {}
    for k, seq in grouped.items():
        bootstrap = draw(seq)
        gains = [a["paired"][i] - b["paired"][i] for a, b in zip(grouped["six"], seq, strict=True) for i in a["paired"].keys() & b["paired"].keys()]
        result[k] = dict(
            **summary(seq),
            interval=np.quantile(bootstrap - ref, [0.025, 0.975]).tolist(),
            common=len(gains),
            faster3=sum(d >= 3 for d in gains),
            gain=float(np.median(gains)) if gains else None,
            hits=np.sum([r["rate"] for r in seq], axis=0).tolist(),
        )
    return dict(groups=len(unique), cases=len(samples), major=sum(len(x[1]) for x in samples), minor=sum(len(x[2]) for x in samples), methods=result)


def window_counts(item: Case, z: np.ndarray, events: list[list[Event]]) -> Windows:
    """8D. Count each marker once per deadline, never score an incomplete horizon."""
    grid = np.zeros((3, 2, 5), int)
    half = np.zeros((2, 5), int)
    for j, points in enumerate((item["turns"], item["minor"])):
        for m, k in enumerate((10, 20, 30)):
            pts = [(i, s) for i, s in points if i + k <= item["end"]]
            grid[m, j] = [len(pts), len(points) - len(pts), *[hits(pts, e, k) for e in events]]
        for i, s in points:
            if i + 20 > item["end"]:
                continue
            candidate = [t for t in range(i, i + 21) if z[0, t] == s and z[1, t] >= item["start"] and abs(z[1, t] - i) <= 5 and z[8, t] in (1, 2)]
            half[j, 0] += 1
            if candidate:
                t = candidate[0]
                half[j, 1:] += np.array([1, z[6, t] > 1 + 1e-9, z[7, t] == 1, z[8, t] == 2])

    return grid, half


def diagnose(records: dict[str, list[Windows]]) -> Report:
    def summarize(v: np.ndarray):
        delta = v[..., 0, 2:] / v[..., 0, 0:1] - v[..., 1, 2:] / v[..., 1, 0:1]
        return np.concatenate([delta, delta[..., 1:2] - delta[..., 0:1], delta[..., 1:2] - delta[..., 2:3]], axis=-1)

    g, h = (np.stack([np.sum([x[n] for x in rows], axis=0) for rows in records.values()]) for n in (0, 1))
    ix = np.random.default_rng(81218).integers(0, len(g), (2000, len(g)))
    total = g.sum(0)
    bh = h[ix].sum(1)
    hh = h.sum(0)
    q = bh[:, :, 2:] / bh[:, :, 1:2]
    return dict(
        raw=total.tolist(),
        separation=summarize(total).tolist(),
        ci=np.quantile(summarize(g[ix].sum(1)), [0.025, 0.975], axis=0).tolist(),
        half=hh.tolist(),
        half_rates=(hh[:, 2:] / hh[:, 1:2]).tolist(),
        half_gap_ci=np.quantile(q[:, 0] - q[:, 1], [0.025, 0.975], axis=0).tolist(),
    )


def collect(source: Callable[[], Iterator[Case]], first: bool):
    """Share only the precomputed streams. Keep each phase's original controls."""
    a: list[Sample] = []
    b: list[Sample] = []
    c: list[Sample] = []
    records: dict[str, list[Windows]] = {}
    for item in source():
        job, det = synthetic(item["b"])
        _, fast, slow = gates(job)
        check_clock(fast, det["both_fixed"])
        curves = np.array([trailing(job[1], w) for w in (1, 2, 4, 8, 16)])
        native = smooth(curves, np.full(len(job[1]), 4), job[2] * 4, job[3])
        check_clock(slow, native)
        base = signals(fast)
        full = signals(slow)

        def sample(**methods: Sequence[Event]) -> Sample:
            events = {k: [e for e in es if item["start"] <= e.peak <= e.decision <= item["end"]] for k, es in methods.items()}
            return item["group"], item["turns"], item["minor"], events

        if first:
            a.append(sample(**base, raw=det["fixed2"], seven=turns(job[-1], 2 * job[2], job[3])))
        b.append(sample(**base, **structure_events(supplement(job, fast)), native4=native))
        c.append(sample(six=base["six"], four=full["six"], joint=combine(slow), hint=[e for e in full["early"] if slow[8, e.decision] == 2]))
        streams = [c[-1][3][key] for key in ("six", "joint", "four")]
        records.setdefault(item["group"], []).append(window_counts(item, slow, streams))
    return a, b, c, diagnose(records)


def prior_score():
    """Retain the older synthetic comparison, including its earlier matching rule."""
    rows: list[Sample] = []
    for item in old():
        job, det = synthetic(item["b"])
        y = compute(job)[1]
        check_clock(y, det["both_fixed"])
        methods: dict[str, Sequence[Event]] = {**signals(y), "raw": det["fixed2"], "seven": turns(job[-1], 2 * job[2], job[3])}
        rows.append((
            item["name"].split("_")[0],
            item["turns"],
            [],
            {k: [e for e in es if item["start"] <= e.peak <= e.decision <= item["end"]] for k, es in methods.items()},
        ))
    return score(rows, 5, True)


def compare(rows: list[Sample], reference: str, candidate: str):
    pairs: list[Sample] = [(g, m, q, dict(six=d[reference], **{candidate: d[candidate]})) for g, m, q, d in rows]
    return score(pairs, 5)["methods"][candidate]


def structure_score(rows: list[Sample]):
    result = score(rows, 5)
    for key in ("native4", "simple", "two"):
        result["against_" + key] = compare(rows, key, "b")["interval"]
    return result


def parallel_score(rows: list[Sample]):
    result = score(rows, 5)
    result["joint_minus_four"] = compare(rows, "four", "joint")
    return result


def evaluate() -> dict[str, Report]:
    a, b1, c1, d1 = collect(cases, True)
    _, b2, c2, d2 = collect(second, False)
    return {
        "8A": dict(main=score(a, 5), wide=score(a, 10), prior=prior_score()),
        "8B": dict(new=structure_score(b2), wide=score(b2, 10), seen=structure_score(b1)),
        "8C": dict(first=parallel_score(c1), second=parallel_score(c2)),
        "8D": dict(first=d1, second=d2),
    }
