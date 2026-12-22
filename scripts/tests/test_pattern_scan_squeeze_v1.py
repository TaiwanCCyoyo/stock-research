"""Rule-by-rule contracts for the SQ-W, SQ-L and SQ-F breakout detectors (cards v0.1)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research_core.patterns import squeeze_v1
from research_core.patterns.scan_contract_v1 import Bars

T = 30  # breakout day


def frame(
    spread: float = 0.01,
    close: float = 104.5,
    open_: float = 100.0,
    high: float = 104.6,
    volume: float = 3000.0,
    previous_close: float = 100.0,
    lines: dict[str, float] | None = None,
) -> Bars:
    """Flat lines around 100 for 40 sessions; day T is the candidate breakout."""
    n = 40
    data = pd.DataFrame(index=pd.date_range("2010-01-04", periods=n, freq="B"))
    data["Open"], data["High"], data["Low"], data["Close"] = 100.0, 100.5, 99.5, 100.0
    data["Volume"] = 1000.0
    names = ("SMA5", "SMA10", "SMA20", "SMA60", "SMA120", "EMA20", "EMA60", "EMA120")
    for k, name in enumerate(names):
        data[name] = 100.0 * (1 + spread * k / (len(names) - 1)) if name in ("SMA20", "SMA60", "SMA120", "EMA20", "EMA60", "EMA120") else 100.0
    data["SMA5"], data["SMA10"], data["SMA20"], data["SMA60"] = 100.0, 100.0 * (1 + spread / 3), 100.0 * (1 + spread * 2 / 3), 100.0 * (1 + spread)
    for name, value in (lines or {}).items():
        data[name] = value
    data.loc[data.index[T - 1], "Close"] = previous_close
    row = data.index[T]
    data.loc[row, ["Open", "High", "Close"]] = [open_, high, close]
    data.loc[row, "Low"] = min(open_, close) - 0.1
    data.loc[row, "Volume"] = volume
    return Bars.from_frame(data)


def hits(bars: Bars, key: str) -> list[int]:
    return [event.t0 for event in squeeze_v1.scan(bars, key).events]


def misses(bars: Bars, key: str) -> set[str]:
    return {m.failed_rule for m in squeeze_v1.near_misses(bars, key)}


@pytest.mark.parametrize("key", ["SQ-W", "SQ-F"])
def test_tight_long_red_first_breakout_fires(key: str) -> None:
    bars = frame()
    assert hits(bars, key) == [T] and not misses(bars, key)
    event = squeeze_v1.scan(bars, key).events[0]
    assert event.window_start == T - 4 and dict(event.details)["breakout"] == T


def test_squeeze_w_needs_a_tight_cluster_but_tolerates_double_the_gap_as_a_near_miss() -> None:
    assert hits(frame(spread=0.03), "SQ-W") == [T]  # exactly 3% passes
    assert hits(frame(spread=0.031), "SQ-W") == [] and misses(frame(spread=0.031), "SQ-W") == {"tight"}
    assert not misses(frame(spread=0.07), "SQ-W")  # beyond twice the tolerance: not even a near miss


def test_long_red_needs_four_percent_and_a_close_near_the_high() -> None:
    assert not hits(frame(close=103.9, high=104.0), "SQ-W") and misses(frame(close=103.9, high=104.0), "SQ-W") == {"long_red"}
    assert not hits(frame(close=104.5, high=107.0), "SQ-W") and misses(frame(close=104.5, high=107.0), "SQ-W") == {"long_red"}
    assert not misses(frame(close=101.9, high=102.0), "SQ-W")  # under 2%: unrelated to this pattern


def test_only_the_first_breakout_counts() -> None:
    assert not hits(frame(previous_close=101.5), "SQ-W")  # t-1 close above the top line (100.0 * (1.01)) ...
    assert not hits(frame(close=100.5, high=100.6), "SQ-W")  # not above all lines


def test_sq_f_requires_one_and_a_half_times_the_prior_twenty_session_volume() -> None:
    assert hits(frame(volume=1500.0), "SQ-F") == [T]
    assert not hits(frame(volume=1499.0), "SQ-F") and misses(frame(volume=1499.0), "SQ-F") == {"volume"}
    assert not misses(frame(volume=900.0), "SQ-F")  # lighter than average: not a near miss
    assert hits(frame(volume=1.0), "SQ-W") == [T]  # SQ-W has no volume rule


def six(top: float, **extra: float) -> dict[str, float]:
    return {"SMA20": 100.0, "SMA60": top, "SMA120": 100.0, "EMA20": 100.0, "EMA60": 100.0, "EMA120": 100.0, **extra}


def test_sq_l_uses_six_lines_without_candle_or_volume_rules() -> None:
    kw = {"close": 110.0, "high": 110.0, "open_": 109.5, "volume": 1.0}
    assert hits(frame(lines=six(106.0), **kw), "SQ-L") == [T]  # (106 - 100) / 106 = 5.66% <= 6%
    wide = frame(lines=six(107.0), **kw)  # 6.54% > 6%
    assert not hits(wide, "SQ-L") and misses(wide, "SQ-L") == {"tight"}
    assert not misses(frame(lines=six(120.0), **kw), "SQ-L")  # 16.7% > twice the tolerance
    missing = frame(lines=six(106.0, EMA120=np.nan), **kw)  # EMA120 still warming up
    assert not hits(missing, "SQ-L") and not misses(missing, "SQ-L")


def test_a_missing_session_in_the_window_blocks_the_event() -> None:
    bars = frame()
    values = {name: bars.values(name).copy() for name in ("Open", "High", "Low", "Close", "Volume")}
    values["Close"][T - 2] = np.nan
    data = pd.DataFrame({**values, **{n: bars.values(n) for n in ("SMA5", "SMA10", "SMA20", "SMA60")}}, index=pd.date_range("2010-01-04", periods=40, freq="B"))
    assert not hits(Bars.from_frame(data), "SQ-W")
