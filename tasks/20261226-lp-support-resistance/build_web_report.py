"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

Usage::

    uv run python tasks/20261226-lp-support-resistance/build_web_report.py          # write web-report/index.html
    uv run python tasks/20261226-lp-support-resistance/build_web_report.py --check  # fail if it is out of date

The rendering and the `--check` comparison live in `research_core/closeout_web_report.py`; this file
only supplies the title and the JSON-LD. Run prettier on the page after writing it (the pre-commit hook does).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

TASK = Path(__file__).resolve().parent
sys.path.insert(0, str(TASK.parents[1]))  # run as a script: put the repository root on the path

from research_core.closeout_web_report import BLOB, ReportPage, main  # noqa: E402

TITLE = "LP × 支撐壓力：收尾報告"

JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK.name,
    "name": TITLE,
    "dateCreated": "2026-12-27",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        {
            "@type": "CreativeWork",
            "identifier": "20261221-ma-bull-terrain",
            "name": "ma-bull-terrain",
            "description": "方法來源：逐年往前打分、重抽與 Holm、3 與 1.5 個百分點的判準；承接它的 Q1、Q2",
            "url": f"{BLOB}20261221-ma-bull-terrain/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261223-lei-bottom-patterns",
            "name": "lei-bottom-patterns",
            "description": "方法來源：先漲或先跌 4 個 ATR 的結果、未決與未知的處理、120 日冷卻、舊支撐的判法",
            "url": f"{BLOB}20261223-lei-bottom-patterns/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261218-volume-terrain",
            "name": "volume-terrain",
            "description": "方法來源：大量帶的畫法 volume-by-price.v1",
            "url": f"{BLOB}20261218-volume-terrain/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261105-pattern-stops-high-multiples",
            "name": "pattern-stops-high-multiples（路標與 LP 的定義卡）",
            "description": "方法來源：路標與 LP 的公式和程式、1,942 檔母體、合格日與日曆",
            "url": f"{BLOB}20261105-pattern-stops-high-multiples/cards/lei-landmarks-v0.2.md",
        },
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
