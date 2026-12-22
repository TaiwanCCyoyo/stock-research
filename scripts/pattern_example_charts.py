"""Draw example charts (hits and near misses) for the chart-reviewed definition cards.

Reads the shared adjusted prices in place (never the producer), writes one self-contained HTML
into a scratch run (label `pattern-stops-examples`); the file is not committed. No outcome or
future-return label is read.

`--synthetic OUT.html` draws the same page from seeded random walks instead (no shared data,
no producer, no scratch run), to check the drawing and wording where the shared prices are not
reachable. Its charts are not market examples and its rates say nothing about real stocks.
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
import time
from collections.abc import Sequence
from datetime import datetime

import pandas as pd

from research_core import pattern_example_charts_v1 as charts
from research_core import scratch_runs
from research_core.live_producer import assert_producer_idle
from research_core.maintained_adjusted_daily import current_generation, read_adjusted_daily
from research_core.momentum_only_v1 import CUTOFF, pr17_calendar, pr17_codes

LOGGER = logging.getLogger(__name__)
TASK = "20261105-pattern-stops-high-multiples"
RUN = "pattern-stops-examples"


def code_commit() -> str:
    """Short HEAD commit of this checkout, marked when it has uncommitted changes."""
    head = subprocess.run(["git", "rev-parse", "--short=8", "HEAD"], capture_output=True, text=True, check=False).stdout.strip() or "unknown"
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True, check=False).stdout.strip()
    return head + ("（工作區有未提交修改）" if dirty else "")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=charts.SEED)
    parser.add_argument("--per-type", type=int, default=5)
    parser.add_argument("--pool", type=int, default=300, help="stop scanning once every produced pool has this many cases")
    parser.add_argument("--max-codes", type=int, default=None, help="scan at most this many (random-order) codes")
    parser.add_argument("--run", default=RUN, help="scratch run id; an existing run is resumed")
    parser.add_argument("--synthetic", default=None, help="write a synthetic-walk page to this path instead (no shared data)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if args.synthetic is not None:
        return synthetic(args.synthetic, args.seed, args.per_type)
    assert_producer_idle()
    generation = current_generation()["generation"]
    calendar, codes = pr17_calendar(), pr17_codes()
    if args.max_codes is not None:
        codes = codes[: args.max_codes]

    def load(batch: Sequence[str]) -> dict[str, pd.DataFrame]:
        prices, _ = read_adjusted_daily("reference_factor_adjusted", codes=list(batch), as_of=CUTOFF, calendar=calendar, generation=generation)
        return {str(code): rows.drop(columns="Code").set_index("Date") for code, rows in prices.groupby("Code")}

    try:
        run = scratch_runs.create_run(
            TASK, args.run, purpose="Example charts (hits and near misses) for the pattern-stops definition cards", owner="Coda B-2 detectors"
        )
    except scratch_runs.ScratchRunError:
        run = scratch_runs.open_run(TASK, args.run)
    started = time.monotonic()
    with run:
        pools, seen, scanned, rates = charts.scan_pools(
            codes,
            load,
            seed=args.seed,
            pool_target=args.pool,
            progress=lambda done, total: LOGGER.info("scanned %d/%d stocks, %.0fs", done, total, time.monotonic() - started),
        )
        short = [f"{t} {p}" for t, p in charts.stop_keys() if len(pools[(t, p)]) < args.pool]
        LOGGER.info("scanned %d/%d stocks; pools below %d: %s", scanned, len(codes), args.pool, ", ".join(short) or "none")
        chosen = charts.choose(pools, args.per_type, args.seed)
        summary = {
            "種子": args.seed,
            "母體": f"S6 可用股票 {len(pr17_codes())} 檔，日曆 {str(calendar[0])[:10]} 至 {str(calendar[-1])[:10]}（{len(calendar)} 個交易日）",
            "抽樣方式": f"股票依種子隨機排序後分批掃描，直到每種型態的成立與不成立候選各有 {args.pool} 筆（或掃完；程式本來不產生的類型不等，見各區說明）；本次掃了 {scanned} 檔；每檔每類最多留 4 筆候選；再用同一種子抽 {args.per_type} 張，盡量來自不同股票",  # noqa: E501
            "掃完仍未滿的類型": "、".join(short) or "無（提前停止）",
            "共用資料世代": generation,
            "2B 格子": "圖中 2B 用「反彈最高點後 5 根內破前低、破前低後 3 根內站回」這一格；其他格子在偵測器中都有算",
            "EMA120": "共用資料只到 EMA60，EMA120 在偵測器內另算（種子為第一個有效收盤，之後再暖機 240 個交易日才採用）",
            "不成立例子": "差一點的例子 = 只有一條規則沒過，圖下方標明是哪一條；判斷日 = 該規則被確認沒過的那天收盤",
        }
        for type_id, rate in rates.items():
            LOGGER.info("%s median raw events per stock per year = %.2f", type_id, rate)
        target = run.path / "examples.html"
        target.write_text(
            charts.render_html(
                chosen,
                lambda code: charts.detector_frame(code, load([code])[code]),
                summary,
                seen,
                rates,
                {
                    "程式版本（commit）": code_commit(),
                    "產生時間": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "適用範圍": "只對應上列 commit 與共用資料世代；舊版例圖與舊頻率數字不作為本版證據",
                },
            ),
            encoding="utf-8",
        )
        if run.record["state"] == "running":  # a resumed, already complete run only gets its page replaced
            run.mark("complete")
    for (type_id, polarity), cases in sorted(chosen.items()):
        LOGGER.info("%s %s charts=%d hits_seen=%d", type_id, polarity, len(cases), seen[(type_id, polarity)])
    LOGGER.info("wrote %s", target)
    print(target)  # noqa: T201 - CLI output
    return 0


def synthetic(path: str, seed: int, per_type: int) -> int:
    """The gallery from 40 seeded random walks: checks drawing and wording only, not market evidence."""
    codes = [f"SYN{i:02d}" for i in range(1, 41)]

    def prepared(code: str) -> pd.DataFrame:
        return charts.synthetic_prepared(seed + int(code[3:]))

    def load(batch: Sequence[str]) -> dict[str, pd.DataFrame]:
        return {code: prepared(code) for code in batch}

    pools, seen, scanned, rates = charts.scan_pools(codes, load, seed=seed, pool_target=10_000, chunk=10)
    chosen = charts.choose(pools, per_type, seed)
    summary: dict[str, object] = {
        "資料": f"合成隨機走勢 {scanned} 條（每條 1,600 根，種子 {seed} 起），不是任何股票；用來檢查畫法、標記與說明文字",
        "頻率": "頁上的每年中位數只描述這些合成走勢，不代表真實股票",
        "真實例圖": "要用共用調整後價格在有共用資料的電腦上重產（不加 --synthetic）",
        "不成立例子": "差一點的例子 = 只有一條規則沒過；路標的反例是「候選未成立就被取代」；事後觀察圖另外標明",
    }
    meta = {
        "程式版本（commit）": code_commit(),
        "產生時間": datetime.now().astimezone().isoformat(timespec="seconds"),
        "適用範圍": "合成資料示意，不是市場例圖",
    }
    html_text = charts.render_html(chosen, lambda code: charts.detector_frame(code, prepared(code)), summary, seen, rates, meta)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(html_text)
    print(path)  # noqa: T201 - CLI output
    return 0


if __name__ == "__main__":
    sys.exit(main())
