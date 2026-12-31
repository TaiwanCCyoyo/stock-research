"""What the LP x support/resistance study reports beside its two verdicts: M10's descriptions and sensitivities, and the words.

Preregistration `tasks/20261226-lp-support-resistance/mission.md`, M9 and M10. `lp_support_model_v1.compare` decides;
nothing here changes a verdict or the headline, and no item carries a p or a verdict of its own. Choices that M10 leaves
to this program are written where they are made and listed in the task's `compare-runbook.md`.

- `describe`: every secondary item and sensitivity of the rulers that could be judged, all with the main comparison's draws;
- `headline_text`: the direction draft's five sentences with this run's numbers;
- `pretend`: invented outcomes on the real events, so the whole program can be rehearsed before an outcome exists.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core import lp_support_model_v1 as model
from research_core.lei_bottom_v1 import DOWN, HORIZON, UNDECIDED, UNKNOWN, UP
from research_core.ma_bull_terrain_v1 import Draws, interval_and_p

RULER_NAMES = {"price": "型態自己的價位", "volume": "大量帶"}
KINDS = {"up": UP, "down": DOWN, "undecided": UNDECIDED, "unknown": UNKNOWN}
GROUPS = {"electronics": {1: "electronics", 0: "other", -1: "unclassified"}, "market_up": {1: "bull", 0: "not_bull", -1: "unknown"}}
MIN_GROUP_PICKED = 300  # P5: a group with fewer picked and decided events shows its counts only
MIN_MONTH_DECIDED = 10  # R7
OTHER_RIDGES = (0.1, 10.0)  # R5

_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]
_Item = tuple[_Bools, _Floats]  # who is picked, and `gap`'s value of every scored event (NaN = does not enter)


def _up(kind: NDArray[Any]) -> _Floats:
    """1 up, 0 down, NaN for the undecided and the unknown."""
    return np.where(kind == UP, 1.0, np.where(kind == DOWN, 0.0, np.nan))


def _reached(kind: NDArray[Any]) -> _Floats:
    """1 up, 0 for "not up" (the undecided included), NaN for the unknown."""
    return np.where(kind == UNKNOWN, np.nan, (kind == UP).astype(np.float64))


# --- one item: an estimate, its range and its two halves ---------------------------------------------------------------


def _range(estimate: float, draws: Draws) -> dict[str, Any]:
    enough = draws.enough and math.isfinite(estimate)
    return {"estimate": estimate, "low": draws.low if enough else math.nan, "high": draws.high if enough else math.nan, "rounds": draws.valid}


def _reading(now: pd.DataFrame, item: _Item, draws: _Floats) -> dict[str, Any]:
    pick, value = item
    month, early = now["month"].to_numpy(dtype=np.int64), now["year"].to_numpy(dtype=np.int64) < model.SPLIT_YEAR
    estimate, enters = model.gap(month, pick, value), np.isfinite(value)
    return {
        **_range(estimate, model.ranged(estimate, draws)),
        "early": model.gap(month[early], pick[early], value[early]),
        "late": model.gap(month[~early], pick[~early], value[~early]),
        "picked": int((pick & enters).sum()),
        "compared_with": int(enters.sum()),
    }


def marks(reading: Mapping[str, Any]) -> dict[str, bool]:
    """The plain facts of a reading that M9's table looks at; None of them is a test. What cannot be told is left out."""
    facts = {
        "above_zero": (reading["estimate"], lambda v: v > 0),
        "at_least_3_points": (reading["estimate"], lambda v: v >= model.MIN_GAP),
        "range_above_zero": (reading["low"], lambda v: v > 0),
        "range_reaches_3_points": (reading["high"], lambda v: v >= model.MIN_GAP),
        "both_halves_1.5_points": (min(reading.get("early", math.nan), reading.get("late", math.nan)), lambda v: v >= model.MIN_HALF_GAP),
    }
    return {name: bool(test(value)) for name, (value, test) in facts.items() if math.isfinite(value)}


def _beside(reading: dict[str, Any], main: Mapping[str, Any]) -> dict[str, Any]:
    """A sensitivity with the facts in which it differs from the main comparison; M10 asks to write those down."""
    own, usual = marks(reading), marks(main)
    return {**reading, "differs_from_main_in": [name for name in own if name in usual and own[name] != usual[name]]}


