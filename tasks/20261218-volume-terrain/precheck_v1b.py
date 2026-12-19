"""Data-entry pre-check for the volume-terrain study (mission V1b; card section 5).

Read-only. Two parts, neither of which reads an outcome:

1. Every corporate action of the PR17 universe with an ex-date in the study window is matched to
   the announcement versions the producer saved at the time: its raw snapshot files of the
   TWSE/TPEx result tables. A file's modification time is when its current content was written,
   so a version counts as public from the first session whose 13:30 close comes after that time.
   The factor of a version is reference price / previous close from that file, the same formula
   the producer's `price_factor` uses, compared with the fixed generation's factor (relative error
   <= 1e-9). `fetched_at`, `source`, `factor_method` and `evidence_status` are not evidence.
2. A bound on V1b from the evidence rule alone: for every valid, qualified decision day, whether
   all actions from the decision's first used row (`decision_span`) to that day were known at its
   close. The per-segment rebuild check can only add unknowns, so the share reported is a lower
   bound on what phase one would mark unknown.

Usage:
    PYTHONPATH=. uv run python tasks/20261218-volume-terrain/precheck_v1b.py --out .tmp/volume-terrain-precheck
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core import maintained_adjusted_daily as mad
from research_core import momentum_only_v1 as mo
from research_core import pattern_scan_inputs_v1 as psi
from research_core import volume_terrain_v1 as vt
from research_core.live_producer import assert_producer_idle
from research_core.producer_data import producer_data_root
from research_core.strength_flags_run_v1 import representative_codes

LOGGER = logging.getLogger("volume_terrain.precheck")
START = cast(pd.Timestamp, pd.Timestamp("2010-01-04"))
CUTOFF = cast(pd.Timestamp, pd.Timestamp("2026-10-12"))
CLOSE_HOUR, CLOSE_MINUTE = 13, 30
SCORING_FIRST_YEAR = vt.FIRST_YEAR

# folder -> (date field, code field, previous-close field, reference-price field), each a list of accepted names
SOURCES: dict[str, tuple[list[str], list[str], list[str], list[str]]] = {
    "twse/twt49u": (["資料日期"], ["股票代號"], ["除權息前收盤價"], ["除權息參考價"]),
    "twse/twtauu": (["恢復買賣日期"], ["股票代號"], ["停止買賣前收盤價格"], ["恢復買賣參考價"]),
    "twse/twtcau": (["恢復買賣日期"], ["ETF代號", "證券代號"], ["停止買賣前收盤價格"], ["恢復買賣參考價"]),
    "tpex/exdailyq": (["除權息日期"], ["代號"], ["除權息前收盤價"], ["除權息參考價"]),
    "tpex/revivt": (["恢復買賣日期"], ["股票代號"], ["最後交易日之收盤價格"], ["減資恢復買賣開始日參考價格"]),
    "tpex/etfsplit": (["恢復買賣日期"], ["證券代號"], ["最後交易日之收盤價格"], ["恢復買賣開始參考價"]),
    "tpex/etfrvs": (["恢復買賣日期"], ["證券代號"], ["最後交易日之收盤價格"], ["恢復買賣開始參考價"]),
}


@dataclass(frozen=True)
class Seen:
    code: str
    ex_date: pd.Timestamp
    factor: float
    captured: datetime
    file: str


def roc_date(text: str) -> pd.Timestamp | None:
    digits = re.findall(r"\d+", str(text))
    if len(digits) == 1 and len(digits[0]) == 7:
        digits = [digits[0][:3], digits[0][3:5], digits[0][5:]]
    if len(digits) < 3:
        return None
    try:
        return cast(pd.Timestamp, pd.Timestamp(int(digits[0]) + 1911, int(digits[1]), int(digits[2])))
    except ValueError:
        return None


def number(text: Any) -> float:
    try:
        return float(str(text).replace(",", "").strip())
    except ValueError:
        return float("nan")


def _tables(payload: dict[str, Any]) -> list[tuple[list[str], list[list[Any]]]]:
    if "fields" in payload and "data" in payload:
        return [(payload["fields"], payload["data"])]
    return [(t.get("fields", []), t.get("data", [])) for t in payload.get("tables", []) if isinstance(t, dict)]


def _column(fields: list[str], names: list[str]) -> int | None:
    for name in names:
        if name in fields:
            return fields.index(name)
    return None


def read_snapshots(raw_root: Path) -> tuple[list[Seen], dict[str, Any]]:
    seen: list[Seen] = []
    report: dict[str, Any] = {}
    for folder, names in SOURCES.items():
        directory = raw_root / folder
        files = sorted(directory.glob("*.json")) if directory.is_dir() else []
        rows = unreadable = 0
        captures = []
        for path in files:
            captured = datetime.fromtimestamp(path.stat().st_mtime)
            captures.append(captured)
            payload = json.loads(path.read_text(encoding="utf-8"))
            for fields, data in _tables(payload):
                index = [_column(fields, n) for n in names]
                if any(i is None for i in index) and data:
                    unreadable += 1
                    LOGGER.warning("unrecognised fields in %s: %s", path.name, fields)
                    continue
                if not data:
                    continue
                di, ci, pi, ri = (cast(int, i) for i in index)
                for row in data:
                    date, previous, reference = roc_date(row[di]), number(row[pi]), number(row[ri])
                    if date is None or not (np.isfinite(previous) and previous > 0 and np.isfinite(reference) and reference > 0):
                        continue
                    seen.append(Seen(str(row[ci]).strip(), date, reference / previous, captured, f"{folder}/{path.name}"))
                    rows += 1
        report[folder] = {
            "files": len(files),
            "rows": rows,
            "unreadable_tables": unreadable,
            "first_capture": min(captures).isoformat(timespec="minutes") if captures else None,
            "last_capture": max(captures).isoformat(timespec="minutes") if captures else None,
        }
        LOGGER.info("%s files=%d rows=%d", folder, len(files), rows)
    return seen, report


def session_of(captured: datetime, sessions: pd.DatetimeIndex) -> pd.Timestamp | None:
    """First session whose 13:30 close comes after `captured`; None past the calendar."""
    after_close = (captured.hour, captured.minute) >= (CLOSE_HOUR, CLOSE_MINUTE)
    position = _position(sessions, np.datetime64(captured.date(), "ns"), "right" if after_close else "left")
    return _at(sessions, position) if position < len(sessions) else None


def _position(index: pd.DatetimeIndex, value: np.datetime64 | pd.Timestamp, side: str = "left") -> int:
    target = value.to_datetime64() if isinstance(value, pd.Timestamp) else value
    return int(np.searchsorted(index.to_numpy(dtype="datetime64[ns]"), target, side="right" if side == "right" else "left"))


def _at(index: pd.DatetimeIndex, position: int) -> pd.Timestamp:
    return cast(pd.Timestamp, index[position])


def versions_of(rows: list[Seen], sessions: pd.DatetimeIndex) -> tuple[vt.AnnouncementVersion, ...]:
    """Runs of one factor in capture order. A run stands from its first capture until the session after its last capture
    whenever a different factor follows (when exactly it was replaced is not observed)."""
    ordered = sorted(rows, key=lambda s: s.captured)
    runs: list[list[Seen]] = []
    for item in ordered:
        if runs and abs(item.factor / runs[-1][-1].factor - 1) <= vt.REL_TOL:
            runs[-1].append(item)
        else:
            runs.append([item])
    result = []
    for k, run in enumerate(runs):
        public = session_of(run[0].captured, sessions)
        if public is None:
            continue
        superseded = session_of(run[-1].captured, sessions) if k + 1 < len(runs) else None
        result.append(vt.AnnouncementVersion(public_on=public, factor=run[0].factor, superseded_on=superseded))
    return tuple(result)


def known_mask(dates: pd.DatetimeIndex, action: vt.ActionEvidence) -> np.ndarray:
    """`vt.action_known(action, day)` for every day at once: some version with the generation's factor stands at its close."""
    mask = np.zeros(len(dates), dtype=bool)
    if not (np.isfinite(action.factor) and action.factor > 0):
        return mask
    for version in action.versions:
        if np.isfinite(version.factor) and version.factor > 0 and abs(version.factor / action.factor - 1) <= vt.REL_TOL:
            standing = dates >= version.public_on
            if version.superseded_on is not None:
                standing &= dates < version.superseded_on
            mask |= standing
    return mask


