"""Compare #177's Lei turn input, the two-unit baseline and the eighth generation on frozen synthetic cases.

Run from the repository root (after ``git fetch origin <both pinned commits>``)::

    uv run --frozen python -B tasks/20261105-pattern-stops-high-multiples/evidence/turn-compare/turn_compare.py

Writes ``results.json`` and the two example-chart pages next to the README in
``exploration/turn-compare/``. The method is fixed in that folder's METHOD.md.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pinned  # noqa: E402
from turn_cases import TAIL, Case, digest, suites  # noqa: E402

OUT = HERE.parents[1] / "exploration" / "turn-compare"
SWEEPS: dict[str, tuple[float, ...]] = {
    "lei": (1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0),
    "two": (1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0),
    "gen8": (2.0, 3.0, 4.0, 5.0, 6.0, 8.0),
    "gen8c": (2.0, 3.0, 4.0, 5.0, 6.0, 8.0),
}
# Added after the preregistered sweeps showed no overlap in false-alarm rate between #177 and
# the other inputs. Reported separately as a post-hoc supplement; never used by the decision rule.
POSTHOC: dict[str, tuple[float, ...]] = {"lei": (8.0, 10.0, 12.0, 16.0, 20.0, 25.0, 30.0, 40.0), "two": (0.5, 0.75, 1.0)}
DELIVERED = {"lei": 1.5, "two": 2.0, "gen8": 4.0, "gen8c": 4.0}
METHODS = tuple(SWEEPS)
TOL = 5
BOOT = 2000
BOOT_SEED = 20261219
EARLY_DAYS = 60
CELL = "bc5_ca3"


@dataclass(frozen=True)
class Signal:
    """One turn call. ``decision`` is the first day it was published (hint if any, else confirmation)."""

    peak: int
    decision: int
    sign: int  # +1 a high turning down, -1 a low turning up
    hint: int | None
    confirm: int | None


ENTRIES: list[str] = []


def _init(entries: list[str]) -> None:
    """Parent and worker setup: use the trees the parent unpacked; never unpack again here."""
    ENTRIES[:] = entries
    pinned.use(entries)


def _mods() -> dict[str, Any]:
    names = {
        "frame": "research_core.patterns.indicator_frame_v1",
        "bars": "research_core.patterns.scan_contract_v1",
        "structure": "research_core.patterns.lei_v1.structure",
        "w": "research_core.patterns.lei_v1.w_bottom",
        "two_b": "research_core.patterns.lei_v1.two_b",
        "wave8": "wave8",
        "eval8": "wave8_eval",
    }
    mods = {k: importlib.import_module(v) for k, v in names.items()}
    pinned.check_loaded(mods, ENTRIES)
    return mods


def frame_of(b: np.ndarray, m: dict[str, Any]) -> pd.DataFrame:
    """#177 detector frame for a synthetic OHLC array (constant volume, no missing rows)."""
    index = pd.bdate_range("2000-01-03", periods=b.shape[1])
    prepared = pd.DataFrame({"Open": b[0], "High": b[1], "Low": b[2], "Close": b[3], "Quality": True, "VolumeLots": 1000.0}, index=index)
    return m["frame"].detector_frame("SYN", prepared)


def lei_structures(bars: Any, scale: float, m: dict[str, Any]) -> Any:
    st = m["structure"]
    saved = st.SCALE_ATR
    st.SCALE_ATR = scale
    try:
        return st.find_structures(bars)
    finally:
        st.SCALE_ATR = saved


def lei_signals(ss: Any) -> list[Signal]:
    out = [Signal(s.x, s.z, -1, None, s.z) for s in ss.bottoms] + [Signal(s.x, s.z, 1, None, s.z) for s in ss.tops]
    return sorted(out, key=lambda s: (s.decision, s.peak))


def tracker_signals(y: np.ndarray, with_hint: bool) -> list[Signal]:
    """Per (side, center): first state-2 day (hint) and first state>=3 day (confirmation)."""
    side, center, state, early = y[0], y[1], y[8], y[9]
    hint: dict[tuple[int, int], int] = {}
    confirm: dict[tuple[int, int], int] = {}
    for t in np.flatnonzero(np.isfinite(state)):
        key = (int(side[t]), int(center[t]))
        if early[t] == 1:
            hint.setdefault(key, int(t))
        if state[t] >= 3:
            confirm.setdefault(key, int(t))
    keys = set(confirm) | (set(hint) if with_hint else set())
    out = []
    for key in keys:
        h = hint.get(key) if with_hint else None
        c = confirm.get(key)
        first = min(d for d in (h, c) if d is not None)
        out.append(Signal(key[1], first, key[0], h, c))
    return sorted(out, key=lambda s: (s.decision, s.peak))


