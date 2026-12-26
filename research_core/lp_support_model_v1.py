"""Does support and resistance add judgement to the LP landmark? Yearly forward lists, gaps and verdicts (`lp-support.v1`).

Rules follow the preregistration `tasks/20261226-lp-support-resistance/mission.md` (sections in brackets). One row per
event, already carrying what was known at t0's close; the outcome column is `lei_bottom_v1.race`'s kind. Pure functions,
no reader lives here:

- the lists (M3-M5): `quintile_edges`, `cells`, `fit_additive`, `top_third_line`, `walk_forward`. For year Y the cut
  points, the models and the line come only from events whose 120-session window ended before Y's first session;
- the comparison (M6, M7): `gap`, `gap_draws`, `ranged`, `refit_draws`;
- the reading (M8, M9): `size_problems`, `unknown_groups`, `verdict`, `judge`, `headline`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray

from research_core.lei_bottom_v1 import DOWN, HORIZON, UNDECIDED, UNKNOWN, UP
from research_core.ma_bull_terrain_v1 import Draws, holm, interval_and_p

DEFINITION_ID = "lp-support.v1"

BASELINE = ("ret20", "ret60", "dd120", "atrp", "liq", "dist60", "size_atr", "mkt60")  # M2, each cut into five
RULERS: dict[str, tuple[str, str, str]] = {  # M1: distance above, distance below, stands on support
    "price": ("price_up", "price_down", "price_on"),
    "volume": ("volume_up", "volume_down", "volume_on"),
}
BOTH = "both"  # the two rulers in one model; described only when each helps alone (M10)
FIVE = 5  # quintiles, and the five distance cells
RULER_WIDTHS = (FIVE, FIVE, 2)
RIDGE = 1.0  # on every cell of every model; the intercept is free
FIRST_SCORED, LAST_SCORED, SPLIT_YEAR = 2014, 2026, 2018
SCORE_DECIMALS = 10  # scores equal up to floating-point noise are ties
ROUNDS = 10_000
REFIT_ROUNDS = 200
SEED = 20261226
LEVEL = 0.975
WIDEN = 1.19  # sqrt(13 / 12) x t(0.9875, 12 df) / z(0.9875): thirteen t0 years are few blocks to draw from
MIN_GAP, MIN_HALF_GAP = 0.03, 0.015
MAX_UNKNOWN = 0.10
MIN_SCORED, MIN_SCORED_HALF, MIN_YEAR_EVENTS, MIN_YEARS, MIN_STOCKS, MIN_FIRST_TRAIN = 6_000, 1_500, 100, 10, 300, 1_500
MIN_PICKED, MIN_PICKED_HALF, MIN_PICKED_EACH = 1_500, 400, 300
PICK_SHARE = (0.15, 0.60)


class CannotLearn(ValueError):
    """The training events of a year cannot give cut points, a model or a line; the comparison is undeterminable."""


_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]
_Ints = NDArray[np.int64]


def ruler_columns(name: str) -> tuple[str, ...]:
    """The cell columns of a ruler, or of both together."""
    return RULERS["price"] + RULERS["volume"] if name == BOTH else RULERS[name]


# --- cells and the additive model (M3, M4) ---------------------------------------------------------------------------


def quintile_edges(values: ArrayLike) -> _Floats:
    """The distinct 20/40/60/80% points; a constant column gives one edge and so one cell."""
    x = np.asarray(values, dtype=np.float64)
    if not len(x) or not np.isfinite(x).all():
        raise CannotLearn("quintiles need known values")
    return np.unique(np.quantile(x, [0.2, 0.4, 0.6, 0.8])).astype(np.float64)


def cells(values: ArrayLike, edges: _Floats) -> _Ints:
    """Cell 0..4 of each value: a value equal to an edge belongs to the cell above it, equal values share a cell."""
    return np.searchsorted(edges, np.asarray(values, dtype=np.float64), side="right").astype(np.int64)


def _dummies(codes: _Ints, widths: Sequence[int]) -> _Floats:
    """Intercept and one 0/1 column per cell of every input; nothing is crossed."""
    if codes.ndim != 2 or codes.shape[1] != len(widths) or (codes < 0).any() or (codes >= np.asarray(widths)).any():
        raise ValueError("every input needs a cell inside its width")
    starts = 1 + np.concatenate(([0], np.cumsum(widths)[:-1])).astype(np.int64)
    out = np.zeros((len(codes), 1 + int(sum(widths))))
    out[:, 0] = 1.0
    out[np.arange(len(codes))[:, None], starts + codes] = 1.0
    return out


def _sigmoid(v: _Floats) -> _Floats:
    return 1.0 / (1.0 + np.exp(-np.clip(v, -500, 500)))


def fit_additive(x: _Floats, y: _Floats, ridge: _Floats, tol: float = 1e-6, max_iter: int = 50) -> _Floats:
    """Ridge logistic coefficients of the dummy matrix `x` (column 0 is the unpenalised intercept), by Newton steps.

    Every cell keeps its own column: the penalty makes the split between cells unique, and a cell that the training
    years never saw stays at 0, the average. A last step under `tol` leaves an error of about its square.
    """
    share = float(np.mean(y)) if len(y) else math.nan
    if not 0 < share < 1:
        raise CannotLearn("a fit needs both outcomes")
    coef = np.zeros(x.shape[1])
    coef[0] = math.log(share / (1 - share))
    for _ in range(max_iter):
        p = _sigmoid(x @ coef)
        root = x * np.sqrt(p * (1 - p))[:, None]
        hessian = root.T @ root + np.diag(ridge)
        step = np.linalg.solve(hessian, x.T @ (y - p) - ridge * coef)
        coef = coef + step
        if np.abs(step).max() < tol:
            return coef
    raise CannotLearn("the additive fit did not converge")


def top_third_line(scores: ArrayLike) -> float:
    """The line above which at most a third of `scores` lie; events are picked only when strictly above it.

    A tie at the line is left out as a whole, so equal scores are never split by row order.
    """
    s = np.sort(np.asarray(scores, dtype=np.float64))[::-1]
    if not len(s) or not np.isfinite(s).all():
        raise CannotLearn("the line needs known scores")
    return float(s[len(s) // 3])


@dataclass(frozen=True)
class YearFit:
    """What one scored year was built on, for the report."""

    year: int
    train_events: int
    train_decided: int
    lines: Mapping[str, float]


def walk_forward(
    events: pd.DataFrame,
    first_session: Mapping[int, int],
    rulers: Sequence[str] = tuple(RULERS),
    *,
    years: Sequence[int] = range(FIRST_SCORED, LAST_SCORED + 1),
    undecided_as_down: bool = False,
    ridge: float = RIDGE,
) -> tuple[pd.DataFrame, list[YearFit]]:
    """Per scored event: `p_base`, `score_<ruler>`, `pick_<ruler>`, and the baseline's own `pick_base` (M3-M5).

    `first_session[Y]` is the calendar index of Y's first session. Training rows of Y are the events with
    `t0 + 120 < first_session[Y]`, whether or not they were decided early. Cut points and lines use all of them;
    the models learn from the decided ones (`undecided_as_down`: from the known ones, undecided as "not up").
    """
    t0, kind = events["t0"].to_numpy(dtype=np.int64), events["kind"].to_numpy(dtype=np.int64)
    year = events["year"].to_numpy(dtype=np.int64)
    base = events[list(BASELINE)].to_numpy(dtype=np.float64)
    own = {r: events[list(ruler_columns(r))].to_numpy(dtype=np.int64) for r in rulers}
    if not np.isfinite(base).all() or any((codes < 0).any() for codes in own.values()):
        raise ValueError("the common sample holds only events whose inputs are all known")
    learn = np.isin(kind, (UP, DOWN, UNDECIDED) if undecided_as_down else (UP, DOWN))
    y = (kind == UP).astype(np.float64)
    values: dict[str, _Floats] = {name: np.full(len(events), np.nan) for name in ("p_base", *(f"score_{r}" for r in ("base", *rulers)))}
    picks: dict[str, _Bools] = {r: np.zeros(len(events), dtype=bool) for r in ("base", *rulers)}
    fits: list[YearFit] = []
    for scored in years:
        train, now = np.flatnonzero(t0 + HORIZON < first_session[scored]), np.flatnonzero(year == scored)
        if not len(now):
            continue
        rows = np.concatenate([train, now])
        n = len(train)
        codes = np.column_stack([cells(base[rows, j], quintile_edges(base[train, j])) for j in range(len(BASELINE))])
        teach = np.flatnonzero(learn[train])
        x = _dummies(codes, (FIVE,) * len(BASELINE))
        penalty = np.r_[0.0, np.full(x.shape[1] - 1, ridge)]
        p_base = _sigmoid(x @ fit_additive(x[teach], y[train][teach], penalty))
        scores = {"base": np.round(p_base, SCORE_DECIMALS)}
        for r in rulers:
            extra = _dummies(own[r][rows], RULER_WIDTHS * (own[r].shape[1] // len(RULER_WIDTHS)))[:, 1:]
            wide = np.column_stack([x, extra])
            coef = fit_additive(wide[teach], y[train][teach], np.r_[penalty, np.full(extra.shape[1], ridge)])
            scores[r] = np.round(_sigmoid(wide @ coef) - p_base, SCORE_DECIMALS)
        lines = {r: top_third_line(s[:n]) for r, s in scores.items()}
        values["p_base"][now] = p_base[n:]
        for r, s in scores.items():
            values[f"score_{r}"][now] = s[n:]
            picks[r][now] = s[n:] > lines[r]
        fits.append(YearFit(int(scored), n, len(teach), lines))
    return pd.DataFrame({**values, **{f"pick_{r}": p for r, p in picks.items()}}, index=events.index), fits


# --- the comparison: picked against all, same month (M6, M7) ------------------------------------------------------------


def gap(month: ArrayLike, pick: ArrayLike, value: ArrayLike, weight: ArrayLike | None = None) -> float:
    """Mean `value` of the picked minus that of all events of the same month, months weighted by their picked events.

    `value` is y - p_base (the added gap) or y (the raw gap), NaN for an event that does not enter (undecided or
    unknown). Months without a pick have no weight; a month whose events were all picked counts as no difference.
    Written literally; `gap_draws` is the fast form of the same sum.
    """
    m, k, v = np.asarray(month), np.asarray(pick, dtype=bool), np.asarray(value, dtype=np.float64)
    w = np.isfinite(v) * (np.ones(len(v)) if weight is None else np.asarray(weight, dtype=np.float64))
    v = np.where(np.isfinite(v), v, 0.0)
    total = mass = 0.0
    for one in np.unique(m):
        every, chosen = m == one, (m == one) & k
        if w[chosen].sum() <= 0:
            continue
        total += w[chosen].sum() * (np.average(v[chosen], weights=w[chosen]) - np.average(v[every], weights=w[every]))
        mass += w[chosen].sum()
    return total / mass if mass > 0 else math.nan


@dataclass(frozen=True, eq=False)
class _Table:
    """Picked and all counts and sums by stock and month; everything a round needs."""

    picked_n: _Floats
    picked_sum: _Floats
    all_n: _Floats
    all_sum: _Floats
    month_year: _Ints
    stocks: int
    years: int


def _table(events: pd.DataFrame, pick: _Bools, value: _Floats, codes: _Ints, stocks: int, year_values: _Ints) -> _Table:
    months, month = np.unique(events["month"].to_numpy(dtype=np.int64), return_inverse=True)
    flat = codes * len(months) + month
    size = stocks * len(months)
    enters = np.isfinite(value)
    value = np.where(enters, value, 0.0)

    def by(w: _Floats) -> _Floats:
        return np.bincount(flat, weights=w, minlength=size).astype(np.float64).reshape(stocks, len(months))

    return _Table(
        by((pick & enters).astype(float)),
        by(pick * value),
        by(enters.astype(float)),
        by(value),
        np.searchsorted(year_values, months // 100),
        stocks,
        len(year_values),
    )


def gap_draws(
    events: pd.DataFrame, picks: Mapping[str, _Bools], values: Mapping[str, _Floats], rounds: int = ROUNDS, seed: int = SEED, chunk: int = 500
) -> dict[str, _Floats]:
    """`gap` in every round of the stock x year resampling (M7), one entry per key of `picks`; the lists stay fixed.

    Stocks and t0 years of the whole common sample passed in are drawn with replacement; an event weighs (times its
    stock was drawn) x (times its year was drawn). All keys see the same draws; `values` are those of `gap`.
    """
    stock_values, codes = np.unique(events["code"].astype(str).to_numpy(), return_inverse=True)
    year_values = np.unique(events["month"].to_numpy(dtype=np.int64) // 100)
    tables = {
        k: _table(events, np.asarray(picks[k], dtype=bool), np.asarray(values[k], dtype=np.float64), codes, len(stock_values), year_values) for k in picks
    }
    rng = np.random.default_rng(seed)
    out = {k: np.full(rounds, np.nan) for k in picks}
    for start in range(0, rounds, chunk):
        size = min(chunk, rounds - start)
        stock_times = rng.multinomial(len(stock_values), np.full(len(stock_values), 1 / len(stock_values)), size=size).astype(np.float64)
        year_times = rng.multinomial(len(year_values), np.full(len(year_values), 1 / len(year_values)), size=size).astype(np.float64)
        means: dict[int, _Floats] = {}  # keys with the same `values` have the same "all events" side
        for k, t in tables.items():
            if (same := id(values[k])) not in means:
                everyone = stock_times @ t.all_n
                means[same] = np.divide(stock_times @ t.all_sum, everyone, out=np.zeros_like(everyone), where=everyone > 0)
            chosen, mean = stock_times @ t.picked_n, means[same]
            times = year_times[:, t.month_year]
            mass = (times * chosen).sum(axis=1)
            total = (times * (stock_times @ t.picked_sum - chosen * mean)).sum(axis=1)
            out[k][start : start + size] = np.divide(total, mass, out=np.full(size, np.nan), where=mass > 0)
    return out


def ranged(estimate: float, draws: ArrayLike, widen: float = WIDEN) -> Draws:
    """The 97.5% range and two-sided p after moving every round to `widen` times its distance from the estimate."""
    return interval_and_p(estimate + widen * (np.asarray(draws, dtype=np.float64) - estimate), LEVEL)


# --- before any gap: enough events, few enough unknown (M8) --------------------------------------------------------------


def _problems(checks: Mapping[str, tuple[float, float]]) -> list[str]:
    return [f"{name}: {have:g} < {need:g}" for name, (have, need) in checks.items() if not have >= need]


def size_problems(common: pd.DataFrame) -> list[str]:
    """What the common sample lacks before outcomes are read; the counts are an upper bound of the decided events."""
    year = common["year"].to_numpy(dtype=np.int64)
    scored = year >= FIRST_SCORED
    per_year = np.bincount(year[scored] - FIRST_SCORED) if scored.any() else np.zeros(1, dtype=np.int64)
    return _problems({
        "scored events": (int(scored.sum()), MIN_SCORED),
        f"scored events before {SPLIT_YEAR}": (int((scored & (year < SPLIT_YEAR)).sum()), MIN_SCORED_HALF),
        f"scored events from {SPLIT_YEAR}": (int((year >= SPLIT_YEAR).sum()), MIN_SCORED_HALF),
        f"years with {MIN_YEAR_EVENTS} scored events": (int((per_year >= MIN_YEAR_EVENTS).sum()), MIN_YEARS),
        "stocks": (int(common.loc[scored, "code"].nunique()), MIN_STOCKS),
        f"events before {FIRST_SCORED}": (int((year < FIRST_SCORED).sum()), MIN_FIRST_TRAIN),
    })


def picked_problems(events: pd.DataFrame, pick: _Bools) -> list[str]:
    """What one ruler's list lacks once outcomes are known; `events` are the scored ones, `pick` the ruler's list."""
    kind, year = events["kind"].to_numpy(), events["year"].to_numpy()
    decided = pick & np.isin(kind, (UP, DOWN))
    share = float(pick.mean()) if len(pick) else math.nan
    problems = _problems({
        "picked and decided": (int(decided.sum()), MIN_PICKED),
        f"picked and decided before {SPLIT_YEAR}": (int((decided & (year < SPLIT_YEAR)).sum()), MIN_PICKED_HALF),
        f"picked and decided from {SPLIT_YEAR}": (int((decided & (year >= SPLIT_YEAR)).sum()), MIN_PICKED_HALF),
        "picked and up": (int((pick & (kind == UP)).sum()), MIN_PICKED_EACH),
        "picked and down": (int((pick & (kind == DOWN)).sum()), MIN_PICKED_EACH),
    })
    if not PICK_SHARE[0] <= share <= PICK_SHARE[1]:
        problems.append(f"picked share {share:.3f} outside {PICK_SHARE[0]:g}..{PICK_SHARE[1]:g}")
    return problems


def unknown_groups(events: pd.DataFrame, rulers: Sequence[str] = tuple(RULERS), lists: pd.DataFrame | None = None) -> dict[str, dict[str, Any]]:
    """Events, unknown outcomes and their share in every group of M8; never how the known ones ended.

    Without `lists`, the groups that no outcome helped to form: they are looked at before anything is learned. With
    what `walk_forward` made of `events`, the picked groups. Each group keeps all its events in the denominator,
    unknown ones included. A group without events has no share and stops nothing: an empty list is caught by
    `picked_problems`, for its own ruler only.
    """
    scored = events["year"].to_numpy() >= FIRST_SCORED
    unknown = events["kind"].to_numpy() == UNKNOWN
    groups: dict[str, _Bools] = {}
    if lists is None:
        groups = {"common": scored, "common before scoring": ~scored}
        for r in rulers:
            on = events[RULERS[r][2]].to_numpy()
            groups |= {f"on:{r}": scored & (on == 1), f"off:{r}": scored & (on == 0)}
    else:
        groups = {f"picked:{r}": scored & lists[f"pick_{r}"].to_numpy(dtype=bool) for r in rulers}
    out: dict[str, dict[str, Any]] = {}
    for name, rows in groups.items():
        n, lost = int(rows.sum()), int((rows & unknown).sum())
        share = lost / n if n else math.nan
        out[name] = {"events": n, "unknown": lost, "share": share, "passes": lost <= MAX_UNKNOWN * n}
    return out


# --- verdicts and headline (M9) ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reading:
    """One ruler's answer: undeterminable, helpful, excluded or uncertain, with every number behind it.

    `why` says what an undeterminable or uncertain answer is missing.
    """

    verdict: str
    why: tuple[str, ...] = ()
    estimate: float = math.nan
    low: float = math.nan
    high: float = math.nan
    p: float = 1.0
    early: float = math.nan
    late: float = math.nan


def verdict(estimate: float, draws: Draws, rejected: bool, early: float, late: float) -> Reading:
    """M9's table read from the top for a ruler that could be judged."""
    numbers = {"estimate": estimate, "low": draws.low, "high": draws.high, "p": draws.p, "early": early, "late": late}
    if not all(math.isfinite(v) for v in (estimate, early, late)) or not draws.enough:
        return Reading("undeterminable", ("not estimable",), **numbers)
    halves = min(early, late) >= MIN_HALF_GAP
    if rejected and estimate >= MIN_GAP and halves:
        return Reading("helpful", (), **numbers)
    if draws.high < MIN_GAP:
        return Reading("excluded", (), **numbers)
    why = [] if rejected else ["range includes no difference"]
    why += [] if estimate >= MIN_GAP else ["estimate under the 3 points, range reaches them"]
    why += [] if halves else ["halves disagree"]
    return Reading("uncertain", tuple(why), **numbers)