def known_from(action: vt.ActionEvidence, sessions: pd.DatetimeIndex) -> pd.Timestamp | None:
    """First session on or after the ex-date at whose close the action is known; None if never within the calendar."""
    tail = sessions[_position(sessions, action.ex_date) :]
    hits = np.flatnonzero(known_mask(tail, action))
    return _at(tail, int(hits[0])) if len(hits) else None


def classify(actions: pd.DataFrame, seen: list[Seen], sessions: pd.DatetimeIndex) -> tuple[pd.DataFrame, dict[tuple[str, pd.Timestamp], vt.ActionEvidence]]:
    by_key: dict[tuple[str, pd.Timestamp], list[Seen]] = defaultdict(list)
    for sighting in seen:
        by_key[(sighting.code, sighting.ex_date)].append(sighting)
    evidence: dict[tuple[str, pd.Timestamp], vt.ActionEvidence] = {}
    records = []
    for code, raw_date, event_type, price_factor in actions[["code", "ex_date", "event_type", "price_factor"]].itertuples(index=False, name=None):
        ex_date = cast(pd.Timestamp, pd.Timestamp(raw_date))
        key = (str(code), ex_date)
        rows = by_key.get(key, [])
        versions = versions_of(rows, sessions)
        item = vt.ActionEvidence(ex_date=ex_date, factor=float(price_factor), versions=versions)
        evidence[key] = item
        first = known_from(item, sessions)
        next_position = _position(sessions, ex_date, "right")
        after = _at(sessions, next_position) if next_position < len(sessions) else None
        if not rows:
            label = "no_saved_row"
        elif not any(abs(v.factor / item.factor - 1) <= vt.REL_TOL for v in versions):
            label = "factor_conflict"
        elif first is None or first > CUTOFF:
            label = "known_only_after_cutoff"
        elif after is not None and first <= after:
            label = "known_next_session"
        else:
            label = "known_later"
        captures = sorted(s.captured for s in rows)
        records.append({
            "code": str(code),
            "ex_date": ex_date.date().isoformat(),
            "event_type": event_type,
            "factor": item.factor,
            "class": label,
            "known_from": None if first is None else first.date().isoformat(),
            "versions": len(versions),
            "first_capture": captures[0].isoformat(timespec="minutes") if captures else None,
            "snapshots": len(rows),
        })
    return pd.DataFrame(records), evidence


