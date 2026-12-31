"""WP2 of the Lei bottom study: what is labelled, which comparisons run, and the registered families put together.

Mission `tasks/20261223-lei-bottom-patterns/mission.md`, V0 gates 2 and 3, V3-V7. Formulas live elsewhere (labels in
`lei_bottom_outcomes_v1`, estimates and verdicts in `lei_bottom_scoring_v1`); this module fixes the order and the list:

- `combine`, `prior_gates`, `open_tables`, `wanted_days`: WP1's and D1's saved tables, without what the counts already
  closed (D1 included), and every stock-day that needs a label. Nothing here reads a price.
- `stock_outcomes`: one stock's labels, plus failure and trade of its main events, in one read of the prices.
- `score`, `assemble`: every name of `JOBS`, asked of `may_compare` first; a missing or extra name is an error, so
  P1, P2 and every family member are always there, closed ones as placeholders with p = 1.
- `pretend`: random outcomes on the real tables, drawn without a price, to time and rehearse the whole scoring.
"""

from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from multiprocessing import get_context
from typing import Any, NamedTuple

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core import lei_bottom_counts_v1 as wp1
from research_core import lei_bottom_outcomes_v1 as outcomes
from research_core import lei_bottom_scoring_v1 as sc
from research_core import lei_bottom_v1 as lei
from research_core import ma_bull_terrain_v1 as mbt
from research_core import technical_daily_v1 as tech
from research_core.lei_bottom_run_v1 import OutcomePermit
from research_core.ma_bull_terrain_counts_v1 import prepared_valid
from research_core.ma_bull_terrain_wp2_v1 import day_status
from research_core.pattern_scan_inputs_v1 import daily_qualification

DEFINITION_ID = f"{lei.DEFINITION_ID}/wp2"
MAIN = outcomes.MAIN
LEG_ONLY = outcomes.LEG_ONLY
OWN_PAIR_ITEMS = ("S7", "S8", "S10")  # sensitivities with their own controls; the others use the main pairs
SENSITIVITIES = (*sc.MAIN_PAIR_ITEMS[:6], "S7", "S8", "S9", "S10", "S11")
A_FAMILY = tuple(wp1.VARIANTS)
O_FAMILY = tuple(f"{ruler}:{main}" for ruler in ("O20", "OMA") for main in MAIN)
I_FAMILY = tuple(f"{condition}:{main}" for condition in outcomes.CELL_CONDITIONS for main in MAIN)
JOBS = (*MAIN, *(f"{item}:{main}" for item in OWN_PAIR_ITEMS for main in MAIN), *A_FAMILY, *O_FAMILY, *I_FAMILY, LEG_ONLY,
        *(f"describe:{main}" for main in MAIN))  # fmt: skip
MATCHINGS = (*(m.name for m in wp1.matchings()), LEG_ONLY)
FAILURE_WINDOWS = (lei.SHORT_HORIZON, lei.HORIZON)
# V7: which reference prices are followed, and whether by the day's Low (intraday) or its Close.
FAILURE_RULES = {
    "P1": (("failure_price", "Low"), ("failure_price", "Close")),
    "P2": (("failure_price", "Low"), ("failure_price", "Close"), ("lower_price", "Low"), ("lower_price", "Close"), ("neckline", "Close")),
}

_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]


# --- the saved tables, before any outcome -----------------------------------------------------------------------------


class Tables(NamedTuple):
    events: pd.DataFrame
    status: pd.DataFrame
    pairs: pd.DataFrame


def combine(saved: Tables, leg_only: Tables) -> Tables:
    """WP1's three tables with D1's below them; D1 keeps its own name, events and pairs, so P1 is not touched."""
    if (
        set(leg_only.events["comparison"]) - {LEG_ONLY}
        or any(set(t["matching"]) - {LEG_ONLY} for t in leg_only[1:])
        or LEG_ONLY in set(saved.status["matching"])
    ):
        raise ValueError("D1's tables may hold D1 only, and WP1's none of it")
    both = Tables(*(pd.concat([a, b], ignore_index=True) if len(b) else a for a, b in zip(saved, leg_only, strict=True)))
    if not both.events["event_id"].is_unique:
        raise ValueError("D1 reuses an event_id of WP1")
    if unexpected := set(both.status["matching"]) - set(MATCHINGS):
        raise ValueError(f"unregistered matchings {sorted(unexpected)}")
    return both


