"""Synthetic proofs for `pattern-state.v1`: shape, union rule, no look-ahead, worker-independent output."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest

from research_core import pattern_state_v1 as state
from research_core.patterns.scan_contract_v1 import Bars


def synthetic(n: int = 900, seed: int = 7, gap: tuple[int, int] | None = (300, 303), lead: int = 0) -> pd.DataFrame:
    """Random-walk prices with cup-like swings, volume spikes and an invalid-row gap, padded like prepare_prices."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2012-01-02", periods=n + lead)
    close = 40 * np.exp(np.cumsum(rng.normal(0.0004, 0.02, n + lead)) + 0.25 * np.sin(np.arange(n + lead) / 40))
    spread = close * rng.uniform(0.005, 0.03, n + lead)
    low, high = close - spread, close + spread
    opening = np.clip(close + rng.normal(0, 0.004, n + lead) * close, low, high)
    volume = rng.integers(500, 3000, n + lead).astype(float)
    volume[rng.random(n + lead) < 0.04] *= 3
    frame = pd.DataFrame(
        {
            "Open": opening,
            "High": high,
            "Low": low,
            "Close": close,
            "RawOpen": opening,
            "RawHigh": high,
            "RawLow": low,
            "RawClose": close,
            "VolumeLots": volume,
            "Turnover": close * volume,
            "Quality": True,
            "quality_reason": None,
        },
        index=days,
    )
    if gap is not None:
        lo, hi = gap
        frame.iloc[lo:hi, frame.columns.get_indexer(["Open", "High", "Low", "Close", "RawClose", "VolumeLots"])] = np.nan
        frame.iloc[lo:hi, frame.columns.get_indexer(["Quality"])] = False
        frame.iloc[lo:hi, frame.columns.get_indexer(["quality_reason"])] = "missing_official_quote"
    if lead:
        frame.iloc[:lead, frame.columns.get_indexer(["Open", "High", "Low", "Close", "RawClose", "VolumeLots"])] = np.nan
        frame.iloc[:lead, frame.columns.get_indexer(["Quality"])] = False
        frame.iloc[:lead, frame.columns.get_indexer(["quality_reason"])] = "missing_official_quote"
    return frame


def test_columns_follow_the_twelve_detectors_and_states_are_valid() -> None:
    result = state.compute_stock("9999", synthetic(), detail=True)
    columns = [name for name in result.daily.columns if name not in ("Code", "Date")]
    assert [name for name in columns if ":" not in name] == list(state.PATTERN_IDS)
    assert len(state.PATTERN_IDS) == 12
    assert set(np.unique(result.daily[columns].to_numpy())) <= {-1, 0, 1}
    assert {str(result.daily[name].dtype) for name in columns} == {"int8"}
    assert result.daily["Date"].is_monotonic_increasing and result.daily["Date"].is_unique
    # Warmup is unknown, never zero.
    assert (result.daily.loc[:5, columns] == -1).all().all()
    assert (result.daily[columns] == 1).any().any(), "synthetic series must exercise at least one true state"


def test_union_rule_and_events_match_states() -> None:
    result = state.compute_stock("9999", synthetic(), detail=True)
    bars, scans = state.scan_stock(synthetic())
    daily = result.daily.reset_index(drop=True)
    for scan in scans:
        sub = np.column_stack([daily[f"{scan.pattern_id}:{s}"].to_numpy() for s in scan.subtype_ids])
        expected = np.where((sub == 1).any(axis=1), 1, np.where((sub == -1).any(axis=1), -1, 0))
        assert (daily[scan.pattern_id].to_numpy() == expected).all()
        trues = {(s, d) for s in scan.subtype_ids for d in daily.loc[daily[f"{scan.pattern_id}:{s}"] == 1, "Date"]}
        mine = result.events[result.events["pattern_id"] == scan.pattern_id]
        assert trues == set(zip(mine["subtype_id"], mine["confirmed_at"], strict=True))
    assert len(bars) == len(daily)
    # confirmed_at is the session of the true state, window_start is never later than it.
    assert (result.events["window_start_date"] <= result.events["confirmed_at"]).all()


def test_unknown_spans_expand_to_the_unknown_states() -> None:
    result = state.compute_stock("9999", synthetic(), detail=True)
    columns = [name for name in result.daily.columns if name not in ("Code", "Date") and ":" in name]
    dates = pd.DatetimeIndex(result.daily["Date"])
    stored = {(name, day) for name in columns for day in dates[(result.daily[name] == -1).to_numpy()]}
    expanded = set()
    for row in result.unknowns.to_dict("records"):
        for day in dates[(dates >= row["start_date"]) & (dates <= row["end_date"])]:
            expanded.add((f"{row['pattern_id']}:{row['subtype_id']}", day))
    assert expanded == stored
    assert result.unknowns["reason"].str.len().gt(0).all()


