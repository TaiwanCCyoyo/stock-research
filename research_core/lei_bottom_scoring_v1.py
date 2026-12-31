"""Estimates, bootstrap, verdicts and headline of the Lei bottom study (`lei-bottom.v1`, mission V3-V6).

Every function here works on outcomes, so none may run before WP2's first step; `unknown_gate` is that
first step and returns only denominators, unknown rates and their reasons.

Tables the callers build:
- events: one row per matched event: `event_id`, `code`, `t0`, `year`, the five ranks `rank_*`, an outcome
  `kind` (UP, DOWN, UNDECIDED, UNKNOWN) and, when unknown, `reason`;
- pairs: one row per control of an event: `event_id`, `code`, `t`, `weight` (1/K, fixed in WP1), `rank_*`,
  `kind`, `reason`. Weights are never edited: whoever drops an unknown control renormalises on the fly.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from statistics import NormalDist
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core import lei_bottom_v1 as lei
from research_core import ma_bull_terrain_v1 as mbt
from research_core.lei_bottom_v1 import DOWN, UNDECIDED, UNKNOWN, UP

ROUNDS = 2000
SEED = 20261223
LEVEL = 0.975
ALPHA = 0.05
MIN_EVENTS, MIN_STOCKS, MIN_YEARS, MIN_YEAR_EVENTS = 300, 50, 5, 10
MIN_HALF_EVENTS, MIN_HALF_YEARS = 100, 3
MIN_EACH_OUTCOME = 50
MIN_EFFECT, MIN_HALF_EFFECT = 0.03, 0.015
EPS = 1e-12
RANKS = tuple(f"rank_{name}" for name in lei.COVARIATES)
KINDS = {"up": UP, "down": DOWN, "undecided": UNDECIDED, "unknown": UNKNOWN}
VERDICTS = ("undeterminable", "helpful", "reverse", "no_difference")
PRIOR_GROUPS = ((20, "<=20"), (60, "21-60"), (120, "61-120"))
# Sensitivities whose flip of `helpful`, or lack of an answer, is said beside the headline (V5).
SUFFIX_ITEMS = ("S1", "S3", "S4", "S8", "S9", "S10", "S11")

_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]
_Ints = NDArray[np.int64]


@dataclass(frozen=True)
class Score:
    """value[kind] and counted[kind], indexed by UP, DOWN, UNDECIDED, UNKNOWN (index 0 unused)."""

    value: tuple[float, float, float, float, float]
    counted: tuple[float, float, float, float, float]


DECIDED = Score((0, 1, 0, 0, 0), (0, 1, 1, 0, 0))  # the main result: up / (up + down)
HALF_UNDECIDED = Score((0, 1, 0, 0.5, 0), (0, 1, 1, 1, 0))  # S1
ALL_KNOWN = Score((0, 1, 0, 0, 0), (0, 1, 1, 1, 0))  # S2 and OMA: up / everything known


@dataclass(frozen=True, eq=False)
class Sample:
    """Events and their fixed controls as integer arrays; blocks cover the whole sample period."""

    e_stock: _Ints
    e_block: _Ints
    e_year: _Ints
    e_day: _Ints
    e_kind: _Ints
    e_ranks: _Floats
    p_event: _Ints  # row of the event
    p_stock: _Ints
    p_day: _Ints
    p_year: _Ints
    p_weight: _Floats
    p_kind: _Ints
    p_ranks: _Floats
    stocks: int
    blocks: int

    @classmethod
    def build(cls, events: pd.DataFrame, pairs: pd.DataFrame, half_year_blocks: bool = False) -> Sample:
        """`half_year_blocks` (S11) needs `half` (0 or 1) in `events`; blocks run to 2026's first half then."""
        ids = events["event_id"].to_numpy()
        if len(np.unique(ids)) != len(ids):
            raise ValueError("event_id must be unique")
        position = pd.Series(np.arange(len(ids)), index=ids)
        rows = position.reindex(pairs["event_id"].to_numpy())
        if rows.isna().any():
            raise ValueError("a pair without its event")
        owner = rows.to_numpy(dtype=np.int64)
        weight = pairs["weight"].to_numpy(dtype=np.float64)
        if len(ids) and not np.allclose(np.bincount(owner, weight, minlength=len(ids)), 1.0):
            raise ValueError("the control weights of every event must sum to 1")
        codes = np.concatenate([events["code"].astype(str).to_numpy(), pairs["code"].astype(str).to_numpy()])
        values, stock = np.unique(codes, return_inverse=True)
        year = events["year"].to_numpy(dtype=np.int64)
        if len(year) and (year.min() < lei.FIRST_YEAR or year.max() > lei.LAST_YEAR):
            raise ValueError("an event outside the sample period")
        block, blocks = year - lei.FIRST_YEAR, lei.LAST_YEAR - lei.FIRST_YEAR + 1
        if half_year_blocks:
            block, blocks = 2 * block + events["half"].to_numpy(dtype=np.int64), 2 * blocks - 1
        kinds = [frame["kind"].to_numpy(dtype=np.int64) for frame in (events, pairs)]
        if not all(np.isin(k, tuple(KINDS.values())).all() for k in kinds):
            raise ValueError("unknown outcome code")
        p_year = pairs["year"].to_numpy(dtype=np.int64) if "year" in pairs else year[owner]
        return cls(
            stock[: len(ids)], block, year, events["t0"].to_numpy(dtype=np.int64), kinds[0], events[list(RANKS)].to_numpy(dtype=np.float64),
            owner, stock[len(ids) :], pairs["t"].to_numpy(dtype=np.int64), p_year, weight, kinds[1], pairs[list(RANKS)].to_numpy(dtype=np.float64),
            len(values), blocks,
        )  # fmt: skip

    def recode(self, event: Mapping[int, int], pair: Mapping[int, int]) -> Sample:
        """The same sample with outcome codes replaced (S5, S6)."""

        def mapped(kind: _Ints, table: Mapping[int, int]) -> _Ints:
            return np.array([table.get(k, k) for k in range(5)], dtype=np.int64)[kind]

        return replace(self, e_kind=mapped(self.e_kind, event), p_kind=mapped(self.p_kind, pair))


