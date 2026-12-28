"""How long do the averages stay together before a squeezed bull alignment (W1)? Invented prices only.

W1 asks for one day of the ten before the alignment on which SMA5, SMA10, SMA20 and SMA60 lie within one ATR14 of
each other. Averages that only pass through each other meet that too. This runs the merged W1 rule on the first bull
alignments of random walks with calm and rough spells and prints on how many of the 20 sessions before the alignment
the averages were that close. No market data is read, and the counts here say nothing about real stocks.

Run: ``uv run python -m tasks.20261228-ma-squeeze-breakout.shape_check``
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research_core.ma_bull_terrain_v1 import w1

WALKS, SESSIONS, STEPS = 60, 2_500, 8
YEARLY_VOLATILITY = (0.25, 0.35, 0.50)
SPANS = (5, 10, 20, 60)
LOOK_BACK = 20
SEED = 20261228


def walk(rng: np.random.Generator, volatility: float) -> pd.DataFrame:
    """One invented stock whose volatility drifts between calm and rough: high, low, close."""
    daily, mood = volatility / np.sqrt(250), np.zeros(SESSIONS)
    for day in range(1, SESSIONS):
        mood[day] = 0.97 * mood[day - 1] + rng.normal(0, 0.12)
    moves = rng.standard_normal((SESSIONS, STEPS)) * (daily * np.exp(mood - mood.var() / 2))[:, None] / np.sqrt(STEPS)
    prices = 100 * np.exp(np.cumsum(moves.ravel())).reshape(SESSIONS, STEPS)
    return pd.DataFrame({"High": prices.max(axis=1), "Low": prices.min(axis=1), "Close": prices[:, -1]})


def main() -> None:
    rng = np.random.default_rng(SEED)
    for volatility in YEARLY_VOLATILITY:
        close_days: list[int] = []
        alignments = 0
        for _ in range(WALKS):
            frame = walk(rng, volatility)
            high, low, last = (frame[name].to_numpy() for name in ("High", "Low", "Close"))
            before = np.concatenate((last[:1], last[:-1]))
            reach = np.maximum(high, before) - np.minimum(low, before)
            atr = np.asarray(pd.Series(reach).ewm(alpha=1 / 14, adjust=False).mean(), dtype=np.float64)
            lines = [np.asarray(frame["Close"].rolling(span).mean(), dtype=np.float64) for span in SPANS]
            stack = np.vstack(lines)
            aligned = (stack[0] > stack[1]) & (stack[1] > stack[2]) & (stack[2] > stack[3])
            first = np.flatnonzero(aligned[1:] & ~aligned[:-1]) + 1
            close = (stack.max(axis=0) - stack.min(axis=0)) / atr <= 1
            kept = -LOOK_BACK
            for t0 in first[first >= max(SPANS) + LOOK_BACK]:
                if t0 - kept <= LOOK_BACK:  # the study's 20-session cooldown
                    continue
                kept = int(t0)
                alignments += 1
                if w1(lines, atr, kept):
                    close_days.append(int(close[kept - LOOK_BACK : kept].sum()))
        found = np.array(close_days)
        print(
            f"yearly volatility {volatility:.0%}: {len(found)} of {alignments} alignments squeezed; averages close on a median of {np.median(found):.0f} "
            f"of the {LOOK_BACK} sessions before, on 3 or fewer {(found <= 3).mean():.0%}, on 10 or more {(found >= 10).mean():.0%}"
        )


if __name__ == "__main__":
    main()
