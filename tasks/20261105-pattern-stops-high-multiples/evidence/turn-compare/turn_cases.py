"""Synthetic cases for the turn-input comparison, labelled by the generator before any model runs.

Suite ``fresh`` is a new generator written for this comparison. None of the compared turn
inputs (#177 Lei structure, the two-unit baseline, the eighth-generation early hint) was
designed or tuned on it. Suite ``transfer`` reuses the eighth-generation second generator's
private latent and noise functions with new seeds: its family was seen during that
generation's post-hoc analysis, so it is read as a secondary check only.

Marker convention follows the eighth generation: ``(day, sign)`` with ``sign = +1`` for a high
that turns down and ``-1`` for a low that turns up. ``turns`` are primary-direction changes,
``minor`` are pullback starts inside a leg (and swings inside a range). ``regime[t]`` is the
latent primary direction on day ``t`` (+1 up, -1 down, 0 range). Only ``b`` (open, high, low,
close rows) is model input; every other field stays on the scoring side.
"""

from __future__ import annotations

import hashlib
import importlib
import json
from collections.abc import Iterator
from typing import TypedDict

import numpy as np
from numpy.typing import NDArray

START = 320
LENGTH = 960
TAIL = 30  # markers and signal extremes after END - TAIL are not scored (no room to confirm)
FRESH_SEED = 20261219
TRANSFER_SEED = 20261220
PATHS = 60
SHAPES = ("v", "round", "double", "false_break")
NOISES: tuple[tuple[str, float, float, float], ...] = (
    # name, daily scale, error persistence, jump probability
    ("calm", 0.0030, 0.35, 0.000),
    ("normal", 0.0055, 0.60, 0.006),
    ("choppy", 0.0070, 0.85, 0.010),
    ("gappy", 0.0060, 0.55, 0.035),
)


class Case(TypedDict):
    suite: str
    group: str
    variant: str
    b: NDArray[np.float64]
    turns: list[tuple[int, int]]
    minor: list[tuple[int, int]]
    shapes: dict[int, str]
    regime: NDArray[np.int8]
    start: int
    end: int


def _segment(path: NDArray[np.float64], rng: np.random.Generator, a: int, b: int, u: float, v: float) -> None:
    """Monotone move from u at day a to v at day b with lumpy pacing."""
    width = b - a
    if width <= 0:
        return
    weights = rng.gamma(0.9, 1.0, width) * np.exp(np.interp(np.arange(width), np.linspace(0, width - 1, 4), rng.normal(0, 0.6, 4)))
    path[a + 1 : b + 1] = u + (v - u) * np.cumsum(weights) / weights.sum()


Knot = tuple[int, float]


def _knots_leg(rng: np.random.Generator, a: int, b: int, level: float, sign: int) -> tuple[list[tuple[Knot, Knot]], Knot]:
    """Trend leg from (a, level) moving `sign`, with 0-3 pullbacks: (start, trough) pairs and the end knot."""
    n = b - a
    total = rng.uniform(0.10, 0.32) * (n / 120) ** 0.7
    count = int(rng.integers(0, 4)) if n >= 70 else 0
    pairs: list[tuple[Knot, Knot]] = []
    if count:
        cuts = np.sort(rng.choice(np.arange(a + 22, b - 22), size=count, replace=False))
        kept: list[int] = []
        for c in (int(x) for x in cuts):
            if not kept or c - kept[-1] >= 28:
                kept.append(c)
        progress = level
        for c in kept:
            gained = total * (c - a) / n
            peak = level + sign * gained
            if sign * (peak - progress) < 0.02:
                peak = progress + sign * 0.02  # keep every pullback start a local extreme
            depth = abs(peak - progress) * rng.uniform(0.25, 0.65)
            span = int(rng.integers(5, 18))
            if c + span >= b - 8:
                break
            pairs.append(((c, peak), (c + span, peak - sign * depth)))
            progress = peak - sign * depth
    return pairs, (b, level + sign * total)


def _shape_knots(rng: np.random.Generator, day: int, level: float, sign: int, shape: str) -> tuple[list[tuple[int, float]], int]:
    """Knots right after a major extreme at (day, level); `sign` is the new direction (+1 up).

    Returns the extra knots and the first day the new leg may start from.
    """
    if shape == "double":
        bounce = int(rng.integers(8, 18))
        retest = bounce + int(rng.integers(8, 18))
        lift = rng.uniform(0.03, 0.07)
        hold = rng.uniform(0.003, 0.012)  # the retest stays short of the extreme
        return [(day + bounce, level + sign * lift), (day + retest, level + sign * hold)], day + retest
    return [], day


