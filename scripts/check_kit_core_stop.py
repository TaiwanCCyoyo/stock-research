"""Do the shared trades give the CORE stop study's own rows? Reads only results that study has already published.

    uv run python -m scripts.check_kit_core_stop --trades <the study's trades-core-20261228 folder> --workers 4

Only the published run is accepted: its run, generation, cutoff, and its 5,503 events once each. Every purchase day,
sale day, state and amount of the saved table is compared with `research_core.kit.trades`, then the averages with the
published summary. Writes nothing. When the generation is gone the read stops with an error: that is the end of this
check, not a reason to use newer prices.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from research_core import study_steps_v1 as steps
from research_core.core_stop_study_v1 import STUDY
from research_core.kit import market, trades
from research_core.live_producer import assert_producer_idle
from research_core.run_receipt import REPO_ROOT
from research_core.study_counting_v1 import run_in_chunks

RESULTS = REPO_ROOT / "tasks/20261228-core-stop-net-return/results"
# the study calls a finished purchase `undecided` when one of its stops cannot be told; the kit has no stops
SAME_STATUS = {"undecided": trades.COMPLETE}


def differences(saved: pd.DataFrame, found: pd.DataFrame) -> dict[str, int]:
    """Rows that differ, per column, on the same (code, t0) keys; `keys` counts rows only one side has."""
    left = saved.assign(status=saved["status"].replace(SAME_STATUS)).rename(columns={"hold": "net"}).set_index(["code", "t0"]).sort_index()
    right = found.set_index(["code", "t0"]).sort_index()
    if left.index.has_duplicates or not left.index.equals(right.index):
        return {"keys": len(left.index.symmetric_difference(right.index)) or len(left)}
    text = {"status": int((left["status"] != right["status"]).sum())}
    whole = {name: int((left[name] != right[name]).sum()) for name in ("entry", "exit")}
    money = {name: int((~np.isclose(left[name], right[name], rtol=0, atol=0, equal_nan=True)).sum()) for name in ("net", "fund")}
    return {"keys": 0, **text, **whole, **money}


def saved_trades(folder: Path, published: Mapping[str, Any], known: Mapping[str, Any]) -> pd.DataFrame:
    """The main-rule rows of the published run, all of them; its own step record is checked by `study_steps_v1`."""
    step = steps.read_steps(STUDY, {steps.LABELS: folder})[steps.LABELS]
    if differs := [key for key in steps.SAME if not step.about[key] == published[key] == known[key]]:
        raise SystemExit(f"{folder} is not the published run: {differs} differ")
    table = step.table("trades")
    saved = table.loc[table["rules"].eq("main"), ["code", "t0", "status", "entry", "exit", "hold", "fund"]]
    if (len(saved), len(set(saved["code"]))) != (known["events"], known["stocks"]) or saved.duplicated(["code", "t0"]).any():
        raise SystemExit(f"{folder} does not hold the {known['events']} published events once each")
    return saved


def _again(generation: str, fund: market.Prices, job: tuple[str, tuple[int, ...]]) -> pd.DataFrame:
    code, days = job
    return trades.trade_stock(code, market.read_stock(code, generation, market.calendar())[0], fund, days)


def compare(folder: Path, workers: int) -> dict[str, Any]:
    published = json.loads((RESULTS / "summary.json").read_text(encoding="utf-8"))
    generation = str(published["generation"])
    saved = saved_trades(folder, published, json.loads((RESULTS / "known.json").read_text(encoding="utf-8")))
    fund = trades.fund_prices(market.read_stock(market.FUND, generation, market.calendar())[0])
    jobs = [(str(code), tuple(int(day) for day in part["t0"])) for code, part in saved.groupby("code")]
    found = pd.concat(run_in_chunks(partial(_again, generation, fund), jobs, workers, idle=assert_producer_idle), ignore_index=True)
    told, ours = published["groups"]["hold"]["same_events_as_fund"], trades.beside_fund(found)
    # the study's average leaves out purchases one of its stops could not decide, so the same rows are averaged here
    decided = saved.loc[saved["status"].eq("complete"), ["code", "t0"]]
    same = trades.beside_fund(found.merge(decided, on=["code", "t0"], how="inner", validate="one_to_one"))
    averages = {
        "compared": (told["n"], same["compared"]),
        "net_mean": (told["mean"], same["net_mean"]),
        "minus_fund_mean": (told["mean_minus_fund"], same["minus_fund_mean"]),
    }
    differ = differences(saved, found)
    equal = not any(differ.values()) and all(np.isclose(a, b, rtol=0, atol=1e-9) for a, b in averages.values())
    return {"equal": equal, "generation": generation, "events": len(saved), "rows_that_differ": differ, "published_and_kit": averages, "all_known_rows": ours}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--trades", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    found = compare(args.trades, args.workers)
    sys.stdout.write(json.dumps(found, ensure_ascii=False, indent=2, default=str) + "\n")
    return 0 if found["equal"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
