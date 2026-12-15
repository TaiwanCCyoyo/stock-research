"""Daily pattern state (`pattern-state.v1`): the 12 PR17 pattern-scan v1 detectors, one stock-day at a time.

For every stock and session this records what each detector knew at that day's close:
`1` the pattern's confirmation condition holds, `0` it does not, `-1` unknown (warmup,
missing or invalid rows inside a lookback). A true state is confirmed on that session
(`confirmed_at` = the session itself), because every detector reads only rows up to and
including it; `scripts/tests/test_pattern_state_v1.py` proves that by truncating series.

Scope, exactly PR17's detector layer and nothing else:

- raw detector candidates, with the PR17 20-session cooldown flags (`subtype_retained`,
  `union_day_retained`), which are causal because a cooldown only looks back;
- no eligibility overlay, no cross-sectional rank, no control group, no forward label.
  Outcome labels are never computed or read here.

Detectors, indicator preparation and cooldown are imported unchanged from PR17
(`pattern_scan_indicators_v1`, `research_core.patterns.*`, `pattern_scan_cohorts_v1`), so
a state can differ from PR17's only if its input prices differ.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from research_core.pattern_scan_cohorts_v1 import build_pattern_cohorts
from research_core.pattern_scan_indicators_v1 import prepare_detector_frame
from research_core.patterns import b1, b2, b3, b4, h1, l1, l2, l3, p1, r1, r2, r3
from research_core.patterns.scan_contract_v1 import Bars, DetectorScan

LOGGER = logging.getLogger(__name__)
FAMILY = "pattern-state-v1"
DEFINITION_VERSION = "pattern-state.v1"
SCHEMA = "pattern-state.v1"
PRICE_BASIS = "reference_factor_adjusted"
# PR17's scan order (`pattern_scan_stock_v1.stock_phase`); column order follows it.
DETECTORS: tuple[tuple[str, Any], ...] = (
    ("H1", h1),
    ("B1", b1),
    ("B2", b2),
    ("B3", b3),
    ("B4", b4),
    ("R1", r1),
    ("R2", r2),
    ("R3", r3),
    ("P1", p1),
    ("L1", l1),
    ("L2", l2),
    ("L3", l3),
)
PATTERN_IDS = tuple(name for name, _ in DETECTORS)
MISSING_QUOTE = "missing_official_quote"
FILES = {"daily": "pattern_state_daily.parquet", "events": "pattern_events.parquet", "unknowns": "pattern_unknown_spans.parquet"}
EVENT_SCHEMA = pa.schema([
    ("Code", pa.string()),
    ("confirmed_at", pa.timestamp("ns")),
    ("pattern_id", pa.string()),
    ("subtype_id", pa.string()),
    ("window_start_date", pa.timestamp("ns")),
    ("pivot", pa.float64()),
    ("support", pa.float64()),
    ("lower", pa.float64()),
    ("subtype_retained", pa.bool_()),
    ("union_day_retained", pa.bool_()),
])
UNKNOWN_SCHEMA = pa.schema([
    ("Code", pa.string()),
    ("pattern_id", pa.string()),
    ("subtype_id", pa.string()),
    ("start_date", pa.timestamp("ns")),
    ("end_date", pa.timestamp("ns")),
    ("reason", pa.string()),
])
STATE_VALUES = (-1, 0, 1)


@dataclass
class StockResult:
    """One stock's three tables plus per-stage timing; `detail` holds audit-only columns."""

    code: str
    daily: pd.DataFrame
    events: pd.DataFrame
    unknowns: pd.DataFrame
    timings: dict[str, dict[str, float]] = field(default_factory=dict)
    detail: pd.DataFrame | None = None


def state_columns(scans: Sequence[DetectorScan]) -> list[str]:
    """`B1` (union) followed by `B1:B1a`, ... per pattern, the PR17 `pattern_states` naming."""
    return [name for scan in scans for name in (scan.pattern_id, *(f"{scan.pattern_id}:{subtype}" for subtype in scan.subtype_ids))]


def union_state(states: np.ndarray) -> np.ndarray:
    """PR17's union: true if any subtype is true, else unknown if any is unknown, else false."""
    return np.where((states == 1).any(axis=1), 1, np.where((states == -1).any(axis=1), -1, 0)).astype(np.int8)


def _timed(timings: dict[str, dict[str, float]], name: str, call: Callable[[], Any]) -> Any:
    wall, cpu = time.perf_counter(), time.process_time()
    result = call()
    timings[name] = {"wall": time.perf_counter() - wall, "cpu": time.process_time() - cpu}
    return result


