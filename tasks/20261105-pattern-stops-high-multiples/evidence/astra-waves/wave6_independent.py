"""Independent synthetic daily OHLC cases. Run directly for invariant checks."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

if TYPE_CHECKING:
    from wave6_blind import Case

SEED = 60482137
WAVES = ("alternating", "rounded", "asymmetric", "stairs")
CONTROLS = ("sideways", "drift", "shelves", "gap_hold")
# Name, stationary log-price deviation, persistence, gap and wick scale.
PROFILES = (
    ("clean", 0.0016, 0.33, 0.0022),
    ("rough", 0.0095, 0.48, 0.0055),
    ("persistent", 0.0170, 0.90, 0.0050),
    ("bursty", 0.0120, 0.73, 0.0078),
)


def _leg(rng: np.random.Generator, family: str, width: int, leg: int):
    """Positive progress weights for a single main leg, including its endpoint."""
    x = (np.arange(width) + 0.5) / width
    if family == "alternating":
        weights = 1 + rng.uniform(-0.55, 0.55) * (2 * x - 1)
    elif family == "rounded":
        weights = 0.26 + np.sin(np.pi * x) ** rng.uniform(0.8, 1.8)
    elif family == "asymmetric":
        phase = x if leg % 2 == 0 else 1 - x
        weights = 0.38 + np.exp(-rng.uniform(2, 5) * phase) * 2.6
    else:
        weights = np.full(width, 0.23)
        for center in (0.16, 0.49, 0.83):
            offset = center + rng.uniform(-0.045, 0.045)
            weights += rng.uniform(0.9, 1.9) * np.exp(-0.5 * ((x - offset) / 0.068) ** 2)
    return weights / weights.sum()


def _waves(rng: np.random.Generator, family: str, start: int, count: int, direction: int):
    low, high = {3: (63, 78), 4: (47, 72), 5: (37, 62), 6: (32, 53)}[count]
    widths = [int(d) for d in rng.integers(low, high + 1, count)]
    widths.append(int(rng.integers(65, 81)))
    bias = rng.uniform(-0.25, 0.25)
    increments, turns = [], []
    day = start
    for leg, width in enumerate(widths):
        amplitude = rng.uniform(0.091, 0.185) * (1 + direction * bias)
        increments.append(direction * amplitude * _leg(rng, family, width, leg))
        day += width
        if leg < count:
            turns.append((day, direction))
            direction = -direction
    return np.concatenate(increments), turns


def _control(rng: np.random.Generator, family: str, direction: int):
    width = int(rng.integers(249, 400))
    x = (np.arange(width) + 0.5) / width
    if family == "sideways":
        return np.zeros(width)
    if family == "drift":
        speed = 1 + 0.72 * np.sin(2 * np.pi * x + rng.uniform(0, 2 * np.pi))
        return direction * speed * rng.uniform(0.00024, 0.00098)
    if family == "shelves":
        speed = np.zeros(width)
        for center in (0.16, 0.53, 0.84):
            ramp = np.abs(x - center - rng.uniform(-0.05, 0.05)) < rng.uniform(0.04, 0.10)
            speed[ramp] = rng.uniform(0.038, 0.088) / ramp.sum()
        return direction * speed
    speed = np.full(width, rng.uniform(0.0, 0.00015))
    for interval in np.array_split(np.arange(35, width - 48), int(rng.integers(1, 4))):
        speed[interval[len(interval) // 2] + int(rng.integers(-12, 13))] += rng.uniform(0.036, 0.065)
    return direction * speed


def _latent(group: int):
    rng = np.random.default_rng([SEED, group, 0])
    family = (WAVES + CONTROLS)[(group - 1) % 8]
    repeat = (group - 1) // 8
    direction = 1 if repeat % 2 == 0 else -1
    start = int(rng.integers(320, 381))
    if family in WAVES:
        count = 3 + (repeat + WAVES.index(family)) % 4
        move, turns = _waves(rng, family, start, count, direction)
    else:
        move = _control(rng, family, direction)
        turns = []
    # Align the final portion of the unscored history with the initial drift.
    history = rng.normal(0, 0.006, start)
    history += np.repeat(rng.normal(0, 0.0015, 12), 32)[:start]
    history[-72:] = direction * rng.uniform(0.00012, 0.00087)
    level = np.log(rng.uniform(24, 370))
    path = level + np.cumsum(np.r_[0.0, history, move])
    return family, path, start, turns


def _bars(group: int, profile: int, path: NDArray[np.float64]):
    name, deviation, persistence, scale = PROFILES[profile - 1]
    rng = np.random.default_rng([SEED, group, profile])
    n = len(path)
    knots = np.arange(0, n + 44, 44)
    volatility = np.interp(np.arange(n), knots, rng.uniform(0.73, 1.27, len(knots)))
    if name == "bursty":
        volatility *= 0.58
        for interval in np.array_split(np.arange(n), 6):
            center = rng.choice(interval)
            volatility += 1.35 * np.exp(-0.5 * ((np.arange(n) - center) / 10) ** 2)
    noise = rng.standard_normal(n)
    innovation = np.sqrt(1 - persistence**2)
    for i in range(1, n):
        noise[i] = persistence * noise[i - 1] + innovation * noise[i]
    close = path + deviation * volatility * noise
    latent_move = np.diff(path, prepend=path[0])
    jump_fraction = np.where(np.abs(latent_move) > 0.03, 0.80, 0.24)
    width = volatility * scale
    opening = np.r_[path[0], close[:-1]] + jump_fraction * latent_move
    opening += rng.normal(0, 0.62, n) * width
    upper, lower = rng.lognormal(-0.30, 0.49, (2, n)) * width
    high = np.maximum(opening, close) + upper
    low = np.minimum(opening, close) - lower
    return np.exp(np.stack((opening, high, low, close)))


def cases() -> Iterator[Case]:
    """Yield fresh arrays and labels. All indices are zero-based, both ends included."""
    for group in range(1, 49):
        family, path, start, turns = _latent(group)
        for profile, (name, *_) in enumerate(PROFILES, 1):
            yield {
                "name": f"g{group:03d}_{name}",
                "family": family,
                "b": _bars(group, profile, path),
                "start": start,
                "end": len(path) - 1,
                "turns": turns.copy(),
            }


def _check():
    names: set[str] = set()
    groups: dict[str, tuple[str, int, int, list[tuple[int, int]]]] = {}
    negatives = 0
    for item, again in zip(cases(), cases(), strict=True):
        b = item["b"]
        assert np.array_equal(b, again["b"])
        name = item["name"]
        assert name not in names
        names.add(name)
        key = name.split("_", 1)[0]
        start, end, turns = item["start"], item["end"], item["turns"]
        labels = item["family"], start, end, turns
        assert (name, *labels) == (again["name"], again["family"], again["start"], again["end"], again["turns"])
        assert groups.setdefault(key, labels) == labels
        assert b.shape == (4, end + 1) and b.dtype.kind == "f"
        assert np.isfinite(b).all() and (b > 0).all()
        opening, high, low, close = b
        assert (low <= np.minimum(opening, close)).all()
        assert (high >= np.maximum(opening, close)).all()
        assert start >= 300 and 240 <= end - start + 1 <= 400
        days = [start, *(i for i, _ in turns), end]
        assert min(np.diff(days)) > 25 and end - days[-2] >= 48
        _, path, _, _ = _latent(int(key[1:]))
        if turns:
            for j, (i, sign) in enumerate(turns):
                assert sign in (-1, 1) and (j == 0 or sign == -turns[j - 1][1])
                assert (sign * np.diff(path[days[j] : i + 1]) > 0).all()
                assert (sign * np.diff(path[i : days[j + 2] + 1]) < 0).all()
        else:
            negatives += 1
            diff = np.diff(path[start:])
            assert (diff >= 0).all() or (diff <= 0).all()
    assert (len(names), len(groups), negatives) == (192, 48, 96)
    print("PASS: 48 groups, 192 cases, 96 controls; OHLC, timing, labels, reproducibility")


if __name__ == "__main__":
    _check()
