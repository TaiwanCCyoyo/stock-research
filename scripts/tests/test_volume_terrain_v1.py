"""Synthetic tests for `volume-terrain.v1`; no market data is read."""

from __future__ import annotations

from datetime import datetime, timezone
from functools import cache
from typing import NamedTuple, cast

import numpy as np
import pandas as pd
import pytest

from research_core import volume_by_price_v1 as vbp
from research_core import volume_terrain_v1 as vt
from research_core.price_basis import prepare_prices

# The window: rows 0..119 span 10..20 (20 bands of 0.5). Heavy trading at 17-17.5 sits above a
# close of 15 and heavy trading at 12-12.5 below it. Every later row trades 1 lot, so both bands
# stay selected for the 40 rows the tests use.
UP_NEAR, UP_FAR, DOWN_NEAR, DOWN_FAR = 17.0, 17.5, 12.5, 12.0
START = vbp.WINDOW  # first row with a band
MISSING = (np.nan, np.nan, np.nan, np.nan, 1.0)
NEVER = cast(pd.Timestamp, pd.Timestamp("2030-01-01"))


def _window() -> list[tuple[float, float, float, float, float]]:
    rows = [(15.0, 20.0, 10.0, 15.0, 1.0)] * 40
    rows += [(17.2, 17.5, 17.0, 17.2, 9000.0)] * 40
    rows += [(12.2, 12.5, 12.0, 12.2, 3000.0)] * 20
    rows += [(15.0, 20.0, 10.0, 15.0, 1.0)] * 20
    return rows


def _bar(close: float, high: float | None = None, low: float | None = None, opening: float | None = None) -> tuple[float, float, float, float, float]:
    high = close + 0.1 if high is None else high
    low = close - 0.1 if low is None else low
    return (close if opening is None else opening, high, low, close, 1.0)


def _rows(path: list[tuple[float, float, float, float, float]], atr: float = 1.0) -> vt.Rows:
    table = np.array(_window() + path)
    index = pd.bdate_range("2014-01-01", periods=len(table))
    frame = pd.DataFrame(table, columns=pd.Index(["Open", "High", "Low", "Close", "VolumeLots"]), index=index).assign(Quality=True)
    return vt.Rows.from_prepared(frame, pd.Series(1.0, index=index), np.full(len(index), atr))


def _find(rows: vt.Rows, masks: dict[str, np.ndarray] | None = None) -> vt.Scan:
    """Phase one on synthetic rows."""
    m = vt.synthetic_masks(rows) if masks is None else masks
    return vt.scan(rows, eligible=m["eligible"], known=m["known"], unproven=m["unproven"])


def _scan(path: list[tuple[float, float, float, float, float]], **masks: np.ndarray) -> vt.Scan:
    """Phase one and phase two on synthetic rows: events found, then labelled."""
    rows = _rows(path)
    found = _find(rows, {**vt.synthetic_masks(rows), **masks})
    return vt.Scan(vt.label_outcomes(rows, found.events), found.tally)


def _up(result: vt.Scan, question: str) -> pd.DataFrame:
    """Events of the heavy band above; a later band selected after a cross is left out."""
    events = result.events
    chosen = events["direction"].eq(vt.UP) & events["question"].eq(question) & np.isclose(events["band_low"], UP_NEAR) & np.isclose(events["band_high"], UP_FAR)
    return events.loc[chosen].reset_index(drop=True)


def _flat(days: int, close: float = 15.0) -> list[tuple[float, float, float, float, float]]:
    return [_bar(close)] * days


def test_the_window_selects_the_two_heavy_bands() -> None:
    rows = _rows(_flat(1))
    below, above = vbp.bands_at(rows.bars, START)
    assert below is not None and above is not None
    assert (below.low, below.high, above.low, above.high) == pytest.approx((DOWN_FAR, DOWN_NEAR, UP_NEAR, UP_FAR))


def test_approach_freezes_then_first_touch_is_rejected_and_the_cross_continues() -> None:
    path = _flat(1)  # row 120
    path += [_bar(16.6, 16.8, 16.4)]  # 121 approach: 0.4 ATR before the near edge
    path += [_bar(16.9, 17.3, 16.7)]  # 122 first touch, closes back: rejected
    path += [_bar(16.8, 16.9, 16.7)]  # 123
    path += [_bar(17.1, 17.2, 16.9)]  # 124 second touch, closes inside
    path += [_bar(17.8, 17.9, 17.1, opening=17.2)]  # 125 first close past the far edge
    path += [_bar(18.9)] + _flat(5, 18.9)  # 126 continuation: 1.1 ATR beyond the crossing close
    result = _scan(path)
    touch, cross = _up(result, vt.TOUCH), _up(result, vt.CROSS)
    assert len(touch) == 1 and len(cross) == 1
    t = touch.iloc[0]
    assert (t["day"], t["freeze_day"], t["selected_day"], bool(t["approached"])) == (122, 121, 120, True)
    assert (t["detail"], t["outcome"], bool(t["false_break"])) == ("rejected", 1.0, False)
    assert t["distance"] == pytest.approx(0.4) and t["velocity"] == pytest.approx(1.6)  # 16.6 against row 118's 15
    assert t["width"] == pytest.approx(0.5) and t["depth"] == 0 and t["dwell"] == 0
    c = cross.iloc[0]
    assert (c["day"], c["touches"], bool(c["gap_open"]), c["detail"], c["outcome"]) == (125, 2.0, False, "continuation", 1.0)
    assert c["overshoot"] == pytest.approx(0.3) and c["dwell"] == 1 and c["depth"] == pytest.approx(0.2)
    assert c["complete_day"] == 130
    band = vbp.Band(UP_NEAR, UP_FAR, c["band_volume"], c["band_share"])
    days = [(17.3, 16.7), (16.9, 16.7), (17.2, 16.9), (17.9, 17.1)]
    tested = sum(vt._in_band_volume(high, low, 1.0, band) for high, low in days)
    assert c["test_ratio"] == pytest.approx(tested / c["band_volume"])


def test_a_touch_without_an_approach_freezes_the_previous_day() -> None:
    result = _scan(_flat(2) + [_bar(16.5, 17.2, 16.4)] + _flat(3))
    t = _up(result, vt.TOUCH).iloc[0]
    assert (t["day"], t["freeze_day"], t["selected_day"], bool(t["approached"]), t["detail"]) == (122, 121, 121, False, "rejected")


