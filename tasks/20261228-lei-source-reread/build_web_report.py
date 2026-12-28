"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

Usage::

    uv run python tasks/20261228-lei-source-reread/build_web_report.py          # write web-report/index.html
    uv run python tasks/20261228-lei-source-reread/build_web_report.py --check  # fail if it is out of date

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

TITLE = "底部 2B 等均線確認：收尾報告"

JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK.name,
    "name": TITLE,
    "dateCreated": "2026-12-28",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        {
            "@type": "CreativeWork",
            "identifier": "20261223-lei-bottom-patterns",
            "name": "lei-bottom-patterns",
            "description": "直接基線：底部 2B 主版本與 120 日冷卻、同日配對、未知與覆蓋的標準；承接它的 Q4，沒有改變它的結論",
            "url": f"{BLOB}20261223-lei-bottom-patterns/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261105-pattern-stops-high-multiples",
            "name": "pattern-stops-high-multiples",
            "description": "方法來源：型態公式、均線轉向的公式、1,942 檔母體；承接它的 Q3",
            "url": f"{BLOB}20261105-pattern-stops-high-multiples/mission.md",
        },
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
