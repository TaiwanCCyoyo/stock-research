"""Example charts for the chart-reviewed definition cards: positives and near misses.

Every chart is a daily candlestick that ends exactly on its decision day (the confirmation
day of a hit, or the day a near miss failed its one rule). Nothing after that day is read
for drawing, and no future-return or outcome label is read or computed anywhere here.

`collect_cases` turns one stock's detector output into `Case`s (same code path for hits and
near misses); `choose` samples them with a fixed seed; `render_html` writes one
self-contained HTML file with inline SVG and a plain-Chinese caption per chart.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.patterns import squeeze_v1
from research_core.patterns.indicator_frame_v1 import detector_frame
from research_core.patterns.lei_v1 import entry_rows, two_b, w_bottom
from research_core.patterns.lei_v1.structure import Candidate, Structure, StructureSet, find_structures
from research_core.patterns.scan_contract_v1 import Bars

LOGGER = logging.getLogger(__name__)
SEED = 20261105
PIVOT_K = 1.5
PIVOT_NEAR_RATIO = 1.0
CELL = (5, 3)  # the 2B grid cell drawn in the gallery: B->C within 5 bars, C->A within 3 bars
MAX_WINDOW = 240

# (type id, title)
TYPES: tuple[tuple[str, str], ...] = (
    ("LS_bottom", "底路標（老雷頂底構造）"),
    ("LS_top", "頂路標（老雷頂底構造）"),
    ("LS_bottom_scaled", "底路標・研究規模篩選（範圍至少 1.5 倍 ATR，代理）"),
    ("LS_after", "事後觀察：底路標確認後 20 日內失效，或沒被跌破"),
    (entry_rows.LS_ID, "60 日低點篩選的底路標 LS（代理）"),
    (entry_rows.LP_ID, "上升中繼底 LP（代理）"),
    ("LW", "W 底（組合型態：底、頂、底三個路標串成）"),
    ("LW_lower_second", "W 底・第二底較低（組合型態）"),
    ("2B_bottom_strict", "底部 2B・嚴格版（組合型態；反彈 5 根內破底、3 根內站回）"),
    ("2B_bottom_loose", "底部 2B・寬鬆版（組合型態；反彈 5 根內破底、3 根內站回）"),
    ("2B_bottom_near", "底部 2B・接近 A 未跌破的變形（組合型態；5 根內回到 A 附近）"),
    ("2B_top", "頂部 2B（組合型態；5 根內創高、3 根內跌回；嚴格與寬鬆合併）"),
    ("SQ-W", "糾結突破・老王版 SQ-W"),
    ("SQ-L", "糾結突破・雷公版 SQ-L"),
    ("SQ-F", "糾結突破・民間版 SQ-F"),
    ("S13", "確認的前低（1.5 倍 ATR 轉折低點）S13"),
)
TYPE_IDS = tuple(t for t, _ in TYPES)
PROPOSAL_TYPES = frozenset({entry_rows.LS_ID, entry_rows.LP_ID})  # rows added to the mission by #180; detector rules still await chart confirmation
POST_HOC_TYPES = frozenset({"LS_after"})  # drawn past the decision day, marked as after-the-fact observation
# (type, polarity) pools that no code path fills: `two_b.near_misses` lists near misses of the
# crossing case only, so the near-A variant has positives but never a "差一點" record. The scan's
# stop rule skips these pools (otherwise it can never stop early), and the page says the class is
# not produced instead of "none found in the scanned stocks".
NOT_PRODUCED: frozenset[tuple[str, str]] = frozenset({("2B_bottom_near", "neg")})
NOT_PRODUCED_NOTE = "這一類程式本來就不產生「差一點」的例子（2B 的差一點案例只對典型的跌破 A 版本列出），所以這裡沒有圖；不是市場上找不到。"
HELD_SESSIONS = 20
LANDMARK_NOTE = "頂/底路標（老雷頂底構造）是兩三根 K 線的局部轉折路標，之後可能被破壞、再重建，不代表大趨勢反轉。"
LINE_COLORS = {
    "SMA5": "#e07b00", "SMA10": "#b8860b", "SMA20": "#2f6fdb", "SMA60": "#7a3fc8", "SMA120": "#555555",
    "EMA20": "#3aa0c8", "EMA60": "#b04fa8", "EMA120": "#8a8a8a",
}  # fmt: skip
RULE_TEXT = {
    "too_small": "路標範圍不到 1.5 倍平均每日波動（ATR14），沒過研究規模篩選",
    "superseded": "候選還沒確認，下一根 K 線就再創新低（或同時突破前高前低），候選被取代",
    "held_20": "確認後 20 個交易日內都沒有被盤中跌破",
    "shares_bars": "兩個路標共用 K 線，中間不是完整波段",
    "undercut": "突破頸線前，價格跌破了兩個底中較低的那個",
    "no_breakout_in_60": "第二個底確認後 60 個交易日內都沒有收盤突破頸線",
    "bc_window": "從反彈最高點到破前低超過 5 根 K 線，不夠「快」",
    "reclaim_window": "破前低後 3 根內沒有收盤站回前低之上",
    "b_reverse_wave": "破底前，反彈已形成一個不和 A 共用 K 線的完整頂路標（反向波段），嚴格版不接受",
    "bounce_too_long": "反彈超過 8 根 K 線（寬鬆版不接受）",
    "rebound": "反彈不到 1.5 倍 ATR",
    "tight": "均線沒有擠得夠緊",
    "long_red": "不是夠長的紅 K（要漲 4% 以上且收在最高價附近）",
    "volume": "成交量沒有到前 20 日均量的 1.5 倍",
    "not_lowest_in_60": "路標低點不是前 60 個交易日的最低點，沒過 60 日低點篩選",
    "close_below_sma60": "確認日收盤在 60 日均線（SMA60）之下，不算上升趨勢",
    "sma60_not_rising": "60 日均線沒有比 20 個交易日前高，不算上升趨勢",
    "rebound_short": "低點之後的反彈不到 1.5 倍 ATR，價格就又創新低",
}


@dataclass(frozen=True)
class Mark:
    index: int
    side: str  # "low" or "high": which edge of the candle the label sits on
    label: str


@dataclass(frozen=True)
class Case:
    type_id: str
    polarity: str  # "pos" or "neg"
    code: str
    t: int  # last drawn index: the decision day, or the end of an after-the-fact observation
    start: int
    marks: tuple[Mark, ...]
    hlines: tuple[tuple[float, str], ...]
    lines: tuple[str, ...]
    caption: str
    failed_rule: str | None = None
    decided_at: int | None = None  # after-the-fact charts only: the decision day, earlier than `t`


@dataclass(frozen=True)
class NearPivot:
    extreme: int  # the low that was never confirmed
    rebound_at: int  # the bar with its highest rebound
    replaced_at: int  # the bar that undercut it: the decision day
    ratio: float  # best rebound in ATR units, 1.0 <= ratio < k


@dataclass(frozen=True)
class PivotReplay:
    lows: tuple[tuple[int, int], ...]  # (extreme index, confirmed_at)
    highs: tuple[tuple[int, int], ...]
    near_lows: tuple[NearPivot, ...]


def replay_pivots(high: NDArray[np.float64], low: NDArray[np.float64], atr: NDArray[np.float64], valid: NDArray[np.bool_], k: float = PIVOT_K) -> PivotReplay:
    """Replay of the shared ATR-pivot kernel (`derived_features._pivots`) for one `k`.

    The confirmed lists are asserted equal to the kernel's in the tests. A near miss is a low
    extreme replaced by a lower low after a rebound of 1.0 to k ATR (no kernel record exists).
    """
    lows: list[tuple[int, int]] = []
    highs: list[tuple[int, int]] = []
    near: list[NearPivot] = []
    mode, extreme, best, best_at = 0, 0, 0.0, -1
    for i in range(len(high)):
        if not valid[i]:
            mode = 0
            continue
        if not np.isfinite(atr[i]) or atr[i] <= 0:
            continue
        if mode == 0:
            mode, extreme = 1, i
            continue
        if mode == 1 and high[i] >= high[extreme]:
            extreme = i
        elif mode == -1 and low[i] <= low[extreme]:
            if best_at >= 0 and PIVOT_NEAR_RATIO <= best < k:
                near.append(NearPivot(extreme, best_at, i, best))
            extreme, best, best_at = i, 0.0, -1
        elif (mode == 1 and high[extreme] - low[i] >= k * atr[i]) or (mode == -1 and high[i] - low[extreme] >= k * atr[i]):
            (highs if mode == 1 else lows).append((extreme, i))
            mode, extreme, best, best_at = -mode, i, 0.0, -1
        elif mode == -1:
            ratio = float((high[i] - low[extreme]) / atr[i])
            if ratio > best:
                best, best_at = ratio, i
    return PivotReplay(tuple(lows), tuple(highs), tuple(near))


# ---------------------------------------------------------------------------------------------
# cases


def _d(dates: Sequence[str], i: int) -> str:
    return dates[i]


def _px(value: float) -> str:
    return f"{value:.2f}"


def _landmark_marks(s: Structure) -> tuple[Mark, ...]:
    edge, other = ("low", "high") if s.side == "bottom" else ("high", "low")
    return (Mark(s.x, edge, "極值/候選"), Mark(s.z, other, "確認"))


def _structure_case(bars: Bars, code: str, s: Structure, type_id: str) -> Case:
    d = bars.dates
    bottom = s.side == "bottom"
    name = "底路標" if bottom else "頂路標"
    first = "創新低" if bottom else "創新高"
    how = (
        f"{_d(d, s.x)} 是同時突破前一根高點和低點的極端 K 線，{_d(d, s.z)} {'往上' if bottom else '往下'}走，決定它是{name}"
        if s.kind == "outside_bar"
        else f"價格在 {_d(d, s.x)} {first}（{_px(s.level)}），{_d(d, s.z)} 的{'相對上一根保留 K 高點較高、低點不低於' if bottom else '相對上一根保留 K 低點較低、高點不高於'}"  # noqa: E501
    )
    size = f"範圍 {s.size_atr:.1f} 倍平均每日波動（ATR14）。" if np.isfinite(s.size_atr) else ""
    scaled = "有過 1.5 倍 ATR 的研究規模篩選（這是研究用的篩選，不是影片規定）。" if type_id.endswith("_scaled") else ""
    caption = f"{code} 在 {_d(d, s.z)} 收盤後確認一個{name}：{how}。{size}{scaled}{LANDMARK_NOTE}"
    label = "路標低點" if bottom else "路標高點"
    return Case(type_id, "pos", code, s.z, s.x - 12, _landmark_marks(s), ((s.level, label),), (), caption)


def _candidate_case(bars: Bars, code: str, cand: Candidate) -> Case:
    d = bars.dates
    bottom = cand.side == "bottom"
    edge = "low" if bottom else "high"
    caption = (
        f"{code} 在 {_d(d, cand.x)} {'創新低' if bottom else '創新高'}（{_px(cand.level)}），成為{'底' if bottom else '頂'}路標候選，"
        f"但 {_d(d, cand.cancelled_at)} 的 K 線{'又創新低' if bottom else '又創新高'}，候選還沒確認就被取代（候選日與取消日分開記錄，不回頭改寫）。{LANDMARK_NOTE}"  # noqa: E501
    )
    marks = (Mark(cand.x, edge, "候選"), Mark(cand.cancelled_at, edge, "取代"))
    return Case(f"LS_{cand.side}", "neg", code, cand.cancelled_at, cand.x - 12, marks, ((cand.level, "候選價"),), (), caption, "superseded")


def _after_case(bars: Bars, code: str, s: Structure) -> Case | None:
    """After-the-fact: a bottom landmark invalidated by a close within 20 sessions, or one not pierced in 20 sessions; no trend is inferred."""
    d = bars.dates
    n = len(bars)
    if s.invalid_at is not None and s.invalid_at <= s.z + HELD_SESSIONS:
        end = s.invalid_at
        marks = [*_landmark_marks(s)]
        if s.pierced_at is not None and s.pierced_at < end:
            marks.append(Mark(s.pierced_at, "low", "盤中破壞"))
            marks.append(Mark(end, "low", "收盤失效"))
            when = f"{_d(d, s.pierced_at)} 盤中跌破、{_d(d, end)} 收盤跌破（兩個日子分開記）"
        else:
            marks.append(Mark(end, "low", "盤中破壞＋收盤失效"))
            when = f"{_d(d, end)} 盤中和收盤都跌破"
        caption = (
            f"事後觀察圖：{code} 的底路標在 {_d(d, s.z)} 確認（低點 {_px(s.level)}），之後 {HELD_SESSIONS} 個交易日內{when}，路標失效。這裡只記錄路標失效，不判斷大趨勢方向。"  # noqa: E501
            f"確認當天不知道之後會被破壞；圖上判斷日之後的部分只供事後觀察。{LANDMARK_NOTE}"
        )
        return Case("LS_after", "pos", code, end, s.x - 12, tuple(marks), ((s.level, "路標低點"),), (), caption, None, s.z)
    end = s.z + HELD_SESSIONS
    if end >= n or (s.pierced_at is not None and s.pierced_at <= end) or not bars.complete(s.z, end):
        return None
    caption = (
        f"事後觀察圖：{code} 的底路標在 {_d(d, s.z)} 確認（低點 {_px(s.level)}），之後 {HELD_SESSIONS} 個交易日都沒有被盤中跌破。"
        f"確認當天不知道之後會不會被跌破；圖上判斷日之後的部分只供事後觀察。{LANDMARK_NOTE}"
    )
    return Case("LS_after", "neg", code, end, s.x - 12, _landmark_marks(s), ((s.level, "路標低點"),), (), caption, "held_20", s.z)


def _entry_row_case(bars: Bars, code: str, s: Structure, event: dict[str, float | int | str | bool | None], subtype: str) -> Case:
    d = bars.dates
    low60 = float(event["low60"])  # type: ignore[arg-type]
    base = f"{code} 在 {_d(d, s.z)} 收盤後確認一個底路標：價格在 {_d(d, s.x)} 創新低（{_px(s.level)}），{_d(d, s.z)} 相對上一根保留 K 高點較高、低點不低於，範圍 {s.size_atr:.1f} 倍平均每日波動。"  # noqa: E501
    if subtype == entry_rows.LS_ID:
        tail = f"這個低點就是含它在內前 60 個交易日的最低點（{_px(low60)}），所以列入 60 日低點篩選的底路標（代理；60 日最低不等於已證明前段跌過）。"
    else:
        tail = f"但這個低點不是前 60 個交易日的最低點（那段最低 {_px(low60)}），而且確認日收盤在 60 日均線之上、60 日均線比 20 個交易日前高，是上升途中的回檔，所以算「上升中繼底」。"  # noqa: E501
    return Case(subtype, "pos", code, s.z, min(s.x - 12, s.x - 60), _landmark_marks(s), ((s.level, "路標低點"),), ("SMA60",), base + tail)


def _entry_row_miss_case(bars: Bars, code: str, subtype: str, details: dict[str, float | int | str | bool | None], day: int, rule: str) -> Case:
    d = bars.dates
    x, z = int(details["x"]), int(details["z"])  # type: ignore[arg-type]
    level, low60 = float(details["level"]), float(details["low60"])  # type: ignore[arg-type]
    if subtype == entry_rows.LS_ID:
        caption = f"{code} 在 {_d(d, day)} 確認一個底路標（低點 {_d(d, x)}，{_px(level)}），但這不是前 60 個交易日的最低點（那段最低 {_px(low60)}），所以不在 60 日低點篩選的底路標這一欄。"  # noqa: E501
    else:
        caption = (
            f"{code} 在 {_d(d, day)} 確認一個底路標（低點 {_d(d, x)}，{_px(level)}，不是前 60 個交易日的最低點），但{RULE_TEXT[rule]}，所以系統不算上升中繼底。"  # noqa: E501
        )
    marks = (Mark(x, "low", "極值/候選"), Mark(z, "high", "確認"))
    return Case(subtype, "neg", code, day, min(x - 12, x - 60), marks, ((level, "路標低點"),), ("SMA60",), caption, rule)


def _structure_miss_case(bars: Bars, code: str, side: str, details: dict[str, float | int | str | bool | None], day: int) -> Case:
    d = bars.dates
    bottom = side == "bottom"
    x, z = int(details["x"]), int(details["z"])  # type: ignore[arg-type]
    edge, other = ("low", "high") if bottom else ("high", "low")
    caption = (
        f"{code} 在 {_d(d, day)} 確認一個{'底' if bottom else '頂'}路標（{_d(d, x)} {'創新低' if bottom else '創新高'}），原始路標成立；"
        f"但範圍只有 {float(details['size_atr']):.1f} 倍平均每日波動，不到研究用的 1.5 倍篩選，所以不在篩選後那一欄。"  # type: ignore[arg-type]
    )
    level = float(str(details["level"]))
    return Case(
        f"LS_{side}_scaled",
        "neg",
        code,
        day,
        x - 12,
        (Mark(x, edge, "極值/候選"), Mark(z, other, "確認")),
        ((level, "路標低點" if bottom else "路標高點"),),
        (),
        caption,
        "too_small",
    )  # noqa: E501


def _lw_case(bars: Bars, code: str, details: dict[str, float | int | str | bool | None], day: int, polarity: str, rule: str | None) -> Case:
    d = bars.dates
    l1x, tx, l2x = int(details["l1_x"]), int(details["t_x"]), int(details["l2_x"])  # type: ignore[arg-type]
    neck = float(details["neckline"])  # type: ignore[arg-type]
    type_id = "LW_lower_second" if details.get("second_lower") else "LW"
    marks = (Mark(l1x, "low", "底1"), Mark(tx, "high", "頂"), Mark(l2x, "low", "底2"))
    hlines = ((neck, "頸線"), (float(details["l1_level"]), "底1低點"))  # type: ignore[arg-type]
    if polarity == "pos":
        caption = (
            f"{code} 在 {_d(d, day)} 收盤突破頸線 {_px(neck)}。前面依序有第一個底路標（{_d(d, l1x)}）、中間的頂路標（{_d(d, tx)}）和第二個底路標（{_d(d, l2x)}，"  # noqa: E501
            f"{'比' if details.get('second_lower') else '不低於'}第一個底 {_px(float(details['l1_level']))}{'更低' if details.get('second_lower') else ''}），"  # type: ignore[arg-type]
            "相鄰兩個路標不共用 K 線，中間是完整波段，所以這個組合型態成立。60 日期限與收盤突破是研究代理。"
        )
    else:
        caption = (
            f"{code} 在 {_d(d, day)} 前面已有「底、頂、底」三個路標（{_d(d, l1x)}、{_d(d, tx)}、{_d(d, l2x)}），但{RULE_TEXT[rule or '']}，所以系統不算 W 底。"
        )
    return Case(type_id, polarity, code, day, l1x - 10, marks, hlines, ("SMA20", "SMA60"), caption, rule)


def _two_b_case(
    bars: Bars, code: str, side: str, mode: str, details: dict[str, float | int | str | bool | None], day: int, polarity: str, rule: str | None
) -> Case:
    d = bars.dates
    bottom = side == "bottom"
    ax, b, c = int(details["a_x"]), int(details["b"]), int(details["c"])  # type: ignore[arg-type]
    level = float(details["a_level"])  # type: ignore[arg-type]
    edge, other = ("low", "high") if bottom else ("high", "low")
    marks = (Mark(ax, edge, "A"), Mark(b, other, "B"), Mark(c, edge, "C"))
    version = "嚴格版" if mode == "strict" else "寬鬆版"
    if details.get("variant") == "near_a":
        caption = (
            f"{code} 在 {_d(d, day)} 收盤後成立（接近 A 的變形，{version}）。A 是 {_d(d, ax)} 的低點 {_px(level)}；反彈到 B（{_d(d, b)}）後，"
            f"{_d(d, c)} 回到 A 附近（{_px(float(details['c_price']))}）但沒有跌破，並形成底路標，{_d(d, day)} 確認。"  # type: ignore[arg-type]
        )
        return Case("2B_bottom_near", polarity, code, day, ax - 10, marks, ((level, "A"),), ("SMA20", "SMA60"), caption, rule)
    if polarity == "pos":
        caption = (
            f"{code} 在 {_d(d, day)} 收盤後成立（{version}）。A 是 {_d(d, ax)} 的{'低點' if bottom else '高點'} {_px(level)}；價格{'反彈' if bottom else '回檔'}到 B（{_d(d, b)}）後，"  # noqa: E501
            f"{_d(d, c)}（C）{'跌破' if bottom else '突破'} A，隨後在 {_d(d, day)} 收盤{'站回' if bottom else '跌回'} A 之{'上' if bottom else '下'}，像一次假{'跌破' if bottom else '突破'}。"  # noqa: E501
        )
    else:
        caption = f"{code} 在 {_d(d, day)} 差一點成為 2B（{version}）：A = {_d(d, ax)} 的{'低點' if bottom else '高點'} {_px(level)}，C 在 {_d(d, c)}，但{RULE_TEXT[rule or '']}，所以系統不算。"  # noqa: E501
    return Case(f"2B_{side}_{mode}" if bottom else "2B_top", polarity, code, day, ax - 10, marks, ((level, "A"),), ("SMA20", "SMA60"), caption, rule)


def _squeeze_case(bars: Bars, code: str, key: str, details: dict[str, float | int | str | bool | None], day: int, polarity: str, rule: str | None) -> Case:
    d = bars.dates
    spread = float(details["spread"]) * 100  # type: ignore[arg-type]
    gain = float(details["gain"]) * 100  # type: ignore[arg-type]
    ratio = details["volume_ratio"]
    lines = "、".join(squeeze_v1.line_names(key))
    facts = f"前 3 日均線最大差距 {spread:.1f}%、當日漲 {gain:.1f}%" + (
        f"、成交量是前 20 日均量的 {float(ratio):.1f} 倍" if key == "SQ-F" and ratio is not None else ""
    )  # type: ignore[arg-type]
    if polarity == "pos":
        caption = f"{code} 在 {_d(d, day)} 收盤突破 {lines} 的最高點，且前 3 日這些線都擠在一起（{facts}），符合條件，所以成立。"
    else:
        caption = f"{code} 在 {_d(d, day)} 收盤第一次突破 {lines} 的最高點（{facts}），但{RULE_TEXT[rule or '']}，所以系統不算。"
    return Case(key, polarity, code, day, day - 60, (), (), tuple(squeeze_v1.line_names(key)), caption, rule)


def _pivot_cases(bars: Bars, code: str, replay: PivotReplay) -> list[Case]:
    d = bars.dates
    cases: list[Case] = []
    for extreme, confirmed in replay.lows:
        caption = (
            f"{code} 的低點 {_d(d, extreme)}（{_px(float(bars.values('Low')[extreme]))}）在 {_d(d, confirmed)} 收盤後被確認為前低："
            f"低點之後的反彈已達 1.5 倍平均每日波動（ATR14）。這一天之前系統都還不知道它是前低。"
        )
        cases.append(
            Case(
                "S13",
                "pos",
                code,
                confirmed,
                extreme - 20,
                (Mark(extreme, "low", "前低"),),
                ((float(bars.values("Low")[extreme]), "前低"),),
                ("SMA20",),
                caption,
            )
        )
    for near in replay.near_lows:
        caption = (
            f"{code} 的低點 {_d(d, near.extreme)} 在反彈到 {_d(d, near.rebound_at)} 時，最多只反彈了 {near.ratio:.1f} 倍平均每日波動，不到 1.5 倍，"
            f"{_d(d, near.replaced_at)} 價格又創新低，所以這個低點沒有被確認為前低。"
        )
        cases.append(
            Case(
                "S13",
                "neg",
                code,
                near.replaced_at,
                near.extreme - 20,
                (Mark(near.extreme, "low", "未確認低點"), Mark(near.rebound_at, "high", "反彈最高")),
                (),
                ("SMA20",),
                caption,
                "rebound_short",
            )
        )
    return cases


def collect_cases(code: str, frame: pd.DataFrame) -> list[Case]:
    """Every positive and near-miss case of one stock, from the detectors' own records."""
    bars = Bars.from_frame(frame)
    ss: StructureSet = find_structures(bars)
    cases: list[Case] = []
    for s in (*ss.bottoms, *ss.tops):
        cases.append(_structure_case(bars, code, s, f"LS_{s.side}"))
    for s in ss.scaled("bottom"):
        cases.append(_structure_case(bars, code, s, "LS_bottom_scaled"))
    for cand in ss.cancelled:
        if cand.reason == "more_extreme":
            cases.append(_candidate_case(bars, code, cand))
    for miss in ss.near_misses:
        if miss.subtype_id == "LS_bottom_scaled":
            cases.append(_structure_miss_case(bars, code, "bottom", dict(miss.details), miss.decision_day))
    for s in ss.bottoms:
        after = _after_case(bars, code, s)
        if after is not None:
            cases.append(after)
    structure_at = {s.z: s for s in ss.bottoms}
    for event in entry_rows.scan(bars, ss).events:
        cases.append(_entry_row_case(bars, code, structure_at[event.t0], dict(event.details), event.subtype_id))
    for m in entry_rows.near_misses(bars, ss):
        cases.append(_entry_row_miss_case(bars, code, m.subtype_id, dict(m.details), m.decision_day, m.failed_rule))
    for event in w_bottom.scan(bars, ss).events:
        cases.append(_lw_case(bars, code, dict(event.details), event.t0, "pos", None))
    for m in w_bottom.near_misses(bars, ss):
        cases.append(_lw_case(bars, code, dict(m.details), m.decision_day, "neg", m.failed_rule))
    n_bc, n_ca = CELL
    for side in ("bottom", "top"):
        modes = ("strict", "loose")
        wanted = {two_b.subtype_id(side, mode, n_bc, n_ca): mode for mode in modes}
        seen_top: set[tuple[int, int]] = set()
        for event in two_b.scan(bars, side, ss).events:
            if side == "bottom" and event.subtype_id == two_b.near_subtype_id("bottom", "loose", n_bc):
                cases.append(_two_b_case(bars, code, side, "loose", dict(event.details), event.t0, "pos", None))
                continue
            if event.subtype_id in wanted:
                det = dict(event.details)
                if side == "top":
                    pair = (int(det["a_x"]), int(det["c"]))  # type: ignore[arg-type]
                    if pair in seen_top:
                        continue
                    seen_top.add(pair)
                cases.append(_two_b_case(bars, code, side, wanted[event.subtype_id], det, event.t0, "pos", None))
        for m in two_b.near_misses(bars, side, ss, n_bc=n_bc, n_ca=n_ca):
            cases.append(_two_b_case(bars, code, side, wanted[m.subtype_id], dict(m.details), m.decision_day, "neg", m.failed_rule))
    for key in squeeze_v1.VARIANTS:
        for event in squeeze_v1.scan(bars, key).events:
            cases.append(_squeeze_case(bars, code, key, dict(event.details), event.t0, "pos", None))
        for m in squeeze_v1.near_misses(bars, key):
            cases.append(_squeeze_case(bars, code, key, dict(m.details), m.decision_day, "neg", m.failed_rule))
    valid = np.array([bars.complete(i, i) for i in range(len(bars))], dtype=bool)
    replay = replay_pivots(bars.values("High"), bars.values("Low"), bars.values("ATR14"), valid)
    cases.extend(_pivot_cases(bars, code, replay))
    return cases