def case_signals(case: Case) -> dict[str, Any]:
    """All sweep settings for one case, plus the frame-derived arrays the pattern step needs."""
    m = _mods()
    frame = frame_of(case["b"], m)
    bars = m["bars"].Bars.from_frame(frame)
    out: dict[str, dict[float, list[Signal]]] = {k: {} for k in METHODS}
    native = None
    for scale in SWEEPS["lei"] + POSTHOC["lei"]:
        ss = lei_structures(bars, scale, m)
        out["lei"][scale] = lei_signals(ss)
        if scale == DELIVERED["lei"]:
            native = ss
    job, _ = m["wave8"].synthetic(case["b"])
    for mult in sorted(set(SWEEPS["two"]) | set(SWEEPS["gen8"]) | set(POSTHOC["two"])):
        y = m["wave8"].compute(job, mult)[1]
        if mult in SWEEPS["two"] or mult in POSTHOC["two"]:
            out["two"][mult] = tracker_signals(y, with_hint=False)
        if mult in SWEEPS["gen8"]:
            out["gen8"][mult] = tracker_signals(y, with_hint=True)
            out["gen8c"][mult] = tracker_signals(y, with_hint=False)
            if mult == DELIVERED["gen8"]:
                # The delivered early-or-confirm stream must equal #196's own `combine`.
                expect = [(e.peak, e.decision, e.sign) for e in m["wave8"].combine(y)]
                got = sorted((s.peak, s.decision, s.sign) for s in out["gen8"][mult])
                assert sorted(expect) == got, "gen8 hint/confirm extraction differs from #196 combine"
    patterns = pattern_events(case, frame, bars, native, out, m)
    return {"signals": out, "patterns": patterns}


# ---------------------------------------------------------------- step 2: swap the turn input


def adapt(bars: Any, frame: pd.DataFrame, signals: list[Signal], native: Any, m: dict[str, Any]) -> Any:
    """Turn calls -> #177 Structure records (METHOD.md step 2), keeping #177's kept-bar rank."""
    st = m["structure"]
    hi, lo, cl, atr = (frame[k].to_numpy(float) for k in ("High", "Low", "Close", "ATR14"))
    best: dict[tuple[str, int], Any] = {}
    for s in signals:
        z = s.decision
        a, b = max(0, s.peak - 4), min(s.peak + 4, z)
        if b < a:
            continue
        bottom = s.sign == -1
        x = a + int(np.argmin(lo[a : b + 1]) if bottom else np.argmax(hi[a : b + 1]))
        if not np.isfinite(atr[x]):
            continue
        if bottom:
            level, extent = float(lo[x]), float(hi[x : z + 1].max())
            inv, pierce = _first(cl, z + 1, level, True), _first(lo, z + 1, level, True)
        else:
            level, extent = float(hi[x]), float(lo[x : z + 1].min())
            inv, pierce = _first(cl, z + 1, level, False), _first(hi, z + 1, level, False)
        side = "bottom" if bottom else "top"
        rec = st.Structure(side, x, max(x, z - 1), z, level, extent, float(atr[x]), inv, pierce)
        key = (side, z)
        if key not in best or (level < best[key].level if bottom else level > best[key].level):
            best[key] = rec
    bottoms = tuple(sorted((r for (k, _), r in best.items() if k == "bottom"), key=lambda r: r.z))
    tops = tuple(sorted((r for (k, _), r in best.items() if k == "top"), key=lambda r: r.z))
    return st.StructureSet(bottoms, tops, (), native.kept_rank)


def _first(series: np.ndarray, start: int, level: float, below: bool) -> int | None:
    hit = np.flatnonzero(series[start:] < level if below else series[start:] > level)
    return int(start + hit[0]) if hit.size else None


PATTERNS = ("LW", "2B_bottom_strict", "2B_bottom_loose", "2B_top")