@dataclass(frozen=True)
class Prior:
    """What the counts said about one matching or I-family cell, before any outcome."""

    comparability: str  # V2
    known: bool  # shape and inputs of its comparison are within V5's 10%
    enough: bool = True  # both sides, and both halves, reach V4's minimum for WP1
    condition: bool = True  # I family: the condition itself is unknown on at most 10% of the pattern's events


def prior_gates(wp1_counts: Mapping[str, Any], d1_counts: Mapping[str, Any], events: pd.DataFrame) -> dict[str, Prior]:
    """The answers WP1, D1 and WP1's events gave before any outcome, by the names `may_compare` uses."""

    def enough(record: Mapping[str, Any]) -> bool:
        return bool(record["event"]["enough"] and record["control"]["enough"])

    passed = {name: not wp1_counts["unknown"][name]["over_limit"] for name in wp1.COMPARISONS}
    quality = wp1_counts["matchings"]
    out = {m.name: Prior(quality[m.name]["comparability"], passed[m.comparison], enough(quality[m.name])) for m in wp1.matchings()}
    conditions = outcomes.condition_gates(events)
    for item in I_FAMILY:
        for value in (1, 0):
            cell = wp1_counts["conditions"][item][str(value)]
            out[f"{item}={value}"] = Prior(cell["comparability"], passed[item.partition(":")[2]], enough(cell), bool(conditions[item]["passes"]))
    d1 = d1_counts["matching"]
    out[LEG_ONLY] = Prior(d1["comparability"], not d1_counts["unknown"]["over_limit"], enough(d1))
    return out


def main_stops(wp1_counts: Mapping[str, Any], prior: Mapping[str, Prior]) -> dict[str, list[str]]:
    """Why a main comparison may not go on to WP2: WP1's own stop flags, and the same facts read again. Empty when both are clear."""
    out = {}
    for name in MAIN:
        flags = wp1_counts["stop_before_wp2"][name]
        reasons = [*(f"stop_before_wp2.{key}" for key, up in flags.items() if up is not False), *closed_by_counts(prior, name)]
        if reasons or not flags:
            out[name] = reasons or ["stop_before_wp2 is empty"]
    return out


def closed_by_counts(prior: Mapping[str, Prior], name: str) -> list[str]:
    """Why WP1 or the D1 counts already closed `name` of `JOBS` or `MATCHINGS`; empty when it goes on to the first step."""
    prefix, _, main = name.partition(":")
    if name in I_FAMILY:
        gates = [prior[f"{name}={value}"] for value in (1, 0)]
    else:
        gates = [prior[main if prefix in ("O20", "OMA", "describe") else name]]
    reasons = sc.closed_reasons([g.comparability for g in gates], [g.known for g in gates], all(g.condition for g in gates))
    return [*reasons, *([] if all(g.enough for g in gates) else ["below_minimum"])]


def open_matchings(prior: Mapping[str, Prior]) -> tuple[str, ...]:
    return tuple(name for name in MATCHINGS if not closed_by_counts(prior, name))


def open_tables(tables: Tables, prior: Mapping[str, Prior]) -> Tables:
    """The tables without the pairs the counts closed: nothing of them is labelled, so no outcome of theirs is ever read.

    Every event stays, because the I family's condition gate counts all events after the cooldown.
    """
    keep = open_matchings(prior)
    return Tables(tables.events, *(t.loc[t["matching"].isin(keep)].reset_index(drop=True) for t in (tables.status, tables.pairs)))


def main_events(tables: Tables) -> pd.DataFrame:
    """The matched events of P1 and P2: the ones V7 follows."""
    own = tables.status.loc[tables.status["matching"].isin(MAIN) & tables.status["status"].eq("matched"), "event_id"]
    return tables.events.loc[tables.events["event_id"].isin(own)]


