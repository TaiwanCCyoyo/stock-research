"""Example page for the Lei v0.3 formulas: fixed hand-made examples first, then sampled charts.

Covers what card v0.3 adds: the M top, the source-faithful 2B (main version and near-A variant, both
sides) and what later closes did to a W or M neckline. Drawing, sampling and the no-later-bar rule come from
`pattern_example_charts_v1`; this module only turns detector records into cases and lays out the page.
No future-return or outcome label is read. The only charts drawn past the decision day are the
neckline ones, marked as after-the-fact observation.
"""

from __future__ import annotations

import html
from collections.abc import Callable

import pandas as pd

from research_core.pattern_example_charts_v1 import HELD_SESSIONS, RULE_TEXT, STYLE, Case, Mark, chart_svg
from research_core.patterns.lei_source_examples_v1 import Example, examples
from research_core.patterns.lei_v1 import m_top, two_b_source, w_bottom
from research_core.patterns.lei_v1.legs import Legs
from research_core.patterns.lei_v1.structure import find_structures
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent

Details = dict[str, float | int | str | bool | None]

TYPES: tuple[tuple[str, str], ...] = (
    ("LM", "M 頂：第二頂不高於第一頂"),
    ("LM_higher_second", "M 頂變形：第二頂較高"),
    ("2BS_bottom_main", "底部 2B・最接近原片的主版本"),
    ("2BS_top_main", "頂部 2B・最接近原片的主版本"),
    ("2BS_bottom_near", "底部 2B・接近 A 沒有跌破的變形"),
    ("2BS_top_near", "頂部 2B・接近 A 沒有突破的變形"),
    ("LW_after", "事後觀察：W 底突破後 20 日內收盤跌回頸線，或守住"),
    ("LM_after", "事後觀察：M 頂跌破後 20 日內收盤站回頸線，或沒有"),
)
TYPE_IDS = tuple(t for t, _ in TYPES)
WAIT_ON = tuple((t, p) for t in TYPE_IDS for p in ("pos", "neg"))
VERSION_TEXT = {"main": "主版本（≤1/3）", "amp5": "更小（≤1/5）", "time3": "時間也 ≤1/3", "accel": "前段加速"}
TEXT = {
    **RULE_TEXT,
    "undercut": "越過頸線之前，價格先越過了兩個底（頂）中較極端的那個",
    "no_breakout_in_60": "第二個底（頂）確認後 60 個交易日內，都沒有收盤越過頸線",
    "bc_window": "B 到 C 超過 5 根 K 線，不夠快",
    "reclaim_window": "首次越過 A 之後 3 根內，收盤沒有回到 A 的另一側",
    "c_not_landmark": "首次越過 A 之後 3 根內，C 自己的路標沒有確認",
    "b_reverse_wave": "C 之前，B 已形成不和 A 共用 K 線的反向路標或完整反向波段",
    "rebound": "A 到 B 不到 1.5 倍 ATR，不夠明顯",
    "no_prior_move": "A 之前沒有有效的前波段",
    "swing_too_large": "A 到 B 超過前段的三分之一，2B 不夠小",
    "neckline_held": "20 個交易日內收盤都沒有回到頸線另一側",
}


def _int(d: Details, key: str) -> int:
    return int(str(d[key]))


def _px(value: object) -> str:
    return f"{float(str(value)):.2f}"