def pattern_events(case: Case, frame: pd.DataFrame, bars: Any, native: Any, out: dict[str, dict[float, list[Signal]]], m: dict[str, Any]) -> dict[str, Any]:
    inputs = {"lei": native}
    for key in ("two", "gen8", "gen8c"):
        inputs[key] = adapt(bars, frame, out[key][DELIVERED[key]], native, m)
    result: dict[str, Any] = {}
    for key, ss in inputs.items():
        found: dict[str, list[dict[str, Any]]] = {p: [] for p in PATTERNS}
        for e in m["w"].scan(bars, ss).events:
            found["LW"].append({"day": int(e.t0), "details": dict(e.details)})
        for side in ("bottom", "top"):
            seen: set[int] = set()
            for e in m["two_b"].scan(bars, side, ss).events:
                sid = e.subtype_id
                if not sid.endswith(CELL):
                    continue
                name = f"2B_bottom_{'strict' if '_strict_' in sid else 'loose'}" if side == "bottom" else "2B_top"
                if side == "top" and e.t0 in seen:
                    continue  # strict and loose merged for tops, one event per day
                seen.add(int(e.t0))
                found[name].append({"day": int(e.t0), "details": dict(e.details)})
        result[key] = found
    return result


# ---------------------------------------------------------------- scoring


def window(case: Case) -> tuple[int, int]:
    return case["start"], case["end"] - TAIL


def score_case(case: Case, signals: list[Signal], align: Callable[..., Any]) -> dict[str, Any]:
    lo, hi = window(case)
    truth = [(d, s) for d, s in case["turns"] if lo <= d <= hi]
    sig = [s for s in signals if lo <= s.peak <= hi and s.decision <= case["end"]]
    pairs = align(truth, sig, TOL)
    matched = {j for _, j in pairs}
    minor = case["minor"]
    fp = [s for j, s in enumerate(sig) if j not in matched]
    near_minor = sum(any(ms == s.sign and abs(md - s.peak) <= TOL for md, ms in minor) for s in fp)
    hits = [
        {"truth": int(d), "peak": sig[j].peak, "signal": sig[j].decision, "hint": sig[j].hint, "confirm": sig[j].confirm, "unconfirmed": sig[j].confirm is None}
        for d, j in pairs
    ]
    return {
        "tp": len(pairs),
        "fn": len(truth) - len(pairs),
        "fp": len(fp),
        "fp_minor": int(near_minor),
        "fp_unconfirmed": sum(s.confirm is None for s in fp),
        "bars": hi - lo + 1,
        "hits": hits,
    }