# --- weights and estimates -----------------------------------------------------------------------------------


def weights(s: Sample, stock_draws: _Ints | None = None, block_draws: _Ints | None = None, keep: _Bools | None = None) -> tuple[_Floats, _Floats]:
    """(event weights, control weights) of the comparable groups, for one bootstrap round or the full sample.

    An unknown event drops its group; an unknown control is dropped and the group's remaining controls are
    rescaled to the event's weight; a group without any control left (or drawn) is dropped on both sides.
    """
    event = np.where(s.e_kind != UNKNOWN, 1.0, 0.0)
    pair = np.where(s.p_kind != UNKNOWN, s.p_weight, 0.0)
    if stock_draws is not None:
        event = event * stock_draws[s.e_stock]
        pair = pair * stock_draws[s.p_stock]
    if block_draws is not None:
        event = event * block_draws[s.e_block]
    if keep is not None:
        event = event * keep
    total = np.bincount(s.p_event, pair, minlength=len(event))
    alive = total > 0
    event = np.where(alive, event, 0.0)
    scale = np.divide(event, total, out=np.zeros_like(total), where=alive)
    return event, np.asarray(pair * scale[s.p_event], dtype=np.float64)


def _ratio(kind: _Ints, weight: _Floats, score: Score) -> float:
    counted = float((weight * np.asarray(score.counted)[kind]).sum())
    return float((weight * np.asarray(score.value)[kind]).sum()) / counted if counted > 0 else math.nan


def sides(s: Sample, score: Score, event: _Floats, pair: _Floats) -> tuple[float, float]:
    return _ratio(s.e_kind, event, score), _ratio(s.p_kind, pair, score)


Estimator = Callable[[Sample, _Floats, _Floats], float]


def difference(score: Score) -> Estimator:
    def estimate(s: Sample, event: _Floats, pair: _Floats) -> float:
        a, b = sides(s, score, event, pair)
        return a - b

    return estimate


def adjusted_difference(s: Sample, event: _Floats, pair: _Floats) -> float:
    """S9: coefficient of the event indicator in a weighted linear regression of up (1) or down (0) on it and the five ranks."""
    kind = np.concatenate([s.e_kind, s.p_kind])
    weight = np.concatenate([event, pair])
    use = (weight > 0) & np.isin(kind, (UP, DOWN))
    treated = np.r_[np.ones(len(event)), np.zeros(len(pair))][use]
    if not treated.any() or treated.all():
        return math.nan
    x = np.column_stack([np.ones(int(use.sum())), treated, np.concatenate([s.e_ranks, s.p_ranks])[use]])
    root = np.sqrt(weight[use])
    solution, _, rank, _ = np.linalg.lstsq(x * root[:, None], (kind[use] == UP) * root, rcond=None)
    return float(solution[1]) if rank == x.shape[1] else math.nan


