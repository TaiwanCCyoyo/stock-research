"""Post-hoc diagnostic only. Does slow direction add information beyond the fast action?"""

import json
from collections.abc import Callable, Iterable
from pathlib import Path

import numpy as np
from wave7_blind import Case, cases
from wave7_second import cases as other
from wave7b import continuous, controls, lag, track


def diagnose(source: Callable[[], Iterable[Case]]):
    f: dict[str, np.ndarray] = {}
    out: dict[str, list[list[float]]] = {}
    for group, version, c, a, center, truth in source():
        x = continuous(c, a)
        t, q = x["trend"], x["short"]
        last = x["quick"]
        # Recreate the unclipped seed history for the first three valid model rows.
        import pandas as pd

        med = pd.Series(c).rolling(3).median().to_numpy()
        v = np.clip((med - lag(med, 3)) / 3, -0.6 * a, 0.6 * a)
        base = 0.25 + 0.55 * np.clip((x["ratio"] - 1) / 2, 0, 1)
        z = np.zeros(len(t))

        def fit(u: np.ndarray, w: np.ndarray):
            gain, drift = controls(u, w, x["shock"] == 1, v, base)
            return track(c, last, gain, drift)

        np.testing.assert_allclose(fit(t, q), x["estimate"], rtol=0, atol=0)
        np.testing.assert_allclose(fit(z, z), x["neutral"], rtol=0, atol=0)
        f = dict(
            full=x["estimate"],
            fast_only=fit(z, q),
            mid_only=fit(t, z),
            neither=fit(z, z),
            stale_mid=fit(np.nan_to_num(lag(t, 16)), q),
            stale_fast=fit(t, np.nan_to_num(lag(q, 16))),
        )
        row = [len(c) - 256, *[np.sum((abs(val - center) / a)[256:]) for val in f.values()]]
        out.setdefault(group, []).append(row)
    arr = np.stack([np.sum(r, axis=0) for r in out.values()])
    ix = np.random.default_rng(71218).integers(0, len(arr), (2000, len(arr)))
    b = arr[ix].sum(axis=1)
    return {
        k: dict(mae=float(arr[:, i].sum() / arr[:, 0].sum()), delta=np.quantile((b[:, 1] - b[:, i]) / b[:, 0], [0.025, 0.975]).tolist())
        for i, k in enumerate(f, 1)
    }


if __name__ == "__main__":
    r = dict(first=diagnose(cases), second=diagnose(other))
    print(r)
    Path(__file__).resolve().with_suffix(".json").write_text(json.dumps(r, indent=1))
