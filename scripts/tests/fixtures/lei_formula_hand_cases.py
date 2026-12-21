"""Hand-made bars for `lei-formula-reference.v1`, with answers written from formulas.md before running.

Shared fixture: `scripts/tests/test_lei_measure_reference.py` checks the reference against it,
and `tasks/20261105-pattern-stops-high-multiples/evidence/lei-measure/measure.py` checks #177
against the same cases. Only numpy is imported, so both load it by path.

Every case starts with ``WARM`` flat bars (High 100.5, Low 99.5, Close 100), so ATR14 is exactly
1.0 there and stays 1.0 on a later bar whose true range is 1. ``atr_one`` lists the bars where
a case relies on that. The open of each bar is the previous close, clipped into the bar.
Indexes in ``expect`` are absolute bar positions.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import numpy as np

WARM = 70  # LS needs 60 sessions ending at X
W = WARM
FLAT = (100.5, 99.5, 100.0)

# The basic bottom structure: X new low, Y higher low and higher high, Z above Y's High.
X = (100.0, 99.0, 99.5)  # true range 1 against the 100 close, so ATR14 at X stays 1.0
Y = (100.2, 99.3, 100.0)
QUIET = (100.3, 99.9, 100.1)  # inside the Z bars below, so it is dropped


def _ohlc(bars: list[tuple[float, float, float]]) -> tuple[np.ndarray, ...]:
    h = np.array([b[0] for b in bars], float)
    lo = np.array([b[1] for b in bars], float)
    c = np.array([b[2] for b in bars], float)
    o = np.empty_like(c)
    o[0] = c[0]
    o[1:] = np.clip(c[:-1], lo[1:], h[1:])
    return o, h, lo, c


def _mirror(bars: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    return [(200 - lo, 200 - h, 200 - c) for h, lo, c in bars]


def _case(
    cid: str,
    checks: str,
    body: list[tuple[float, float, float]],
    expect: dict[str, Any],
    atr_one: tuple[int, ...] = (W,),
    mirror: bool = False,
    missing: tuple[int, ...] = (),
    warm: int = WARM,
) -> dict[str, Any]:
    bars = [FLAT] * warm + body
    if mirror:
        bars = _mirror(bars)
    quality = np.ones(len(bars), dtype=bool)
    quality[list(missing)] = False
    return {"id": cid, "checks": checks, "ohlc": _ohlc(bars), "quality": quality, "expect": expect, "atr_one": atr_one}


ALL_2B = [f"2B_bottom_{m}_bc{b}_ca{a}" for m in ("strict", "loose") for b in (3, 5, 10) for a in (2, 3, 5)]
ALL_2B_TOP = [c.replace("_bottom_", "_top_") for c in ALL_2B]


def _cells(day: int, keep: list[str], cells: list[str] = ALL_2B, prefix: str = "two_b") -> dict[str, list[int]]:
    return {f"{prefix}:{c}": ([day] if c in keep else []) for c in cells}


def _w_body(l2_low: float, breakout_close: float) -> list[tuple[float, float, float]]:
    down = [(float(lo) + 1, float(lo), float(lo) + 0.3) for lo in np.arange(99.0, 94.99, -0.5)]  # ends at X1 (Low 95)
    up = [(float(lo) + 1, float(lo), float(lo) + 0.7) for lo in np.arange(95.5, 99.01, 0.5)]  # up to the top bar (High 100)
    down2 = [(float(lo) + 1, float(lo), float(lo) + 0.3) for lo in np.arange(98.5, l2_low - 0.01, -0.5)]  # ends at X2
    up2 = [(float(lo) + 1, float(lo), float(lo) + 0.7) for lo in np.arange(l2_low + 0.5, 99.01, 0.5)]
    last = (100.4, 99.4, breakout_close)
    tail = [(100.6, 99.6, 100.3)]
    return [*down, *up, *down2, *up2, last, *tail]


def cases() -> Iterator[dict[str, Any]]:
    yield _case("S1", "basic bottom structure, size 1.6 ATR", [X, Y, (100.6, 99.6, 100.3), QUIET], {"bottoms": [(W, W + 2, 99.0)], "tops": [], "ls": [W + 2]})
    yield _case("S2", "too small: 1.4 ATR is not a structure", [X, Y, (100.4, 99.6, 100.3), QUIET], {"bottoms": []})
    yield _case("S3", "exactly 1.5 ATR counts", [X, Y, (100.5, 99.6, 100.3), QUIET], {"bottoms": [(W, W + 2, 99.0)]})
    yield _case("S4", "an inside bar between X and Y is dropped", [X, (99.9, 99.2, 99.6), Y, (100.6, 99.6, 100.3), QUIET], {"bottoms": [(W, W + 3, 99.0)]})
    yield _case(
        "S5",
        "two-bar extreme: the bar that jumps over X is Y, the third bar confirms",
        [X, (101.0, 99.4, 100.8), (101.2, 100.5, 101.0), (101.1, 100.6, 100.9)],
        {"bottoms": [(W, W + 2, 99.0)]},
    )
    yield _case(
        "S6",
        "equal High is not above Y; that bar becomes the new Y",
        [X, Y, (100.2, 99.25, 99.8), (100.6, 99.6, 100.3), QUIET],
        {"bottoms": [(W, W + 3, 99.0)]},
    )
    yield _case(
        "S7",
        "a lower low before Z ends X and starts a new X",
        [X, Y, (100.1, 98.8, 99.0), (100.3, 98.9, 100.0), (100.6, 99.9, 100.4), (100.5, 100.0, 100.3)],
        {"bottoms": [(W + 2, W + 4, 98.8)]},
    )
    yield _case(
        "S8",
        "equal Low keeps X alive and is not Y",
        [X, Y, (100.1, 99.0, 99.8), (100.6, 99.6, 100.3), QUIET],
        {"bottoms": [(W, W + 3, 99.0)]},
    )
    yield _case(
        "S9",
        "invalidation is the first close below the level; a close equal to it does not count",
        [X, Y, (100.6, 99.6, 100.3), (100.5, 99.7, 100.0), (100.1, 99.0, 99.0), (99.2, 98.7, 98.8)],
        {"bottoms": [(W, W + 2, 99.0)], f"invalid:{W + 2}": W + 5},
    )
    yield _case("T1", "top structure, mirror of S1", [X, Y, (100.6, 99.6, 100.3), QUIET], {"tops": [(W, W + 2, 101.0)], "bottoms": []}, mirror=True)
    base = [X, Y, (100.6, 99.6, 100.3)]
    yield _case(
        "B1",
        "2B: rebound 2 ATR, C breaks A two bars after B, reclaim the next day; all 18 cells",
        [*base, (101.0, 100.0, 100.8), (100.8, 99.8, 100.0), (100.0, 98.6, 98.8), (99.6, 98.7, 99.4), (99.5, 98.8, 99.2)],
        {**_cells(W + 6, ALL_2B)},
    )
    yield _case(
        "B2",
        "2B: reclaim on the third day after C, so the 2-day cells fail",
        [*base, (101.0, 100.0, 100.8), (100.8, 99.8, 100.0), (100.0, 98.6, 98.8), (99.0, 98.7, 98.9), (99.0, 98.8, 98.95), (99.3, 98.9, 99.2)],
        {**_cells(W + 8, [c for c in ALL_2B if not c.endswith("ca2")])},
    )
    yield _case(
        "B3",
        "2B: rebound after A's confirmation only 1.4 ATR (Z's own 1.6 does not count)",
        [*base, (100.4, 99.8, 100.2), (100.3, 99.7, 99.9), (99.9, 98.6, 98.8), (99.6, 98.7, 99.4)],
        {**_cells(W + 6, [])},
    )
    yield _case(
        "B4",
        "2B: rebound exactly 1.5 ATR counts, even from a bar inside Z",
        [*base, (100.5, 99.8, 100.2), (100.3, 99.5, 99.9), (99.9, 98.6, 98.8), (99.6, 98.7, 99.4), (99.5, 98.8, 99.2)],
        {**_cells(W + 6, ALL_2B)},
    )
    yield _case(
        "B5",
        "2B: a Low equal to A is not a break",
        [*base, (101.0, 100.0, 100.8), (100.8, 99.8, 100.0), (99.9, 99.0, 99.2), (99.6, 99.1, 99.4), (99.5, 99.2, 99.3)],
        {**_cells(W + 6, [])},
    )
    yield _case(
        "B6",
        "2B: a close equal to A is not a reclaim",
        [
            *base,
            (101.0, 100.0, 100.8),
            (100.8, 99.8, 100.0),
            (100.0, 98.6, 98.8),
            (99.2, 98.7, 99.0),
            (99.0, 98.7, 98.9),
            (99.0, 98.7, 98.9),
            (99.0, 98.7, 98.9),
            (99.0, 98.7, 98.9),
        ],
        {**_cells(W + 6, [])},
    )
    yield _case(
        "B7",
        "2B: C four bars after B (3-bar cells fail); a top structure between A and C fails strict",
        [
            *base,
            (101.0, 100.0, 100.8),
            (100.8, 99.8, 100.0),
            (100.4, 99.5, 99.8),
            (100.2, 99.2, 99.4),
            (99.5, 98.6, 98.8),
            (99.6, 98.7, 99.4),
            (99.5, 98.8, 99.2),
        ],
        {**_cells(W + 8, [c for c in ALL_2B if "_loose_" in c and "_bc3_" not in c])},
    )
    b1 = [*base, (101.0, 100.0, 100.8), (100.8, 99.8, 100.0), (100.0, 98.6, 98.8), (99.6, 98.7, 99.4), (99.5, 98.8, 99.2)]
    yield _case("B8", "top 2B: mirror of B1, all 18 top cells", b1, {**_cells(W + 6, ALL_2B_TOP, ALL_2B_TOP)}, mirror=True)
    yield _case(
        "B9",
        "2B: the bar after C is missing, so every cell is unknown on that bar and none is an event",
        [*base, (101.0, 100.0, 100.8), (100.8, 99.8, 100.0), (100.0, 98.6, 98.8), (99.6, 98.7, 99.0), (99.6, 98.7, 99.4), (99.5, 98.8, 99.2)],
        {**_cells(W + 7, []), **_cells(W + 6, ALL_2B, prefix="unknown2b")},
        missing=(W + 6,),
    )
    yield _case(
        "E1",
        "LS and LP are unknown when fewer than 60 sessions end at X",
        [X, Y, (100.6, 99.6, 100.3), QUIET],
        {"bottoms": [(40, 42, 99.0)], "ls": [], "lp": [], "rows_unknown": [("LP_uptrend_pullback", 42), ("LS_bottom_after_decline", 42)]},
        atr_one=(40,),
        warm=40,
    )
    w_ok = _w_body(96.0, 100.1)
    breakout = W + len(w_ok) - 2
    yield _case("W1", "W bottom: L1 95, neckline 100, L2 96, first close above 100", w_ok, {"lw": [breakout]}, atr_one=())
    yield _case("W2", "W bottom: second bottom below the first is not a W", _w_body(94.5, 100.1), {"lw": []}, atr_one=())
    w_eq = _w_body(96.0, 100.0)
    yield _case("W3", "W bottom: a close equal to the neckline is not a breakout; the next close above is", w_eq, {"lw": [W + len(w_eq) - 1]}, atr_one=())


def observe(view: dict[str, Any], key: str) -> Any:
    if key in ("bottoms", "tops"):
        return sorted((x, z, round(level, 6)) for x, _, z, level in view[key])
    if key.startswith("invalid:"):
        return view["invalid"].get(("bottom", int(key.split(":")[1])))
    if key.startswith("two_b:"):
        sid = key.split(":", 1)[1]
        return sorted(day for s, day in view["two_b"] if s == sid)
    if key.startswith("unknown2b:"):
        sid = key.split(":", 1)[1]
        return sorted(day for s, day in view["two_b_unknown"] if s == sid)
    return sorted(view[key])