# --- lists that are learned again --------------------------------------------------------------------------------------


def _learn(events: pd.DataFrame, first_session: Mapping[int, int], rulers: Sequence[str], **change: Any) -> pd.DataFrame | None:
    """The scored events' lists under another rule, or None when a year's training events cannot teach it."""
    try:
        lists, _ = model.walk_forward(events, first_session, rulers, **change)
    except model.CannotLearn:
        return None
    return lists.loc[events["year"].to_numpy() >= model.FIRST_SCORED]


def _picked(lists: pd.DataFrame, ruler: str) -> _Bools:
    return lists[f"pick_{ruler}"].to_numpy(dtype=bool)


def _expected(lists: pd.DataFrame) -> _Floats:
    return lists["p_base"].to_numpy(dtype=np.float64)


# --- descriptions that need no draw --------------------------------------------------------------------------------------


def four_outcomes(now: pd.DataFrame, pick: _Bools) -> dict[str, Any]:
    """Shares of up, down, undecided and unknown: the picked, all events of the same months, and all scored events.

    Months weigh by their picked events, all four outcomes included, so the first two are what the main comparison sets
    side by side before anything is dropped.
    """
    kind, month = now["kind"].to_numpy(), now["month"].to_numpy(dtype=np.int64)
    out: dict[str, Any] = {"picked_events": int(pick.sum()), "all_events": len(now)}
    for name, code in KINDS.items():
        hit = (kind == code).astype(np.float64)
        own = float(hit[pick].mean()) if pick.any() else math.nan
        out[name] = {
            "picked": own,
            "same_months": own - model.gap(month, pick, hit),
            "all": float(hit.mean()),
            "picked_count": int(hit[pick].sum()),
            "all_count": int(hit.sum()),
        }
    return out