def judge(
    events: pd.DataFrame,
    picks: Mapping[str, _Bools],
    values: Mapping[str, _Floats],
    closed: Mapping[str, Sequence[str]],
    *,
    rounds: int = ROUNDS,
    seed: int = SEED,
) -> dict[str, Reading]:
    """Both main comparisons with Holm over two; a closed ruler is never estimated and enters Holm with p = 1."""
    if set(picks) | set(closed) != set(RULERS) or set(picks) & set(closed):
        raise ValueError("each ruler is either open or closed")
    month, year = events["month"].to_numpy(dtype=np.int64), events["year"].to_numpy(dtype=np.int64)
    early = year < SPLIT_YEAR
    draws = gap_draws(events, picks, values, rounds, seed) if picks else {}
    found = {r: gap(month, picks[r], values[r]) for r in picks}
    ranges = {r: ranged(found[r], draws[r]) for r in picks}
    rejected = dict(zip(RULERS, holm([ranges[r].p if r in ranges else 1.0 for r in RULERS]), strict=True))
    out: dict[str, Reading] = {}
    for r in RULERS:
        if r in closed:
            out[r] = Reading("undeterminable", tuple(closed[r]) or ("closed",))
            continue
        halves = (gap(month[rows], picks[r][rows], values[r][rows]) for rows in (early, ~early))
        out[r] = verdict(found[r], ranges[r], rejected[r], *halves)
    return out


