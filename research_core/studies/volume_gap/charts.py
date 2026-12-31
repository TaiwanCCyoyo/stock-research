"""A few events drawn as the count saw them, ending on their own day: closes, shares by price, the two zones and today's close."""

from __future__ import annotations

import html
from collections.abc import Callable, Mapping
from typing import Any

import numpy as np
import pandas as pd

from research_core.studies.volume_gap import rules
from research_core.studies.volume_gap.counts import GROUPS, with_thirds

SEED = 20261231
PER_KIND = 4
WIDTH, HEIGHT, LEFT, PRICE_WIDTH, TOP = 900, 330, 60, 600, 24
NAMES = {
    "emptiest": "最空的三分之一",
    "fullest": "最不空的三分之一",
    rules.LOWEST: "下面沒有大量區",
    rules.INSIDE: "已經掉進或穿過下一塊",
    rules.NEAR: "離下一塊不到兩天份波動",
}


def pick(events: pd.DataFrame) -> pd.DataFrame:
    """The same few of every kind for everyone: drawn by a fixed seed, never chosen."""
    usable = with_thirds(events)
    kinds = {GROUPS[g]: usable.loc[usable["group"].eq(g)] for g in (0, 2)}
    kinds |= {state: events.loc[events["state"].eq(state)] for state in (rules.LOWEST, rules.INSIDE, rules.NEAR)}
    rng = np.random.default_rng(SEED)
    drawn = []
    for kind, rows in kinds.items():
        ordered = rows.sort_values(["code", "t0"])
        take = np.sort(rng.choice(len(ordered), min(PER_KIND, len(ordered)), replace=False))
        drawn.append(ordered.iloc[take].assign(kind=kind))
    return pd.concat(drawn, ignore_index=True)


def chart(row: Mapping[str, Any], one: rules.Stock, calendar: pd.DatetimeIndex) -> str:
    """One event as an SVG figure; no row after the event is read."""
    day = int(row["t0"])
    profile = rules.profile_before(one, day)
    if profile is None:
        raise ValueError("a counted event has a profile")
    close = one.close[day - rules.WINDOW : day + 1]
    bottom, top = float(np.nanmin([profile.edges[0], np.nanmin(close)])), float(np.nanmax([profile.edges[-1], np.nanmax(close)]))

    def y(price: float) -> float:
        return TOP + (HEIGHT - 2 * TOP) * (top - price) / (top - bottom)

    shapes = []
    for low, high, color in (("upper_low", "upper_high", "#d9822b"), ("lower_low", "lower_high", "#2b7bd9")):
        if np.isfinite(row[low]):
            tall = y(row[low]) - y(row[high])
            shapes.append(f'<rect x="{LEFT}" y="{y(row[high]):.1f}" width="{WIDTH - LEFT}" height="{tall:.1f}" fill="{color}" opacity="0.15"/>')
    points = [f"{LEFT + PRICE_WIDTH * i / rules.WINDOW:.1f},{y(value):.1f}" for i, value in enumerate(close) if np.isfinite(value)]
    shapes.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="#333" stroke-width="1"/>')
    most = float(profile.volume.max())
    for band, volume in enumerate(profile.volume):
        upper, lower = y(float(profile.edges[band + 1])), y(float(profile.edges[band]))
        wide = (WIDTH - LEFT - PRICE_WIDTH - 20) * float(volume) / most
        shapes.append(f'<rect x="{LEFT + PRICE_WIDTH + 10}" y="{upper + 0.5:.1f}" width="{wide:.1f}" height="{lower - upper - 1:.1f}" fill="#777"/>')
    line = LEFT + PRICE_WIDTH + 10 + (WIDTH - LEFT - PRICE_WIDTH - 20) * float(profile.volume.mean()) / most
    shapes.append(f'<line x1="{line:.1f}" y1="{TOP}" x2="{line:.1f}" y2="{HEIGHT - TOP}" stroke="#777" stroke-dasharray="3 3"/>')
    shapes.append(f'<circle cx="{LEFT + PRICE_WIDTH}" cy="{y(row["close0"]):.1f}" r="4" fill="#c00"/>')
    shapes += [f'<text x="4" y="{y(price) + 4:.1f}" font-size="11">{price:.2f}</text>' for price in (bottom, top)]
    numbers = f"今天收盤 {row['close0']:.2f}；上面那塊 {row['upper_low']:.2f} 到 {row['upper_high']:.2f}"
    if np.isfinite(row["lower_high"]):
        numbers += f"；下面那塊 {row['lower_low']:.2f} 到 {row['lower_high']:.2f}；中間每格是平均的 {row['fill']:.2f} 倍"
    if np.isfinite(row["distance"]):
        numbers += f"；離下面那塊 {row['distance']:.1f} 天份波動"
    title = f"{html.escape(str(row['code']))}　{str(calendar[day])[:10]}　{NAMES[str(row['kind'])]}"
    return (
        f'<figure><figcaption><b>{title}</b><br>{numbers}</figcaption><svg viewBox="0 0 {WIDTH} {HEIGHT}" width="{WIDTH}" height="{HEIGHT}" role="img">'
        f"{''.join(shapes)}</svg></figure>"
    )


def render(events: pd.DataFrame, stock_of: Callable[[str], rules.Stock], calendar: pd.DatetimeIndex, about: Mapping[str, str]) -> str:
    drawn = pick(events)
    figures = [chart(row, stock_of(str(row["code"])), calendar) for row in drawn.to_dict("records")]
    facts = "；".join(f"{html.escape(name)} {html.escape(value)}" for name, value in about.items())
    guide = "左邊是前 750 個交易日的還原收盤價，紅點是跌破那天。右邊是每個價位的量，虛線是平均。橘色是剛跌破的大量區，藍色是緊接著的下一塊。圖只畫到跌破那天。"
    return (
        '<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>大量區之間多空：例圖</title>'
        "<style>body{font:15px/1.6 sans-serif;max-width:940px;margin:2em auto;padding:0 1em}figure{margin:2em 0}svg{max-width:100%;height:auto}</style>"
        f"<h1>大量區之間多空：例圖</h1><p>{guide}</p><p>{facts}</p>{''.join(figures)}</html>"
    )
