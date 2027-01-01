"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

Usage::

    uv run python tasks/20261231-small-loss-big-win/build_web_report.py          # write web-report/index.html
    uv run python tasks/20261231-small-loss-big-win/build_web_report.py --check  # fail if it is out of date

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

TITLE = "週線回檔站回就買、停在回檔低點、跌破均線才賣，有沒有贏同期 0050：報告"


def _source(task: str, name: str, description: str) -> dict[str, str]:
    return {"@type": "CreativeWork", "identifier": task, "name": name, "description": description, "url": f"{BLOB}{task}/report.md"}


JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK.name,
    "name": TITLE,
    "dateCreated": "2027-01-01",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        _source("20261228-core-stop-net-return", "core-stop-net-return", "方法來源：成交、成本、和 0050 對照的規則"),
        _source("20261228-lei-source-reread", "lei-source-reread", "方法來源：三根 K 線的底部路標定義"),
        _source("20261226-lp-support-resistance", "lp-support-resistance", "背景：日線的同類買點"),
        _source("20260905-weekly-structure", "weekly-structure", "背景：週線 2B 的結果，所以主版本不用 2B"),
        _source("20260908-executable-fills", "executable-fills", "背景：隔天開盤成交"),
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
