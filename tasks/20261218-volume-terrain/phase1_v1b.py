"""Phase one of the volume-terrain study under the V1b corporate-actions amendment (2026-12-20).

One-off runner of this study. Two modes, neither of which reads or computes any outcome:

- `probe`: 20-stock compute measurement (serial, 2 and 4 workers, identical results) and the
  "20 檔對照" of the amendment: for events whose span crosses an ex-date, how often a rebuild known at
  the time (`volume_terrain_v1.daily_equivalence`) differs from the single comparison coordinate.
- `full`: the whole PR17 universe through `volume_terrain_v1.scan` only, with the counts the mission asks
  for in phase one (event counts, per-year counts, P5 subset, unknown reasons, #199 self-check).

The caller builds the masks (amendment, 「呼叫端怎麼做」): `known` all True, `unproven` all False.
`label_outcomes`, `synthetic_masks` and `momentum_only_v1.stock_daily` are never called.

Agent defaults (not owner decisions): `EX_RIGHT_AND_DIVIDEND` counts as a share-count action because it
changes the share count; `CASH_DIVIDEND` is the only cash type; any other type stops the check.

Usage:
    PYTHONPATH=. uv run python tasks/20261218-volume-terrain/phase1_v1b.py probe --generation <g> --out <new folder>
    PYTHONPATH=. uv run python tasks/20261218-volume-terrain/phase1_v1b.py full --generation <g> --out <new folder> --workers N
"""

from __future__ import annotations

import argparse
import json
import logging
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

from research_core import momentum_only_v1 as mo
from research_core import pattern_scan_daily_values_v1 as psd
from research_core import pattern_scan_indicators_v1 as psi_ind
from research_core import pattern_scan_inputs_v1 as psi
from research_core import volume_terrain_v1 as vt
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import current_generation, family_dir, hold_generation, read_adjusted_daily, release_generation
from research_core.pattern_scan_conditions_v1 import classify_column
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, fingerprint_inputs, write_run_receipt
from research_core.scratch_runs import ScratchRun, create_run, open_run
from research_core.strength_flags_run_v1 import representative_codes

LOGGER = logging.getLogger("volume_terrain.phase1")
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

# Corporate-action classes of the 20-stock check (agent default, see the module docstring).
CASH_TYPES = frozenset({"CASH_DIVIDEND"})
SHARE_COUNT_TYPES = frozenset({
    "CAPITAL_REDUCTION",
    "CASH_CAPITAL_REDUCTION",
    "ETF_REVERSE_SPLIT",
    "ETF_SPLIT",
    "EX_RIGHT",
    "EX_RIGHT_AND_DIVIDEND",
    "LOSS_OFFSET_CAPITAL_REDUCTION",
})

# #199's counts under the original rule, for the self-checks (direction 1 up, -1 down).
PROBE20_MAIN_199 = {("touch", 1): 2176, ("touch", -1): 2318, ("cross", 1): 1161, ("cross", -1): 1316}
FULL_199: dict[str, dict[tuple[str, int], int]] = {
    "events": {("touch", 1): 217800, ("touch", -1): 239677, ("cross", 1): 152621, ("cross", -1): 163164},
    "stocks": {("touch", 1): 1887, ("touch", -1): 1894, ("cross", 1): 1874, ("cross", -1): 1884},
    "no_approach": {("touch", 1): 180597, ("touch", -1): 174714, ("cross", 1): 127217, ("cross", -1): 120266},
    "gap_open": {("touch", 1): 0, ("touch", -1): 0, ("cross", 1): 37421, ("cross", -1): 33335},
    "main": {("touch", 1): 206324, ("touch", -1): 221368, ("cross", 1): 109568, ("cross", -1): 122205},
}
CORE_ATOMS = ("A1", "A2")  # CORE = C3 >= 60 (close >= 1.6 x MA240) and D2 >= 250 (close >= 2.5 x 250-day low close)


# --- shared helpers -------------------------------------------------------------------------------------


def _jsonable(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, (Path, pd.Timedelta)):
        return str(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)


def _dump(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=_jsonable) + "\n", encoding="utf-8")


def _label(question: str, direction: int) -> str:
    return f"{question}:{'up' if direction == vt.UP else 'down'}"


def _prepare_out(path: Path) -> Path:
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise SystemExit(f"--out must be a new or empty folder: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%dt%H%M%S")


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


