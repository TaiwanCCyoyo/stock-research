"""Which strong (CORE) purchases were made while their industry was strong together, or while 0050 was in an uptrend.

Registration `tasks/20261228-core-entry-conditions/mission.md` (`core-entry-conditions.v1`). The purchases are the
5,503 cooled CORE events `20261228-core-stop-net-return` counted and traded; nothing is bought or sold again here. This
module adds two things known at the close of t0 and says how many events each has. It reads no money.

- `hot`: `HOT` of `industry_breadth_v1`. Of the *other* eligible stocks of the industry whose rank is known (at least
  five), at least a quarter are in the market's top tenth by 120-day return. Ranks and peers come from every eligible
  stock of the day, never from the CORE events alone.
- `up`: `market_up` of `ma_bull_terrain_v1`. 0050 closes above its 200-day average.

Both are 1, 0 or -1 (cannot be told), with the reason. An event whose close at t0, or whose CORE state, is no longer what
the saved events say has both unknown: its saved result is kept, not replaced.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core import ma_bull_terrain_v1 as mbt
from research_core import momentum_only_v1 as mo
from research_core.core_stop_trades_v1 import CORE, fund_opens
from research_core.hhhl_variants_run import UNKNOWN_INDUSTRIES
from research_core.industry_breadth_v1 import IndustryDaily, industry_daily
from research_core.ma_bull_terrain_counts_v1 import stock_bars
from research_core.pattern_scan_daily_values_v1 import calculate_common_values
from research_core.pattern_scan_indicators_v1 import prepare_detector_frame
from research_core.pattern_scan_inputs_v1 import daily_qualification
from research_core.study_steps_v1 import RedoStep, Study

TASK_ID = "20261228-core-entry-conditions"
DEFINITION_ID = "core-entry-conditions.v1"
CUTOFF = "2026-10-12"
COMPARISON, SIDE = "purchases", "core"
CONDITIONS = ("hot", "up")
STATES = {"on": 1, "off": 0, "unknown": -1}
MIN_TRADES, MIN_STOCKS, MIN_YEARS = 300, 50, 5
MIN_MONTH_COVER = 0.5
MAX_UNKNOWN = 0.10
SAME_CLOSE = 1e-9  # relative: two generations may round the same price differently

_CONDITION = "research_core/core_entry_conditions_v1.py"
_PROGRAM = f"tasks/{TASK_ID}/run.py"
STUDY = Study(
    task=TASK_ID,
    definition=DEFINITION_ID,
    registration=f"tasks/{TASK_ID}/mission.md",
    counting=(
        _CONDITION,
        "research_core/industry_breadth_v1.py",
        "research_core/momentum_only_v1.py",
        "research_core/ma_bull_terrain_v1.py",
        "research_core/ma_bull_terrain_counts_v1.py",
        "research_core/core_stop_trades_v1.py",
        "research_core/core_stop_study_v1.py",
        "research_core/pattern_scan_conditions_v1.py",
        "research_core/pattern_scan_daily_values_v1.py",
        "research_core/pattern_scan_indicators_v1.py",
        "research_core/pattern_scan_inputs_v1.py",
        "research_core/hhhl_variants_daily.py",
        _PROGRAM,
    ),
    labelling=(),  # the outcomes are the finished study's own; none is made here
    programs=("research_core/core_entry_summary_v1.py", f"tasks/{TASK_ID}/what_would_show.py"),
    comparisons=(COMPARISON,),
    window={"start": "2011-01-03", "end": CUTOFF},
    cutoff=CUTOFF,
    sides=(SIDE,),
    unknown_limit=1.0,  # never used: too many unknown events change the headline (`core_entry_summary_v1`)
)

_Floats = NDArray[np.float64]
_Bools = NDArray[np.bool_]


# --- one stock ----------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class StockDays:
    """What the whole market's ranking needs of one stock, and how its saved events look in these prices."""

    code: str
    eligible: _Bools
    ret120: _Floats
    close0: _Floats  # at each saved event
    core: _Bools  # eligible and CORE at each saved event


