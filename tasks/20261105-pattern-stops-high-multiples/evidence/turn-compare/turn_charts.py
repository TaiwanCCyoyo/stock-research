"""Example charts for the turn-input comparison. Cases are drawn with a fixed seed, never by result.

``turns.html``: one chart per sampled true turn (or minor pullback) with three lanes under the
candles. Each lane marks, for one turn input at its delivered setting, the turn day (轉), the
first hint (示) and the confirmation (確) separately.

``patterns.html``: #177's own W-bottom and 2B example-chart renderer, unchanged, run on events
produced with each turn input swapped in.
"""

from __future__ import annotations

import html
import importlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

SEED = 20261219
LANES = (("lei", "#177 老雷構造（1.5 倍 ATR）"), ("two", "兩格基準（2 格）"), ("gen8", "第八代（4 格，提早或確認）"))
UP, DOWN = "#d9363e", "#1a9d6a"
W, PRICE_H, LANE_H, LEFT, RIGHT = 960, 260, 34, 8, 60
STYLE = (
    "body{font-family:'Microsoft JhengHei','PingFang TC',sans-serif;margin:0 auto;max-width:1000px;padding:16px;color:#222;line-height:1.6}"
    "figure{margin:10px 0 22px;padding:8px;border:1px solid #e3e3e3;border-radius:6px}figcaption{font-size:13px}"
    ".note{font-size:13px;color:#555;background:#f6f6f6;padding:8px 12px;border-radius:6px}h2{font-size:18px;margin-top:30px}"
)
SHAPE_TEXT = {"v": "V 形", "round": "圓弧", "double": "雙底（頂）", "false_break": "假跌破（突破）"}
CLASS_TEXT = {"early": "新段初期", "mid": "段中", "against": "逆向", "range": "盤整"}


def _sample(cases: list[dict[str, Any]], rng: np.random.Generator) -> list[tuple[int, int, int, str]]:
    """(case index, day, sign, kind): two true turns per shape and four minor pullbacks, normal noise only."""
    picks: list[tuple[int, int, int, str]] = []
    pool = [i for i, c in enumerate(cases) if c["variant"] == "normal"]
    for shape in SHAPE_TEXT:
        items = [
            (i, d, s, shape)
            for i in pool
            for d, s in cases[i]["turns"]
            if cases[i]["shapes"].get(d) == shape and cases[i]["start"] + 60 <= d <= cases[i]["end"] - 70
        ]
        for k in rng.choice(len(items), size=min(2, len(items)), replace=False):
            picks.append(items[int(k)])
    minors = [(i, d, s, "minor") for i in pool for d, s in cases[i]["minor"] if cases[i]["start"] + 60 <= d <= cases[i]["end"] - 70]
    for k in rng.choice(len(minors), size=4, replace=False):
        picks.append(minors[int(k)])
    return picks


