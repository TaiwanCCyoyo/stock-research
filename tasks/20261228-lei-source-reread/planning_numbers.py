"""Planning numbers for the counting step, from invented data only: how many events F6 needs, and how often F4 finds controls.

Nothing here reads prices. Run (about a minute on four cores):

    PYTHONPATH=. uv run python tasks/20261228-lei-source-reread/planning_numbers.py

- `visible`: invented samples with 5 or 3 controls per event. Events fall in years as the finished study's matched 2Bs
  did (`WP1_YEARS`, already published counts), in months unevenly, and in stocks at random. Prints the variance
  inflation of `lei_2b_followup_power_v1` and the smallest visible difference per payoff shape.
- `matching`: random walks with a common market move, as many stocks a day as the real universe has eligible ones, put
  through the real counting code. Prints how the waits end and how many reached 2Bs find three controls. Real prices
  move differently, so this says whether the matching gate is likely to be tight, not what the count will be.
"""

from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor
from typing import Any

import numpy as np
import pandas as pd

from research_core import lei_2b_followup_counts_v1 as counts
from research_core import lei_2b_followup_power_v1 as power
from research_core import lei_2b_followup_v1 as rules
from research_core.lei_bottom_counts_v1 import Period

SEED = 20261228
WP1_YEARS = (196, 225, 117, 183, 201, 158, 117, 166, 166, 148, 178, 359, 160, 233, 289, 135)  # matched 2Bs of 2011..2026 in wp1.md
EVENTS = (1000, 1300, 1600, 1800, 2000, 3031)  # the last is what the finished study matched
STOCKS = 1270  # eligible stock-days / sessions of the finished count
SESSIONS = 760
CALENDAR = pd.bdate_range("2010-01-04", periods=SESSIONS)
WALKS = {"half of the daily move is the market's": (0.012, 0.012), "a fifth of it is": (0.008, 0.016)}


def invented_sample(rng: np.random.Generator, events: int, controls: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Events by year as published, months within a year by a skewed draw, 21 days a month; controls on the event's day."""
    years = rng.choice(16, events, p=np.array(WP1_YEARS) / sum(WP1_YEARS))
    month_share = rng.gamma(0.7, size=(16, 12))
    months = np.array([rng.choice(12, p=month_share[y] / month_share[y].sum()) for y in years])
    day = (years * 12 + months) * 21 + rng.integers(0, 21, events)
    matched = pd.DataFrame({"event": range(events), "code": rng.integers(0, 1900, events), "t0": day, "month": years * 100 + months, "year": years})
    rows = matched.loc[matched.index.repeat(controls)].reset_index(drop=True)
    rows["code"] = 2000 + rng.integers(0, 60, len(rows)) + 60 * (rows["t0"] % 30)  # about sixty candidates a day, so some are used twice
    return matched, rows.assign(weight=1.0 / controls)


def visible() -> list[dict[str, Any]]:
    out = []
    for controls in (5, 3):
        for events in EVENTS:
            found = power.visible_difference(*invented_sample(np.random.default_rng([SEED, events, controls]), events, controls))
            smallest = {name: round(value, 2) for name, value in found["smallest_visible"].items()}
            out.append({
                "controls": controls,
                "events": events,
                "inflation": round(found["inflation"], 2),
                "used": round(found["used_inflation"], 2),
                **smallest,
            })
    return out


def walk(seed: int, market: float, own: float) -> pd.DataFrame:
    rng, common = np.random.default_rng([SEED, seed]), np.random.default_rng([SEED, 0])
    close = 50 * np.exp(np.cumsum(common.normal(0, market, SESSIONS) + rng.normal(0, own, SESSIONS)))
    opened = close * np.exp(rng.normal(0, 0.005, SESSIONS))
    high = np.maximum(opened, close) * np.exp(np.abs(rng.normal(0, 0.005, SESSIONS)))
    low = np.minimum(opened, close) * np.exp(-np.abs(rng.normal(0, 0.005, SESSIONS)))
    lots = 1000.0 * np.exp(rng.normal(0, 1.5)) * (2 + rng.random(SESSIONS))
    return pd.DataFrame({"Open": opened, "High": high, "Low": low, "Close": close, "VolumeLots": lots, "RawClose": close, "Quality": True}, index=CALENDAR)


def one_walk(job: tuple[int, float, float]) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    number, market, own = job
    industry = "半導體業" if number % 2 else "食品工業"
    return counts.stock_rows(f"{number:04d}", walk(number, market, own), industry=industry, period=Period.of(CALENDAR))


def matching(pool: ProcessPoolExecutor, market: float, own: float) -> dict[str, Any]:
    results = list(pool.map(one_walk, [(number, market, own) for number in range(1, STOCKS + 1)], chunksize=20))
    episodes = pd.concat([episodes for _, episodes, _ in results], ignore_index=True)
    days = list(episodes.loc[episodes["ending"].eq(rules.REACHED), "end_day"].unique())
    panel = pd.concat([days_table.loc[days_table["t"].isin(days)] for days_table, _, _ in results], ignore_index=True)
    months = np.asarray(CALENDAR.strftime("%Y%m"), dtype=np.int64)
    events, _ = counts.match(counts.ranked_days(panel), episodes, months)
    wider, _ = counts.match(counts.ranked_days(panel.assign(electronics=1)), episodes, months)
    return {
        "endings": episodes["ending"].value_counts().to_dict(),
        "candidates": events["candidates"].quantile([0.25, 0.5, 0.75]).tolist(),
        "in_caliper": events["in_caliper"].quantile([0.25, 0.5, 0.75]).tolist(),
        "matched_share": round(float(events["status"].eq("matched").mean()), 3),
        "matched_share_if_any_industry_could_match": round(float(wider["status"].eq("matched").mean()), 3),  # shown only; not the registered rule
    }


def main() -> None:
    with ProcessPoolExecutor() as pool:
        found = {name: matching(pool, *sizes) for name, sizes in WALKS.items()}
    print(json.dumps({"visible": visible(), "matching": found}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