def stock_days(code: str, reference: pd.DataFrame, t0: Sequence[int] | NDArray[np.int64]) -> StockDays:
    """PR61's own eligibility, 120-day return and CORE state; `reference` is one stock on the study calendar."""
    indicators, pivots = prepare_detector_frame(reference)
    eligible = daily_qualification(reference, ordinary_reference=True)["base_eligible"].to_numpy(dtype=bool)
    common = calculate_common_values(indicators, pivots)
    state = {a: mo._atom_state(*mo.ATOMS[a][:2], cast(pd.Series, common[mo.ATOMS[a][2]])) for a in CORE}  # noqa: SLF001 - its bins
    days = np.asarray(t0, dtype=np.int64)
    close = indicators["Close"].to_numpy(dtype=np.float64, na_value=np.nan)
    ret120 = common["ret120"].to_numpy(dtype=np.float64, na_value=np.nan)
    return StockDays(code, eligible, ret120, close[days], (mo.set_members(state, CORE) & eligible)[days])


# --- the whole market -----------------------------------------------------------------------------------------------------------


def industry_strength(stocks: Sequence[StockDays], calendar: pd.DatetimeIndex, industries: Mapping[str, str]) -> IndustryDaily:
    """`industry_breadth_v1` on every stock of the universe. Trading size is not part of this study, so it is left unknown."""
    codes = pd.Index([s.code for s in stocks])
    a4 = mo.h_states(cast("list[mo.StockDaily]", list(stocks)))  # it reads `eligible` and `ret120` only
    eligible = pd.DataFrame(np.column_stack([s.eligible for s in stocks]), index=calendar, columns=codes)
    ranks = pd.DataFrame(np.column_stack(a4), index=calendar, columns=codes)
    no_size = pd.DataFrame(np.nan, index=calendar, columns=codes)
    return industry_daily(eligible, ranks, no_size, industries)


def market_states(fund: pd.DataFrame, days: Sequence[int]) -> dict[int, int]:
    """`market_up` of 0050 on each day: 1, 0, or -1 when that day or its 200 sessions have a missing quote."""
    fund_opens(fund)  # stops if the split of June 2025 is not in these prices
    bars, _ = stock_bars(fund)
    found = {int(day): mbt.market_up(bars.close, bars.valid, int(day)) for day in days}
    return {day: -1 if state is None else int(state) for day, state in found.items()}


def with_conditions(
    events: pd.DataFrame, stocks: Sequence[StockDays], strength: IndustryDaily, industries: Mapping[str, str], up: Mapping[int, int], calendar: pd.DatetimeIndex
) -> pd.DataFrame:
    """The saved events (`code, t0, year, close0`), by code and day, with both conditions and why one is unknown."""
    ordered = events.sort_values(["code", "t0"]).reset_index(drop=True)
    by_code = {s.code: s for s in stocks}
    parts = []
    for code, part in ordered.groupby("code", sort=True):
        stock, days = by_code[str(code)], part["t0"].to_numpy(dtype=np.int64)
        if len(stock.close0) != len(part):
            raise RedoStep(f"{code}: read for {len(stock.close0)} events, {len(part)} are saved; count again")
        saved = part["close0"].to_numpy(dtype=np.float64)
        same = np.isclose(stock.close0, saved, rtol=SAME_CLOSE, atol=0.0) & stock.core
        industry = industries[str(code)]
        named = industry not in UNKNOWN_INDUSTRIES and bool(industry.strip())
        hot = strength.hot[str(code)].to_numpy(dtype=np.int64)[days]
        market = np.array([up[int(day)] for day in days], dtype=np.int64)
        parts.append(
            part.assign(
                industry=industry,
                peers=strength.known_peer_n[str(code)].to_numpy(dtype=np.int64)[days],
                breadth=strength.breadth[str(code)].to_numpy(dtype=np.float64)[days],
                hot=np.where(same, hot, -1),
                hot_reason=np.where(~same, "event_differs", np.where(hot >= 0, "", "few_peers" if named else "industry_unclassified")),
                up=np.where(same, market, -1),
                up_reason=np.where(~same, "event_differs", np.where(market >= 0, "", "fund_no_quote")),
            )
        )
    table = pd.concat(parts, ignore_index=True)
    dates = pd.Series(calendar[table["t0"].to_numpy(dtype=np.int64)])
    return table.assign(month=(dates.dt.year * 12 + dates.dt.month - 1).to_numpy(dtype=np.int64))


