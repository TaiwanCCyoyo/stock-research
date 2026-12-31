"""Check #177's Lei detectors against the written formulas, and trace where #197's false alarms come from.

Run from the repository root (after ``git fetch origin`` of the two commits named in
``../turn-compare/pinned.py``)::

    uv run --frozen python -B tasks/20261105-pattern-stops-high-multiples/evidence/lei-measure/measure.py

Three parts, all on synthetic bars (no market data, no study results):

1. Hand cases (``scripts/tests/fixtures/lei_formula_hand_cases.py``): each has an expected answer
   written from formulas.md.
2. Random bars: #177 ``44818a61`` against ``research_core/patterns/lei_formula_reference_v1.py``
   (loaded by path, research-only) on tick-rounded random walks with
   missing rows; every structure, LS/LP row, 2B bottom cell and W bottom day is compared.
3. False-alarm sources: #177 structures on #197's ``fresh`` suite, matched with #197's own
   rule (#196 ``align``, 5 days), split by what each structure looked like at its X bar.

Writes ``results.json`` next to the README in ``exploration/lei-measure/``.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
COMPARE = HERE.parent / "turn-compare"
sys.path.insert(0, str(COMPARE))


def _by_path(name: str, path: Path) -> Any:
    """Load a numpy-only module by file, so it never imports `research_core` before #177's pinned tree is in place."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ref: Any = _by_path("lei_formula_reference_v1", ROOT / "research_core/patterns/lei_formula_reference_v1.py")
hand_cases: Any = _by_path("lei_formula_hand_cases", ROOT / "scripts/tests/fixtures/lei_formula_hand_cases.py")

# turn-compare's loader (unpacks #177 44818a61 and #196 98c542f7) and #197's case generator
pinned: Any = importlib.import_module("pinned")
turn_cases: Any = importlib.import_module("turn_cases")

OUT = HERE.parents[1] / "exploration" / "lei-measure"
RANDOM_WALKS = 300
RANDOM_LENGTH = 1500
RANDOM_SEED = 20261221
GAP_PROB = 0.002
TICK = 0.05
TOL = 5


def _mods() -> dict[str, Any]:
    names = {
        "frame": "research_core.patterns.indicator_frame_v1",
        "bars": "research_core.patterns.scan_contract_v1",
        "structure": "research_core.patterns.lei_v1.structure",
        "rows": "research_core.patterns.lei_v1.entry_rows",
        "w": "research_core.patterns.lei_v1.w_bottom",
        "two_b": "research_core.patterns.lei_v1.two_b",
        "eval8": "wave8_eval",
    }
    return {k: importlib.import_module(v) for k, v in names.items()}


def frame_of(o: np.ndarray, h: np.ndarray, lo: np.ndarray, c: np.ndarray, quality: np.ndarray, m: dict[str, Any]) -> pd.DataFrame:
    index = pd.bdate_range("2000-01-03", periods=len(c))
    prepared = pd.DataFrame({"Open": o, "High": h, "Low": lo, "Close": c, "Quality": quality, "VolumeLots": 1000.0}, index=index)
    return m["frame"].detector_frame("SYN", prepared)


def arrays(bars: Any) -> tuple[np.ndarray, ...]:
    h, lo, c, atr, sma60 = (bars.values(k) for k in ("High", "Low", "Close", "ATR14", "SMA60"))
    valid = np.array([bars.complete(i, i) for i in range(len(bars))], dtype=bool)
    return h, lo, c, atr, sma60, valid


# ---------------------------------------------------------------- what #177 says

TWO_B_KEYS = ("a_x", "a_z", "a_level", "b", "b_price", "c", "c_price", "reclaim")
LW_KEYS = ("l1_x", "l1_z", "t_x", "t_z", "l2_x", "l2_z", "neckline")
SETS = ("bottoms", "tops", "ls", "lp", "rows_unknown", "two_b_unknown", "lw_unknown")
MAPS = ("two_b", "lw")


def _pick(details: tuple[tuple[str, Any], ...], keys: tuple[str, ...]) -> tuple[float, ...]:
    d = dict(details)
    return tuple(float(d[k]) for k in keys)


