"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

Usage::

    uv run python tasks/20270102-revenue-momentum/build_web_report.py          # write web-report/index.html
    uv run python tasks/20270102-revenue-momentum/build_web_report.py --check  # fail if it is out of date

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

TITLE = "營收在成長、股價也強的 40 檔，每月換一次，有沒有贏 0050：報告"


def _source(task: str, name: str, description: str) -> dict[str, str]:
    return {"@type": "CreativeWork", "identifier": task, "name": name, "description": description, "url": f"{BLOB}{task}/report.md"}


JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK.name,
    "name": TITLE,
    "dateCreated": "2027-01-03",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        _source("20261228-institutional-flow-condition", "institutional-flow-condition", "基礎：同樣追均線多頭的買法，平均輸 0050"),
        _source("20261228-core-stop-net-return", "core-stop-net-return", "背景：強勢股抱一年，平均輸 0050"),
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
