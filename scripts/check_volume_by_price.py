"""Compare `volume-by-price.v1` (daily bars) with 1-minute bars of the same 120 sessions.

Read-only check of the calculation, not a study result: it reads no future price and no
outcome. Minute bars start 2018-12-07 and are unadjusted, so windows holding a raw close
move above 10.5% (ex-rights, splits) are skipped and prices stay raw on both sides.
The two lines (`support`, `resistance`) are compared at each sampled close, in bands.

    uv run python -m scripts.check_volume_by_price --codes 40 --workers 6
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core import volume_by_price_v1 as vbp
from research_core.live_producer import assert_producer_idle, read_stable
from research_core.momentum_only_v1 import pr17_codes
from research_core.producer_data import producer_data_root

LOGGER = logging.getLogger(__name__)
SEED = 20261217
STEP = 20
JUMP = 0.105
MIN_SESSIONS = 400
STUDY_END = "2026-10-12"  # the study's last session; later days stay unread


def _side(close: float, edges: np.ndarray, band: int) -> str:
    return "below" if close < edges[band] else "above" if close > edges[band + 1] else "inside"


def _line_gap(estimate: float | None, real: float | None, width: float) -> float:
    """Bands between the two lines; NaN unless both exist."""
    return float("nan") if estimate is None or real is None else round(abs(estimate - real) / width)


def compare_stock(path: Path, end: str) -> list[dict[str, Any]]:
    """One row per sampled day: the heaviest band from minutes, from the Low-High spread and from closes."""
    minutes = read_stable(path, pd.read_csv)
    minutes["day"] = pd.to_datetime(minutes["ts"].astype("float64").astype("int64")).dt.normalize()
    minutes = minutes.drop_duplicates("ts").sort_values("ts")
    minutes = cast(pd.DataFrame, minutes[(minutes["day"] <= pd.Timestamp(end)) & (minutes["Close"] > 0) & (minutes["Volume"] >= 0)])
    totals = minutes.groupby("day").agg(High=("High", "max"), Low=("Low", "min"), Close=("Close", "last"), Volume=("Volume", "sum"))
    daily = cast(pd.DataFrame, totals.astype(float))
    if len(daily) < MIN_SESSIONS:
        LOGGER.info("skip %s sessions=%d", path.name, len(daily))
        return []
    by_day = {day: (part["Close"].to_numpy(float), part["Volume"].to_numpy(float)) for day, part in minutes.groupby("day")}
    jump = daily["Close"].pct_change().abs().gt(JUMP).to_numpy()
    rows = []
    for day in range(vbp.WINDOW, len(daily), STEP):
        window = daily.iloc[day - vbp.WINDOW : day]
        profile = None if jump[day - vbp.WINDOW : day + 1].any() else vbp.build_profile(*(window[name].to_numpy() for name in ("High", "Low", "Volume")))
        if profile is None:
            continue
        edges = profile.edges
        traded = [by_day[key] for key in window.index]
        prices, volume = (np.concatenate(parts) for parts in zip(*traded, strict=True))

        def at(values: np.ndarray, weights: np.ndarray, edges: np.ndarray = edges) -> np.ndarray:
            band = np.clip(np.searchsorted(edges, values, side="right") - 1, 0, vbp.BANDS - 1)
            return np.bincount(band, weights=weights, minlength=vbp.BANDS)

        real = at(prices, volume)
        close = float(daily["Close"].iloc[day])
        row: dict[str, Any] = {"code": path.name.split("_")[0]}
        for name, estimate in (("spread", profile.volume), ("close", at(window["Close"].to_numpy(), window["Volume"].to_numpy()))):
            gap = abs(int(estimate.argmax()) - int(real.argmax()))
            row |= {f"{name}_gap": gap, f"{name}_side": _side(close, edges, int(estimate.argmax())) == _side(close, edges, int(real.argmax()))}
        truth = vbp.Profile(edges, real)
        for line in ("support", "resistance"):
            expected = getattr(truth, line)(close)
            drawn = getattr(profile, line)(close)
            row |= {f"{line}_count": (drawn is not None) + (expected is not None), f"{line}_gap": _line_gap(drawn, expected, float(edges[1] - edges[0]))}
        rows.append(row)
    LOGGER.info("compared %s windows=%d", path.name, len(rows))
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--codes", type=int, default=40, help="stocks drawn with the fixed seed")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--end", default=STUDY_END, help="last session used")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    assert_producer_idle()
    root = producer_data_root()
    available = [path for code in sorted(pr17_codes()) if (path := root / f"{code}_min.csv").exists()]
    if not available:
        raise SystemExit("no minute files under the producer root")
    picked = np.random.default_rng(SEED).choice(len(available), min(args.codes, len(available)), replace=False)
    with ProcessPoolExecutor(args.workers) as pool:
        rows = [row for part in pool.map(partial(compare_stock, end=args.end), [available[i] for i in picked]) for row in part]
    if not rows:
        raise SystemExit("no comparable window")
    table = pd.DataFrame(rows)
    result: dict[str, Any] = {"definition": vbp.DEFINITION_ID, "seed": SEED, "end": args.end, "stocks": int(table["code"].nunique()), "windows": len(table)}
    for name in ("spread", "close"):
        gap = table[f"{name}_gap"]
        result[name] = {
            "same_band": round(float(gap.eq(0).mean()), 3),
            "within_one_band": round(float(gap.le(1).mean()), 3),
            "same_side_of_close": round(float(table[f"{name}_side"].mean()), 3),
        }
    for name in ("support", "resistance"):
        count, gap = table[f"{name}_count"], table[f"{name}_gap"].dropna()
        result[name] = {
            "both_have_a_line": round(float(count.eq(2).mean()), 3),
            "only_one_has_a_line": round(float(count.eq(1).mean()), 3),
            "neither_has_a_line": round(float(count.eq(0).mean()), 3),
            "same_band_when_both": round(float(gap.eq(0).mean()), 3),
            "within_one_band_when_both": round(float(gap.le(1).mean()), 3),
        }
    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=1) + "\n")


if __name__ == "__main__":
    main()