def observed_rows(prepared: pd.DataFrame) -> np.ndarray:
    """Rows from the stock's first to its last official quote (the adjusted-daily row policy).

    Calendar padding before the first and after the last quote carries no information and is
    not stored; a missing session inside the span stays, as an unknown state.
    """
    reason = prepared["quality_reason"].to_numpy(dtype=object)
    observed = np.flatnonzero(reason != MISSING_QUOTE)
    mask = np.zeros(len(prepared), dtype=bool)
    if len(observed):
        mask[observed[0] : observed[-1] + 1] = True
    return mask


def scan_stock(prepared: pd.DataFrame, timings: dict[str, dict[str, float]] | None = None) -> tuple[Bars, tuple[DetectorScan, ...]]:
    """Run all 12 detectors on one stock's prepared rows; reads only the supplied prices."""
    timings = {} if timings is None else timings
    indicators, _pivots = _timed(timings, "indicators", lambda: prepare_detector_frame(prepared.copy(deep=True)))
    bars = Bars.from_frame(indicators)
    scans = tuple(_timed(timings, f"detect_{name}", partial(module.scan, bars)) for name, module in DETECTORS)
    return bars, scans


def _flags(scan: DetectorScan) -> dict[tuple[str, int], tuple[bool, bool]]:
    by_subtype = {subtype: tuple(event.t0 for event in scan.events if event.subtype_id == subtype) for subtype in scan.subtype_ids}
    cohorts = build_pattern_cohorts(by_subtype)
    kept = {cohort.subtype_id: set(cohort.retained_indices) for cohort in cohorts.subtype_cohorts}
    union = set(cohorts.union_indices)
    return {(event.subtype_id, event.t0): (event.t0 in kept[event.subtype_id], event.t0 in union) for event in scan.events}


def tables_for_stock(
    code: str, calendar: pd.DatetimeIndex, rows: np.ndarray, bars: Bars, scans: Sequence[DetectorScan], *, detail: bool = False
) -> StockResult:
    """Daily states, events and unknown spans, restricted to `rows` (calendar positions kept)."""
    dates = pd.DatetimeIndex(calendar)
    columns: dict[str, np.ndarray] = {}
    for scan in scans:
        columns[scan.pattern_id] = union_state(scan.states)[rows]
        for col, subtype in enumerate(scan.subtype_ids):
            columns[f"{scan.pattern_id}:{subtype}"] = scan.states[:, col][rows]
    daily = pd.DataFrame({"Code": code, "Date": dates[rows], **columns})
    event_rows: list[dict[str, Any]] = []
    detail_rows: list[dict[str, Any]] = []
    span_rows: list[dict[str, Any]] = []
    for scan in scans:
        flags = _flags(scan)
        for event in scan.events:
            if not rows[event.t0]:
                raise ValueError(f"{code} {scan.pattern_id} confirmed outside the observed quote span")
            if event.window_start < 0:
                raise ValueError(f"{code} {scan.pattern_id} window starts before the calendar")
            retained, union_retained = flags[(event.subtype_id, event.t0)]
            row = {
                "Code": code,
                "confirmed_at": dates[event.t0],
                "pattern_id": scan.pattern_id,
                "subtype_id": event.subtype_id,
                "window_start_date": dates[event.window_start],
                "pivot": event.pivot,
                "support": event.support,
                "lower": event.lower,
                "subtype_retained": retained,
                "union_day_retained": union_retained,
            }
            event_rows.append(row)
            if detail:
                detail_rows.append({
                    **row,
                    "t0_index": event.t0,
                    "window_start_index": event.window_start,
                    "details_json": json.dumps(dict(event.details), sort_keys=True),
                })
        span_rows.extend(_unknown_spans(code, scan, dates, rows))
    events = pd.DataFrame(event_rows, columns=pd.Index(EVENT_SCHEMA.names))
    unknowns = pd.DataFrame(span_rows, columns=pd.Index(UNKNOWN_SCHEMA.names))
    audit = pd.DataFrame(detail_rows, columns=pd.Index([*EVENT_SCHEMA.names, "t0_index", "window_start_index", "details_json"])) if detail else None
    return StockResult(code, daily, events, unknowns, detail=audit)