def _rows_of(reference: pd.DataFrame, permanent: pd.DataFrame) -> vt.Rows:
    return vt.Rows.from_prepared(reference, cast(pd.Series, permanent["restatement_factor"]))


def _atom_state(feature: str, bin_id: str, values: pd.Series) -> NDArray[np.int8]:
    """1 in the bin, 0 in another known bin, -1 unknown (same rule as the momentum study)."""
    classified = classify_column(feature, values)
    known = classified["status"].eq("known").to_numpy(dtype=bool)
    matched = classified["bin_id"].eq(bin_id).to_numpy(dtype=bool)
    return np.where(known, matched.astype(np.int8), np.int8(-1)).astype(np.int8)


def stock_job(job: tuple[str, str, str]) -> dict[str, Any]:
    """One stock: read both bases, build rows and masks, scan, add the P5 atoms, write `<code>.parquet`."""
    code, generation, directory = job
    started = resource_sample()
    reference, permanent, records = _read_frames(code, generation, CUTOFF, CAL)
    read_done = resource_sample()
    rows = _rows_of(reference, permanent)
    n = len(rows)
    eligible = psi.daily_qualification(reference, ordinary_reference=True)["base_eligible"].to_numpy(dtype=bool)
    known = np.ones(n, dtype=bool)
    unproven = np.zeros(n, dtype=bool)
    prepare_done = resource_sample()
    indicators, pivots = psi_ind.prepare_detector_frame(reference)
    common = psd.calculate_common_values(indicators, pivots)
    atoms = {name: _atom_state(mo.ATOMS[name][0], mo.ATOMS[name][1], cast(pd.Series, common[mo.ATOMS[name][2]])) for name in CORE_ATOMS}
    core_done = resource_sample()
    scanned = vt.scan(rows, eligible=eligible, known=known, unproven=unproven)
    scan_done = resource_sample()
    day = scanned.events["day"].to_numpy(dtype=np.intp)
    events = scanned.events.assign(code=code, core_a1=atoms["A1"][day], core_a2=atoms["A2"][day])
    path = Path(directory) / f"{code}.parquet"
    temporary = path.with_suffix(".partial.parquet")
    events.to_parquet(temporary, compression="zstd", index=False)
    temporary.replace(path)
    ended = resource_sample()
    return {
        "code": code,
        "events": len(events),
        "tally": dict(scanned.tally),
        "phases": [
            phase_receipt("read", started, read_done),
            phase_receipt("prepare", read_done, prepare_done),
            phase_receipt("core", prepare_done, core_done),
            phase_receipt("scan", core_done, scan_done),
            phase_receipt("write", scan_done, ended),
        ],
        "measurement": phase_receipt("stock_total", started, ended),
        "shared": records,
    }


def bounded_jobs(
    jobs: Sequence[tuple[str, str, str]], workers: int, progress: Callable[[int, int, list[dict[str, Any]]], None] | None = None
) -> list[dict[str, Any]]:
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


def _progress(total_label: str, run: ScratchRun | None, started: float, sink: Path | None = None) -> Callable[[int, int, list[dict[str, Any]]], None]:
    """Heartbeat/log every `LOG_EVERY` stocks, and re-check the producer every `HOLD_CHECK_EVERY` in the main process."""
    state = {"last": 0}

    def report(done: int, total: int, chunk: list[dict[str, Any]]) -> None:
        if sink is not None and chunk:
            with sink.open("a", encoding="utf-8") as handle:
                for record in chunk:
                    handle.write(json.dumps({k: record[k] for k in ("code", "events", "tally", "phases", "measurement", "shared")}, default=_jsonable) + "\n")
        if done // HOLD_CHECK_EVERY > state["last"] // HOLD_CHECK_EVERY:
            assert_producer_idle()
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
    for name in ("read", "prepare", "core", "scan", "write"):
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


def _count_records(counts: pd.DataFrame) -> list[dict[str, Any]]:
    frame = counts.reset_index()
    frame["v1b_share"] = frame["v1b_unknown"] / frame["main"]
    return cast(list[dict[str, Any]], frame.to_dict(orient="records"))


def _read_events(directory: Path, codes: Sequence[str]) -> pd.DataFrame:
    frames = [pd.read_parquet(directory / f"{code}.parquet") for code in codes]
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def _main_mask(events: pd.DataFrame) -> pd.Series:
    """The main sample, as in `volume_terrain_v1.event_counts`."""
    return events["eligible"].astype(bool) & ~(events["question"].eq(vt.CROSS) & events["gap_open"].astype(bool))