def _m_case(bars: Bars, code: str, type_id: str, d: Details, day: int, rule: str | None) -> Case:
    dates = bars.dates
    h1, t, h2 = _int(d, "h1_x"), _int(d, "t_x"), _int(d, "h2_x")
    where = f"第一頂（{dates[h1]}）、中間的底（{dates[t]}）、第二頂（{dates[h2]}）"
    if rule is None:
        caption = f"{code} 在 {dates[day]} 收盤跌破頸線 {_px(d['neckline'])}。前面依序是{where}，相鄰路標不共用 K 線，中間是完整波段。收盤跌破與 60 日期限是研究代理；這只是量測形狀，不是放空訊號。"  # noqa: E501
    else:
        caption = f"{code} 在 {dates[day]} 已有{where}，但{TEXT[rule]}，所以不算 M 頂。"
    marks = (Mark(h1, "high", "頂1"), Mark(t, "low", "底"), Mark(h2, "high", "頂2"))
    lines = ((float(str(d["neckline"])), "頸線"), (float(str(d["h1_level"])), "頂1高點"))
    return Case(type_id, "pos" if rule is None else "neg", code, day, h1 - 10, marks, lines, ("SMA20", "SMA60"), caption, rule)


def _two_b_case(bars: Bars, code: str, side: str, type_id: str, d: Details, day: int, rule: str | None, versions: tuple[str, ...]) -> Case:
    dates = bars.dates
    bottom = side == "bottom"
    near, far = ("low", "high") if bottom else ("high", "low")
    a, b, c = _int(d, "a_x"), _int(d, "b"), _int(d, "c_x")
    marks = [Mark(a, near, "A"), Mark(b, far, "B"), Mark(c, near, "C")]
    first = ""
    if d["cross"] is not None and d["cross"] != c:
        marks.append(Mark(_int(d, "cross"), near, "首穿"))
        first = f"，首次越過 A 是 {dates[_int(d, 'cross')]}"
    start = a
    if d["prior_x"] is not None:
        start = _int(d, "prior_x")
        marks.append(Mark(start, far, "前段起點"))
        size = (
            f"前段從 {dates[start]}（{_px(d['prior_level'])}）到 A，共 {d['prior_sessions']} 個交易日；A 到 B 是它的 {float(str(d['swing_ratio'])):.0%}，"
            f"A 到 C 的時間是它的 {float(str(d['time_ratio'])):.0%}。"
        )
        if day - start > 240:
            size += "前段起點太早，沒有畫進圖裡。"
    else:
        size = ""  # the failed rule already says so
    turn = "A 附近但沒有越過" if d["variant"] == "near_a" else ("跌破 A" if bottom else "突破 A")
    body = f"A 是 {dates[a]} 的{'低點' if bottom else '高點'} {_px(d['a_level'])}，B 在 {dates[b]}，C 在 {dates[c]}（{turn}{first}）。{size}"
    if rule is None:
        also = f"也符合：{'、'.join(VERSION_TEXT[v] for v in versions if v != 'main')}。" if len(versions) > 1 else ""
        caption = f"{code} 在 {dates[day]} 收盤後成立。{body}{also}"
    else:
        caption = f"{code} 在 {dates[day]} 差一條規則：{TEXT[rule]}。{body}"
    return Case(
        type_id, "pos" if rule is None else "neg", code, day, start - 10, tuple(marks), ((float(str(d["a_level"])), "A"),), ("SMA20", "SMA60"), caption, rule
    )


def _after_case(bars: Bars, code: str, event: DetectorEvent, side: str) -> Case | None:
    module, name, back = (w_bottom, "W 底", "跌回頸線之下") if side == "bottom" else (m_top, "M 頂", "站回頸線之上")
    dates, state = bars.dates, module.after_breakout(bars, event)
    prefix = "LW" if side == "bottom" else "LM"
    day, end = event.t0, event.t0 + HELD_SESSIONS
    lead = f"事後觀察圖：{code} 的{name}在 {dates[day]} 成立（頸線 {_px(state.neckline)}），"
    tail = "成立當天不知道之後會怎樣；判斷日之後的部分只供觀察頸線，不是績效。"
    lines = ((state.neckline, "頸線"),)
    d: Details = dict(event.details)
    p, q, edge, other = ("l1", "l2", "low", "high") if side == "bottom" else ("h1", "h2", "high", "low")
    turns = (Mark(_int(d, f"{p}_x"), edge, "1"), Mark(_int(d, "t_x"), other, "中間"), Mark(_int(d, f"{q}_x"), edge, "2"))
    if state.failed_at is not None and state.failed_at <= end:
        at = state.failed_at
        marks = (*turns, Mark(at, edge, "頸線失效"))
        return Case(f"{prefix}_after", "pos", code, at, event.window_start - 10, marks, lines, (), f"{lead}{dates[at]} 收盤{back}。{tail}", None, day)
    if end >= len(bars) or not bars.complete(day, end):
        return None
    caption = f"{lead}之後 {HELD_SESSIONS} 個交易日收盤都沒有{back}。{tail}"
    return Case(f"{prefix}_after", "neg", code, end, event.window_start - 10, turns, lines, (), caption, "neckline_held", day)