def read_stock_frames(codes: list[str], generation: str, calendar: pd.DatetimeIndex) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    columns = ["Open", "High", "Low", "Close", "Quality", "VolumeLots", "RawClose"]
    reference, record = mad.read_adjusted_daily("reference_factor_adjusted", codes=codes, generation=generation, as_of=CUTOFF, calendar=calendar)
    permanent, _ = mad.read_adjusted_daily("permanent_adjusted", codes=codes, generation=generation, as_of=CUTOFF, calendar=calendar)
    missing = [c for c in columns if c not in reference]
    if missing:
        raise ValueError(f"reference frame lacks {missing}")
    return reference, permanent, record


def span_starts(rows: vt.Rows) -> np.ndarray:
    """`vt.decision_span(rows, d)` for every row (-1 where it is None), vectorised."""
    n = len(rows)
    positions = np.arange(n)
    last_invalid = np.maximum.accumulate(np.where(~rows.price_valid, positions, -1))
    run_start = np.concatenate([[0], last_invalid[:-1] + 1])
    starts = np.maximum(0, np.minimum(positions - vt.vbp.WINDOW, run_start))
    return np.where(rows.valid, starts, -1)


def known_days(rows: vt.Rows, actions: list[vt.ActionEvidence]) -> tuple[np.ndarray, np.ndarray]:
    """(evidence_ok[d], unproven[d]): every action with an ex-date in [decision_span(d), d] is known at d's close."""
    n = len(rows)
    ok = np.ones(n, dtype=bool)
    starts = span_starts(rows)
    positions = np.arange(n)
    for action in actions:
        e = _position(rows.dates, action.ex_date)
        if e >= n:
            continue
        in_span = (positions >= e) & (starts >= 0) & (starts <= e)
        ok &= ~(in_span & ~known_mask(rows.dates, action))
    return ok, vt.unproven_mask(rows.dates, actions)


