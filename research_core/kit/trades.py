"""Any list of days to buy: what each purchase made after costs, beside 0050 bought and sold on the same days.

A close decides, a later open trades. Bought at the first tradable open of the five sessions after t0, held `hold`
sessions from t0, sold at the first tradable open of the twenty sessions after that. Each purchase gives one row, also
when nothing could be bought or the result cannot be known, so the denominator never shrinks in silence.

These are the main rules of `core-stop-net-return.v1`; `scripts/tests/test_kit_trades.py` holds every row equal to
that study's own program. This reads the prices after t0: a study that must count first asks `study_steps_v1` for leave.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

import numpy as np
import pandas as pd

from research_core.kit.market import Bools, Prices, level_changes, prices

FEE, TAX, FUND_TAX = 0.001425, 0.003, 0.001
SLIPPAGE = 0.001  # each way
YEAR = 252
ENTRY_WAIT, EXIT_WAIT = 5, 20
COMPLETE, NO_BUY, JUMPED, UNSETTLED = "complete", "no_buy", "jump", "unsettled"
STATUSES = (COMPLETE, NO_BUY, JUMPED, UNSETTLED)
COLUMNS = {"code": object, "t0": np.int64, "status": object, "entry": np.int64, "exit": np.int64, "net": np.float64, "fund": np.float64}


def growth(bought: float, sold: float, tax: float = TAX, slippage: float = SLIPPAGE) -> float:
    """What 1 becomes when bought at one open and sold at the other, after fees, tax and slippage."""
    return sold * (1 - slippage) * (1 - FEE - tax) / (bought * (1 + slippage) * (1 + FEE))


def fund_prices(reference: pd.DataFrame) -> Prices:
    """0050's prices. It split in June 2025 behind five sessions without a quote, so its closes are checked; a flag alone is none."""
    fund = prices(reference)
    if level_changes(fund.close).any():
        raise ValueError("0050 changes its price level: the split is not in these prices")
    return fund


def buy_and_hold(stock: Prices, fund: Prices, t0: int, hold: int = YEAR) -> dict[str, Any]:
    """One purchase. `net` and `fund` are what 1 becomes, NaN where unknown; `entry` and `exit` are -1 where there is none.

    `status`: `complete`; `no_buy`, no tradable open in five sessions; `jump`, the price level changes before the sale
    without a known reason; `unsettled`, no tradable open to sell at. `fund` can be missing on a complete row.
    """
    if hold < ENTRY_WAIT:
        raise ValueError(f"hold must be at least {ENTRY_WAIT}: a late purchase could otherwise be sold at its own open")
    if not stock.valid[t0]:
        raise ValueError("t0 needs a valid close")
    end = t0 + hold + EXIT_WAIT
    jump = _first(stock.jumps, t0 + 1, end)
    if jump is not None:
        end = jump - 1
    row: dict[str, Any] = {"t0": t0, "status": NO_BUY, "entry": -1, "exit": -1, "net": math.nan, "fund": math.nan}
    entry = _first(stock.tradable, t0 + 1, min(t0 + ENTRY_WAIT, end))
    if entry is None:
        return row | {"status": JUMPED if jump is not None and jump <= t0 + ENTRY_WAIT else NO_BUY}
    sale = _first(stock.tradable, t0 + hold + 1, end)
    if sale is None:
        return row | {"status": UNSETTLED if jump is None else JUMPED, "entry": entry}
    row |= {"status": COMPLETE, "entry": entry, "exit": sale, "net": growth(float(stock.open[entry]), float(stock.open[sale]))}
    if fund.valid[entry] and fund.valid[sale]:
        row["fund"] = growth(float(fund.open[entry]), float(fund.open[sale]), FUND_TAX)
    return row


def trade_stock(code: str, reference: pd.DataFrame, fund: Prices, days: Iterable[int], hold: int = YEAR) -> pd.DataFrame:
    """Every purchase of one stock, one row per day of `days`; no day gives the same columns without a row."""
    stock = prices(reference)
    rows = [{"code": code, **buy_and_hold(stock, fund, int(t0), hold)} for t0 in days]
    return pd.DataFrame(rows, columns=pd.Index(COLUMNS)).astype(COLUMNS)


def beside_fund(trades: pd.DataFrame) -> dict[str, Any]:
    """The first answer of a study: did buying this list beat 0050 over the same days, in percent of the money put in.

    Averages are over the complete rows where 0050 is known too; `rows` says what happened to every other row.
    """
    both = trades.loc[trades["status"].eq(COMPLETE) & trades["fund"].notna()]
    net, fund = ((both[name].to_numpy(dtype=np.float64) - 1) * 100 for name in ("net", "fund"))
    known = len(both) > 0
    return {
        "events": len(trades),
        "stocks": len(set(trades["code"])),
        "rows": {status: list(trades["status"]).count(status) for status in STATUSES},
        "compared": len(both),
        "net_mean": float(net.mean()) if known else None,
        "net_median": float(np.median(net)) if known else None,
        "fund_mean": float(fund.mean()) if known else None,
        "minus_fund_mean": float((net - fund).mean()) if known else None,
        "minus_fund_median": float(np.median(net - fund)) if known else None,
        "beat_fund_share": 100 * float((net > fund).mean()) if known else None,
    }


def _first(mask: Bools, start: int, stop: int) -> int | None:
    """First day of start..stop, both included, that `mask` marks."""
    found = np.flatnonzero(mask[start : stop + 1]) if start <= stop else np.empty(0, dtype=np.int64)
    return start + int(found[0]) if len(found) else None
