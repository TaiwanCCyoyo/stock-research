"""What a counting step needs around its own per-stock function: reads, a pool that respects the producer, names, files.

For new studies that count with `study_steps_v1`. The finished studies keep their own copies: those files are named by
their registrations and are not edited. Nothing here knows a pattern, a gate or a result.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any, TypeVar

import pandas as pd

from research_core.lei_bottom_run_v1 import write_json
from research_core.live_producer import ProducerChangedError, assert_producer_idle, readonly_sqlite, stat_identity
from research_core.maintained_adjusted_daily import read_adjusted_daily
from research_core.producer_data import producer_data_root
from research_core.scratch_runs import RUN_PATTERN

__all__ = ["CHUNK", "read_industries", "read_on_calendar", "run_in_chunks", "save_table", "save_text", "read_json", "scratch_name", "write_json"]

LOGGER = logging.getLogger(__name__)
CHUNK = 40  # stocks between two looks at the producer

J = TypeVar("J")
R = TypeVar("R")


def read_on_calendar(code: str, basis: str, generation: str, cutoff: str, calendar: pd.DatetimeIndex) -> tuple[pd.DataFrame, dict[str, Any]]:
    """One stock of `generation` as of `cutoff`, one row per session of `calendar`, and the read's record."""
    rows, record = read_adjusted_daily(basis, codes=[code], generation=generation, as_of=cutoff, calendar=calendar)
    return rows.drop(columns="Code").set_index("Date").reindex(calendar), record


def read_industries() -> dict[str, str | None]:
    """Today's `symbol_meta.industry_category` per code; fails if the database changes while it is read."""
    path = producer_data_root() / "symbol_meta.sqlite"
    wal = path.with_name(path.name + "-wal")

    def identity() -> tuple[Any, Any]:
        return stat_identity(path), stat_identity(wal) if wal.exists() else None

    before = identity()
    with closing(readonly_sqlite(path)) as connection:
        frame = pd.read_sql_query("SELECT code, industry_category FROM symbol_meta", connection)
    if before != identity():
        raise ProducerChangedError(f"producer database/WAL changed during read: {path}")
    return {str(c): (None if pd.isna(v) else str(v)) for c, v in zip(frame["code"], frame["industry_category"], strict=True)}


def run_in_chunks(function: Callable[[J], R], jobs: Sequence[J], workers: int, *, idle: Callable[[], object] = assert_producer_idle) -> list[R]:
    """Results in job order; `idle` is asked before every chunk of stocks and stops the run by raising."""
    if workers < 1:
        raise ValueError("workers must be at least 1")
    results: list[R] = []
    started = time.perf_counter()
    pool = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        for start in range(0, len(jobs), CHUNK):
            idle()
            part = jobs[start : start + CHUNK]
            results.extend(pool.map(function, part) if pool else map(function, part))
            LOGGER.info("%d/%d stocks, %.0fs", len(results), len(jobs), time.perf_counter() - started)
    finally:
        if pool:
            pool.shutdown()
    return results


def scratch_name(run_id: str, generation: str, commit: str) -> str:
    """Where one count keeps its per-stock files; another run, generation or commit never shares them.

    Generation names end in a UTC stamp such as `20261225T123048Z` and scratch names are lowercase only. The stamp's two
    letters are the same in every name, so lowering them keeps different generations apart.
    """
    name = f"counts-{run_id}-{generation.lower()}-{commit[:12]}"
    if not RUN_PATTERN.fullmatch(name):
        raise SystemExit(f"no scratch folder can be called {name!r}: use a --run-id such as f2b-20990101-2, lowercase and at most 16 characters")
    return name


def save_table(frame: pd.DataFrame, path: Path) -> None:
    """Parquet under a temporary name first, so an existing file is always whole."""
    temporary = path.with_name(path.name + ".partial")
    frame.to_parquet(temporary, compression="zstd", index=False)
    temporary.replace(path)


def save_text(text: str, path: Path) -> None:
    """UTF-8 text under a temporary name first."""
    temporary = path.with_name(path.name + ".partial")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
