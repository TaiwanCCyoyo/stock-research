"""Causal and numerical checks on deterministic generated inputs only."""

import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pandas as pd
from wave6_blind import cases
from wave6_calibrate import panel
from wave6_input import scale_rows
from wave6_scales import Turn, reverse_range, thresholds, timestamps, turns
from wave6_time import SmoothTurn, methods


def signature(events: Sequence[Turn | SmoothTurn]):
    return [(x.peak, x.decision, x.sign, getattr(x, "center", None)) for x in events]


def tests():
    rng = np.random.default_rng(20261218)
    for h in (4, 16, 64):
        y = rng.normal(size=180).cumsum()
        r = reverse_range(y, h)
        for j in range(h, len(y)):
            p = y[j - h : j + 1]
            mat = np.triu(p[None, :] - p[:, None])
            assert r[j] == min(mat.max(), -mat.min())
    c = np.array([10.0, 10.0, 11.0, 12.0, 12.0, 10.0, 8.0, 8.0, 10.0])
    assert signature(turns(c, np.full(len(c), 2.0))) == [(1, 3, -1, None), (3, 5, 1, None), (6, 8, -1, None)]
    b = next(cases())["b"]
    sc = thresholds(b)
    mask = np.isfinite(sc["large"])
    assert np.all(sc["small"][mask] <= sc["main"][mask]) and np.all(sc["main"][mask] <= sc["large"][mask])
    flags, anchor, dist, span = timestamps(b[3], sc)
    assert np.all(anchor[abs(flags) == 1] < np.flatnonzero(abs(flags) == 1))
    count = 0
    events = 0
    for case in list(cases())[::17]:
        b = case["b"]
        sc, full = methods(b)
        for stop in [178, 220, 319, 411, case["end"] - 6, case["end"]]:
            sub, ev = methods(b[:, :stop])
            for key, value in sub.items():
                np.testing.assert_allclose(value, sc[key][:stop], rtol=0, atol=0, equal_nan=True)
            for k, data in ev.items():
                assert signature(data) == signature([v for v in full[k] if v.decision < stop]), k
                count += 1
        for xform, s in ((10 * b, 1), (b.max() * 2 - b[[0, 2, 1, 3]], -1)):
            alt, events2 = methods(xform)
            for k, series in full.items():
                expected = [(i, j, d * s, q) for i, j, d, q in signature(series)]
                assert expected == signature(events2[k]), (case["name"], k)
                events += len(series)
    # A return of zero is not missing. A gap prevents history from bridging.
    dummy = np.ones(512)
    flat = np.vstack((dummy, 2 * dummy, 0.5 * dummy, dummy))
    no, marks = methods(flat)
    assert no["q16"][-1] == 0 and all(len(v) == 0 for v in marks.values())
    ok = np.ones(512, bool)
    ok[260] = False
    a = dummy.copy()
    a[:13] = np.nan
    a[260:274] = np.nan
    y = scale_rows(("fake", ok, ok, a, dummy, dummy, dummy * 0))[1]
    assert np.isnan(y[260:290]).all() and y[290] == 0
    # Origin-only pooling. One name loses data afterwards. It still sets the same initial median.
    yy = np.ones(211)
    jobs = [("a", yy, np.ones(211, bool), yy), ("b", 3 * yy, np.ones(211, bool), yy)]
    dates = pd.date_range("2015-01-01", periods=211)
    original = panel(jobs, ["a", "b"], dates)
    jobs[1][1][144] = np.nan
    partial = panel(jobs, ["a", "b"], dates)
    assert original.market.iloc[0] == partial.market.iloc[0] == 3 and np.isnan(partial.observed.iloc[1])
    return dict(prefixes=count, scaled_and_reflected_events=events, checks="direct pairs, exact touch, gap, zero, ordering, causality and pool timing passed")


if __name__ == "__main__":
    result = tests()
    print(result)
    Path(__file__).resolve().with_name("wave6_checks.json").write_text(json.dumps(result, indent=1))
