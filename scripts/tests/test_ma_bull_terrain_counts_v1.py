"""Synthetic tests for the WP1 counts of `ma-bull-terrain.v1`; no market data is read, no outcome computed."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from research_core import ma_bull_terrain_counts_v1 as wp1
from research_core import ma_bull_terrain_v1 as mbt
from research_core import technical_daily_v1 as tech
from research_core import volume_by_price_v1 as vbp

N = 900


def _stock(seed: int = 7, n: int = N, lots: float = 1000.0) -> pd.DataFrame:
    """A random walk with up and down swings, so MA1 starts several times."""
    rng = np.random.default_rng(seed)
    steps = rng.normal(0, 1.2, n) + 0.6 * np.sin(np.arange(n) / 25)
    close = np.maximum(30 + np.cumsum(steps) + 60, 10)
    idx = pd.bdate_range("2012-01-02", periods=n)
    return pd.DataFrame(
        {
            "Open": close,
            "High": close + 0.6,
            "Low": close - 0.6,
            "Close": close,
            "VolumeLots": lots * (1 + 0.5 * rng.random(n)),
            "RawClose": close,
            "Quality": True,
        },
        index=idx,
    )


def _rows(reference: pd.DataFrame, *, last: int | None = None, industry: str | None = "半導體業") -> tuple[pd.DataFrame, dict[str, int]]:
    n = len(reference)
    bench = reference["Close"].to_numpy(dtype=np.float64)
    return wp1.event_rows(
        "9999",
        reference,
        pd.Series(1.0, index=reference.index),
        industry=industry,
        bench_close=bench,
        bench_valid=np.ones(n, dtype=bool),
        last=n - 1 if last is None else last,
    )


def test_events_are_first_bull_days_on_eligible_days_with_cooldown() -> None:
    reference = _stock()
    events, tally = _rows(reference)
    assert len(events) >= 3 and tally["events"] == len(events)
    daily, _ = tech.compute_technical("9999", reference)
    sma = daily.set_index("Date")[["SMA5", "SMA10", "SMA20", "SMA60"]].to_numpy()
    for t0 in events["t0"]:
        now, before = sma[t0], sma[t0 - 1]
        assert now[0] > now[1] > now[2] > now[3]
        assert not (before[0] > before[1] > before[2] > before[3])
    assert (np.diff(events["t0"].to_numpy()) > 20).all()


def test_rows_use_the_wp0_functions_known_at_t0() -> None:
    reference = _stock(seed=11)
    events, _ = _rows(reference)
    bars, _ = wp1.stock_bars(reference)
    volume = vbp.StockBars.from_prepared(reference, pd.Series(1.0, index=reference.index))
    bands, lines = mbt.volume_bands(volume), mbt.price_lines(bars)
    for row in events.to_dict(orient="records"):
        t0, atr0 = int(row["t0"]), float(row["atr0"])
        vol = mbt.flags(bars, bands, t0, atr0)
        price = mbt.flags(bars, lines, t0, atr0)
        assert (row["flag_a"], row["flag_s"], row["flag_r"]) == (vol.a.state, vol.s, vol.r)
        assert (row["price_a"], row["price_s"], row["price_r"]) == (price.a.state, price.s, price.r)
        assert row["group"] == mbt.main_group(vol)
        assert row["electronics"] == 1
        assert row["market_up"] in (-1, 0, 1)
    assert set(events.columns).isdisjoint(wp1.OUTCOME_COLUMNS)


def test_liq_is_the_prior_20_day_mean_raw_turnover_in_ntd() -> None:
    reference = _stock(seed=3, lots=2000.0)
    events, _ = _rows(reference)
    row = events.iloc[0]
    t0 = int(row["t0"])
    raw = (reference["RawClose"] * reference["VolumeLots"]).to_numpy()
    assert math.isclose(row["liq"], math.log1p(1000.0 * raw[t0 - 20 : t0].mean()), rel_tol=1e-12)


def test_window_past_the_cutoff_is_excluded_by_t0_alone() -> None:
    reference = _stock()
    events, _ = _rows(reference)
    t0 = int(events["t0"].iloc[0])
    assert t0 + mbt.HORIZON < len(reference) - 1
    cut, _ = _rows(reference, last=t0 + mbt.HORIZON - 1)
    first = cut.loc[cut["t0"].eq(t0)].iloc[0]
    assert first["unknown_reason"] == "window_past_cutoff" and bool(first["past_cutoff"])
    keep, _ = _rows(reference, last=t0 + mbt.HORIZON)
    assert keep.loc[keep["t0"].eq(t0), "unknown_reason"].iloc[0] != "window_past_cutoff"


def test_quality_row_with_bad_ohlc_is_missing_and_counted() -> None:
    reference = _stock()
    reference.iloc[400, reference.columns.get_loc("High")] = reference["Close"].iloc[400] - 1.0  # high below close
    bars, bad = wp1.stock_bars(reference)
    assert bad == 1 and not bars.valid[400] and bars.valid[399]
    _, tally = _rows(reference)
    assert tally["quality_true_bad_ohlc"] == 1


@pytest.mark.parametrize("column, delta", [("Open", +5.0), ("Close", +5.0)])
def test_a_quality_row_with_bad_ohlc_is_missing_for_every_consumer(column: str, delta: float) -> None:
    """Open above High, or High below Close, with every other value valid: one missing day for all."""
    reference = _stock(seed=5)
    day = 500
    reference.iloc[day, reference.columns.get_loc(column)] = reference["High"].iloc[day] + delta
    masked, removed = wp1.prepared_valid(reference)
    assert removed == 1 and not bool(masked["Quality"].iloc[day])
    bars, _ = wp1.stock_bars(reference)
    assert not bars.valid[day] and bars.valid[day - 1]
    # volume-by-price: every 120-day profile that contains the day is unknown
    volume = vbp.StockBars.from_prepared(masked, pd.Series(1.0, index=reference.index))
    assert volume.profile(day + 1) is None and volume.profile(day + vbp.WINDOW) is None
    assert volume.profile(day + vbp.WINDOW + 1) is not None
    unmasked = vbp.StockBars.from_prepared(reference, pd.Series(1.0, index=reference.index))
    if column == "Open":  # the volume-by-price reader alone does not check the open
        assert unmasked.profile(day + 1) is not None
    # eligibility: the day breaks the 60 consecutive valid rows
    eligible = wp1.daily_qualification(masked, ordinary_reference=True)["base_eligible"].to_numpy(dtype=bool)
    assert not eligible[day : day + 60].any() and eligible[day + 60]
    # technical averages and W2 see the same missing day
    daily, _ = tech.compute_technical("9999", masked)
    assert math.isnan(float(daily["SMA5"].iloc[day]))
    shares = volume.shares
    assert mbt.w2(shares, np.isfinite(shares), day + 10) is None
    _, tally = _rows(reference)
    assert tally["quality_true_bad_ohlc"] == 1 and tally["valid_rows"] == len(reference) - 1


def test_unclassified_industry_is_unknown() -> None:
    events, _ = _rows(_stock(), industry="未分類")
    assert bool(events["electronics"].eq(-1).all())
    events, _ = _rows(_stock(), industry="食品工業")
    assert bool(events["electronics"].eq(0).all())


def test_outcome_guard() -> None:
    with pytest.raises(AssertionError, match="outcome"):
        wp1.assert_no_outcome(pd.DataFrame({"code": ["1"], "y": [1]}))


def _event(
    code: str, year: int, group: str, *, a: str = "none", s: str = "none", r: str = "none", reason: str | None = None, **extra: object
) -> dict[str, object]:
    row: dict[str, object] = {
        "code": code,
        "t0": 100,
        "year": year,
        "flag_a": a,
        "flag_s": s,
        "flag_r": r,
        "group": group,
        "g0_kind": "away" if group == "G0" else None,
        "price_a": "none",
        "price_s": "none",
        "price_r": "none",
        "dist60": 1.0,
        "ret20": 0.05,
        "atrp": 0.02,
        "liq": 15.0,
        "w1": 1,
        "w2": 0,
        "w3": -1,
        "w4": 1,
        "electronics": 1,
        "market_up": 0,
        "controls_known": True,
        "unknown_reason": reason,
    }
    row.update(extra)
    return row


def test_summarize_counts_the_waterfall_groups_and_flag_overlap() -> None:
    rows = [
        _event("1", 2012, "G1a", a="A1", r="R"),
        _event("2", 2013, "G1b", a="A2", s="S"),
        _event("3", 2014, "G2", s="S", r="R"),
        _event("4", 2015, "G0"),
        _event("5", 2016, "G3", r="R"),
        _event("6", 2016, "unknown", a="unknown", reason="group_unknown"),
        _event("7", 2017, "G0", reason="window_past_cutoff"),
        _event("8", 2017, "G0", reason="control_unknown", dist60=math.nan, controls_known=False),
    ]
    stocks = {
        str(i): {"rows": 10, "valid_rows": 10, "quality_true_bad_ohlc": 0, "ma1_days": 1, "ma1_unknown_days": 0, "ma1_eligible_days": 1, "last_valid": 9}
        for i in range(1, 9)
    }
    stocks["9"] = {**stocks["1"], "last_valid": 5}
    summary = wp1.summarize(pd.DataFrame(rows), stocks, last=9)
    assert summary["outcome_read"] is False
    assert summary["waterfall"] == {
        "events_after_cooldown": 8,
        "atr0_not_positive": 0,
        "window_past_cutoff": 1,
        "group_unknown": 1,
        "control_unknown": 1,
        "main_sample": 5,
    }
    assert summary["control_unknown_by_variable"]["dist60"] == 1
    assert {g: summary["groups"][g]["events"] for g in mbt.GROUPS} == {"G0": 1, "G1a": 1, "G1b": 1, "G1c": 0, "G2": 1, "G3": 1}
    assert summary["comparisons"]["P1"]["side_a"]["events"] == 2
    assert summary["comparisons"]["P1"]["side_a"]["event_part_of_minimum"] is False
    # flags count every event V2 keeps: the five main events, the unknown-group one and the control-unknown one
    assert summary["flag_states"]["volume_bands"]["A"]["unknown"] == 1
    overlap = summary["flag_overlap"]
    assert overlap["events_with_three_flags_known"] == 6
    assert (overlap["A"], overlap["S"], overlap["R"]) == (2, 2, 3)
    assert (overlap["A_and_S"], overlap["A_and_R"], overlap["S_and_R"], overlap["A_and_S_and_R"]) == (1, 1, 1, 0)
    assert overlap["none"] == 2
    assert summary["x_family"]["X1"]["sample"] == 5  # the control-unknown event leaves the model samples
    assert summary["w_family"]["w3"]["unknown"] == 5
    assert summary["subgroups"]["electronics"]["P1:electronics=1"]["side_a"]["events"] == 2
    assert summary["universe"]["stocks_last_valid_before_cutoff"] == 1
    assert summary["g0_kind"] == {"no_band": 0, "away": 1}


def test_event_part_of_the_minimum() -> None:
    rows = [_event(str(i % 100), 2010 + i % 8, "G0") for i in range(300)]
    side = wp1._side(pd.DataFrame(rows))  # noqa: SLF001
    assert side["event_part_of_minimum"] is True
    side = wp1._side(pd.DataFrame(rows[:299]))  # noqa: SLF001
    assert side["event_part_of_minimum"] is False