def lei_view(bars: Any, m: dict[str, Any]) -> dict[str, Any]:
    ss = m["structure"].find_structures(bars)
    rows = m["rows"].scan(bars, ss)
    two: dict[tuple[str, int], tuple[float, ...]] = {}
    two_unknown: set[tuple[str, int]] = set()
    for side in ("bottom", "top"):
        scan = m["two_b"].scan(bars, side, ss)
        for e in scan.events:
            two[(e.subtype_id, int(e.t0))] = _pick(e.details, TWO_B_KEYS)
        two_unknown |= {(sid, int(day)) for sid, day, _ in scan.unknown_reasons}
    w = m["w"].scan(bars, ss)
    return {
        "bottoms": {(s.x, s.y, s.z, s.level) for s in ss.bottoms},
        "tops": {(s.x, s.y, s.z, s.level) for s in ss.tops},
        "invalid": {(s.side, s.z): s.invalid_at for s in (*ss.bottoms, *ss.tops)},
        "ls": {int(e.t0) for e in rows.events if e.subtype_id == m["rows"].LS_ID},
        "lp": {int(e.t0) for e in rows.events if e.subtype_id == m["rows"].LP_ID},
        "rows_unknown": {(sid, int(day)) for sid, day, _ in rows.unknown_reasons},
        "two_b": two,
        "two_b_unknown": two_unknown,
        "lw": {int(e.t0): _pick(e.details, LW_KEYS) for e in w.events},
        "lw_unknown": {int(day) for _, day, _ in w.unknown_reasons},
    }


def ref_view(bars: Any) -> dict[str, Any]:
    h, lo, c, atr, sma60, valid = arrays(bars)
    return ref.view(h, lo, c, atr, sma60, bars.values("SMA240"), valid)


def compare(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Per item: counts and the entries only one side has (a = reference, b = #177)."""
    out: dict[str, Any] = {}
    for key in SETS:
        only_ref, only_lei = sorted(a[key] - b[key]), sorted(b[key] - a[key])
        out[key] = {
            "ref": len(a[key]),
            "lei": len(b[key]),
            "n_only_ref": len(only_ref),
            "n_only_lei": len(only_lei),
            "only_ref": only_ref[:5],
            "only_lei": only_lei[:5],
        }
    for key in MAPS:
        ka, kb = set(a[key]), set(b[key])
        differ = sorted(k for k in ka & kb if a[key][k] != b[key][k])
        out[key] = {
            "ref": len(ka),
            "lei": len(kb),
            "n_only_ref": len(ka - kb),
            "n_only_lei": len(kb - ka),
            "n_anchor_differ": len(differ),
            "only_ref": sorted(ka - kb)[:5],
            "only_lei": sorted(kb - ka)[:5],
            "anchor_differ": [{"key": k, "ref": a[key][k], "lei": b[key][k]} for k in differ[:5]],
        }
    shared = set(a["invalid"]) & set(b["invalid"])
    out["invalid_at"] = {"compared": len(shared), "differ": sum(a["invalid"][k] != b["invalid"][k] for k in shared)}
    return out


def clean(diff: dict[str, Any]) -> bool:
    sets_ok = all(diff[k]["n_only_ref"] == 0 and diff[k]["n_only_lei"] == 0 for k in (*SETS, *MAPS))
    return sets_ok and all(diff[k]["n_anchor_differ"] == 0 for k in MAPS) and diff["invalid_at"]["differ"] == 0


def subtype_counts(view: dict[str, Any]) -> Counter[str]:
    """Events per family, so a report can show which flavors were exercised at all."""
    out: Counter[str] = Counter()
    for sid, _ in view["two_b"]:
        out["2B_top" if sid.startswith("2B_top") else ("2B_bottom_dev" if sid.endswith("_dev") else "2B_bottom")] += 1
    return out


# ---------------------------------------------------------------- part 1: hand cases


def run_hand(m: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for case in hand_cases.cases():
        o, h, lo, c = case["ohlc"]
        frame = frame_of(o, h, lo, c, case["quality"], m)
        bars = m["bars"].Bars.from_frame(frame)
        atr = bars.values("ATR14")
        assert all(abs(atr[i] - 1.0) < 1e-12 for i in case["atr_one"]), f"{case['id']}: ATR at the checked bars is not 1.0"
        got = {"lei": lei_view(bars, m), "ref": ref_view(bars)}
        verdict = {}
        for who, view in got.items():
            verdict[who] = {k: hand_cases.observe(view, k) for k in case["expect"]}
        ok = {who: all(verdict[who][k] == v for k, v in case["expect"].items()) for who in got}
        rows.append({
            "id": case["id"],
            "checks": case["checks"],
            "expect": case["expect"],
            "lei": verdict["lei"],
            "ref": verdict["ref"],
            "lei_ok": ok["lei"],
            "ref_ok": ok["ref"],
        })
    return rows


# ---------------------------------------------------------------- part 2: random bars


BASE_DRIFTS = (-0.003, -0.001, 0.0, 0.001, 0.003)
# Added with the review round of 2026-12-21: long steep declines, so that closes reach half of
# SMA240 and the 2B deviation flavor is exercised at all (the base batch is unchanged).
DECLINE_DRIFTS = (-0.008, -0.005, -0.002, 0.0, 0.002)
BATCHES = (("base", RANDOM_SEED, RANDOM_WALKS, BASE_DRIFTS), ("deep_decline", RANDOM_SEED + 1, 100, DECLINE_DRIFTS))


def random_walk(rng: np.random.Generator, n: int, drifts: tuple[float, ...] = BASE_DRIFTS) -> tuple[np.ndarray, ...]:
    drift = np.zeros(n)
    t = 0
    while t < n:
        span = int(rng.integers(40, 200))
        drift[t : t + span] = rng.choice(drifts)
        t += span
    vol = rng.uniform(0.012, 0.028)
    c = 50.0 * np.exp(np.cumsum(drift + rng.normal(0, vol, n)))
    o = np.empty(n)
    o[0] = c[0]
    o[1:] = c[:-1] * (1 + rng.normal(0, vol * 0.3, n - 1))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, vol * 0.5, n)))
    lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, vol * 0.5, n)))
    o, c = np.round(o / TICK) * TICK, np.round(c / TICK) * TICK
    h = np.maximum(np.ceil(h / TICK) * TICK, np.maximum(o, c))
    lo = np.minimum(np.floor(lo / TICK) * TICK, np.minimum(o, c))
    lo = np.maximum(lo, TICK)  # a deep decline must not reach a zero or negative price
    quality = rng.random(n) > GAP_PROB
    return o, h, lo, c, quality