def thin(cases: Iterable[Case], rng: np.random.Generator, per_key: int) -> list[Case]:
    """At most `per_key` random cases per (type, polarity) of one stock, so no stock dominates a pool."""
    groups: dict[tuple[str, str], list[Case]] = {}
    for case in cases:
        groups.setdefault((case.type_id, case.polarity), []).append(case)
    kept: list[Case] = []
    for key in sorted(groups):
        members = groups[key]
        order = rng.permutation(len(members))[:per_key]
        kept.extend(members[int(i)] for i in sorted(order))
    return kept


def stop_keys() -> tuple[tuple[str, str], ...]:
    """The (type, polarity) pools the scan waits on: every pool except those in `NOT_PRODUCED`."""
    return tuple((t, p) for t in TYPE_IDS for p in ("pos", "neg") if (t, p) not in NOT_PRODUCED)


def scan_pools(
    codes: Sequence[str],
    load: Callable[[Sequence[str]], dict[str, pd.DataFrame]],
    *,
    seed: int = SEED,
    pool_target: int = 40,
    chunk: int = 20,
    per_stock: int = 4,
    progress: Callable[[int, int], None] | None = None,
    types: Sequence[str] = TYPE_IDS,
    wait_on: Sequence[tuple[str, str]] | None = None,
    collect: Callable[[str, pd.DataFrame], list[Case]] | None = None,
) -> tuple[dict[tuple[str, str], list[Case]], dict[tuple[str, str], int], int, dict[str, float]]:
    """Go through `codes` in a seeded random order until every pool in `stop_keys()` is full.

    The check runs after each chunk, so for a given seed, codes and chunk size the scanned stocks,
    and therefore the pools, are the same on every run.

    `load` returns the prepared rows (DatetimeIndex, OHLC, Quality, VolumeLots) of each code of
    a chunk on the common calendar. Returns (pools, hits seen per key in the scanned stocks, stocks scanned,
    median raw events per stock per year for each type, from the detector events only).

    `types`, `wait_on` and `collect` let another chart group reuse the same sampling; left out, they
    are this module's own types, `stop_keys()` and `collect_cases`.
    """
    order = [codes[int(i)] for i in np.random.default_rng(seed).permutation(len(codes))]
    thin_rng = np.random.default_rng([seed, 1])
    keys = [(t, p) for t in types for p in ("pos", "neg")]
    collect = collect_cases if collect is None else collect
    pools: dict[tuple[str, str], list[Case]] = {key: [] for key in keys}
    wait_on = stop_keys() if wait_on is None else wait_on
    seen = dict.fromkeys(keys, 0)
    scanned = 0
    per_year: dict[str, list[float]] = {t: [] for t in types}
    for begin in range(0, len(order), chunk):
        batch = order[begin : begin + chunk]
        prepared = load(batch)
        for code in batch:
            frame = detector_frame(code, prepared[code])
            cases = collect(code, frame)
            years = (frame.index[-1] - frame.index[0]).days / 365.25
            counts = dict.fromkeys(types, 0)
            for case in cases:
                if case.polarity == "pos":
                    counts[case.type_id] += 1
            for type_id, count in counts.items():
                per_year[type_id].append(count / years)
            for case in cases:
                seen[(case.type_id, case.polarity)] += 1
            for case in thin(cases, thin_rng, per_stock):
                pools[(case.type_id, case.polarity)].append(case)
            scanned += 1
        if progress is not None:
            progress(scanned, len(order))
        if all(len(pools[key]) >= pool_target for key in wait_on):
            break
    return pools, seen, scanned, {t: float(np.median(v)) for t, v in per_year.items()}