def test_a_wick_past_the_far_edge_that_closes_back_is_a_false_break() -> None:
    result = _scan(_flat(1) + [_bar(16.6)] + [_bar(16.9, 17.7, 16.8)] + _flat(2, 16.5))
    t = _up(result, vt.TOUCH).iloc[0]
    assert (t["detail"], bool(t["false_break"])) == ("rejected", True)


def test_a_touch_that_closes_past_the_band_is_also_the_first_cross() -> None:
    result = _scan(_flat(1) + [_bar(16.6)] + [_bar(17.7, 17.8, 16.6)] + [_bar(17.3)] + _flat(5, 17.3))
    t, c = _up(result, vt.TOUCH).iloc[0], _up(result, vt.CROSS).iloc[0]
    assert (t["detail"], t["outcome"]) == ("crossed", 0.0)
    assert (c["day"], c["touches"], c["detail"], c["outcome"]) == (122, 0.0, "retreat", 0.0)


def test_a_gap_over_the_band_is_no_touch_and_its_cross_is_listed_apart() -> None:
    result = _scan(_flat(2) + [_bar(17.9, 18.0, 17.6, opening=17.8)] + _flat(6, 17.9))
    assert _up(result, vt.TOUCH).empty
    c = _up(result, vt.CROSS).iloc[0]
    assert (bool(c["gap_open"]), bool(c["approached"]), c["detail"], c["outcome"]) == (True, False, "undecided", 0.0)
    assert vt.comparison_events(result.events, vt.CROSS, vt.UP).empty


def test_a_band_with_no_cross_in_20_sessions_expires_and_is_selected_again() -> None:
    path = _flat(1) + [_bar(16.6)] + _flat(20, 16.0) + [_bar(16.6)] + [_bar(16.9, 17.2, 16.8)] + _flat(2, 16.5)
    result = _scan(path)
    assert result.tally["up:expired"] == 1 and result.tally["up:frozen_approach"] == 2
    t = _up(result, vt.TOUCH).iloc[0]
    assert (t["freeze_day"], t["selected_day"], t["day"]) == (142, 141, 143)


def test_reselection_waits_for_the_five_observed_sessions_after_a_cross() -> None:
    path = _flat(1) + [_bar(16.6)] + [_bar(17.8, 17.9, 16.7)] + _flat(5, 17.9) + [_bar(17.3)]
    result = _scan(path)
    assert result.tally["up:crossed"] == 1
    assert _up(result, vt.CROSS).iloc[0]["detail"] == "undecided"
    up = result.events.loc[result.events["direction"].eq(vt.UP)]
    later = up.loc[up["day"] > 122]
    assert (later["selected_day"] >= 122 + vt.HORIZON).all()


@pytest.mark.parametrize(("after", "detail"), [([17.3], "retreat"), ([17.5], "retreat"), ([18.8], "continuation"), ([18.7] * 5, "undecided")])
def test_question_two_takes_whichever_comes_first(after: list[float], detail: str) -> None:
    path = _flat(1) + [_bar(16.6)] + [_bar(17.8, 17.9, 16.7)] + [_bar(price) for price in after] + _flat(6, 18.0)
    assert _up(_scan(path), vt.CROSS).iloc[0]["detail"] == detail


def test_an_outcome_past_the_last_row_or_over_a_missing_row_is_unknown() -> None:
    short = _scan(_flat(1) + [_bar(16.6)] + [_bar(17.8, 17.9, 16.7)] + _flat(4, 18.9))
    assert _up(short, vt.CROSS).iloc[0]["unknown_reason"] == "horizon_beyond_end"
    gap = _flat(1) + [_bar(16.6)] + [_bar(17.8, 17.9, 16.7)] + [_bar(18.9), MISSING] + _flat(5, 18.9)
    c = _up(_scan(gap), vt.CROSS).iloc[0]
    assert (c["unknown_reason"], c["detail"]) == ("outcome_row_invalid", "unknown") and np.isnan(c["outcome"])


def test_an_invalid_row_ends_the_tracking() -> None:
    path = _flat(1) + [_bar(16.6), MISSING] + [_bar(16.6)] + _flat(3, 16.5)
    result = _scan(path)
    assert result.tally["up:ended_on_invalid_row"] == 1 and _up(result, vt.TOUCH).empty


def test_the_freeze_day_sets_eligibility_without_moving_the_clock() -> None:
    path = _flat(1) + [_bar(16.6)] + [_bar(16.9, 17.3, 16.7)] + _flat(2, 16.5)
    eligible = np.ones(vbp.WINDOW + len(path), dtype=bool)
    eligible[121] = False
    t = _up(_scan(path, eligible=eligible), vt.TOUCH).iloc[0]
    assert (t["day"], bool(t["eligible"])) == (122, False)


def test_an_unknown_decision_or_an_unproven_action_makes_the_event_unknown() -> None:
    path = _flat(1) + [_bar(16.6)] + [_bar(16.9, 17.3, 16.7)] + _flat(2, 16.5)
    n = vbp.WINDOW + len(path)
    known = np.ones(n, dtype=bool)
    known[120] = False  # the band was selected at 120's close
    assert _up(_scan(path, known=known), vt.TOUCH).iloc[0]["unknown_reason"] == "decision_not_known"
    unproven = np.zeros(n, dtype=bool)
    unproven[122] = True
    t = _up(_scan(path, unproven=unproven), vt.TOUCH).iloc[0]
    assert t["unknown_reason"] == "unproven_action_after_freeze" and np.isnan(t["outcome"])


def test_looking_down_mirrors_looking_up() -> None:
    path = _flat(1) + [_bar(12.9, 13.0, 12.8)] + [_bar(12.7, 12.8, 12.3)] + [_bar(11.8, 12.6, 11.7)] + [_bar(10.7)] + _flat(5, 10.7)
    events = _scan(path).events
    down = events.loc[events["direction"].eq(vt.DOWN)].set_index("question")
    assert (down.loc[vt.TOUCH, "detail"], down.loc[vt.TOUCH, "distance"]) == ("rejected", pytest.approx(0.4))
    assert (down.loc[vt.CROSS, "detail"], down.loc[vt.CROSS, "touches"], down.loc[vt.CROSS, "overshoot"]) == ("continuation", 1.0, pytest.approx(0.2))