def run_random(m: dict[str, Any]) -> dict[str, Any]:
    report: dict[str, Any] = {}
    for name, seed, walks, drifts in BATCHES:
        rng = np.random.default_rng(seed)
        totals: Counter[str] = Counter()
        bad: list[dict[str, Any]] = []
        for walk in range(walks):
            o, h, lo, c, quality = random_walk(rng, RANDOM_LENGTH, drifts)
            bars = m["bars"].Bars.from_frame(frame_of(o, h, lo, c, quality, m))
            a, b = ref_view(bars), lei_view(bars, m)
            diff = compare(a, b)
            for key in (*SETS, *MAPS):
                for field in ("ref", "lei", "n_only_ref", "n_only_lei"):
                    totals[f"{key}.{field}"] += diff[key][field]
            for key in MAPS:
                totals[f"{key}.n_anchor_differ"] += diff[key]["n_anchor_differ"]
            totals["invalid_at.compared"] += diff["invalid_at"]["compared"]
            totals["invalid_at.differ"] += diff["invalid_at"]["differ"]
            for family, count in subtype_counts(b).items():
                totals[f"events.{family}"] += count
            for name_, count in a["stats"].items():
                totals[f"exercised.{name_}"] += count
            if not clean(diff):
                totals["walks_with_difference"] += 1
                if len(bad) < 5:
                    bad.append({"walk": walk, "diff": diff})
        report[name] = {
            "walks": walks,
            "length": RANDOM_LENGTH,
            "seed": seed,
            "drifts": drifts,
            "gap_prob": GAP_PROB,
            "tick": TICK,
            "totals": dict(sorted(totals.items())),
            "examples": bad,
        }
    return report


# ---------------------------------------------------------------- part 3: where #197's false alarms come from


def _features(s: Any, h: np.ndarray, lo: np.ndarray, atr: np.ndarray) -> dict[str, Any]:
    bottom = s.side == "bottom"
    x = s.x
    own = (h[x] - lo[x]) / atr[x]
    first = max(0, x - 59)
    extreme_60 = lo[x] <= lo[first : x + 1].min() if bottom else h[x] >= h[first : x + 1].max()
    before = slice(max(0, x - 20), x)
    prior = ((h[before].max() - lo[x]) if bottom else (h[x] - lo[before].min())) / atr[x] if x > 0 else np.nan
    return {"own_bar_atr": float(own), "extreme_60": bool(extreme_60), "prior_move_atr": float(prior), "size_atr": float(s.size_atr), "lag": int(s.z - s.x)}


def _bucket(value: float, edges: tuple[float, ...]) -> str:
    for lo_e, hi_e in zip(edges, edges[1:]):
        if lo_e <= value < hi_e:
            return f"{lo_e:g}-{hi_e:g}"
    return f">={edges[-1]:g}"


