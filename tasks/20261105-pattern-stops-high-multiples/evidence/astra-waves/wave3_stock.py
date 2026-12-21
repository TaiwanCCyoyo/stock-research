"""Daily price-shape flags. Input is ONE full prepared calendar. No outcome calculations."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import wave3_math as wm
from coda_levels import beyond
from coda_sizes import Size
from lei_turns_v2 import compute_turns
from numpy.typing import NDArray
from price_area_v1 import compute_areas

from research_core.pattern_scan_inputs_v1 import daily_qualification
from research_core.pattern_stops_events_v1 import cooled_days
from research_core.research_measurement_v1 import phase_receipt, resource_sample

OHLC = ["Open", "High", "Low", "Close"]
JOINT = ("all", "mid", "up", "down", "flat", "short_both", "inner", "three", "outer_inner")
FLAGS = [f"{side}_{flag}" for side in ("w", "m") for flag in (*JOINT, "coda", "reclaim", "confirmed")]
FLAGS += ["higher", "pullback", "pullback_higher", "flat", "held_flat", "base", "dual_up", "break_range", "break_flat", "failed_range"]
VALUES = "atr base_line residual small medium large pos60 pos250 pos500 sma20 ema20 next_up next_down z60".split()
STAMPS = ["prior", "left", "neck", "right"]
BOTH = ("w", "m")


Job = tuple[str, pd.DataFrame, bool]
Computed = tuple[pd.DataFrame, list[dict[str, Any]], NDArray[np.int64] | None]


def old_events(b: wm.Prices, a: wm.Prices) -> tuple[NDArray[np.int8], NDArray[np.int8]]:
    c = b[3]
    hi = np.maximum(b[0], c)
    lo = np.minimum(b[0], c)
    z = Size(2)
    done = set()
    out = np.zeros((2, len(c)), dtype=np.int8)
    higher = np.full(len(c), -1, np.int8)
    for t in range(13, len(c)):
        if not a[t] > 0:
            continue
        z.step(t, hi[t], lo[t], a[t])
        if len(z.turns) < 4:
            continue
        p, x, n, y = z.turns[-4:]
        s = n.sign
        higher[t] = int(beyond(n.price, p.price, 1) and beyond(y.price, x.price, 1))
        if n.day in done:
            continue
        height = abs(n.price - (min(x.price, y.price) if s > 0 else max(x.price, y.price)))
        if beyond(p.price, n.price, s) and abs(x.price - y.price) <= 0.2 * height * (1 + 1e-9) and beyond(c[t], n.price, s):
            done.add(n.day)
            out[0 if s == 1 else 1, t] = 1
    return out, higher


def valid_runs(mask: NDArray[np.bool_]) -> list[tuple[np.intp, np.intp]]:
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False].astype(np.int8)))
    return list(zip(edges[::2], edges[1::2]))


def reflect(b: wm.Prices, gen: np.random.Generator) -> wm.Prices:
    # Same daily ranges and overnight gaps in absolute units.
    signs = gen.choice([-1.0, 1.0], size=b.shape[1])
    prev = np.r_[b[0, 0], b[3, :-1]]
    parts = (b - prev) * signs
    out = parts + b[0, 0] + np.r_[0.0, np.cumsum(parts[3, :-1])]
    out[1], out[2] = np.maximum(out[1], out[2]), np.minimum(out[1], out[2])
    out += max(0.0, b[0, 0] - out.min())
    return out


def controls(code: str, b: wm.Prices, mask: NDArray[np.bool_], eligible: NDArray[np.bool_]) -> NDArray[np.int64]:
    rng = np.random.default_rng(20261218 + int(code))
    res = []
    for rep in range(6):
        bits = np.zeros((4, len(mask)), dtype=bool)
        for i, j in valid_runs(mask):
            if j - i < 14:
                continue
            sub = b[:, i:j] if not rep else reflect(b[:, i:j], rng)
            a = wm.atr(sub)
            valid = a > 0
            for k, sign in enumerate((1, -1)):
                for e in wm.crossings(sub[3], a, sign):
                    if valid[e.t]:
                        bits[k, i + e.t] = True
            bits[2:, i:j] = (old_events(sub, a)[0] == 1) & valid
        res.append([int(cooled_days(row, eligible).sum()) for row in bits])
    return np.array(res, dtype=np.int64)


def compute(job: Job) -> Computed:
    code, stock, control = job
    ticks: list[dict[str, Any]] = []
    start = resource_sample()

    def tick(label: str) -> None:
        nonlocal start
        end = resource_sample()
        ticks.append(phase_receipt(label, start, end))
        start = end

    if not stock.index.is_unique or not stock.index.is_monotonic_increasing or stock.index.hasnans:
        raise ValueError("invalid calendar")
    b = stock[OHLC].to_numpy(dtype=float, na_value=np.nan).T
    o, h, low, c = b
    mask = (
        stock.Quality.eq(True).fillna(False).to_numpy(dtype=bool) & np.isfinite(b).all(axis=0) & (low > 0) & (low <= np.minimum(o, c)) & (h >= np.maximum(o, c))
    )
    stock = stock.assign(Quality=mask)
    q = daily_qualification(stock, ordinary_reference=True)
    elig = q.base_eligible.to_numpy(dtype=bool)
    times = stock.index.to_numpy(dtype="datetime64[ns]")
    n = len(mask)
    flags = {name: np.full(n, -1, dtype=np.int8) for name in FLAGS}
    nums = {name: np.full(n, np.nan) for name in VALUES}
    dates = {}
    for side in BOTH:
        for label in STAMPS:
            dates[f"{side}_{label}"] = np.full(n, np.datetime64("NaT"), dtype="datetime64[ns]")
        for name in ("depth", "gap", "line", "left_price", "right_price"):
            nums[f"{side}_{name}"] = np.full(n, np.nan)
    tick("qualification")
    for i, j in valid_runs(mask):
        if j - i < 14:
            continue
        sl = slice(i, j)
        seg = b[:, sl]
        a = wm.atr(seg)
        f = wm.turn_context(seg, a)
        for name in VALUES:
            nums[name][sl] = f["base" if name == "base_line" else name]
        ok = a > 0
        long = ok & np.isfinite(f["large"])
        flags["dual_up"][sl] = np.nan_to_num(f["dual_up"], nan=-1).astype(np.int8)
        tick("multiscale")
        for side, s in [("w", 1), ("m", -1)]:
            events = wm.crossings(seg[3], a, s)
            for name, values in wm.joint(events, f).items():
                known = long if name in ("up", "down", "flat", "three", "outer_inner") else ok
                if name == "short_both":
                    known = ok & np.isfinite(f["medium"])
                flags[f"{side}_{name}"][sl] = np.where(known, values, -1)
            for e in events:
                if not ok[e.t]:
                    continue
                t = i + e.t
                for name, x in zip(STAMPS, (e.p, e.left, e.neck, e.right)):
                    dates[f"{side}_{name}"][t] = times[i + x]
                for name, v in zip(("depth", "gap", "line", "left_price", "right_price"), (e.depth, e.gap, seg[3, e.neck], seg[3, e.left], seg[3, e.right])):
                    nums[f"{side}_{name}"][t] = v
        tick("crossings")
        marks, higher = old_events(seg, a)
        for k, side in enumerate(BOTH):
            flags[f"{side}_coda"][sl] = np.where(ok, marks[k], -1)
        flags["higher"][sl] = np.where(ok, higher, -1)
        prev = np.r_[np.nan, f["small"][:-1]]
        pull = (f["large"] > 1) & (f["medium"] < 0) & (f["small"] > 0) & (prev <= 0)
        known = long & np.isfinite(prev)
        flags["pullback"][sl] = np.where(known, pull, -1)
        flags["pullback_higher"][sl] = np.where(known & (higher >= 0), pull & (higher == 1), -1)
        tick("old_two")
    for side, p in [("w", stock), ("m", stock.assign(High=-low, Low=-h, Close=-c, Open=-o))]:
        turns = compute_turns(p)
        for kind in ("reclaim", "confirmed"):
            flags[f"{side}_{kind}"] = turns["lei_2b_" + kind].to_numpy(dtype=np.int8)
        for name in ("a_date", "b_date", "c_date", "reclaim_date", "c_confirmed_at"):
            dates[f"{side}_2b_{name}"] = turns["lei_2b_" + name].to_numpy(dtype="datetime64[ns]")
    tick("two_b")
    areas, _ = compute_areas(stock, pd.Series(nums["atr"], index=stock.index))
    for name, field in [("held_flat", "held_flat"), ("flat", "flat"), ("break_range", "above_high")]:
        flags[name] = areas[field].to_numpy(dtype=np.int8)
    prior_flat = np.r_[-1, flags["flat"][:-1]]
    flags["break_flat"] = np.where((prior_flat >= 0) & (flags["break_range"] >= 0), (prior_flat == 1) & (flags["break_range"] == 1), -1).astype(np.int8)
    flags["failed_range"] = np.where(flags["break_range"] >= 0, (areas.pierce_high.to_numpy() == 1) & (flags["break_range"] == 0), -1).astype(np.int8)
    flags["base"] = np.where(
        np.isfinite(nums["large"]) & np.isfinite(nums["pos60"]) & (flags["held_flat"] >= 0),
        (nums["large"] < -1) & (nums["pos60"] <= 0.25) & (flags["held_flat"] == 1),
        -1,
    ).astype(np.int8)
    tick("areas")
    daily = pd.DataFrame({**flags, **nums, **dates}, index=stock.index)
    for col in (
        "low_anchor",
        "low_floor",
        "low_ceiling",
        "low_reference",
        "low_invalidation",
        "range_high",
        "range_low",
        "span",
        "efficiency",
        "residence",
        "area_status",
    ):
        daily[col] = areas[col]
    daily["quality"] = mask
    daily["eligible"] = elig
    daily["eligibility_reason"] = q.eligibility_reason.astype("string")
    daily = daily.rename_axis("Date").reset_index()
    daily.insert(0, "Code", code)
    tick("assemble")
    counts = controls(code, b, mask, elig) if control else None
    tick("null_controls")
    return daily, ticks, counts


def totals(frame: pd.DataFrame) -> NDArray[np.int64]:
    eligible = frame["eligible"].to_numpy(dtype=bool)
    result = []
    for name in FLAGS:
        values = frame[name].to_numpy()
        hit = values == 1
        result.append([int(hit.sum()), int((eligible & hit).sum()), int((eligible & (values < 0)).sum()), int(cooled_days(hit, eligible).sum())])
    return np.array(result, dtype=np.int64)