def test_inputs_never_read_the_touch_day_or_later() -> None:
    base = _flat(1) + [_bar(16.6)] + [_bar(16.9, 17.3, 16.7)] + _flat(3, 16.5)
    changed = base[:2] + [_bar(17.0, 17.4, 16.7, opening=16.7)] + base[3:]  # touch day differs, closes in band
    one, two = (_up(_scan(path), vt.TOUCH).iloc[0] for path in (base, changed))
    inputs = [*vt.FEATURES[vt.TOUCH][0], *vt.FEATURES[vt.TOUCH][1], *vt.SECONDARY]
    pd.testing.assert_series_equal(one[inputs], two[inputs])
    assert (one["detail"], two["detail"]) == ("rejected", "pressed")


def test_counts_take_only_unlabelled_events() -> None:
    rows = _rows(_flat(1) + [_bar(16.6)] + [_bar(16.9, 17.3, 16.7)] + _flat(3, 16.5))
    found = _find(rows).events.assign(code="1234")
    assert not set(vt.OUTCOME_COLUMNS) & set(found)
    assert vt.event_counts(found).loc[(vt.TOUCH, vt.UP), "events"] == 1
    with pytest.raises(ValueError, match="unlabelled"):
        vt.event_counts(vt.label_outcomes(rows, found))


def test_phase_one_runs_no_outcome_classifier(monkeypatch: pytest.MonkeyPatch) -> None:
    path = _flat(1) + [_bar(16.6)] + [_bar(16.9, 17.3, 16.7)] + [_bar(17.8, 17.9, 16.8)] + _flat(6, 18.9)
    rows = _rows(path)

    def refuse(*_: object) -> None:
        raise AssertionError("a classifier ran in phase one")

    monkeypatch.setattr(vt, "_classify_touch", refuse)
    monkeypatch.setattr(vt, "_classify_cross", refuse)
    found = _find(rows).events
    assert {vt.TOUCH, vt.CROSS} <= set(found["question"])


def test_closes_after_a_cross_change_only_the_phase_two_answer() -> None:
    head = _flat(1) + [_bar(16.6)] + [_bar(17.8, 17.9, 16.7)]
    one, two = _rows(head + [_bar(18.9)] + _flat(6, 18.9)), _rows(head + [_bar(17.3)] + _flat(6, 17.3))
    found = [_find(rows).events for rows in (one, two)]
    first = [events.loc[events["direction"].eq(vt.UP) & (events["day"] <= 122)] for events in found]
    pd.testing.assert_frame_equal(first[0], first[1])  # the crossing and every event before it
    labelled = [vt.label_outcomes(rows, events.loc[events["question"].eq(vt.CROSS)]) for rows, events in zip((one, two), first)]
    assert [frame["detail"].tolist() for frame in labelled] == [["continuation"], ["retreat"]]


def test_a_failed_day_between_freeze_and_cross_makes_the_cross_unknown() -> None:
    # Freeze 121, first touch 123, crossing 126. Days 122 and 124 are neither the selection, the
    # freeze, the event day nor the day before it, but they feed the cumulative inputs.
    path = _flat(1) + [_bar(16.6), _bar(16.4), _bar(16.8, 17.2, 16.5), _bar(16.5), _bar(16.6), _bar(17.8, 17.9, 16.7)] + _flat(6, 18.9)
    rows = _rows(path)

    def up(failed: int) -> pd.DataFrame:
        masks = vt.synthetic_masks(rows)
        masks["known"][failed] = False
        found = vt.Scan(_find(rows, masks).events)
        return pd.concat([_up(found, vt.TOUCH), _up(found, vt.CROSS)]).set_index("question")

    before_touch, after_touch = up(122), up(124)
    assert (before_touch.loc[vt.TOUCH, "day"], before_touch.loc[vt.CROSS, "day"]) == (123, 126)
    assert before_touch["unknown_reason"].tolist() == ["decision_not_known"] * 2
    assert pd.isna(after_touch.loc[vt.TOUCH, "unknown_reason"]) and after_touch.loc[vt.CROSS, "unknown_reason"] == "decision_not_known"
    assert pd.isna(up(130).loc[vt.CROSS, "unknown_reason"])  # an observed day after the cross is not an input


def test_every_evidence_mask_is_required_on_the_rows_calendar() -> None:
    rows = _rows(_flat(3))
    masks = vt.synthetic_masks(rows)
    for name in ("known", "unproven"):
        with pytest.raises(TypeError):
            vt.scan(rows, **{key: value for key, value in masks.items() if key != name})  # type: ignore[arg-type]
    shifted = pd.Series(masks["known"], index=rows.dates + pd.Timedelta(days=1))
    with pytest.raises(ValueError, match="calendar"):
        vt.scan(rows, eligible=masks["eligible"], known=shifted, unproven=masks["unproven"])
    with pytest.raises(ValueError, match="one value per row"):
        vt.scan(rows, eligible=masks["eligible"], known=masks["known"][:-1], unproven=masks["unproven"])


@pytest.mark.parametrize("missing", [np.nan, pd.NA, None])
@pytest.mark.parametrize("name", ["eligible", "known", "unproven"])
def test_a_single_missing_mask_entry_is_refused(name: str, missing: object) -> None:
    # The index is right and only one entry in the middle is missing: it must not pass as False.
    rows = _rows(_flat(1) + [_bar(16.6), _bar(16.4), _bar(16.8, 17.2, 16.5), _bar(17.8, 17.9, 16.7)] + _flat(6, 18.9))
    masks: dict[str, pd.Series] = {key: pd.Series(value, index=rows.dates, dtype=object) for key, value in vt.synthetic_masks(rows).items()}
    masks[name].iloc[122] = missing
    with pytest.raises(ValueError, match="missing value"):
        vt.scan(rows, eligible=masks["eligible"], known=masks["known"], unproven=masks["unproven"])


def test_a_mask_of_numbers_is_refused() -> None:
    rows = _rows(_flat(3))
    masks = vt.synthetic_masks(rows)
    with pytest.raises(ValueError, match="only True or False"):
        vt.scan(rows, eligible=masks["eligible"], known=masks["known"].astype(float), unproven=masks["unproven"])


