"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

Usage::

    uv run python tasks/20261228-ma-squeeze-breakout/build_web_report.py          # write web-report/index.html
    uv run python tasks/20261228-ma-squeeze-breakout/build_web_report.py --check  # fail if it is out of date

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

TITLE = "均線糾結後轉成多頭排列，照著買有沒有贏同期 0050：報告"

JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK.name,
    "name": TITLE,
    "dateCreated": "2027-01-01",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        {
            "@type": "CreativeWork",
            "identifier": "20261221-ma-bull-terrain",
            "name": "ma-bull-terrain",
            "description": "直接基線：糾結後散開（W1）的定義、78,878 筆事件、算好的單筆買賣和同期 0050",
            "url": f"{BLOB}20261221-ma-bull-terrain/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20260905-weekly-structure",
            "name": "weekly-structure",
            "description": "基線：週均線密集的方向性線索",
            "url": f"{BLOB}20260905-weekly-structure/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261004-feature-discrimination-atlas",
            "name": "feature-discrimination-atlas",
            "description": "背景：均線很靠近的股票，半年翻倍的比例",
            "url": f"{BLOB}20261004-feature-discrimination-atlas/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261027-multi-timeframe-ma",
            "name": "multi-timeframe-ma",
            "description": "背景：日線和週線一起看，還沒跑過，不是同一題",
            "url": f"{BLOB}20261027-multi-timeframe-ma/mission.md",
        },
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