def run_false_alarms(m: dict[str, Any]) -> dict[str, Any]:
    align = m["eval8"].align
    rows: list[dict[str, Any]] = []
    truths = 0
    scored_days = 0
    cases = 0
    for case in turn_cases.fresh_cases():
        b = case["b"]
        frame = frame_of(b[0], b[1], b[2], b[3], np.ones(b.shape[1], dtype=bool), m)
        bars = m["bars"].Bars.from_frame(frame)
        h, lo, _, atr, _, _ = arrays(bars)
        ss = m["structure"].find_structures(bars)
        lo_w, hi_w = case["start"], case["end"] - turn_cases.TAIL
        truth = [(d, s) for d, s in case["turns"] if lo_w <= d <= hi_w]
        structs = sorted((s for s in (*ss.bottoms, *ss.tops) if lo_w <= s.x <= hi_w and s.z <= case["end"]), key=lambda s: (s.z, s.x))
        Signal = type("Signal", (), {})  # #196 align reads .peak, .decision, .sign
        sig = []
        for s in structs:
            obj = Signal()
            obj.peak, obj.decision, obj.sign = s.x, s.z, (-1 if s.side == "bottom" else 1)  # type: ignore[attr-defined]
            sig.append(obj)
        pairs = align(truth, sig, TOL)
        matched = {j for _, j in pairs}
        truths += len(truth)
        cases += 1
        scored_days += hi_w - lo_w + 1
        for j, s in enumerate(structs):
            sign = -1 if s.side == "bottom" else 1
            regime = int(case["regime"][s.x])
            expect = 1 if s.side == "bottom" else -1  # the direction a correct call starts
            near_minor = any(ms == sign and abs(md - s.x) <= TOL for md, ms in case["minor"])
            rows.append({
                "hit": j in matched,
                "side": s.side,
                "near_minor": near_minor,
                "context": "with_turn" if regime == expect else ("against" if regime == -expect else "range"),
                **_features(s, h, lo, atr),
            })
    frame = pd.DataFrame(rows)
    fa = frame[~frame["hit"]]
    per_k = 1000 / scored_days

    def table(col: str) -> list[dict[str, Any]]:
        out = []
        for key, grp in frame.groupby(col, sort=True):
            out.append({
                col: key,
                "structures": int(len(grp)),
                "hits": int(grp["hit"].sum()),
                "false_alarms": int((~grp["hit"]).sum()),
                "fa_per_1000": round(float((~grp["hit"]).sum() * per_k), 1),
            })
        return out

    frame["prior_bucket"] = [_bucket(v, (0, 1.5, 3, 5, 8)) for v in frame["prior_move_atr"]]
    frame["own_bar_bucket"] = [_bucket(v, (0, 1, 1.5, 2)) for v in frame["own_bar_atr"]]
    frame["size_bucket"] = [_bucket(v, (1.5, 2, 3, 5, 8)) for v in frame["size_atr"]]
    kinds = {"against": "against_trend", "range": "in_range", "with_turn": "with_turn_other"}
    frame["kind"] = ["minor_pullback" if near else kinds[ctx] for near, ctx in zip(frame["near_minor"], frame["context"], strict=True)]
    return {
        "suite": "fresh",
        "cases": cases,
        "scored_days": scored_days,
        "true_turns": truths,
        "structures": int(len(frame)),
        "hits": int(frame["hit"].sum()),
        "false_alarms": int(len(fa)),
        "fa_per_1000": round(len(fa) * per_k, 1),
        "by_kind": table("kind"),
        "by_extreme_60": table("extreme_60"),
        "by_prior_move_atr": table("prior_bucket"),
        "by_own_bar_atr": table("own_bar_bucket"),
        "by_size_atr": table("size_bucket"),
        "lag_median_hits": float(np.median(np.asarray(frame["lag"][frame["hit"]], dtype=float))),
        "lag_median_false": float(np.median(np.asarray(fa["lag"], dtype=float))),
    }


def main() -> None:
    started = time.time()
    run, entries = pinned.prepare()
    try:
        pinned.use(entries)
        m = _mods()
        pinned.check_loaded(m, entries)
        report = {
            "commits": pinned.commits(),
            "hand_cases": run_hand(m),
            "random": run_random(m),
            "false_alarms": run_false_alarms(m),
        }
    finally:
        pinned.cleanup(run)
    report["seconds"] = round(time.time() - started, 1)
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = OUT / "results.json.tmp"
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    tmp.replace(OUT / "results.json")
    hand = report["hand_cases"]
    print("hand cases:", sum(r["lei_ok"] for r in hand), "/", len(hand), "#177;", sum(r["ref_ok"] for r in hand), "/", len(hand), "reference")
    for name, batch in report["random"].items():
        print("random", name, json.dumps(batch["totals"]))
    fa = report["false_alarms"]
    print("false alarms:", fa["false_alarms"], "of", fa["structures"], "per1000", fa["fa_per_1000"])
    failed = [r["id"] for r in hand if not (r["lei_ok"] and r["ref_ok"])]
    differing = {name: b["totals"].get("walks_with_difference", 0) for name, b in report["random"].items()}
    if failed or any(differing.values()):
        # results.json is kept with the examples; a difference is an acceptance failure, not a report line
        print("ACCEPTANCE FAILED: hand cases", failed, "walks with a difference", differing, file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