@pytest.mark.parametrize("cut", [150, 299, 306, 420, 640, 899])
def test_no_lookahead_truncating_the_future_changes_nothing(cut: int) -> None:
    """Rows up to `cut` are identical whether or not later sessions exist: warmup, just after an invalid gap, mid-series."""
    full_prices = synthetic()
    full = state.compute_stock("9999", full_prices, detail=True)
    short = state.compute_stock("9999", full_prices.iloc[: cut + 1], detail=True)
    n = len(short.daily)
    pd.testing.assert_frame_equal(full.daily.iloc[:n].reset_index(drop=True), short.daily.reset_index(drop=True))
    cutoff = pd.DatetimeIndex(short.daily["Date"])[-1]
    full_events = full.events[full.events["confirmed_at"] <= cutoff].reset_index(drop=True)
    pd.testing.assert_frame_equal(full_events, short.events.reset_index(drop=True))
    # Unknown spans that end before the cut are identical; one still open at the cut may extend later.
    closed = full.unknowns[full.unknowns["end_date"] < cutoff].reset_index(drop=True)
    stable = short.unknowns[short.unknowns["end_date"] < cutoff].reset_index(drop=True)
    pd.testing.assert_frame_equal(closed, stable)
    assert full.detail is not None and short.detail is not None
    left = full.detail[full.detail["confirmed_at"] <= cutoff].drop(columns=["t0_index"]).reset_index(drop=True)
    pd.testing.assert_frame_equal(left, short.detail.drop(columns=["t0_index"]).reset_index(drop=True))


def test_changing_only_future_prices_never_changes_past_states() -> None:
    base = synthetic()
    altered = base.copy()
    altered.iloc[500:, altered.columns.get_indexer(["Open", "High", "Low", "Close", "RawClose"])] *= 3.0
    left = state.compute_stock("9999", base).daily
    right = state.compute_stock("9999", altered).daily
    pd.testing.assert_frame_equal(left.iloc[:500].reset_index(drop=True), right.iloc[:500].reset_index(drop=True))
    assert not left.iloc[500:].reset_index(drop=True).equals(right.iloc[500:].reset_index(drop=True))


def test_calendar_padding_is_not_stored_and_inner_gap_is() -> None:
    padded = synthetic(lead=30)
    padded.iloc[-10:, padded.columns.get_indexer(["Open", "High", "Low", "Close", "RawClose", "VolumeLots"])] = np.nan
    padded.iloc[-10:, padded.columns.get_indexer(["Quality"])] = False
    padded.iloc[-10:, padded.columns.get_indexer(["quality_reason"])] = "missing_official_quote"
    result = state.compute_stock("9999", padded)
    assert result.daily["Date"].iloc[0] == padded.index[30]
    assert result.daily["Date"].iloc[-1] == padded.index[-11]
    inner = padded.index[330:333]
    assert inner.isin(result.daily["Date"]).all()


def test_build_order_and_content_do_not_depend_on_batching(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prices = {code: synthetic(seed=seed, n=700) for code, seed in (("1001", 1), ("1002", 2), ("1003", 3))}

    def fake_read(root: Path, generation: str, asof: str, codes: tuple[str, ...]) -> dict[str, pd.DataFrame]:
        return {code: prices[code] for code in codes}

    monkeypatch.setattr(state, "read_prepared", fake_read)
    one = state.build_generation(tmp_path / "w1", root=tmp_path, generation="g", asof="2020-01-01", codes=["1003", "1001", "1002"], workers=1, batch=2)
    # One-vs-many workers is checked on real data by `scripts.pattern_state measure` (spawned workers do not see monkeypatches).
    other = state.build_generation(tmp_path / "w1b", root=tmp_path, generation="g", asof="2020-01-01", codes=["1003", "1001", "1002"], workers=1, batch=1)
    for name, file in state.FILES.items():
        assert pq.read_table(tmp_path / "w1" / file).equals(pq.read_table(tmp_path / "w1b" / file)), name
    assert one["counts"] == other["counts"] and one["counts"]["stocks"] == 3
    daily = pq.read_table(tmp_path / "w1" / state.FILES["daily"])
    assert daily.column("Code").to_pylist()[0] == "1003", "stocks keep the requested order, one row group each"
    assert pq.ParquetFile(tmp_path / "w1" / state.FILES["daily"]).num_row_groups == 3
    long = state.read_states(tmp_path / "w1", codes=["1001"], long=True)
    assert set(long["state"].unique()) <= {-1, 0, 1} and set(long["pattern"]) >= set(state.PATTERN_IDS)


def test_bars_contract_is_the_pr17_one() -> None:
    frame = synthetic()
    indicators, _ = state.prepare_detector_frame(frame)
    assert len(Bars.from_frame(indicators)) == len(frame)


def test_stock_without_any_event_keeps_empty_audit_columns() -> None:
    """A stock with no true state must still yield typed empty events/detail (the full PR17 comparison hit this)."""
    flat = synthetic(n=60, gap=None)
    for column in ("Open", "High", "Low", "Close", "RawClose", "RawOpen", "RawHigh", "RawLow"):
        flat[column] = 10.0
    flat["VolumeLots"] = 1000.0
    result = state.compute_stock("9998", flat, detail=True)
    assert len(result.events) == 0
    assert result.detail is not None and len(result.detail) == 0
    assert {"pattern_id", "subtype_id", "t0_index", "window_start_index", "details_json"} <= set(result.detail.columns)
    assert list(result.events.columns) == state.EVENT_SCHEMA.names
