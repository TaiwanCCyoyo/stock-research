"""Locked evaluation. Intervals are paired by case and also clustered by latent path."""

import json
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from wave6_blind import Case, cases
from wave6_scales import Floats, Turn, models
from wave6_time import SmoothTurn

HERE = Path(__file__).resolve().parent


Event = Turn | SmoothTurn
Cases = Callable[[], Iterator[Case]]
Model = Callable[[Floats], tuple[Mapping[str, Floats | NDArray[np.int_]], Mapping[str, Sequence[Event]]]]
State = tuple[int, int, tuple[tuple[int, int], ...]]
Data = dict[str, list[dict[str, Any]]]


def match(target: list[tuple[int, int]], events: Sequence[Event], tolerance: int = 5):
    # Lexicographic optimum by count then total distance, no repeated extrema.
    states: list[State] = [(0, 0, ())] * (len(events) + 1)
    for date, side in target:
        tmp: list[State] = [(0, 0, ())]
        for j, e in enumerate(events):
            best = max(tmp[-1], states[j + 1])
            err = abs(e.peak - date)
            if e.sign == side and err <= tolerance:
                count, cost, pairs = states[j]
                best = max(best, (count + 1, cost - err, pairs + ((date, j),)))
            tmp.append(best)
        states = tmp
    return states[-1][2]


def evaluate(model: Model = models, generator: Cases = cases, tolerance: int = 5) -> Data:
    data: Data = defaultdict(list)
    for ex in generator():
        sc, det = model(ex["b"])
        for key, sequence in det.items():
            events = [e for e in sequence if ex["start"] <= e.peak <= e.decision <= ex["end"]]
            truth = ex["turns"]
            pairs = match(truth, events, tolerance)
            data[key].append(
                dict(
                    name=ex["name"],
                    family=ex["family"],
                    tp=len(pairs),
                    fp=len(events) - len(pairs),
                    fn=len(truth) - len(pairs),
                    empty=not truth,
                    delay=[events[j].decision - i for i, j in pairs],
                    extreme_delay=[events[j].decision - events[j].peak for _, j in pairs],
                    q=float(np.median(sc["q16"][ex["start"] :])),
                )
            )
    return data


def f1(v: NDArray[np.int_]):
    t, p, n = np.moveaxis(v, -1, 0)
    return 2 * t / np.maximum(1, 2 * t + p + n)


def summary(obs: list[dict[str, Any]]) -> dict[str, Any]:
    t, p, n = map(int, np.sum([[d[k] for k in ("tp", "fp", "fn")] for d in obs], axis=0))
    empty = [z for z in obs if z["empty"]]
    lags = [i for d in obs for i in d["delay"]]
    return dict(
        tp=t,
        fp=p,
        fn=n,
        f1=float(f1(np.array([t, p, n]))),
        precision=t / max(t + p, 1),
        recall=t / max(t + n, 1),
        empty_n=len(empty),
        empty_fired=sum(z["fp"] > 0 for z in empty),
        empty_events=sum(z["fp"] for z in empty),
        lag=float(np.median(lags)) if lags else None,
        lag_from_extreme=float(np.median([i for z in obs for i in z["extreme_delay"]])) if lags else None,
    )


def intervals(data: Data, subject: str, control: str):
    a, b = [np.array([[r[k] for k in ("tp", "fp", "fn")] for r in data[m]]) for m in (subject, control)]
    ix = np.random.default_rng(20261218).integers(0, len(a), (2000, len(a)))
    case = f1(a[ix].sum(axis=1)) - f1(b[ix].sum(axis=1))
    groups = np.array([d["name"].split("_")[0] for d in data[subject]])
    x, y = [np.array([v[groups == g].sum(axis=0) for g in np.unique(groups)]) for v in (a, b)]
    ix = np.random.default_rng(20261218).integers(0, len(x), (2000, len(x)))
    grouped = f1(x[ix].sum(axis=1)) - f1(y[ix].sum(axis=1))
    return dict(case=np.quantile(case, [0.025, 0.975]).tolist(), cluster=np.quantile(grouped, [0.025, 0.975]).tolist())


def report(data: Data):
    keys = list(data)
    families = sorted({x["family"] for x in data[keys[0]]})
    out: dict[str, Any] = dict(
        total={key: summary(data[key]) for key in keys},
        families={fam: {key: summary([x for x in data[key] if x["family"] == fam]) for key in keys} for fam in families},
        differences={k: intervals(data, "main", k) for k in keys if k != "main"},
    )
    print("method F1 TP FP FN active_empty lag")
    for k, z in out["total"].items():
        print(k, round(z["f1"], 4), z["tp"], z["fp"], z["fn"], z["empty_fired"], z["lag"])
    print(out["differences"]["fixed2"])
    for label, z in out["families"].items():
        print(label, round(z["main"]["f1"], 3), round(z["fixed2"]["f1"], 3))
    return out


if __name__ == "__main__":
    result = report(evaluate())
    (HERE / "wave6_blind_results.json").write_text(json.dumps(result, indent=1), encoding="utf8")