SENTENCES = ("full", "direction_only", "increment_only")  # strongest first


def headline(main: Mapping[str, Reading], raw: Mapping[str, float], up_or_not: Mapping[str, Reading]) -> dict[str, Any]:
    """The draft's five headlines: which one, which ruler carries it, and each ruler's own sentence.

    `raw` is the gap without the baseline taken off, `up_or_not` the same lists judged with undecided counted as not up; it is needed only when a ruler helps.
    """
    sentence = {
        r: "increment_only" if not raw[r] > 0 else "full" if up_or_not[r].verdict == "helpful" else "direction_only"
        for r in RULERS if main[r].verdict == "helpful"
    }  # fmt: skip
    if sentence:
        best = min(sentence.values(), key=SENTENCES.index)
        return {"headline": best, "rulers": [r for r in RULERS if sentence.get(r) == best], "sentences": sentence}
    shape = "not_supported" if all(main[r].verdict == "excluded" for r in RULERS) else "undetermined"
    return {"headline": shape, "rulers": [], "sentences": {}}


def compare(
    events: pd.DataFrame, first_session: Mapping[int, int], closed: Mapping[str, Sequence[str]] | None = None, *, rounds: int = ROUNDS, seed: int = SEED
) -> dict[str, Any]:
    """The registered comparison from the common sample with its outcomes: gates first, then gaps, then the headline.

    `closed` names the rulers the counts closed. The fixed groups' unknown shares come before anything is learned, the
    picked groups' before anything is estimated. A stop returns the shares seen so far and `stopped`, the reasons, and
    nothing else: no list, no model, no count of how the known events ended.
    """
    shut = {r: tuple(why) for r, why in (closed or {}).items()}
    open_ = tuple(r for r in RULERS if r not in shut)
    unknown = unknown_groups(events, open_)

    def stop(*why: str) -> dict[str, Any]:
        return {"unknown": unknown, "stopped": list(why)}

    if not open_:
        return stop("the counts closed both rulers")
    if over := [name for name, group in unknown.items() if not group["passes"]]:
        return stop(*over)
    try:
        lists, fits = walk_forward(events, first_session, open_)
        # the baseline that learned "up or not up", for the same lists judged with undecided counted as "not up"
        again, _ = walk_forward(events, first_session, (), undecided_as_down=True)
    except CannotLearn:
        return stop("the training events of a scored year cannot teach the models")
    unknown |= unknown_groups(events, open_, lists)
    if over := [name for name, group in unknown.items() if not group["passes"]]:
        return stop(*over)
    scored = events["year"].to_numpy() >= FIRST_SCORED
    now, own = events.loc[scored], lists.loc[scored]
    picks = {r: own[f"pick_{r}"].to_numpy(dtype=bool) for r in open_}
    for r in open_:
        if problems := picked_problems(now, picks[r]):
            shut[r] = tuple(problems)
            del picks[r]
    kind = now["kind"].to_numpy()
    direction = np.where(kind == UP, 1.0, np.where(kind == DOWN, 0.0, np.nan))
    added = direction - own["p_base"].to_numpy(dtype=np.float64)
    main = judge(now, picks, {r: added for r in picks}, shut, rounds=rounds, seed=seed)
    reached = np.where(kind == UNKNOWN, np.nan, (kind == UP).astype(np.float64))
    second = reached - again.loc[scored, "p_base"].to_numpy(dtype=np.float64)
    # only a helpful ruler's sentence depends on this reading; None says that it was not worked out
    helped = any(main[r].verdict == "helpful" for r in RULERS)
    up_or_not = judge(now, picks, {r: second for r in picks}, shut, rounds=rounds, seed=seed) if helped else None
    month = now["month"].to_numpy(dtype=np.int64)
    raw = {r: gap(month, picks[r], direction) if r in picks else math.nan for r in RULERS}
    return {
        "unknown": unknown,
        "stopped": [],
        "fits": fits,
        "lists": lists,
        "main": main,
        "raw": raw,
        "up_or_not": up_or_not,
        **headline(main, raw, up_or_not or {}),
    }