def _turn_svg(case: dict[str, Any], day: int, sign: int, kind: str, signals: dict[str, list[Any]]) -> tuple[str, str]:
    b = case["b"]
    first, last = max(0, day - 60), min(b.shape[1] - 1, day + 70)
    o, h, lo, c = (b[k, first : last + 1] for k in range(4))
    top, bottom = float(h.max()), float(lo.min())
    pad = (top - bottom) * 0.05
    top, bottom = top + pad, bottom - pad
    n = last - first + 1
    step = (W - LEFT - RIGHT) / n
    height = PRICE_H + LANE_H * len(LANES) + 26

    def x(i: int) -> float:
        return LEFT + step * (i - first + 0.5)

    def y(p: float) -> float:
        return 18 + (top - p) / (top - bottom) * (PRICE_H - 24)

    out = [f'<svg viewBox="0 0 {W} {height}" width="100%" role="img"><rect width="{W}" height="{height}" fill="#fff"/>']
    for j in range(n):
        col = UP if c[j] >= o[j] else DOWN
        cx = x(first + j)
        out.append(f'<line x1="{cx:.1f}" x2="{cx:.1f}" y1="{y(h[j]):.1f}" y2="{y(lo[j]):.1f}" stroke="{col}"/>')
        y0, y1 = y(max(o[j], c[j])), y(min(o[j], c[j]))
        out.append(f'<rect x="{cx - step * 0.31:.1f}" y="{y0:.1f}" width="{step * 0.62:.1f}" height="{max(y1 - y0, 0.8):.1f}" fill="{col}"/>')
    label = "真轉折" if kind != "minor" else "小回吐起點"
    out.append(f'<line x1="{x(day):.1f}" x2="{x(day):.1f}" y1="12" y2="{height - 20}" stroke="#1f6fe0" stroke-dasharray="4 3"/>')
    out.append(f'<text x="{x(day) + 3:.1f}" y="12" font-size="11" fill="#1f6fe0">{label}（D）</text>')
    notes = []
    for k, (key, title) in enumerate(LANES):
        base = PRICE_H + LANE_H * k + 4
        out.append(f'<line x1="{LEFT}" x2="{W - RIGHT}" y1="{base + LANE_H / 2:.1f}" y2="{base + LANE_H / 2:.1f}" stroke="#eee"/>')
        out.append(f'<text x="{W - RIGHT + 4}" y="{base + LANE_H / 2 + 4:.1f}" font-size="9" fill="#555">{html.escape(title[:6])}</text>')
        near = [s for s in signals[key] if first <= s.peak <= last]
        best = min((s for s in near if s.sign == sign and abs(s.peak - day) <= 5 and s.decision >= day), key=lambda s: abs(s.peak - day), default=None)
        for s in near:
            strong = s is best
            color = "#000" if strong else "#bbb"
            mid = base + LANE_H / 2
            points = [(s.peak, "轉")] + ([(s.hint, "示")] if s.hint is not None else []) + ([(s.confirm, "確")] if s.confirm is not None else [])
            far = min(max(p for p, _ in points), last)
            out.append(f'<line x1="{x(s.peak):.1f}" x2="{x(far):.1f}" y1="{mid:.1f}" y2="{mid:.1f}" stroke="{color}" stroke-width="{1.6 if strong else 0.8}"/>')
            for p, ch in points:
                if p > last:
                    continue
                out.append(f'<circle cx="{x(p):.1f}" cy="{mid:.1f}" r="{3.2 if strong else 2}" fill="{color}"/>')
                if strong:
                    out.append(f'<text x="{x(p):.1f}" y="{mid - 6:.1f}" font-size="11" text-anchor="middle" font-weight="bold">{ch}</text>')
        if best is None:
            notes.append(f"{title}：±5 日內沒有同方向訊號" + ("（正確）" if kind == "minor" else "（漏掉）"))
        else:
            parts = [f"轉折 D{best.peak - day:+d}"]
            parts.append(f"首次提示 D{best.hint - day:+d}" if best.hint is not None else "沒有提示")
            parts.append(f"確認 D{best.confirm - day:+d}" if best.confirm is not None else "沒有確認（提示後落空）")
            notes.append(f"{title}：" + ("誤認為轉折，" if kind == "minor" else "") + "、".join(parts))
    footer = f"第 {first} 日至第 {last} 日（合成路徑）。灰色是窗內其他訊號，黑色是與 D 配對的那一個。"
    out.append(f'<text x="{LEFT}" y="{height - 6}" font-size="10" fill="#777">{footer}</text>')
    out.append("</svg>")
    return "".join(out), "；".join(notes)


def turns_page(cases: list[dict[str, Any]], results: list[dict[str, Any]], delivered: dict[str, float]) -> str:
    rng = np.random.default_rng(SEED)
    parts = [f"<!doctype html><html lang='zh-Hant'><head><meta charset='utf-8'><title>轉折輸入例圖</title><style>{STYLE}</style></head><body>"]
    parts.append("<h1>轉折輸入例圖：#177、兩格基準、第八代</h1>")
    parts.append(
        "<p class='note'>合成題組 fresh、雜訊版本 normal，依固定種子各抽兩個 V 形、圓弧、雙底（頂）、假跌破（突破）的主轉折，另抽四個小回吐起點。"
        "藍色虛線 D 是出題器事前標好的日子。下方三條線各是一個轉折輸入的交付設定：轉 = 它認定的轉折日，示 = 首次提示，確 = 確認。"
        "#177 構造與兩格基準沒有提示段。這是合成資料，不代表市場表現。</p>"
    )
    for n, (i, day, sign, kind) in enumerate(_sample(cases, rng), 1):
        case = cases[i]
        signals = {key: results[i]["signals"][key][delivered[key]] for key, _ in LANES}
        svg, note = _turn_svg(case, day, sign, kind, signals)
        what = (
            f"主轉折（{SHAPE_TEXT[kind]}，{'高點向下' if sign == 1 else '低點向上'}）"
            if kind != "minor"
            else f"小回吐起點（{'上升段的高點' if sign == 1 else '下跌段的低點'}，正確答案是不報轉折）"
        )
        parts.append(f"<figure>{svg}<figcaption><b>#{n} {html.escape(case['group'])} 第 {day} 日：{what}</b><br>{html.escape(note)}</figcaption></figure>")
    parts.append("</body></html>")
    return "".join(parts)


