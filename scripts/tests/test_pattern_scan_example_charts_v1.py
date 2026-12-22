"""Contracts for the example-chart helper: pivot replay parity, no drawing after the decision day, seeded sampling."""

from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np
import pandas as pd
import pytest

from research_core import derived_features
from research_core import pattern_example_charts_v1 as charts
from research_core.patterns.indicator_frame_v1 import detector_frame
from research_core.patterns.scan_contract_v1 import Bars
from scripts.tests.test_pattern_scan_lei_v1 import squeeze_walk, walk


def kernel_pivots(prepared: pd.DataFrame) -> dict[str, list[tuple[int, int]]]:
    padded = prepared.copy()
    _, pivots = derived_features.compute_features(padded)
    chosen = pivots[pivots["k"] == charts.PIVOT_K]
    index = {day: i for i, day in enumerate(padded.index)}
    result: dict[str, list[tuple[int, int]]] = {}
    for kind in ("low", "high"):
        rows = chosen[chosen["kind"] == kind]
        result[kind] = [(index[a], index[b]) for a, b in zip(rows["extreme_date"], rows["confirmed_at"], strict=True)]
    return result


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_pivot_replay_matches_the_shared_kernel_and_near_misses_are_unconfirmed(seed: int) -> None:
    prepared = walk(seed)
    frame = detector_frame("9999", prepared)
    bars = Bars.from_frame(frame)
    valid = np.array([bars.complete(i, i) for i in range(len(bars))])
    replay = charts.replay_pivots(bars.values("High"), bars.values("Low"), bars.values("ATR14"), valid)
    expected = kernel_pivots(prepared.assign(Quality=prepared["Quality"]))
    assert list(replay.lows) == expected["low"] and list(replay.highs) == expected["high"]
    assert replay.near_lows
    confirmed_extremes = {extreme for extreme, _ in replay.lows}
    for near in replay.near_lows:
        assert 1.0 <= near.ratio < charts.PIVOT_K and near.extreme not in confirmed_extremes
        assert near.extreme < near.rebound_at < near.replaced_at
        assert bars.values("Low")[near.replaced_at] <= bars.values("Low")[near.extreme]


def cases_of(seed: int, builder: Callable[[int], pd.DataFrame] = walk) -> tuple[pd.DataFrame, list[charts.Case]]:
    frame = detector_frame("9999", builder(seed))
    return frame, charts.collect_cases("9999", frame)


def test_every_type_has_positive_and_negative_cases_with_plain_captions() -> None:
    cases = [*cases_of(1)[1], *cases_of(4, squeeze_walk)[1], *cases_of(2)[1]]
    keys = {(c.type_id, c.polarity) for c in cases}
    missing = {(t, p) for t in charts.TYPE_IDS for p in ("pos", "neg")} - keys
    # the near misses of SQ-W and SQ-F need a constructed day; the near-A 2B variant has no near-miss record
    assert missing <= {("SQ-W", "neg"), ("SQ-F", "neg"), ("2B_bottom_near", "neg")}, missing
    assert all(c.caption.startswith("9999") or c.caption.startswith("事後觀察圖：9999") for c in cases)
    assert all(c.failed_rule for c in cases if c.polarity == "neg") and not any(c.failed_rule for c in cases if c.polarity == "pos")