def coverage(now: pd.DataFrame, picks: Mapping[str, _Bools]) -> dict[str, list[dict[str, Any]]]:
    """Events and picked events of every scored year and month, months without events or picks included."""
    month = now["month"].to_numpy(dtype=np.int64)
    first, last = model.FIRST_SCORED * 12, int(month.max()) // 100 * 12 + int(month.max()) % 100 - 1
    months = [n // 12 * 100 + n % 12 + 1 for n in range(first, last + 1)]

    def rows(keys: Sequence[int], own: NDArray[np.int64], label: str) -> list[dict[str, Any]]:
        table = []
        for key in keys:
            here = own == key
            n = int(here.sum())
            counts = {r: int((here & p).sum()) for r, p in picks.items()}
            table.append({label: key, "events": n, **{r: {"picked": c, "share": c / n if n else math.nan} for r, c in counts.items()}})
        return table

    return {"years": rows(sorted({m // 100 for m in months}), month // 100, "year"), "months": rows(months, month, "month")}


def calibration(now: pd.DataFrame, lists: pd.DataFrame, rulers: Sequence[str]) -> dict[str, Any]:
    """Predicted against actual share of up in ten equal parts of the baseline's prediction, and Brier scores, over the decided events.

    Without a decided event there is nothing to compare a prediction with: the count is 0 and nothing is estimated.
    """
    y = _up(now["kind"].to_numpy())
    known = np.isfinite(y)
    if not known.any():
        return {"decided_events": 0, "not_estimable": "no scored event was decided", "tenths": [], "brier": {}}
    y, p = y[known], _expected(lists)[known]
    part = model.cells(p, np.unique(np.quantile(p, np.arange(1, 10) / 10)).astype(np.float64))
    tenths = [{"events": int((part == k).sum()), "predicted": float(p[part == k].mean()), "actual": float(y[part == k].mean())} for k in np.unique(part)]
    chances = {"base": p} | {r: p + lists[f"score_{r}"].to_numpy(dtype=np.float64)[known] for r in rulers}
    return {"decided_events": len(y), "tenths": tenths, "brier": {name: float(np.mean((chance - y) ** 2)) for name, chance in chances.items()}}


def cell_effects(events: pd.DataFrame, first_session: Mapping[int, int], ruler: str, lists: pd.DataFrame) -> list[dict[str, Any]]:
    """Every scored year's coefficient (log-odds of up) of each cell of a ruler, and how many decided training events it had.

    `walk_forward` does not hand out its coefficients, and changing it would ask for a new count. The same fit is made
    here with its own functions, and must give back the year's saved scores exactly.
    """
    t0, year, kind = (events[c].to_numpy(dtype=np.int64) for c in ("t0", "year", "kind"))
    base, own = events[list(model.BASELINE)].to_numpy(dtype=np.float64), events[list(model.RULERS[ruler])].to_numpy(dtype=np.int64)
    out = []
    for scored in sorted(set(year[year >= model.FIRST_SCORED].tolist())):
        train, now = np.flatnonzero(t0 + HORIZON < first_session[scored]), np.flatnonzero(year == scored)
        rows, teach = np.concatenate([train, now]), np.flatnonzero(np.isin(kind[train], (UP, DOWN)))
        codes = [model.cells(base[rows, j], model.quintile_edges(base[train, j])) for j in range(len(model.BASELINE))]
        x = model._dummies(np.column_stack([*codes, own[rows]]), (model.FIVE,) * len(codes) + model.RULER_WIDTHS)  # noqa: SLF001
        coef = model.fit_additive(x[teach], (kind[train][teach] == UP).astype(np.float64), np.r_[0.0, np.full(x.shape[1] - 1, model.RIDGE)])
        chance = model._sigmoid(x[len(train) :] @ coef)  # noqa: SLF001
        if not np.array_equal(np.round(chance - _expected(lists)[now], model.SCORE_DECIMALS), lists[f"score_{ruler}"].to_numpy()[now]):
            raise AssertionError(f"{ruler} {scored}: this fit is not the one that made the list")
        start = 1 + model.FIVE * len(codes)
        year_row: dict[str, Any] = {"year": int(scored)}
        for name, column, width in zip(("up", "down", "on"), own[train][teach].T, model.RULER_WIDTHS, strict=True):
            seen = np.bincount(column, minlength=width).tolist()
            year_row[name] = {"coefficient": coef[start : start + width].tolist(), "training_events": seen}
            start += width
        out.append(year_row)
    return out


# --- everything beside the verdicts -----------------------------------------------------------------------------------------


def _half_years(now: pd.DataFrame) -> pd.DataFrame:
    """The same months under a block number that changes every half year: `gap_draws` draws the blocks `month // 100`."""
    month = now["month"].to_numpy(dtype=np.int64)
    return now.assign(month=(month // 100 * 2 + (month % 100 > 6)) * 100 + month % 100)


def describe(
    events: pd.DataFrame,
    first_session: Mapping[int, int],
    result: Mapping[str, Any],
    *,
    rounds: int = model.ROUNDS,
    refits: int = model.REFIT_ROUNDS,
    seed: int = model.SEED,
) -> dict[str, Any]:
    """M10 for a comparison that was not stopped. `events` is what `compare` took and `result` what it gave.

    Ranges are the main comparison's: the same drawn stocks and years, widened by the same 1.19 (R6 draws half years
    instead; R2 draws stocks only and is not widened, since no year is drawn). Where M10 does not say that a list is
    learned again (only R1 and R2 do, and R5 cannot be done without), the main list stays and only the outcomes change.
    A ruler that could not be judged gets its coverage, its cells and how its events ended, no gap.
    """
    if result["stopped"]:
        raise ValueError("a stopped comparison is reported with its unknown shares only")
    rows = events["year"].to_numpy() >= model.FIRST_SCORED
    now, lists = events.loc[rows], result["lists"].loc[rows]
    known = [r for r in model.RULERS if f"pick_{r}" in lists]
    judged = [r for r in known if math.isfinite(result["main"][r].estimate)]
    kind, month = now["kind"].to_numpy(dtype=np.int64), now["month"].to_numpy(dtype=np.int64)
    pick, base = {r: _picked(lists, r) for r in known}, _expected(lists)
    direction, missing = _up(kind), kind == UNKNOWN
    added = direction - base
    decided = np.bincount(np.unique(month, return_inverse=True)[1], weights=np.isfinite(direction))
    small = decided[np.unique(month, return_inverse=True)[1]] < MIN_MONTH_DECIDED

    items: dict[str, _Item] = {"base:raw": (_picked(lists, "base"), direction)}
    failed: dict[str, str] = {}
    refit: dict[str, pd.DataFrame | None] = {"R1": _learn(events, first_session, judged, undecided_as_down=True)} if judged else {}
    refit |= {f"R5 ridge {ridge:g}": _learn(events, first_session, judged, ridge=ridge) for ridge in OTHER_RIDGES} if judged else {}
    both = len(judged) == len(model.RULERS) and all(result["main"][r].verdict == "helpful" for r in judged)
    if both:
        refit[model.BOTH] = _learn(events, first_session, (model.BOTH,))
    failed |= {name: "the training events of a scored year cannot teach the models" for name, own in refit.items() if own is None}
    skipped = _up(now["kind_skip"].to_numpy())
    for r in judged:
        p = pick[r]
        items[f"main:{r}"], items[f"raw:{r}"] = (p, added), (p, direction)
        items[f"R3:{r}"] = (p, skipped - base)
        items[f"R4 picked unknown down, others up:{r}"] = (p, np.where(missing, np.where(p, 0.0, 1.0), direction) - base)
        items[f"R4 picked unknown up, others down:{r}"] = (p, np.where(missing, np.where(p, 1.0, 0.0), direction) - base)
        items[f"R7:{r}"] = (p, np.where(small, np.nan, added))
        for name, own in refit.items():
            if own is not None and name != model.BOTH:
                items[f"{name}:{r}"] = (_picked(own, r), (_reached(kind) if name == "R1" else direction) - _expected(own))
        for column, levels in GROUPS.items():
            for level, label in levels.items():
                inside = now[column].to_numpy() == level
                items[f"{column} {label}:{r}"] = (p, np.where(inside, added, np.nan))
    if both and (own := refit[model.BOTH]) is not None:
        items[model.BOTH] = (_picked(own, model.BOTH), added)

    shown = {name: item for name, item in items.items() if name.split(" ")[0] not in GROUPS or int((item[0] & np.isfinite(item[1])).sum()) >= MIN_GROUP_PICKED}
    draws = model.gap_draws(now, {k: i[0] for k, i in shown.items()}, {k: i[1] for k, i in shown.items()}, rounds, seed)
    reading = {name: _reading(now, item, draws[name]) for name, item in shown.items()}
    halves = model.gap_draws(_half_years(now), {r: pick[r] for r in judged}, dict.fromkeys(judged, added), rounds, seed) if judged else {}
    again = model.refit_draws(events, first_session, judged, refits, seed) if judged else {}

    def of(name: str, r: str) -> dict[str, Any]:
        return {"not_estimable": failed[name]} if name in failed else _beside(reading[f"{name}:{r}"], reading[f"main:{r}"])

    def group(column: str, level: int, label: str, r: str) -> dict[str, Any]:
        inside = now[column].to_numpy() == level
        chosen = inside & pick[r]
        counts = {"events": int(inside.sum()), "picked_events": int(chosen.sum()), "picked_and_decided": int((chosen & np.isfinite(direction)).sum())}
        found = reading.get(f"{column} {label}:{r}")
        return {**counts, "gap": None if found is None else {k: found[k] for k in ("estimate", "low", "high", "rounds")}}

    sensitivities = {
        r: {
            "R1": of("R1", r),
            "R2": _beside(_range(result["main"][r].estimate, interval_and_p(again[r], model.LEVEL)), reading[f"main:{r}"]),
            **{name: of(name, r) for name in ("R3", "R4 picked unknown down, others up", "R4 picked unknown up, others down")},
            **{f"R5 ridge {ridge:g}": of(f"R5 ridge {ridge:g}", r) for ridge in OTHER_RIDGES},
            "R6": _beside(_reading(now, (pick[r], added), halves[r]), reading[f"main:{r}"]),
            "R7": {**of("R7", r), "months_left_out": int((decided < MIN_MONTH_DECIDED).sum())},
        }
        for r in judged
    }
    return {
        "four_outcomes": {r: four_outcomes(now, pick[r]) for r in known},
        "raw": {r: reading[f"raw:{r}"] for r in judged},
        "coverage": coverage(now, pick),
        "calibration": calibration(now, lists, judged),
        "baseline_picks_for_itself": {**reading["base:raw"], "picked_events": int(_picked(lists, "base").sum())},
        "cells": {r: cell_effects(events, first_session, r, result["lists"]) for r in known},
        "both_rulers": _together(both, failed, reading, draws),
        "groups": {c: {label: {r: group(c, level, label, r) for r in judged} for level, label in levels.items()} for c, levels in GROUPS.items()},
        "sensitivities": sensitivities,
        "differs_from_main": {
            r: {name: one["differs_from_main_in"] for name, one in own.items() if one.get("differs_from_main_in")} for r, own in sensitivities.items()
        },
    }  # fmt: skip


def _together(both: bool, failed: Mapping[str, str], reading: Mapping[str, Mapping[str, Any]], draws: Mapping[str, _Floats]) -> dict[str, Any]:
    """Both rulers in one model against each alone, on the same drawn stocks and years; only when each helps alone."""
    if not both:
        return {"done": False, "why": "only done when both rulers help; this does not mean that they add nothing to each other"}
    if model.BOTH in failed:
        return {"done": False, "why": failed[model.BOTH]}
    more = {r: reading[model.BOTH]["estimate"] - reading[f"main:{r}"]["estimate"] for r in model.RULERS}
    return {
        "done": True,
        "gap": dict(reading[model.BOTH]),
        "more_than_alone": {r: _range(more[r], model.ranged(more[r], draws[model.BOTH] - draws[f"main:{r}"])) for r in model.RULERS},
    }


# --- the words ------------------------------------------------------------------------------------------------------------------

WHY = {
    "range includes no difference": "範圍包含 0",
    "estimate under the 3 points, range reaches them": "估計不到 3 個百分點，但範圍蓋得到 3",
    "halves disagree": "前後段不一致",
    "not estimable": "算不出來",
}
HISTORY = "這是歷史描述，要等新資料確認。"
LIMITS = (
    "2010 到 2026-10-12 的價格早就被前作看過，逐年往前打分擋不住這件事；結果沒有算成本、沒有跟 0050 比，不能說會賺錢。",
    "差距說的是「扣掉這八項五格基準之後」。基準扣不完彎的關係：校準裡沒用的尺也留著 0.3 到 0.6 個百分點，因為它替「漲很多或跌很多」代言。",
    "模型可能學到「踩在支撐上反而比較差」。每一題往哪個方向要照各年係數寫，不能寫成「支撐有效」。",
)


def _pp(value: float) -> str:
    """Percentage points with a sign; a value that rounds to nothing has none."""
    text = f"{value * 100:+.1f}"
    return "0.0" if text in ("+0.0", "-0.0") else text


def _whole(reading: model.Reading) -> str:
    return f"{_pp(reading.estimate)} 個百分點，範圍 {_pp(reading.low)} 到 {_pp(reading.high)}"


def _why(reading: model.Reading) -> str:
    return "；".join(WHY.get(reason, reason) for reason in reading.why)


def _beside_line(name: str, reading: model.Reading) -> str:
    if reading.verdict == "undeterminable":
        return f"{name}：判定不了（{_why(reading)}）。"
    said = {"excluded": "排除了 3 個百分點以上的好處", "uncertain": f"不能確定（{_why(reading)}）", "helpful": "有幫助"}[reading.verdict]
    return f"{name}：{said}，{_whole(reading)}。"


def headline_text(result: Mapping[str, Any], share: Mapping[str, float]) -> list[str]:
    """The draft's sentence for this result, then one line for every ruler that the sentence does not carry.

    `share` is what each ruler's list really picked of the scored events. Rulers with a sentence come first, the
    strongest sentence first.
    """
    main, raw, second = result["main"], result["raw"], result["up_or_not"]
    if result["headline"] == "not_supported":
        both = "；".join(f"{RULER_NAMES[r]} {_whole(main[r])}" for r in model.RULERS)
        return [f"不成立：兩把尺都判定得出來，而且都排除了 3 個百分點以上的好處（{both}）。"]
    if result["headline"] == "undetermined":
        open_ = [RULER_NAMES[r] for r in model.RULERS if main[r].verdict in ("uncertain", "undeterminable")]
        return [f"分不出來：沒有一把尺能確定有用，而且{'、'.join(open_)}不能確定。", *(_beside_line(RULER_NAMES[r], main[r]) for r in model.RULERS)]
    lines: dict[str, str] = {}
    for r, sentence in result["sentences"].items():
        name, gap = RULER_NAMES[r], _pp(main[r].estimate)
        if sentence == "full":
            lines[r] = (
                f"成立：季線往上時出現底部路標後，只挑{name}達到過去前三分之一門檻的（實際挑了 {share[r]:.0%}），比同一個月全部照做更常先漲 4 個 ATR"
                f"（原始差值 {_pp(raw[r])} 個百分點）；扣掉趨勢與波動本來就看得出的部分，還多 {gap} 個百分點，前後兩段年份同方向。{HISTORY}"
            )
        elif sentence == "direction_only":
            lines[r] = (
                f"成立（只有方向）：分出勝負的裡面，{name}挑出來的先漲比較多（原始差值 {_pp(raw[r])}，扣掉基準後 {gap} 個百分點）；"
                f"同一份名單把沒分出勝負的也算進來，未確認優勢（{_whole(second[r])}）。{HISTORY}"
            )
        else:
            lines[r] = (
                f"成立（只有增量）：{name}扣掉基準預期後多 {gap} 個百分點，但挑出來的實際先漲占比沒有比全部高（差 {_pp(raw[r])} 個百分點）。"
                f"支撐壓力修正了基準的判斷，不能說「挑出來的比較常先漲」。{HISTORY}"
            )
    order = sorted(lines, key=lambda r: model.SENTENCES.index(result["sentences"][r]))
    return [*(lines[r] for r in order), *(_beside_line(RULER_NAMES[r], main[r]) for r in model.RULERS if r not in lines)]


def summarize(events: pd.DataFrame, first_session: Mapping[int, int], result: Mapping[str, Any], **sizes: Any) -> dict[str, Any]:
    """Everything the study publishes from one comparison, ready for JSON. A stopped one gives its shares and reasons only."""
    if result["stopped"]:
        return {"definition": model.DEFINITION_ID, "stopped": list(result["stopped"]), "unknown": result["unknown"]}
    scored = events["year"].to_numpy() >= model.FIRST_SCORED
    share = {r: float(result["lists"].loc[scored, f"pick_{r}"].mean()) for r in model.RULERS if f"pick_{r}" in result["lists"]}
    readings = {r: dataclasses.asdict(one) for r, one in result["main"].items()}
    second = result["up_or_not"]
    return {
        "definition": model.DEFINITION_ID,
        "stopped": [],
        "unknown": result["unknown"],
        "headline": {"which": result["headline"], "rulers": result["rulers"], "sentences": result["sentences"], "text": headline_text(result, share)},
        "limits": list(LIMITS),
        "main": {r: {**one, "raw": result["raw"][r], "picked_share": share.get(r)} for r, one in readings.items()},
        "up_or_not_up": "not worked out: no ruler helps" if second is None else {r: dataclasses.asdict(one) for r, one in second.items()},
        "years": [dataclasses.asdict(fit) for fit in result["fits"]],
        "secondary": describe(events, first_session, result, **sizes),
    }


def pretend(sample: pd.DataFrame, seed: int = 0) -> pd.DataFrame:
    """`sample` with invented outcomes in which both rulers help a lot, so that a rehearsal runs through every branch."""
    rng = np.random.default_rng(seed)
    good = sum((sample[on].to_numpy() == 1) * 2.0 - 0.5 * sample[down].to_numpy() for _, down, on in model.RULERS.values())
    good = np.asarray(good, dtype=np.float64)
    chance = 1 / (1 + np.exp(-(good - good.mean())))
    luck = rng.random(len(sample))
    kind = np.where(luck < 0.04, UNDECIDED, np.where(luck > 0.98, UNKNOWN, np.where(rng.random(len(sample)) < chance, UP, DOWN)))
    return sample.assign(kind=kind, kind_skip=np.where(kind == UNKNOWN, UP, kind), unknown_reason=["invented" if k == UNKNOWN else None for k in kind], day=1)
