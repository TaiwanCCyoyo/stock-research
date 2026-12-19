"""Independent synthetic OHLC cases. Only b is market-like input."""

from collections.abc import Iterator

import numpy as np
from wave8_blind import Case

START = 320


def _lengths(rng: np.random.Generator, count: int):
    """Mix prolonged moves with abrupt reversals, without a shared period."""
    if not count:
        return [int(rng.integers(355, 615))]
    lengths = rng.integers(47, 105, size=count + 1)
    long = rng.choice(len(lengths), size=1 + (count >= 3), replace=False)
    lengths[long] = rng.integers(135, 252, size=len(long))
    lengths[long[0]] += max(0, 352 - int(lengths.sum()))
    return lengths.tolist()


def _leg(rng: np.random.Generator, path: np.ndarray, left: int, right: int, side: int, minor: list[tuple[int, int]] | None, profile: int):
    """Anchor each pullback within a rising or falling sequence of extremes."""
    n = right - left
    total = rng.uniform(0.094, 0.241) * (n / 100) ** 0.64
    peaks: list[int] = []
    if profile != 0:
        day = left + int(rng.integers(21, 54))
        while day <= right - 25:
            peaks.append(day)
            day += int(rng.integers(32, 74 if profile != 3 else 49))

    anchors = [left, *peaks, right]
    gains = np.diff(anchors) ** 0.73 * rng.uniform(0.62, 1.52, len(anchors) - 1)
    gains *= total / gains.sum()
    levels = np.r_[0.0, np.cumsum(gains)]
    knots = [(left, 0.0)]
    for j, day in enumerate(peaks, 1):
        gap = anchors[j + 1] - day
        span = int(rng.integers(4, min(31, gap - 10)))
        if profile == 1:
            fraction = rng.uniform(0.13, 0.34)
        elif profile == 2 and j % 2:
            fraction = rng.uniform(0.60, 0.90)
        else:
            fraction = rng.uniform(0.22, 0.76)
        depth = gains[j - 1] * fraction
        # A large retreat takes time, even for a fast liquidation.
        span = max(span, min(gap - 10, int(np.ceil(depth / 0.013))))
        knots.extend([(day, levels[j]), (day + span, levels[j] - depth)])
        if minor is not None:
            minor.append((day, side))
    knots.append((right, total))

    origin = path[left]
    for (a, u), (b, v) in zip(knots, knots[1:], strict=False):
        # Positive increments preserve all intended extrema. Uneven pacing
        # includes stalling shoulders, accelerations and delayed recoveries.
        width = b - a
        pace = np.exp(rng.normal(0, 0.91, 5))
        weights = np.interp(np.arange(width), np.linspace(0, width - 1, 5), pace)
        progress = np.cumsum(weights * rng.lognormal(0, 0.37, width))
        path[a + 1 : b + 1] = origin + side * (u + (v - u) * progress / progress[-1])


def _latent(rng: np.random.Generator, index: int):
    count, style = divmod(index, 8)
    lengths = _lengths(rng, count)
    side = 1 if style % 2 else -1
    path = np.empty(START + sum(lengths) + 1)
    path[0] = np.log(rng.uniform(22, 250))
    warm = int(rng.integers(69, 117))
    pivot = int(rng.integers(175, 253))
    _leg(rng, path, 0, warm, side, None, 1)
    _leg(rng, path, warm, pivot, -side, None, 2)
    _leg(rng, path, pivot, START, side, None, 0)
    turns: list[tuple[int, int]] = []
    minor: list[tuple[int, int]] = []
    left = START
    for j, length in enumerate(lengths):
        right = left + length
        profile = style // 2 if j == 0 else int(rng.integers(1, 4))
        _leg(rng, path, left, right, side, minor, profile)
        if j < count:
            turns.append((right, side))
        left, side = right, -side
    return path, turns, minor


def _observe(rng: np.random.Generator, path: np.ndarray, scale: float, persistence: float, jump: float):
    n = len(path)
    # Shared volatility clusters affect gaps, intraday ranges and close errors.
    blocks = np.cumsum(rng.integers(9, 50, n // 9 + 2))
    vol = scale * np.interp(np.arange(n), blocks, rng.lognormal(0, 0.41, len(blocks)))
    shocks = rng.normal(size=n) * vol
    shocks += (rng.random(n) < jump) * rng.normal(0, 2.5, n) * vol
    errors = np.empty(n)
    state = 0.0
    for i, shock in enumerate(shocks):
        state = persistence * state + shock
        errors[i] = state
    close = path + errors
    previous = np.r_[path[0], close[:-1]]
    opening = previous + rng.beta(1.5, 5.0, n) * (close - previous)
    opening += rng.normal(0, 0.39, n) * vol
    ranges = rng.gamma(1.7, 0.28, (2, n)) * vol
    high = np.maximum(opening, close) + ranges[0]
    low = np.minimum(opening, close) - ranges[1]
    return np.exp(np.stack((opening, high, low, close)))


def cases() -> Iterator[Case]:
    """Yield independent arrays with inclusive, zero-based scoring bounds."""
    noises: list[tuple[str, float, float, float]] = [
        ("quiet", 0.0024, 0.46, 0.004),
        ("active", 0.0052, 0.72, 0.010),
        ("persistent", 0.0067, 0.93, 0.014),
        ("jumpy", 0.0102, 0.78, 0.042),
    ]
    order = np.random.default_rng(728346).permutation(48)
    for group, index in enumerate(order):
        seeds = np.random.SeedSequence([854912, int(index)]).spawn(5)
        path, turns, minor = _latent(np.random.default_rng(seeds[0]), int(index))
        for seed, (variant, scale, persistence, jump) in zip(seeds[1:], noises, strict=True):
            yield {
                "group": f"transfer-{group:02d}",
                "variant": variant,
                "b": _observe(np.random.default_rng(seed), path, scale, persistence, jump),
                "turns": turns.copy(),
                "minor": minor.copy(),
                "start": START,
                "end": len(path) - 1,
            }