def curve(rows: dict[float, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """rows[setting] = summed [tp, fn, fp, bars]. Returns FP per 1,000 bars and hit rate, sorted by FP."""
    fp = np.array([r[2] / r[3] * 1000 for r in rows.values()])
    hit = np.array([r[0] / (r[0] + r[1]) for r in rows.values()])
    order = np.argsort(fp)
    return fp[order], hit[order]


def at(fp: np.ndarray, hit: np.ndarray, level: float) -> float | None:
    if not fp[0] <= level <= fp[-1]:
        return None
    return float(np.interp(level, fp, hit))


def summarize(cases: list[Case], scored: dict[str, dict[float, list[dict[str, Any]]]]) -> dict[str, Any]:
    groups = sorted({c["group"] for c in cases})
    gi = np.array([groups.index(c["group"]) for c in cases])
    totals: dict[str, dict[float, np.ndarray]] = {}
    per_group: dict[str, dict[float, np.ndarray]] = {}
    table: dict[str, dict[str, Any]] = {}
    for method, by in scored.items():
        totals[method], per_group[method], table[method] = {}, {}, {}
        for setting, rows in by.items():
            raw = np.array([[r["tp"], r["fn"], r["fp"], r["bars"]] for r in rows], float)
            per_group[method][setting] = np.stack([raw[gi == g].sum(0) for g in range(len(groups))])
            totals[method][setting] = raw.sum(0)
            hits = [h for r in rows for h in r["hits"]]
            lead = [h["signal"] - h["truth"] for h in hits]
            confirm_lead = [h["confirm"] - h["truth"] for h in hits if h["confirm"] is not None]
            table[method][f"{setting:g}"] = {
                "tp": int(raw[:, 0].sum()),
                "fn": int(raw[:, 1].sum()),
                "fp": int(raw[:, 2].sum()),
                "fp_minor": int(sum(r["fp_minor"] for r in rows)),
                "fp_unconfirmed": int(sum(r["fp_unconfirmed"] for r in rows)),
                "fp_per_1000": float(raw[:, 2].sum() / raw[:, 3].sum() * 1000),
                "hit_rate": float(raw[:, 0].sum() / (raw[:, 0].sum() + raw[:, 1].sum())),
                "median_signal_lag": float(np.median(lead)) if lead else None,
                "median_confirm_lag": float(np.median(confirm_lead)) if confirm_lead else None,
                "hits_unconfirmed": int(sum(h["unconfirmed"] for h in hits)),
                "mean_abs_location_error": float(np.mean([abs(h["peak"] - h["truth"]) for h in hits])) if hits else None,
            }
    refs = {m: table[m][f"{DELIVERED[m]:g}"]["fp_per_1000"] for m in ("lei", "two", "gen8")}
    rng = np.random.default_rng(BOOT_SEED)
    draws = rng.integers(0, len(groups), (BOOT, len(groups)))
    matched: dict[str, Any] = {}
    pairs = (("gen8", "lei"), ("gen8c", "lei"), ("two", "lei"), ("gen8", "gen8c"), ("gen8", "two"))
    for ref_name, level in refs.items():
        point = {mt: at(*curve(totals[mt]), level) for mt in METHODS}
        diffs: dict[str, Any] = {}
        for a, b in pairs:
            pa, pb = point[a], point[b]
            if pa is None or pb is None:
                diffs[f"{a}-{b}"] = None
                continue
            boot = []
            for d in draws:
                va = at(*curve({s: per_group[a][s][d].sum(0) for s in per_group[a]}), level)
                vb = at(*curve({s: per_group[b][s][d].sum(0) for s in per_group[b]}), level)
                if va is not None and vb is not None:
                    boot.append(va - vb)
            q = np.quantile(boot, [0.025, 0.975]).tolist() if len(boot) >= BOOT * 0.9 else None
            diffs[f"{a}-{b}"] = {"diff": pa - pb, "ci95": q, "valid_draws": len(boot)}
        nearest = {mt: _nearest(table[mt], level) for mt in METHODS}
        leads = {f"{a}-{b}": _lead(scored[a][nearest[a]], scored[b][nearest[b]]) for a, b in pairs}
        matched[ref_name] = {"fp_per_1000": level, "hit_rate": point, "diff": diffs, "nearest_setting": nearest, "earlier": leads}
    return {"groups": len(groups), "cases": len(cases), "major": int(next(iter(totals["lei"].values()))[0:2].sum()), "table": table, "matched": matched}


def _nearest(rows: dict[str, Any], level: float) -> float:
    return float(min(rows, key=lambda k: abs(rows[k]["fp_per_1000"] - level)))


def _lead(a_rows: list[dict[str, Any]], b_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Signal-day difference a - b on true turns both caught (negative = a earlier)."""
    diff = []
    for ra, rb in zip(a_rows, b_rows, strict=True):
        da = {h["truth"]: h["signal"] for h in ra["hits"]}
        db = {h["truth"]: h["signal"] for h in rb["hits"]}
        diff += [da[k] - db[k] for k in da.keys() & db.keys()]
    if not diff:
        return {"common": 0}
    arr = np.array(diff)
    return {"common": len(arr), "median": float(np.median(arr)), "a_earlier_3plus": float(np.mean(arr <= -3)), "b_earlier_3plus": float(np.mean(arr >= 3))}


def pattern_summary(cases: list[Case], results: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in METHODS:
        out[key] = {}
        for p in PATTERNS:
            expect = 1 if p.startswith(("LW", "2B_bottom")) else -1
            counts: dict[str, int] = defaultdict(int)
            covered = total_turns = 0
            for case, res in zip(cases, results, strict=True):
                lo, hi = case["start"], case["end"]
                days = [e["day"] for e in res["patterns"][key][p] if lo <= e["day"] <= hi]
                for d in days:
                    counts[classify(case, d, expect)] += 1
                for td, ts in case["turns"]:
                    if ts == -expect and lo <= td <= case["end"] - TAIL:
                        total_turns += 1
                        covered += any(td <= d <= td + EARLY_DAYS for d in days)
            n = sum(counts.values())
            out[key][p] = {"events": n, **{k: counts[k] for k in ("early", "mid", "against", "range")}, "turns": total_turns, "covered": covered}
    return out


def classify(case: Case, day: int, expect: int) -> str:
    r = int(case["regime"][day])
    if r == 0:
        return "range"
    if r != expect:
        return "against"
    last = [d for d, s in case["turns"] if s == -expect and d <= day]
    return "early" if last and day - last[-1] <= EARLY_DAYS else "mid"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--no-charts", action="store_true")
    args = parser.parse_args()
    run, entries = pinned.prepare()
    try:
        _run(args, entries)
    finally:
        pinned.cleanup(run)  # this run's own directory only; its workers have exited by now


def _run(args: argparse.Namespace, entries: list[str]) -> None:
    _init(entries)
    commits = pinned.commits()
    eval8 = importlib.import_module("wave8_eval")
    data = suites()
    frozen = {k: digest(v) for k, v in data.items()}
    expected = {
        "fresh": "97d09b6bafd8c46d9b87301c63b0efb39ba4ba4805f23605839f6a9965f72e88",  # pragma: allowlist secret
        "transfer": "dd679dc186ce579506ba2b3aff22bfa031511526e8cf900d17694e3ff14ac437",  # pragma: allowlist secret
    }
    assert frozen == expected, f"case set differs from METHOD.md: {frozen}"
    # Short ids only: full commits and digests are in pinned.py and METHOD.md, and asserted above.
    report: dict[str, Any] = {
        "commits": commits,
        "digest_prefixes": {k: v[:8] for k, v in frozen.items()},
        "delivered": DELIVERED,
        "sweeps": SWEEPS,
        "posthoc_sweeps": POSTHOC,
        "suites": {},
    }
    cache: dict[str, list[dict[str, Any]]] = {}
    for name, cases in data.items():
        t0 = time.perf_counter()
        with ProcessPoolExecutor(max_workers=args.workers, initializer=_init, initargs=(ENTRIES,)) as pool:
            results = list(pool.map(case_signals, cases, chunksize=4))
        cache[name] = results
        scored = {mt: {s: [score_case(c, r["signals"][mt][s], eval8.align) for c, r in zip(cases, results, strict=True)] for s in SWEEPS[mt]} for mt in METHODS}
        extra = {mt: {s: [score_case(c, r["signals"][mt][s], eval8.align) for c, r in zip(cases, results, strict=True)] for s in POSTHOC[mt]} for mt in POSTHOC}
        report["suites"][name] = {
            **summarize(cases, scored),
            "posthoc": summarize(cases, {mt: {**scored[mt], **extra[mt]} for mt in POSTHOC} | {m: scored[m] for m in METHODS if m not in POSTHOC}),
            "patterns": pattern_summary(cases, results),
            "seconds": round(time.perf_counter() - t0, 1),
        }
        print(name, "done in", report["suites"][name]["seconds"], "s", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    write_atomic(OUT / "results.json", json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    print_summary(report)
    if not args.no_charts:
        charts = importlib.import_module("turn_charts")
        charts.write_all(data["fresh"], cache["fresh"], OUT, _mods(), frame_of, DELIVERED, classify, write_atomic)


def write_atomic(path: Path, text: str) -> None:
    """Write beside the target, then replace it, so a reader never sees a half-written file."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def print_summary(report: dict[str, Any]) -> None:
    for name, s in report["suites"].items():
        print(f"\n== {name}: {s['groups']} paths, {s['cases']} cases, {s['major']} major turns")
        for mt in METHODS:
            r = s["table"][mt][f"{DELIVERED[mt]:g}"]
            print(f"{mt:6s} delivered {DELIVERED[mt]:g}: TP {r['tp']} FN {r['fn']} FP {r['fp']} ({r['fp_per_1000']:.2f}/1000) lag {r['median_signal_lag']}")
        for ref, mres in s["matched"].items():
            hr = {k: (round(v, 3) if v is not None else None) for k, v in mres["hit_rate"].items()}
            print(f" at FP of {ref} ({mres['fp_per_1000']:.2f}/1000): hit {hr}")
            for k, v in mres["diff"].items():
                if v:
                    print(f"   {k}: {v['diff']:+.3f} CI {np.round(v['ci95'], 3) if v['ci95'] else None}  earlier {mres['earlier'][k]}")


if __name__ == "__main__":
    main()
