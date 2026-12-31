"""Charts of counted 2Bs for a shape check, each ending on the day its wait ended; nothing later is drawn or told.

Which 2Bs are drawn is a fixed random draw per ending (`pick`), never a choice made after looking. Drawing is
`pattern_example_charts_v1.chart_svg`, which refuses to draw past the case's last day.
"""

from __future__ import annotations

import html
from collections.abc import Callable, Mapping
from typing import Any

import numpy as np
import pandas as pd

from research_core import lei_2b_followup_v1 as rules
from research_core.pattern_example_charts_v1 import STYLE, Case, Mark, chart_svg

SEED = 20261228
PER_ENDING = 5
LINES = ("SMA20", "SMA60")
HEADINGS: Mapping[str, str] = {
    rules.REACHED: "等到了：收盤剛站上月線、月線也轉上（圖畫到決定日）",
    rules.CANCELLED: "取消：先收盤跌破 C（圖畫到取消那天）",
    rules.EXPIRED: "過期：等滿 20 個交易日都沒等到（圖畫到第 20 天）",
    rules.UNKNOWN: "未知：等待中缺價，或月線算不出來（圖畫到那一天）",
}


def pick(episodes: pd.DataFrame, per_ending: int = PER_ENDING, seed: int = SEED) -> pd.DataFrame:
    """Up to `per_ending` 2Bs of every ending, drawn with a fixed seed from the table sorted by stock and day."""
    parts = []
    for number, kind in enumerate(rules.ENDINGS):
        part = episodes.loc[episodes["ending"].eq(kind)].sort_values(["code", "known"], kind="stable")
        rows = np.random.default_rng([seed, number]).permutation(len(part))[:per_ending]
        parts.append(part.iloc[np.sort(rows)])
    return pd.concat(parts, ignore_index=True)


def episode_case(episode: Mapping[str, Any], dates: pd.DatetimeIndex) -> Case:
    """One 2B, drawn from before A to the day its wait ended."""
    a, b, c, known, end = (int(episode[key]) for key in ("a_x", "b_x", "c_x", "known", "end_day"))
    if not a <= known <= end:
        raise ValueError("a wait cannot end before its 2B is known")
    kind, day = str(episode["ending"]), dates.strftime("%Y-%m-%d")
    told = {
        rules.REACHED: f"等了 {end - known} 個交易日，{day[end]} 收盤站上月線且月線轉上",
        rules.CANCELLED: f"{day[end]} 收盤跌破 C，取消",
        rules.EXPIRED: f"到 {day[end]} 都沒有等到，過期",
        rules.UNKNOWN: f"{day[end]} 判斷不了",
    }[kind]
    points = f"A {day[a]}（{float(episode['a_level']):.2f}）、C {day[c]}（{float(episode['c_price']):.2f}）"
    caption = f"{episode['code']}：{points}，2B 在 {day[known]} 收盤後可知；{told}。"
    marks = (Mark(a, "low", "A"), Mark(b, "high", "B"), Mark(c, "low", "C"), Mark(known, "high", "可知"))
    lines = ((float(episode["c_price"]), "C"),)
    return Case(rules.PATTERN, "pos" if kind == rules.REACHED else "neg", str(episode["code"]), end, a - 40, marks, lines, LINES, caption)


def control_case(control: Mapping[str, Any], dates: pd.DatetimeIndex) -> Case:
    """The nearest control of a drawn event on the same day, with its mapped stop line; the caption has its price, as a line off the plot is not drawn."""
    day = int(control["t0"])
    caption = (
        f"對照 {control['code']}，同一天 {dates.strftime('%Y-%m-%d')[day]} 收盤 {float(control['close']):.2f}；"
        f"換算停損線 {float(control['stop_price']):.2f}，也就是收盤 ×（1 − 事件的風險比例 {float(control['risk_share']):.2%}）。線超出圖的範圍時不會畫出來。"
    )
    return Case(rules.PATTERN, "neg", str(control["code"]), day, day - 99, (), ((float(control["stop_price"]), "換算停損"),), LINES, caption)


def render(episodes: pd.DataFrame, controls: pd.DataFrame, events: pd.DataFrame, frame_of: Callable[[str], pd.DataFrame], about: Mapping[str, str]) -> str:
    """One self-contained page: `pick(episodes)` by ending; a matched event is followed by its nearest control."""
    chosen = pick(episodes)
    matched = {(str(c), int(t)): int(e) for c, t, e in zip(events["code"], events["t0"], events["event"], strict=True) if e in set(controls["event"])}
    parts = [
        f"<!doctype html><html lang='zh-Hant'><head><meta charset='utf-8'><title>底部 2B 等均線：例圖</title><style>{STYLE}</style></head><body>",
        "<h1>底部 2B，等收盤站上月線且月線轉上：例圖</h1>",
        "<p class='note'>每張圖只畫到等待結束那天，之後的走勢沒有畫，也沒有看。例子是用固定亂數種子抽的，不是挑的。"
        "只用來看形狀和日期對不對，不能拿來判斷有沒有用。</p>",
        "<ul>" + "".join(f"<li>{html.escape(k)}：{html.escape(v)}</li>" for k, v in about.items()) + "</ul>",
    ]
    for kind in rules.ENDINGS:
        part = chosen.loc[chosen["ending"].eq(kind)]
        parts.append(f"<h2>{HEADINGS[kind]}（{len(part)} 張）</h2>")
        for episode in part.to_dict("records"):
            frame = frame_of(str(episode["code"]))
            dates = pd.DatetimeIndex(frame.index)
            cases = [episode_case(episode, dates)]
            event = matched.get((str(episode["code"]), int(episode["end_day"]))) if kind == rules.REACHED else None
            if event is not None:
                nearest = controls.loc[controls["event"].eq(event)].sort_values(["distance", "code"], kind="stable").iloc[0]
                cases.append(control_case(nearest.to_dict(), dates))
            for case in cases:
                svg = chart_svg(frame if case.code == episode["code"] else frame_of(case.code), case)
                parts.append(f"<figure class='{case.polarity}'>{svg}<figcaption>{html.escape(case.caption)}</figcaption></figure>")
    return "".join([*parts, "</body></html>"]) + "\n"