def check_against_reference(rows: vt.Rows, actions: list[vt.ActionEvidence], ok: np.ndarray, samples: int = 300) -> None:
    """Spot-check the vectorised forms against the module's own `decision_span`, `unknown_actions` and `action_known`."""
    starts = span_starts(rows)
    rng = np.random.default_rng(20261220)
    for day in rng.choice(len(rows), size=min(samples, len(rows)), replace=False):
        expected = vt.decision_span(rows, int(day))
        assert (expected is None and starts[day] == -1) or expected == starts[day], (day, expected, starts[day])
        if expected is None:
            continue
        unknown = vt.unknown_actions(actions, _at(rows.dates, expected), _at(rows.dates, int(day)))
        assert ok[day] == (not unknown), (day, ok[day], len(unknown))


def _frame_of(table: pd.DataFrame, code: str, calendar: pd.DatetimeIndex) -> pd.DataFrame:
    part = table.loc[table["Code"] == code] if "Code" in table else table.xs(code, level=0)
    part = part.set_index("Date") if "Date" in part else part
    part.index = pd.DatetimeIndex(part.index)
    return part.reindex(calendar)


def day_bound(
    codes: list[str], evidence: dict[tuple[str, pd.Timestamp], vt.ActionEvidence], generation: str, calendar: pd.DatetimeIndex, chunk: int
) -> dict[str, Any]:
    totals: Counter[tuple[int, str]] = Counter()
    unproven_rows = 0
    per_stock = []
    actions_by_code: dict[str, list[vt.ActionEvidence]] = defaultdict(list)
    for (code, _), item in evidence.items():
        actions_by_code[code].append(item)
    record: dict[str, Any] = {}
    checks_left = 25
    for start in range(0, len(codes), chunk):
        batch = codes[start : start + chunk]
        t0 = time.perf_counter()
        reference, permanent, record = read_stock_frames(batch, generation, calendar)
        for code in batch:
            prepared = _frame_of(reference, code, calendar)
            share = cast(pd.Series, _frame_of(permanent, code, calendar)["restatement_factor"])
            rows = vt.Rows.from_prepared(prepared, share)
            eligible = psi.daily_qualification(prepared, ordinary_reference=True)["base_eligible"].to_numpy(dtype=bool)
            stock_actions = sorted(actions_by_code.get(code, []), key=lambda a: a.ex_date)
            ok, unproven = known_days(rows, stock_actions)
            if checks_left > 0:
                check_against_reference(rows, stock_actions, ok)
                checks_left -= 1
            unproven_rows += int(unproven.sum())
            counted = eligible & rows.valid
            years = rows.dates.to_numpy(dtype="datetime64[Y]").astype(np.int64) + 1970
            for year in np.unique(years[counted]):
                mask = counted & (years == year)
                totals[(int(year), "days")] += int(mask.sum())
                totals[(int(year), "unknown")] += int((mask & ~ok).sum())
            scoring = counted & (years >= SCORING_FIRST_YEAR)
            per_stock.append({"code": code, "days": int(scoring.sum()), "unknown": int((scoring & ~ok).sum())})
        LOGGER.info("bound %d/%d codes in %.1fs", min(start + chunk, len(codes)), len(codes), time.perf_counter() - t0)
    years = sorted({y for y, _ in totals})
    by_year = {str(y): {"qualified_days": totals[(y, "days")], "evidence_unknown": totals[(y, "unknown")]} for y in years}
    days = sum(totals[(y, "days")] for y in years if y >= SCORING_FIRST_YEAR)
    unknown = sum(totals[(y, "unknown")] for y in years if y >= SCORING_FIRST_YEAR)
    stocks = pd.DataFrame(per_stock)
    return {
        "price_record": {k: record.get(k) for k in ("family", "generation", "asof", "basis")},
        "by_year": by_year,
        "scoring_years": {"from": SCORING_FIRST_YEAR, "qualified_days": days, "evidence_unknown": unknown, "share": unknown / days if days else None},
        "unproven_rows": unproven_rows,
        "stocks_with_all_scoring_days_unknown": int(((stocks["days"] > 0) & (stocks["unknown"] == stocks["days"])).sum()),
        "stocks_with_scoring_days": int((stocks["days"] > 0).sum()),
    }


