"""Do the shared trades and the CORE stop study's program give the same purchases on real prices?

    uv run python -m scripts.check_kit_trades --workers 4

That study's saved rows cannot be reproduced: their price generation is gone. This check says something else: that two
programs follow the same rules. Both run on one current generation, up to the 2026-10-12 cutoff, on the same dates:
every 21st session of every stock, chosen without any condition. Days, states and amounts must be equal row by row.
Prints how many rows were compared and where the first differences are, never what a purchase made. Writes nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from functools import partial
from typing import Any

import pandas as pd

from research_core import core_stop_trades_v1 as earlier
from research_core.kit import market, trades
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import current_generation
from research_core.study_counting_v1 import run_in_chunks

EVERY = 21
# the study calls a finished purchase `undecided` when one of its stops cannot be told; the kit has no stops
SAME_STATUS = {"undecided": trades.COMPLETE}


def _both(generation: str, benchmark: pd.DataFrame, code: str) -> tuple[dict[str, int], list[str]]:
    """One stock: its rows of each state, the rows that differ in each column, and where they are."""
    reference = market.read_stock(code, generation, market.calendar())[0]
    first, last = earlier.sample_days(market.calendar())
    fund, bought = trades.fund_prices(benchmark), earlier.stock_prices(code, reference, earlier.fund_opens(benchmark))
    stock_valid = market.prices(reference).valid
    # a day only one program can use would leave its row out below, so it is counted by itself
    count = {"differ_stock_days": int((stock_valid != bought.bars.valid).sum()), "differ_fund_days": int((fund.valid != bought.fund_valid).sum())}
    days = [t0 for t0 in range(first, last + 1, EVERY) if stock_valid[t0] and bought.bars.valid[t0]]
    new = trades.trade_stock(code, reference, fund, days)
    old = [earlier.evaluate(bought, t0) for t0 in days]
    count |= {f"rows_{status}": list(new["status"]).count(status) for status in trades.STATUSES}
    count["rows_without_fund"] = int((new["status"].eq(trades.COMPLETE) & new["fund"].isna()).sum())
    where = []
    for name, theirs in (("status", "status"), ("entry", "entry"), ("exit", "exit"), ("net", "hold"), ("fund", "fund")):
        pairs = zip(days, new[name], (SAME_STATUS.get(row[theirs], row[theirs]) for row in old), strict=True)
        wrong = [t0 for t0, ours, saved in pairs if not (ours == saved or (ours != ours and saved != saved))]
        count[f"differ_{name}"] = len(wrong)
        where += [f"{code} {str(market.calendar()[t0])[:10]} {name}" for t0 in wrong[:1]]
    return count, where


def compare(generation: str, codes: Sequence[str], workers: int) -> dict[str, Any]:
    started = time.perf_counter()
    benchmark = market.read_stock(market.FUND, generation, market.calendar())[0]
    parts = run_in_chunks(partial(_both, generation, benchmark), codes, workers, idle=assert_producer_idle)
    total = {name: sum(count[name] for count, _ in parts) for name in parts[0][0]}
    differ = {name.removeprefix("differ_"): n for name, n in total.items() if name.startswith("differ_")}
    return {
        "equal": not any(differ.values()),
        "generation": generation,
        "cutoff": market.CUTOFF,
        "stocks": len(codes),
        "rows": {name.removeprefix("rows_"): n for name, n in total.items() if name.startswith("rows_")},
        "states_never_met": [status for status in trades.STATUSES if not total[f"rows_{status}"]],
        "differ": differ,
        "first_differences": [line for _, where in parts for line in where][:5],
        "seconds": round(time.perf_counter() - started),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--stocks", type=int, help="only the first so many, to see how long it takes")
    args = parser.parse_args()
    found = compare(str(current_generation()["generation"]), market.codes()[: args.stocks], args.workers)
    sys.stdout.write(json.dumps(found, ensure_ascii=False, indent=2) + "\n")
    return 0 if found["equal"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
