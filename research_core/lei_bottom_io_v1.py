"""Reads, files and progress shared by what the Lei bottom study runs after WP1 (the D1 counts and WP2).

`wp1_counts.py` keeps its own copies: it is the code of the finished WP1 run. The constants are WP1's record
(`tasks/20261223-lei-bottom-patterns/wp1.md`): later steps read that generation and those files, or stop.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import pandas as pd

from research_core import lei_bottom_counts_v1 as counts
from research_core import lei_bottom_run_v1 as study
from research_core import ma_bull_terrain_run_v1 as shared_run
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import read_adjusted_daily
from research_core.scratch_runs import ScratchRun, scratch_root

LOGGER = logging.getLogger(__name__)
GENERATION = "2026-12-24-20261224T123046Z"
WP1_SCRATCH = "wp1-full-20261224t223007"  # one daily panel per stock, kept until WP2 is done
WP1_COMMIT = "e2cfdfe18b76627cb0ba564ccfee1b04ad22f349"  # pragma: allowlist secret
WP1_SHA256 = {
    "summary.json": "80e10ea7daaf86c57f16b187343a7cd189c0be46f78e637222bfcb732df462ac",  # pragma: allowlist secret
    "industries.json": "69c82e3633a12c79371ac6120005d7097f91c9bbcaae68bf661364a354072d26",  # pragma: allowlist secret
    "events.parquet": "aafd6b6400e8bab26b3dccb1bf920fcdf782d8ac4a69ae7377b9a7db2302f500",  # pragma: allowlist secret
    "status.parquet": "c935f4c9e2b0368d8437a9d2e8dc20687e54e2dffcb3c882bc1dfa5fe2f7333d",  # pragma: allowlist secret
    "pairs.parquet": "faff3f5576a2cb92f3734dd867d199e72c7f9ad61e04f3ace1dcd31bd86b11ec",  # pragma: allowlist secret
}
CUTOFF = cast(pd.Timestamp, pd.Timestamp("2026-10-12"))
REFERENCE, PERMANENT = "reference_factor_adjusted", "permanent_adjusted"
CHECK_EVERY = 100
LOG_EVERY = 50


def stamp() -> str:
    return datetime.now().strftime("%Y%m%dt%H%M%S")


def prepare_out(path: Path) -> Path:
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise SystemExit(f"--out must be a new or empty folder: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def wp1_files(directory: Path) -> dict[str, Path]:
    """WP1's five result files, each with the SHA-256 written here and in the merged receipt of WP1."""
    if study.recorded_sha256(study.WP1_RECORD, GENERATION) != WP1_SHA256:
        raise SystemExit(f"{study.WP1_RECORD} records other files than this program expects")
    paths = {name: directory / name for name in WP1_SHA256}
    for name, path in paths.items():
        shared_run.require_sha256(path, WP1_SHA256[name])
    return paths


def wp1_panels(codes: Sequence[str], industries: Mapping[str, str | None]) -> Path:
    """The folder of WP1's per-stock daily panels; stops when it is gone, incomplete or from another run.

    `industries` is WP1's saved `industries.json`, whose SHA-256 `wp1_files` has checked.
    """
    run = scratch_root() / study.TASK_ID / WP1_SCRATCH
    identity = run / shared_run.IDENTITY_FILE
    if not identity.is_file():
        raise SystemExit(f"WP1's scratch run {WP1_SCRATCH} is not there; stop and report (do not count WP1 again)")
    stored = json.loads(identity.read_text(encoding="utf-8"))
    want = {
        "definition": counts.DEFINITION_ID,
        "generation": GENERATION,
        "commit": WP1_COMMIT,
        "cutoff": CUTOFF.date().isoformat(),
        "universe_sha256": shared_run.digest(list(codes)),
        "industries_sha256": shared_run.digest({code: industries.get(code) for code in codes}),
    }
    if wrong := sorted(key for key, value in want.items() if stored.get(key) != value):
        raise SystemExit(f"{WP1_SCRATCH} is not WP1's recorded run: {wrong} differ")
    if missing := [code for code in codes if not (run / "stocks" / f"{code}.parquet").is_file()]:
        raise SystemExit(f"{WP1_SCRATCH} lacks {len(missing)} panels, e.g. {missing[:5]}")
    return run / "stocks"


def read_basis(code: str, basis: str, calendar: pd.DatetimeIndex) -> tuple[pd.DataFrame, dict[str, Any]]:
    """One stock of the held generation on the study calendar, up to the cutoff."""
    rows, record = read_adjusted_daily(basis, codes=[code], generation=GENERATION, as_of=CUTOFF, calendar=calendar)
    prepared = rows.drop(columns="Code").set_index("Date").reindex(calendar)
    if not prepared.index.equals(calendar):
        raise AssertionError(f"{code} {basis}: index differs from the calendar")
    return prepared, record


def save(frame: pd.DataFrame, path: Path) -> None:
    """Parquet under a temporary name first, so an existing file is always complete."""
    temporary = path.with_name(path.name + ".partial")
    frame.to_parquet(temporary, compression="zstd", index=False)
    temporary.replace(path)


def progress(label: str, run: ScratchRun, sink: Path | None = None) -> Callable[[int, int, list[dict[str, Any]]], None]:
    """Append finished stocks to `sink`, log every 50 and re-check the producer every 100."""
    state, started = {"last": 0}, time.perf_counter()

    def report(done: int, total: int, chunk: list[dict[str, Any]]) -> None:
        if sink is not None:
            with sink.open("a", encoding="utf-8") as handle:
                handle.writelines(json.dumps(record, ensure_ascii=False, default=str) + "\n" for record in chunk)
        if done // CHECK_EVERY > state["last"] // CHECK_EVERY:
            assert_producer_idle()
        if done // LOG_EVERY > state["last"] // LOG_EVERY or done == total:
            LOGGER.info("%s %d/%d stocks, %.0fs elapsed", label, done, total, time.perf_counter() - started)
            run.heartbeat(progress={"step": done, "total": total, "label": label})
        state["last"] = done

    return report


def finished(sink: Path, codes: Sequence[str], key: str) -> dict[str, dict[str, Any]]:
    """The last record of every stock written under this run's identity; stops when a stock has none."""
    lines = (json.loads(line) for line in sink.read_text(encoding="utf-8").splitlines() if line.strip())
    records: Mapping[str, dict[str, Any]] = {str(line["code"]): line for line in lines if line.get("identity") == key}
    if missing := [code for code in codes if code not in records]:
        raise AssertionError(f"no record with this run's identity for {len(missing)} codes, e.g. {missing[:5]}")
    return {code: records[code] for code in codes}