def collect_cases(code: str, frame: pd.DataFrame) -> list[Case]:
    """Every positive and near-miss case of one stock for this group, from the detectors' own records."""
    bars = Bars.from_frame(frame)
    structures = find_structures(bars)
    legs = Legs(bars, structures)
    cases: list[Case] = []
    for event in m_top.scan(bars, structures, legs).events:
        cases.append(_m_case(bars, code, event.subtype_id, dict(event.details), event.t0, None))
        cases.extend(c for c in (_after_case(bars, code, event, "top"),) if c is not None)
    for miss in m_top.near_misses(bars, structures, legs):
        cases.append(_m_case(bars, code, miss.subtype_id, dict(miss.details), miss.decision_day, miss.failed_rule))
    for event in w_bottom.scan(bars, structures, legs).events:
        cases.extend(c for c in (_after_case(bars, code, event, "bottom"),) if c is not None)
    for side in ("bottom", "top"):
        scan = two_b_source.scan(bars, side, structures, legs)
        fired = {(e.subtype_id, e.t0, dict(e.details)["a_x"]) for e in scan.events}
        for event in scan.events:
            version = event.subtype_id.rsplit("_", 1)[1]
            if version not in ("main", "near"):
                continue
            d = dict(event.details)
            same = tuple(v for v in ("main", "amp5", "time3", "accel") if (two_b_source.subtype_id(side, v), event.t0, d["a_x"]) in fired)
            cases.append(_two_b_case(bars, code, side, event.subtype_id, d, event.t0, None, same))
        for miss in two_b_source.near_misses(bars, side, structures, legs):
            cases.append(_two_b_case(bars, code, side, miss.subtype_id, dict(miss.details), miss.decision_day, miss.failed_rule, ()))
    return cases


def _example_figure(example: Example) -> str:
    frame = example.frame()
    bars = Bars.from_frame(frame)
    structures = find_structures(bars)
    marks: tuple[Mark, ...] = ()
    lines: tuple[tuple[float, str], ...] = ()
    if example.family in ("W", "M"):
        module = w_bottom if example.family == "W" else m_top
        records = [*module.scan(bars, structures).events, *module.near_misses(bars, structures)]
    else:
        side = example.family.removeprefix("2B_")
        records = [*two_b_source.scan(bars, side, structures).events, *two_b_source.near_misses(bars, side, structures)]
    for record in records:
        if (record.t0 if isinstance(record, DetectorEvent) else record.decision_day) != example.day:
            continue
        d: Details = dict(record.details)
        if example.family in ("W", "M"):
            p, q, edge, other = ("l1", "l2", "low", "high") if example.family == "W" else ("h1", "h2", "high", "low")
            marks = (Mark(_int(d, f"{p}_x"), edge, "1"), Mark(_int(d, "t_x"), other, "頸線"), Mark(_int(d, f"{q}_x"), edge, "2"))
            lines = ((float(str(d["neckline"])), "頸線"),)
        else:
            case = _two_b_case(bars, example.name, example.family.removeprefix("2B_"), "", d, example.day, example.failed_rule, ())
            marks, lines = case.marks, case.hlines
        break
    on = [c for c, s in example.expected if s == 1]
    unsure = [c for c, s in example.expected if s == -1]
    answer = (
        f"成立：{'、'.join(on)}"
        if on
        else f"未知：{'、'.join(unsure)}"
        if unsure
        else f"不成立：{TEXT[example.failed_rule]}"
        if example.failed_rule
        else "不成立"
    )
    case = Case(example.name, "pos" if on else "neg", example.name, example.day, 0, marks, lines, (), "")
    kind = "pos" if on else "neg"
    return f"<figure class='{kind}'>{chart_svg(frame, case)}<figcaption><b>{html.escape(example.title)}</b>　{html.escape(answer)}</figcaption></figure>"


