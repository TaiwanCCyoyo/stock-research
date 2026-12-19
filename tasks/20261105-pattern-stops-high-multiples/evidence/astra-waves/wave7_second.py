"""Independent synthetic daily paths. Only close and ATR are observable inputs."""

from collections.abc import Iterator

import numpy as np
from numpy.random import Generator
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
Case = tuple[str, str, FloatArray, FloatArray, FloatArray, IntArray]


def _process(rng: Generator, n: int, rho: float) -> FloatArray:
    """Stationary unit-variance AR(1), initialized from its invariant law."""
    z = rng.standard_normal(n)
    scale = np.sqrt(1 - rho**2)
    for i in range(1, n):
        z[i] = rho * z[i - 1] + scale * z[i]
    return z


def _regimes(rng: Generator, n: int) -> IntArray:
    states = np.empty(n, dtype=np.int64)
    state = int(rng.integers(-1, 2))
    start = 0
    while start < n:
        duration = int(np.clip(rng.lognormal(4.15, 0.46), 21, 158))
        states[start : start + duration] = state
        start += duration
        if state == 0:
            state = int(rng.choice([-1, 1]))
        else:
            state = 0 if rng.random() < 0.55 else -state
    return states


def _latent(rng: Generator, n: int) -> tuple[FloatArray, IntArray, FloatArray]:
    """A slowly moving log-price level plus bounded, irregular excursions."""
    states = _regimes(rng, n)
    risk = rng.uniform(0.006, 0.016) * np.exp(np.clip(0.32 * _process(rng, n, rng.uniform(0.91, 0.99)), -0.75, 0.8))
    # Trend speed need not follow volatility. Regime switches can be sharp or gradual.
    speed = rng.uniform(0.0011, 0.0046) * np.exp(np.clip(0.53 * _process(rng, n, 0.965), -1.3, 1))
    response = rng.uniform(0.21, 0.96)
    drift = states * speed
    for i in range(1, n):
        drift[i] += (1 - response) * (drift[i - 1] - drift[i])
    level = np.cumsum(drift)

    # Oscillatory and nonperiodic excursions coexist across all three states.
    period = rng.uniform(20, 67)
    phase = rng.uniform(-np.pi, np.pi) + np.cumsum(2 * np.pi / period * np.exp(0.31 * _process(rng, n, 0.84)))
    oscillator = np.sin(phase) + 0.27 * np.sin(2 * phase + rng.uniform(-np.pi, np.pi))
    wander = np.tanh(_process(rng, n, 0.97))
    mix = rng.uniform(0.08, 0.86)
    amplitude = rng.uniform(0.011, 0.044)
    excursion = amplitude * (mix * oscillator + (1 - mix) * wander)
    # Temporary retracements have unequal descent and recovery lengths.
    for start in np.flatnonzero(rng.random(n) < 0.032):
        width = int(rng.integers(6, 27))
        t = np.arange(min(width, n - start)) / width
        peak = rng.uniform(0.2, 0.72)
        shape = np.minimum(t / peak, (1 - t) / (1 - peak))
        direction = -states[start] if states[start] else rng.choice([-1, 1])
        excursion[start : start + t.size] += direction * rng.uniform(0.008, 0.043) * shape
    # Genuine persistent repricings and transient observation shocks are distinct.
    gaps = (rng.random(n) < 0.008) * rng.uniform(-0.042, 0.042, n)
    base = np.exp(rng.uniform(np.log(18), np.log(550)))
    center = base * np.exp(level + excursion + np.cumsum(gaps))
    return center, states, risk


def _atr(high: FloatArray, low: FloatArray, close: FloatArray) -> FloatArray:
    previous = np.r_[close[0], close[:-1]]
    result = np.maximum(high, previous) - np.minimum(low, previous)
    for i in range(1, len(result)):
        result[i] = result[i - 1] + (result[i] - result[i - 1]) / min(i + 1, 14)
    return result


def _observed(rng: Generator, center: FloatArray, risk: FloatArray, scale: float) -> tuple[FloatArray, FloatArray]:
    n = len(center)
    persistence = rng.uniform(0.43, 0.95)
    slow = _process(rng, n, persistence)
    fast = _process(rng, n, rng.uniform(-0.46, 0.34))
    weight = rng.uniform(0.15, 0.93)
    noise = np.sqrt(weight) * slow + np.sqrt(1 - weight) * fast
    shocks = (rng.random(n) < 0.019) * rng.choice([-1, 1], n) * rng.uniform(1.5, 4.5, n)
    decay = rng.uniform(0, 0.72)
    for i in range(1, n):
        shocks[i] += decay * shocks[i - 1]
    close = center * np.exp(np.clip(scale * risk * (noise + shocks), -0.064, 0.064))
    previous = np.r_[close[0], close[:-1]]
    opening = previous * np.exp(risk * rng.normal(0, 0.36, n))
    high = np.maximum(opening, close) * np.exp(risk * rng.gamma(2, 0.24, n))
    low = np.minimum(opening, close) * np.exp(-risk * rng.gamma(2, 0.24, n))
    return close, _atr(high, low, close)


def cases() -> Iterator[Case]:
    """Yield group, variant, close, ATR, latent price, regime. Warm up on [:256]."""
    for group, seed in enumerate(np.random.SeedSequence(906715).spawn(54)):
        path_seed, order_seed, *observations = seed.spawn(6)
        center, states, risk = _latent(np.random.default_rng(path_seed), 816)
        scales = np.random.default_rng(order_seed).permutation([0.29, 0.63, 1.03, 1.67])
        for version, obs_seed in enumerate(observations):
            close, atr = _observed(np.random.default_rng(obs_seed), center, risk, scales[version])
            yield f"independent-{group:03d}", f"v{version}", close, atr, center.copy(), states.copy()


def _check() -> None:
    high = np.array([12.0, 16.0, 11.0, 54.0])
    low = np.array([9.0, 14.0, 9.0, 47.0])
    close = np.array([11.0, 15.0, 10.0, 51.0])
    prefix = _atr(high[:3], low[:3], close[:3])
    np.testing.assert_allclose(prefix, [3.0, 4.0, 14 / 3])
    np.testing.assert_array_equal(prefix, _atr(high, low, close)[:3])
    seen: dict[str, dict[str, tuple[FloatArray, FloatArray, IntArray]]] = {}
    labels = set()
    for first, replay in zip(cases(), cases(), strict=True):
        group, version, close, atr, center, states = first
        assert first[:2] == replay[:2]
        for a, b in zip(first[2:], replay[2:], strict=True):
            np.testing.assert_array_equal(a, b)
            assert a.ndim == 1 and a.shape == center.shape and a.size >= 556
        for series in (close, atr, center):
            assert series.dtype.kind == "f" and np.isfinite(series).all() and (series > 0).all()
        assert states.dtype.kind == "i" and np.isin(states, [-1, 0, 1]).all()
        labels.update(states[256:].tolist())
        versions = seen.setdefault(group, {})
        assert version not in versions
        for other_close, other_center, other_states in versions.values():
            np.testing.assert_array_equal(center, other_center)
            np.testing.assert_array_equal(states, other_states)
            assert not np.array_equal(close, other_close)
        versions[version] = close, center, states
    assert len(seen) >= 40 and min(map(len, seen.values())) >= 3
    assert labels == {-1, 0, 1}
    print("PASS: interface, replay, groups, variants, labels, positive prices and ATR, gap and prefix")


if __name__ == "__main__":
    _check()