def raw_shares(kind: _Ints, weight: _Floats | None = None) -> dict[str, float]:
    """The four outcomes as shares of everything on one side, original weights, nothing dropped."""
    w = np.ones(len(kind)) if weight is None else weight
    return {name: float(w[kind == code].sum() / w.sum()) if w.sum() > 0 else math.nan for name, code in KINDS.items()}


def bootstrap(s: Sample, estimators: Mapping[str, Callable[[_Ints, _Ints], float]], rounds: int = ROUNDS, seed: int = SEED) -> dict[str, _Floats]:
    """Stock x block draws shared by every estimator; an estimator gets (stock counts, block counts)."""
    rng = np.random.default_rng(seed)
    out = {name: np.full(rounds, np.nan) for name in estimators}
    for r in range(rounds):
        stock = np.bincount(rng.integers(0, s.stocks, s.stocks), minlength=s.stocks)
        block = np.bincount(rng.integers(0, s.blocks, s.blocks), minlength=s.blocks)
        for name, estimator in estimators.items():
            out[name][r] = estimator(stock, block)
    return out


# --- minimum sample (V4) -----------------------------------------------------------------------------------------


def side_minimum(stock: NDArray[Any], day: _Ints, year: _Ints, up: _Bools | None = None, down: _Bools | None = None) -> dict[str, Any]:
    """Counts of one side on distinct stock-days and whether they reach V4's minimum (the outcome part when given)."""
    frame = pd.DataFrame({"stock": stock, "day": day, "year": year})
    if up is not None and down is not None:
        frame["up"], frame["down"] = up, down
    frame = frame.drop_duplicates(["stock", "day"])
    per_year = frame.groupby("year").size()
    full = per_year.index.to_numpy(dtype=np.int64)[per_year.to_numpy() >= MIN_YEAR_EVENTS]
    early = frame["year"] < lei.SPLIT_YEAR
    record: dict[str, Any] = {
        "count": len(frame),
        "stocks": int(frame["stock"].nunique()),
        "years_with_10": len(full),
        "early": int(early.sum()),
        "late": int((~early).sum()),
        "early_years_with_10": int((full < lei.SPLIT_YEAR).sum()),
        "late_years_with_10": int((full >= lei.SPLIT_YEAR).sum()),
        "per_year": dict(zip(per_year.index.tolist(), per_year.tolist(), strict=True)),
    }
    record["enough"] = bool(
        record["count"] >= MIN_EVENTS and record["stocks"] >= MIN_STOCKS and record["years_with_10"] >= MIN_YEARS
        and min(record["early"], record["late"]) >= MIN_HALF_EVENTS and min(record["early_years_with_10"], record["late_years_with_10"]) >= MIN_HALF_YEARS
    )  # fmt: skip
    if "up" in frame:
        record["up"], record["down"] = int(frame["up"].sum()), int(frame["down"].sum())
        record["enough"] = bool(record["enough"] and min(record["up"], record["down"]) >= MIN_EACH_OUTCOME)
    return record


def minimum(s: Sample, keep: _Bools | None = None) -> dict[str, Any]:
    """Both sides' counts after the unknown groups and controls are gone."""
    event, pair = weights(s, keep=keep)
    e, p = event > 0, pair > 0
    return {
        "event": side_minimum(s.e_stock[e], s.e_day[e], s.e_year[e], s.e_kind[e] == UP, s.e_kind[e] == DOWN),
        "control": side_minimum(s.p_stock[p], s.p_day[p], s.p_year[p], s.p_kind[p] == UP, s.p_kind[p] == DOWN),
    }


def _enough(record: Mapping[str, Any]) -> bool:
    return bool(record["event"]["enough"] and record["control"]["enough"])


# --- WP2 step one: unknown outcomes only (V0, V5) -----------------------------------------------------------------


