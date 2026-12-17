"""A partitioned generation reads exactly like a single-file one, and reuses unchanged parts."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
import pytest

from research_core import adjusted_daily_parts as parts
from research_core import live_producer, maintained_adjusted_daily, run_receipt
from research_core.artifact_store import read_json

CODES = ["0050", "00878", "1101", "1102", "2330", "2337", "2603"]
DATES = pd.bdate_range("2025-10-01", "2026-01-23")
LAST = cast(pd.Timestamp, DATES[-1])
BEFORE_LAST = cast(pd.Timestamp, DATES[-2])
EVENTS = [("2330", "2025-12-10", "CASH_DIVIDEND", 0.97), ("2337", LAST.date().isoformat(), "CASH_DIVIDEND", 0.95), ("1101", "2026-06-01", "CASH_DIVIDEND", 0.9)]


class _Later:
    """datetime stand-in so two quick updates get distinct generation ids."""

    def __init__(self, offset: int) -> None:
        self.offset = offset

    def now(self, tz: Any = None) -> Any:
        return datetime.now(timezone.utc) + timedelta(minutes=self.offset)


def _producer(root: Path, until: pd.Timestamp, dates: pd.DatetimeIndex = DATES) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(11)
    rows = []
    for position, code in enumerate(CODES):
        close = 40.0 + 10 * position
        for day in dates:
            close = max(5.0, round(close * (1 + rng.normal(0, 0.02)), 2))
            volume = float(rng.integers(100, 5000))  # drawn every day, so both producers agree
            if day > until or (code == "2603" and day.day == 15):
                continue
            rows.append({
                "Code": code,
                "Date": day,
                "Open": close,
                "High": round(close * 1.01, 2),
                "Low": round(close * 0.99, 2),
                "Close": close,
                "Volume": volume,
                "Source": "official",
            })
    pd.DataFrame(rows).to_parquet(root / "price_daily.parquet", index=False)
    database = root / "corporate_actions.sqlite"
    database.unlink(missing_ok=True)
    connection = sqlite3.connect(database)
    with connection:
        connection.execute("CREATE TABLE corporate_actions (code TEXT, ex_date TEXT, event_type TEXT, price_factor REAL)")
        connection.executemany("INSERT INTO corporate_actions VALUES (?, ?, ?, ?)", EVENTS)
    connection.close()
    return root


@pytest.fixture()
def builds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(run_receipt, "assert_producer_idle", lambda now=None: None)
    monkeypatch.setattr(maintained_adjusted_daily, "assert_producer_idle", lambda now=None: None)
    monkeypatch.setattr(live_producer, "running_producer_tasks", lambda: [])
    single, partitioned, cold = (tmp_path / name for name in ("single", "partitioned", "cold"))
    for root in (single, partitioned, cold):
        root.mkdir()
    yesterday = _producer(tmp_path / "producer-yesterday", BEFORE_LAST)
    today = _producer(tmp_path / "producer-today", LAST)
    first = maintained_adjusted_daily.update(producer_root=yesterday, root=partitioned, layout=parts.LAYOUT)
    monkeypatch.setattr(maintained_adjusted_daily, "datetime", _Later(1))
    second = maintained_adjusted_daily.update(producer_root=today, root=partitioned, layout=parts.LAYOUT, workers=2)
    reference = maintained_adjusted_daily.update(producer_root=today, root=single)
    fresh = maintained_adjusted_daily.update(producer_root=today, root=cold, layout=parts.LAYOUT, reuse=False)
    return {"single": single, "partitioned": partitioned, "cold": cold, "first": first, "second": second, "reference": reference, "fresh": fresh}


def _same(read: Any, builds: dict[str, Any], **kwargs: Any) -> None:
    expected = read(root=builds["single"], **kwargs)
    actual = read(root=builds["partitioned"], **kwargs)
    expected, actual = (value[0] if isinstance(value, tuple) else value for value in (expected, actual))
    pd.testing.assert_frame_equal(actual, expected, check_exact=True)
    if isinstance(expected, pd.DataFrame):
        assert actual.index.equals(expected.index)


def test_a_table_with_no_rows_reads_like_the_single_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Too little history for any confirmed pivot: the partitioned table has no parts at all."""
    monkeypatch.setattr(run_receipt, "assert_producer_idle", lambda now=None: None)
    monkeypatch.setattr(maintained_adjusted_daily, "assert_producer_idle", lambda now=None: None)
    monkeypatch.setattr(live_producer, "running_producer_tasks", lambda: [])
    short = DATES[:3]
    producer = _producer(tmp_path / "producer", cast(pd.Timestamp, short[-1]), dates=short)
    roots = {"single": tmp_path / "single", "partitioned": tmp_path / "partitioned"}
    for root in roots.values():
        root.mkdir()
    maintained_adjusted_daily.update(producer_root=producer, root=roots["single"])
    maintained_adjusted_daily.update(producer_root=producer, root=roots["partitioned"], layout=parts.LAYOUT)
    status = maintained_adjusted_daily.current_generation(roots["partitioned"])
    manifest = read_json(Path(status["path"]) / status["technical"]["tables"]["pivots"]["file"])
    assert manifest["parts"] == []
    selections: list[dict[str, Any]] = [{}, {"codes": ["2330"]}, {"columns": ["kind"]}]
    for selection in selections:
        expected = maintained_adjusted_daily.read_technical("pivots", root=roots["single"], **selection)[0]
        actual = maintained_adjusted_daily.read_technical("pivots", root=roots["partitioned"], **selection)[0]
        assert expected.empty
        pd.testing.assert_frame_equal(actual, expected, check_exact=True)