def choose(pools: dict[tuple[str, str], list[Case]], per_type: int, seed: int = SEED, types: Sequence[str] = TYPE_IDS) -> dict[tuple[str, str], list[Case]]:
    """`per_type` cases per (type, polarity), different stocks first; deterministic for a seed."""
    rng = np.random.default_rng(seed)
    chosen: dict[tuple[str, str], list[Case]] = {}
    for type_id in types:
        for polarity in ("pos", "neg"):
            pool = pools.get((type_id, polarity), [])
            order = [pool[int(i)] for i in rng.permutation(len(pool))]
            picked: list[Case] = []
            used: set[str] = set()
            for case in order:
                if case.code not in used and len(picked) < per_type:
                    picked.append(case)
                    used.add(case.code)
            picked.extend([c for c in order if c not in picked][: per_type - len(picked)])
            chosen[(type_id, polarity)] = picked
    return chosen


def synthetic_prepared(seed: int, n: int = 1600) -> pd.DataFrame:
    """A random walk with ranges, volume and three missing days, in the shape `detector_frame` reads.

    For a synthetic gallery when the shared prices are not reachable (for example in a cloud
    checkout); it carries no market information and its rates say nothing about real stocks.
    """
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    spread = rng.uniform(0.002, 0.03, n)
    high = close * (1 + spread * rng.uniform(0.2, 1, n))
    low = close * (1 - spread * rng.uniform(0.2, 1, n))
    open_ = low + (high - low) * rng.uniform(0.1, 0.9, n)
    frame = pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "VolumeLots": rng.uniform(500, 1500, n), "Quality": True},
        index=pd.date_range("2010-01-04", periods=n, freq="B"),
    )
    for position in rng.choice(np.arange(300, n - 5), size=3, replace=False):
        frame.iloc[position, frame.columns.get_loc("Quality")] = False
    return frame


