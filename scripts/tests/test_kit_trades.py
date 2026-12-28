"""Bought, held and beside 0050: hand-made cases, and every row equal to the CORE stop study. Invented prices only."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from research_core import core_stop_trades_v1 as earlier
from research_core import study_steps_v1 as steps
from research_core.core_stop_study_v1 import STUDY
from research_core.kit import market, trades
from scripts import check_kit_core_stop as check

N, T0 = 400, 80
DAYS = pd.bdate_range("2016-01-04", periods=N)
FIRST, SALE = T0 + 1, T0 + 253
ROUND_TRIP = (1 - 0.001) * (1 - 0.001425 - 0.003) / ((1 + 0.001) * (1 + 0.001425))
FUND_TRIP = (1 - 0.001) * (1 - 0.001425 - 0.001) / ((1 + 0.001) * (1 + 0.001425))


def frame(close: Any = 100.0, opened: Any = None, one_price: Any = (), gone: Any = ()) -> pd.DataFrame:
    c = np.broadcast_to(np.asarray(close, dtype=np.float64), N).copy()
    o = c.copy() if opened is None else np.asarray(opened, dtype=np.float64)
    table = pd.DataFrame({"Open": o, "High": np.maximum(o, c) * 1.01, "Low": np.minimum(o, c) * 0.99, "Close": c}, index=DAYS)
    table.iloc[list(one_price), :4] = c[list(one_price)][:, None]
    table.iloc[list(gone), :4] = np.nan
    return table.assign(VolumeLots=5000.0, RawClose=c, Quality=~np.isin(np.arange(N), list(gone)), quality_reason=None)


FUND = trades.fund_prices(frame(50.0))


def run(reference: pd.DataFrame, fund: market.Prices = FUND, **options: int) -> dict[str, Any]:
    return trades.buy_and_hold(market.prices(reference), fund, T0, **options)


def path(changes: dict[int, float]) -> np.ndarray[Any, np.dtype[np.float64]]:
    """100, and from each day given on, the value given."""
    values = np.full(N, 100.0)
    for day, value in sorted(changes.items()):
        values[day:] = value
    return values


def test_a_year_at_one_price_costs_one_round_trip() -> None:
    row = run(frame())
    assert (row["status"], row["entry"], row["exit"]) == ("complete", FIRST, SALE)
    assert row["net"] == pytest.approx(ROUND_TRIP) and row["fund"] == pytest.approx(FUND_TRIP)
    assert run(frame(path({T0 + 21: 110.0})), hold=20)["net"] == pytest.approx(1.1 * ROUND_TRIP)  # sold at the open of t0+21


def test_a_purchase_is_never_sold_at_its_own_open() -> None:
    late = frame(one_price=range(FIRST, FIRST + 4))
    row = run(late, hold=trades.ENTRY_WAIT)
    assert (row["entry"], row["exit"]) == (T0 + 5, T0 + 6)
    with pytest.raises(ValueError, match="hold"):
        run(late, hold=trades.ENTRY_WAIT - 1)


def test_a_list_without_a_day_is_told_as_no_event() -> None:
    nothing, one = (trades.trade_stock("1101", frame(), FUND, days) for days in ([], [T0]))
    assert list(nothing.columns) == list(one.columns) and nothing.dtypes.equals(one.dtypes)
    told = trades.beside_fund(nothing)
    assert (told["events"], told["stocks"], told["compared"], told["minus_fund_mean"]) == (0, 0, 0, None)
    assert trades.beside_fund(pd.concat([nothing, one]))["events"] == 1


def test_a_locked_day_is_not_bought_or_sold_and_waiting_ends() -> None:
    assert run(frame(one_price=range(FIRST, FIRST + 4)))["entry"] == T0 + 5
    never = run(frame(one_price=range(FIRST, FIRST + 5)))
    assert never["status"] == "no_buy" and never["entry"] == -1 and math.isnan(never["net"]) and math.isnan(never["fund"])
    assert run(frame(one_price=range(SALE, SALE + 19)))["exit"] == SALE + 19
    assert run(frame(gone=range(SALE, SALE + 20)))["status"] == "unsettled"


def test_an_unexplained_level_change_before_the_sale_is_never_a_return() -> None:
    assert run(frame(path({T0 + 100: 250.0})))["status"] == "jump"
    behind_a_gap = frame(path({T0 + 100: 250.0}), gone=range(T0 + 95, T0 + 100))
    assert run(behind_a_gap)["status"] == "jump"
    assert run(frame(path({T0 + 3: 250.0}), one_price=(FIRST, T0 + 2)))["status"] == "jump"
    assert run(frame(path({SALE + 1: 250.0})))["status"] == "complete"  # after the sale it no longer matters
    marked = frame()
    marked.iloc[T0 + 50, marked.columns.get_loc("quality_reason")] = "unexplained_adjusted_jump"
    assert run(marked)["status"] == "jump"


def test_0050_is_compared_only_when_both_its_opens_are_known_and_must_have_its_split() -> None:
    row = run(frame(), trades.fund_prices(frame(50.0, gone=(SALE,))))
    assert row["status"] == "complete" and row["net"] == pytest.approx(ROUND_TRIP) and math.isnan(row["fund"])
    flagged = frame(50.0, gone=range(200, 205))
    flagged.iloc[210, flagged.columns.get_loc("quality_reason")] = "unexplained_adjusted_jump"
    assert np.array_equal(trades.fund_prices(flagged).open, earlier.fund_opens(flagged)[0], equal_nan=True)  # a flag without a change stops nothing
    with pytest.raises(ValueError, match="split"):
        trades.fund_prices(frame(path({300: 25.0})))
    with pytest.raises(ValueError, match="valid close"):
        run(frame(gone=(T0,)))


def test_every_row_equals_the_core_stop_study() -> None:
    """Random paths with locked days, gaps, missing sales and level changes; two stops the kit does not have are left out."""
    seen: dict[str, int] = {}
    for seed in range(240):
        rng = np.random.default_rng(seed)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.03, N)))
        lost = rng.random(N) < (0.01 if seed % 3 else 0.0)
        if seed % 5 == 0:
            lost[SALE - 5 :] |= rng.random(N - SALE + 5) < 0.95
        if seed % 7 == 0:
            close[T0 + seed % 250 :] *= 2
        locked = rng.random(N) < 0.15
        if seed % 11 == 0:
            locked[FIRST : FIRST + 5] = True
        lost[T0] = False
        reference = frame(close, close * np.exp(rng.normal(0, 0.01, N)), one_price=np.flatnonzero(locked), gone=np.flatnonzero(lost))
        benchmark = frame(50 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, N))), gone=np.flatnonzero(rng.random(N) < 0.05))
        old = earlier.evaluate(earlier.stock_prices("1101", reference, earlier.fund_opens(benchmark)), T0)
        new = trades.trade_stock("1101", reference, trades.fund_prices(benchmark), [T0]).iloc[0]
        status = "complete" if old["status"] == "undecided" else old["status"]
        assert (new["status"], new["entry"], new["exit"]) == (status, old["entry"], old["exit"]), seed
        assert np.array_equal([new["net"], new["fund"]], [old["hold"], old["fund"]], equal_nan=True), seed
        seen[status] = seen.get(status, 0) + 1
    assert set(seen) == set(trades.STATUSES) and min(seen.values()) >= 5, seen


def test_the_first_answer_by_hand() -> None:
    table = pd.DataFrame(
        {"code": ["1", "1", "2", "3", "3"], "status": ["complete", "complete", "complete", "no_buy", "complete"],
         "net": [1.10, 0.80, 1.30, math.nan, 1.5], "fund": [1.05, 1.00, 1.10, math.nan, math.nan]}
    )  # fmt: skip
    told = trades.beside_fund(table)
    assert told["rows"] == {"complete": 4, "no_buy": 1, "jump": 0, "unsettled": 0} and (told["events"], told["stocks"], told["compared"]) == (5, 3, 3)
    assert told["net_mean"] == pytest.approx(20 / 3) and told["fund_mean"] == pytest.approx(5.0)
    assert told["minus_fund_mean"] == pytest.approx(5 / 3) and told["minus_fund_median"] == pytest.approx(5.0)
    assert told["beat_fund_share"] == pytest.approx(200 / 3)
    nothing = trades.beside_fund(table.iloc[3:4])
    assert nothing["compared"] == 0 and nothing["minus_fund_mean"] is None


@pytest.fixture
def published(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, pd.DataFrame]:
    """An invented finished run of the study: its trades folder, and its table."""
    stocks = {code: frame(100 * np.exp(np.cumsum(np.random.default_rng(int(code)).normal(0.001, 0.02, N))), gone=(T0 + 200,)) for code in ("1101", "1102")}
    stocks[market.FUND] = frame(50.0)
    fund = earlier.fund_opens(stocks[market.FUND])
    bought = {code: earlier.stock_prices(code, stocks[code], fund) for code in ("1101", "1102")}
    saved = pd.DataFrame([{"code": code, "t0": t0, "rules": "main", **earlier.evaluate(p, t0)} for code, p in bought.items() for t0 in (T0, T0 + 30)])
    complete = saved.loc[saved["status"].eq("complete")]
    assert len(complete) >= 1
    told = {"n": len(complete), "mean": 100 * (complete["hold"].mean() - 1), "mean_minus_fund": 100 * (complete["hold"] - complete["fund"]).mean()}
    about = steps.about(STUDY, run_id="invented", generation="invented")
    results = tmp_path / "results"
    results.mkdir()
    (results / "summary.json").write_text(json.dumps({**about, "groups": {"hold": {"same_events_as_fund": told}}}), encoding="utf-8")
    (results / "known.json").write_text(json.dumps({**about, "events": 4, "stocks": 2}), encoding="utf-8")
    monkeypatch.setattr(check, "RESULTS", results)
    monkeypatch.setattr(check, "assert_producer_idle", lambda: None)
    monkeypatch.setattr(market, "calendar", lambda: DAYS)
    monkeypatch.setattr(market, "read_stock", lambda code, generation, days: (stocks[code], {}))
    return tmp_path, saved


def folder(root: Path, table: pd.DataFrame, **changed: str) -> Path:
    out = root / f"trades-{len(list(root.iterdir()))}"
    steps.start_step(out, steps.LABELS, {**steps.about(STUDY, run_id="invented", generation="invented"), **changed}, commit="0" * 40)
    steps.finish_step(out, {"trades": (table, ("rules", "code", "t0"))})
    return out


def test_the_check_on_saved_trades_passes_when_equal_and_names_what_differs(published: tuple[Path, pd.DataFrame]) -> None:
    root, saved = published
    assert check.compare(folder(root, saved), 1)["equal"]
    found = check.compare(folder(root, saved.assign(exit=saved["exit"] + (saved.index == 1))), 1)
    assert not found["equal"] and found["rows_that_differ"] == {"keys": 0, "status": 0, "entry": 0, "exit": 1, "net": 0, "fund": 0}


def test_the_check_takes_only_the_whole_published_run(published: tuple[Path, pd.DataFrame]) -> None:
    root, saved = published
    with pytest.raises(SystemExit, match="published events"):
        check.compare(folder(root, saved.iloc[:3]), 1)
    with pytest.raises(SystemExit, match="generation"):
        check.compare(folder(root, saved, generation="newer"), 1)
    with pytest.raises(SystemExit, match="run_id"):
        check.compare(folder(root, saved, run_id="another"), 1)
