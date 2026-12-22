"""WP2 of the ma-bull-terrain study: label the WP1 events, one trade each, and score V3-V6.

One-off runner of this study (mission V9 row "WP2 結果"); the logic lives in
`research_core/ma_bull_terrain_wp2_v1.py` and the run discipline in `research_core/ma_bull_terrain_run_v1.py`.
Before anything is read, the runner checks that:

- the WP2 exposure event `EXPOSURE_ID` is committed in `docs/en/research-registry.json` (mission V0);
- the checkout is clean, and the study's held generation is `GENERATION` (WP1's);
- WP1's `events.parquet`, `industries.json` and `summary.json` have the SHA-256 recorded in `wp1.md`.

Modes:

- `probe`: 20 stocks of stage A, serial and 2 and 4 workers with identical per-stock files, and a timing
  of stage B on the probe's events with a few rounds; it reports timing only, no outcome statistic.
- `full`: stage A over the whole universe (resumable; every rebuilt event row must equal WP1's), then
  stage B (`--workers` processes over the families) with the registered 2,000 rounds and seed.
- the hold is never released here (`wp1_counts.py release --study-done` after WP2 is reported).

Usage:
    PYTHONPATH=. uv run python tasks/20261221-ma-bull-terrain/wp2_run.py probe --wp1 <WP1 full folder> --out <new folder>
    PYTHONPATH=. uv run python tasks/20261221-ma-bull-terrain/wp2_run.py full --wp1 <WP1 full folder> --out <new folder> --workers N
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from research_core import ma_bull_terrain_run_v1 as study
from research_core import ma_bull_terrain_v1 as mbt
from research_core import ma_bull_terrain_wp2_v1 as wp2
from research_core import momentum_only_v1 as mo
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import family_dir, read_adjusted_daily
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import REPO_ROOT, InputSpec, code_identity, fingerprint_inputs, write_run_receipt
from research_core.scratch_runs import create_run, open_run
from research_core.strength_flags_run_v1 import representative_codes

LOGGER = logging.getLogger("ma_bull_terrain.wp2")
SCRIPT = Path(__file__).resolve()
TASK_ID = "20261221-ma-bull-terrain"
MISSION = REPO_ROOT / "tasks" / TASK_ID / "mission.md"
REGISTRY = REPO_ROOT / "docs" / "en" / "research-registry.json"
EXPOSURE_ID = "ma-bull-terrain-wp2-exposure"
GENERATION = "2026-12-21-20261221T123054Z"  # WP1's, held as ma-bull-terrain (wp1.md)
WP1_UNIVERSE = 1942
WP1_MAIN_SAMPLE = 78878
WP1_SHA256 = {
    "events.parquet": "3e7962fa20eba2285a8c152326383ea61ef0e0b0e25e18b7bf88c92a07afdfbb",  # pragma: allowlist secret
    "industries.json": "69c82e3633a12c79371ac6120005d7097f91c9bbcaae68bf661364a354072d26",  # pragma: allowlist secret
    "summary.json": "ed832bcd4e484138fbe4cac88b1e5a80789aa110b451bb1bd659f56c3d18812e",  # pragma: allowlist secret
}
CUTOFF = cast(pd.Timestamp, pd.Timestamp("2026-10-12"))
CAL = mo.pr17_calendar()
LAST = len(CAL) - 1
BENCHMARK = "0050"
WORKER_COUNTS = (1, 2, 4)
PROBE_ROUNDS = 5
HOLD_CHECK_EVERY = 100
LOG_EVERY = 50
REFERENCE_BASIS, PERMANENT_BASIS = "reference_factor_adjusted", "permanent_adjusted"
SINK_KEYS = ("code", "identity", "events", "phases", "measurement", "shared")

Job = tuple[str, str, pd.DataFrame, str | None, dict[str, np.ndarray], str]


def _jsonable(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    if isinstance(value, (Path, pd.Timedelta)):
        return str(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return str(value)


def _dump(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=_jsonable, allow_nan=False) + "\n", encoding="utf-8")


def _clean(value: Any) -> Any:
    """NaN and infinities become null, so `summary.json` is strict JSON."""
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, (float, np.floating)):
        return float(value) if np.isfinite(value) else None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.bool_):
        return bool(value)
    return value


def _prepare_out(path: Path) -> Path:
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise SystemExit(f"--out must be a new or empty folder: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%dt%H%M%S")


# --- preconditions and inputs ----------------------------------------------------------------------


def preconditions(wp1_dir: Path) -> dict[str, Any]:
    """Everything that must hold before any outcome is read; returns WP1's inputs."""
    exposure = study.require_exposure(REGISTRY, EXPOSURE_ID)  # first: nothing is read without it
    if cast(pd.Timestamp, CAL[LAST]) != CUTOFF:
        raise SystemExit("the PR17 calendar does not end at 2026-10-12")
    paths = {name: wp1_dir / name for name in WP1_SHA256}
    for name, path in paths.items():
        study.require_sha256(path, WP1_SHA256[name])
    assert_producer_idle()
    study.require_held(GENERATION)  # WP1's hold must still be there; WP2 never re-creates it
    events = pd.read_parquet(paths["events.parquet"])
    industries = cast(dict[str, Any], json.loads(paths["industries.json"].read_text(encoding="utf-8")))
    summary = json.loads(paths["summary.json"].read_text(encoding="utf-8"))
    if summary.get("generation") not in (None, GENERATION):
        raise SystemExit(f"WP1 summary generation {summary.get('generation')} is not {GENERATION}")
    return {"exposure": exposure, "events": events, "industries": industries, "wp1_summary": summary}