def probe_scan(codes: list[str], evidence: dict[tuple[str, pd.Timestamp], vt.ActionEvidence], generation: str, calendar: pd.DatetimeIndex) -> dict[str, Any]:
    """Phase-one `scan` on a few stocks with evidence-only masks (no per-segment rebuild): a lower bound on V1b unknowns.

    No outcome is classified: `label_outcomes` is never called.
    """
    actions_by_code: dict[str, list[vt.ActionEvidence]] = defaultdict(list)
    for (code, _), item in evidence.items():
        actions_by_code[code].append(item)
    reference, permanent, _ = read_stock_frames(codes, generation, calendar)
    frames, seconds = [], {}
    for code in codes:
        prepared = _frame_of(reference, code, calendar)
        rows = vt.Rows.from_prepared(prepared, cast(pd.Series, _frame_of(permanent, code, calendar)["restatement_factor"]))
        eligible = psi.daily_qualification(prepared, ordinary_reference=True)["base_eligible"].to_numpy(dtype=bool)
        ok, unproven = known_days(rows, sorted(actions_by_code.get(code, []), key=lambda a: a.ex_date))
        t0 = time.perf_counter()
        result = vt.scan(rows, eligible=eligible, known=ok, unproven=unproven)
        seconds[code] = round(time.perf_counter() - t0, 3)
        frames.append(result.events.assign(code=code))
    events = pd.concat(frames, ignore_index=True)
    counts = vt.event_counts(events).reset_index()
    counts["v1b_share"] = counts["v1b_unknown"] / counts["main"]
    return {
        "codes": codes,
        "event_counts": counts.to_dict(orient="records"),
        "unknown_reasons": vt.unknown_reasons(events).to_dict(orient="records"),
        "scan_seconds": seconds,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--generation", default=None, help="adjusted-daily-v1 generation; default the current one")
    parser.add_argument("--codes", nargs="*", default=None, help="limit to these codes (probe)")
    parser.add_argument("--chunk", type=int, default=100)
    parser.add_argument("--skip-bound", action="store_true")
    parser.add_argument("--scan-probe", action="store_true", help="also scan the 20-stock probe list with evidence-only masks")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    assert_producer_idle()
    started = time.perf_counter()
    status = mad.current_generation(generation=args.generation)
    generation = status["generation"]
    generation_dir = mad.family_dir() / "generations" / generation
    sessions = pd.DatetimeIndex(pd.read_parquet(generation_dir / "calendar.parquet")["Date"])
    calendar = mo.pr17_calendar()
    universe = mo.pr17_codes()
    codes = universe if not args.codes else [c for c in universe if c in set(args.codes)]

    actions = pd.read_parquet(generation_dir / "actions.parquet")
    actions["code"] = actions["code"].astype(str)
    actions["ex_date"] = pd.to_datetime(actions["ex_date"])
    window = cast(pd.DataFrame, actions.loc[actions["code"].isin(list(codes)) & actions["ex_date"].between(START, CUTOFF)]).reset_index(drop=True)
    LOGGER.info("generation=%s actions in window=%d stocks=%d", generation, len(window), window["code"].nunique())

    raw_root = producer_data_root() / "raw"
    seen, snapshot_report = read_snapshots(raw_root)
    table, evidence = classify(window, seen, sessions)
    args.out.mkdir(parents=True, exist_ok=True)
    table.to_csv(args.out / "action_evidence.csv", index=False, encoding="utf-8")

    year = pd.to_datetime(table["ex_date"]).dt.year
    summary: dict[str, Any] = {
        "generation": generation,
        "window": [START.date().isoformat(), CUTOFF.date().isoformat()],
        "codes": len(codes),
        "actions": len(table),
        "action_stocks": int(table["code"].nunique()),
        "snapshots": snapshot_report,
        "classes": table["class"].value_counts().to_dict(),
        "classes_by_year": pd.crosstab(year, table["class"]).to_dict(orient="index"),
        "versions_changed": int((table["versions"] > 1).sum()),
    }
    if not args.skip_bound:
        summary["decision_day_bound"] = day_bound(codes, evidence, generation, calendar, args.chunk)
    if args.scan_probe:
        probe = representative_codes(codes)
        summary["probe_scan"] = probe_scan(probe, evidence, generation, calendar)
        print(pd.DataFrame(summary["probe_scan"]["event_counts"]).to_string(index=False))
    summary["wall_seconds"] = round(time.perf_counter() - started, 1)
    (args.out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    LOGGER.info("done in %.1fs -> %s", summary["wall_seconds"], args.out)
    print(json.dumps({k: summary[k] for k in ("actions", "classes", "versions_changed")}, ensure_ascii=False))
    if "decision_day_bound" in summary:
        print(json.dumps(summary["decision_day_bound"]["scoring_years"]))


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    main()