def _latent(rng: np.random.Generator, index: int) -> tuple[NDArray[np.float64], list[tuple[int, int]], list[tuple[int, int]], dict[int, str], NDArray[np.int8]]:
    path = np.empty(LENGTH)
    path[0] = np.log(rng.uniform(20, 300))
    turns: list[tuple[int, int]] = []
    minor: list[tuple[int, int]] = []
    shapes: dict[int, str] = {}
    regime = np.zeros(LENGTH, np.int8)
    kind = "range" if index < 6 else "trend" if index < 12 else "turns"
    knots: list[tuple[int, float]] = [(0, float(path[0]))]
    if kind == "range":
        day, level, sign = 0, float(path[0]), int(rng.choice((-1, 1)))
        width = rng.uniform(0.05, 0.10)
        base = level
        while day < LENGTH - 1:
            step = min(LENGTH - 1, day + int(rng.integers(14, 40)))
            target = base + sign * width * rng.uniform(0.4, 1.0)
            knots.append((step, target))
            if step < LENGTH - 1:
                minor.append((step, sign))
            day, sign = step, -sign
    else:
        count = 0 if kind == "trend" else int(rng.integers(1, 6))
        sign = int(rng.choice((-1, 1)))
        # Major turns fall inside the scored window, at least 55 days apart.
        days: list[int] = []
        if count:
            span = LENGTH - 1 - TAIL - 40 - START
            gaps = rng.dirichlet(np.ones(count + 1)) * span
            for d in (START + 20 + np.cumsum(gaps[:-1]).astype(int)).tolist():
                if not days or d - days[-1] >= 55:
                    days.append(int(d))
        edges = [0, *days, LENGTH - 1]
        level = float(path[0])
        cursor = 0
        for j in range(len(edges) - 1):
            a, b = max(cursor, edges[j]), edges[j + 1]
            regime[edges[j] : b + 1] = sign
            pairs, final = _knots_leg(rng, a, b, level, sign)
            if j < len(edges) - 2:
                # Shape the approach into the major extreme at b.
                shape = SHAPES[int(rng.integers(len(SHAPES)))]
                body: list[tuple[int, float]] = []
                prior = b - int(rng.integers(15, 36))
                if shape == "false_break" and prior < a + 8:
                    shape = "v"  # leg too short for a prior swing extreme
                end = final[1]
                cut = b - 12
                if shape == "round":
                    # Decelerate: most of the move done 60 % of the way, then a slow drift to the extreme.
                    mid = a + int(0.6 * (b - a))
                    cut = min(cut, mid - 6)
                    body.append((mid, level + 0.85 * (end - level)))
                elif shape == "false_break":
                    # A prior swing extreme ~15-35 days before, a bounce, then a small undercut at b.
                    cut = min(cut, prior - 8)
                    near = end - sign * rng.uniform(0.004, 0.012)
                    body.append((prior, near))
                    body.append((prior + int(rng.integers(4, (b - prior) // 2 + 1)), near - sign * rng.uniform(0.03, 0.06)))
                kept = [pair for pair in pairs if pair[1][0] < cut]  # a pullback keeps both knots or neither
                knots.extend(k for pair in kept for k in pair)
                minor.extend((pair[0][0], sign) for pair in kept)
                knots.extend(body)
                knots.append((b, end))
                turns.append((b, sign))
                shapes[b] = shape
                extra, cursor = _shape_knots(rng, b, end, -sign, shape)
                knots.extend(extra)
                level = extra[-1][1] if extra else end
                sign = -sign
            else:
                knots.extend(k for pair in pairs for k in pair)
                knots.append(final)
                minor.extend((pair[0][0], sign) for pair in pairs)
    knots.sort()
    clean: list[tuple[int, float]] = []
    for k in knots:
        if clean and k[0] <= clean[-1][0]:
            continue
        clean.append(k)
    for (a, u), (b, v) in zip(clean, clean[1:], strict=False):
        _segment(path, rng, a, b, u, v)
    turns = [m for m in turns if START <= m[0]]
    minor = [m for m in minor if START <= m[0] and m[0] not in shapes]
    return path, turns, minor, shapes, regime


def _observe(rng: np.random.Generator, path: NDArray[np.float64], scale: float, persistence: float, jump: float) -> NDArray[np.float64]:
    """Fat-tailed persistent close errors with two-state volatility, opens near the prior close."""
    n = len(path)
    state = np.zeros(n, int)
    for t in range(1, n):
        state[t] = state[t - 1] if rng.random() > 0.03 else 1 - state[t - 1]
    vol = scale * np.where(state == 1, 1.8, 1.0)
    shocks = rng.standard_t(4, n) / np.sqrt(2.0) * vol
    shocks += (rng.random(n) < jump) * rng.normal(0, 3.0, n) * vol
    errors = np.empty(n)
    e = 0.0
    for i in range(n):
        e = persistence * e + shocks[i]
        errors[i] = e
    close = path + errors
    previous = np.r_[close[0], close[:-1]]
    opening = previous + rng.normal(0, 0.45, n) * vol
    high = np.maximum(opening, close) + rng.gamma(1.6, 0.35, n) * vol
    low = np.minimum(opening, close) - rng.gamma(1.6, 0.35, n) * vol
    return np.exp(np.stack((opening, high, low, close)))


def fresh_cases() -> Iterator[Case]:
    """Main suite: 60 latent paths x 4 noise variants."""
    for index in range(PATHS):
        seeds = np.random.SeedSequence([FRESH_SEED, index]).spawn(1 + len(NOISES))
        path, turns, minor, shapes, regime = _latent(np.random.default_rng(seeds[0]), index)
        for seed, (variant, scale, persistence, jump) in zip(seeds[1:], NOISES, strict=True):
            yield Case(
                suite="fresh",
                group=f"fresh-{index:02d}",
                variant=variant,
                b=_observe(np.random.default_rng(seed), path, scale, persistence, jump),
                turns=list(turns),
                minor=list(minor),
                shapes=dict(shapes),
                regime=regime.copy(),
                start=START,
                end=LENGTH - 1,
            )


def transfer_cases() -> Iterator[Case]:
    """Secondary suite: eighth-generation second generator, new seeds (its family was seen)."""
    second = importlib.import_module("wave8_second")  # resolved from the pinned #196 tree on sys.path

    noises = (("quiet", 0.0024, 0.46, 0.004), ("active", 0.0052, 0.72, 0.010), ("persistent", 0.0067, 0.93, 0.014), ("jumpy", 0.0102, 0.78, 0.042))
    for index in range(48):
        seeds = np.random.SeedSequence([TRANSFER_SEED, index]).spawn(5)
        path, turns, minor = second._latent(np.random.default_rng(seeds[0]), index)
        regime = _regime_from_markers(len(path), turns, minor)
        for seed, (variant, scale, persistence, jump) in zip(seeds[1:], noises, strict=True):
            yield Case(
                suite="transfer",
                group=f"transfer-{index:02d}",
                variant=variant,
                b=second._observe(np.random.default_rng(seed), path, scale, persistence, jump),
                turns=list(turns),
                minor=list(minor),
                shapes={},
                regime=regime.copy(),
                start=second.START,
                end=len(path) - 1,
            )


def _regime_from_markers(n: int, turns: list[tuple[int, int]], minor: list[tuple[int, int]]) -> NDArray[np.int8]:
    """Direction before a +1 turn (a high) is up. Before the first marker it follows that marker."""
    regime = np.zeros(n, np.int8)
    first = turns[0][1] if turns else (minor[0][1] if minor else 0)
    cursor = 0
    sign = first
    for day, s in turns:
        regime[cursor : day + 1] = s
        cursor, sign = day + 1, -s
    regime[cursor:] = sign
    regime[:START] = 0
    return regime


def suites() -> dict[str, list[Case]]:
    return {"fresh": list(fresh_cases()), "transfer": list(transfer_cases())}


def digest(cases: list[Case]) -> str:
    """SHA-256 over inputs and labels, rounded to 1e-9, to show the case set was frozen."""
    h = hashlib.sha256()
    for c in cases:
        h.update(np.round(np.log(c["b"]), 9).tobytes())
        h.update(json.dumps([c["group"], c["variant"], c["turns"], c["minor"], sorted(c["shapes"].items()), c["start"], c["end"]]).encode())
        h.update(c["regime"].tobytes())
    return h.hexdigest()
