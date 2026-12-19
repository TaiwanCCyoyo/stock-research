"""Inputs only. No detector imports or data fitted from the gallery."""

from collections.abc import Iterator

import numpy as np
from numpy.typing import NDArray

TYPES = ("double", "snap", "lower", "range", "opposite", "short")


def questions() -> Iterator[tuple[NDArray[np.float64], int, str, int, float, np.int64, int]]:
    rng = np.random.default_rng(20261218)
    for sign in (1, -1):
        for length in (4, 9, 18):
            for noise in (0.12, 0.4, 0.8):
                for j in range(40):
                    # Paired questions share their prices before the stem, volatility and timing.
                    h = rng.uniform(4.2, 8.4)
                    beta = rng.uniform(-0.12, 0.12)
                    lengths = np.maximum(3, np.rint(length * rng.uniform(0.75, 1.25, 4))).astype(int)
                    knots = np.r_[0, lengths.cumsum()]
                    days = np.arange(1, knots[-1] + 1)
                    u = np.interp(days, knots, np.arange(5))
                    pre = rng.normal(0, 0.32, 145).cumsum()
                    pre -= pre[-1]
                    shocks = rng.normal(size=len(u))
                    # Smooth perturbations within the legs and independent quote noise.
                    shocks = (shocks + 0.5 * np.roll(shocks, 1)) / np.sqrt(1.25)
                    wick = rng.uniform(0.16, 0.56, (2, len(pre) + len(u)))
                    for kind, ys in zip(
                        TYPES,
                        (
                            (1.65, 0, 1, beta, 1.22),  # two lows, before the crossing
                            (1.65, 1.35, 0.05, -0.04, 1.22),  # single V
                            (1.65, 0, 1, -0.55, 1.22),
                            (1.65, 1.51, 1.66, 1.55, 1.62),
                            (1.65, 2.65, 1.8, 2.64, 1.46),
                            (1.65, 0, 1, beta, 0.74),
                        ),
                        strict=True,
                    ):
                        y = np.interp(u, np.arange(5), ys)
                        stem = (y - 1.65) * h + noise * shocks
                        c = 150 + sign * np.r_[pre, stem]
                        o = np.r_[c[0], c[:-1]]
                        b = np.vstack([o, np.maximum(o, c) + wick[0], np.minimum(o, c) - wick[1], c])
                        yield b, sign, kind, length, noise, 145 + knots[2], j