def _actions_path(generation: str) -> Path:
    return family_dir() / "generations" / generation / "actions.parquet"


def _inputs(generation: str) -> dict[str, Any]:
    return fingerprint_inputs([InputSpec("actions", _actions_path(generation), live_producer=False)])


def _receipt(
    out: Path, mode: str, parameters: dict[str, Any], generation: str, results: dict[str, Path], shared: list[dict[str, Any]], expected: dict[str, Any]
) -> None:
    write_run_receipt(
        out / "run_receipt.json",
        run_id=f"volume-terrain-phase1-{mode}-{_stamp()}",
        definition=f"{vt.DEFINITION_ID} phase one ({mode}) under the V1b corporate-actions amendment",
        parameters={"generation": generation, "cutoff": CUTOFF.date().isoformat(), "mode": mode, **parameters},
        inputs=_inputs(generation),
        results=results,
        preregistration=MISSION,
        shared_data=shared,
        sources=[SCRIPT],
        expected_code=expected,
    )


# --- probe: compute measurement ------------------------------------------------------------------------


def measure_workers(run: ScratchRun, codes: Sequence[str], generation: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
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
        records = bounded_jobs([(code, generation, str(target)) for code in codes], workers, _progress(f"probe workers={workers}", run, time.perf_counter()))
        after = resource_sample()
        batch = phase_receipt("probe_total", before, after)
        if workers == 1:
            serial_peak = max((p for r in records if (p := _peak(r)) is not None), default=None)
            shared = records[0]["shared"]
        else:
            for code in codes:
                assert_frame_equal(pd.read_parquet(run.path / "workers-1" / f"{code}.parquet"), pd.read_parquet(target / f"{code}.parquet"), check_exact=True)
        wall = float(batch["wall_seconds"])
        results.append({
            "workers": workers,
            "status": "run",
            "identical": True if workers > 1 else "reference",
            "probe": batch,
            "probe_wall_seconds": wall,
            "probe_cpu_seconds": float(batch["cpu_seconds"]),
            "summary": _measurement_summary(records),
            "stocks": [{k: r[k] for k in ("code", "events", "tally", "phases", "measurement")} for r in records],
            "extrapolated_full_wall_seconds": wall * n_universe / len(codes),
        })
        LOGGER.info("workers=%d wall=%.1fs cpu=%.1fs", workers, wall, batch["cpu_seconds"])
    return results, shared


# --- probe: 20-stock corporate-action comparison -----------------------------------------------------------


def _code_actions(actions: pd.DataFrame, code: str) -> pd.DataFrame:
    part = actions.loc[(actions["code"] == code) & (actions["ex_date"] > CAL[0]) & (actions["ex_date"] <= CUTOFF)]
    unknown = set(part["event_type"]) - CASH_TYPES - SHARE_COUNT_TYPES
    if unknown:
        raise ValueError(f"{code}: unclassified corporate-action types {sorted(unknown)}")
    return part.assign(position=CAL.searchsorted(part["ex_date"], side="left"))


def _check_code(code: str, events: pd.DataFrame, actions: pd.DataFrame, generation: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    started = time.perf_counter()
    reference, permanent, _ = _read_frames(code, generation, CUTOFF, CAL)
    comparison = _rows_of(reference, permanent)
    n = len(comparison)
    part = _code_actions(actions, code)
    positions = np.array(sorted(set(int(p) for p in part["position"])), dtype=np.intp)
    share_flag = np.array([bool(set(part.loc[part["position"] == p, "event_type"]) & SHARE_COUNT_TYPES) for p in positions], dtype=bool)
    ends = sorted({cast(pd.Timestamp, CAL[int(p) - 1]) for p in positions if p > 0} | {cast(pd.Timestamp, CAL[-1])})
    read_seconds = 0.0
    segments: list[tuple[pd.Timestamp, vt.Rows]] = []
    for end in ends:
        tick = time.perf_counter()
        calendar = CAL[CAL <= end]
        rebuilt_reference, rebuilt_permanent, _ = _read_frames(code, generation, end, calendar)
        rebuilt = _rows_of(rebuilt_reference, rebuilt_permanent)
        if not rebuilt.dates.equals(CAL[: len(rebuilt)]):
            raise AssertionError(f"{code}: rebuild at {end} is not position-aligned with the calendar")
        segments.append((end, rebuilt))
        read_seconds += time.perf_counter() - tick
    reasons = vt.daily_equivalence(comparison, segments)
    main = events.loc[_main_mask(events)]
    records: list[dict[str, Any]] = []
    for event in main.itertuples(index=False):
        selected, complete = int(event.selected_day), int(event.complete_day)  # type: ignore[arg-type]
        first = vt.decision_span(comparison, selected)
        first = selected if first is None else first
        last = min(complete, n - 1)
        inside = (positions > first) & (positions <= last)
        affected = bool(inside.any())
        union = sorted({reason for day in range(selected, last + 1) for reason in reasons[day]})
        records.append({
            "code": code,
            "question": event.question,
            "direction": int(event.direction),  # type: ignore[arg-type]
            "affected": affected,
            "class": None if not affected else ("share" if bool((inside & share_flag).any()) else "cash"),
            "mismatch": bool(union),
            "reasons": union,
        })
    info = {
        "code": code,
        "ex_dates": int(len(positions)),
        "segments": len(segments),
        "rebuild_read_seconds": read_seconds,
        "wall_seconds": time.perf_counter() - started,
    }
    return records, info


def action_check(codes: Sequence[str], directory: Path, generation: str) -> dict[str, Any]:
    """Amendment 「20 檔對照」 over the serial probe's events."""
    actions = pd.read_parquet(_actions_path(generation))
    actions["code"] = actions["code"].astype(str)
    actions["ex_date"] = pd.to_datetime(actions["ex_date"])
    events = _read_events(directory, codes)
    records: list[dict[str, Any]] = []
    per_code: list[dict[str, Any]] = []
    for position, code in enumerate(codes, 1):
        assert_producer_idle() if position % HOLD_CHECK_EVERY == 0 else None
        mine = events.loc[events["code"] == code]
        got, info = _check_code(code, mine, actions, generation)
        records.extend(got)
        per_code.append(info)
        LOGGER.info("check %s: %d ex-dates, %d segments, rebuild read %.1fs", code, info["ex_dates"], info["segments"], info["rebuild_read_seconds"])
    table = pd.DataFrame(records)
    comparisons: dict[str, Any] = {}
    for key, part in table.groupby(["question", "direction"], sort=True):
        question, direction = cast(tuple[Any, Any], key)
        affected = part.loc[part["affected"]]
        unaffected = part.loc[~part["affected"]]

        def reason_counts(frame: pd.DataFrame) -> dict[str, int]:
            tally: dict[str, int] = {}
            for reasons in frame["reasons"]:
                for reason in reasons:
                    tally[reason] = tally.get(reason, 0) + 1
            return dict(sorted(tally.items()))

        by_class = {
            name: {
                "affected": int((affected["class"] == name).sum()),
                "with_mismatch": int(((affected["class"] == name) & affected["mismatch"]).sum()),
                "reasons": reason_counts(affected.loc[affected["class"] == name]),
            }
            for name in ("cash", "share")
        }
        main_n = int(len(part))
        expected = PROBE20_MAIN_199[(str(question), int(direction))]
        comparisons[_label(str(question), int(direction))] = {
            "main": main_n,
            "affected": int(len(affected)),
            "affected_with_mismatch": int(affected["mismatch"].sum()),
            "by_class": by_class,
            "reasons_all_affected": reason_counts(affected),
            "unaffected": int(len(unaffected)),
            "unaffected_with_mismatch_control": int(unaffected["mismatch"].sum()),
            "unaffected_reasons": reason_counts(unaffected),
            "main_199": expected,
            "matches_199": main_n == expected,
        }
    return {
        "rule": {
            "cash_types": sorted(CASH_TYPES),
            "share_count_types": sorted(SHARE_COUNT_TYPES),
            "affected": (
                "an ex position e (first session >= ex_date) with first < e <= last; "
                "first = decision_span(selected_day) or selected_day, last = min(complete_day, n-1)"
            ),
            "days_checked": "union of daily_equivalence reasons over every day in [selected_day, last]",
            "segments": "one rebuild per distinct CAL[e-1] plus the cutoff, read with as_of=end on CAL[CAL <= end]",
        },
        "comparisons": comparisons,
        "per_code": per_code,
    }


def run_probe(args: argparse.Namespace) -> dict[str, Any]:
    assert_producer_idle()
    generation: str = args.generation
    universe = mo.pr17_codes()
    if args.codes:
        missing = [c for c in args.codes if c not in set(universe)]
        if missing:
            raise SystemExit(f"codes not in the PR17 universe: {missing}")
        codes = list(args.codes)
    else:
        codes = representative_codes(universe)
    out = _prepare_out(args.out)
    expected = code_identity(sources=[SCRIPT])
    current_generation(generation=generation)
    hold_generation(generation, holder=HOLDER, reason="volume-terrain phase-one probe reads this generation")
    try:
        with create_run(
            TASK_ID, f"phase1-probe-{_stamp()}", purpose="phase-one compute measurement and 20-stock action check", owner="phase1_v1b.py probe"
        ) as run:
            LOGGER.info("probe over %d codes, scratch run %s", len(codes), run.path)
            started = time.perf_counter()
            measurement, shared = measure_workers(run, codes, generation)
            tick = resource_sample()
            check = action_check(codes, run.path / "workers-1", generation)
            check_receipt = phase_receipt("action_check", tick, resource_sample())
            events = _read_events(run.path / "workers-1", codes)
            admitted = [m for m in measurement if m["status"] == "run"]
            fastest = min(admitted, key=lambda m: m["probe_wall_seconds"])
            summary = {
                "generation": generation,
                "codes": codes,
                "universe_codes": len(universe),
                "host": host_resources(),
                "measurement": measurement,
                "recommended_workers": fastest["workers"],
                "recommended_extrapolated_full_wall_seconds": fastest["extrapolated_full_wall_seconds"],
                "action_check": check,
                "action_check_measurement": check_receipt,
                "event_counts": _count_records(vt.event_counts(events)),
                "unknown_reasons": vt.unknown_reasons(events).to_dict(orient="records"),
                "scratch_run": run.path.name,
                "wall_seconds": time.perf_counter() - started,
            }
            summary_path = out / "summary.json"
            _dump(summary_path, summary)
            parameters = {
                "codes": codes,
                "workers_tried": list(WORKER_COUNTS),
                "cash_types": sorted(CASH_TYPES),
                "share_count_types": sorted(SHARE_COUNT_TYPES),
                "affected_span_rule": check["rule"]["affected"],
                "days_checked_rule": check["rule"]["days_checked"],
                "masks": "known all True, unproven all False, built by the caller",
            }
            _receipt(out, "probe", parameters, generation, {"summary": summary_path}, shared, expected)
            run.mark("complete")
    finally:
        release_generation(HOLDER)
    return {
        "recommended_workers": summary["recommended_workers"],
        "extrapolated_full_wall_seconds": summary["recommended_extrapolated_full_wall_seconds"],
        "workers": {str(m["workers"]): m.get("probe_wall_seconds", m.get("reason")) for m in measurement},
        "matches_199": {k: v["matches_199"] for k, v in check["comparisons"].items()},
        "out": str(out),
    }


# --- full: phase one over the whole universe -----------------------------------------------------------------


def _full_summary(events: pd.DataFrame, lines: list[dict[str, Any]], wall: float, cpu: float, generation: str) -> dict[str, Any]:
    counts = vt.event_counts(events)
    main = _main_mask(events)
    keyed = events.assign(main=main, year=events["date"].dt.year)
    main_events = keyed.loc[main]
    groups = ["question", "direction"]
    per_year: dict[str, dict[int, int]] = {}
    for key, part in main_events.groupby(groups):
        q, d = cast(tuple[Any, Any], key)
        per_year[_label(str(q), int(d))] = {int(cast(Any, y)): int(c) for y, c in part.groupby("year").size().items()}
    p5 = main_events.loc[main_events["core_a1"].eq(1) & main_events["core_a2"].eq(1)]
    unknown_atom = main_events.loc[main_events["core_a1"].eq(-1) | main_events["core_a2"].eq(-1)]
    clean = main_events.loc[main_events["unknown_reason"].isna()]

    def per_comparison(frame: pd.DataFrame) -> dict[str, int]:
        return {_label(str(k[0]), int(k[1])): int(c) for k, c in frame.groupby(groups).size().items() if isinstance(k, tuple)}

    check: dict[str, Any] = {}
    for field, expected in FULL_199.items():
        observed = {key: int(counts.loc[key, field]) for key in expected if key in counts.index}
        check[field] = {
            _label(*key): {"observed": observed.get(key), "expected": value, "matches": observed.get(key) == value} for key, value in expected.items()
        }
    tally: dict[str, int] = {}
    for line in lines:
        for key, value in line["tally"].items():
            tally[key] = tally.get(key, 0) + int(value)
    records = [{"measurement": line["measurement"], "phases": line["phases"]} for line in lines]
    return {
        "generation": generation,
        "stocks": len(lines),
        "events": len(events),
        "event_counts": _count_records(counts),
        "unknown_reasons": vt.unknown_reasons(events).to_dict(orient="records"),
        "main_events_per_year": per_year,
        "p5_events": per_comparison(p5),
        "main_with_unknown_core_atom": per_comparison(unknown_atom),
        "main_without_unknown_reason": per_comparison(clean),
        "scan_tally": dict(sorted(tally.items())),
        "self_check_199": check,
        "measurement": {
            "parent_wall_seconds": wall,
            "parent_cpu_seconds": cpu,
            "parent_cpu_scope": "main process only; worker CPU is in stock_cpu_total_seconds",
            **_measurement_summary(records),
        },
    }


def run_full(args: argparse.Namespace) -> dict[str, Any]:
    assert_producer_idle()
    generation: str = args.generation
    universe = mo.pr17_codes()
    if args.codes:
        missing = [c for c in args.codes if c not in set(universe)]
        if missing:
            raise SystemExit(f"codes not in the PR17 universe: {missing}")
        codes = sorted(set(args.codes))
    else:
        codes = universe
    out = _prepare_out(args.out)
    expected = code_identity(sources=[SCRIPT])
    current_generation(generation=generation)
    hold_generation(generation, holder=HOLDER, reason="volume-terrain phase one reads this generation")
    try:
        run = (
            open_run(TASK_ID, args.resume_run)
            if args.resume_run
            else create_run(TASK_ID, f"phase1-full-{_stamp()}", purpose="phase-one scan of the whole universe", owner="phase1_v1b.py full")
        )
        with run:
            directory = run.path / "stocks"
            directory.mkdir(exist_ok=True)
            sink = run.path / "measurements.jsonl"
            todo = [code for code in codes if not (directory / f"{code}.parquet").exists()]
            LOGGER.info("full: %d codes, %d to do, %d workers, scratch run %s", len(codes), len(todo), args.workers, run.path)
            wall0, cpu0 = time.perf_counter(), time.process_time()
            bounded_jobs([(code, generation, str(directory)) for code in todo], args.workers, _progress("full scan", run, wall0, sink))
            wall, cpu = time.perf_counter() - wall0, time.process_time() - cpu0
            lines = [json.loads(line) for line in sink.read_text(encoding="utf-8").splitlines() if line.strip()] if sink.exists() else []
            lines = [line for line in {line["code"]: line for line in lines}.values() if line["code"] in set(codes)]
            events = _read_events(directory, codes)
            if any(name in events for name in vt.OUTCOME_COLUMNS):
                raise AssertionError("an outcome column reached the phase-one events")
            events_path = out / "events.parquet"
            events.to_parquet(events_path, compression="zstd", index=False)
            summary = _full_summary(events, lines, wall, cpu, generation)
            summary["scratch_run"] = run.path.name
            summary["workers"] = args.workers
            summary_path = out / "summary.json"
            _dump(summary_path, summary)
            parameters = {
                "codes": len(codes),
                "workers": args.workers,
                "masks": "known all True, unproven all False, built by the caller",
                "core": "A1 (C3 ge60) and A2 (D2 ge250) at the event day",
                "scratch_run": run.path.name,
            }
            _receipt(out, "full", parameters, generation, {"summary": summary_path, "events": events_path}, lines[0]["shared"] if lines else [], expected)
            run.mark("complete")
    finally:
        release_generation(HOLDER)
    return {
        "events": summary["events"],
        "stocks": summary["stocks"],
        "stop": {r["question"] + ":" + str(r["direction"]): bool(r["stop"]) for r in summary["event_counts"]},
        "wall_seconds": wall,
        "out": str(out),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    for name in ("probe", "full"):
        p = sub.add_parser(name)
        p.add_argument("--generation", required=True)
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--codes", nargs="+", default=None)
        if name == "full":
            p.add_argument("--workers", type=int, required=True)
            p.add_argument("--resume-run", default=None)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stderr)
    if args.mode == "full" and args.workers < 1:
        raise SystemExit("--workers must be at least 1")
    result = run_probe(args) if args.mode == "probe" else run_full(args)
    print(json.dumps(result, ensure_ascii=False, default=_jsonable))


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    main()
