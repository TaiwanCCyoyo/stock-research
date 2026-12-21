import json
from pathlib import Path

import numpy as np
from wave6_blind import cases as first
from wave6_blind_eval import Cases, evaluate, intervals, summary
from wave6_independent import cases as second
from wave6_time import methods


def compare(generator: Cases, tolerance: int):
    data = evaluate(methods, generator, tolerance)
    total = {key: summary(obs) for key, obs in data.items()}
    family = {fam: {key: summary([x for x in obs if x["family"] == fam]) for key, obs in data.items()} for fam in sorted({v["family"] for v in data["time"]})}
    diff = {k: intervals(data, "time", k) for k in data if k != "time"}
    print("F1 TP FP FN lag delta 95%")
    for k, z in total.items():
        print(k, round(z["f1"], 3), z["tp"], z["fp"], z["fn"], z["lag"], np.round(diff[k]["cluster"], 3) if k in diff else "")
    return dict(total=total, family=family, diff=diff)


if __name__ == "__main__":
    r = dict(held=compare(second, 5), sensitivity=compare(second, 10), first=compare(first, 5))
    Path(__file__).resolve().with_name("wave6_time_results.json").write_text(json.dumps(r, indent=1))