@pytest.mark.parametrize("basis", maintained_adjusted_daily.BASES)
@pytest.mark.parametrize(
    "selection",
    [{}, {"codes": ["2337", "0050"]}, {"codes": ["1102"], "columns": ["Date", "Close", "Code"]}, {"codes": ["9999"]}, {"columns": ["Code", "Quality"]}],
)
def test_every_basis_reads_the_same_rows(builds: dict[str, Any], basis: str, selection: dict[str, Any]) -> None:
    _same(maintained_adjusted_daily.read_adjusted_daily, builds, basis=basis, **selection)


@pytest.mark.parametrize("table", ["daily", "pivots", "conditions"])
@pytest.mark.parametrize("selection", [{}, {"codes": ["2330", "00878"]}, {"codes": ["9999"]}])
def test_every_technical_table_reads_the_same_rows(builds: dict[str, Any], table: str, selection: dict[str, Any]) -> None:
    _same(maintained_adjusted_daily.read_technical, builds, table=table, **selection)
    if table != "pivots":
        _same(maintained_adjusted_daily.read_technical, builds, table=table, prices=["Close"], **selection)


@pytest.mark.parametrize("as_of", ["2025-12-31", LAST.date().isoformat()])
def test_as_of_reads_and_official_quotes_are_the_same(builds: dict[str, Any], as_of: str) -> None:
    _same(maintained_adjusted_daily.read_adjusted_daily, builds, basis="reference_factor_adjusted", as_of=as_of, codes=["2330", "2337"])
    _same(maintained_adjusted_daily.read_adjusted_daily, builds, basis="permanent_adjusted", as_of=as_of)
    for root in ("single", "partitioned"):
        quotes, calendar, _ = maintained_adjusted_daily.read_official_quotes(codes=["2603", "1101"], as_of=as_of, root=builds[root])
        builds[f"quotes-{root}"] = (quotes, calendar)
    pd.testing.assert_frame_equal(builds["quotes-partitioned"][0], builds["quotes-single"][0], check_exact=True)
    assert builds["quotes-partitioned"][1].equals(builds["quotes-single"][1])


def test_a_reused_generation_equals_a_cold_partitioned_build(builds: dict[str, Any]) -> None:
    reused = maintained_adjusted_daily.current_generation(builds["partitioned"])
    cold = maintained_adjusted_daily.current_generation(builds["cold"])
    for name in maintained_adjusted_daily.BASES:
        assert reused["bases"][name]["sha256"] == cold["bases"][name]["sha256"], name
    for table in maintained_adjusted_daily.TECHNICAL_TABLES:
        assert reused["technical"]["tables"][table]["sha256"] == cold["technical"]["tables"][table]["sha256"], table
    assert reused["as_of_inputs"] == cold["as_of_inputs"]
    assert cold["io"]["reused_bytes_total"] == 0


def test_only_changed_parts_are_written(builds: dict[str, Any]) -> None:
    status = maintained_adjusted_daily.current_generation(builds["partitioned"])
    io = status["io"]
    assert status["layout"]["name"] == parts.LAYOUT and status["build"]["reused_from"] == builds["first"]["generation"]
    assert io["reused_bytes_total"] > 0 and io["written_bytes_total"] > 0
    assert io["generation_bytes_total"] == io["reused_bytes_total"] + io["written_bytes_total"]
    assert builds["second"]["io"]["reused_bytes_total"] == io["reused_bytes_total"]
    today = Path(status["path"])
    yesterday = Path(maintained_adjusted_daily.current_generation(builds["partitioned"], generation=builds["first"]["generation"])["path"])

    def linked(relative: str) -> bool:
        return (today / relative).stat().st_ino == (yesterday / relative).stat().st_ino

    # An ordinary day: last year's rows are untouched, this year's part gains a row.
    assert linked("raw/b11-y2025.parquet") and not linked("raw/b11-y2026.parquet")
    # 2337's ex-date today restates its whole adjusted history, so bucket 23's 2025 part is
    # rewritten in the adjusted basis and its technical tables, but not in raw prices.
    assert linked("raw/b23-y2025.parquet")
    assert not linked("reference_factor_adjusted/b23-y2025.parquet")
    assert not linked("technical_daily/b23-y2025.parquet")
    assert linked("reference_factor_adjusted/b11-y2025.parquet")
    assert linked("actions.parquet") and not linked("calendar.parquet")