def render_html(
    chosen: dict[tuple[str, str], list[Case]],
    frames: Callable[[str], pd.DataFrame],
    summary: dict[str, object],
    seen: dict[tuple[str, str], int],
    rates: dict[str, float],
    meta: dict[str, str],
) -> str:
    """One self-contained page: how to read it, the fixed examples, then the sampled charts of each type."""
    title = "老雷 v0.3 例圖：M 頂、最接近原片的 2B、頸線失效"
    parts = [f"<!doctype html><html lang='zh-Hant'><head><meta charset='utf-8'><title>{title}</title><style>{STYLE}</style></head><body><h1>{title}</h1>"]
    parts.append("<div class='note'><ul>" + "".join(f"<li>{html.escape(k)}：{html.escape(v)}</li>" for k, v in meta.items()) + "</ul></div>")
    parts.append(
        "<p class='note'>每張圖只畫到判斷當天（藍色虛線）。唯一例外是標明「事後觀察」的頸線圖。圖上沒有任何漲跌績效。"
        "三件事分開看：路標是兩三根 K 線的局部轉折；W 底、M 頂的兩個底（頂）之間有完整波段；2B 的 A 和 C 之間沒有完整反向波段。"
        "1/3、1/5、1.5 倍 ATR、5 根、3 根、60 日都是研究代理，不是影片的規定。</p>"
    )
    rows = "".join(
        f"<tr><td><a href='#{t}'>{html.escape(name)}</a></td><td>{seen.get((t, 'pos'), 0)}</td><td>{seen.get((t, 'neg'), 0)}</td><td>{rates.get(t, 0.0):.1f}</td></tr>"  # noqa: E501
        for t, name in TYPES
    )
    parts.append(f"<table><tr><th>型態</th><th>掃過的成立筆數</th><th>差一點筆數</th><th>每檔每年中位數</th></tr>{rows}</table>")
    parts.append("<h2 id='fixed'>固定合成例（手畫，不是任何股票）</h2><p class='note'>這些例子在讀任何市場結果之前寫死，用來固定公式的答案。</p>")
    parts.extend(_example_figure(example) for example in examples())
    for type_id, name in TYPES:
        parts.append(f"<h2 id='{type_id}'>{html.escape(name)}</h2>")
        after = type_id.endswith("_after")
        for polarity, heading in (("pos", "頸線失效" if after else "成立"), ("neg", "20 日內守住" if after else "差一條規則，不成立")):
            cases = chosen.get((type_id, polarity), [])
            parts.append(f"<h3>{heading}（{len(cases)} 張）</h3>")
            if not cases:
                parts.append("<p class='note'>掃過的資料裡沒有找到案例。</p>")
            parts.extend(
                f"<figure class='{polarity}'>{chart_svg(frames(case.code), case)}"
                f"<figcaption><b>#{number}</b>　{html.escape(case.caption)}</figcaption></figure>"
                for number, case in enumerate(cases, 1)
            )
    notes = "".join(f"<li>{html.escape(str(k))}：{html.escape(str(v))}</li>" for k, v in summary.items())
    parts.append(f"<h2>這份圖是怎麼抽的</h2><ul>{notes}</ul></body></html>")
    return "".join(parts)