def refit_draws(
    events: pd.DataFrame, first_session: Mapping[int, int], rulers: Sequence[str], rounds: int = REFIT_ROUNDS, seed: int = SEED
) -> dict[str, _Floats]:
    """Sensitivity: the gap when each round draws stocks only and learns lines, models and lists again (M10)."""
    codes, stock = np.unique(events["code"].astype(str).to_numpy(), return_inverse=True)
    rows_of = np.split(np.argsort(stock, kind="stable"), np.cumsum(np.bincount(stock))[:-1])
    rng = np.random.default_rng(seed)
    out = {r: np.full(rounds, np.nan) for r in rulers}
    for i in range(rounds):
        drawn = events.iloc[np.concatenate([rows_of[k] for k in rng.integers(0, len(codes), len(codes))])]
        try:
            lists, _ = walk_forward(drawn, first_session, rulers)
        except CannotLearn:  # this round stays NaN
            continue
        now = drawn["year"].to_numpy() >= FIRST_SCORED
        kind = drawn["kind"].to_numpy()[now]
        added = np.where(kind == UP, 1.0, np.where(kind == DOWN, 0.0, np.nan)) - lists["p_base"].to_numpy()[now]
        for r in rulers:
            out[r][i] = gap(drawn["month"].to_numpy()[now], lists[f"pick_{r}"].to_numpy()[now], added)
    return out
