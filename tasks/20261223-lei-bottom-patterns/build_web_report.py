"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

Usage::

    uv run python tasks/20261223-lei-bottom-patterns/build_web_report.py          # write web-report/index.html
    uv run python tasks/20261223-lei-bottom-patterns/build_web_report.py --check  # fail if it is out of date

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

TITLE = "老雷的底部 2B 與 W 底：收尾報告"

JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK.name,
    "name": TITLE,
    "dateCreated": "2026-12-26",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        {
            "@type": "CreativeWork",
            "identifier": "20261105-pattern-stops-high-multiples",
            "name": "pattern-stops-high-multiples（老雷 v0.3 公式頁）",
            "description": "方法來源：底部 2B 與 W 底的 v0.3 偵測器、1,942 檔母體、合格日與日曆",
            "url": f"{BLOB}20261105-pattern-stops-high-multiples/cards/lei-source-v0.3.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261221-ma-bull-terrain",
            "name": "ma-bull-terrain",
            "description": "方法來源：4 個 ATR 與 120 日的結果尺度、重抽與 Holm、分組與單筆進出規則",
            "url": f"{BLOB}20261221-ma-bull-terrain/report.md",
        },
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