def test_the_previous_generation_can_be_pruned(builds: dict[str, Any]) -> None:
    family = maintained_adjusted_daily.family_dir(builds["partitioned"])
    removed = maintained_adjusted_daily._prune(family, [builds["second"]["generation"]])
    assert removed == [builds["first"]["generation"]]
    _same(maintained_adjusted_daily.read_adjusted_daily, builds, basis="raw")
    _same(maintained_adjusted_daily.read_technical, builds, table="daily")


def test_a_damaged_part_is_refused_and_not_reused(builds: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    status = maintained_adjusted_daily.current_generation(builds["cold"])
    manifest = read_json(Path(status["path"]) / status["bases"]["raw"]["file"])
    target = Path(status["path"]) / "raw" / manifest["parts"][0]["file"]
    data = bytearray(target.read_bytes())
    data[-20] ^= 0xFF
    target.chmod(0o644)
    target.write_bytes(bytes(data))
    with pytest.raises(ValueError, match="SHA-256"):
        maintained_adjusted_daily.read_adjusted_daily("raw", root=builds["cold"])
    monkeypatch.setattr(maintained_adjusted_daily, "datetime", _Later(5))
    rebuilt = maintained_adjusted_daily.update(producer_root=tmp_path / "producer-today", root=builds["cold"], layout=parts.LAYOUT)
    assert Path(rebuilt["path"], "raw", manifest["parts"][0]["file"]).stat().st_ino != target.stat().st_ino
    _same(maintained_adjusted_daily.read_adjusted_daily, {"single": builds["single"], "partitioned": builds["cold"]}, basis="raw")


def test_switching_layout_rebuilds_even_when_inputs_are_unchanged(builds: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        maintained_adjusted_daily, "_unchanged_since_current", lambda previous, root, producer_root: maintained_adjusted_daily.current_generation(root)
    )
    monkeypatch.setattr(maintained_adjusted_daily, "datetime", _Later(7))
    skipped = maintained_adjusted_daily.update(producer_root=tmp_path / "producer-today", root=builds["single"], skip_unchanged=True)
    assert skipped.get("unchanged") is True
    switched = maintained_adjusted_daily.update(producer_root=tmp_path / "producer-today", root=builds["single"], skip_unchanged=True, layout=parts.LAYOUT)
    assert not switched.get("unchanged") and maintained_adjusted_daily.current_generation(builds["single"])["layout"]["name"] == parts.LAYOUT


def test_coverage_scans_the_parts_like_the_single_file(builds: dict[str, Any]) -> None:
    from research_core.security_coverage_sources import parquet_members

    def members(root: Path) -> list[dict[str, Any]]:
        status = maintained_adjusted_daily.current_generation(root)
        files = maintained_adjusted_daily.table_files(status, status["bases"]["reference_factor_adjusted"])
        return parquet_members([Path(item["path"]) for item in files], {}, deadline=float("inf"))

    single, partitioned = members(builds["single"]), members(builds["partitioned"])
    assert single == partitioned and len(single) == len(CODES)


def test_the_frozen_pr17_binding_refuses_a_partitioned_generation(builds: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from research_core import pattern_scan_shared_prices_v4 as shared

    monkeypatch.setattr(shared, "_calendar", lambda calendar: {})
    status = maintained_adjusted_daily.current_generation(builds["partitioned"])
    with pytest.raises(ValueError, match="single-file generations only"):
        shared.make_price_reference(builds["partitioned"], status["generation"], pd.DatetimeIndex(DATES))


def test_compare_layouts_finds_identical_cells_and_stays_out_of_the_shared_root(
    builds: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    monkeypatch.setattr(maintained_adjusted_daily, "shared_data_root", lambda: shared)
    monkeypatch.setattr(maintained_adjusted_daily, "datetime", _Later(11))
    with pytest.raises(ValueError, match="outside the shared root"):
        maintained_adjusted_daily.compare_layouts(tmp_path / "producer-today", shared / "scratch")
    report = maintained_adjusted_daily.compare_layouts(tmp_path / "producer-today", tmp_path / "scratch", workers=2)
    assert report["identical"] and report["inputs_unchanged"] and report["manifests_equal"] and not report["mismatches"]
    assert report["tables"]["raw"]["rows"] > 0 and report["io"]["reused"]["reused_bytes_total"] > 0
    assert not any(shared.iterdir())