def test_chart_ends_on_the_decision_day_and_ignores_every_later_row() -> None:
    frame, cases = cases_of(1)
    for case in cases[:: max(1, len(cases) // 25)] + [c for c in cases if c.decided_at is not None][:5]:
        first, last = charts.window_of(case)
        assert last == case.t and all(mark.index <= case.t for mark in case.marks if first <= mark.index)
        svg = charts.chart_svg(frame, case)
        later = frame.copy()
        later.iloc[case.t + 1 :] = np.nan  # a different future must not change the picture
        assert charts.chart_svg(later, case) == svg
        assert str(frame.index[case.t])[:10] in svg
        if case.type_id in charts.POST_HOC_TYPES:
            assert case.decided_at is not None and case.decided_at < case.t and "事後觀察" in svg and case.caption.startswith("事後觀察圖")
        else:
            assert case.decided_at is None and "事後觀察" not in svg


def test_landmark_cases_mark_extreme_confirmation_and_breaks_separately() -> None:
    _, cases = cases_of(2)
    labels = {(c.type_id, c.polarity): {m.label for m in c.marks} for c in cases}
    assert {"極值/候選", "確認"} <= labels[("LS_bottom", "pos")] and {"候選", "取代"} <= labels[("LS_bottom", "neg")]
    broken = [c for c in cases if c.type_id == "LS_after" and c.polarity == "pos"]
    assert broken and all(any("收盤失效" in m.label for m in c.marks) for c in broken)
    assert all("不代表大趨勢反轉" in c.caption for c in cases if c.type_id in ("LS_bottom", "LS_top", "LS_after"))


def test_sampling_is_seeded_prefers_distinct_stocks_and_pages_are_self_contained() -> None:
    def load(batch: Sequence[str]) -> dict[str, pd.DataFrame]:
        return {code: walk(int(code)) for code in batch}

    codes = ["11", "12", "13", "14", "15", "16"]
    pools, seen, scanned, rates = charts.scan_pools(codes, load, pool_target=10_000, chunk=3, per_stock=3)
    again, _, _, _ = charts.scan_pools(codes, load, pool_target=10_000, chunk=3, per_stock=3)
    assert scanned == 6 and pools == again
    first = charts.choose(pools, 5)
    assert first == charts.choose(pools, 5) and first != charts.choose(pools, 5, seed=1)
    for (type_id, polarity), chosen in first.items():
        if len({c.code for c in pools[(type_id, polarity)]}) >= 5:
            assert len({c.code for c in chosen}) == len(chosen) == 5
    subset = {key: value[:1] for key, value in first.items()}
    page = charts.render_html(
        subset, lambda code: detector_frame(code, walk(int(code))), {"種子": charts.SEED}, seen, rates, {"程式版本（commit）": "abc12345"}
    )
    assert "<svg" in page and "http" not in page and "src=" not in page and "<script" not in page
    assert (
        all(f"id='{t}'" in page for t in charts.TYPE_IDS)
        and page.count("每檔每年中位數約") == len(charts.TYPE_IDS)
        and "平均每檔" not in page
        and "提案（mission 已在 #180 列入" in page
        and "掃描樣本中每檔每年中位數" in page
        and "id='LS_bottom'" in page
        and "頂/底路標（老雷頂底構造）" in page
        and "不代表大趨勢反轉" in page
    )
    assert set(rates) == set(charts.TYPE_IDS) and all(r >= 0 for r in rates.values())


def test_near_a_2b_never_has_negatives_on_synthetic_walks() -> None:
    # `NOT_PRODUCED` must name a pool no code path fills; if a near-A near miss is ever added, drop it there.
    cases = [case for seed in (1, 2, 3, 5) for case in cases_of(seed)[1]]
    produced = {(c.type_id, c.polarity) for c in cases}
    assert not charts.NOT_PRODUCED & produced
    assert ("2B_bottom_near", "neg") in charts.NOT_PRODUCED
    assert set(charts.stop_keys()) == {(t, p) for t in charts.TYPE_IDS for p in ("pos", "neg")} - charts.NOT_PRODUCED


def fake_scan(monkeypatch: pytest.MonkeyPatch, missing: set[tuple[str, str]]) -> tuple[list[str], Callable[..., tuple]]:
    """`collect_cases` replaced by one case per pool (except `missing`); records which codes were loaded."""
    loaded: list[str] = []

    def collect(code: str, frame: pd.DataFrame) -> list[charts.Case]:
        return [
            charts.Case(t, p, code, 10, 0, (), (), (), f"{code} {t}", None if p == "pos" else "rebound") for t, p in charts.stop_keys() if (t, p) not in missing
        ]

    def load(batch: Sequence[str]) -> dict[str, pd.DataFrame]:
        loaded.extend(batch)
        return {code: pd.DataFrame(index=pd.date_range("2010-01-04", periods=400, freq="B")) for code in batch}

    monkeypatch.setattr(charts, "detector_frame", lambda code, frame: frame)
    monkeypatch.setattr(charts, "collect_cases", collect)

    def run(**kwargs: object) -> tuple:
        return charts.scan_pools([f"{i:04d}" for i in range(100)], load, pool_target=3, chunk=2, per_stock=1, **kwargs)  # type: ignore[arg-type]

    return loaded, run


def test_scan_stops_once_produced_pools_are_full_without_waiting_on_the_near_a_negatives(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded, run = fake_scan(monkeypatch, set())
    pools, seen, scanned, _ = run()
    assert scanned == 4 and len(loaded) == 4  # two chunks of two: 3 cases per pool needs the fourth stock's chunk
    assert pools[("2B_bottom_near", "neg")] == [] and seen[("2B_bottom_near", "neg")] == 0
    assert all(len(pools[key]) >= 3 for key in charts.stop_keys())
    first = list(loaded)
    loaded.clear()
    again, _, _, _ = run()
    assert again == pools and loaded == first  # same seed, same stocks, same pools


def test_scan_still_goes_on_while_a_produced_pool_is_short(monkeypatch: pytest.MonkeyPatch) -> None:
    _, run = fake_scan(monkeypatch, {("SQ-W", "neg")})
    _, _, scanned, _ = run()
    assert scanned == 100


def test_page_says_the_near_a_negatives_are_not_produced() -> None:
    frame_of = lambda code: detector_frame(code, walk(int(code)))  # noqa: E731
    pools, seen, _, rates = charts.scan_pools(["11", "12"], lambda b: {c: walk(int(c)) for c in b}, pool_target=10_000, chunk=2, per_stock=1)
    chosen = {key: value[:1] for key, value in charts.choose(pools, 1).items()}
    chosen[("SQ-W", "neg")] = []  # an ordinary empty pool keeps the "none found" wording
    page = charts.render_html(chosen, frame_of, {}, seen, rates)
    near = page[page.index("id='2B_bottom_near'") : page.index("id='2B_top'")]
    assert charts.NOT_PRODUCED_NOTE in near and "（不產生）" in near and "沒有找到案例" not in near
    squeeze = page[page.index("id='SQ-W'") : page.index("id='SQ-L'")]
    assert "沒有找到案例" in squeeze and charts.NOT_PRODUCED_NOTE not in squeeze
    row = page[page.index("href='#2B_bottom_near'") :].split("</tr>")[0]
    assert row.count("不產生") == 2  # the not-produced chart count and seen count
