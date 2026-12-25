"""獨立合成日線盲題。只有 b 供逐日觀察，其他欄位留給評分端。"""

from collections.abc import Iterator
from typing import TypedDict

import numpy as np


class Case(TypedDict):
    group: str
    variant: str
    b: np.ndarray
    turns: list[tuple[int, int]]
    minor: list[tuple[int, int]]
    start: int
    end: int


START, END = 320, 719
SEED = 83489153


def _leg(rng: np.random.Generator, left: int, right: int, mode: int, allow_dips: bool):
    """方向正規化的一段路徑，主趨勢兩端必為唯一極值。"""
    n = right - left
    x = np.arange(n) / n
    rate = rng.uniform(0.0013, 0.0048)
    speed = np.exp(rng.uniform(-1.0, 1.0) * np.sin(2 * np.pi * x + rng.uniform(0, 6)))
    if mode in (1, 3, 5):
        pivot = rng.uniform(0.25, 0.75)
        speed[(x < pivot) == bool(rng.integers(2))] *= rng.uniform(0.11, 0.35)
    if mode in (2, 3):
        pause = rng.uniform(0.08, 0.6)
        speed[(x >= pause) & (x < pause + rng.uniform(0.18, 0.36))] *= 0.025
    if mode == 4:
        speed *= 0.07 + np.sin(np.pi * x) ** 2
    rise = np.r_[0.0, np.cumsum(speed * rate / speed.mean())]
    if not allow_dips:
        return rise, []
    path = rise.copy()
    events = []
    i = int(rng.integers(21, 33))
    while i <= n - 22:
        if left + i < START - 20 or START + 20 <= left + i <= END - 20:
            duration = int(rng.integers(4, min(19, (n - i) // 2 + 1)))
            finish = min(n - 1, i + duration + int(rng.integers(6, 21)))
            depth = rng.uniform(0.48, 0.86) if mode in (0, 5) else rng.uniform(0.15, 0.53)
            drop = min(rise[i], rate * rng.uniform(25, 55)) * depth
            if drop > 0.009:
                trough = rise[i] - drop
                for a, b, u, v in (
                    (i, i + duration, rise[i], trough),
                    (i + duration, finish, trough, rise[finish]),
                ):
                    steps = rng.uniform(0.35, 1.65, b - a).cumsum()
                    path[a + 1 : b + 1] = u + (v - u) * steps / steps[-1]
                events.append(left + i)
                i = finish + int(rng.integers(10, 30))
                continue
        i += int(rng.integers(22, 43))
    return path, events


def _latent(key: int):
    rng = np.random.default_rng([SEED, key])
    base = np.log(rng.uniform(24, 180))
    if key >= 44:
        # 定中心區間，沒有持續的主方向，也無可定義的順勢回吐。
        ticks = np.arange(END + 1)
        centre = np.full(END + 1, base)
        for _ in range(3):
            centre += rng.uniform(0.01, 0.033) * np.cos(2 * np.pi * ticks / rng.uniform(12, 41) + rng.uniform(0, 6))
        return centre, [], []

    count = 0 if key >= 36 else 1 + (key // 2) % 5
    widths = np.array([40] + [45] * (count - 1) + [40]) if count else np.array([0])
    widths += rng.multinomial(END - START - widths.sum(), rng.dirichlet(np.full(count + 1, 2.5)))
    edges = [0, 84, 197, 267, *(START + widths.cumsum()).tolist()]
    direction = 1 if key % 2 else -1
    values = np.full(END + 1, base)
    turns: list[tuple[int, int]] = []
    minor: list[tuple[int, int]] = []
    for left, right in zip(edges[:-1], edges[1:], strict=True):
        leg, events = _leg(rng, left, right, (key // 2) % 6, key < 40 or right < START)
        values[left : right + 1] = values[left] + direction * leg
        if START <= right < END:
            turns.append((right, direction))
        minor.extend((day, direction) for day in events if day >= START)
        direction *= -1
    return values, turns, minor


def _observe(key: int, variant: int, latent: np.ndarray):
    rng = np.random.default_rng([SEED, key, variant + 1])
    size = len(latent)
    scale, memory = ((0.002, 0.2), (0.007, 0.62), (0.011, 0.87), (0.006, 0.38))[variant]
    sigma = np.full(size, scale)
    if variant == 3:
        for day in rng.integers(0, size, 10):
            sigma[day : day + 17] = scale * 2.75
    err = sigma * rng.normal(size=size)
    for i in range(1, size):
        err[i] += memory * err[i - 1]
    close = latent + err
    open_ = np.r_[latent[0], close[:-1]] + sigma * rng.normal(0, 0.34, size)
    high = np.maximum(open_, close) + sigma * rng.uniform(0.08, 0.86, size)
    low = np.minimum(open_, close) - sigma * rng.uniform(0.08, 0.86, size)
    return np.exp(np.vstack((open_, high, low, close)))


def cases() -> Iterator[Case]:
    """逐組產生，日期從零起算，評分含首尾。"""
    for group, key in enumerate(np.random.default_rng(SEED).permutation(48)):
        latent, turns, minor = _latent(int(key))
        for variant in range(4):
            yield Case(
                group=f"G{group:02d}",
                variant=f"V{variant}",
                b=_observe(int(key), variant, latent),
                turns=turns.copy(),
                minor=minor.copy(),
                start=START,
                end=END,
            )


def check_generator():
    assert END - START + 1 >= 300
    for key in range(48):
        latent, turns, minor = _latent(key)
        for day, side in turns + minor:
            assert type(day) is int and type(side) is int and side in (-1, 1)
            assert START <= day <= END
            assert side * (latent[day] - latent[day - 1]) > 0
            assert side * (latent[day] - latent[day + 1]) > 0
        for day, _ in turns:
            assert START + 40 <= day <= END - 40
            assert all(abs(day - other) >= 20 for other, _ in minor)
        for marks, gap in ((turns, 45), (minor, 20)):
            assert all(b[0] - a[0] >= gap for a, b in zip(marks, marks[1:]))
        for (a, side), (b, next_side) in zip(turns, turns[1:]):
            assert side == -next_side
            leg = side * latent[a : b + 1]
            assert np.argmax(leg) == 0 and np.argmin(leg) == b - a
    groups: dict[str, dict[str, Case]] = {}
    for item, repeat in zip(cases(), cases(), strict=True):
        bars = item["b"]
        assert bars.shape == (4, END + 1) and bars.dtype == np.float64
        assert (np.isfinite(bars) & (bars > 0)).all()
        o, h, low, c = bars
        assert (h >= np.maximum(o, c)).all() and (low <= np.minimum(o, c)).all()
        assert np.array_equal(bars, repeat["b"])
        same = groups.setdefault(item["group"], {})
        for previous in same.values():
            assert previous["turns"] == item["turns"] and previous["minor"] == item["minor"]
            assert not np.array_equal(previous["b"], bars)
        same[item["variant"]] = item
    assert len(groups) == 48 and all(len(v) == 4 for v in groups.values())
    assert any(not v["V0"]["turns"] for v in groups.values())
