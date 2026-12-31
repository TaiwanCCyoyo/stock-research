"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

Usage::

    uv run python tasks/20261228-core-entry-conditions/build_web_report.py          # write web-report/index.html
    uv run python tasks/20261228-core-entry-conditions/build_web_report.py --check  # fail if it is out of date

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

TITLE = "同業一起強、或大盤多頭的時候買強勢股，抱一年贏不贏得過 0050：報告"

JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK.name,
    "name": TITLE,
    "dateCreated": "2026-12-29",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        {
            "@type": "CreativeWork",
            "identifier": "20261228-core-stop-net-return",
            "name": "core-stop-net-return",
            "description": "直接基線：5,503 筆強勢股事件、抱滿一年的淨報酬、同期 0050",
            "url": f"{BLOB}20261228-core-stop-net-return/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261024-tenbagger-drivers",
            "name": "tenbagger-drivers",
            "description": "方法來源：同業一起強（HOT）的定義與程式；它的市場計算還沒跑",
            "url": f"{BLOB}20261024-tenbagger-drivers/mission.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261005-industry-role-comparison",
            "name": "industry-role-comparison",
            "description": "方法來源：同業強的個股較常翻倍這個看過的線索",
            "url": f"{BLOB}20261005-industry-role-comparison/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261221-ma-bull-terrain",
            "name": "ma-bull-terrain",
            "description": "方法來源：大盤多頭（market_up）的定義與程式",
            "url": f"{BLOB}20261221-ma-bull-terrain/report.md",
        },
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
