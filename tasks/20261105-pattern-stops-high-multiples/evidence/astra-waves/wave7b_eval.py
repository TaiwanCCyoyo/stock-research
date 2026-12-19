import json
from collections.abc import Callable, Iterable
from pathlib import Path

import numpy as np
from wave7_blind import Case
from wave7_eval import cases, compare, evaluate, grade, old, summary, transfer, turns
from wave7_second import cases as new
from wave7b import continuous


def second(c: np.ndarray, a: np.ndarray):
    d, ref = compare(c, a)
    x = continuous(c, a, True)
    extra = {k: x[k] for k in ("neutral", "no_drift", "shift1", "shift16", "fixed0.25", "fixed0.8")}
    return d, dict(switch=x["estimate"], hard=ref.pop("switch"), **extra, **ref)


def breakdown(source: Callable[[], Iterable[Case]]):
    rows: dict[str, list[list[float]]] = {}
    for g, v, c, a, center, y in source():
        x = continuous(c, a)
        for label, classes in [("variant", np.repeat(str(v), len(c))), ("stage", np.abs(x["stage"]))]:
            for k in np.unique(classes[256:]):
                mask = (classes == k) & (np.arange(len(c)) >= 256)
                z = [int(mask.sum())] + [float((abs(x[key][mask] - center[mask]) / a[mask]).sum()) for key in ("estimate", "neutral", "ema3")]
                rows.setdefault(label + "_" + str(k), []).append(z)
    return {k: [int(s[0]), *(s[1:] / s[0]).tolist()] for k, v in rows.items() if (s := np.sum(v, axis=0))[0]}


def old_turns(b: np.ndarray):
    sc, t = transfer(b)
    ok = np.isfinite(sc["q64"]) & (sc["q4"] > 0) & (sc["q16"] > 0) & (sc["q64"] > 0) & (sc["w"] > 0)
    x = continuous(b[3], sc["atr"])
    for k in ("estimate", "neutral", "ema3"):
        t[k] = turns(x[k], sc["atr"] * 2, ok)
    return sc, t


if __name__ == "__main__":
    out = grade(new, second)
    out["detail"] = breakdown(new)
    out["seen"] = grade(cases, second)
    out["old"] = {k: summary(v) for k, v in evaluate(old_turns, old, 5).items()}
    Path(__file__).resolve().with_name("wave7b_eval.json").write_text(json.dumps(out, indent=1))
    print(out["counts"], out["direction"])
    for k, v in out["lines"].items():
        print(k, round(v["mae"], 5), np.round(v["delta"], 5), np.round(v["strata"], 3))
    print("Old", [(k, round(v["f1"], 3) if v["f1"] is not None else None, v["lag"]) for k, v in out["old"].items()])