def _unknown_spans(code: str, scan: DetectorScan, dates: pd.DatetimeIndex, rows: np.ndarray) -> list[dict[str, Any]]:
    """Run-length spans of consecutive unknown sessions with the same reason, inside `rows`."""
    result: list[dict[str, Any]] = []
    order = {subtype: i for i, subtype in enumerate(scan.subtype_ids)}
    current: list[Any] | None = None
    for subtype, day, reason in sorted(scan.unknown_reasons, key=lambda item: (order[item[0]], item[1])):
        if not rows[day]:
            continue
        if current is not None and current[0] == subtype and current[3] == reason and day == current[2] + 1:
            current[2] = day
            continue
        if current is not None:
            result.append(_span_row(code, scan.pattern_id, current, dates))
        current = [subtype, day, day, reason]
    if current is not None:
        result.append(_span_row(code, scan.pattern_id, current, dates))
    return result


def _span_row(code: str, pattern_id: str, span: Sequence[Any], dates: pd.DatetimeIndex) -> dict[str, Any]:
    return {"Code": code, "pattern_id": pattern_id, "subtype_id": span[0], "start_date": dates[span[1]], "end_date": dates[span[2]], "reason": span[3]}


def compute_stock(code: str, prepared: pd.DataFrame, *, detail: bool = False) -> StockResult:
    """One stock's pattern state from rows `price_basis.prepare_prices` style: calendar-indexed, padded."""
    timings: dict[str, dict[str, float]] = {}
    rows = observed_rows(prepared)
    bars, scans = scan_stock(prepared, timings)
    result = _timed(timings, "tables", lambda: tables_for_stock(code, pd.DatetimeIndex(prepared.index), rows, bars, scans, detail=detail))
    result.timings = timings
    return result


# --- reading prices -----------------------------------------------------------------------


def read_prepared(root: Path, generation: str, asof: str, codes: Sequence[str]) -> dict[str, pd.DataFrame]:
    """Each code's calendar-padded rows at `asof`, exactly as PR17 read them from the pinned generation."""
    from research_core import maintained_adjusted_daily as maintained

    frame, _record = maintained.read_adjusted_daily(PRICE_BASIS, root=root, generation=generation, as_of=asof, codes=list(codes))
    result: dict[str, pd.DataFrame] = {}
    for code, part in frame.groupby("Code", sort=False):
        prepared = part.drop(columns=["Code", "Date"]).copy()
        prepared.index = pd.DatetimeIndex(part["Date"])
        result[str(code)] = prepared
    return result


# --- building a generation ---------------------------------------------------------------


def _worker_init() -> None:
    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS", "BLIS_NUM_THREADS"):
        os.environ[name] = "1"


def _process_batch(job: tuple[str, str, str, tuple[str, ...]]) -> dict[str, Any]:
    from research_core.research_measurement_v1 import phase_receipt, resource_sample

    root, generation, asof, codes = job
    before = resource_sample()
    read_start = time.perf_counter(), time.process_time()
    prepared = read_prepared(Path(root), generation, asof, codes)
    read_time = {"wall": time.perf_counter() - read_start[0], "cpu": time.process_time() - read_start[1]}
    results = [compute_stock(code, prepared[code]) for code in codes]
    receipt = phase_receipt("batch", before, resource_sample())
    return {"results": results, "read": read_time, "receipt": receipt, "pid": os.getpid()}


def _tables(results: Sequence[StockResult], daily_schema: pa.Schema) -> tuple[pa.Table, pa.Table, pa.Table]:
    daily = pa.Table.from_pandas(pd.concat([r.daily for r in results], ignore_index=True), schema=daily_schema, preserve_index=False)
    events = pa.Table.from_pandas(pd.concat([r.events for r in results], ignore_index=True), schema=EVENT_SCHEMA, preserve_index=False)
    unknowns = pa.Table.from_pandas(pd.concat([r.unknowns for r in results], ignore_index=True), schema=UNKNOWN_SCHEMA, preserve_index=False)
    return daily, events, unknowns


def daily_schema(columns: Sequence[str]) -> pa.Schema:
    return pa.schema([("Code", pa.string()), ("Date", pa.timestamp("ns")), *((name, pa.int8()) for name in columns)])


