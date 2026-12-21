"""The plain Lei formula statement answers every hand-made case as written in formulas.md.

Runs only the reference and the hand cases: the #177 comparison itself needs the pinned
commits and is run by ``evidence/lei-measure/measure.py``.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pandas as pd

from research_core import technical_daily_v1

HERE = Path(__file__).resolve().parents[2] / "tasks/20261105-pattern-stops-high-multiples/evidence/lei-measure"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"lei_measure_{name}", HERE / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


REF = _load("reference")
HAND = _load("hand_cases")


def _view(o: np.ndarray, h: np.ndarray, lo: np.ndarray, c: np.ndarray) -> dict[str, object]:
    index = pd.bdate_range("2000-01-03", periods=len(c))
    prepared = pd.DataFrame({"Open": o, "High": h, "Low": lo, "Close": c, "Quality": True, "VolumeLots": 1000.0}, index=index)
    daily, _ = technical_daily_v1.compute_technical("SYN", prepared)
    atr = daily["ATR14"].to_numpy(float)
    sma60 = daily["SMA60"].to_numpy(float)
    valid = np.ones(len(c), dtype=bool)
    bots, tps = REF.bottoms(h, lo, atr, valid), REF.tops(h, lo, atr, valid)
    rank = REF.kept_rank(REF.kept_mask(h, lo, valid))
    kinds = {s.z: REF.ls_lp(s, lo, c, sma60, valid) for s in bots}
    return {
        "bottoms": {(s.x, s.y, s.z, s.level) for s in bots},
        "tops": {(s.x, s.y, s.z, s.level) for s in tps},
        "invalid": {("bottom", s.z): REF.first_close_beyond(c, s.z + 1, s.level, True) for s in bots},
        "ls": {z for z, k in kinds.items() if k == "LS"},
        "lp": {z for z, k in kinds.items() if k == "LP"},
        "two_b": REF.two_b_bottom_days(h, lo, c, atr, valid, bots, tps, rank),
        "lw": REF.w_bottom_days(lo, c, valid, bots, tps, rank),
        "atr": atr,
    }


def test_reference_answers_every_hand_case() -> None:
    for case in HAND.cases():
        view = _view(*case["ohlc"])
        atr = view["atr"]
        assert isinstance(atr, np.ndarray)
        assert all(abs(atr[i] - 1.0) < 1e-12 for i in case["atr_one"]), case["id"]
        for key, expected in case["expect"].items():
            assert HAND.observe(view, key) == expected, (case["id"], key)


def test_kept_mask_treats_equal_bounds_as_inside_and_restarts_after_a_gap() -> None:
    h = np.array([10.0, 10.0, 9.0, 11.0, 10.5])
    lo = np.array([9.0, 9.0, 9.5, 9.0, 9.8])
    valid = np.array([True, True, True, False, True])
    assert REF.kept_mask(h, lo, valid).tolist() == [True, False, False, False, True]
