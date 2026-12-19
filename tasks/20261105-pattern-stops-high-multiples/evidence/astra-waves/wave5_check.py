import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from wave3_eval import external
from wave3_math import atr, crossings
from wave3_questions import questions
from wave5_exam import NAMES, evaluate
from wave5_motion import motion, passed


def fire(b: NDArray[np.float64], s: int) -> list[int]:
    c = b[3]
    return [e.t for e in crossings(c, atr(b), s) if passed(motion(c, [e.left, e.neck, e.right, e.t]))]


def check() -> None:
    counter: Counter[str] = Counter()
    rng = np.random.default_rng(20261218)
    for b, s, kind, *_ in questions():
        if kind != "double":
            continue
        days = fire(b, s)
        assert fire(b * 10, s) == days
        assert all(fire(b[:, : t + 1], s) == [i for i in days if i <= t] for t in range(len(b[3]) - 4, len(b[3])))
        delta = rng.choice([-1.0, 1.0], b.shape[1]) * np.nan_to_num(atr(b)) * 0.1
        other = fire(b + delta, s)
        n = b.shape[1] - 4
        original = set(i for i in days if i >= n)
        changed = set(i for i in other if i >= n)
        counter["test"] += 1
        counter["reference"] += bool(original)
        counter["noisy"] += bool(changed)
        counter["both"] += bool(original and changed)
        counter["same_date"] += bool(original & changed)
    print(counter, flush=True)
    result: dict[str, Counter[str]] = {}

    def observe(name: str, b: NDArray[np.float64], s: int) -> None:
        result.setdefault(name, Counter()).update({k: int(v) for k, v in zip(NAMES, evaluate(b, s))})
        result[name]["n"] += 1

    ext = external(Path(sys.argv[1]), observer=observe)
    assert ext == json.loads(Path(__file__).resolve().with_name("wave3_external.json").read_bytes())
    print(result)
    Path(__file__).resolve().with_name("wave5_check.json").write_text(json.dumps(dict(stress=dict(counter), external=result), indent=2))


if __name__ == "__main__":
    check()