def test_v1b_unknowns_over_ten_percent_stop_the_study() -> None:
    events = pd.DataFrame({
        "code": ["a"] * 20,
        "question": [vt.TOUCH] * 20,
        "direction": [vt.UP] * 20,
        "eligible": [True] * 19 + [False],
        "approached": True,
        "gap_open": False,
        "unknown_reason": ["decision_not_known"] * 2 + ["horizon_beyond_end"] + [None] * 16 + ["decision_not_known"],
    })
    counts = vt.event_counts(events).iloc[0]
    assert (counts["main"], counts["v1b_unknown"], counts["unknown"], bool(counts["stop"])) == (19, 2, 4, True)
    assert not vt.event_counts(events.assign(unknown_reason=[None] * 18 + ["decision_not_known"] * 2)).iloc[0]["stop"]
    assert vt.unknown_reasons(events)["events"].sum() == 4


def test_an_unusable_open_invalidates_the_row() -> None:
    rows = _rows(_flat(1) + [(np.nan, 15.1, 14.9, 15.0, 1.0)])
    assert rows.valid[START] and not rows.valid[START + 1]


# --- scoring -------------------------------------------------------------------------------------


def _synthetic(n: int, seed: int, signal: float = 2.0, years: range = range(2010, 2018)) -> tuple[pd.DataFrame, pd.DatetimeIndex]:
    """Events whose outcome depends on `width` only; the baseline inputs are noise."""
    calendar = pd.bdate_range(f"{years.start}-01-01", f"{years.stop - 1}-12-31")
    rng = np.random.default_rng(seed)
    day = np.sort(rng.integers(0, len(calendar) - vt.HORIZON, n))
    width = rng.normal(size=n)
    outcome = (rng.random(n) < 1 / (1 + np.exp(-signal * width))).astype(float)
    frame = pd.DataFrame({
        "code": rng.integers(0, 80, n).astype(str),
        "date": calendar[day],
        "complete_date": calendar[day + vt.HORIZON],
        "outcome": outcome,
        "distance": rng.normal(size=n),
        "velocity": rng.normal(size=n),
        "width": width,
        "share": rng.normal(size=n),
    })
    return frame, calendar


def test_the_unpenalised_intercept_matches_the_mean_outcome() -> None:
    rng = np.random.default_rng(1)
    x = rng.normal(size=(500, 3))
    y = (rng.random(500) < 1 / (1 + np.exp(-(0.5 + x @ [1.0, -2.0, 0.0])))).astype(float)
    model = vt.fit_logistic(x, y)
    p = model.predict(x)
    assert p.sum() == pytest.approx(y.sum(), rel=1e-8)
    z = (x - model.mean) / model.scale
    assert z.T @ (y - p) == pytest.approx(vt.RIDGE * model.coef[1:], abs=1e-8)  # penalised score equation
    assert model.coef[2] < 0 < model.coef[1]


def test_a_constant_input_keeps_scale_one() -> None:
    x = np.column_stack([np.arange(10.0), np.ones(10)])
    model = vt.fit_logistic(x, np.r_[np.zeros(5), np.ones(5)])
    assert model.scale[1] == 1.0 and model.coef[2] == pytest.approx(0.0, abs=1e-12)


def test_training_stops_gap_sessions_before_the_scored_year() -> None:
    events, calendar = _synthetic(4000, 2)
    first = int(np.searchsorted(calendar.to_numpy(), np.datetime64("2015-01-01", "ns")))
    edge = events.iloc[:2].assign(complete_date=[calendar[first - vt.GAP], calendar[first - vt.GAP + 1]], date=calendar[first - 10])
    events = pd.concat([events, edge], ignore_index=True)
    _, table = vt.rolling_brier(events, calendar, ("distance", "velocity"), ("width", "share"), years=[2015])
    complete = pd.DatetimeIndex(events["complete_date"])
    assert table.loc[0, "train"] == int((complete <= calendar[first - vt.GAP]).sum())


def test_a_year_with_too_little_training_is_not_scored() -> None:
    events, calendar = _synthetic(300, 3, years=range(2012, 2016))
    scored, table = vt.rolling_brier(events, calendar, ("distance", "velocity"), ("width", "share"))
    assert not table.set_index("year").loc[2014, "scored"]
    assert set(scored["year"]) == set(table.loc[table["scored"], "year"])


def test_terrain_that_carries_the_signal_is_judged_improved() -> None:
    events, calendar = _synthetic(6000, 4, years=range(2010, 2022))
    scored, _ = vt.rolling_brier(events, calendar, ("distance", "velocity"), ("width", "share"))
    result = vt.judge(scored, rounds=200)
    assert result.verdict == "improved" and result.interval[1] < 0 < result.relative
    contributions = vt.drop_one(events, calendar, vt.TOUCH)
    assert contributions.idxmax() == "width"


def test_noise_terrain_is_judged_no_difference_and_few_events_undeterminable() -> None:
    events, calendar = _synthetic(6000, 5, signal=0.0, years=range(2010, 2022))
    scored, _ = vt.rolling_brier(events, calendar, ("distance", "velocity"), ("width", "share"))
    assert vt.judge(scored, rounds=200).verdict == "no_difference"
    assert vt.judge(scored.iloc[:200], rounds=50).verdict == "undeterminable"


def test_the_bootstrap_weighs_events_by_stock_and_year_draws() -> None:
    scored = pd.DataFrame({"code": ["a", "b"], "year": [2014, 2015], "outcome": [1.0, 0.0], "p_base": [0.5, 0.5], "p_extended": [1.0, 0.5]})
    low, high, empty = vt.two_way_bootstrap(scored, rounds=400, seed=7)
    assert (low, high) == pytest.approx((-0.25, 0.0)) and empty > 0
    assert vt.two_way_bootstrap(scored, rounds=400, seed=7) == (low, high, empty)


@pytest.mark.parametrize(
    ("verdicts", "shape"),
    [
        (["improved", "worse", "no_difference", "undeterminable"], "supported"),
        (["no_difference", "worse", "no_difference", "no_difference"], "not_supported"),
        (["no_difference", "undeterminable", "no_difference", "no_difference"], "undetermined"),
    ],
)
def test_the_overall_shape(verdicts: list[str], shape: str) -> None:
    assert vt.overall(verdicts) == shape


