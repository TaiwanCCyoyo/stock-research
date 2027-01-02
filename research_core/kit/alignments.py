"""The 78,878 saved purchases of `20261221-ma-bull-terrain`, read once and described the same way by every study that groups them.

Each row is the first day of a bull alignment with its purchase after fees and tax, and 0050 over the same days. A study
adds which group a row is in; no price is read and no purchase is made again. Moved here unchanged from
`ma-squeeze-breakout.v1`. All amounts are percent of the money put in, or points against 0050.
"""

from __future__ import annotations

import hashlib
import io
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from research_core.kit import compare
from research_core.kit.trades import FUND_TAX, SLIPPAGE, growth
from research_core.study_steps_v1 import StudyStop

SHA256 = "883c625e85b6a9ac3555cac9cf37fd7d35baf52fb23e84d9d4da1ac1d7fe7252"  # pragma: allowlist secret (tasks/20261221-ma-bull-terrain/wp2.md)
PUBLISHED = "tasks/20261221-ma-bull-terrain/wp2/full/summary.json"
GENERATION = "2026-12-21-20261221T123054Z"  # the prices those purchases were made on
ALIGNMENTS = 78_878
COLUMNS = ("code", "t0", "date", "year", "group", "liq", "trade", "net", "bench", "excess", "comparable", "holding")
FUND_MISSING, COMPARED = "fund_missing", "compared"
NOT_SETTLED = ("no_entry", "decided_before_entry", "unsettled")
FATES = (*NOT_SETTLED, FUND_MISSING, COMPARED)
LIQUID = math.log1p(30_000_000.0)  # the saved `liq` is log(1 + mean turnover of the 20 days before, TWD)
EDGES = tuple(range(-30, 42, 2))  # percent; the first and last count of a histogram are everything outside


def read(outcomes: Path, columns: Sequence[str] = COLUMNS) -> pd.DataFrame:
    """The saved rows, from exactly the bytes whose SHA-256 was published."""
    content = outcomes.read_bytes()
    if (found := hashlib.sha256(content).hexdigest()) != SHA256:
        raise StudyStop(f"{outcomes}: SHA-256 {found} is not the published {SHA256}; stop and report, do not make the purchases again")
    saved = pd.read_parquet(io.BytesIO(content), columns=list(columns))
    if len(saved) != ALIGNMENTS:
        raise StudyStop(f"the saved table has {len(saved)} alignments, the report published {ALIGNMENTS}")
    return saved


def purchases(saved: pd.DataFrame) -> pd.DataFrame:
    """One row per saved alignment, in the order given: `fate`, and for the compared ones `net`, `gap` and `gap_fund_costs`.

    `net` takes the registered slippage off the saved net return, which already paid fees and tax. `gap` is `net` minus
    0050 before any cost; `gap_fund_costs` lets 0050 pay fees, tax and slippage too.
    """
    if saved.duplicated(["code", "t0"]).any():
        raise StudyStop("the saved table repeats an alignment")
    if strange := sorted(set(saved["trade"]) - {*NOT_SETTLED, "settled"}):
        raise StudyStop(f"the saved table has values this study does not know: {strange}")
    date = cast(pd.Series, pd.to_datetime(saved["date"]))
    if not date.dt.year.eq(saved["year"]).all():
        raise StudyStop("a saved year is not the year of its date")
    settled, beside = saved["trade"].eq("settled"), saved["comparable"].astype(bool)
    whole = settled & beside
    if (beside & ~settled).any() or not np.isfinite(saved.loc[whole, ["net", "bench", "excess"]].to_numpy(dtype=np.float64)).all():
        raise StudyStop("a purchase said to be comparable has no result")
    if not np.allclose(saved.loc[whole, "net"] - saved.loc[whole, "bench"], saved.loc[whole, "excess"], rtol=0, atol=1e-12):
        raise StudyStop("a saved excess is not the net return minus 0050")
    fate = saved["trade"].where(~settled, FUND_MISSING).where(~whole, COMPARED)
    net = 100 * ((1 + saved["net"]) * (1 - SLIPPAGE) / (1 + SLIPPAGE) - 1)
    costs = growth(1.0, 1.0, tax=FUND_TAX)
    table = pd.DataFrame({
        "code": saved["code"].astype(str),
        "year": date.dt.year,
        "month": date.dt.year * 100 + date.dt.month,
        "group": saved["group"],
        "fate": fate,
        "liquid": saved["liq"] >= LIQUID,
        "holding": saved["holding"],
        "net": net,
        "gap": net - 100 * saved["bench"],
        "gap_fund_costs": net - 100 * ((1 + saved["bench"]) * costs - 1),
        "saved_excess": saved["excess"],
    })
    return table.reset_index(drop=True)


