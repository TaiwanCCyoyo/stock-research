"""Fixed hand-made examples for the Lei v0.3 formulas: W bottom, M top and the source-faithful 2B.

These bars are drawn by hand to state what each formula should answer; they are no stock and say
nothing about markets. The size and pace limits of `lei_v1.two_b_source` were fixed on them
before any market result was read. Tests check every expected answer and the example page draws them.

ATR14 is set to 1.0 on every bar, so prices are also ATR units. A top example is its bottom
example turned upside down (`200 - price`), so both sides are held to the same answer.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from research_core.patterns.scan_contract_v1 import Bars

Row = tuple[float, float, float, float]  # Open, High, Low, Close
HALF = 0.2


@dataclass(frozen=True)
class Example:
    name: str
    title: str
    family: str  # "W", "M", "2B_bottom" or "2B_top"
    rows: tuple[Row, ...]
    day: int  # the day the expected states are read on
    expected: tuple[tuple[str, int], ...]  # column -> state on `day`; every other column is 0 on that day
    failed_rule: str | None = None  # near miss: the one rule that is false
    gaps: tuple[int, ...] = ()

    def frame(self) -> pd.DataFrame:
        frame = pd.DataFrame(
            list(self.rows), columns=pd.Index(["Open", "High", "Low", "Close"]), index=pd.date_range("2020-01-06", periods=len(self.rows), freq="B")
        )
        frame["Volume"], frame["ATR14"], frame["SMA240"] = 100.0, 1.0, np.nan
        for position in self.gaps:
            frame.iloc[position, :4] = np.nan
        return frame

    def bars(self) -> Bars:
        return Bars.from_frame(self.frame())


def path(*legs: tuple[float, float]) -> list[Row]:
    """Closes from the first point through (target, step) legs; High and Low are Close +/- 0.2."""
    closes = [legs[0][0]]
    for target, step in legs[1:]:
        start = closes[-1]
        count = max(1, round(abs(target - start) / step))
        closes += [start + (target - start) * k / count for k in range(1, count + 1)]
    return [(c, c + HALF, c - HALF, c) for c in closes]


def bar(low: float, close: float, high: float | None = None) -> Row:
    top = close + HALF if high is None else high
    return (close, top, low, close)


def upside_down(rows: Sequence[Row], pivot: float = 200.0) -> tuple[Row, ...]:
    return tuple((pivot - o, pivot - low, pivot - h, pivot - c) for o, h, low, c in rows)


# A decline from 100 to A = 60 that starts from a lower price (50), with small counter-rises on the way.
_SLOW_THEN_FAST = ((50, 0), (100, 5), (90, 0.5), (93, 1), (85, 1), (87, 1), (60, 3))
_FAST_THEN_SLOW = ((50, 0), (100, 5), (75, 5), (78, 1), (60, 1))


def _two_b(before: tuple[tuple[float, float], ...], bounce: float, tail: Sequence[Row], step: float = 2.0) -> tuple[Row, ...]:
    return (*path(*before, (60 + bounce, step)), *tail)


_TURN = (bar(58.0, 59.0, 63.0), bar(59.2, 63.5))  # C breaks A (59.8), the next bar closes back above it and confirms C's landmark


def _bottom_2b() -> list[Example]:
    def last(rows: tuple[Row, ...]) -> int:
        return len(rows) - 1

    fifth = _two_b(_SLOW_THEN_FAST, 7.5, _TURN)
    quarter = _two_b(_FAST_THEN_SLOW, 11.0, _TURN)
    slow = _two_b(((50, 0), (100, 5), (60, 4)), 8.0, _TURN, step=1.0)
    half = _two_b(_SLOW_THEN_FAST, 20.0, _TURN, step=4.0)
    chopped = _two_b(((50, 0), (100, 5), (70, 3), (90, 3), (60, 3)), 11.0, _TURN)
    dip = (*path((50, 0), (62.5, 1.25), (60, 1.25), (63.75, 1.25)), *_TURN)
    wave = _two_b(_SLOW_THEN_FAST, 7.5, (*path((66.5, 0), (62.5, 2)), *_TURN))
    late_c = _two_b(_SLOW_THEN_FAST, 7.5, (bar(58.0, 59.0, 63.0), bar(58.5, 61.0), bar(58.8, 61.2), bar(58.9, 61.3), bar(59.0, 63.5)))
    no_reclaim = _two_b(_SLOW_THEN_FAST, 7.5, (bar(58.0, 58.6, 59.7), bar(58.2, 59.0, 59.75), bar(58.4, 59.2, 59.9), bar(58.5, 59.3, 60.0), bar(59.0, 61.0)))
    near = _two_b(_SLOW_THEN_FAST, 7.5, (bar(60.1, 60.4, 63.0), bar(60.3, 63.5)))
    cut = half[10:]  # the same half-size 2B when the data starts at the top: a higher start may exist
    hole = _two_b(_SLOW_THEN_FAST, 7.5, (bar(58.0, 58.6, 63.0), bar(58.2, 59.0), bar(59.2, 61.5)))
    after = (bar(62.0, 64.0), bar(63.0, 65.0), bar(64.0, 66.0))
    peak = last(fifth) - 2  # B, the bar before C
    hidden_b = (*fifth, *after)
    extended = (*fifth[:-1], bar(55.0, 56.0, 60.0), fifth[-1])  # the bar after the first break goes lower still
    too_late = (*fifth[:-1], bar(56.0, 57.0, 62.0), bar(53.0, 54.0, 64.0), bar(54.0, 61.0), bar(55.0, 65.0))
    p = "2BS_bottom_"

    def every(state: int) -> tuple[tuple[str, int], ...]:
        return tuple((p + version, state) for version in ("main", "amp5", "time3", "accel"))

    c_late = last(late_c) - 1
    return [
        Example("2b_fifth", "2B 約前段五分之一，前段越跌越快", "2B_bottom", fifth, last(fifth), every(1)),
        Example("2b_quarter", "2B 約前段 28%，前段越跌越慢", "2B_bottom", quarter, last(quarter), ((p + "main", 1), (p + "time3", 1))),
        Example("2b_slow", "2B 幅度夠小，但花的時間不比前段短很多", "2B_bottom", slow, last(slow), ((p + "main", 1),)),
        Example("2b_half", "反彈有前段的一半，太大", "2B_bottom", half, last(half), (), "swing_too_large"),
        Example("2b_chopped", "前段中間已有一次大反彈，只算最後那一段", "2B_bottom", chopped, last(chopped), (), "swing_too_large"),
        Example("2b_no_prior", "A 只是上漲途中兩根 K 的小回檔，沒有有效前波段", "2B_bottom", dip, last(dip), (), "no_prior_move"),
        Example("2b_wave", "破底前反彈已走完一個完整反向波段（屬於 W 底那一類）", "2B_bottom", wave, last(wave), (), "b_reverse_wave"),
        Example("2b_late_c", "有站回，但 C 的底路標在 3 根內沒確認", "2B_bottom", late_c, c_late, (), "c_not_landmark"),
        Example("2b_no_reclaim", "C 的底路標有確認，但 3 根內沒有收盤站回 A", "2B_bottom", no_reclaim, last(no_reclaim) - 1, (), "reclaim_window"),
        Example("2b_extended", "跌破 A 後隔天還有更低的低點，C 是真正的低點那根", "2B_bottom", extended, last(extended), every(1)),
        Example("2b_extended_late", "一路創新低，C 的底路標沒在首次跌破後 3 根內確認", "2B_bottom", too_late, last(too_late) - 1, (), "c_not_landmark"),
        Example("2b_near", "接近 A、沒有跌破的變形", "2B_bottom", near, last(near), ((p + "near", 1),)),
        Example("2b_unknown_prior", "資料從前段高點才開始，無法證明前段不夠大", "2B_bottom", cut, last(cut), every(-1)),
        Example("2b_hidden_b", "B 那天缺資料，可能藏著更高的 B 或一個頂路標", "2B_bottom", hidden_b, last(fifth), every(-1), gaps=(peak,)),
        Example("2b_proven_gap", "反彈途中缺一天，但看得到的反彈已經太大，仍可證明不成立", "2B_bottom", half, last(half), (), gaps=(last(half) - 4,)),
        Example("2b_unknown_gap", "C 到站回之間缺一天資料", "2B_bottom", hole, last(hole) - 1, every(-1), gaps=(last(hole) - 1,)),
    ]  # fmt: skip


def _w() -> list[Example]:
    typical = tuple(path((112, 0), (100, 1), (110, 1), (102, 1), (112, 1)))
    lower = tuple(path((112, 0), (100, 1), (110, 1), (98, 1), (112, 1)))
    shared = tuple([*path((112, 0), (100, 1), (102, 1)), *(bar(c - HALF, c) for c in (101.5, 101.2, 100.9, 101.6, 102.3))])
    undercut = (*path((112, 0), (100, 1), (110, 1), (101, 1), (105, 1)), (100.0, 104.2, 99.5, 100.0), (110.5, 111.0, 100.5, 110.5))
    return [
        Example("w_typical", "W 底：第二底不低於第一底，收盤突破頸線", "W", typical, len(typical) - 2, (("LW", 1),)),
        Example("w_lower", "W 底變形：第二底較低", "W", lower, len(lower) - 2, (("LW_lower_second", 1),)),
        Example("w_shared", "底、頂路標共用 K，中間沒有完整波段", "W", shared, len(shared) - 1, (), "shares_bars"),
        Example("w_undercut", "突破頸線前又跌破兩個底", "W", undercut, len(undercut) - 1, (), "undercut"),
    ]


_TOP_NAMES = {
    "w_typical": ("m_typical", "M 頂：第二頂不高於第一頂，收盤跌破頸線"),
    "w_lower": ("m_higher", "M 頂變形：第二頂較高"),
    "w_shared": ("m_shared", "頂、底路標共用 K，中間沒有完整波段"),
    "w_undercut": ("m_overshoot", "跌破頸線前又突破兩個頂"),
    "2b_fifth": ("2b_top_fifth", "頂部 2B 約前段五分之一，前段越漲越快"),
    "2b_half": ("2b_top_half", "回檔有前段的一半，太大"),
    "2b_no_prior": ("2b_top_no_prior", "A 只是下跌途中兩根 K 的小反彈，沒有有效前波段"),
    "2b_extended": ("2b_top_extended", "突破 A 後隔天還有更高的高點，C 是真正的高點那根"),
    "2b_hidden_b": ("2b_top_hidden_b", "B 那天缺資料，可能藏著更低的 B 或一個底路標"),
    "2b_near": ("2b_top_near", "接近 A、沒有突破的變形"),
}


def _mirrored(example: Example) -> Example:
    name, title = _TOP_NAMES[example.name]
    columns = {"LW": "LM", "LW_lower_second": "LM_higher_second"}
    expected = tuple((columns.get(c, c.replace("_bottom_", "_top_")), v) for c, v in example.expected)
    family = {"W": "M", "2B_bottom": "2B_top"}[example.family]
    return Example(name, title, family, upside_down(example.rows), example.day, expected, example.failed_rule, example.gaps)


def examples() -> tuple[Example, ...]:
    bottoms = [*_w(), *_bottom_2b()]
    return (*bottoms, *(_mirrored(e) for e in bottoms if e.name in _TOP_NAMES))
