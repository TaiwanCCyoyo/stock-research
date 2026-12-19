"""Paired synthetic OHLC paths with pre-noise turning points. Reads no external data."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TypedDict

import numpy as np
from numpy.typing import NDArray

_SEED = 2026121827
_START = 320
_JOIN = 287
_FAMILIES = (
    ("quiet", 0.0, 0.0025),
    ("rough", 0.0, 0.0100),
    ("persistent", 0.8, 0.0100),
    ("alternating", -0.65, 0.0075),
    ("wick", 0.0, 0.0045),
    ("clustered", 0.3, 0.0030),
)


class Case(TypedDict):
    name: str
    family: str
    b: NDArray[np.float64]
    start: int
    end: int
    turns: list[tuple[int, int]]


def _ease(x: NDArray[np.float64], rng: np.random.Generator) -> NDArray[np.float64]:
    u = x ** rng.uniform(0.76, 1.6)
    blend = rng.uniform()
    return blend * u**2 * (3 - 2 * u) + (1 - blend) * (1 - np.cos(np.pi * u)) / 2


def _path(kind: int, rng: np.random.Generator) -> tuple[NDArray[np.float64], list[tuple[int, int]]]:
    n = int(rng.integers(568, 647))
    history = np.zeros(n)
    splits = rng.multinomial(_JOIN - 7 * 18, np.ones(7) / 7) + 18
    left = 0
    for length in splits:
        right = left + int(length)
        progress = _ease(np.linspace(0, 1, right - left + 1), rng)
        history[left : right + 1] = history[left] + rng.uniform(-0.065, 0.065) * progress
        left = right
    history[: _JOIN + 1] -= history[_JOIN]
    sign = 1 if kind % 2 == 0 else -1
    turns: list[tuple[int, int]] = []
    if kind < 16:
        count = 1 + kind // 4
        minimum = np.array([_START + 35 - _JOIN] + [37] * (count - 1) + [55])
        extra = n - 1 - _JOIN - int(minimum.sum())
        lengths = minimum + rng.multinomial(extra, rng.dirichlet(np.full(count + 1, 2.5)))
        for j, length in enumerate(lengths):
            right = left + int(length)
            progress = _ease(np.linspace(0, 1, right - left + 1), rng)
            history[left : right + 1] = history[left] + sign * rng.uniform(0.058, 0.133) * progress
            if j < count:
                turns.append((right, sign))
            left = right
            sign *= -1
    else:
        x = np.linspace(0, 1, n - _JOIN)
        if kind < 24:
            angle = 2 * np.pi * x
            first = rng.uniform(2, 4) * angle + 0.5 * np.sin(angle * 1.4)
            second = rng.uniform(7, 13) * angle + 0.25 * np.sin(angle * 2.3)
            section = 0.005 * np.sin(first) + 0.003 * np.sin(second)
        else:
            section = x * rng.uniform(0.16, 0.33)
            for center in (rng.uniform(0.25, 0.46), rng.uniform(0.62, 0.84)):
                radius = rng.uniform(0.03, 0.061)
                depth = rng.uniform(0.012, 0.024)
                u = np.clip((x - center) / radius, -1, 1)
                section -= depth * (1 - u**2) ** 2
        history[_JOIN:] = sign * section
    return history + rng.uniform(np.log(25), np.log(400)), turns


def _observe(path: NDArray[np.float64], family: str, rho: float, scale: float, rng: np.random.Generator) -> NDArray[np.float64]:
    n = len(path)
    amplitude = np.full(n, scale)
    if family == "clustered":
        pos = 0
        high = bool(rng.integers(2))
        while pos < n:
            stop = pos + int(rng.integers(24, 86))
            amplitude[pos:stop] = 0.014 if high else 0.003
            pos, high = stop, not high
    disturbance = rng.standard_normal(n)
    gain = np.sqrt(1 - rho**2)
    for t in range(1, n):
        disturbance[t] = rho * disturbance[t - 1] + gain * disturbance[t]
    close = path + disturbance * amplitude
    opening = np.r_[path[0], close[:-1]] + rng.normal(size=n) * amplitude * 0.32
    wicks = rng.uniform(0.14, 0.84, size=(2, n)) * amplitude
    if family == "wick":
        ii = np.flatnonzero(rng.random(n) < 0.045)
        wicks[rng.integers(2, size=len(ii)), ii] += rng.uniform(0.024, 0.080, size=len(ii))
    top = np.maximum(opening, close) + wicks[0]
    bottom = np.minimum(opening, close) - wicks[1]
    return np.exp(np.vstack((opening, top, bottom, close)))


def cases() -> Iterator[Case]:
    """Generate six noisy views of each independent latent path, grouped by name prefix."""
    for group, kind in enumerate(np.random.default_rng(_SEED).permutation(32)):
        path, turns = _path(int(kind), np.random.default_rng([_SEED, group, 0]))
        for j, (family, rho, scale) in enumerate(_FAMILIES, start=1):
            rng = np.random.default_rng([_SEED, group, j])
            yield Case(
                name=f"g{group:02d}_{family}",
                family=family,
                b=_observe(path, family, rho, scale, rng),
                start=_START,
                end=len(path) - 1,
                turns=turns.copy(),
            )
