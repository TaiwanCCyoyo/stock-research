"""Local invariants. No market labels or calibration targets."""

import numpy as np
from wave7b import FIELDS, continuous


def verify():
    n = 501
    rng = np.random.default_rng(217)
    count = 0
    for j in range(12):
        a = rng.uniform(1, 2, n)
        c: np.ndarray = 150 + np.cumsum(rng.normal(size=n))
        if j == 0:
            c[:] = 150
        if j == 1:
            c = np.arange(100.0, 100 + n)
        if j == 2:
            c[:] = 150
            c[250] = 160
        if j > 2:
            c[150] = np.nan
            a[341] = 0.0
        base = continuous(c, a)
        assert tuple(base) == FIELDS
        if j == 0:
            assert (base["trend"][63:] == 0).all() and (base["position"][63:] == 0.5).all()
        if j == 1:
            assert (base["trend"][64:] == 1).all()
        if j == 2:
            assert base["shock"][250] and not base["trend"][250:].any()
        if j > 2:
            assert np.isnan(base["line"][150:214]).all() and np.isnan(base["trend"][341:405]).all()
            for key, v in continuous(c[342:], a[342:]).items():
                np.testing.assert_allclose(v, base[key][342:], atol=1e-10)
        for end in [1, 19, 63, 64, 65, 93, 149, 151, 237, 341, 405, 478]:
            part = continuous(c[:end], a[:end])
            for key, val in part.items():
                np.testing.assert_allclose(val, base[key][:end], rtol=0, atol=0)
            count += 1
        scale = continuous(10 * c, 10 * a)
        flip = continuous(1500 - c, a)
        for key, v in base.items():
            price = key in ("level", "linear", "quick", "line", "sma9", "estimate", "neutral", "ema3")
            assert np.array_equal(np.isfinite(v), np.isfinite(base["trend"]))
            np.testing.assert_allclose(scale[key], v * 10 if price or key == "drift" else v, atol=1e-9)
            if price:
                w = 1500 - v
            elif key == "position":
                w = 1 - v
            elif key in ("route", "age", "shock", "ratio", "gain"):
                w = v
            else:
                w = -v
            np.testing.assert_allclose(flip[key], w, atol=1e-9)
        assert np.all((base["gain"][np.isfinite(base["gain"])] >= 0.25) & (base["gain"][np.isfinite(base["gain"])] <= 0.9))
    print(count, "prefix tests. Gap, flat, impulse, trend, scaling and reflection passed.", len(FIELDS), "fields.")


if __name__ == "__main__":
    verify()
