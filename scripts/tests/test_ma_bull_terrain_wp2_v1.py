"""Synthetic tests for WP2 of `ma-bull-terrain.v1`; no market data is read."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from research_core import ma_bull_terrain_counts_v1 as wp1
from research_core import ma_bull_terrain_v1 as mbt
from research_core import ma_bull_terrain_wp2_v1 as wp2

N = 900


def _stock(seed: int = 7, n: int = N) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    steps = rng.normal(0, 1.2, n) + 0.6 * np.sin(np.arange(n) / 25)
    close = np.maximum(90 + np.cumsum(steps), 10)
    idx = pd.bdate_range("2012-01-02", periods=n)
    return pd.DataFrame(
        {
            "Open": close,
            "High": close + 0.6,
            "Low": close - 0.6,
            "Close": close,
            "VolumeLots": 1000.0 * (1 + 0.5 * rng.random(n)),
            "RawClose": close,
            "Quality": True,
            "quality_reason": pd.Series([None] * n, dtype=object).to_numpy(),
            "volume_status": "observed",
        },
        index=idx,
    )


def _inputs(reference: pd.DataFrame) -> dict[str, object]:
    n = len(reference)
    bench = reference["Close"].to_numpy(dtype=np.float64)
    return {
        "industry": "半導體業",
        "bench_close": bench,
        "bench_valid": np.ones(n, dtype=bool),
        "bench_open": bench,
        "bench_open_valid": np.ones(n, dtype=bool),
        "last": n - 1,
    }


def _wp1_rows(reference: pd.DataFrame) -> pd.DataFrame:
    inputs = _inputs(reference)
    events, _ = wp1.event_rows(
        "9999",
        reference,
        pd.Series(1.0, index=reference.index),
        industry=inputs["industry"],  # type: ignore[arg-type]
        bench_close=inputs["bench_close"],  # type: ignore[arg-type]
        bench_valid=inputs["bench_valid"],  # type: ignore[arg-type]
        last=inputs["last"],  # type: ignore[arg-type]
    )
    return wp2._roundtrip(events)  # noqa: SLF001 - as WP1 wrote it


def _outcomes(reference: pd.DataFrame, rows: pd.DataFrame) -> pd.DataFrame:
    return wp2.stock_outcomes("9999", reference, pd.Series(1.0, index=reference.index), rows, **_inputs(reference))  # type: ignore[arg-type]


def test_day_status_splits_suspended_and_missing() -> None:
    reference = _stock()
    reference.loc[reference.index[100], ["Quality", "quality_reason", "volume_status"]] = [False, "invalid_ohlc", "zero"]
    reference.loc[reference.index[101], ["Quality", "quality_reason", "volume_status"]] = [False, "missing_official_quote", "missing_or_invalid"]
    reference.loc[reference.index[102], ["Quality", "quality_reason", "volume_status"]] = [False, "invalid_ohlc", "observed"]
    masked, _ = wp1.prepared_valid(reference)
    status = wp2.day_status(reference, masked)
    assert list(status[99:103]) == [mbt.DAY_VALID, mbt.DAY_SUSPENDED, mbt.DAY_MISSING, mbt.DAY_MISSING]


def test_stock_outcomes_check_wp1_rows_and_label_only_the_main_sample() -> None:
    reference = _stock()
    rows = _wp1_rows(reference)
    out = _outcomes(reference, rows)
    main = rows.loc[rows["unknown_reason"].isna()]
    assert len(out) == len(main) and len(out) >= 2
    assert out["t0"].tolist() == main["t0"].tolist()
    bars, _ = wp1.stock_bars(reference)
    for event in out.to_dict(orient="records"):
        outcome = mbt.label_outcome(bars, int(event["t0"]), float(event["atr0"]), len(reference) - 1)
        assert (event["kind"], event["y"], event["label_day"]) == (outcome.kind, outcome.y, outcome.label_day)
        assert event["trade"] in wp2.TRADE_STATUSES
    assert set(out["kind"]) <= set(wp2.OUTCOME_KINDS)


def test_a_rebuilt_row_that_differs_from_wp1_stops() -> None:
    reference = _stock()
    rows = _wp1_rows(reference)
    changed = rows.copy()
    changed.loc[changed.index[0], "dist60"] = changed["dist60"].iloc[0] + 1e-6
    with pytest.raises(wp2.EventMismatch, match="differ"):
        _outcomes(reference, changed)
    with pytest.raises(wp2.EventMismatch, match="columns"):
        _outcomes(reference, rows.drop(columns="industry"))


def test_another_industry_mapping_than_wp1_stops() -> None:
    reference = _stock()
    rows = _wp1_rows(reference)
    inputs = _inputs(reference) | {"industry": "食品工業"}
    with pytest.raises(wp2.EventMismatch):
        wp2.stock_outcomes("9999", reference, pd.Series(1.0, index=reference.index), rows, **inputs)  # type: ignore[arg-type]


def test_bootstrap_many_matches_the_wp0_bootstrap() -> None:
    rng = np.random.default_rng(3)
    events = pd.DataFrame({"code": rng.integers(0, 12, 200).astype(str), "year": rng.integers(2010, 2016, 200), "y": rng.integers(0, 2, 200)})

    def statistic(e: pd.DataFrame, w: np.ndarray) -> float:
        y = e["y"].to_numpy(dtype=np.float64)
        return float(np.average(y, weights=w)) if w.sum() else math.nan

    single = mbt.bootstrap(events, statistic, rounds=50, seed=11)
    many = wp2.bootstrap_many(events, lambda e, w: {"a": statistic(e, w), "b": -statistic(e, w)}, ("a", "b"), rounds=50, seed=11)
    np.testing.assert_array_equal(single, many["a"])
    np.testing.assert_array_equal(-single, many["b"])
    with pytest.raises(ValueError):
        wp2.bootstrap_many(events, lambda e, w: {}, ("a",), rounds=0)


def test_bull_days_and_q_differs() -> None:
    aligned = np.array([True, True, True, False, True])
    assert wp2.bull_days(aligned, 0, 4) == 3
    assert wp2.bull_days(aligned, 4, 4) == 1
    assert wp2.bull_days(aligned, 3, 4) == 0
    q = np.array([10.0, 10.0, 10.0])
    valid = np.array([True, True, True])
    assert not wp2.q_differs(q, np.array([10.0, 10.0, 10.0]), valid, 0, 2)
    assert wp2.q_differs(q, np.array([10.0, np.nan, 10.0]), valid, 0, 2)
    assert not wp2.q_differs(q, np.array([10.0, np.nan, 10.0]), np.array([True, False, True]), 0, 2)


def _events(n: int = 4000, seed: int = 5) -> pd.DataFrame:
    """A synthetic outcome table with a planted G1 effect."""
    rng = np.random.default_rng(seed)
    groups = rng.choice(mbt.GROUPS, size=n, p=[0.3, 0.15, 0.25, 0.05, 0.05, 0.2])
    dist60 = rng.normal(1, 1, n)
    ret20 = rng.normal(0.05, 0.05, n)
    logit = -1 + 0.2 * dist60 + np.where(np.isin(groups, ["G1a", "G1b"]), 0.6, 0.0)
    y = (rng.random(n) < 1 / (1 + np.exp(-logit))).astype(int)
    kind = np.where(y == 1, "up", rng.choice(["down", "undecided", "stopped"], size=n, p=[0.7, 0.25, 0.05]))
    settled = rng.random(n) < 0.8
    return pd.DataFrame({
        "code": rng.integers(0, 200, n).astype(str),
        "year": rng.integers(2010, 2027, n),
        "t0": rng.integers(300, 4000, n),
        "group": groups,
        "y": y,
        "dist60": dist60,
        "ret20": ret20,
        "atrp": rng.uniform(0.01, 0.05, n),
        "liq": rng.uniform(14, 20, n),
        "flag_a": np.where(np.isin(groups, ["G1a", "G1b", "G1c"]), "A1", "none"),
        "flag_s": np.where(groups == "G2", "S", "none"),
        "flag_r": rng.choice(["R", "none"], size=n),
        "price_a": rng.choice(["A1", "none"], size=n),
        "price_s": rng.choice(["S", "none"], size=n, p=[0.02, 0.98]),
        **{w: rng.choice([1, 0, -1], size=n, p=[0.4, 0.55, 0.05]) for w in wp2.W_NAMES},
        "electronics": rng.choice([1, 0], size=n),
        "market_up": rng.choice([1, 0, -1], size=n, p=[0.6, 0.38, 0.02]),
        "kind": kind,
        "label_day": rng.integers(300, 4100, n),
        "suspended_days": rng.choice([0, 1], size=n, p=[0.95, 0.05]),
        "missing_days": rng.choice([0, 2], size=n, p=[0.97, 0.03]),
        "q_differs": rng.random(n) < 0.1,
        "bull_days": rng.integers(0, 60, n),
        "ret60": rng.normal(0.02, 0.1, n),
        "ret120": rng.normal(0.03, 0.15, n),
        "trade": np.where(settled, "settled", "unsettled"),
        "comparable": settled & (rng.random(n) < 0.95),
        "net": rng.normal(0.01, 0.1, n),
        "excess": rng.normal(0.0, 0.1, n),
        "holding": rng.integers(1, 120, n),
        "drawdown": -rng.uniform(0, 0.3, n),
        "stopped_close": np.where(kind == "stopped", -0.5, np.nan),
        "stopped_zero": np.where(kind == "stopped", -1.0, np.nan),
    })


def test_p_family_judges_with_gate_holm_halves_and_headline() -> None:
    events = _events()
    result = wp2.p_family(events, rounds=40)
    items = {item["item"]: item for item in result["items"]}
    assert set(items) == set(mbt.CONTRASTS)
    assert items["P1"]["estimate"] > 0.05
    assert items["P1"]["side_a"]["y1"] + items["P1"]["side_a"]["y0"] == items["P1"]["side_a"]["events"]
    assert all(item["verdict"] in mbt.VERDICTS for item in items.values())
    assert not items["P3"]["gated"] and items["P3"]["verdict"] == "undeterminable"  # G2 is too small here
    assert result["headline"] in ("supported", "not_supported", "undetermined")


def test_x_w_s_families_run_on_their_own_samples() -> None:
    events = _events()
    x = wp2.x_family(events, rounds=10)
    assert [item["item"] for item in x["items"]] == ["X1", "X2", "X3", "X4"]
    w = wp2.w_family(events, rounds=10)
    assert all(item["sample"] == int(events[item["target"]].ne(-1).sum()) for item in w["items"])
    assert all(item["reported_as"] in ("higher", "lower", "no_difference", "undeterminable") for item in w["items"])
    s = wp2.s_family(events, rounds=10)
    by_item = {item["item"]: item for item in s["items"]}
    assert by_item["S2"]["sample"] == int(events["market_up"].ne(-1).sum())
    assert not by_item["S3"]["cells_meet_minimum"] and not by_item["S3"]["confirmation_candidate"]


def test_trade_summary_and_excess_difference() -> None:
    trades = pd.DataFrame({"group": ["G0", "G0", "G1a", "G1b", "G2"], "excess": [0.0, 0.2, 0.3, 0.1, -0.1]})
    diff = wp2.excess_differences(trades)
    assert math.isclose(diff["G1"], 0.2 - 0.1) and math.isclose(diff["G2"], -0.2) and math.isnan(diff["G3"])
    summary = wp2.trade_summary(_events(), rounds=10)
    g0 = summary["all"]["per_group"]["G0"]
    assert g0["settled"] + g0["unsettled"] + g0["no_entry"] + g0["decided_before_entry"] == g0["events"]
    assert summary["turnover_ge_30m"]["per_group"]["G0"]["events"] < g0["events"]


def test_sensitivity_samples_and_descriptions() -> None:
    events = _events()
    samples = wp2.sensitivity_samples(events)
    assert not bool(samples["without_stopped"]["kind"].eq("stopped").any())
    assert bool(samples["without_missing_before_decision"]["missing_days"].eq(0).all())
    described = wp2.describe(events, stocks_last_valid_before_cutoff=34)
    assert sum(described["outcomes"][g]["events"] for g in mbt.GROUPS) == len(events)
    assert set(described["overlap"]) == set(mbt.CONTRASTS)


def test_every_stage_b_job_runs_and_unknown_names_are_refused() -> None:
    events = _events(2500)
    calendar = pd.bdate_range("2010-01-04", periods=4110)
    for name in wp2.FAMILIES:
        assert wp2.score_family(name, events, calendar, rounds=3) is not None
    rows = wp2.score_family("brier", events, calendar, rounds=3)
    assert {row["year"] for row in rows} <= set(range(mbt.BRIER_FIRST_YEAR, mbt.BRIER_LAST_YEAR + 1))
    with pytest.raises(ValueError):
        wp2.score_family("Q", events, calendar)


def _flat(n: int = 400) -> pd.DataFrame:
    """No MA1 event: a constant price never puts SMA5 > SMA10 > SMA20 > SMA60."""
    reference = _stock(n=n)
    for column in ("Open", "Close", "RawClose"):
        reference[column] = 50.0
    reference["High"], reference["Low"] = 50.5, 49.5
    return reference


def test_a_stock_without_events_returns_an_empty_table_with_the_schema() -> None:
    reference = _flat()
    rows = _wp1_rows(reference)
    assert not len(rows)
    out = _outcomes(reference, rows)
    assert not len(out) and tuple(out.columns[-len(wp2.OUTCOME_COLUMNS) :]) == wp2.OUTCOME_COLUMNS
    schema = _wp1_rows(_stock()).iloc[:0]  # WP1's empty slice keeps its columns
    out = _outcomes(reference, schema)
    assert list(out.columns) == [*schema.columns, *wp2.OUTCOME_COLUMNS]


def test_events_where_wp1_has_none_and_none_where_wp1_has_some_both_stop() -> None:
    with pytest.raises(wp2.EventMismatch):
        _outcomes(_stock(), _wp1_rows(_stock()).iloc[:0])
    with pytest.raises(wp2.EventMismatch):
        _outcomes(_flat(), _wp1_rows(_stock()))


def test_a_stock_with_only_excluded_events_returns_an_empty_table() -> None:
    reference = _stock()
    inputs = _inputs(reference)
    first = int(_wp1_rows(reference)["t0"].iloc[0])
    last = first + mbt.HORIZON - 1  # every event's window is now past the cutoff
    inputs["last"] = last
    bench = reference["Close"].to_numpy(dtype=np.float64)
    ones = np.ones(len(reference), dtype=bool)
    events, _ = wp1.event_rows("9999", reference, pd.Series(1.0, index=reference.index), industry="半導體業", bench_close=bench, bench_valid=ones, last=last)
    rows = wp2._roundtrip(events)  # noqa: SLF001
    assert len(rows) and not bool(rows["unknown_reason"].isna().any())
    out = wp2.stock_outcomes("9999", reference, pd.Series(1.0, index=reference.index), rows, **inputs)  # type: ignore[arg-type]
    assert not len(out) and list(out.columns) == [*rows.columns, *wp2.OUTCOME_COLUMNS]


def test_overlap_keeps_the_cell_table() -> None:
    events = _events()
    result = wp2.overlaps(events)["P1"]
    table = pd.DataFrame(result["table"])
    sides = events["group"].isin(["G1a", "G1b", "G0"])
    assert int(table[["a", "b"]].to_numpy().sum()) == int(sides.sum())
    sparse = table.loc[(table["a"] < mbt.SPARSE_CELL) | (table["b"] < mbt.SPARSE_CELL)]
    assert math.isclose(result["sparse_share"], float(sparse[["a", "b"]].to_numpy().sum()) / int(sides.sum()))
    assert len(table) == result["cells"]


def test_w_verdict_is_symmetric_in_both_directions() -> None:
    draws = mbt.Draws(0.0, 0.1, 0.001, 2000, 2000)
    assert wp2.w_verdict(True, True, 0.05, 0.03, 0.02, draws) == ("helpful", "higher")
    assert wp2.w_verdict(True, True, -0.05, -0.03, -0.02, draws) == ("helpful", "lower")
    # lower now needs both halves too, as higher always did
    assert wp2.w_verdict(True, True, -0.05, -0.03, 0.01, draws) == ("no_difference", "no_difference")
    assert wp2.w_verdict(True, False, -0.05, -0.03, -0.02, draws) == ("no_difference", "no_difference")
    assert wp2.w_verdict(False, True, -0.05, -0.03, -0.02, draws) == ("undeterminable", "undeterminable")