def require_published(table: pd.DataFrame, published: Mapping[str, Mapping[str, Any]]) -> None:
    """Stop unless each published group of the saved study has the same comparable purchases and average as its own summary."""
    rows = compared(table)
    have = {str(name): (len(part), float(part["saved_excess"].mean())) for name, part in rows.groupby("group")}
    want = {name: (int(group["comparable"]), float(group["excess_mean"])) for name, group in published.items() if group["comparable"]}
    wrong = sorted(name for name in {*have, *want} if name not in have or name not in want or not _same(have[name], want[name]))
    if wrong:
        raise StudyStop(f"groups {wrong} differ from the published summary: {have} against {want}")


def fates(part: pd.DataFrame) -> dict[str, int]:
    """Where every alignment of a group ended; the fates add up to `alignments`."""
    return {"alignments": len(part), **{name: int(part["fate"].eq(name).sum()) for name in FATES}}


def describe(rows: pd.DataFrame) -> dict[str, Any]:
    """The compared purchases of a group: what they made, and against 0050. A purchase loses when its net return is below zero."""
    size = support(compare.support(rows))
    if rows.empty:
        return size
    net, gap = (rows[name].to_numpy(dtype=np.float64) for name in ("net", "gap"))
    return {
        **size,
        "net_mean": float(net.mean()), "net_median": float(np.median(net)), "losing_share": 100 * float((net < 0).mean()),
        "gap_mean": float(gap.mean()), "gap_median": float(np.median(gap)), "ahead_share": 100 * float((gap > 0).mean()),
        "sessions_held": float(rows["holding"].to_numpy(dtype=np.float64).mean()),
    }  # fmt: skip


def signed(value: float | None) -> str:
    return "算不出來" if value is None else f"{value:+.2f}".replace("-", "−")


def still_losing(mean: float, median: float) -> str:
    """Ahead of 0050 is not a gain: say so when the average or most purchases lost. What a few gains add is P3's to tell."""
    if mean < 0:  # and 0050 fell more, or the group would not be ahead of it
        return f"{'多數單子虧損，' if median < 0 else ''}平均仍虧損，只是比 0050 少跌。"
    return "多數單子虧損，但平均為正。" if median < 0 < mean else ""


def plain(value: float | None) -> str:
    return "算不出來" if value is None else f"{value:.2f}"


# --- helpers ----------------------------------------------------------------------------------------------------------


def compared(table: pd.DataFrame) -> pd.DataFrame:
    return cast(pd.DataFrame, table.loc[table["fate"].eq(COMPARED)])


def _same(have: tuple[int, float], want: tuple[int, float]) -> bool:
    return have[0] == want[0] and math.isclose(have[1], want[1], rel_tol=1e-9, abs_tol=1e-12)


def spread(known: compare.Average) -> dict[str, float | None]:
    return {"mean": known.mean, "low": known.low, "high": known.high}


def support(found: compare.Support) -> dict[str, int]:
    return {"trades": found.trades, "stocks": found.stocks, "years": found.years}


def histograms(rows: pd.DataFrame) -> dict[str, list[int]]:
    """Counts of `net` and `gap` below the first edge, between each two edges, and from the last edge up."""
    edges: NDArray[np.float64] = np.array(EDGES, dtype=np.float64)
    return {
        name: [int(count) for count in np.bincount(np.searchsorted(edges, rows[name].to_numpy(dtype=np.float64), side="right"), minlength=len(edges) + 1)]
        for name in ("net", "gap")
    }