def wanted_days(tables: Tables) -> pd.DataFrame:
    """Every distinct stock-day of a matched event or a control, with the ATR14 it was matched with."""
    matched = tables.status.loc[tables.status["status"].eq("matched"), "event_id"]
    events = tables.events.loc[tables.events["event_id"].isin(matched), ["code", "t0", "atr0"]].rename(columns={"t0": "t"})
    days: pd.DataFrame = pd.concat([events, tables.pairs.loc[:, ["code", "t", "atr0"]]], ignore_index=True).drop_duplicates()
    if days.duplicated(subset=["code", "t"]).any():
        raise ValueError("one stock-day has two ATR14 values")
    return days.sort_values(by=["code", "t"], kind="stable").reset_index(drop=True)


# --- one stock: the only place that reads prices after t0 ----------------------------------------------------------------


def bench_opens(reference: pd.DataFrame) -> tuple[_Floats, _Bools]:
    """0050's open and the days it can be used."""
    opening = reference["Open"].to_numpy(dtype=np.float64, na_value=np.nan)
    return opening, reference["Quality"].eq(True).fillna(False).to_numpy(dtype=bool) & np.isfinite(opening) & (opening > 0)


def stock_outcomes(
    permit: OutcomePermit, code: str, reference: pd.DataFrame, days: pd.DataFrame, events: pd.DataFrame, bench: tuple[_Floats, _Bools], last: int
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(labels of every wanted day, failure and trade of every main event) of one stock.

    ATR14 is computed again from the same generation and must equal the saved one on every day: otherwise these are not
    WP1's prices, and nothing is labelled.
    """
    if not isinstance(permit, OutcomePermit):
        raise PermissionError("outcomes stay closed until open_outcomes() has checked the exposure event")
    masked, _ = prepared_valid(reference)
    o, h, low, c = (masked[name].to_numpy(dtype=np.float64, na_value=np.nan) for name in ("Open", "High", "Low", "Close"))
    bars = mbt.Bars(o, h, low, c, day_status(reference, masked))
    daily, _ = tech.compute_technical(code, masked)
    atr = daily["ATR14"].to_numpy(dtype=np.float64, na_value=np.nan)
    t = days["t"].to_numpy(dtype=np.int64)
    if not np.array_equal(atr[t], days["atr0"].to_numpy(dtype=np.float64)) or not bars.valid[t].all():
        raise AssertionError(f"{code}: ATR14 or a valid day differs from WP1's; stop, these are not WP1's inputs")
    labels = outcomes.label_stock(permit, code, bars, zip(t.tolist(), days["atr0"].tolist(), strict=True), last)
    turnover = daily_qualification(masked, ordinary_reference=True)["prior20_raw_turnover_thousand_twd"].to_numpy(dtype=np.float64, na_value=np.nan) * 1000.0
    return labels, event_side(bars, events.assign(turnover20=turnover[events["t0"].to_numpy(dtype=np.int64)]), bench, last)


TRADE_FIELDS = tuple(lei.Trade.__dataclass_fields__)


def failure_columns(main: str) -> list[tuple[str, str, int]]:
    return [(price, by, sessions) for price, by in FAILURE_RULES[main] for sessions in FAILURE_WINDOWS]


def event_side(bars: mbt.Bars, events: pd.DataFrame, bench: tuple[_Floats, _Bools], last: int) -> pd.DataFrame:
    """V7 per main event: first failure under every rule of its pattern, and the one trade with the main failure price."""
    prices = {"Low": bars.low, "Close": bars.close}
    names = [f"{price}|{by}|{n}" for price, by, n in failure_columns("P2")]  # P1's are among them
    rows: list[dict[str, Any]] = []
    for e in events.to_dict("records"):
        t0, own = int(e["t0"]), str(e["comparison"])
        row: dict[str, Any] = {"event_id": e["event_id"], "comparison": own, "code": e["code"], "year": e["year"], "t0": t0, "turnover20": e["turnover20"]}
        row |= {f"{name}|{part}": empty for name in names for part, empty in (("state", ""), ("days", -1))}
        if missing := [price for price, _, _ in failure_columns(own) if not np.isfinite(e[price])]:
            raise ValueError(f"{e['code']} t0={t0}: no {missing}, so failure cannot be judged")
        for price, by, n in failure_columns(own):
            found = lei.first_failure(prices[by], bars.valid, t0, float(e[price]), n)
            row[f"{price}|{by}|{n}|state"] = found.state
            row[f"{price}|{by}|{n}|days"] = -1 if found.day is None else found.day - t0
        trade = asdict(lei.trade(bars, t0, float(e["atr0"]), float(e["failure_price"]), last, *bench))
        rows.append(row | {k: -1 if v is None and k in ("entry", "exit", "holding") else "" if v is None else v for k, v in trade.items()})
    columns = ["event_id", "comparison", "code", "year", "t0", "turnover20", *(f"{n}|{p}" for n in names for p in ("state", "days")), *TRADE_FIELDS]
    return pd.DataFrame(rows, columns=pd.Index(columns))


# --- scoring -------------------------------------------------------------------------------------------------------------------


class Inputs(NamedTuple):
    tables: Tables
    labels: pd.DataFrame
    side: pd.DataFrame
    step: Mapping[str, Any]  # `first_step`
    prior: Mapping[str, Prior]
    record: str | None = None  # the review link of a checked independence record


def _open(x: Inputs, name: str, prior: str | None = None) -> dict[str, Any]:
    """What `evaluate` asks for: the comparability of the pairs and every unknown gate of `name`."""
    before = x.prior[prior or name]
    return {"comparability": before.comparability, "unknown_passes": before.known and outcomes.may_compare(x.step, name, x.record)}


def _attached(x: Inputs, matching: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    return outcomes.attach(x.labels, x.tables.events, x.tables.pairs, x.tables.status, matching)


def _with_kind(frames: tuple[pd.DataFrame, pd.DataFrame], column: str) -> sc.Sample:
    events, pairs = (f.assign(kind=f[column]) for f in frames)
    return sc.Sample.build(events, pairs)


def score(x: Inputs, job: str, rounds: int = sc.ROUNDS) -> Any:
    """One name of `JOBS`, before the Holm of its family. What the counts closed is answered without looking at a label."""
    if job not in JOBS:
        raise KeyError(job)
    prefix, _, main = job.partition(":")
    if reasons := closed_by_counts(x.prior, job):
        placeholder = sc.placeholder(reasons)
        if job in MAIN:
            return {"main": placeholder, "sensitivities": {name: dict(placeholder) for name in sc.MAIN_PAIR_ITEMS}}
        return {"closed": reasons} if prefix == "describe" else {"descriptive_only": True, "closed": reasons} if job == LEG_ONLY else placeholder
    if prefix == "describe":
        return describe_main(x, main, rounds)
    if job in MAIN:
        frames = _attached(x, job)
        gate = _open(x, job)
        result = sc.evaluate(sc.Sample.build(*frames), sc.difference(sc.DECIDED), **gate, rounds=rounds, score=sc.DECIDED)
        return {"main": result, "sensitivities": sc.main_pair_sensitivities(*frames, **gate, rounds=rounds)}
    if job == LEG_ONLY:
        return sc.describe_only(sc.Sample.build(*_attached(x, job)), **_open(x, job), counts_enough=x.prior[job].enough, rounds=rounds)
    if prefix == "O20":
        return sc.evaluate(_with_kind(_attached(x, main), "kind20"), sc.difference(sc.DECIDED), **_open(x, job, main), rounds=rounds, score=sc.DECIDED)
    if prefix == "OMA":  # its own rule leaves nothing unknown, but it stands on the main pairs and their gate
        return sc.evaluate(_with_kind(_attached(x, main), "kind_oma"), sc.difference(sc.ALL_KNOWN), **_open(x, main), rounds=rounds, score=sc.ALL_KNOWN)
    if job in I_FAMILY:
        return _interaction(x, job, rounds)
    return sc.evaluate(sc.Sample.build(*_attached(x, job)), sc.difference(sc.DECIDED), **_open(x, job), rounds=rounds, score=sc.DECIDED)


def _interaction(x: Inputs, item: str, rounds: int) -> dict[str, Any]:
    condition, _, main = item.partition(":")
    events, pairs = _attached(x, item if outcomes.CELL_CONDITIONS[condition] else main)
    events = events.loc[events[condition].ge(0)]  # an event whose condition is unknown is in neither cell
    pairs = pairs.loc[pairs["event_id"].isin(events["event_id"])]
    condition_passes = bool(x.step["conditions"][item]["passes"])
    # asked apart from the condition, so a closed item says which of the two gates closed it
    apart = x._replace(step={**x.step, "conditions": {item: {"passes": True}}})
    cells = [_open(apart, f"{item}={value}") for value in (1, 0)]
    return sc.interaction(
        sc.Sample.build(events, pairs),
        events[condition].eq(1).to_numpy(dtype=bool),
        comparability=[c["comparability"] for c in cells],
        unknown_passes=[c["unknown_passes"] for c in cells],
        condition_passes=condition_passes,
        rounds=rounds,
    )


# --- descriptions (V3, V6, V7): only for a main comparison that is open -------------------------------------------------------------


def _quartiles(values: _Floats, weight: _Floats) -> dict[str, float]:
    ok = np.isfinite(values)
    total = float(weight.sum())
    return {
        **sc.weighted_quartiles(values[ok], weight[ok]),
        "mean": float(np.average(values[ok], weights=weight[ok])) if ok.any() else float("nan"),
        "known_share": float(weight[ok].sum()) / total if total > 0 else float("nan"),
    }


def _side(frame: pd.DataFrame, weight: _Floats) -> dict[str, Any]:
    kind, day = frame["kind"].to_numpy(dtype=np.int64), frame["day"].to_numpy(dtype=np.float64)
    return {
        "raw_shares": sc.raw_shares(kind, weight),
        "lower_line_at_or_below_zero": int(frame["lower_unreachable"].sum()),
        "sessions_to_line": {name: _quartiles(day[kind == code], weight[kind == code]) for name, code in (("up", lei.UP), ("down", lei.DOWN))},
        "later_return": {str(k): _quartiles(frame[f"ret{k}"].to_numpy(dtype=np.float64), weight) for k in (20, 60, 120)},
    }


def describe_main(x: Inputs, main: str, rounds: int) -> dict[str, Any]:
    """The descriptions V3, V6 and V7 promise for one main comparison; a closed one describes nothing."""
    if not _open(x, main)["unknown_passes"]:
        return {"closed": ["unknown_over_limit"]}
    events, pairs = _attached(x, main)
    weight = pairs["weight"].to_numpy(dtype=np.float64)
    flow = x.tables.status.loc[x.tables.status["matching"].eq(main), "status"].value_counts()
    out: dict[str, Any] = {"events_by_matching_status": {str(k): int(v) for k, v in flow.items()}}  # everything below is about the matched ones only
    out |= {"event": _side(events, np.ones(len(events))), "control": _side(pairs, weight)}
    # OMA apart for closes above and below the quarter line: below it the first day can already count as down
    above = events["sma60_gap"].ge(0)
    out["oma_by_quarter_line"] = {
        name: {"events": int(on.sum()), "event": sc.raw_shares(events.loc[on, "kind_oma"].to_numpy(dtype=np.int64)),
               "control": sc.raw_shares(pairs.loc[mine, "kind_oma"].to_numpy(dtype=np.int64), weight[mine])}
        for name, on in (("at_or_above", above), ("below", ~above))
        for mine in (pairs["event_id"].isin(events.loc[on, "event_id"]).to_numpy(dtype=bool),)
    }  # fmt: skip
    if main == "P1":
        groups = events["prior_sessions"].map(sc.prior_group)
        out["prior_length_groups"] = {
            str(g): {"events": len(own), "raw_shares": sc.raw_shares(own["kind"].to_numpy(dtype=np.int64))} for g, own in events.groupby(groups)
        }
    side = x.side.loc[x.side["comparison"].eq(main)]
    if set(side["event_id"]) != set(events["event_id"]) or len(side) != len(events):
        raise ValueError(f"{main}: failure and trade rows do not cover the matched events")
    out["failure"] = {}
    for price, by, n in failure_columns(main):
        state, days = side[f"{price}|{by}|{n}|state"], side[f"{price}|{by}|{n}|days"].to_numpy(dtype=np.float64)
        failed = state.eq("failed").to_numpy(dtype=bool)
        counts = {s: int(state.eq(s).sum()) for s in ("failed", "held", "unknown")}
        out["failure"][f"{price}|{by}|{n}"] = {**counts, "sessions_to_failure": _quartiles(days[failed], np.ones(int(failed.sum())))}
    liquid = side["turnover20"].ge(lei.LIQUID_TURNOVER)
    out["trades"] = {"all": sc.summarize_trades(side, rounds), "turnover_at_least_30m": sc.summarize_trades(side.loc[liquid], rounds)}
    return out


# --- all of it ----------------------------------------------------------------------------------------------------------------------


_SHARED: dict[str, Inputs] = {}


def _share(x: Inputs) -> None:
    _SHARED["inputs"] = x


def _shared_score(job: tuple[str, int]) -> Any:
    return score(_SHARED["inputs"], *job)


def score_all(x: Inputs, workers: int = 1, rounds: int = sc.ROUNDS) -> dict[str, Any]:
    """Every name of `JOBS`; the number of workers does not change a value."""
    if x.step["stop"] and not x.record:
        raise PermissionError(f"{x.step['stop']} is over the unknown limit: no difference may be computed before a reviewed record")
    if workers == 1:
        return {job: score(x, job, rounds) for job in JOBS}
    # spawn everywhere: the project computer has nothing else, so the tests run what it runs
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn"), initializer=_share, initargs=(x,)) as pool:
        return dict(zip(JOBS, pool.map(_shared_score, [(job, rounds) for job in JOBS]), strict=True))


def assemble(raw: Mapping[str, Any], step: Mapping[str, Any]) -> dict[str, Any]:
    """Holm within each registered family, the verdicts and the headline. Refuses anything but the full list."""
    if set(raw) != set(JOBS):
        raise ValueError(f"missing {sorted(set(JOBS) - set(raw))}, unregistered {sorted(set(raw) - set(JOBS))}")
    main = sc.judge({name: raw[name]["main"] for name in MAIN})
    sensitivities = {
        item: sc.judge({name: raw[f"{item}:{name}"] if item in OWN_PAIR_ITEMS else raw[name]["sensitivities"][item] for name in MAIN}) for item in SENSITIVITIES
    }
    return {
        "definition": DEFINITION_ID,
        "headline": sc.headline(main, sensitivities["S2"], sensitivities),
        "main": main,
        "sensitivities": sensitivities,
        "A": sc.judge({name: raw[name] for name in A_FAMILY}),
        "O": sc.judge({name: raw[name] for name in O_FAMILY}),
        "I": sc.judge_interactions({name: raw[name] for name in I_FAMILY}),
        LEG_ONLY: raw[LEG_ONLY],
        "describe": {name: raw[f"describe:{name}"] for name in MAIN},
        "conditions": step["conditions"],
    }


def pretend(tables: Tables, prior: Mapping[str, Prior], sessions: int, seed: int = 1) -> Inputs:
    """The real events and pairs with outcomes drawn at random: no price is read, so nothing here says how anything ended."""
    rng = np.random.default_rng(seed)
    tables = open_tables(tables, prior)
    days = wanted_days(tables)
    n = len(days)

    def kinds(unknown: float) -> NDArray[np.int64]:
        return rng.choice([lei.UP, lei.DOWN, lei.UNDECIDED, lei.UNKNOWN], n, p=[0.48 - unknown, 0.48, 0.04, unknown])

    labels: pd.DataFrame = days.loc[:, ["code", "t"]].assign(
        kind=kinds(0.02), reason="missing", day=rng.integers(1, lei.HORIZON + 1, n), kind_skip=kinds(0.0), full=rng.random(n) > 0.05,
        kind20=kinds(0.02), reason20="missing", kind_oma=kinds(0.0), lower_unreachable=False, ret20=rng.normal(0, 0.1, n), ret60=rng.normal(0, 0.2, n),
        ret120=rng.normal(0, 0.3, n),
    ).loc[:, list(outcomes.LABEL_COLUMNS)]  # fmt: skip
    close = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, sessions)))
    bars = mbt.Bars.from_arrays(close, close * 1.01, close * 0.99, close)
    events = main_events(tables)
    at = close[events["t0"].to_numpy(dtype=np.int64)]
    drawn = events.assign(atr0=0.02 * at, failure_price=0.95 * at, lower_price=0.93 * at, neckline=0.99 * at, turnover20=lei.LIQUID_TURNOVER)
    side = event_side(bars, drawn, (close, np.ones(sessions, dtype=bool)), sessions - 1)
    return Inputs(tables, labels, side, outcomes.first_step(labels, tables.events, tables.pairs, tables.status, open_matchings(prior)), prior)
