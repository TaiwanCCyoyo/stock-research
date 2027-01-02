"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

Usage::

    uv run python tasks/20261228-institutional-flow-condition/build_web_report.py          # write web-report/index.html
    uv run python tasks/20261228-institutional-flow-condition/build_web_report.py --check  # fail if it is out of date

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

TITLE = "均線多頭排列加上法人持續買，照著買有沒有贏同期 0050：報告"


def _source(task: str, name: str, description: str) -> dict[str, str]:
    return {"@type": "CreativeWork", "identifier": task, "name": name, "description": description, "url": f"{BLOB}{task}/report.md"}


JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK.name,
    "name": TITLE,
    "dateCreated": "2027-01-02",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        _source("20261221-ma-bull-terrain", "ma-bull-terrain", "基礎：78,878 筆多頭排列和算好的買賣"),
        _source("20261228-ma-squeeze-breakout", "ma-squeeze-breakout", "方法來源：同一份買賣的判讀方法"),
        _source("20261228-core-entry-conditions", "core-entry-conditions", "背景：同一個問題的產業那一半"),
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
