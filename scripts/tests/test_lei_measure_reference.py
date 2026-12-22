"""The plain Lei formula statement answers every hand-made case as written in formulas.md.

Runs only the research-only reference (`research_core/patterns/lei_formula_reference_v1.py`)
and the shared hand-case fixture: the #177 comparison itself needs the pinned commits and is run
by ``tasks/20261105-pattern-stops-high-multiples/evidence/lei-measure/measure.py``.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pandas as pd

from research_core import technical_daily_v1
from research_core.patterns import lei_formula_reference_v1 as REF

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "lei_formula_hand_cases.py"


def _load(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("lei_formula_hand_cases", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


HAND = _load(FIXTURE)


def _view(o: np.ndarray, h: np.ndarray, lo: np.ndarray, c: np.ndarray, quality: np.ndarray) -> dict[str, object]:
    index = pd.bdate_range("2000-01-03", periods=len(c))
    prepared = pd.DataFrame({"Open": o, "High": h, "Low": lo, "Close": c, "Quality": quality, "VolumeLots": 1000.0}, index=index)
    daily, _ = technical_daily_v1.compute_technical("SYN", prepared)
    atr, sma60, sma240 = (daily[k].to_numpy(float) for k in ("ATR14", "SMA60", "SMA240"))
    view = REF.view(h, lo, c, atr, sma60, sma240, quality.astype(bool))
    view["atr"] = atr
    return view


def test_reference_answers_every_hand_case() -> None:
    for case in HAND.cases():
        o, h, lo, c = case["ohlc"]
        view = _view(o, h, lo, c, case["quality"])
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
