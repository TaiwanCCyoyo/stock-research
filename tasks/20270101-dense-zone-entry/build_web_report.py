"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

Usage::

    uv run python tasks/20270101-dense-zone-entry/build_web_report.py          # write web-report/index.html
    uv run python tasks/20270101-dense-zone-entry/build_web_report.py --check  # fail if it is out of date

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

TITLE = "在成交密集區反彈的第一天買、停損放下緣外，有沒有比較好：報告"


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
        _source("20261231-small-loss-big-win", "small-loss-big-win", "基礎：賣法、成本、和 0050 對照的規則"),
        _source("20261218-volume-terrain", "volume-terrain", "方法來源：120 日、20 格的分價量"),
        _source("20261228-volume-gap-target", "volume-gap-target", "方法來源：把相鄰大量格連成一塊的規則"),
        _source("20261226-lp-support-resistance", "lp-support-resistance", "背景：用大量帶挑回檔低點"),
        _source("20261221-ma-bull-terrain", "ma-bull-terrain", "背景：站在支撐上轉多"),
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