def unknown_gate(events: pd.DataFrame, pairs: pd.DataFrame) -> dict[str, Any]:
    """Denominators and unknown rates on WP1's fixed pairs and original weights, before anything is dropped.

    The answer never says how many outcomes were up, down or undecided, nor any difference. `stop` is true
    when either side is over 10%: report the reasons first, no difference may be computed. A side without
    any row has no rate: it neither passes nor stops, and the minimum sample already rules it out.
    """
    report: dict[str, Any] = {}
    year_of = events.set_index("event_id")["year"]
    for side, frame, weight, year in (
        ("event", events, np.ones(len(events)), events["year"].to_numpy()),
        ("control", pairs, pairs["weight"].to_numpy(dtype=np.float64), year_of.reindex(pairs["event_id"]).to_numpy()),
    ):
        unknown = frame["kind"].to_numpy() == UNKNOWN
        if set(frame.loc[unknown, "reason"]) - set(lei.UNKNOWN_REASONS):
            raise ValueError("every unknown outcome needs a known reason")
        total = float(weight.sum())
        rate = float(weight[unknown].sum()) / total if total > 0 else math.nan
        report[side] = {
            "rows": len(frame),
            "weight": total,
            "unknown_rows": int(unknown.sum()),
            "unknown_weight": float(weight[unknown].sum()),
            "unknown_rate": rate,
            "passes": bool(rate <= lei.MAX_UNKNOWN + EPS),
            "unknown_weight_by_reason": {name: float(weight[unknown & (frame["reason"] == name).to_numpy()].sum()) for name in lei.UNKNOWN_REASONS},
            "unknown_rate_by_year": {int(y): float(weight[unknown & (year == y)].sum() / weight[year == y].sum()) for y in np.unique(year)},
        }
    report["passes"] = bool(report["event"]["passes"] and report["control"]["passes"])
    report["stop"] = any(report[side]["unknown_rate"] > lei.MAX_UNKNOWN + EPS for side in ("event", "control"))
    return report


# --- one comparison and the verdicts (V4) ----------------------------------------------------------------------------


COMPARABILITY = ("comparable", "limited", "not_comparable")


def closed_reasons(comparability: Sequence[str], unknown_passes: Sequence[bool], condition_passes: bool = True) -> list[str]:
    """Why V2 or V5 closes a comparison; empty when it is open."""
    if set(comparability) - set(COMPARABILITY):
        raise ValueError(comparability)
    checks = (
        ("condition_unknown_over_limit", not condition_passes),
        ("unknown_over_limit", not all(unknown_passes)),
        ("not_comparable", "not_comparable" in comparability),
    )
    return [name for name, bad in checks if bad]


def _closed(comparability: Sequence[str], unknown_passes: Sequence[bool], condition_passes: bool = True) -> dict[str, Any] | None:
    """The answer of a comparison V2 or V5 closes: no estimate, interval or outcome count, only why; p = 1 keeps its Holm place."""
    reasons = closed_reasons(comparability, unknown_passes, condition_passes)
    return placeholder(reasons) if reasons else None


def placeholder(reasons: Sequence[str]) -> dict[str, Any]:
    """A closed item of a Holm family: it keeps its place with p = 1."""
    return {"determinable": False, "enough_rounds": False, "p": 1.0, "closed": list(reasons)}


def evaluate(
    s: Sample, estimator: Estimator, *, comparability: str, unknown_passes: bool, rounds: int = ROUNDS, seed: int = SEED, score: Score | None = None
) -> dict[str, Any]:
    """Estimate, halves, 97.5% interval, p and minimum sample of one comparison; `judge` adds the verdict.

    A comparison over the unknown limit or not comparable is closed before anything reads an outcome.
    """
    closed = _closed((comparability,), (unknown_passes,))
    if closed is not None:
        return closed

    def value(stock: _Ints | None = None, block: _Ints | None = None, keep: _Bools | None = None) -> float:
        return estimator(s, *weights(s, stock, block, keep))

    draws = mbt.interval_and_p(bootstrap(s, {"d": value}, rounds, seed)["d"], LEVEL)
    counts = minimum(s)
    record: dict[str, Any] = {
        "estimate": value(),
        "early": value(keep=s.e_year < lei.SPLIT_YEAR),
        "late": value(keep=s.e_year >= lei.SPLIT_YEAR),
        "low": draws.low,
        "high": draws.high,
        "p": draws.p,
        "valid_rounds": draws.valid,
        "enough_rounds": draws.enough,
        "comparability": comparability,
        "minimum": counts,
        "determinable": _enough(counts),
    }
    if score is not None:
        record["event_share"], record["control_share"] = sides(s, score, *weights(s))
    return record


