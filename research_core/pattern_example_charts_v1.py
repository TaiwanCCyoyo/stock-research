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
from research_core.patterns.lei_v1.structure import Structure, StructureSet, find_structures
from research_core.patterns.scan_contract_v1 import Bars

LOGGER = logging.getLogger(__name__)
SEED = 20261105
PIVOT_K = 1.5
PIVOT_NEAR_RATIO = 1.0
CELL = (5, 3)  # the 2B grid cell drawn in the gallery: B->C within 5 bars, C->A within 3 bars
MAX_WINDOW = 240

# (type id, title, positive-set title)
TYPES: tuple[tuple[str, str], ...] = (
    ("LS_bottom", "老雷底部構造 LS（#172，不分前面走勢）"),
    (entry_rows.LS_ID, "老雷底部構造（先跌過）LS"),
    (entry_rows.LP_ID, "上升中繼底 LP（代理）"),
    ("LS_top", "老雷頂部構造 LS（頂）"),
    ("LW", "老雷 W 底 LW"),
    ("2B_bottom_strict", "老雷底部 2B・嚴格版（反彈 5 根內破底、3 根內站回）"),
    ("2B_bottom_loose", "老雷底部 2B・寬鬆版（反彈 5 根內破底、3 根內站回）"),
    ("2B_top", "老雷頂部 2B（5 根內創高、3 根內跌回；嚴格與寬鬆合併）"),
    ("SQ-W", "糾結突破・老王版 SQ-W"),
    ("SQ-L", "糾結突破・雷公版 SQ-L"),
    ("SQ-F", "糾結突破・民間版 SQ-F"),
    ("S13", "確認的前低（1.5 倍 ATR 轉折低點）S13"),
)
TYPE_IDS = tuple(t for t, _ in TYPES)
PROPOSAL_TYPES = frozenset({entry_rows.LS_ID, entry_rows.LP_ID})  # rows added to the mission by #180; detector rules still await chart confirmation
LINE_COLORS = {
    "SMA5": "#e07b00", "SMA10": "#b8860b", "SMA20": "#2f6fdb", "SMA60": "#7a3fc8", "SMA120": "#555555",
    "EMA20": "#3aa0c8", "EMA60": "#b04fa8", "EMA120": "#8a8a8a",
}  # fmt: skip
RULE_TEXT = {
    "too_small": "構造範圍不到 1.5 倍平均每日波動（ATR14）",
    "second_bottom_lower": "第二個底跌破了第一個底",
    "leg_too_short": "其中一段波段不到 6 根 K 線",
    "no_breakout_in_60": "第二個底確認後 60 個交易日內都沒有收盤突破頸線",
    "bc_window": "從反彈最高點到破前低超過 5 根 K 線，不夠「快」",
    "reclaim_window": "破前低後 3 根內沒有收盤站回前低之上",
    "b_is_structure": "反彈最高點已經形成頂部構造（嚴格版不接受）",
    "bounce_too_long": "反彈超過 8 根 K 線（寬鬆版不接受）",
    "rebound": "反彈不到 1.5 倍 ATR",
    "tight": "均線沒有擠得夠緊",
    "long_red": "不是夠長的紅 K（要漲 4% 以上且收在最高價附近）",
    "volume": "成交量沒有到前 20 日均量的 1.5 倍",
    "not_lowest_in_60": "構造低點不是前 60 個交易日的最低點（不是先跌過的底部）",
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
    t: int  # last drawn index: the confirmation / decision day
    start: int
    marks: tuple[Mark, ...]
    hlines: tuple[tuple[float, str], ...]
    lines: tuple[str, ...]
    caption: str
    failed_rule: str | None = None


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


def _structure_case(bars: Bars, code: str, s: Structure) -> Case:
    d = bars.dates
    bottom = s.side == "bottom"
    edge, other = ("low", "high") if bottom else ("high", "low")
    name = "底部" if bottom else "頂部"
    first = "創新低" if bottom else "創新高"
    caption = (
        f"{code} 在 {_d(d, s.z)} 收盤後，系統確認出一個{name}構造。價格先在 {_d(d, s.x)} {first}（{_px(s.level)}），"
        f"接著{'不再創新低' if bottom else '不再創新高'}，{_d(d, s.z)} 出現{'比前一根更高的高點' if bottom else '比前一根更低的低點'}。"
        f"構造範圍是 {s.size_atr:.1f} 倍平均每日波動（門檻 1.5 倍），夠大，所以成立。"
    )
    marks = (Mark(s.x, edge, "X"), Mark(s.y, edge, "Y"), Mark(s.z, other, "Z"))
    label = "構造低點" if bottom else "構造高點"
    return Case(f"LS_{s.side}", "pos", code, s.z, s.x - 12, marks, ((s.level, label),), (), caption)


def _entry_row_case(bars: Bars, code: str, s: Structure, event: dict[str, float | int | str | bool | None], subtype: str) -> Case:
    d = bars.dates
    low60 = float(event["low60"])  # type: ignore[arg-type]
    base = f"{code} 在 {_d(d, s.z)} 收盤後，系統確認出一個底部構造：價格在 {_d(d, s.x)} 創新低（{_px(s.level)}），之後不再創新低，{_d(d, s.z)} 出現更高的高點，構造範圍 {s.size_atr:.1f} 倍平均每日波動。"  # noqa: E501
    if subtype == entry_rows.LS_ID:
        tail = f"這個低點就是含它在內前 60 個交易日的最低點（{_px(low60)}），代表先跌過一段，所以算「底部構造（先跌過）」。"
    else:
        tail = f"但這個低點不是前 60 個交易日的最低點（那段最低 {_px(low60)}），而且確認日收盤在 60 日均線之上、60 日均線比 20 個交易日前高，是上升途中的回檔，所以算「上升中繼底」。"  # noqa: E501
    marks = (Mark(s.x, "low", "X"), Mark(s.y, "low", "Y"), Mark(s.z, "high", "Z"))
    return Case(subtype, "pos", code, s.z, min(s.x - 12, s.x - 60), marks, ((s.level, "構造低點"),), ("SMA60",), base + tail)


def _entry_row_miss_case(bars: Bars, code: str, subtype: str, details: dict[str, float | int | str | bool | None], day: int, rule: str) -> Case:
    d = bars.dates
    x, y, z = int(details["x"]), int(details["y"]), int(details["z"])  # type: ignore[arg-type]
    level, low60 = float(details["level"]), float(details["low60"])  # type: ignore[arg-type]
    if subtype == entry_rows.LS_ID:
        caption = f"{code} 在 {_d(d, day)} 確認一個底部構造（低點 {_d(d, x)}，{_px(level)}），但這不是前 60 個交易日的最低點（那段最低 {_px(low60)}），不算「先跌過」，所以系統不算底部構造（先跌過）。"  # noqa: E501
    else:
        caption = f"{code} 在 {_d(d, day)} 確認一個底部構造（低點 {_d(d, x)}，{_px(level)}，不是前 60 個交易日的最低點），但{RULE_TEXT[rule]}，所以系統不算上升中繼底。"  # noqa: E501
    marks = (Mark(x, "low", "X"), Mark(y, "low", "Y"), Mark(z, "high", "Z"))
    return Case(subtype, "neg", code, day, min(x - 12, x - 60), marks, ((level, "構造低點"),), ("SMA60",), caption, rule)


def _structure_miss_case(bars: Bars, code: str, side: str, details: dict[str, float | int | str | bool | None], day: int) -> Case:
    d = bars.dates
    bottom = side == "bottom"
    x, y, z = int(details["x"]), int(details["y"]), int(details["z"])  # type: ignore[arg-type]
    edge, other = ("low", "high") if bottom else ("high", "low")
    caption = (
        f"{code} 在 {_d(d, day)} 看起來像{'底部' if bottom else '頂部'}構造（{_d(d, x)} {'創新低' if bottom else '創新高'}，之後出現三根 K 線的形狀），"
        f"但構造範圍只有 {float(details['size_atr']):.1f} 倍平均每日波動，不到 1.5 倍，所以系統不算。"  # type: ignore[arg-type]
    )
    return Case(
        f"LS_{side}",
        "neg",
        code,
        day,
        x - 12,
        (Mark(x, edge, "X"), Mark(y, edge, "Y"), Mark(z, other, "Z")),
        ((float(str(details["level"])), "構造低點" if bottom else "構造高點"),),
        (),
        caption,
        "too_small",
    )  # type: ignore[arg-type]


def _lw_case(bars: Bars, code: str, details: dict[str, float | int | str | bool | None], day: int, polarity: str, rule: str | None) -> Case:
    d = bars.dates
    l1x, tx, l2x = int(details["l1_x"]), int(details["t_x"]), int(details["l2_x"])  # type: ignore[arg-type]
    neck = float(details["neckline"])  # type: ignore[arg-type]
    marks = (Mark(l1x, "low", "底1"), Mark(tx, "high", "頂"), Mark(l2x, "low", "底2"))
    hlines = ((neck, "頸線"), (float(details["l1_level"]), "底1低點"))  # type: ignore[arg-type]
    if polarity == "pos":
        caption = (
            f"{code} 在 {_d(d, day)} 收盤突破頸線 {_px(neck)}。前面依序有第一個底（{_d(d, l1x)}）、中間的頂（{_d(d, tx)}）和第二個底（{_d(d, l2x)}，"
            f"沒有低於第一個底 {_px(float(details['l1_level']))}），三段都是系統認可的構造，所以老雷 W 底成立。"  # type: ignore[arg-type]
        )
    else:
        caption = (
            f"{code} 在 {_d(d, day)} 前面已有「底、頂、底」的形狀（{_d(d, l1x)}、{_d(d, tx)}、{_d(d, l2x)}），但{RULE_TEXT[rule or '']}，所以系統不算 W 底。"
        )
    return Case("LW", polarity, code, day, l1x - 10, marks, hlines, ("SMA20", "SMA60"), caption, rule)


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
        cases.append(_structure_case(bars, code, s))
    for miss in ss.near_misses:
        cases.append(_structure_miss_case(bars, code, miss.subtype_id.removeprefix("LS_"), dict(miss.details), miss.decision_day))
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


def scan_pools(
    codes: Sequence[str],
    load: Callable[[Sequence[str]], dict[str, pd.DataFrame]],
    *,
    seed: int = SEED,
    pool_target: int = 40,
    chunk: int = 20,
    per_stock: int = 4,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[dict[tuple[str, str], list[Case]], dict[tuple[str, str], int], int, dict[str, float]]:
    """Go through `codes` in a seeded random order until every (type, polarity) pool is full.

    `load` returns the prepared rows (DatetimeIndex, OHLC, Quality, VolumeLots) of each code of
    a chunk on the common calendar. Returns (pools, hits seen per key in the scanned stocks, stocks scanned,
    median raw events per stock per year for each type, from the detector events only).
    """
    order = [codes[int(i)] for i in np.random.default_rng(seed).permutation(len(codes))]
    thin_rng = np.random.default_rng([seed, 1])
    keys = [(t, p) for t in TYPE_IDS for p in ("pos", "neg")]
    pools: dict[tuple[str, str], list[Case]] = {key: [] for key in keys}
    seen = dict.fromkeys(keys, 0)
    scanned = 0
    per_year: dict[str, list[float]] = {t: [] for t in TYPE_IDS}
    for begin in range(0, len(order), chunk):
        batch = order[begin : begin + chunk]
        prepared = load(batch)
        for code in batch:
            frame = detector_frame(code, prepared[code])
            cases = collect_cases(code, frame)
            years = (frame.index[-1] - frame.index[0]).days / 365.25
            counts = dict.fromkeys(TYPE_IDS, 0)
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
        if all(len(pools[key]) >= pool_target for key in keys):
            break
    return pools, seen, scanned, {t: float(np.median(v)) for t, v in per_year.items()}


def choose(pools: dict[tuple[str, str], list[Case]], per_type: int, seed: int = SEED) -> dict[tuple[str, str], list[Case]]:
    """`per_type` cases per (type, polarity), different stocks first; deterministic for a seed."""
    rng = np.random.default_rng(seed)
    chosen: dict[tuple[str, str], list[Case]] = {}
    for type_id in TYPE_IDS:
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
        f"<!doctype html><html lang='zh-Hant'><head><meta charset='utf-8'><title>定義卡例圖：老雷構造、W 底、2B、糾結突破、前低</title><style>{STYLE}</style></head><body>"  # noqa: E501
    ]
    parts.append("<h1>定義卡例圖（代理預設版）</h1>")
    stamp = "".join(f"<li>{html.escape(k)}：{html.escape(v)}</li>" for k, v in (meta or {}).items())
    follow = "、".join(html.escape(title) for t, title in TYPES if t not in PROPOSAL_TYPES)
    proposal = "、".join(html.escape(title) for t, title in TYPES if t in PROPOSAL_TYPES)
    parts.append(
        f"<div class='note'><ul>{stamp}<li>依已合併 #172 的定義：{follow}</li>"
        f"<li>提案（mission 已在 #180 列入這兩列，偵測規則仍待 owner 看圖確認）：{proposal}</li></ul></div>"
    )
    parts.append(
        "<p class='note'>怎麼看：每種型態有「系統認為成立」和「差一點、系統認為不成立」各 5 張。請只告訴我哪幾張<b>看起來不對</b>。"
        "每張圖都只畫到判斷當天（藍色虛線），不畫之後的走勢，也沒有看任何之後的漲跌結果。紅 K 是上漲、綠 K 是下跌。</p>"
    )
    rows = "".join(
        f"<tr><td><a href='#{t}'>{html.escape(title)}</a></td><td>{len(chosen.get((t, 'pos'), []))}</td><td>{len(chosen.get((t, 'neg'), []))}</td><td>{seen.get((t, 'pos'), 0)}</td><td>{seen.get((t, 'neg'), 0)}</td></tr>"  # noqa: E501
        for t, title in TYPES
    )
    parts.append(f"<table><tr><th>型態</th><th>成立圖</th><th>不成立圖</th><th>掃過的股票中成立筆數</th><th>掃過的股票中差一點筆數</th></tr>{rows}</table>")
    cache: dict[str, pd.DataFrame] = {}
    for type_id, title in TYPES:
        tag = "（提案，待看圖確認）" if type_id in PROPOSAL_TYPES else ""
        parts.append(f"<h2 id='{type_id}'>{html.escape(title)}{tag}</h2>")
        if rates is not None:
            parts.append(
                f"<p class='note'>出現頻率：掃描樣本中每檔每年中位數約 {rates[type_id]:.1f} 次（只算偵測器的成立事件、不含冷卻；不外推到全體股票）。</p>"
            )
        for polarity, heading in (("pos", "系統認為成立"), ("neg", "系統認為不成立（差一點）")):
            cases = chosen.get((type_id, polarity), [])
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
