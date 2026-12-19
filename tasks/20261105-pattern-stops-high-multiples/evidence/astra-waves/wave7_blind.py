"""Frozen synthetic stage challenge. No price files, model calls or look-ahead inputs."""

from collections.abc import Iterator

import numpy as np
from numpy.typing import NDArray

FloatVec = NDArray[np.float64]
IntVec = NDArray[np.int64]
Case = tuple[str, str, FloatVec, FloatVec, FloatVec, IntVec]
WARM = 256
SCORED = 480
SEED = 77129143

# Stage, relative length. Case-specific jitter and polarity are applied before synthesis.
_SCRIPTS = (
    (("box", 80), ("stairs", 175), ("slow", 95), ("stairs", -130)),
    (("rush", -45), ("slow", -115), ("wide", 140), ("fast", 135), ("rush", 45)),
    (("fake", 135), ("box", 80), ("fake", 100), ("stairs", -92), ("box", 73)),
    (("wide", 130), ("step", 110), ("wide", 160), ("step", 80)),
    (("rush", 47), ("rush", -56), ("box", 123), ("rush", -50), ("rush", 59), ("wide", 145)),
    (("fast", 118), ("slow", 103), ("fake", 95), ("slow", -92), ("fast", -72)),
)


def _leg(rng: np.random.Generator, kind: str, n: int, direction: int) -> tuple[FloatVec, int]:
    """Return offsets in percentage log points and structural drift sign."""
    t = np.arange(1, n + 1) / n
    cycles = rng.integers(2, 5) if kind == "wide" else rng.integers(3, 8)
    phase = 2 * np.pi * cycles * (t + 0.04 * np.sin(2 * np.pi * t))
    wave = np.sin(phase) + 0.18 * np.sin(2 * phase)
    if kind in ("box", "wide", "fake", "step"):
        y = wave * rng.uniform(1.8, 3.5) if kind == "wide" else wave * rng.uniform(0.5, 1.6)
        if kind == "fake":
            # Temporary excursion beyond a band. The latent equilibrium stays put.
            peak = rng.uniform(0.35, 0.78)
            y += rng.uniform(3.4, 6.3) * np.maximum(0, 1 - np.abs(t - peak) / 0.085)
        if kind == "step":
            # Permanent level shift with no subsequent drift.
            y += rng.uniform(4.8, 8.2) * (t >= rng.uniform(0.33, 0.63))
        return direction * y, 0

    rate = rng.uniform(0.105, 0.215)
    if kind == "rush":
        rate = rng.uniform(0.33, 0.58)
    if kind == "slow":
        rate *= 0.8
        t = t + 0.68 * t * (1 - t)
    if kind == "fast":
        t = t - 0.68 * t * (1 - t)
    # Countermoves have zero net displacement, and scale with distance per oscillation.
    depth = rng.uniform(0.25, 0.42) if kind == "stairs" else rng.uniform(0.08, 0.2)
    return direction * rate * n * (t + depth * wave / cycles), direction


def _latent(g: int) -> tuple[FloatVec, IntVec]:
    rng = np.random.default_rng([SEED, g, 0])
    script = _SCRIPTS[g % len(_SCRIPTS)]
    polarity = (-1) ** (g // len(_SCRIPTS))
    lengths = np.abs([length for _, length in script]) * rng.uniform(0.78, 1.22, len(script))
    ends = np.rint(SCORED * lengths.cumsum() / lengths.sum()).astype(int)
    segments = [
        ("stairs", 100, int(rng.choice([-1, 1]))),
        ("box", 71, 1),
        (str(rng.choice(["box", "slow", "stairs"])), WARM - 171, int(rng.choice([-1, 1]))),
    ]
    segments.extend((kind, int(n), polarity if length > 0 else -polarity) for (kind, length), n in zip(script, np.diff(ends, prepend=0), strict=True))
    level = 0.0
    path, signs = [], []
    for kind, size, orientation in segments:
        offset, label = _leg(rng, kind, size, orientation)
        path.append(level + offset)
        signs.append(np.full(size, label, dtype=np.int64))
        level += float(offset[-1])
    return rng.uniform(15, 375) * np.exp(np.concatenate(path) / 100), np.concatenate(signs)


def _atr(close: FloatVec, high: FloatVec, low: FloatVec) -> FloatVec:
    prev = np.r_[close[0], close[:-1]]
    tr = np.maximum(high, prev) - np.minimum(low, prev)
    out = np.empty_like(tr)
    out[0] = tr[0]
    for i in range(1, tr.size):
        out[i] = out[i - 1] + (tr[i] - out[i - 1]) / min(i + 1, 14)
    return out


def _observe(center: FloatVec, g: int, v: int) -> tuple[FloatVec, FloatVec]:
    rng = np.random.default_rng([SEED, g, 1 + v])
    n = center.size
    # Noise schedules use their own clock, independent of the latent stage boundaries.
    sigma = np.full(n, (0.32, 0.88, 0.57, 0.45)[v])
    if v == 2:
        start = int(rng.integers(0, 60))
        while start < n:
            stop = start + int(rng.integers(45, 121))
            sigma[start:stop] = rng.uniform(0.2, 1.55)
            start = stop
    noise = rng.normal(size=n)
    if v == 1:
        for i in range(1, n):
            noise[i] = 0.7 * noise[i - 1] + np.sqrt(1 - 0.7**2) * noise[i]
    error = sigma * noise
    if v == 3:
        shock = rng.random(n) < 0.023
        error += shock * rng.choice([-1, 1], n) * rng.uniform(3.0, 7.0, n)
    close = center * np.exp(error / 100)
    prev = np.r_[close[0], close[:-1]]
    opening = prev * np.exp(rng.normal(size=n) * sigma / 300)
    wick = rng.uniform(0.1, 0.8, (2, n)) * (0.3 + sigma) / 100
    high = np.maximum(opening, close) * (1 + wick[0])
    low = np.minimum(opening, close) * (1 - wick[1])
    return close, _atr(close, high, low)


def cases() -> Iterator[Case]:
    """Yield group, variant, close, ATR14, noiseless price, structural sign."""
    for g in range(48):
        center, truth = _latent(g)
        for v in range(4):
            close, atr = _observe(center, g, v)
            yield f"G{g:02d}", f"V{v}", close, atr, center.copy(), truth.copy()