def describe_only(s: Sample, *, comparability: str, unknown_passes: bool, counts_enough: bool, rounds: int = ROUNDS, seed: int = SEED) -> dict[str, Any]:
    """D1, the leg-only 2B (V6): the four raw shares, and the difference with its interval on both scores. Nothing to judge.

    There is no p and no verdict on purpose: `judge` and `headline` refuse the record, so it can neither enter a
    Holm family nor change a main answer. A closed sample gives its reasons only, before an outcome is read; `counts_enough` is
    V4's minimum as the D1 counts found it. A sample that falls below it once the unknown ones are gone adds that check,
    without how many went up or down: never a share or a difference.
    """
    reasons = [*closed_reasons((comparability,), (unknown_passes,)), *([] if counts_enough else ["below_minimum"])]
    if reasons:
        return {"descriptive_only": True, "closed": reasons}
    counts = minimum(s)
    if not _enough(counts):
        check = {
            side: {**{k: v for k, v in c.items() if k not in ("up", "down")}, "enough_of_each_outcome": min(c["up"], c["down"]) >= MIN_EACH_OUTCOME}
            for side, c in counts.items()
        }
        return {"descriptive_only": True, "closed": ["below_minimum"], "comparability": comparability, "minimum": check}
    record: dict[str, Any] = {"descriptive_only": True, "comparability": comparability, "minimum": counts}
    record["raw_shares"] = {"event": raw_shares(s.e_kind), "control": raw_shares(s.p_kind, s.p_weight)}
    scores = {"decided": DECIDED, "all_known": ALL_KNOWN}

    def value(score: Score) -> Callable[[_Ints, _Ints], float]:
        return lambda stock, block: difference(score)(s, *weights(s, stock, block))

    draws = bootstrap(s, {name: value(score) for name, score in scores.items()}, rounds, seed)
    for name, score in scores.items():
        interval = mbt.interval_and_p(draws[name], LEVEL)
        event_share, control_share = sides(s, score, *weights(s))
        record[name] = {
            "event_share": event_share,
            "control_share": control_share,
            "difference": event_share - control_share,
            "low": interval.low,
            "high": interval.high,
            "valid_rounds": interval.valid,
            "enough_rounds": interval.enough,
        }
    return record


def _at_least(value: float, limit: float) -> bool:
    return value >= limit - EPS


def determinable(item: Mapping[str, Any]) -> bool:
    return bool(item["determinable"] and item["enough_rounds"] and all(math.isfinite(item[k]) for k in ("estimate", "early", "late", "low", "high")))


def verdict(item: Mapping[str, Any], rejected: bool) -> str:
    """V4: undeterminable, helpful, reverse or no_difference (then see `rules_out_benefit`)."""
    if not determinable(item):
        return "undeterminable"
    if rejected and _at_least(item["estimate"], MIN_EFFECT) and _at_least(item["early"], MIN_HALF_EFFECT) and _at_least(item["late"], MIN_HALF_EFFECT):
        return "helpful"
    if rejected and _at_least(-item["estimate"], MIN_EFFECT):
        return "reverse"
    return "no_difference"