def build_generation(
    out_dir: Path,
    *,
    root: Path,
    generation: str,
    asof: str,
    codes: Sequence[str],
    workers: int = 1,
    batch: int = 4,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Compute `codes` (kept in the given order) and write the three Parquet files under `out_dir`.

    Output order never depends on `workers`: batches are consumed in submission order and each
    stock is one row group. Returns the measurement and counts; the caller writes `status.json`.
    The caller owns `out_dir` (a scratch run or a staging directory); nothing here touches the
    shared `derived/` area.
    """
    if workers < 1 or batch < 1:
        raise ValueError("workers and batch must be positive")
    out_dir.mkdir(parents=True, exist_ok=True)
    ordered = [str(code) for code in codes]
    if len(set(ordered)) != len(ordered):
        raise ValueError("codes must be unique")
    jobs = [(str(root), generation, asof, tuple(ordered[i : i + batch])) for i in range(0, len(ordered), batch)]
    started = time.perf_counter()
    cpu_parent = time.process_time()
    pool = ProcessPoolExecutor(max_workers=workers, initializer=_worker_init) if workers > 1 else None
    outputs = map(_process_batch, jobs) if pool is None else pool.map(_process_batch, jobs)
    writers: dict[str, pq.ParquetWriter] = {}
    counts = {"stocks": 0, "daily_rows": 0, "events": 0, "unknown_spans": 0}
    stage_totals: dict[str, dict[str, float]] = {}
    read_total = {"wall": 0.0, "cpu": 0.0}
    batch_receipts: list[dict[str, Any]] = []
    write_wall = 0.0
    columns: list[str] | None = None
    try:
        for output in outputs:
            read_total = {key: read_total[key] + output["read"][key] for key in read_total}
            batch_receipts.append({"pid": output["pid"], **output["receipt"]})
            for result in output["results"]:
                for name, timing in result.timings.items():
                    total = stage_totals.setdefault(name, {"wall": 0.0, "cpu": 0.0})
                    total["wall"] += timing["wall"]
                    total["cpu"] += timing["cpu"]
                wrote = time.perf_counter()
                if columns is None:
                    columns = [name for name in result.daily.columns if name not in ("Code", "Date")]
                    schema = daily_schema(columns)
                    writers = {
                        "daily": pq.ParquetWriter(out_dir / FILES["daily"], schema, compression="zstd"),
                        "events": pq.ParquetWriter(out_dir / FILES["events"], EVENT_SCHEMA, compression="zstd"),
                        "unknowns": pq.ParquetWriter(out_dir / FILES["unknowns"], UNKNOWN_SCHEMA, compression="zstd"),
                    }
                elif [name for name in result.daily.columns if name not in ("Code", "Date")] != columns:
                    raise ValueError("detector columns differ between stocks")
                daily, events, unknowns = _tables([result], daily_schema(columns))
                writers["daily"].write_table(daily)
                writers["events"].write_table(events)
                writers["unknowns"].write_table(unknowns)
                write_wall += time.perf_counter() - wrote
                counts["stocks"] += 1
                counts["daily_rows"] += daily.num_rows
                counts["events"] += events.num_rows
                counts["unknown_spans"] += unknowns.num_rows
            if progress is not None:
                progress(counts["stocks"], len(ordered))
    finally:
        for writer in writers.values():
            writer.close()
        if pool is not None:
            pool.shutdown()
    sizes = {name: (out_dir / file).stat().st_size for name, file in FILES.items()}
    return {
        "workers": workers,
        "batch": batch,
        "counts": counts,
        "columns": columns or [],
        "wall_seconds": time.perf_counter() - started,
        "parent_cpu_seconds": time.process_time() - cpu_parent,
        "read_seconds_summed": read_total,
        "stage_seconds_summed": stage_totals,
        "write_wall_seconds": write_wall,
        "file_bytes": sizes,
        "batch_receipts": batch_receipts,
        "built_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def definition(columns: Sequence[str]) -> dict[str, Any]:
    """What `status.json` records about the definition; formulas stay in the PR17 detector modules."""
    patterns: dict[str, list[str]] = {name: [] for name in PATTERN_IDS}
    for column in columns:
        pattern, _, subtype = column.partition(":")
        if subtype:
            patterns[pattern].append(subtype)
    return {
        "version": DEFINITION_VERSION,
        "schema": SCHEMA,
        "price_basis": PRICE_BASIS,
        "patterns": patterns,
        "state_values": {"1": "confirmed on this session", "0": "known not to hold", "-1": "unknown"},
        "files": dict(FILES),
    }


def read_states(path: Path, *, codes: Sequence[str] | None = None, columns: Sequence[str] | None = None, long: bool = False) -> pd.DataFrame:
    """Daily states of a built generation directory; `long=True` unpivots to Code, Date, pattern, state."""
    selected = None if columns is None else list(dict.fromkeys(["Code", "Date", *columns]))
    filters = None if codes is None else [("Code", "in", [str(code) for code in codes])]
    frame = pq.read_table(path / FILES["daily"], columns=selected, filters=filters).to_pandas()
    if not long:
        return frame
    melted = frame.melt(id_vars=["Code", "Date"], var_name="pattern", value_name="state")
    melted["state"] = melted["state"].astype("int8")
    return melted.sort_values(["Code", "Date", "pattern"], kind="stable", ignore_index=True)