def patterns_page(
    cases: list[dict[str, Any]],
    results: list[dict[str, Any]],
    m: dict[str, Any],
    frame_of: Callable[[np.ndarray, dict[str, Any]], pd.DataFrame],
    classify: Callable[..., str],
) -> str:
    ex = importlib.import_module("research_core.pattern_example_charts_v1")
    rng = np.random.default_rng(SEED + 1)
    inputs = (("lei", "#177 原生構造"), ("two", "兩格基準轉成構造"), ("gen8", "第八代（提早或確認）轉成構造"), ("gen8c", "第八代只用確認轉成構造"))
    kinds = (("LW", "W 底"), ("2B_bottom_strict", "底部 2B 嚴格版（5 根內破底、3 根內站回）"))
    parts = [
        f"<!doctype html><html lang='zh-Hant'><head><meta charset='utf-8'><title>只換轉折輸入的 W 底與 2B 例圖</title><style>{ex.STYLE}</style></head><body>"
    ]
    parts.append("<h1>W 底、2B 規則不變，只換轉折輸入</h1>")
    parts.append(
        "<p class='note'>圖用 #177 的例圖畫法，只畫到事件日。每種輸入、每個型態依固定種子最多抽 2 張（合成題組 fresh）。"
        "「真」是出題器標好的最近一次主轉折低點。圖說最後一句是依事件日的潛在主方向分類：新段初期、段中、逆向或盤整。</p>"
    )
    frames: dict[int, pd.DataFrame] = {}
    for key, title in inputs:
        parts.append(f"<h2>{html.escape(title)}</h2>")
        for kind, name in kinds:
            pool = [(i, e) for i, r in enumerate(results) for e in r["patterns"][key][kind] if cases[i]["start"] <= e["day"] <= cases[i]["end"]]
            chosen = [pool[int(k)] for k in rng.choice(len(pool), size=min(2, len(pool)), replace=False)] if pool else []
            parts.append(f"<h3>{html.escape(name)}（全部 {len(pool)} 筆，抽 {len(chosen)} 張）</h3>")
            for i, e in chosen:
                case = cases[i]
                if i not in frames:
                    frames[i] = frame_of(case["b"], m)
                d, det = e["day"], e["details"]
                truth = [t for t, s in case["turns"] if s == -1 and t <= d]
                if kind == "LW":
                    marks = [ex.Mark(int(det["l1_x"]), "low", "底1"), ex.Mark(int(det["t_x"]), "high", "頂"), ex.Mark(int(det["l2_x"]), "low", "底2")]
                    hlines = ((float(det["neckline"]), "頸線"),)
                    start = int(det["l1_x"]) - 10
                else:
                    marks = [ex.Mark(int(det["a_x"]), "low", "A"), ex.Mark(int(det["b"]), "high", "B"), ex.Mark(int(det["c"]), "low", "C")]
                    hlines = ((float(det["a_level"]), "A"),)
                    start = int(det["a_x"]) - 10
                if truth:
                    marks.append(ex.Mark(truth[-1], "low", "真"))
                label = CLASS_TEXT[classify(case, d, 1)]
                when = f"最近一次主轉折低點在第 {truth[-1]} 日（事件前 {d - truth[-1]} 日）" if truth else "事件前沒有主轉折低點"
                caption = f"{case['group']}（{case['variant']}）第 {d} 日成立。{when}。分類：{label}。"
                chart = ex.Case(kind, "pos", case["group"], d, start, tuple(marks), hlines, ("SMA20", "SMA60"), caption)
                parts.append(f"<figure class='pos'>{ex.chart_svg(frames[i], chart)}<figcaption>{html.escape(caption)}</figcaption></figure>")
    parts.append("</body></html>")
    return "".join(parts)


def write_all(
    cases: list[dict[str, Any]],
    results: list[dict[str, Any]],
    out: Path,
    m: dict[str, Any],
    frame_of: Callable[..., pd.DataFrame],
    delivered: dict[str, float],
    classify: Callable[..., str],
) -> None:
    (out / "turns.html").write_text(turns_page(cases, results, delivered) + "\n", encoding="utf-8")
    (out / "patterns.html").write_text(patterns_page(cases, results, m, frame_of, classify) + "\n", encoding="utf-8")