def judge(items: Mapping[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Holm over the whole family (an undeterminable item keeps its place with p = 1), then each verdict."""
    names = list(items)
    rejected = mbt.holm([items[n]["p"] if determinable(items[n]) else 1.0 for n in names], ALPHA)
    out = {}
    for name, reject in zip(names, rejected, strict=True):
        item = dict(items[name])
        item["holm_rejected"] = bool(reject)
        item["verdict"] = verdict(item, reject)
        item["rules_out_benefit"] = bool(item["verdict"] != "undeterminable" and item["high"] < MIN_EFFECT - EPS)
        out[name] = item
    return out


PATTERN_NAMES = {"P1": "底部 2B", "P2": "W 底"}
FLIP_SUFFIX = "（換一種固定算法會翻面）"


def helpful_sentence(name: str, s2: Mapping[str, Any]) -> str:
    """The only two wordings V4 allows for a helpful main comparison; its S2 decides which."""
    if s2["verdict"] == "helpful":
        return f"{PATTERN_NAMES[name]}：比較常先漲"
    whole = "未確認整體優勢" if s2.get("estimate", math.nan) > 0 else "整體先達上線未見優勢"
    return f"{PATTERN_NAMES[name]}：已分出勝負的方向偏多；{whole}"


REASON_NAMES = {
    "unknown_over_limit": "未知超過 10%",
    "not_comparable": "不可比",
    "below_minimum": "筆數不足",
    "too_few_valid_rounds": "區間無法可靠估計",
    "no_estimate": "估計或前後段算不出來",
}


def undeterminable_reasons(item: Mapping[str, Any]) -> list[str]:
    """Why a judged item has no answer: what closed it, or what its estimate lacked; empty when it has one."""
    if determinable(item):
        return []
    if "closed" in item:
        return list(item["closed"])
    checks = (("below_minimum", not item["determinable"]), ("too_few_valid_rounds", not item["enough_rounds"]))
    return [name for name, bad in checks if bad] or ["no_estimate"]


def _numbers(item: Mapping[str, Any]) -> dict[str, Any]:
    """What V5 prints beside a flip."""
    counts = {side: item["minimum"][side]["count"] for side in ("event", "control")} if "minimum" in item else {}
    return {"verdict": item["verdict"], **counts, **{key: item[key] for key in ("estimate", "low", "high", "p")}}


def warnings(name: str, main: Mapping[str, Any], own: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """V5's two warnings of one main comparison, over its judged `SUFFIX_ITEMS` in `own`.

    A flip needs an answer on both sides, one helpful and the other not; that does not make the effect a reverse one. An
    item without an answer is named with its reason and is neither a flip nor a "no". A main comparison without
    an answer gets that one warning, and no sensitivity can stand in for it.
    """

    def undeterminable(item: str | None, record: Mapping[str, Any]) -> dict[str, Any]:
        reasons = undeterminable_reasons(record)
        text = f"{f'其中 {item} ' if item else '主比較'}判定不了：{'、'.join(REASON_NAMES[r] for r in reasons)}"
        return {"comparison": name, "item": item, "kind": "undeterminable", "reasons": reasons, "text": f"{PATTERN_NAMES[name]}：{text}"}

    if not determinable(main):
        return [undeterminable(None, main)]
    out = []
    for item in (i for i in SUFFIX_ITEMS if i in own):
        record = own[item]
        if not determinable(record):
            out.append(undeterminable(item, record))
        elif (record["verdict"] == "helpful") != (main["verdict"] == "helpful"):
            text = f"{PATTERN_NAMES[name]}：換成 {item} 的固定算法會翻面"
            out.append({"comparison": name, "item": item, "kind": "flip", "text": text, "main": _numbers(main), "sensitivity": _numbers(record)})
    return out


def _suffix(found: Sequence[Mapping[str, Any]]) -> str:
    silent = [w for w in found if w["kind"] == "undeterminable"]
    return (FLIP_SUFFIX if any(w["kind"] == "flip" for w in found) else "") + (f"（其中 {'、'.join(w['item'] for w in silent)} 判定不了）" if silent else "")


def headline(
    main: Mapping[str, Mapping[str, Any]], s2: Mapping[str, Mapping[str, Any]], sensitivities: Mapping[str, Mapping[str, Mapping[str, Any]]] | None = None
) -> dict[str, Any]:
    """Overall shape, sentences and warnings from the judged P1 and P2 and their judged S2.

    `sensitivities` maps an item name (S1, S3, ...) to its judged record per comparison. The `warnings` belong beside the
    headline whatever the shape is; a helpful sentence also ends with those of its own comparison.
    """
    if set(main) != {"P1", "P2"} or set(s2) != {"P1", "P2"}:
        raise ValueError("the headline needs P1 and P2, and S2 for both")
    helpful = [n for n in ("P1", "P2") if main[n]["verdict"] == "helpful"]
    negative = all(v["verdict"] == "reverse" or (v["verdict"] == "no_difference" and v["rules_out_benefit"]) for v in main.values())
    shape = "supported" if helpful else "not_supported" if negative else "undetermined"
    found = {n: warnings(n, main[n], {item: pair[n] for item, pair in (sensitivities or {}).items()}) for n in ("P1", "P2")}
    return {
        "shape": shape,
        "sentences": [helpful_sentence(n, s2[n]) + _suffix(found[n]) for n in helpful],
        "warnings": [w for own in found.values() for w in own],
    }


# --- sensitivities on the main pairs (V5) -------------------------------------------------------------------------------


MAIN_PAIR_ITEMS = ("S1", "S2", "S3", "S4", "S5", "S6", "S9", "S11")


def main_pair_sensitivities(
    events: pd.DataFrame, pairs: pd.DataFrame, *, comparability: str, unknown_passes: bool, rounds: int = ROUNDS, seed: int = SEED
) -> dict[str, dict[str, Any]]:
    """S1-S6, S9 and S11 of one main comparison, on its fixed pairs. `judge` each item over both comparisons.

    Needs `kind_skip` (S3) and `full` (S4: all 120 days valid) in both tables and `half` (S11) in events.
    S7, S8 and S10 have their own pairs: call `evaluate` on those with `DECIDED`. A main comparison that is
    closed closes all of these too: S3, S5 and S6 count no unknown, but may not bring it back.
    """
    closed = _closed((comparability,), (unknown_passes,))
    if closed is not None:
        return {name: dict(closed) for name in MAIN_PAIR_ITEMS}
    base = Sample.build(events, pairs)
    skip = Sample.build(events.assign(kind=events["kind_skip"]), pairs.assign(kind=pairs["kind_skip"]))
    complete = [f.assign(kind=np.where(f["full"], f["kind"], UNKNOWN)) for f in (events, pairs)]
    full = Sample.build(complete[0], complete[1])
    half = Sample.build(events, pairs, half_year_blocks=True)
    cases: dict[str, tuple[Sample, Estimator, Score | None]] = {
        "S1": (base, difference(HALF_UNDECIDED), HALF_UNDECIDED),
        "S2": (base, difference(ALL_KNOWN), ALL_KNOWN),
        "S3": (skip, difference(DECIDED), DECIDED),
        "S4": (full, difference(DECIDED), DECIDED),
        "S5": (base.recode({UNKNOWN: DOWN}, {UNKNOWN: UP}), difference(DECIDED), DECIDED),
        "S6": (base.recode({UNKNOWN: UP}, {UNKNOWN: DOWN}), difference(DECIDED), DECIDED),
        "S9": (base, adjusted_difference, None),
        "S11": (half, difference(DECIDED), DECIDED),
    }
    return {
        name: evaluate(s, estimator, comparability=comparability, unknown_passes=True, rounds=rounds, seed=seed, score=score)
        for name, (s, estimator, score) in cases.items()
    }


# --- subgroup differences (V6 I family) -----------------------------------------------------------------------------------


def interaction(
    s: Sample,
    condition: _Bools,
    *,
    comparability: Sequence[str],
    unknown_passes: Sequence[bool],
    condition_passes: bool,
    rounds: int = ROUNDS,
    seed: int = SEED,
) -> dict[str, Any]:
    """Difference in differences: the main estimate where the event's condition is 1, minus where it is 0.

    `comparability` and `unknown_passes` hold the answers of the two cells (condition 1, then 0), each checked
    on its own; one closed cell closes the item before anything reads an outcome. `condition_passes` is the item's
    answer of `lei_bottom_outcomes_v1.condition_gates`: the condition itself unknown on over 10% of the pattern's
    events closes the item too. The Holm family and the verdict use the p of
    this difference; the cells' own intervals only describe the cells.
    """
    if len(condition) != len(s.e_kind):
        raise ValueError("one condition per event")
    if len(comparability) != 2 or len(unknown_passes) != 2:
        raise ValueError("comparability and unknown_passes need one answer per cell")
    closed = _closed(comparability, unknown_passes, condition_passes)
    if closed is not None:
        return closed
    estimator = difference(DECIDED)

    def cell(on: bool, stock: _Ints | None, block: _Ints | None, half: _Bools | None = None) -> float:
        keep = condition == on
        return estimator(s, *weights(s, stock, block, keep if half is None else keep & half))

    def both(stock: _Ints | None = None, block: _Ints | None = None, half: _Bools | None = None) -> float:
        return cell(True, stock, block, half) - cell(False, stock, block, half)

    draws = bootstrap(s, {"did": both, "on": lambda a, b: cell(True, a, b), "off": lambda a, b: cell(False, a, b)}, rounds, seed)
    summary = {name: mbt.interval_and_p(d, LEVEL) for name, d in draws.items()}
    counts = {name: minimum(s, condition == on) for name, on in (("on", True), ("off", False))}
    did = summary["did"]
    return {
        "estimate": both(),
        "early": both(half=s.e_year < lei.SPLIT_YEAR),
        "late": both(half=s.e_year >= lei.SPLIT_YEAR),
        "low": did.low,
        "high": did.high,
        "p": did.p,
        "valid_rounds": did.valid,
        "enough_rounds": did.enough,
        "cells": {
            n: {"estimate": cell(on, None, None), "low": summary[n].low, "high": summary[n].high, "minimum": counts[n]}
            for n, on in (("on", True), ("off", False))
        },
        "determinable": all(_enough(c) for c in counts.values()),
    }


def judge_interactions(items: Mapping[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Holm over all the differences in differences; better or worse needs 3 pp and both halves 1.5 pp the same way."""
    names = list(items)
    rejected = mbt.holm([items[n]["p"] if determinable(items[n]) else 1.0 for n in names], ALPHA)
    out = {}
    for name, reject in zip(names, rejected, strict=True):
        item = items[name]
        answer = "undeterminable"
        if determinable(item):
            sign = 1.0 if item["estimate"] > 0 else -1.0
            large = _at_least(sign * item["estimate"], MIN_EFFECT) and all(_at_least(sign * item[h], MIN_HALF_EFFECT) for h in ("early", "late"))
            answer = ("better" if sign > 0 else "worse") if reject and large else "no_difference"
        out[name] = {**item, "holm_rejected": bool(reject), "verdict": answer, "confirmation_candidate": bool(reject and determinable(item))}
    return out


# --- descriptions ------------------------------------------------------------------------------------------------------------


def smallest_visible_difference(events: int, inflation: float = 1.0, controls: int = lei.MAX_CONTROLS) -> float:
    """Difference seen with 80% power at two-sided 0.025 when the up share is one half (V4 planning table)."""
    z = NormalDist().inv_cdf(1 - 0.025 / 2) + NormalDist().inv_cdf(0.8)
    return z * math.sqrt(0.25 * (1 + 1 / controls) / events * inflation) if events > 0 else math.nan


def prior_group(sessions: float) -> str:
    """Length group of the move before a 2B; the edges were fixed in V6."""
    if not math.isfinite(sessions):
        return "unknown"
    return next((name for edge, name in PRIOR_GROUPS if sessions <= edge), ">120")


def weighted_quartiles(values: _Floats, weight: _Floats) -> dict[str, float]:
    """Quartiles of the weighted distribution (smallest value whose cumulative weight reaches the share)."""
    if not len(values):
        return {"q1": math.nan, "median": math.nan, "q3": math.nan}
    order = np.argsort(values, kind="stable")
    cumulative = np.cumsum(weight[order]) / weight.sum()
    return {n: float(values[order][int(np.searchsorted(cumulative, q - EPS))]) for n, q in (("q1", 0.25), ("median", 0.5), ("q3", 0.75))}


TRADE_STATUSES = ("no_entry", "decided_before_entry", "unsettled", "not_comparable", "settled")


def summarize_trades(trades: pd.DataFrame, rounds: int = ROUNDS, seed: int = SEED) -> dict[str, Any]:
    """V7 description of one event side: flow, exits, net and excess returns; `trades` has `code`, `year` and `Trade` fields."""
    status = trades["status"]
    if set(status) - set(TRADE_STATUSES):
        raise ValueError("unknown trade status")
    done = trades.loc[status.isin(("settled", "not_comparable"))]
    paired = trades.loc[status.eq("settled")]
    excess = paired["excess"].to_numpy(dtype=np.float64)
    codes, stock = np.unique(paired["code"].astype(str).to_numpy(), return_inverse=True)
    block, blocks = paired["year"].to_numpy(dtype=np.int64) - lei.FIRST_YEAR, lei.LAST_YEAR - lei.FIRST_YEAR + 1
    rng = np.random.default_rng(seed)
    means = np.full(rounds, np.nan)
    for r in range(rounds if len(paired) else 0):
        drawn = np.bincount(rng.integers(0, len(codes), len(codes)), minlength=len(codes))[stock]
        w = drawn * np.bincount(rng.integers(0, blocks, blocks), minlength=blocks)[block]
        if w.sum() > 0:
            means[r] = float((w * excess).sum() / w.sum())
    interval = mbt.interval_and_p(means, LEVEL)

    def stats(frame: pd.DataFrame, name: str) -> dict[str, float]:
        column = frame[name].astype(float)
        return {"mean": float(column.mean()), "median": float(column.median())}

    unsettled = trades.loc[status.eq("unsettled")]
    settled_net = done["net"].astype(float)
    return {
        "events": len(trades),
        "flow": {name: int(status.eq(name).sum()) for name in TRADE_STATUSES},
        "exits": {name: int(done["signal"].eq(name).sum()) for name in ("target", "failure", "expiry")},
        "net": stats(done, "net"),
        "net_high_slippage": stats(done, "net_high"),
        "excess": {
            **stats(paired, "excess"),
            "low": interval.low,
            "high": interval.high,
            "share_positive": float((excess > 0).mean()) if len(excess) else math.nan,
        },
        "holding": stats(done, "holding"),
        "drawdown": stats(done, "drawdown"),
        "exit_below_reference": stats(done.loc[done["signal"].eq("failure")], "below_reference"),
        "with_unsettled_at_last_close": float(pd.concat([settled_net, unsettled["last_close"].astype(float)]).mean()),
        "with_unsettled_at_zero": float(pd.concat([settled_net, pd.Series(-1.0, index=unsettled.index)]).mean()),
    }