# --- decision-time checks (V1b) ------------------------------------------------------------------


def _quotes(n: int, seed: int = 11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    high, low = close * (1 + rng.uniform(0, 0.02, n)), close * (1 - rng.uniform(0, 0.02, n))
    index = pd.bdate_range("2020-01-01", periods=n)
    return pd.DataFrame({
        "Code": "1234",
        "Date": index,
        "Open": close,
        "High": high,
        "Low": low,
        "Close": close,
        "Volume": rng.integers(1, 5000, n).astype(float),
    })


def _as_of(quotes: pd.DataFrame, actions: pd.DataFrame, cutoff: pd.Timestamp) -> vt.Rows:
    index = pd.DatetimeIndex(quotes["Date"])
    index = index[index <= cutoff]
    prices = prepare_prices(quotes, actions, index, basis="reference_factor_adjusted", cutoff=cutoff)
    shares = prepare_prices(quotes, actions, index, basis="permanent_adjusted", cutoff=cutoff)
    return vt.Rows.from_prepared(prices, cast(pd.Series, shares["restatement_factor"]))


def _dates(quotes: pd.DataFrame) -> list[pd.Timestamp]:
    return list(pd.DatetimeIndex(quotes["Date"]))


def _cash(ex_date: pd.Timestamp, factor: float = 0.95) -> pd.DataFrame:
    return pd.DataFrame({"code": ["1234"], "ex_date": [ex_date], "event_type": ["CASH_DIVIDEND"], "price_factor": [factor]})


def test_a_dividend_announced_after_the_decision_only_rescales_earlier_rows() -> None:
    # Counterexample 3: an ex-date after the decision rescales the earlier rows as a whole; the band,
    # its share and every distance in ATR stay the same, and the rows pass the scale check.
    quotes = _quotes(180)
    dates = _dates(quotes)
    decision = 150
    actions = _cash(dates[165])
    later, then = _as_of(quotes, actions, dates[-1]), _as_of(quotes, actions, dates[decision])
    assert vt.equivalence_reasons(later, then, decision) == ()
    scale = later.bars.close[decision] / then.bars.close[decision]
    assert scale == pytest.approx(0.95)
    for a, b in zip(vbp.bands_at(later.bars, decision), vbp.bands_at(then.bars, decision)):
        assert a is not None and b is not None
        assert (a.low, a.high) == pytest.approx((b.low * scale, b.high * scale)) and a.share == pytest.approx(b.share)
        assert (later.bars.close[decision] - a.low) / later.atr[decision] == pytest.approx((then.bars.close[decision] - b.low) / then.atr[decision])


def test_a_factor_filled_after_the_decision_is_not_known_even_when_the_rows_match() -> None:
    # Counterexample 1: the ex-date is before the decision, but the factor that makes the rows match
    # was only filled in later. The same-generation as-of check passes; the action is still unknown.
    quotes = _quotes(180)
    dates = _dates(quotes)
    decision, ex = 150, 140
    actions = _cash(dates[ex])
    later, then = _as_of(quotes, actions, dates[-1]), _as_of(quotes, actions, dates[decision])
    assert vt.equivalence_reasons(later, then, decision) == ()
    late = vt.ActionEvidence(dates[ex], 0.95, (vt.AnnouncementVersion(dates[decision + 3], 0.95),))
    assert vt.unknown_actions([late], dates[decision - 120], dates[decision]) == [late]
    on_time = vt.ActionEvidence(dates[ex], 0.95, (vt.AnnouncementVersion(dates[ex - 5], 0.95),))
    assert vt.unknown_actions([on_time], dates[decision - 120], dates[decision]) == []


def test_only_the_version_standing_at_the_decision_counts() -> None:
    dates = list(pd.bdate_range("2020-01-01", periods=30))
    corrected = vt.ActionEvidence(dates[10], 0.95, (vt.AnnouncementVersion(dates[5], 0.94, dates[20]), vt.AnnouncementVersion(dates[20], 0.95)))
    assert not vt.action_known(corrected, dates[12]) and vt.action_known(corrected, dates[25])
    assert not vt.action_known(vt.ActionEvidence(dates[10], 0.95), dates[25])  # no version found
    assert not vt.action_known(vt.ActionEvidence(dates[10], 0.0, (vt.AnnouncementVersion(dates[5], 0.95),)), dates[25])
    assert not vt.action_known(vt.ActionEvidence(dates[10], 0.95, (vt.AnnouncementVersion(dates[5], np.nan),)), dates[25])
    assert vt.unproven_mask(pd.DatetimeIndex(dates), [corrected]).tolist() == [day == 10 for day in range(30)]


def test_a_snapshot_time_is_read_on_the_taipei_clock_whatever_the_host() -> None:
    # 2026-07-02 06:00 UTC is 14:00 in Taipei: after that day's close, so the version counts from the
    # next session. A host on UTC that read the time as local would put it before the close.
    epoch = datetime(2026, 7, 2, 6, 0, tzinfo=timezone.utc).timestamp()
    assert vt.capture_time(epoch) == datetime(2026, 7, 2, 14, 0)
    assert vt.capture_time(epoch - 31 * 60) == datetime(2026, 7, 2, 13, 29)
    sessions = pd.DatetimeIndex(["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06"])
    assert vt.public_session(vt.capture_time(epoch), sessions) == pd.Timestamp("2026-07-03")
    assert vt.public_session(datetime(2026, 7, 2, 6, 0, tzinfo=timezone.utc), sessions) == pd.Timestamp("2026-07-03")


@pytest.mark.parametrize(
    ("captured", "public"),
    [
        (datetime(2026, 7, 2, 9, 0), "2026-07-02"),  # before the close: that session
        (datetime(2026, 7, 2, 13, 29, 59), "2026-07-02"),
        (datetime(2026, 7, 2, 13, 30), "2026-07-06"),  # at the close counts as after; 07-03 is a holiday
        (datetime(2026, 7, 2, 18, 10), "2026-07-06"),
        (datetime(2026, 7, 3, 10, 0), "2026-07-06"),  # on the holiday, even before 13:30
        (datetime(2026, 7, 4, 10, 0), "2026-07-06"),  # on a Saturday
        (datetime(2026, 7, 6, 13, 30), None),  # past the calendar
    ],
)
def test_a_version_counts_from_the_first_session_closing_after_its_capture(captured: datetime, public: str | None) -> None:
    sessions = pd.DatetimeIndex(["2026-07-01", "2026-07-02", "2026-07-06"])  # 07-03 (Friday) is not a session
    assert vt.public_session(captured, sessions) == (None if public is None else pd.Timestamp(public))


def test_same_last_15_bars_with_a_different_break_give_a_different_atr() -> None:
    # Counterexample 2: two histories agree on their last 15 bars and break at different rows, so
    # ATR14 (recursive from its last reset) differs and the check reports it.
    quotes = _quotes(180, seed=3)
    early, late = quotes.copy(), quotes.copy()
    early.loc[150, ["Open", "High", "Low", "Close"]] = np.nan
    late.loc[160, ["Open", "High", "Low", "Close"]] = np.nan
    a, b = (_as_of(frame, _cash(NEVER), _dates(quotes)[-1]) for frame in (early, late))
    last = len(quotes) - 1
    tail = slice(last - 14, last + 1)
    assert np.array_equal(a.bars.close[tail], b.bars.close[tail]) and np.array_equal(a.bars.high[tail], b.bars.high[tail])
    assert a.atr[last] != pytest.approx(b.atr[last], rel=1e-9)
    assert vt.decision_span(a, last) == min(last - vbp.WINDOW, 151)
    assert {"quality_differs", "price_scale_differs"} <= set(vt.equivalence_reasons(a, b, last))


def test_a_volume_scale_change_alone_is_reported() -> None:
    quotes = _quotes(150)
    rows = _as_of(quotes, _cash(NEVER), _dates(quotes)[-1])
    other = vt.Rows(
        rows.dates,
        rows.open,
        vbp.StockBars(rows.bars.high, rows.bars.low, rows.bars.close, rows.bars.shares * np.r_[np.ones(100), np.full(50, 2.0)]),
        rows.atr,
        rows.price_valid,
    )
    assert vt.equivalence_reasons(rows, other, 140) == ("volume_scale_differs",)
    assert (
        vt.equivalence_reasons(
            rows,
            vt.Rows(rows.dates, rows.open, vbp.StockBars(rows.bars.high, rows.bars.low, rows.bars.close, rows.bars.shares * 3), rows.atr, rows.price_valid),
            140,
        )
        == ()
    )


def test_each_day_is_checked_against_its_own_segment() -> None:
    quotes = _quotes(180)
    dates = _dates(quotes)
    actions = _cash(dates[165])
    later = _as_of(quotes, actions, dates[-1])
    segments = [(dates[164], _as_of(quotes, actions, dates[164])), (dates[-1], later)]
    reasons = vt.daily_equivalence(later, segments)
    assert all(r == () for r in reasons)
    # A rebuild that used another factor: rows before the ex-date alone still differ by one scale;
    # a span that crosses the ex-date does not.
    wrong = vt.daily_equivalence(later, [(dates[-1], _as_of(quotes, _cash(dates[165], 0.9), dates[-1]))])
    assert wrong[150] == () and wrong[170] == ("price_scale_differs",)


# --- point-in-time equivalence across ex-dates (V1b comparison coordinate) ------------------------
#
# Every stock is read once with adjusted prices as of the last date; decisions are made on those
# rows. These tests build raw quotes from an economic path Q so that adjusting them as of the last
# date gives Q back, then compare each decision with a scan that only knows the data of its own day.

_PIT_SEED, _PIT_ROWS = 14, 240
_LATER_EX = _PIT_ROWS - 3  # a second, later action: the point-in-time rows do not know it yet


class _Kind(NamedTuple):
    event_type: str
    factor: float  # at the ex-date that sits inside the decision
    later_factor: float  # at the later ex-date, unknown to the point-in-time rows

    @property
    def share_count(self) -> bool:
        return self.event_type == "ETF_SPLIT"


_CASH_KIND = _Kind("CASH_DIVIDEND", 0.95, 0.97)
_SHARE_KIND = _Kind("ETF_SPLIT", 0.5, 0.8)
_KINDS = [pytest.param(_CASH_KIND, id="cash_dividend"), pytest.param(_SHARE_KIND, id="share_count")]

_IDENTITY = ("direction", "question", "day", "complete_day", "selected_day", "freeze_day", "approached", "gap_open")
_RATIOS = ("band_share", "distance", "velocity", "width", "share", "overshoot", "touches", "test_ratio", "depth", "dwell", "rel_volume")
_LEVELS = ("band_low", "band_high", "frozen_atr")


class _World(NamedTuple):
    raw: pd.DataFrame
    table: pd.DataFrame
    dates: list[pd.Timestamp]
    final: vt.Rows
    events: pd.DataFrame
    known_at: dict[int, vt.Rows]  # point-in-time rows by cut-off row, filled on demand


def _labelled(rows: vt.Rows) -> pd.DataFrame:
    masks = vt.synthetic_masks(rows)
    return vt.label_outcomes(rows, vt.scan(rows, eligible=masks["eligible"], known=masks["known"], unproven=masks["unproven"]).events)


def _action_table(dates: list[pd.Timestamp], actions: list[tuple[int, str, float]]) -> pd.DataFrame:
    return pd.DataFrame({
        "code": "1234",
        "ex_date": [dates[row] for row, _, _ in actions],
        "event_type": [kind for _, kind, _ in actions],
        "price_factor": [factor for _, _, factor in actions],
    })


def _raw_quotes(path: pd.DataFrame, actions: list[tuple[int, str, float]]) -> pd.DataFrame:
    """Quotes that adjust back to `path`: rows before an ex-date are divided by its factor (and, for a share-count action, their volume is multiplied by it)."""
    price, lots = np.ones(len(path)), np.ones(len(path))
    for row, kind, factor in actions:
        price[:row] *= factor
        if kind == "ETF_SPLIT":
            lots[:row] *= factor
    raw = path.copy()
    for column in ("Open", "High", "Low", "Close"):
        raw[column] = path[column] / price
    raw["Volume"] = path["Volume"] * lots
    return raw


def _same_rows(rows: vt.Rows, other: vt.Rows) -> None:
    for name in ("open", "atr"):
        np.testing.assert_allclose(getattr(rows, name), getattr(other, name), rtol=1e-9, atol=0)
    for name in ("high", "low", "close", "shares"):
        np.testing.assert_allclose(getattr(rows.bars, name), getattr(other.bars, name), rtol=1e-9, atol=0)
    assert np.array_equal(rows.price_valid, other.price_valid)


def _world(path: pd.DataFrame, actions: list[tuple[int, str, float]]) -> _World:
    dates = _dates(path)
    raw, table = _raw_quotes(path, actions), _action_table(dates, actions)
    final = _as_of(raw, table, dates[-1])
    _same_rows(final, _economic_rows())  # the construction itself: raw + actions gives back Q
    return _World(raw, table, dates, final, _labelled(final), {})


def _reason(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _disagreement(event: pd.Series, found: pd.DataFrame) -> str | None:
    """Why `found` (a scan on other rows) does not hold this event, or None when it holds the same event on one price scale and one share scale."""
    same = found[found["direction"].eq(event["direction"]) & found["question"].eq(event["question"]) & found["day"].eq(event["day"])]
    if len(same) != 1:
        return "event_set"
    other = same.iloc[0]
    for column in _IDENTITY:
        if other[column] != event[column]:
            return column
    # The cut-off truncates the rows, so a horizon that ends past them is the one allowed difference.
    if _reason(other["unknown_reason"]) != _reason(event["unknown_reason"]) and _reason(other["unknown_reason"]) != "horizon_beyond_end":
        return "unknown_reason"
    for column in _RATIOS:
        if not np.isclose(float(event[column]), float(other[column]), rtol=1e-9, atol=0, equal_nan=True):
            return column
    scales = [float(event[column]) / float(other[column]) for column in _LEVELS]
    if not (scales[0] > 0 and np.allclose(scales, scales[0], rtol=1e-9, atol=0)):
        return "price_scale"
    share_scale = float(event["band_volume"]) / float(other["band_volume"])
    return None if share_scale > 0 and np.isfinite(share_scale) else "share_scale"


def _scales(event: pd.Series, found: pd.DataFrame) -> tuple[float, float]:
    other = found[found["direction"].eq(event["direction"]) & found["question"].eq(event["question"]) & found["day"].eq(event["day"])].iloc[0]
    return float(event["band_low"]) / float(other["band_low"]), float(event["band_volume"]) / float(other["band_volume"])


def _spanning(world: _World, ex: int) -> pd.DataFrame:
    """Final events whose span, selection to completion, holds the ex-date and ends before the later action."""
    events = world.events
    return cast(pd.DataFrame, events.loc[events["selected_day"].le(ex) & events["complete_day"].ge(ex) & events["complete_day"].lt(_LATER_EX)])


def _pit_rows(world: _World, day: int, table: pd.DataFrame | None = None) -> vt.Rows:
    if table is not None:
        return _as_of(world.raw, table, world.dates[day])
    if day not in world.known_at:
        world.known_at[day] = _as_of(world.raw, world.table, world.dates[day])
    return world.known_at[day]


def _pit(world: _World, day: int) -> pd.DataFrame:
    return _labelled(_pit_rows(world, day))


def _first(events: pd.DataFrame, mask: pd.Series) -> pd.Series:
    chosen = events[mask]
    assert len(chosen), "the seed holds no event of this placement"
    return chosen.iloc[0]


def _known_crosses(events: pd.DataFrame) -> pd.DataFrame:
    return cast(pd.DataFrame, events.loc[events["question"].eq(vt.CROSS) & events["unknown_reason"].isna() & events["complete_day"].lt(_LATER_EX - 1)])


def _build(kind: _Kind, ex: int) -> _World:
    return _world(_quotes(_PIT_ROWS, _PIT_SEED), [(ex, kind.event_type, kind.factor), (_LATER_EX, kind.event_type, kind.later_factor)])


@cache
def _economic_rows() -> vt.Rows:
    path = _quotes(_PIT_ROWS, _PIT_SEED)
    return _as_of(path, _cash(NEVER), _dates(path)[-1])


@cache
def _economic_events() -> pd.DataFrame:
    return _labelled(_economic_rows())


def _assert_point_in_time(world: _World, kind: _Kind, ex: int, pick: pd.Series, spanning: pd.DataFrame | None = None) -> pd.DataFrame:
    """Invariant A for every spanning event (by default `_spanning`); returns them."""
    spanning = _spanning(world, ex) if spanning is None else spanning
    assert ((spanning["direction"] == pick["direction"]) & (spanning["question"] == pick["question"]) & (spanning["day"] == pick["day"])).any()
    for _, event in spanning.iterrows():
        day = int(event["complete_day"])
        found = _pit(world, day)
        assert _disagreement(event, found) is None, (dict(event[list(_IDENTITY)]), _disagreement(event, found))
        price_scale, share_scale = _scales(event, found)
        assert price_scale == pytest.approx(kind.later_factor, rel=1e-9)
        assert share_scale == pytest.approx(1 / kind.later_factor if kind.share_count else 1.0, rel=1e-9)
        assert vt.equivalence_reasons(world.final, _pit_rows(world, day), day) == ()
    return spanning


@pytest.mark.parametrize("kind", _KINDS)
def test_an_ex_date_inside_the_band_selection_span_gives_the_same_decisions_as_a_point_in_time_scan(kind: _Kind) -> None:
    # The ex-date is the day the approach freezes the band, one row after the band was selected: the band's
    # 120-row window lies wholly before it, the ATR and distances after.
    economic = _economic_events()
    pick = _first(
        economic,
        economic["approached"]
        & economic["unknown_reason"].isna()
        & economic["freeze_day"].gt(economic["selected_day"])
        & economic["complete_day"].lt(_LATER_EX - 1),
    )
    ex = int(pick["freeze_day"])
    assert pick["selected_day"] < ex <= pick["freeze_day"]
    world = _build(kind, ex)
    _assert_point_in_time(world, kind, ex, pick)


@pytest.mark.parametrize("kind", _KINDS)
def test_an_ex_date_inside_the_120_rows_the_band_is_chosen_from_gives_the_same_decisions(kind: _Kind) -> None:
    # The ex-date sits half way into the 120 rows the band is chosen from, so the volume-by-price bins mix
    # rows from before and after it; every event chosen from such a window agrees with a point-in-time scan.
    economic = _economic_events()
    pick = _first(economic, economic["approached"] & economic["unknown_reason"].isna() & economic["complete_day"].lt(_LATER_EX - 1))
    ex = int(pick["selected_day"]) - vbp.WINDOW // 2
    world = _build(kind, ex)
    events = world.events
    chosen = events["selected_day"].sub(vbp.WINDOW).le(ex) & events["selected_day"].gt(ex) & events["complete_day"].lt(_LATER_EX)
    _assert_point_in_time(world, kind, ex, pick, cast(pd.DataFrame, events.loc[chosen]))


@pytest.mark.parametrize("kind", _KINDS)
def test_an_ex_date_between_freeze_and_touch_keeps_band_and_prices_on_one_scale(kind: _Kind) -> None:
    # The ex-date falls half way between the frozen band and the crossing: the frozen band and ATR are on the
    # old scale, the closes that cross it on the new one, and the point-in-time rows agree with the final ones.
    economic = _economic_events()
    crosses = _known_crosses(economic)
    pick = _first(crosses, (crosses["day"] - crosses["freeze_day"]).ge(3))
    ex = int((pick["freeze_day"] + pick["day"]) // 2)
    assert pick["freeze_day"] < ex <= pick["complete_day"]
    world = _build(kind, ex)
    _assert_point_in_time(world, kind, ex, pick)


@pytest.mark.parametrize(
    ("kind", "direction"),
    [pytest.param(_CASH_KIND, vt.UP, id="cash_dividend-high_touches"), pytest.param(_SHARE_KIND, vt.DOWN, id="share_count-low_touches")],
)
def test_an_ex_date_bar_that_touches_by_its_extreme_but_closes_outside_the_band_is_still_the_touch(kind: _Kind, direction: int) -> None:
    # The first touch happens on the ex-date bar itself: its High (looking up) or Low (looking down) reaches the
    # band, its Close stays short of it. Both bars read the band and ATR frozen before the ex-date.
    economic = _economic_events()
    touches = cast(pd.DataFrame, economic.loc[economic["question"].eq(vt.TOUCH) & economic["direction"].eq(direction) & economic["unknown_reason"].isna()])
    pick = _first(touches, touches["detail"].eq("rejected") & touches["complete_day"].lt(_LATER_EX - 1))
    ex = int(pick["day"])
    assert ex == pick["complete_day"] and pick["selected_day"] <= pick["freeze_day"] <= ex
    world = _build(kind, ex)
    spanning = _assert_point_in_time(world, kind, ex, pick)
    event = spanning[spanning["question"].eq(vt.TOUCH) & spanning["day"].eq(ex) & spanning["direction"].eq(direction)].iloc[0]
    bars = world.final.bars
    near = event["band_low"] if direction == vt.UP else event["band_high"]
    extreme = bars.high[ex] if direction == vt.UP else bars.low[ex]
    assert direction * (extreme - near) >= 0 > direction * (bars.close[ex] - near)  # touched by the extreme, closed short of the band


@pytest.mark.parametrize("kind", _KINDS)
def test_an_ex_date_inside_the_result_window_gives_the_same_outcomes(kind: _Kind) -> None:
    # The ex-date lands two sessions after the crossing, inside the five sessions question 2 reads. Point-in-time
    # rows that stop at the end of that window label the same continuation, retreat or undecided.
    economic = _economic_events()
    crosses = _known_crosses(economic)
    pick = _first(crosses, cast(pd.Series, crosses["day"].ge(130)))
    ex = int(pick["day"]) + 2
    assert pick["day"] < ex <= pick["complete_day"]
    world = _build(kind, ex)
    spanning = _assert_point_in_time(world, kind, ex, pick)
    inside = spanning[spanning["question"].eq(vt.CROSS) & spanning["day"].lt(ex)]
    assert len(inside)
    for _, event in inside.iterrows():
        found = _pit(world, int(event["complete_day"]))
        other = found[found["direction"].eq(event["direction"]) & found["question"].eq(vt.CROSS) & found["day"].eq(event["day"])].iloc[0]
        assert (event["detail"], bool(event["false_break"])) == (other["detail"], bool(other["false_break"]))
        assert np.isclose(float(event["outcome"]), float(other["outcome"]), equal_nan=True)


def test_unadjusted_quotes_do_not_reproduce_the_events_around_an_ex_date() -> None:
    # The tests above are not trivial: read without the actions, the same quotes give another event table
    # around the ex-date, so the adjustment is what makes the point-in-time scan agree.
    economic = _economic_events()
    crosses = _known_crosses(economic)
    pick = _first(crosses, (crosses["day"] - crosses["freeze_day"]).ge(3))
    ex = int((pick["freeze_day"] + pick["day"]) // 2)
    world = _build(_CASH_KIND, ex)
    unadjusted = _labelled(_as_of(world.raw, _cash(NEVER), world.dates[-1]))
    spanning = _spanning(world, ex)
    assert len(spanning)
    assert any(_disagreement(event, unadjusted) is not None for _, event in spanning.iterrows())


def test_a_point_in_time_read_with_a_different_factor_than_the_one_kept_later_is_reported_not_repaired() -> None:
    # Known limitation, documented rather than fixed: when the factor known on the day (0.90) is not the one
    # kept later (0.95), the rows differ by more than one scale, `equivalence_reasons` says so, and the
    # decisions that span the ex-date are no longer the final ones.
    economic = _economic_events()
    crosses = _known_crosses(economic)
    pick = _first(crosses, (crosses["day"] - crosses["freeze_day"]).ge(3))
    ex = int((pick["freeze_day"] + pick["day"]) // 2)
    world = _build(_CASH_KIND, ex)
    wrong_table = _action_table(world.dates, [(ex, "CASH_DIVIDEND", 0.90)])
    spanning = _spanning(world, ex)
    assert len(spanning)
    differs = 0
    for _, event in spanning.iterrows():
        day = int(event["complete_day"])
        assert vt.equivalence_reasons(world.final, _pit_rows(world, day), day) == ()
        wrong_rows = _pit_rows(world, day, wrong_table)
        assert "price_scale_differs" in vt.equivalence_reasons(world.final, wrong_rows, day)
        differs += _disagreement(event, _labelled(wrong_rows)) is not None
    assert differs >= 1
