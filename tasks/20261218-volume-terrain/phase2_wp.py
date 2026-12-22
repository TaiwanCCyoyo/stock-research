"""Phase two (WP1 + WP2) of the volume-terrain study: label the phase-one events and score the four comparisons.

One-off runner of this study. The exposure of the phase-two run was registered first in
`docs/en/research-registry.json` (taiwan-price-strategy, 2010-01-04 to 2026-10-12); the phase-one events
(generation, population, criteria) are fixed and are not recomputed: this runner reads them from the shared
root, verifies their SHA-256 and row count, and only adds what phase one left out.

Stage A (per stock, bounded process pool): re-read both bases of the same generation, rebuild the rows,
check that every phase-one event lines up with them (dates, complete dates, frozen ATR, band edges), label
outcomes with `volume_terrain_v1.label_outcomes`, fill the relative volume phase one left empty, add the
P4 fields (`after3`, `before3`) and the P1 band samples. Stage B (full mode only): the rolling Brier
comparison and judgement of V4 for touch/cross x up/down, plus the report-only descriptions (P1, P4, P5,
secondary version, excluding undecided).

Agent defaults (not owner decisions):
- P1 samples every 20th row (`position % 20 == 0`) that is `base_eligible`; SMA20/60/120 are recomputed with
  `technical_daily_v1.compute_technical` (the shared table's definition) on the same reference rows as the
  bands; "in band" is `band.low <= SMA <= band.high`.
- Relative volume is `VolumeLots / volume20_prior` at the session before the event day (scan's own rule);
  non-finite or `volume20_prior <= 0` is NaN.
- P4 population is the comparison's main known cross events; tertile cut points are the 1/3 and 2/3 quantiles
  of their `test_ratio`; touches groups are 0, 1, 2 and 3+.
- P5 uses the full-sample rolling predictions of each comparison (no refit) on events whose CORE atoms are both 1.
- The secondary version keeps only events whose depth, dwell and relative volume are finite and reports how
  many were left out; it never feeds the verdict. `drop_one` runs only for an "improved" comparison.
- The generation hold is never released here; the operator releases it at closeout.

Usage:
    PYTHONPATH=. uv run python tasks/20261218-volume-terrain/phase2_wp.py probe --generation <g> --out <new folder>
    PYTHONPATH=. uv run python tasks/20261218-volume-terrain/phase2_wp.py full --generation <g> --out <new folder> --workers N
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import logging
import math
import os
import sys
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from pandas.testing import assert_frame_equal

from research_core import daily_conditions_v1, technical_daily_v1
from research_core import momentum_only_v1 as mo
from research_core import pattern_scan_inputs_v1 as psi
from research_core import volume_by_price_v1 as vbp
from research_core import volume_terrain_v1 as vt
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import current_generation, hold_generation, read_adjusted_daily
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, fingerprint_inputs, write_run_receipt
from research_core.scratch_runs import ScratchRun, create_run
from research_core.shared_data import shared_data_root
from research_core.strength_flags_run_v1 import representative_codes

LOGGER = logging.getLogger("volume_terrain.phase2")
SCRIPT = Path(__file__).resolve()
TASK_ID = "20261218-volume-terrain"
HOLDER = "volume-terrain"
MISSION = REPO_ROOT / "tasks" / TASK_ID / "mission.md"
CUTOFF = cast(pd.Timestamp, pd.Timestamp("2026-10-12"))
CAL = mo.pr17_calendar()
WORKER_COUNTS = (1, 2, 4)
MEMORY_SHARE = 0.5
HOLD_CHECK_EVERY = 100
LOG_EVERY = 50
REFERENCE_BASIS, PERMANENT_BASIS = "reference_factor_adjusted", "permanent_adjusted"
P1_STEP = 20
SMA_WINDOWS = (20, 60, 120)
QUANTILES = (0.1, 0.25, 0.5, 0.75, 0.9)

PHASE1_GENERATION = "2026-12-18-20261218T123059Z"
PHASE1_EVENTS = shared_data_root() / "tasks" / TASK_ID / "phase1" / "full" / "events.parquet"
PHASE1_EVENTS_SHA256 = "6c8ff811d2c692ee74342c36f6b70aba652feb1901a81b36618ae5f6a0ad2c32"  # pragma: allowlist secret (SHA-256 of the phase-one events)
PHASE1_EVENT_ROWS = 773262
HOLD_REASON = "volume-terrain phase two (WP1, WP2) labels the phase-one events on the same generation; release after the phase-two PR merges"

SCORED_COLUMNS = ["code", "date", "question", "direction", "year", "outcome", "p_base", "p_extended", "core_a1", "core_a2"]
P1_COLUMNS = ["code", "day", "date", "atr", "has_above", "has_below"]

AGENT_DEFAULTS = {
    "p1_sampling": "every 20th row (position % 20 == 0) that is base_eligible of daily_qualification(ordinary_reference=True)",
    "p1_sma_source": "SMA20/60/120 of compute_technical on the reference basis; in band = band.low <= SMA <= band.high, NaN without band or SMA",
    "rel_volume": "VolumeLots / volume20_prior at position day-1 (scan's rule); NaN if not finite or volume20_prior <= 0",
    "p4_population": "the comparison's main known cross events with finite after3 and before3 (spring table: all its main known events)",
    "p4_tertiles": "cut points are np.quantile(test_ratio, [1/3, 2/3]) of the comparison's main known cross events; touches groups 0, 1, 2, 3+",
    "p5": "scored rows with core_a1 == 1 and core_a2 == 1 from the full-sample models, no refit; judge is report-only",
    "secondary": "events with finite depth, dwell and rel_volume only (excluded count reported); report-only, never feeds the verdict",
    "drop_one": "computed only for a comparison whose verdict is improved",
    "generation_hold": "held at the start of each mode and never released by this script",
}


# --- shared helpers -------------------------------------------------------------------------------------


def _clean(value: Any) -> Any:
    """JSON-ready copy: numpy scalars to Python, non-finite floats to None, tuples to lists."""
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, np.ndarray):
        return _clean(value.tolist())
    if isinstance(value, np.generic):
        return _clean(value.item())
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (bool, int, str)) or value is None:
        return value
    if isinstance(value, pd.Timestamp):
        return None if pd.isna(value) else value.isoformat()
    if value is pd.NaT:
        return None
    return str(value)


def _dump(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(_clean(payload), ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _label(question: str, direction: int) -> str:
    return f"{question}:{'up' if direction == vt.UP else 'down'}"


def _prepare_out(path: Path) -> Path:
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise SystemExit(f"--out must be a new or empty folder: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%dt%H%M%S")


def _main_mask(events: pd.DataFrame) -> pd.Series:
    """The main sample, as in `volume_terrain_v1.event_counts`."""
    return events["eligible"].astype(bool) & ~(events["question"].eq(vt.CROSS) & events["gap_open"].astype(bool))


def _read_frames(code: str, generation: str, as_of: pd.Timestamp, calendar: pd.DatetimeIndex) -> tuple[pd.DataFrame, pd.DataFrame, list[dict[str, Any]]]:
    """Both bases of one code on `calendar`, with the index asserted equal to it."""
    frames: list[pd.DataFrame] = []
    records: list[dict[str, Any]] = []
    for basis in (REFERENCE_BASIS, PERMANENT_BASIS):
        rows, record = read_adjusted_daily(basis, codes=[code], generation=generation, as_of=as_of, calendar=calendar)
        prepared = rows.drop(columns="Code").set_index("Date").reindex(calendar)
        if not prepared.index.equals(calendar):
            raise AssertionError(f"{code} {basis}: index differs from the calendar")
        frames.append(prepared)
        records.append(record)
    return frames[0], frames[1], records


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_phase1_events() -> pd.DataFrame:
    """The phase-one events, after the SHA-256 and the row count are verified."""
    if not PHASE1_EVENTS.is_file():
        raise SystemExit(f"phase-one events not found: {PHASE1_EVENTS}")
    digest = _sha256(PHASE1_EVENTS)
    if digest != PHASE1_EVENTS_SHA256:
        raise SystemExit(f"phase-one events SHA-256 mismatch: {digest} != {PHASE1_EVENTS_SHA256}")
    events = pd.read_parquet(PHASE1_EVENTS)
    if len(events) != PHASE1_EVENT_ROWS:
        raise SystemExit(f"phase-one events rows {len(events)} != {PHASE1_EVENT_ROWS}")
    LOGGER.info("phase-one events verified: %d rows, sha256 %s", len(events), digest)
    return events


def _events_by_code(events: pd.DataFrame) -> dict[str, pd.DataFrame]:
    grouped = {str(k): v.reset_index(drop=True) for k, v in events.groupby("code", sort=False)}
    return grouped


# --- stage A: one stock ---------------------------------------------------------------------------------

Job = tuple[str, str, str, pd.DataFrame]


def _check_alignment(code: str, rows: vt.Rows, events: pd.DataFrame) -> dict[str, int]:
    """Every phase-one event must line up with the rows rebuilt here; raise on the first failure."""
    n = len(rows)
    dates = rows.dates.to_numpy(dtype="datetime64[ns]")
    day = events["day"].to_numpy(dtype=np.intp)
    complete_day = events["complete_day"].to_numpy(dtype=np.intp)
    freeze_day = events["freeze_day"].to_numpy(dtype=np.intp)
    selected_day = events["selected_day"].to_numpy(dtype=np.intp)
    direction = events["direction"].to_numpy(dtype=np.intp)
    count = len(events)
    # a. event dates
    got = events["date"].to_numpy(dtype="datetime64[ns]")
    bad = int((dates[day] != got).sum()) if count else 0
    if bad:
        raise AssertionError(f"{code}: {bad} of {count} events have a date that differs from rows.dates[day]")
    # b. complete dates where the session exists
    inside = complete_day < n
    beyond = int((~inside).sum())
    complete = events["complete_date"].to_numpy(dtype="datetime64[ns]")
    bad = int((dates[complete_day[inside]] != complete[inside]).sum()) if count else 0
    if bad:
        raise AssertionError(f"{code}: {bad} of {int(inside.sum())} events have a complete_date that differs from rows.dates[complete_day]")
    # c. frozen ATR
    frozen = events["frozen_atr"].to_numpy(dtype=np.float64)
    expected = rows.atr[freeze_day]
    bad = int((~((frozen == expected) | (np.isnan(frozen) & np.isnan(expected)))).sum()) if count else 0
    if bad:
        raise AssertionError(f"{code}: {bad} of {count} events have a frozen_atr that differs from rows.atr[freeze_day]")
    # d. band edges
    cache: dict[int, tuple[vbp.Band | None, vbp.Band | None]] = {}
    low, high = events["band_low"].to_numpy(dtype=np.float64), events["band_high"].to_numpy(dtype=np.float64)
    bad = 0
    for i in range(count):
        selected = int(selected_day[i])
        if selected not in cache:
            cache[selected] = vbp.bands_at(rows.bars, selected)
        band = cache[selected][1 if direction[i] == vt.UP else 0]
        if band is None or band.low != low[i] or band.high != high[i]:
            bad += 1
    if bad:
        raise AssertionError(f"{code}: {bad} of {count} events have a band that differs from bands_at(selected_day)")
    return {
        "events": count,
        "date_checked": count,
        "complete_checked": int(inside.sum()),
        "complete_beyond_end": beyond,
        "atr_checked": count,
        "band_checked": count,
    }


def _rel_volume(reference: pd.DataFrame, cond: pd.DataFrame) -> NDArray[np.float64]:
    volume = reference["VolumeLots"].to_numpy(dtype=np.float64, na_value=np.nan)
    prior = cond["volume20_prior"].to_numpy(dtype=np.float64, na_value=np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        rel = volume / prior
        return np.where(np.isfinite(rel) & np.isfinite(prior) & (prior > 0), rel, np.nan)


def _p4_fields(rows: vt.Rows, events: pd.DataFrame) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """after3/before3 of cross events in ATR units of the frozen ATR; NaN for touches and outside the rows."""
    n = len(rows)
    close = rows.bars.close
    day = events["day"].to_numpy(dtype=np.intp)
    cross = events["question"].eq(vt.CROSS).to_numpy(dtype=bool)
    direction = events["direction"].to_numpy(dtype=np.float64)
    atr = events["frozen_atr"].to_numpy(dtype=np.float64)
    after = np.full(len(events), np.nan)
    before = np.full(len(events), np.nan)
    ok_after = cross & (day + 3 < n)
    ok_before = cross & (day - 3 >= 0)
    with np.errstate(invalid="ignore", divide="ignore"):
        after[ok_after] = direction[ok_after] * (close[day[ok_after] + 3] - close[day[ok_after]]) / atr[ok_after]
        before[ok_before] = direction[ok_before] * (close[day[ok_before]] - close[day[ok_before] - 3]) / atr[ok_before]
    return after, before


def _p1_samples(code: str, reference: pd.DataFrame, daily: pd.DataFrame, rows: vt.Rows) -> pd.DataFrame:
    eligible = psi.daily_qualification(reference, ordinary_reference=True)["base_eligible"].to_numpy(dtype=bool)
    positions = [i for i in range(0, len(rows), P1_STEP) if eligible[i]]
    columns: dict[str, list[Any]] = {name: [] for name in P1_COLUMNS}
    for side in ("above", "below"):
        columns[f"{side}_width_atr"] = []
        columns[f"{side}_share"] = []
        for n in SMA_WINDOWS:
            columns[f"sma{n}_in_{side}"] = []
    smas = {n: daily[f"SMA{n}"].to_numpy(dtype=np.float64, na_value=np.nan) for n in SMA_WINDOWS}
    for i in positions:
        below, above = vbp.bands_at(rows.bars, i)
        atr = float(rows.atr[i])
        columns["code"].append(code)
        columns["day"].append(i)
        columns["date"].append(rows.dates[i])
        columns["atr"].append(atr)
        columns["has_above"].append(above is not None)
        columns["has_below"].append(below is not None)
        for side, band in (("above", above), ("below", below)):
            has = band is not None and math.isfinite(atr)
            columns[f"{side}_width_atr"].append((band.high - band.low) / atr if band is not None and has else np.nan)
            columns[f"{side}_share"].append(float(band.share) if band is not None and has else np.nan)
            for n in SMA_WINDOWS:
                sma = float(smas[n][i])
                if band is None or not math.isfinite(sma):
                    columns[f"sma{n}_in_{side}"].append(np.nan)
                else:
                    columns[f"sma{n}_in_{side}"].append(1.0 if band.low <= sma <= band.high else 0.0)
    frame = pd.DataFrame(columns)
    frame["code"] = frame["code"].astype(str)
    frame["day"] = frame["day"].astype(np.int64)
    frame["date"] = pd.to_datetime(frame["date"]).astype("datetime64[ns]")
    frame["has_above"] = frame["has_above"].astype(bool)
    frame["has_below"] = frame["has_below"].astype(bool)
    for name in frame.columns:
        if name not in ("code", "day", "date", "has_above", "has_below"):
            frame[name] = frame[name].astype(np.float64)
    return frame


def _write_atomic(frame: pd.DataFrame, path: Path) -> None:
    temporary = path.with_suffix(".partial.parquet")
    frame.to_parquet(temporary, compression="zstd", index=False)
    temporary.replace(path)


def stock_job(job: Job) -> dict[str, Any]:
    """One stock: rebuild rows, check alignment, label outcomes, fill rel_volume, add P4 and P1 samples."""
    code, generation, directory, events_of_code = job
    started = resource_sample()
    reference, permanent, records = _read_frames(code, generation, CUTOFF, CAL)
    read_done = resource_sample()
    daily, pivots = technical_daily_v1.compute_technical("", reference)
    atr = daily["ATR14"].to_numpy(dtype=np.float64, na_value=np.nan)
    rows = vt.Rows.from_prepared(reference, cast(pd.Series, permanent["restatement_factor"]), atr=atr)
    prepare_done = resource_sample()
    checks = _check_alignment(code, rows, events_of_code)
    labelled = vt.label_outcomes(rows, events_of_code)
    cond = daily_conditions_v1.compute_conditions(code, reference, daily, pivots)
    rel = _rel_volume(reference, cond)
    day = labelled["day"].to_numpy(dtype=np.intp)
    values = np.full(len(labelled), np.nan)
    usable = day >= 1
    values[usable] = rel[day[usable] - 1]
    after, before = _p4_fields(rows, labelled)
    labelled = labelled.assign(rel_volume=values, after3=after, before3=before)
    label_done = resource_sample()
    p1 = _p1_samples(code, reference, daily, rows)
    p1_done = resource_sample()
    target = Path(directory)
    _write_atomic(labelled, target / f"{code}.events.parquet")
    _write_atomic(p1, target / f"{code}.p1.parquet")
    ended = resource_sample()
    detail = labelled["detail"].value_counts().to_dict()
    return {
        "code": code,
        "events": len(labelled),
        "p1_samples": len(p1),
        "checks": checks,
        "detail": {str(k): int(v) for k, v in detail.items()},
        "phases": [
            phase_receipt("read", started, read_done),
            phase_receipt("prepare", read_done, prepare_done),
            phase_receipt("label", prepare_done, label_done),
            phase_receipt("p1", label_done, p1_done),
            phase_receipt("write", p1_done, ended),
        ],
        "measurement": phase_receipt("stock_total", started, ended),
        "shared": records,
    }


def bounded_jobs(jobs: Sequence[Job], workers: int, progress: Callable[[int, int, list[dict[str, Any]]], None] | None = None) -> list[dict[str, Any]]:
    """Serial in-process for one worker; else a pool fed `workers` jobs at a time, in fixed input order."""
    records: list[dict[str, Any]] = []
    if workers == 1:
        for position, job in enumerate(jobs, 1):
            records.append(stock_job(job))
            if progress is not None:
                progress(position, len(jobs), records[-1:])
        return records
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(jobs), workers):
            chunk = list(pool.map(stock_job, jobs[start : start + workers]))
            records.extend(chunk)
            if progress is not None:
                progress(min(start + workers, len(jobs)), len(jobs), chunk)
    return records


def _progress(total_label: str, run: ScratchRun | None, started: float, generation: str) -> Callable[[int, int, list[dict[str, Any]]], None]:
    """Log every `LOG_EVERY` stocks; re-check the producer and the generation every `HOLD_CHECK_EVERY` in the main process."""
    state = {"last": 0}

    def report(done: int, total: int, chunk: list[dict[str, Any]]) -> None:
        if done // HOLD_CHECK_EVERY > state["last"] // HOLD_CHECK_EVERY:
            assert_producer_idle()
            current_generation(generation=generation)
        if done // LOG_EVERY > state["last"] // LOG_EVERY or done == total:
            LOGGER.info("%s %d/%d stocks, %.0fs elapsed", total_label, done, total, time.perf_counter() - started)
            if run is not None:
                run.heartbeat(progress={"step": done, "total": total, "label": total_label})
        state["last"] = done

    return report


def _peak(record: dict[str, Any]) -> int | None:
    native = record["measurement"]["native"]
    return None if native is None else int(native["peak_working_set_process_lifetime_bytes"])


def _read_bytes(record: dict[str, Any]) -> int | None:
    native = record["measurement"]["native"]
    return None if native is None else int(native["io_delta"].get("ReadTransferCount", 0))


def _measurement_summary(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    walls = [float(r["measurement"]["wall_seconds"]) for r in records]
    peaks = [p for r in records if (p := _peak(r)) is not None]
    reads = [b for r in records if (b := _read_bytes(r)) is not None]
    phases: dict[str, dict[str, float]] = {}
    for name in ("read", "prepare", "label", "p1", "write"):
        values = [p for r in records for p in r["phases"] if p["phase"] == name]
        if values:
            phases[name] = {
                "mean_wall_seconds": float(np.mean([p["wall_seconds"] for p in values])),
                "mean_cpu_seconds": float(np.mean([p["cpu_seconds"] for p in values])),
            }
    complete = len(reads) == len(records) and bool(records)
    return {
        "stocks": len(records),
        "stock_wall_mean_seconds": float(np.mean(walls)) if walls else "unknown",
        "stock_wall_max_seconds": float(np.max(walls)) if walls else "unknown",
        "stock_cpu_total_seconds": float(sum(r["measurement"]["cpu_seconds"] for r in records)),
        "max_peak_working_set_bytes": max(peaks) if peaks else "unknown",
        "read_transfer_bytes_total": sum(reads) if complete else "unknown",
        "read_transfer_bytes_mean_per_stock": sum(reads) / len(reads) if complete else "unknown",
        "phases": phases,
        "scopes": {
            "peak_working_set": "process lifetime peak at stock end (a pool worker's peak spans every job it ran); not an isolated phase peak",
            "read_transfer": "Windows process transfer counters incl. cached I/O (stock_total io_delta ReadTransferCount); not physical disk throughput",
            "cpu": "per-process CPU seconds of the stock job; wall of a batch includes pool startup",
        },
    }


def _check_totals(records: Sequence[dict[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for record in records:
        for key, value in record["checks"].items():
            totals[key] = totals.get(key, 0) + int(value)
    return totals


def _read_parts(directory: Path, codes: Sequence[str], suffix: str) -> pd.DataFrame:
    frames = [pd.read_parquet(directory / f"{code}.{suffix}.parquet") for code in codes]
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _jobs(codes: Sequence[str], generation: str, directory: Path, by_code: dict[str, pd.DataFrame], template: pd.DataFrame) -> list[Job]:
    return [(code, generation, str(directory), cast(pd.DataFrame, by_code.get(code, template.iloc[:0])).reset_index(drop=True)) for code in codes]


# --- stage B: pure functions --------------------------------------------------------------------------------


def _counts(values: pd.Series) -> dict[str, int]:
    return {str(k): int(v) for k, v in values.value_counts().sort_index().items()}


def _quantiles(values: NDArray[np.float64]) -> dict[str, Any]:
    finite = values[np.isfinite(values)]
    if not len(finite):
        return {"n": 0}
    return {"n": int(len(finite)), **{str(q): float(np.quantile(finite, q)) for q in QUANTILES}}


def _judgement(scored: pd.DataFrame, rounds: int) -> dict[str, Any]:
    return dataclasses.asdict(vt.judge(scored, rounds))


def _p4_cross(ev: pd.DataFrame) -> dict[str, Any]:
    """P4 for one cross comparison's main known events (report only)."""
    after = ev["after3"].to_numpy(dtype=np.float64)
    before = ev["before3"].to_numpy(dtype=np.float64)
    both = np.isfinite(after) & np.isfinite(before)
    result: dict[str, Any] = {
        "n_finite": int(both.sum()),
        "median_after3": float(np.median(after[both])) if both.any() else None,
        "median_before3": float(np.median(before[both])) if both.any() else None,
        "share_after3_below_before3": float((after[both] < before[both]).mean()) if both.any() else None,
    }
    if not len(ev):
        return {**result, "cut_points": None, "by_touches": {}, "by_test_ratio_tertile": {}}
    cuts = np.quantile(ev["test_ratio"].to_numpy(dtype=np.float64), [1 / 3, 2 / 3])
    touches = ev["touches"].to_numpy(dtype=np.float64)
    group = np.where(touches >= 3, "3+", touches.astype(int).astype(str))
    tertile = np.digitize(ev["test_ratio"].to_numpy(dtype=np.float64), cuts)
    outcome = ev["outcome"].to_numpy(dtype=np.float64)
    retreat = ev["detail"].eq("retreat").to_numpy(dtype=bool)

    def table(labels: NDArray[Any], names: Sequence[str]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name in names:
            mask = labels == name
            n = int(mask.sum())
            cont, ret = int((outcome[mask] == 1).sum()), int(retreat[mask].sum())
            out[name] = {
                "n": n,
                "continuation": cont,
                "continuation_share": cont / n if n else None,
                "retreat": ret,
                "retreat_share": ret / n if n else None,
            }
        return out

    names = ["0", "1", "2", "3+"]
    return {
        **result,
        "cut_points": [float(c) for c in cuts],
        "by_touches": table(group, names),
        "by_test_ratio_tertile": table(np.array([("low", "middle", "high")[t] for t in tertile]), ["low", "middle", "high"]),
    }


def _comparison(
    events: pd.DataFrame, main: pd.Series, question: str, direction: int, calendar: pd.DatetimeIndex, rounds: int, sink: list[pd.DataFrame] | None
) -> tuple[dict[str, Any], str]:
    ev = vt.comparison_events(events, question, direction)
    base, terrain = vt.FEATURES[question]
    scored, years = vt.rolling_brier(ev, calendar, base, terrain)
    judgement = vt.judge(scored, rounds)
    out: dict[str, Any] = {
        "judgement": dataclasses.asdict(judgement),
        "per_year": years.to_dict(orient="records"),
        "most_useful_terrain": vt.drop_one(ev, calendar, question).to_dict() if judgement.verdict == "improved" else None,
        "known_events": len(ev),
    }
    if sink is not None:
        sink.append(scored.reindex(columns=SCORED_COLUMNS))
    # report-only descriptions
    chosen = events.loc[main & events["question"].eq(question) & events["direction"].eq(direction)]
    out["main_detail_counts"] = _counts(chosen["detail"])
    out["main_events"] = len(chosen)
    if question == vt.TOUCH:
        out["rejected_false_break"] = int((chosen["detail"].eq("rejected") & chosen["false_break"].astype(bool)).sum())
    else:
        crosses = events.loc[events["eligible"].astype(bool) & events["question"].eq(question) & events["direction"].eq(direction)]
        gap = int(crosses["gap_open"].astype(bool).sum())
        out["gap_open_among_eligible"] = {"eligible_crosses": len(crosses), "gap_open": gap, "share": gap / len(crosses) if len(crosses) else None}
        decided = ev.loc[ev["detail"].ne("undecided")]
        s_dec, _ = vt.rolling_brier(decided, calendar, base, terrain)
        out["excluding_undecided"] = {"events_left_out": len(ev) - len(decided), "judgement": _judgement(s_dec, rounds)}
        out["p4"] = _p4_cross(ev)
    finite = np.isfinite(ev[list(vt.SECONDARY)].to_numpy(dtype=np.float64)).all(axis=1)
    secondary = ev.loc[finite]
    s_sec, _ = vt.rolling_brier(secondary, calendar, base, [*terrain, *vt.SECONDARY])
    out["secondary"] = {"events_left_out_non_finite": int((~finite).sum()), "judgement": _judgement(s_sec, rounds)}
    core = (scored["core_a1"] == 1) & (scored["core_a2"] == 1)
    in_main = chosen
    out["p5"] = {
        "scored_core_events": int(core.sum()),
        "judgement": _judgement(scored.loc[core], rounds),
        "main_core_detail_counts": _counts(in_main.loc[in_main["core_a1"].eq(1) & in_main["core_a2"].eq(1), "detail"]),
        "main_events_with_undecidable_core_atom": int((in_main["core_a1"].eq(-1) | in_main["core_a2"].eq(-1)).sum()),
    }
    return out, judgement.verdict


def _p1_summary(p1: pd.DataFrame) -> dict[str, Any]:
    result: dict[str, Any] = {"samples": len(p1)}
    if not len(p1):
        return result
    result["share_has_above"] = float(p1["has_above"].mean())
    result["share_has_below"] = float(p1["has_below"].mean())
    for side in ("above", "below"):
        result[f"{side}_width_atr"] = _quantiles(p1[f"{side}_width_atr"].to_numpy(dtype=np.float64))
        result[f"{side}_share"] = _quantiles(p1[f"{side}_share"].to_numpy(dtype=np.float64))
        for n in SMA_WINDOWS:
            column = p1[f"sma{n}_in_{side}"].dropna()
            result[f"sma{n}_in_{side}"] = {"mean": float(column.mean()) if len(column) else None, "denominator": int(len(column))}
    return result


def summarize(
    events: pd.DataFrame,
    p1: pd.DataFrame,
    calendar: pd.DatetimeIndex,
    rounds: int = vt.ROUNDS,
    scored_sink: list[pd.DataFrame] | None = None,
) -> dict[str, Any]:
    """Stage B: the four judged comparisons, the overall verdict and the report-only descriptions.

    `events` are the labelled events of every stock; `scored_sink` (if given) receives each comparison's scored rows.
    """
    main = _main_mask(events)
    comparisons: dict[str, Any] = {}
    verdicts: list[str] = []
    for question in (vt.TOUCH, vt.CROSS):
        for direction in vt.DIRECTIONS:
            label = _label(question, direction)
            LOGGER.info("scoring %s", label)
            comparisons[label], verdict = _comparison(events, main, question, direction, calendar, rounds, scored_sink)
            verdicts.append(verdict)
    return {
        "comparisons": comparisons,
        "verdicts": dict(zip(comparisons, verdicts, strict=True)),
        "overall": vt.overall(verdicts),
        "p1": _p1_summary(p1),
        "bootstrap_rounds": rounds,
        "agent_defaults": AGENT_DEFAULTS,
    }


# --- receipts and modes ------------------------------------------------------------------------------------


def _receipt(
    out: Path, mode: str, parameters: dict[str, Any], generation: str, results: dict[str, Path], shared: list[dict[str, Any]], expected: dict[str, Any]
) -> None:
    write_run_receipt(
        out / "run_receipt.json",
        run_id=f"volume-terrain-phase2-{mode}-{_stamp()}",
        definition=f"{vt.DEFINITION_ID} phase two ({mode})",
        parameters={
            "generation": generation,
            "cutoff": CUTOFF.date().isoformat(),
            "mode": mode,
            "gate": {
                "min_events": vt.MIN_EVENTS,
                "min_each_outcome": vt.MIN_EACH_OUTCOME,
                "min_stocks": vt.MIN_STOCKS,
                "min_years": vt.MIN_YEARS,
                "rounds": vt.ROUNDS,
                "seed": vt.SEED,
                "level": vt.LEVEL,
            },
            "phase1_events_sha256": PHASE1_EVENTS_SHA256,
            **parameters,
        },
        inputs=fingerprint_inputs([InputSpec("phase1_events", PHASE1_EVENTS, live_producer=False)]),
        results=results,
        preregistration=MISSION,
        shared_data=shared,
        sources=[SCRIPT],
        expected_code=expected,
    )


def _start(generation: str) -> dict[str, Any]:
    """Common start of a mode: idle check, pinned generation, hold (never released here), code identity."""
    if generation != PHASE1_GENERATION:
        raise SystemExit(f"only the phase-one generation {PHASE1_GENERATION} is allowed, got {generation}")
    assert_producer_idle()
    expected = code_identity(sources=[SCRIPT])
    current_generation(generation=generation)
    hold_generation(generation, holder=HOLDER, reason=HOLD_REASON)
    return expected


def _check_codes(requested: Sequence[str], universe: Sequence[str]) -> list[str]:
    missing = [c for c in requested if c not in set(universe)]
    if missing:
        raise SystemExit(f"codes not in the PR17 universe: {missing}")
    return list(requested)


def measure_workers(
    run: ScratchRun, codes: Sequence[str], generation: str, by_code: dict[str, pd.DataFrame], template: pd.DataFrame
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Serial, then 2 and 4 workers on the same codes; parallel parquets must equal the serial ones exactly."""
    results: list[dict[str, Any]] = []
    shared: list[dict[str, Any]] = []
    serial_peak: int | None = None
    n_universe = len(mo.pr17_codes())
    for workers in WORKER_COUNTS:
        if workers > 1:
            available = host_resources()["physical_available_bytes"]
            if serial_peak is None or available is None:
                results.append({"workers": workers, "status": "not_run", "reason": "serial peak or available memory unknown"})
                continue
            if workers * serial_peak > MEMORY_SHARE * available:
                reason = f"{workers} x serial peak {serial_peak} exceeds {MEMORY_SHARE:.0%} of available {available} bytes"
                results.append({"workers": workers, "status": "not_run", "reason": reason})
                continue
        target = run.path / f"workers-{workers}"
        target.mkdir(exist_ok=True)
        assert_producer_idle()
        before = resource_sample()
        records = bounded_jobs(
            _jobs(codes, generation, target, by_code, template), workers, _progress(f"probe workers={workers}", run, time.perf_counter(), generation)
        )
        after = resource_sample()
        batch = phase_receipt("probe_total", before, after)
        if workers == 1:
            serial_peak = max((p for r in records if (p := _peak(r)) is not None), default=None)
            shared = records[0]["shared"]
        else:
            for code in codes:
                for suffix in ("events", "p1"):
                    serial = pd.read_parquet(run.path / "workers-1" / f"{code}.{suffix}.parquet")
                    assert_frame_equal(serial, pd.read_parquet(target / f"{code}.{suffix}.parquet"), check_exact=True)
        wall = float(batch["wall_seconds"])
        results.append({
            "workers": workers,
            "status": "run",
            "identical": True if workers > 1 else "reference",
            "probe": batch,
            "probe_wall_seconds": wall,
            "probe_cpu_seconds": float(batch["cpu_seconds"]),
            "summary": _measurement_summary(records),
            "checks": _check_totals(records),
            "stocks": [{k: r[k] for k in ("code", "events", "p1_samples", "checks", "phases", "measurement")} for r in records],
            "extrapolated_full_wall_seconds": wall * n_universe / len(codes),
        })
        LOGGER.info("workers=%d wall=%.1fs cpu=%.1fs", workers, wall, batch["cpu_seconds"])
    return results, shared


def run_probe(args: argparse.Namespace) -> dict[str, Any]:
    generation: str = args.generation
    expected = _start(generation)
    universe = mo.pr17_codes()
    codes = _check_codes(args.codes, universe) if args.codes else representative_codes(universe)
    out = _prepare_out(args.out)
    events = load_phase1_events()
    by_code = _events_by_code(events)
    template = events.iloc[:0]
    with create_run(TASK_ID, f"phase2-probe-{_stamp()}", purpose="phase-two compute measurement and alignment check", owner="phase2_wp.py probe") as run:
        LOGGER.info("probe over %d codes, scratch run %s", len(codes), run.path)
        started = time.perf_counter()
        measurement, shared = measure_workers(run, codes, generation, by_code, template)
        labelled = _read_parts(run.path / "workers-1", codes, "events")
        # the same exact-equality check the full run makes at its end, made early on the probe codes
        original = [c for c in events.columns if c != "rel_volume"]
        phase1_rows = pd.concat([by_code[c] for c in codes if c in by_code], ignore_index=True)
        assert_frame_equal(labelled[original].reset_index(drop=True), phase1_rows[original].reset_index(drop=True), check_exact=True)
        admitted = [m for m in measurement if m["status"] == "run"]
        fastest = min(admitted, key=lambda m: m["probe_wall_seconds"])
        counts = labelled.groupby(["question", "direction", "detail"]).size() if len(labelled) else pd.Series(dtype=int)
        summary = {
            "generation": generation,
            "codes": codes,
            "universe_codes": len(universe),
            "host": host_resources(),
            "measurement": measurement,
            "recommended_workers": fastest["workers"],
            "recommended_extrapolated_full_wall_seconds": fastest["extrapolated_full_wall_seconds"],
            "alignment_checks": measurement[0]["checks"],
            "phase1_columns_equal_except_rel_volume": {"rows": len(labelled), "exact": True},
            "labelled_counts": [{"question": q, "direction": int(d), "detail": det, "events": int(n)} for (q, d, det), n in cast(Any, counts).items()],
            "scratch_run": run.path.name,
            "wall_seconds": time.perf_counter() - started,
        }
        summary_path = out / "summary.json"
        _dump(summary_path, summary)
        parameters = {"codes": codes, "workers_tried": list(WORKER_COUNTS), "scoring": "none in probe"}
        _receipt(out, "probe", parameters, generation, {"summary": summary_path}, shared, expected)
        run.mark("complete")
    return {
        "recommended_workers": summary["recommended_workers"],
        "extrapolated_full_wall_seconds": summary["recommended_extrapolated_full_wall_seconds"],
        "workers": {str(m["workers"]): m.get("probe_wall_seconds", m.get("reason")) for m in measurement},
        "alignment_checks": summary["alignment_checks"],
        "out": str(out),
    }


def run_full(args: argparse.Namespace) -> dict[str, Any]:
    generation: str = args.generation
    expected = _start(generation)
    codes = mo.pr17_codes()
    out = _prepare_out(args.out)
    events = load_phase1_events()
    by_code = _events_by_code(events)
    unknown = sorted(set(by_code) - set(codes))
    if unknown:
        raise SystemExit(f"phase-one events carry codes outside the PR17 universe: {unknown[:10]}")
    with create_run(TASK_ID, f"phase2-full-{_stamp()}", purpose="phase-two labelling and scoring of the phase-one events", owner="phase2_wp.py full") as run:
        directory = run.path / "stocks"
        directory.mkdir(exist_ok=True)
        LOGGER.info("full: %d codes, %d workers, scratch run %s", len(codes), args.workers, run.path)
        wall0, cpu0 = time.perf_counter(), time.process_time()
        records = bounded_jobs(_jobs(codes, generation, directory, by_code, events.iloc[:0]), args.workers, _progress("full labelling", run, wall0, generation))
        wall, cpu = time.perf_counter() - wall0, time.process_time() - cpu0
        labelled = _read_parts(directory, codes, "events")
        p1 = _read_parts(directory, codes, "p1")
        if len(labelled) != PHASE1_EVENT_ROWS:
            raise AssertionError(f"labelled events {len(labelled)} != {PHASE1_EVENT_ROWS}")
        original = [c for c in events.columns if c != "rel_volume"]
        assert_frame_equal(labelled[original].reset_index(drop=True), events[original].reset_index(drop=True), check_exact=True)
        LOGGER.info("original phase-one columns (except rel_volume) are exactly equal")
        sink: list[pd.DataFrame] = []
        summary = summarize(labelled, p1, CAL, vt.ROUNDS, sink)
        scored = pd.concat(sink, ignore_index=True)
        events_path, p1_path, scored_path = out / "labelled_events.parquet", out / "p1_samples.parquet", out / "scored.parquet"
        labelled.to_parquet(events_path, compression="zstd", index=False)
        p1.to_parquet(p1_path, compression="zstd", index=False)
        scored.to_parquet(scored_path, compression="zstd", index=False)
        summary.update(
            generation=generation,
            stocks=len(records),
            events=len(labelled),
            p1_samples=len(p1),
            phase1_columns_equal_except_rel_volume={"rows": len(labelled), "columns": original, "exact": True},
            alignment_checks=_check_totals(records),
            workers=args.workers,
            scratch_run=run.path.name,
            measurement={
                "parent_wall_seconds": wall,
                "parent_cpu_seconds": cpu,
                "parent_cpu_scope": "main process only; worker CPU is in stock_cpu_total_seconds",
                **_measurement_summary(records),
            },
        )
        summary_path = out / "summary.json"
        _dump(summary_path, summary)
        parameters = {"codes": len(codes), "workers": args.workers, "scratch_run": run.path.name, "agent_defaults": AGENT_DEFAULTS}
        results = {"summary": summary_path, "labelled_events": events_path, "p1_samples": p1_path, "scored": scored_path}
        _receipt(out, "full", parameters, generation, results, records[0]["shared"] if records else [], expected)
        run.mark("complete")
    return {
        "events": summary["events"],
        "stocks": summary["stocks"],
        "verdicts": summary["verdicts"],
        "overall": summary["overall"],
        "wall_seconds": wall,
        "out": str(out),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    probe = sub.add_parser("probe")
    full = sub.add_parser("full")
    for p in (probe, full):
        p.add_argument("--generation", required=True)
        p.add_argument("--out", type=Path, required=True)
    probe.add_argument("--codes", nargs="+", default=None)
    full.add_argument("--workers", type=int, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stderr)
    if args.generation != PHASE1_GENERATION:
        raise SystemExit(f"only the phase-one generation {PHASE1_GENERATION} is allowed, got {args.generation}")
    if args.mode == "full" and args.workers < 1:
        raise SystemExit("--workers must be at least 1")
    result = run_probe(args) if args.mode == "probe" else run_full(args)
    print(json.dumps(_clean(result), ensure_ascii=False))


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    main()