# ---------------------------------------------------------------------------------------------
# drawing

WIDTH, HEIGHT, LEFT, RIGHT, TOP, BOTTOM_PAD = 760, 340, 8, 52, 24, 22
UP, DOWN = "#d6323f", "#1a9d6a"


def window_of(case: Case) -> tuple[int, int]:
    first = max(0, min(case.start, case.t - 99), case.t - MAX_WINDOW)
    return first, case.t


def chart_svg(frame: pd.DataFrame, case: Case) -> str:
    """Inline SVG candlestick chart ending exactly at `case.t`; asserts nothing later is drawn."""
    first, last = window_of(case)
    part = frame.iloc[first : last + 1]
    assert len(part) == last - first + 1 and part.index[-1] == frame.index[case.t]
    o, h, low, c = (part[name].to_numpy(dtype=float) for name in ("Open", "High", "Low", "Close"))
    names = [n for n in case.lines if n in part.columns]
    shown = [part[n].to_numpy(dtype=float) for n in names]
    finite = np.concatenate([h[np.isfinite(h)], low[np.isfinite(low)], *[v[np.isfinite(v)] for v in shown]])
    hi, lo = float(finite.max()), float(finite.min())
    pad = (hi - lo) * 0.06 or 1.0
    hi, lo = hi + pad, lo - pad
    n = len(part)
    step = (WIDTH - LEFT - RIGHT) / n

    def x(i: int) -> float:
        return LEFT + step * (i - first + 0.5)

    def y(price: float) -> float:
        return TOP + (hi - price) / (hi - lo) * (HEIGHT - TOP - BOTTOM_PAD)

    out = [f'<svg viewBox="0 0 {WIDTH} {HEIGHT}" width="100%" role="img" aria-label="{html.escape(case.code)} {part.index[-1].date()}">']
    out.append(f'<rect x="0" y="0" width="{WIDTH}" height="{HEIGHT}" fill="#fff" stroke="#e3e3e3"/>')
    for k in range(5):
        price = lo + (hi - lo) * k / 4
        out.append(
            f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(price):.1f}" y2="{y(price):.1f}" stroke="#f0f0f0"/><text x="{WIDTH - RIGHT + 4}" y="{y(price) + 3:.1f}" font-size="10" fill="#777">{price:.2f}</text>'  # noqa: E501
        )
    width = max(1.0, step * 0.62)
    for j in range(n):
        if not np.isfinite(c[j]):
            continue
        color = UP if c[j] >= o[j] else DOWN
        cx = x(first + j)
        top, bottom = y(max(o[j], c[j])), y(min(o[j], c[j]))
        out.append(f'<line x1="{cx:.1f}" x2="{cx:.1f}" y1="{y(h[j]):.1f}" y2="{y(low[j]):.1f}" stroke="{color}" stroke-width="1"/>')
        out.append(f'<rect x="{cx - width / 2:.1f}" y="{top:.1f}" width="{width:.1f}" height="{max(bottom - top, 0.8):.1f}" fill="{color}"/>')
    for name, values in zip(names, shown, strict=True):
        points = " ".join(f"{x(first + j):.1f},{y(v):.1f}" for j, v in enumerate(values) if np.isfinite(v))
        if points:
            out.append(f'<polyline points="{points}" fill="none" stroke="{LINE_COLORS.get(name, "#888")}" stroke-width="1.2"/>')
    for price, label in case.hlines:
        if lo < price < hi:
            out.append(
                f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(price):.1f}" y2="{y(price):.1f}" stroke="#555" stroke-dasharray="4 3"/><text x="{LEFT + 3}" y="{y(price) - 3:.1f}" font-size="10" fill="#444">{html.escape(label)} {price:.2f}</text>'  # noqa: E501
            )
    for mark in case.marks:
        if not first <= mark.index <= last:
            continue
        price = float(low[mark.index - first] if mark.side == "low" else h[mark.index - first])
        cy = y(price) + (12 if mark.side == "low" else -12)
        out.append(
            f'<circle cx="{x(mark.index):.1f}" cy="{y(price):.1f}" r="3.5" fill="none" stroke="#000" stroke-width="1.4"/><text x="{x(mark.index):.1f}" y="{cy:.1f}" font-size="11" text-anchor="middle" font-weight="bold">{html.escape(mark.label)}</text>'  # noqa: E501
        )
    if case.decided_at is not None and first <= case.decided_at < last:
        # an after-the-fact chart: the decision day is marked separately and the rest is labelled as later observation
        dx = x(case.decided_at)
        out.append(f'<rect x="{dx:.1f}" y="{TOP - 6}" width="{x(last) - dx:.1f}" height="{HEIGHT - BOTTOM_PAD - TOP + 6}" fill="#fff4e0" opacity="0.5"/>')
        out.append(f'<line x1="{dx:.1f}" x2="{dx:.1f}" y1="{TOP - 6}" y2="{HEIGHT - BOTTOM_PAD}" stroke="#1f6fe0" stroke-dasharray="3 3"/>')
        out.append(f'<text x="{dx - 4:.1f}" y="{TOP - 9}" font-size="10" text-anchor="end" fill="#1f6fe0">判斷日（當時只知道到此）</text>')
        out.append(f'<text x="{x(last) - 4:.1f}" y="{TOP + 6}" font-size="10" text-anchor="end" fill="#b05a00">事後觀察（圖畫到此）</text>')
    else:
        out.append(f'<line x1="{x(last):.1f}" x2="{x(last):.1f}" y1="{TOP - 6}" y2="{HEIGHT - BOTTOM_PAD}" stroke="#1f6fe0" stroke-dasharray="3 3"/>')
        out.append(f'<text x="{x(last) - 4:.1f}" y="{TOP - 9}" font-size="10" text-anchor="end" fill="#1f6fe0">判斷日（圖到此為止）</text>')
    for position, anchor in ((first, "start"), ((first + last) // 2, "middle"), (last, "end")):
        out.append(f'<text x="{x(position):.1f}" y="{HEIGHT - 6}" font-size="10" text-anchor="{anchor}" fill="#777">{str(frame.index[position])[:10]}</text>')
    legend_x = LEFT + 4
    for name in names:
        out.append(f'<text x="{legend_x}" y="14" font-size="10" fill="{LINE_COLORS.get(name, "#888")}">{name}</text>')
        legend_x += 54
    out.append("</svg>")
    return "".join(out)


STYLE = (
    "body{font-family:'Microsoft JhengHei','PingFang TC',sans-serif;margin:0 auto;max-width:1100px;padding:16px;color:#222;line-height:1.6}"
    "h1{font-size:22px}h2{font-size:18px;margin-top:36px;border-bottom:2px solid #ddd;padding-bottom:4px}h3{font-size:15px;margin:18px 0 6px}"
    "figure{margin:10px 0 18px;padding:8px;border:1px solid #e3e3e3;border-radius:6px}figcaption{font-size:13px;margin-top:4px}"
    ".neg{border-left:4px solid #b05a00}.pos{border-left:4px solid #1a9d6a}.rule{color:#a04000;font-weight:bold}"
    ".note{font-size:13px;color:#555;background:#f6f6f6;padding:8px 12px;border-radius:6px}table{border-collapse:collapse;font-size:13px}td,th{border:1px solid #ddd;padding:3px 8px}"  # noqa: E501
)


def render_html(
    chosen: dict[tuple[str, str], list[Case]],
    frames: Callable[[str], pd.DataFrame],
    summary: dict[str, object],
    seen: dict[tuple[str, str], int],
    rates: dict[str, float] | None = None,
    meta: dict[str, str] | None = None,
) -> str:
    """One self-contained HTML page: overview table first, then each type with its charts."""
    parts = [
        f"<!doctype html><html lang='zh-Hant'><head><meta charset='utf-8'><title>定義卡例圖：頂/底路標（老雷頂底構造）、W 底、2B、糾結突破、前低</title><style>{STYLE}</style></head><body>"  # noqa: E501
    ]
    parts.append("<h1>定義卡例圖（頂/底路標 v0.2）</h1>")
    stamp = "".join(f"<li>{html.escape(k)}：{html.escape(v)}</li>" for k, v in (meta or {}).items())
    follow = "、".join(html.escape(title) for t, title in TYPES if t not in PROPOSAL_TYPES)
    proposal = "、".join(html.escape(title) for t, title in TYPES if t in PROPOSAL_TYPES)
    parts.append(
        f"<div class='note'><ul>{stamp}<li>依已合併 #172 的定義：{follow}</li>"
        f"<li>提案（mission 已在 #180 列入這兩列，偵測規則仍待 owner 看圖確認）：{proposal}</li></ul></div>"
    )
    parts.append(
        "<p class='note'>怎麼看：每種型態有「系統認為成立」和「差一點、系統認為不成立」各 5 張。請只告訴我哪幾張<b>看起來不對</b>。"
        "每張圖都只畫到判斷當天（藍色虛線），不畫之後的走勢，也沒有看任何之後的漲跌結果；唯一的例外是標明「事後觀察」的那一區，"
        "它把判斷日之後的走勢畫出來（淡橘色底），只用來說明路標之後失效或沒被跌破，不是當天可知的資訊。紅 K 是上漲、綠 K 是下跌。</p>"
    )
    parts.append(
        f"<p class='note'>用語：{html.escape(LANDMARK_NOTE)}W 底、2B 是由路標組成的組合型態。圖上「極值/候選」是創新低（高）的那根，"
        "「確認」是第一次確認的那根；盤中跌破和收盤跌破分開標。1.5 倍 ATR、60 日、3/5/10 根、2/3/5 根等數字是研究代理，不是影片的規定。</p>"
    )

    def count(key: tuple[str, str], value: int) -> str:
        return "不產生" if key in NOT_PRODUCED else str(value)

    rows = "".join(
        f"<tr><td><a href='#{t}'>{html.escape(title)}</a></td><td>{count((t, 'pos'), len(chosen.get((t, 'pos'), [])))}</td><td>{count((t, 'neg'), len(chosen.get((t, 'neg'), [])))}</td><td>{count((t, 'pos'), seen.get((t, 'pos'), 0))}</td><td>{count((t, 'neg'), seen.get((t, 'neg'), 0))}</td></tr>"  # noqa: E501
        for t, title in TYPES
    )
    parts.append(f"<table><tr><th>型態</th><th>成立圖</th><th>不成立圖</th><th>掃過的股票中成立筆數</th><th>掃過的股票中差一點筆數</th></tr>{rows}</table>")
    cache: dict[str, pd.DataFrame] = {}
    for type_id, title in TYPES:
        tag = "（提案，待看圖確認）" if type_id in PROPOSAL_TYPES else "（事後觀察圖，畫到判斷日之後）" if type_id in POST_HOC_TYPES else ""
        parts.append(f"<h2 id='{type_id}'>{html.escape(title)}{tag}</h2>")
        if rates is not None:
            parts.append(
                f"<p class='note'>出現頻率：掃描樣本中每檔每年中位數約 {rates[type_id]:.1f} 次（只算偵測器的成立事件、不含冷卻；不外推到全體股票）。</p>"
            )
        headings = (
            (("pos", "20 日內收盤失效"), ("neg", "20 日內沒被跌破"))
            if type_id in POST_HOC_TYPES
            else (("pos", "系統認為成立"), ("neg", "候選未成立就被取代" if type_id in ("LS_bottom", "LS_top") else "系統認為不成立（差一點）"))
        )
        for polarity, heading in headings:
            cases = chosen.get((type_id, polarity), [])
            if (type_id, polarity) in NOT_PRODUCED:
                parts.append(f"<h3>{heading}（不產生）</h3><p class='note'>{html.escape(NOT_PRODUCED_NOTE)}</p>")
                continue
            parts.append(f"<h3>{heading}（{len(cases)} 張）</h3>")
            if not cases:
                parts.append("<p class='note'>這個類型在掃過的股票裡沒有找到案例。</p>")
            for number, case in enumerate(cases, 1):
                if case.code not in cache:
                    cache[case.code] = frames(case.code)
                rule = (
                    f" <span class='rule'>未過：{html.escape(RULE_TEXT.get(case.failed_rule or '', case.failed_rule or ''))}</span>" if case.failed_rule else ""
                )
                parts.append(
                    f"<figure class='{polarity}'>{chart_svg(cache[case.code], case)}<figcaption><b>{type_id} {heading[:6]} #{number}</b>　{html.escape(case.caption)}{rule}</figcaption></figure>"  # noqa: E501
                )
    notes = "".join(f"<li>{html.escape(str(k))}：{html.escape(str(v))}</li>" for k, v in summary.items())
    parts.append(f"<h2>這份圖是怎麼抽的</h2><ul>{notes}</ul></body></html>")
    return "".join(parts)