# --- how many; says nothing about money --------------------------------------------------------------------------------------------


def group(table: pd.DataFrame, condition: str, name: str) -> pd.DataFrame:
    return cast(pd.DataFrame, table.loc[table[condition].eq(STATES[name])])


def support(part: pd.DataFrame) -> dict[str, Any]:
    """Trades, stocks and years, and whether they reach the registered minimum."""
    n, stocks, years = len(part), int(part["code"].nunique()), int(part["year"].nunique())
    return {"trades": n, "stocks": stocks, "years": years, "enough": n >= MIN_TRADES and stocks >= MIN_STOCKS and years >= MIN_YEARS}


def shared_months(comparable: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The `on` and the `off` trades of `hot` in the months that have both."""
    on, off = group(comparable, "hot", "on"), group(comparable, "hot", "off")
    both = sorted(set(on["month"]) & set(off["month"]))
    return cast(pd.DataFrame, on.loc[on["month"].isin(both)]), cast(pd.DataFrame, off.loc[off["month"].isin(both)])


def month_support(comparable: pd.DataFrame) -> dict[str, Any]:
    """Whether the comparison inside a month stands for the whole group: both sides large enough, and half of `on` covered."""
    on, off = shared_months(comparable)
    everything = len(group(comparable, "hot", "on"))
    cover = len(on) / everything if everything else 0.0
    sides = {"on": support(on), "off": support(off)}
    enough = sides["on"]["enough"] and sides["off"]["enough"] and cover >= MIN_MONTH_COVER
    return {"months": int(on["month"].nunique()), **sides, "share_of_on_covered": cover, "enough": enough}


def _tally(values: pd.Series) -> dict[str, int]:
    return {str(k): int(v) for k, v in values.value_counts().sort_index().items()}


def known_report(table: pd.DataFrame) -> dict[str, Any]:
    """Every count the registration asks for before any money: all events, then those with a year's result and 0050 beside it."""
    comparable = cast(pd.DataFrame, table.loc[table["comparable"]])
    found: dict[str, Any] = {"events": len(table), "stocks": int(table["code"].nunique()), "comparable": len(comparable)}
    for condition in CONDITIONS:
        groups: dict[str, Any] = {}
        for name in STATES:
            every, usable = group(table, condition, name), group(comparable, condition, name)
            groups[name] = {
                "events": len(every), "share_of_events": len(every) / len(table) if len(table) else 0.0,
                "comparable": support(usable), "share_of_comparable": len(usable) / len(comparable) if len(comparable) else 0.0,
                "comparable_by_year": _tally(cast(pd.Series, usable["year"])),
            }  # fmt: skip
        unknown = groups["unknown"]["share_of_events"]
        reasons = _tally(cast(pd.Series, table.loc[table[f"{condition}_reason"].ne(""), f"{condition}_reason"]))
        found[condition] = {**groups, "unknown_reasons": reasons, "unknown_within_limit": unknown <= MAX_UNKNOWN}
    found["hot"]["same_month"] = month_support(comparable)
    found["hot"]["on_by_industry"] = dict(sorted(_tally(cast(pd.Series, group(table, "hot", "on")["industry"])).items(), key=lambda item: (-item[1], item[0])))
    return found
