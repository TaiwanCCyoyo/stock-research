"""V8 daily evidence on the frozen v6 clock. Only trailing observations enter each row."""

from collections.abc import Sequence

import numpy as np
from wave5_motion import deleted
from wave6_blind_eval import Event
from wave6_scales import EPS, Turn

Job = tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]

FIELDS = ("side", "center", "first_leg", "distance", "level", "progress", "j", "sync", "state", "early")


def compute(job: Job, multiple: int = 2):
    code, c, a, common, sm, trend, short, shock, line = job
    n = len(c)
    out = np.full((len(FIELDS), n), np.nan)
    # sm[t] is the nine-close mean centered at t-4. All tracker indices are publication days.
    good = np.zeros(n, bool)
    good[5:] = common[:-5] & (a[:-5] > 0)
    good &= np.isfinite(sm) & np.isfinite(c) & np.isfinite(line) & np.isfinite(trend)
    high = low = -1
    watch = 0
    warned: set[tuple[int, int]] = set()
    for t in range(n):
        if not good[t]:
            high = low = -1
            watch = 0
            warned.clear()
            continue
        if high < 0:
            high = low = t
            continue
        tol = EPS * abs(sm[t])
        if sm[t] > sm[high] + tol:
            high = t
        if sm[t] < sm[low] - tol:
            low = t
        side = watch or (int(high < low) - int(high > low))
        if not side:
            continue
        top = high if side == 1 else low
        center = top - 4
        level = multiple * max(a[top - 5], a[t - 5])
        dist = side * (sm[top] - sm[t])
        met = dist + tol >= level
        halfway = dist + tol >= level * 0.5
        sync = (trend[t] == -side or short[t] == -side) and shock[t] == 0 and side * (line[t - 3] - line[t]) > tol
        # Before halfway J has no vote. Avoid calculating or imputing it for these rows.
        j = deleted(-side * np.diff(c[center : t + 1])) if halfway else np.nan
        strong = bool(sync and j > 1 + 1e-9)
        state = (3 if met else 1) + int(strong) if halfway else 0
        early = strong and (side, center) not in warned
        if early:
            warned.add((side, center))
        out[:, t] = (side, center, watch == 0, dist, level, dist / level, j, sync, state, early)
        if met:
            high = low = t
            watch = -side
            warned.clear()
    return code, out


def synthetic(b: np.ndarray):
    from wave6_time import methods
    from wave7b import continuous

    sc, det = methods(b)
    a = sc["atr"]
    x = continuous(b[3], a)
    ok = (sc["w"] > 0) & (sc["main"] > 0) & (sc["small"] > 0) & (sc["large"] > 0)
    job = ("", b[3], a, ok, x["sma9"], x["trend"], x["short"], x["shock"], x["estimate"])
    return job, det


def signals(y: np.ndarray):
    side, center, first, dist, level, p, j, sync, state, early = y
    fixed = state >= 3

    def events(mask: np.ndarray):
        return [Turn(int(center[t]), int(t), int(side[t]), float(level[t])) for t in np.flatnonzero(mask)]

    return dict(six=events(fixed), j=events(fixed & (j > 1 + 1e-9)), sync=events(fixed & (sync == 1)), strict=events(state == 4), early=events(early == 1))


def check_clock(y: np.ndarray, events: Sequence[Event]):
    actual = signals(y)["six"]

    def keys(e: Sequence[Event]):
        return [(q.peak, q.decision, q.sign) for q in e]

    if keys(actual) != keys(events):
        raise ValueError("sixth-generation timing changed")
    np.testing.assert_allclose([q.distance for q in actual], [q.distance for q in events], rtol=1e-12)


EXTRA = ("origin", "break_level", "break_now", "deep", "pending", "b", "simple", "two", "four", "broken", "tomorrow")


def supplement(job: Job, y: np.ndarray):
    code, c, a, common, sm, trend, short, shock, line = job
    side, center, initial, dist, threshold, _, _, _, state, _ = y
    n = len(c)
    out = np.full((len(EXTRA), n), np.nan)
    prior = None
    live = None
    issued: set[str] = set()
    previous = False
    for t in range(n):
        if not np.isfinite(state[t]):
            live = prior = None
            continue
        out[5:, t] = 0
        if state[t] >= 3:
            i = int(center[t])
            s = int(side[t])
            level = float(threshold[t])
            live = (i, s, t, sm[i + 4], level, prior)
            prior = sm[i + 4]
            issued.clear()
            previous = False
        if live is None:
            continue
        i, s, k, z, level, ref = live
        if t > i + 30:
            live = None
            continue
        tol = EPS * abs(sm[t])
        distance = s * (z - sm[t])
        hit = ref is not None and s * (ref - sm[t]) > tol and distance + tol >= level
        deep = distance + tol >= 2 * level
        enough = hit or deep
        sync = (trend[t] == -s or short[t] == -s) and shock[t] == 0 and s * (line[t - 3] - line[t]) > tol
        ready = bool(enough and (previous or (sync and deleted(-s * np.diff(c[i : t + 1])) > 1 + 1e-9)))
        out[:5, t] = (i, ref if ref is not None else np.nan, hit, deep, "b" not in issued and not ready)
        for r, condition in enumerate((ready, enough, previous and enough, deep, hit, t == k + 1 and distance + tol >= level), 5):
            name = EXTRA[r]
            if condition and name not in issued:
                issued.add(name)
                out[r, t] = s
        previous = enough
    return out


def structure_events(z: np.ndarray):
    return {key: [Turn(int(z[0, t]), int(t), int(z[j, t]), np.nan) for t in np.flatnonzero(abs(z[j]) == 1)] for j, key in enumerate(EXTRA) if j >= 5}


def gates(job: Job):
    return job[0], compute(job, 2)[1], compute(job, 4)[1]


def combine(slow: np.ndarray):
    # A frozen center can only be a candidate once for each side before confirmation.
    hints = signals(slow)["early"]
    seen = {(e.peak, e.sign) for e in hints}
    return sorted(hints + [e for e in signals(slow)["six"] if (e.peak, e.sign) not in seen], key=lambda e: e.decision)
