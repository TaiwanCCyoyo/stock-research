"""Deterministic audits of shape, calendar, prefix invariance and price perturbations."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import wave3_math as m
from wave3_questions import questions
from wave3_stock import FLAGS, OHLC, compute


def frame(b: m.Prices) -> pd.DataFrame:
    return pd.DataFrame(b.T, columns=pd.Index(OHLC), index=pd.date_range("2010-01-01", periods=b.shape[1])).assign(Quality=True, VolumeLots=1000, RawClose=b[3])


def daily(b: m.Prices) -> pd.DataFrame:
    return compute(("0001", frame(b), False))[0]


def sign(ls: list[m.Event]) -> list[tuple[int, int, int, int, int]]:
    return [(x.p, x.left, x.neck, x.right, x.t) for x in ls]


def test() -> None:
    seen = 0
    prefix = 0
    compared = 0
    legacy = json.loads(Path(__file__).resolve().with_name("shape_evidence.json").read_text(encoding="utf8"))["cases"]
    for k, x in legacy.items():
        b = np.array([q[1:] for q in x["bars"]]).T
        d = daily(b)
        for i, item in enumerate(x["paths"]["main"]):
            if item["box"] is not None:
                box = item["box"]
                assert box["n"] == d.span.iat[i] and box["flat"] == d.flat.iat[i] and abs(box["mass"] - d.residence.iat[i]) < 1e-9
                assert int(box["flat"] and any(y["stay"] is not None for y in item["L"]["live"])) == d.held_flat.iat[i], (k, i)
                seen += 1
        for i in range(1, len(d) + 1):
            for side in (-1, 1):
                for name, v in m.filters(b[3, :i]).items():
                    series = m.filters(b[3])[name]
                    np.testing.assert_allclose(v, series[:i], rtol=0, atol=0, equal_nan=True)
                    f = m.crossings(series, m.atr(b), side)
                    assert sign(m.crossings(v, m.atr(b[:, :i]), side)) == sign([e for e in f if e.t < i])
                    prefix += 1
            if i in [1, 14, 20, 40, len(d) - 1]:
                pd.testing.assert_frame_equal(daily(b[:, :i]), d.iloc[:i], check_exact=True)
                compared += 1
    rng = np.random.default_rng(20261218)
    count = {name: [0, 0, 0] for name in ("scale10", "noise", "depth90", "depth110", "gap90", "gap110")}
    for j, (b, s, kind, *_) in enumerate(questions()):
        if kind != "double":
            continue
        a = m.atr(b)
        x = b[3]
        ref = m.crossings(x, a, s)
        delta = rng.choice([-1.0, 1.0], len(a)) * np.nan_to_num(a) * 0.1
        noisy = b + delta
        assert sign(ref) == sign(m.crossings(x * 10, m.atr(10 * b), s))
        for k, ev in dict(
            scale10=m.crossings(x * 10, m.atr(b * 10), s),
            noise=m.crossings(noisy[3], m.atr(noisy), s),
            depth90=m.crossings(x, a, s, depth=0.9),
            depth110=m.crossings(x, a, s, depth=1.1),
            gap90=m.crossings(x, a, s, gap=0.18),
            gap110=m.crossings(x, a, s, gap=0.22),
        ).items():
            r0 = bool(ref and ref[-1].t >= len(a) - 4)
            r1 = bool(ev and ev[-1].t >= len(a) - 4)
            count[k][0] += int(r0 and r1)
            count[k][1] += int(r0)
            count[k][2] += int(r1)
    b = next(questions())[0]
    df = frame(b)
    df.iloc[70, df.columns.get_loc("Quality")] = False
    d = compute(("0001", df, True))[0]
    assert d.loc[70, FLAGS].eq(-1).all()
    assert d.loc[71:83, "w_all"].eq(-1).all() and d.loc[71:, "large"].isna().all()
    assert not d.loc[70, "eligible"] and d.loc[70:129, "eligible"].sum() == 0
    for name in ("w", "m"):
        e = d[d[name + "_all"] == 1]
        for earlier, later in zip([name + "_" + j for j in ("prior", "left", "neck", "right")], [name + "_" + j for j in ("left", "neck", "right")] + ["Date"]):
            assert (e[earlier] < e[later]).all()
    for b, s, kind, *_ in list(questions())[::120]:
        fields = m.turn_context(b, m.atr(b))
        x = fields["base"] + (fields["large"] + fields["medium"] + fields["small"]) * fields["atr"] + fields["residual"]
        np.testing.assert_allclose(x[127:], b[3, 127:], rtol=1e-12)
        up = (np.diff(fields["sma20"]) > 0) & (np.diff(fields["ema20"]) > 0)
        assert np.array_equal(up[19:], fields["dual_up"][20:] == 1)
    q = dict(known_legacy_days=seen, prefix_comparisons=prefix, full_daily_prefixes=compared, stress_intersection_before_after=count)
    Path(__file__).resolve().with_name("wave3_verify.json").write_text(json.dumps(q, indent=2))
    print(q)


if __name__ == "__main__":
    test()