def _read(code: str, basis: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    rows, record = read_adjusted_daily(basis, codes=[code], generation=GENERATION, as_of=CUTOFF, calendar=CAL)
    prepared = rows.drop(columns="Code").set_index("Date").reindex(CAL)
    if not prepared.index.equals(CAL):
        raise AssertionError(f"{code} {basis}: index differs from the calendar")
    return prepared, record


def read_benchmark() -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    frame, record = _read(BENCHMARK, REFERENCE_BASIS)
    quality = frame["Quality"].eq(True).fillna(False).to_numpy(dtype=bool)
    close = frame["Close"].to_numpy(dtype=np.float64, na_value=np.nan)
    opening = frame["Open"].to_numpy(dtype=np.float64, na_value=np.nan)
    with np.errstate(invalid="ignore"):
        bench = {
            "close": close,
            "valid": quality & np.isfinite(close) & (close > 0),
            "open": opening,
            "open_valid": quality & np.isfinite(opening) & (opening > 0),
        }
    return bench, record


# --- stage A ----------------------------------------------------------------------------------------


def stock_job(job: Job) -> dict[str, Any]:
    code, directory, wp1_rows, industry, bench, key = job
    started = resource_sample()
    reference, ref_record = _read(code, REFERENCE_BASIS)
    permanent, perm_record = _read(code, PERMANENT_BASIS)
    read_done = resource_sample()
    out = wp2.stock_outcomes(
        code,
        reference,
        cast(pd.Series, permanent["restatement_factor"]),
        wp1_rows,
        industry=industry,
        bench_close=bench["close"],
        bench_valid=bench["valid"],
        bench_open=bench["open"],
        bench_open_valid=bench["open_valid"],
        last=LAST,
    )
    rows_done = resource_sample()
    path = Path(directory) / f"{code}.parquet"
    temporary = path.with_suffix(".partial.parquet")
    out.to_parquet(temporary, compression="zstd", index=False)
    temporary.replace(path)
    ended = resource_sample()
    return {
        "code": code,
        "identity": key,
        "events": len(out),
        "phases": [phase_receipt("read", started, read_done), phase_receipt("label", read_done, rows_done), phase_receipt("write", rows_done, ended)],
        "measurement": phase_receipt("stock_total", started, ended),
        "shared": [ref_record, perm_record],
    }


def _jobs(codes: Sequence[str], directory: Path, inputs: dict[str, Any], bench: dict[str, np.ndarray], key: str) -> list[Job]:
    events = inputs["events"]
    by_code = {str(c): part for c, part in events.groupby(events["code"].astype(str))}
    empty = events.iloc[:0]
    return [(code, str(directory), by_code.get(code, empty), inputs["industries"].get(code), bench, key) for code in codes]


def run_stage_a(jobs: Sequence[Job], workers: int, sink: Path | None, label: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    started = time.perf_counter()

    def note(chunk: list[dict[str, Any]]) -> None:
        records.extend(chunk)
        if sink is not None:
            with sink.open("a", encoding="utf-8") as handle:
                for record in chunk:
                    handle.write(json.dumps({k: record[k] for k in SINK_KEYS}, default=_jsonable) + "\n")
        done = len(records)
        if done % HOLD_CHECK_EVERY < len(chunk):
            assert_producer_idle()
        if done % LOG_EVERY < len(chunk) or done == len(jobs):
            LOGGER.info("%s %d/%d stocks, %.0fs", label, done, len(jobs), time.perf_counter() - started)

    if workers == 1:
        for job in jobs:
            note([stock_job(job)])
        return records
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(jobs), workers):
            note(list(pool.map(stock_job, jobs[start : start + workers])))
    return records


def _read_outcomes(directory: Path, codes: Sequence[str]) -> pd.DataFrame:
    frames = [pd.read_parquet(directory / f"{code}.parquet") for code in codes]
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


# --- stage B ----------------------------------------------------------------------------------------


def _family_job(job: tuple[str, pd.DataFrame, int]) -> tuple[str, Any, dict[str, Any]]:
    name, events, rounds = job
    before = resource_sample()
    result = wp2.score_family(name, events, CAL, rounds, mbt.SEED)
    return name, result, phase_receipt(f"family_{name}", before, resource_sample())


def run_stage_b(events: pd.DataFrame, workers: int, rounds: int) -> tuple[dict[str, Any], dict[str, Any]]:
    jobs = [(name, events, rounds) for name in wp2.FAMILIES]
    results: dict[str, Any] = {}
    timing: dict[str, Any] = {}
    if workers == 1:
        outputs = [_family_job(job) for job in jobs]
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            outputs = list(pool.map(_family_job, jobs))
    for name, result, receipt in outputs:
        results[name] = result
        timing[name] = receipt
        LOGGER.info("family %s %.0fs", name, receipt["wall_seconds"])
    return results, timing


def _receipt(out: Path, mode: str, parameters: dict[str, Any], results: dict[str, Path], shared: list[dict[str, Any]], expected: dict[str, Any]) -> None:
    write_run_receipt(
        out / "run_receipt.json",
        run_id=f"ma-bull-terrain-wp2-{mode}-{_stamp()}",
        definition=f"{wp2.DEFINITION_ID} ({mode})",
        parameters={"generation": GENERATION, "cutoff": CUTOFF.date().isoformat(), "mode": mode, **parameters},
        inputs=fingerprint_inputs([InputSpec("actions", family_dir() / "generations" / GENERATION / "actions.parquet", live_producer=False)]),
        results=results,
        preregistration=MISSION,
        shared_data=shared,
        sources=[SCRIPT],
        expected_code=expected,
    )


def _identity(inputs: dict[str, Any], codes: Sequence[str]) -> dict[str, Any]:
    identity = study.run_identity(wp2.DEFINITION_ID, GENERATION, CUTOFF.date().isoformat(), codes, inputs["industries"])
    return {**identity, "wp1_events_sha256": WP1_SHA256["events.parquet"]}


def run_probe(args: argparse.Namespace) -> dict[str, Any]:
    inputs = preconditions(args.wp1)
    codes = list(args.codes) if args.codes else representative_codes(mo.pr17_codes())
    out = _prepare_out(args.out)
    expected = code_identity(sources=[SCRIPT])
    bench, bench_record = read_benchmark()
    key = study.identity_key(_identity(inputs, codes))
    measurement = []
    with create_run(TASK_ID, f"wp2-probe-{_stamp()}", purpose="WP2 compute measurement", owner="wp2_run.py probe") as run:
        for workers in WORKER_COUNTS:
            target = run.path / f"workers-{workers}"
            target.mkdir()
            before = resource_sample()
            records = run_stage_a(_jobs(codes, target, inputs, bench, key), workers, None, f"probe workers={workers}")
            batch = phase_receipt("probe_stage_a", before, resource_sample())
            if workers > 1:
                for code in codes:
                    assert_frame_equal(
                        pd.read_parquet(run.path / "workers-1" / f"{code}.parquet"), pd.read_parquet(target / f"{code}.parquet"), check_exact=True
                    )
            measurement.append({
                "workers": workers,
                "identical": True if workers > 1 else "reference",
                "wall_seconds": batch["wall_seconds"],
                "cpu_seconds": batch["cpu_seconds"],
                "extrapolated_stage_a_seconds": batch["wall_seconds"] * len(mo.pr17_codes()) / len(codes),
                "events": sum(r["events"] for r in records),
            })
        probe_events = _read_outcomes(run.path / "workers-1", codes)
        _, timing = run_stage_b(probe_events, 1, PROBE_ROUNDS)
        scale = len(inputs["events"].loc[inputs["events"]["unknown_reason"].isna()]) / max(len(probe_events), 1)
        stage_b = {
            name: {
                "probe_wall_seconds": t["wall_seconds"],
                "rounds": PROBE_ROUNDS,
                "rough_full_seconds": t["wall_seconds"] * scale * mbt.ROUNDS / PROBE_ROUNDS,
            }
            for name, t in timing.items()
        }
        summary = {
            "generation": GENERATION,
            "codes": codes,
            "host": host_resources(),
            "stage_a": measurement,
            "stage_b_timing": stage_b,
            "stage_b_scope": "timing only: no outcome statistic of the probe is reported",
            "scratch_run": run.path.name,
        }
        summary_path = out / "summary.json"
        _dump(summary_path, _clean(summary))
        _receipt(out, "probe", {"codes": codes, "probe_rounds": PROBE_ROUNDS}, {"summary": summary_path}, [bench_record], expected)
        run.mark("complete")
    return {"stage_a": measurement, "stage_b_rough_full_seconds": {k: v["rough_full_seconds"] for k, v in stage_b.items()}, "out": str(out)}


def require_full_sample(codes: Sequence[str], wp1_events: pd.DataFrame, labelled: int | None = None) -> None:
    """`full` scores only the whole WP1 population: 1,942 codes and the 78,878-event main sample."""
    main = int(wp1_events["unknown_reason"].isna().sum())
    if len(codes) != WP1_UNIVERSE or main != WP1_MAIN_SAMPLE:
        raise SystemExit(f"full needs the whole WP1 population ({WP1_UNIVERSE} codes, {WP1_MAIN_SAMPLE} main events), got {len(codes)} and {main}")
    if labelled is not None and labelled != WP1_MAIN_SAMPLE:
        raise AssertionError(f"{labelled} labelled events, the WP1 main sample has {WP1_MAIN_SAMPLE}")


def run_full(args: argparse.Namespace) -> dict[str, Any]:
    inputs = preconditions(args.wp1)
    codes = mo.pr17_codes()
    require_full_sample(codes, inputs["events"])
    out = _prepare_out(args.out)
    expected = code_identity(sources=[SCRIPT])
    bench, bench_record = read_benchmark()
    identity = _identity(inputs, codes)
    key = study.identity_key(identity)
    run = (
        open_run(TASK_ID, args.resume_run)
        if args.resume_run
        else create_run(TASK_ID, f"wp2-full-{_stamp()}", purpose="WP2 outcomes and scoring", owner="wp2_run.py full")
    )
    with run:
        study.check_resume(run.path, identity)
        directory = run.path / "stocks"
        directory.mkdir(exist_ok=True)
        sink = run.path / "measurements.jsonl"
        done = study.done_codes(directory, sink, key)
        todo = [code for code in codes if code not in done]
        LOGGER.info("stage A: %d codes, %d to do, %d workers, scratch run %s", len(codes), len(todo), args.workers, run.path)
        wall0 = time.perf_counter()
        run_stage_a(_jobs(todo, directory, inputs, bench, key), args.workers, sink, "stage A")
        stage_a_wall = time.perf_counter() - wall0
        lines = [json.loads(line) for line in sink.read_text(encoding="utf-8").splitlines() if line.strip()]
        by_code = {line["code"]: line for line in lines if line.get("identity") == key}
        if missing := sorted(set(codes) - set(by_code)):
            raise AssertionError(f"no stage-A record with this identity for {len(missing)} codes, e.g. {missing[:5]}")
        events = _read_outcomes(directory, codes)
        require_full_sample(codes, inputs["events"], len(events))  # before stage B
        outcomes_path = out / "outcomes.parquet"
        events.to_parquet(outcomes_path, compression="zstd", index=False)
        wall1 = time.perf_counter()
        families, timing = run_stage_b(events, args.workers, mbt.ROUNDS)
        stage_b_wall = time.perf_counter() - wall1
        last_valid_early = int(inputs["wp1_summary"]["counts"]["universe"]["stocks_last_valid_before_cutoff"])
        summary = {
            "generation": GENERATION,
            "exposure": inputs["exposure"]["id"],
            "workers": args.workers,
            "rounds": mbt.ROUNDS,
            "seed": mbt.SEED,
            "scratch_run": run.path.name,
            "describe": wp2.describe(events, last_valid_early),
            **families,
            "measurement": {"stage_a_wall_seconds": stage_a_wall, "stage_b_wall_seconds": stage_b_wall, "families": timing},
        }
        summary_path = out / "summary.json"
        _dump(summary_path, _clean(summary))
        records = list(by_code.values())
        shared = [*records[0]["shared"], bench_record] if records else [bench_record]
        parameters = {"codes": len(codes), "workers": args.workers, "rounds": mbt.ROUNDS, "seed": mbt.SEED, "scratch_run": run.path.name}
        _receipt(out, "full", parameters, {"summary": summary_path, "outcomes": outcomes_path}, shared, expected)
        run.mark("complete")
    p = {item["item"]: item["verdict"] for item in families["P"]["items"]}
    return {"headline": families["P"]["headline"], "P": p, "events": len(events), "out": str(out)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    for name in ("probe", "full"):
        p = sub.add_parser(name)
        p.add_argument("--wp1", type=Path, required=True, help="the WP1 full output folder (events.parquet, industries.json, summary.json)")
        p.add_argument("--out", type=Path, required=True)
        if name == "probe":
            p.add_argument("--codes", nargs="+", default=None)
        if name == "full":
            p.add_argument("--workers", type=int, required=True)
            p.add_argument("--resume-run", default=None)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stderr)
    if args.mode == "full" and args.workers < 1:
        raise SystemExit("--workers must be at least 1")
    result = run_probe(args) if args.mode == "probe" else run_full(args)
    print(json.dumps(_clean(result), ensure_ascii=False, default=_jsonable))


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    main()
