"""Price-area v1. Causal form of the local v2 experiment, at its locked 1.5 ATR scale.

A row represents what is known at its close. A price observation may be dated
earlier than the event (e.g. anchor), but is never put on the earlier row.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

EPS = 1e-10
K = 1.5
TAGS = ("leave", "retest", "stay", "lost", "far", "break")
SIDES = ("low", "high")
BINARY = tuple(f"{tag}_{side}" for side in SIDES for tag in (*TAGS, "area", "held")) + (
    "flat",
    "held_flat",
    "held_flat_start",
    "above_high",
    "below_low",
    "pierce_high",
    "pierce_low",
)
EVENT_FIELDS = ("confirmed_at", "side", "event", "anchor", "departure", "returned", "dwelled", "floor", "ceiling", "reference", "invalidation", "score")


@dataclass
class _Band:
    """Oriented values. The high case mirrors prices at the boundary of the machine."""

    x: int
    departure: int
    s: float
    a: float
    w: float
    extreme: float
    ret: int | None = None
    stay: int | None = None
    points: float = 0.0

    def observe(self, t: int, c: float, h: float, speed: float) -> str | None:
        delta = (c - self.s) / self.a
        if delta < -1 - EPS:
            return "lost"
        if self.ret is None:
            if delta > 4 + EPS:
                return "far"
            if abs(delta) > self.w / self.a + EPS:
                self.extreme = max(self.extreme, h)
                return None
            self.ret = t
        elif (c - self.extreme) / self.a > EPS:
            return "break"
        distance = 2 * max(0.0, abs(delta) - self.w / self.a)
        self.points += max(0.0, 1 - distance * distance) / (1 + (speed / self.a) ** 2)
        if self.stay is None and self.points >= 1.5 - EPS:
            self.stay = t
            return "stay"
        return "retest" if t == self.ret else None


class _Memory:
    def __init__(self, sign: int):
        self.sign = sign
        self.peak = -math.inf
        self.trough: tuple[int, float, float, float] | None = None
        self.after = -math.inf
        self.live: list[_Band] = []

    def advance(self, t: int, mid: float, body: float, wick: float, close: float, speed: float, atr: float) -> list[tuple[str, _Band]]:
        m, h, c = self.sign * mid, self.sign * wick, self.sign * close
        changes: list[tuple[str, _Band]] = []
        active = []
        for band in self.live:
            tag = band.observe(t, c, h, speed)
            if tag:
                changes.append((tag, band))
                if tag in ("lost", "break", "far"):
                    continue
            active.append(band)
        self.live = active
        if self.trough is None:
            self.peak = max(self.peak, m)
            if atr > 0 and (self.peak - m) / atr >= K - EPS:
                self.trough = (t, m, atr, body)
                self.after = -math.inf
            return changes
        x, s, a, width = self.trough
        if (s - m) / a > EPS:
            self.trough = (t, m, atr, body)
            self.after = -math.inf
            return changes
        self.after = max(self.after, h)
        if (c - s) / a < K - EPS:
            return changes
        self.peak = m
        self.trough = None
        if any((abs(other.s - s) - other.w) / other.a <= EPS for other in active):
            return changes
        band = _Band(x, t, s, a, max(0.5 * a, min(a, width / 2)), self.after)
        if (c - s) / a > 4 + EPS:
            changes.append(("far", band))
        else:
            active.append(band)
            changes.append(("leave", band))
        return changes


def _area_events(records: list[tuple[Any, ...]]) -> pd.DataFrame:
    out = pd.DataFrame(records, columns=pd.Index(EVENT_FIELDS))
    # An empty stock or a stock with no retest still has the same Parquet schema.
    return out.astype({key: ("datetime64[ns]" if i in (0, 3, 4, 5, 6) else "string" if i in (1, 2) else "float64") for i, key in enumerate(EVENT_FIELDS)})


def _snapshot(
    side: str, mem: _Memory, t: int, dates: np.ndarray, out: dict[str, np.ndarray], changes: list[tuple[str, _Band]], records: list[tuple[Any, ...]]
) -> None:
    sign = mem.sign
    for tag, band in changes:
        out[f"{tag}_{side}"][t] = 1
        center = band.s * sign
        records.append((
            dates[t],
            side,
            tag,
            dates[band.x],
            dates[band.departure],
            dates[band.ret] if band.ret is not None else None,
            dates[band.stay] if band.stay is not None else None,
            center - band.w,
            center + band.w,
            sign * band.extreme if band.ret is not None else np.nan,
            sign * (band.s - band.a),
            band.points,
        ))
    live = mem.live
    out[f"{side}_count"][t] = len(live)
    if not live:
        return
    # Flags refer to any live band; the long event table retains every distinct trajectory.
    returned = next((b for b in reversed(live) if b.ret is not None), None)
    held = next((b for b in reversed(live) if b.stay is not None), None)
    out[f"area_{side}"][t] = int(returned is not None)
    out[f"held_{side}"][t] = int(held is not None)
    current = held or returned or live[-1]
    center = sign * current.s
    out[f"{side}_anchor"][t] = dates[current.x]
    out[f"{side}_floor"][t] = center - current.w
    out[f"{side}_ceiling"][t] = center + current.w
    out[f"{side}_invalidation"][t] = sign * (current.s - current.a)
    out[f"{side}_score"][t] = current.points
    if current.ret is not None:
        out[f"{side}_reference"][t] = sign * current.extreme


def _box(
    t: int, first: int, mid: np.ndarray, hi: np.ndarray, lo: np.ndarray, body: np.ndarray, speed: np.ndarray, a: float, out: dict[str, np.ndarray]
) -> None:
    """Take the longest trailing interval fitting today's price budget, not a fixed day count."""
    left = t
    low = high = mid[t]
    while left > first:
        p = mid[left - 1]
        if max(high, p) - min(low, p) > (K + EPS) * a:
            break
        left -= 1
        low, high = min(low, p), max(high, p)
    sl = slice(left, t + 1)
    path = float(np.abs(np.diff(mid[sl])).sum())
    eff = abs(mid[t] - mid[left]) / path if path > EPS * a else 0.0
    weight = 1 / (1 + (body[left] / a) ** 2) + float((1 / (1 + (speed[left + 1 : t + 1] / a) ** 2)).sum())
    out["span"][t] = t - left + 1
    out["efficiency"][t] = eff
    out["residence"][t] = weight
    out["flat"][t] = int(weight >= 3 - EPS and eff <= 0.5 + EPS)
    out["range_high"][t] = hi[sl].max()
    out["range_low"][t] = lo[sl].min()


def _outputs(n: int) -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {field: np.full(n, -1, dtype=np.int8) for field in BINARY}
    out.update({field: np.full(n, np.nan) for field in ("efficiency", "residence", "range_high", "range_low")})
    out["span"] = np.full(n, -1, dtype=np.int32)
    for side in SIDES:
        out[f"{side}_count"] = np.full(n, -1, dtype=np.int32)
        out[f"{side}_anchor"] = np.full(n, np.datetime64("NaT"), dtype="datetime64[ns]")
        for name in ("floor", "ceiling", "score", "reference", "invalidation"):
            out[f"{side}_{name}"] = np.full(n, np.nan)
    return out


def compute_areas(prices: pd.DataFrame, atr14: pd.Series) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One symbol, on its full calendar. Caller supplies canonical Quality and same-cutoff ATR14."""
    if (
        not isinstance(prices.index, pd.DatetimeIndex)
        or not prices.index.equals(atr14.index)
        or not prices.index.is_unique
        or not prices.index.is_monotonic_increasing
        or prices.index.tz is not None
        or prices.index.hasnans
    ):
        raise ValueError("Expected sorted unique naive dates aligned to ATR14")
    dates = prices.index.to_numpy(dtype="datetime64[ns]")
    o, h, low, c = prices.loc[:, ["Open", "High", "Low", "Close"]].to_numpy(dtype=float, na_value=np.nan).T
    good = prices["Quality"].eq(True).fillna(False).to_numpy(dtype=bool)
    good &= np.isfinite([o, h, low, c]).all(axis=0) & (low > 0) & (low <= np.minimum(o, c)) & (h >= np.maximum(o, c))
    a = atr14.to_numpy(dtype=float, na_value=np.nan)
    mid = (o + c) / 2
    body = np.abs(o - c)
    speed = np.maximum(body, np.abs(np.diff(mid, prepend=mid[:1])))
    out = _outputs(len(prices))
    records: list[tuple[Any, ...]] = []
    status = np.full(len(prices), "invalid_price", dtype=object)
    first = 0
    memories = [_Memory(1), _Memory(-1)]
    current = [out[key] for key in BINARY if key not in ("above_high", "below_low", "pierce_high", "pierce_low", "held_flat_start")]
    for t in range(len(prices)):
        if not good[t]:
            memories = [_Memory(1), _Memory(-1)]
            first = t + 1
            continue
        if t - first < 13 or not np.isfinite(a[t]) or a[t] <= 0:
            status[t] = "warmup" if t - first < 13 else "atr_unavailable"
            if t - first >= 13:
                memories = [_Memory(1), _Memory(-1)]
                first = t + 1
            else:
                for mem in memories:
                    mem.peak = max(mem.peak, mem.sign * mid[t])
            continue
        status[t] = "known"
        for arr in current:
            arr[t] = 0
        for side, mem, wick in zip(SIDES, memories, (h[t], low[t]), strict=True):
            changes = mem.advance(t, mid[t], body[t], wick, c[t], speed[t], a[t])
            _snapshot(side, mem, t, dates, out, changes, records)
        _box(t, first, mid, h, low, body, speed, a[t], out)
        out["held_flat"][t] = out["held_low"][t] & out["flat"][t]
        if t > first and out["span"][t - 1] >= 1:
            out["held_flat_start"][t] = int(out["held_flat"][t] == 1 and out["held_flat"][t - 1] == 0)
            last_high = out["range_high"][t - 1]
            last_low = out["range_low"][t - 1]
            out["above_high"][t] = int(c[t] - last_high > EPS * a[t])
            out["below_low"][t] = int(last_low - c[t] > EPS * a[t])
            out["pierce_high"][t] = int(h[t] - last_high > EPS * a[t])
            out["pierce_low"][t] = int(last_low - low[t] > EPS * a[t])
    df = pd.DataFrame(out, index=prices.index)
    df["area_status"] = pd.array(status, dtype="string")
    return df, _area_events(records)
